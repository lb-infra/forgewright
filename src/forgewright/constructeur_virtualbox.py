"""Construction et test des modèles ForgeWright sous Oracle VirtualBox.

Même déroulé que sous VMware (constructeur.py), avec les outils de VirtualBox :
1. VM créée par VBoxManage (disque VDI en SATA, carte réseau NAT avec redirection SSH vers 127.0.0.1) ;
2. démarrage sans interface. Debian : la commande d'installation est tapée au clavier virtuel (controlvm
   keyboardputstring), la préconfiguration est servie par un petit serveur web local, que la VM joint par
   l'adresse 10.0.2.2 du NAT de VirtualBox (le PC lui-même). Windows : les réponses automatiques sont sur un
   CD joint à la VM, comme sous VMware ;
3. préparation par SSH : mises à jour, Guest Additions (CD livré avec VirtualBox, inséré après l'installation),
   clé SSH de ForgeWright, configuration des clones au premier démarrage ;
4. scellement, arrêt, retrait des CD, compactage du disque, instantané de base pour les clones liés.

Les modèles VirtualBox vivent à part des modèles VMware : <racine>/virtualbox/modeles/<modèle>/<VM>.

Leçons des premiers essais (20/12/2026), gardées dans le code :
- disque en SATA : le contrôleur NVMe de VirtualBox pouvait se figer au redémarrage de fin d'installation ;
- CD des Guest Additions inséré après l'installation : l'installateur Debian le prenait pour un CD de paquets ;
- « localhostreachable » : sans lui, depuis VirtualBox 7, la VM ne joint plus le PC par 10.0.2.2.
"""

from __future__ import annotations

import base64
import json
import shlex
import socket
import time
from datetime import datetime
from pathlib import Path

from forgewright import __version__, horloge
from forgewright.config import Parametres
from forgewright.constructeur import (COMMANDE_WINDOWS_PRET, DOSSIER_GABARITS, ErreurConstruction, connecter,
                                      demarrer_serveur, envoyer_windows, executer, preparer_windows, rendre)
from forgewright.virtualbox import ErreurVirtualBox, VirtualBox, iso_guest_additions

IP_PC_VUE_DU_NAT = "10.0.2.2"  # le PC, vu d'une VM en NAT VirtualBox (redirigé vers 127.0.0.1)
PORT_DISQUE, PORT_ISO, PORT_CONFIG, PORT_ADDITIONS = 0, 1, 2, 3  # ports SATA
TYPES_OS = {"debian13": "Debian12_64", "opnsense": "FreeBSD_64", "winserver2025-core": "Windows2022_64",
            "winserver2025-gui": "Windows2022_64", "win11": "Windows11_64"}


def racine_virtualbox(params: Parametres) -> Path:
    return params.racine / "virtualbox"


def dossier_modeles(params: Parametres) -> Path:
    return racine_virtualbox(params) / "modeles"


def dossier_essais(params: Parametres) -> Path:
    return racine_virtualbox(params) / "essais"


def port_local_libre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# Modèles construits et déployables sous VirtualBox (Windows 11 mis de côté : voir cli.MODELES_VIRTUALBOX_EN_ATTENTE).
MODELES_PRIS_EN_CHARGE = ("debian13", "opnsense", "winserver2025-core", "winserver2025-gui")


def verifier_vmware_arrete() -> None:
    """VT-x ne sert qu'à un hyperviseur à la fois : VirtualBox refuse de démarrer si une VM VMware tourne."""
    try:
        from forgewright.vmware import VMware
        en_marche = VMware().en_marche()
    except Exception:  # noqa: BLE001 - VMware absent : rien à vérifier
        return
    if en_marche:
        raise ErreurConstruction(f"{len(en_marche)} VM VMware allumée(s) : le processeur ne sert qu'à un "
                                 "hyperviseur à la fois. Les arrêter d'abord : forgewright lab arreter --tous")


def version_courante(params: Parametres, modele: str) -> Path | None:
    """Dernière version construite (dossier qui contient modele.json), ou None."""
    dossier = dossier_modeles(params) / modele
    versions = sorted(p for p in dossier.iterdir() if (p / "modele.json").exists()) if dossier.is_dir() else []
    return versions[-1] if versions else None


def nom_vm_modele(modele: str, version: str) -> str:
    return f"forgewright-{modele}-{version}"


def additions(vbox: VirtualBox) -> Path:
    iso = iso_guest_additions(Path(vbox.vboxmanage))
    if not iso:
        raise ErreurConstruction("CD des Guest Additions introuvable dans le dossier de VirtualBox : réinstaller "
                                 "VirtualBox en gardant les options par défaut.")
    return iso


class Chantier:
    """Une construction de modèle : VM, journal, nettoyage en cas d'échec, finition et fiche du modèle."""

    def __init__(self, params: Parametres, vbox: VirtualBox, modele: str, journal, afficher=print):
        verifier_vmware_arrete()
        self.params, self.vbox, self.modele, self.journal, self.afficher = params, vbox, modele, journal, afficher
        self.version = datetime.now().strftime("%Y%m%d-%H%M")
        self.nom = nom_vm_modele(modele, self.version)
        self.parent = dossier_modeles(params) / modele
        self.dossier = self.parent / self.nom
        self.disque = self.dossier / "disk.vdi"
        if self.dossier.exists() or self.nom in vbox.vms():
            raise ErreurConstruction(f"La version {self.version} existe déjà : attendre une minute et relancer.")
        params.journaux.mkdir(parents=True, exist_ok=True)
        self.fichier_journal = params.journaux / f"construction-virtualbox-{modele}-{self.version}.log"
        self.port_ssh = port_local_libre()
        self.debut = datetime.now()

    def suivre(self, ligne: str) -> None:
        horodatee = f"{datetime.now():%H:%M:%S} {ligne}"
        self.afficher(horodatee)
        with self.fichier_journal.open("a", encoding="utf-8") as fichier:
            fichier.write(horodatee + "\n")

    def creer(self, memoire: int, disque_mo: int, carte: str, windows: bool, controleur: str = "sata",
              firmware: str = "efi") -> None:
        self.suivre("==> Création de la VM et du disque virtuel")
        self.vbox.creer_vm(self.nom, TYPES_OS[self.modele], self.parent)
        options = ["--memory", str(memoire), "--cpus", "4" if windows else "2", "--firmware", firmware,
                   "--rtc-use-utc", "off" if windows else "on", "--audio-enabled", "off",
                   "--graphicscontroller", "vboxsvga" if windows else "vmsvga", "--vram", "64" if windows else "16",
                   "--nic1", "nat", "--nic-type1", carte, "--nat-localhostreachable1", "on",
                   "--nat-pf1", f"ssh,tcp,127.0.0.1,{self.port_ssh},,22",
                   "--boot1", "disk", "--boot2", "dvd", "--boot3", "none", "--boot4", "none"]
        if windows:
            options += ["--mouse", "usbtablet", "--usb-ohci", "on"]
        if controleur == "nvme":
            options += ["--chipset", "ich9"]  # NVMe : bus PCI Express, sans quoi Windows ne voit pas le disque
        self.vbox.regler(self.nom, *options)
        self.vbox.creer_disque(self.disque, disque_mo)
        self.vbox.ajouter_controleur(self.nom, cache_hote=not windows)
        if controleur == "sas":
            # Windows 11 sur SATA (AHCI) se fige pendant l'installation (« AHCI#0: Port 0 reset », problème
            # connu de VirtualBox avec Windows 11 ; sur NVMe l'installation ne voit pas le disque) :
            # disque sur LSI Logic SAS, lecteurs CD restés sur SATA.
            self.vbox.ajouter_controleur_sas(self.nom)
            self.vbox.attacher_disque(self.nom, self.disque, port=0, controleur="SAS", discard=False)
        elif controleur == "nvme":
            self.vbox.ajouter_controleur_nvme(self.nom)
            self.vbox.attacher_disque(self.nom, self.disque, port=0, controleur="NVMe", discard=False)
        else:
            self.vbox.attacher_disque(self.nom, self.disque, port=PORT_DISQUE, discard=not windows)

    def capturer(self, suffixe: str = "") -> None:
        try:
            self.vbox.capturer(self.nom, self.params.journaux /
                               f"ecran-virtualbox-{self.modele}-{self.version}{suffixe}.png")
        except ErreurVirtualBox:
            pass

    def echec(self, exc: BaseException) -> ErreurConstruction:
        self.suivre("Échec ou interruption : arrêt de la VM et suppression de la construction inachevée")
        try:
            if self.nom in self.vbox.en_marche():
                self.capturer()
            self.vbox.supprimer(self.nom)
        except Exception:  # noqa: BLE001 - le nettoyage ne doit jamais masquer l'erreur d'origine
            pass
        self.journal.error("Modèle VirtualBox %s : échec de la construction : %s", self.modele, exc)
        return ErreurConstruction(f"{exc} Détails : {self.fichier_journal}")

    def attendre_scellement(self, delai: int = 3600) -> None:
        """Attend l'arrêt de la VM après le scellement ; un échec signalé par la VM arrête l'attente."""
        self.suivre("==> Attente de l'arrêt (scellement)")
        limite = horloge.secondes() + delai
        while horloge.secondes() < limite:
            if self.vbox.etat(self.nom) in ("poweroff", "aborted"):
                return
            signal = self.vbox.lire_propriete(self.nom, "scellement")
            if signal.startswith("echec"):
                raise ErreurConstruction(f"Le scellement a échoué dans la VM : {signal[6:].strip()}")
            time.sleep(10)
        raise ErreurConstruction(f"La VM ne s'est pas éteinte après le scellement ({delai // 60} min)")

    def finir(self, iso: Path, empreinte: str, infos_modele: dict) -> Path:
        self.suivre("==> Retrait des CD et de la redirection SSH, compactage du disque")
        for port in (PORT_ISO, PORT_CONFIG, PORT_ADDITIONS):
            self.vbox.attacher_dvd(self.nom, None, port=port)
        self.vbox.regler(self.nom, "--nat-pf1", "delete", "ssh", "--nat-localhostreachable1", "off")
        self.vbox.compacter(self.disque)
        self.vbox.assurer_instantane_base(self.nom)
        for fichier in self.dossier.glob("config.iso"):
            fichier.unlink()
        duree = datetime.now() - self.debut
        from forgewright.modeles import IDENTIFIANTS
        infos = {"modele": self.modele, "version": self.version, "hyperviseur": "virtualbox", "vm": self.nom,
                 "date": datetime.now().isoformat(timespec="seconds"),
                 "duree_minutes": round(duree.total_seconds() / 60, 1), "iso": iso.name, "empreinte": empreinte,
                 "virtualbox": self.vbox.version(), "constructeur": "forgewright", "forgewright": __version__,
                 "identifiants": IDENTIFIANTS, **infos_modele}
        (self.dossier / "modele.json").write_text(json.dumps(infos, indent=2, ensure_ascii=False), encoding="utf-8")
        self.journal.info("Modèle VirtualBox %s : version %s construite en %.0f min", self.modele, self.version,
                          duree.total_seconds() / 60)
        self.suivre(f"==> Modèle prêt : {self.nom} ({duree.total_seconds() / 60:.0f} min)")
        return self.dossier


# --- Debian -------------------------------------------------------------------------------------------------------

def construire_debian(params: Parametres, vbox: VirtualBox, iso: Path, empreinte: str, cle_publique: str,
                      mot_de_passe: str, journal, afficher=print) -> Path:
    """Construit une version du modèle debian13 pour VirtualBox et renvoie son dossier."""
    cd_additions = additions(vbox)
    chantier = Chantier(params, vbox, "debian13", journal, afficher)
    suivre = chantier.suivre
    gabarits = DOSSIER_GABARITS / "debian13"
    preseed = rendre((gabarits / "preseed.pkrtpl").read_text(encoding="utf-8"),
                     {"build_password": mot_de_passe, "disque": "/dev/sda"})
    serveur = demarrer_serveur("127.0.0.1", {"/preseed.cfg": preseed.encode("utf-8")})
    journal.info("Modèle VirtualBox debian13 : construction de la version %s depuis %s", chantier.version, iso.name)
    try:
        chantier.creer(2048, 20480, "virtio", windows=False)
        vbox.attacher_dvd(chantier.nom, iso, port=PORT_ISO)
        vbox.attacher_dvd(chantier.nom, "vide", port=PORT_ADDITIONS)
        suivre("==> Démarrage de la VM (sans interface)")
        vbox.demarrer(chantier.nom)
        time.sleep(12)  # menu GRUB du CD
        suivre("==> Commande d'installation tapée dans la VM")
        url = f"http://{IP_PC_VUE_DU_NAT}:{serveur.server_port}/preseed.cfg"
        vbox.jouer(chantier.nom, [
            ("texte", "c"), ("attente", 3),
            ("texte", f"linux /install.amd/vmlinuz auto=true priority=critical url={url} "
                      "locale=fr_FR.UTF-8 keymap=fr hostname=debian13 domain= interface=auto --- quiet"),
            ("touche", "entree"), ("attente", 1),
            ("texte", "initrd /install.amd/initrd.gz"), ("touche", "entree"), ("attente", 1),
            ("texte", "boot"), ("touche", "entree"),
        ])
        chantier.capturer("-demarrage")
        suivre("==> Installation de Debian (environ 5 à 10 minutes)")
        client = connecter("127.0.0.1", "forgewright", 3600, mot_de_passe=mot_de_passe, port=chantier.port_ssh,
                           afficher=suivre)
        serveur.shutdown()
        suivre("==> Connecté en SSH, préparation (CD des Guest Additions inséré)")
        vbox.attacher_dvd(chantier.nom, cd_additions, port=PORT_ADDITIONS)
        sftp = client.open_sftp()
        sftp.put(str(gabarits / "scripts" / "preparation.sh"), "/tmp/preparation.sh")
        sftp.close()
        commande = (f"sudo -E env SSH_PUBLIC_KEY={shlex.quote(cle_publique)} FORGEWRIGHT_HYPERVISEUR=virtualbox "
                    "sh -eu /tmp/preparation.sh")
        if executer(client, commande, 3600, suivre) != 0:
            raise ErreurConstruction("Échec du script de préparation")
        suivre("==> Scellement")
        try:
            client.exec_command("sudo /usr/local/sbin/forgewright-scellement")
            time.sleep(5)
        finally:
            client.close()
        vbox.attendre_arret(chantier.nom, 900)
        return chantier.finir(iso, empreinte, {"systeme": "linux", "utilisateur": "forgewright"})
    except BaseException as exc:
        serveur.shutdown()
        erreur = chantier.echec(exc)
        if isinstance(exc, KeyboardInterrupt):
            raise
        raise erreur from None


# --- OPNsense -----------------------------------------------------------------------------------------------------
#
# Installateur interactif piloté au clavier virtuel (mêmes écrans que sous VMware, voir constructeur.construire_opnsense),
# avec une capture de chaque étape. Le système installé télécharge ensuite son script de préparation depuis le petit
# serveur web de ForgeWright (10.0.2.2 vu du NAT), renvoie son journal puis s'éteint.

def construire_opnsense(params: Parametres, vbox: VirtualBox, iso: Path, empreinte: str, mot_de_passe: str,
                        journal, afficher=print) -> Path:
    chantier = Chantier(params, vbox, "opnsense", journal, afficher)
    suivre = chantier.suivre
    captures = params.journaux / f"captures-virtualbox-opnsense-{chantier.version}"
    gabarits = DOSSIER_GABARITS / "opnsense" / "scripts"
    fichiers = {"/preparation.sh": (gabarits / "preparation-virtualbox.sh").read_bytes(),
                "/forgewright-premier-demarrage.py": (gabarits / "forgewright-premier-demarrage.py").read_bytes()}
    serveur = demarrer_serveur("127.0.0.1", fichiers)
    url = f"http://{IP_PC_VUE_DU_NAT}:{serveur.server_port}"
    numero = [0]

    def etape(nom: str, actions: list, attente: float = 3) -> None:
        vbox.jouer(chantier.nom, actions)
        time.sleep(attente)
        numero[0] += 1
        try:
            vbox.capturer(chantier.nom, captures / f"{numero[0]:02d}-{nom}.png")
        except ErreurVirtualBox:  # une capture manquée ne doit pas arrêter la construction
            pass

    journal.info("Modèle VirtualBox opnsense : construction de la version %s depuis %s", chantier.version, iso.name)
    try:
        # 3 Go pendant la construction (l'installateur avertit en dessous) ; les clones reçoivent la mémoire du plan.
        # BIOS comme sous VMware et Proxmox : l'installateur prépare alors un amorçage classique, sans dépendre
        # de l'entrée de démarrage EFI.
        chantier.creer(3072, 12288, "virtio", windows=False, firmware="bios")
        vbox.attacher_dvd(chantier.nom, iso, port=PORT_ISO)
        suivre("==> Démarrage du système d'installation (environ 2 minutes)")
        vbox.demarrer(chantier.nom)
        time.sleep(120)
        etape("connexion-installateur", [("texte", "installer"), ("touche", "entree"), ("attente", 2),
                                         ("texte", "opnsense"), ("touche", "entree")], attente=8)
        suivre("==> Installateur : clavier, puis installation sur disque (UFS)")
        etape("menu-taches", [("touche", "entree")])
        etape("liste-disques", [("touche", "bas"), ("touche", "entree")], attente=5)
        # Sous VirtualBox, le lecteur CD (cd0) est listé avant le disque (ada0) : on descend d'une ligne.
        etape("derniere-chance", [("touche", "bas"), ("touche", "entree")], attente=5)
        etape("copie", [("touche", "entree")], attente=30)
        suivre("==> Copie du système sur le disque (quelques minutes)")
        # Copie plus lente sous VirtualBox que sous VMware (90 % au bout de 4 min) : 8 min avant de taper le mot
        # de passe, sinon il part dans l'écran de progression.
        for minute in range(1, 9):
            time.sleep(60)
            etape(f"copie-{minute}min", [], attente=0)
        etape("mot-de-passe-root", [("touche", "entree"), ("attente", 2),
                                    ("texte", mot_de_passe), ("touche", "entree"), ("attente", 2),
                                    ("texte", mot_de_passe), ("touche", "entree")], attente=5)
        etape("terminer", [("touche", "bas"), ("touche", "entree")], attente=10)

        suivre("==> Redémarrage sur le disque, sans le CD")
        vbox.arreter(chantier.nom, force=True)
        vbox.attendre_arret(chantier.nom, 60)
        vbox.attacher_dvd(chantier.nom, None, port=PORT_ISO)
        vbox.demarrer(chantier.nom)
        time.sleep(150)
        etape("connexion-root", [("texte", "root"), ("touche", "entree"), ("attente", 2),
                                 ("texte", mot_de_passe), ("touche", "entree")], attente=6)
        etape("shell", [("texte", "8"), ("touche", "entree")], attente=3)
        suivre("==> Préparation (Guest Additions, configuration au premier démarrage)")
        etape("preparation", [
            # Tout passe par sh -c : le shell de la console peut être csh, dont la syntaxe diffère.
            ("texte", f"sh -c 'dhclient vtnet0; fetch -o /tmp/p.sh {url}/preparation.sh && env FORGEWRIGHT_URL={url} "
                      f"sh /tmp/p.sh > /tmp/p.log 2>&1; curl -s -T /tmp/p.log {url}/journal; "
                      "grep -q FORGEWRIGHT-OK /tmp/p.log && shutdown -p now'"),
            ("touche", "entree")], attente=10)

        limite = horloge.secondes() + 1800
        while "/journal" not in fichiers:
            if horloge.secondes() > limite:
                raise ErreurConstruction(f"La préparation d'OPNsense n'a pas répondu en 30 minutes (captures dans {captures}).")
            time.sleep(10)
        for ligne in fichiers["/journal"].decode("utf-8", errors="replace").splitlines():
            suivre("    " + ligne)
        if "FORGEWRIGHT-OK" not in fichiers["/journal"].decode("utf-8", errors="replace"):
            raise ErreurConstruction("Échec de la préparation d'OPNsense (journal ci-dessus).")
        serveur.shutdown()
        suivre("==> Attente de l'arrêt")
        vbox.attendre_arret(chantier.nom, 600)
        return chantier.finir(iso, empreinte, {"systeme": "opnsense", "utilisateur": "root"})
    except BaseException as exc:
        serveur.shutdown()
        etape("echec", [], attente=0)
        erreur = chantier.echec(exc)
        if isinstance(exc, KeyboardInterrupt):
            raise
        raise erreur from None


def tester_opnsense(params: Parametres, vbox: VirtualBox, dossier: Path, journal, afficher=print) -> list[str]:
    """Pare-feu : pas de SSH ni de commandes ; le clone doit démarrer, exécuter son script de premier démarrage
    (signal « pret » par propriété invitée) et faire tourner ses Guest Additions (adresse publiée)."""
    infos = json.loads((dossier / "modele.json").read_text(encoding="utf-8"))
    modele, essai = infos["vm"], f"essai-opnsense-{datetime.now():%Y%m%d-%H%M%S}"
    echecs = []
    verifier_vmware_arrete()
    afficher(f"Clone lié d'essai : {essai}")
    vbox.cloner(modele, essai, dossier_essais(params))
    try:
        vbox.demarrer(essai)
        afficher("Démarrage du pare-feu...")
        debut = horloge.secondes()
        etat = ""
        while horloge.secondes() - debut < 600 and etat != "pret" and not etat.startswith("erreur"):
            time.sleep(10)
            etat = vbox.lire_propriete(essai, "etat")
        reussi = etat == "pret"
        afficher(f"  [{' ok ' if reussi else 'ÉCHEC'}] premier démarrage ForgeWright : "
                 + (f"signalé en {horloge.secondes() - debut:.0f} s" if reussi else (etat or "aucun signal en 10 min")))
        if not reussi:
            echecs.append("premier démarrage ForgeWright")
        adresse, limite = "", horloge.secondes() + 120
        while not adresse and horloge.secondes() < limite:
            sortie = vbox.vbox("guestproperty", "get", essai, "/VirtualBox/GuestInfo/Net/0/V4/IP", accepter_echec=True)
            adresse = sortie.split("Value:", 1)[1].strip() if sortie.startswith("Value:") else ""
            if not adresse:
                time.sleep(5)
        afficher(f"  [{' ok ' if adresse else 'ÉCHEC'}] Guest Additions actives : {adresse or 'aucune adresse publiée'}")
        if not adresse:
            echecs.append("Guest Additions actives")
    finally:
        afficher("Suppression du clone d'essai...")
        try:
            vbox.supprimer(essai)
        except ErreurVirtualBox as exc:
            afficher(f"  suppression impossible : {exc}")
    journal.info("Test du modèle VirtualBox %s : %s", modele, "réussi" if not echecs else f"échecs : {echecs}")
    return echecs


# --- Windows ------------------------------------------------------------------------------------------------------

DISQUE_FIGE_APRES = 180      # s sans écriture du journal de la VM après « Port 0 reset »
DISQUE_VIDE_APRES = 600      # s d'installation sans que le disque dépasse 100 Mo : Windows ne le voit pas


def surveiller_installation(chantier: "Chantier", suivre):
    """Enveloppe de suivre(), appelée à chaque essai SSH : arrête tout de suite une installation perdue
    (disque virtuel figé, ou disque jamais écrit) au lieu d'attendre la fin du délai."""
    debut = horloge.secondes()
    journal_vm = chantier.dossier / "Logs" / "VBox.log"

    def afficher(ligne: str) -> None:
        suivre(ligne)
        try:
            if horloge.secondes() - debut > DISQUE_VIDE_APRES and chantier.disque.stat().st_size < 100 * 1024 * 1024:
                chantier.capturer("-disque")
                raise ErreurConstruction("Windows n'écrit rien sur le disque virtuel après "
                                         f"{DISQUE_VIDE_APRES // 60} min : l'installation ne voit pas le disque.")
            fin = journal_vm.read_bytes()[-600:].decode("utf-8", errors="replace").strip().splitlines()
            silence = time.time() - journal_vm.stat().st_mtime
        except OSError:
            return
        recent = " ".join(fin[-3:])
        if ("Port 0 reset" in recent or "Cancelling all active requests" in recent) and silence > DISQUE_FIGE_APRES:
            chantier.capturer("-disque")
            raise ErreurConstruction(f"Disque virtuel figé depuis {silence / 60:.0f} min (« AHCI Port 0 reset » "
                                     "dans le journal de la VM) : construction arrêtée.")
    return afficher


def attendre_windows_pret(port: int, admin: str, cle_privee: str, delai: int, afficher):
    """Comme constructeur.attendre_windows_pret, par la redirection SSH du NAT de VirtualBox."""
    limite = horloge.secondes() + delai
    annonce = False
    while True:
        reste = max(60, int(limite - horloge.secondes()))
        client = connecter("127.0.0.1", admin, reste, cle_privee=cle_privee, port=port, afficher=afficher)
        try:
            if executer(client, COMMANDE_WINDOWS_PRET, 60, afficher=lambda _: None) == 0:
                return client
            if not annonce:
                afficher("  SSH répond, Windows finit son installation")
                annonce = True
        except Exception:  # noqa: BLE001 - Windows redémarre pendant son installation
            afficher("  connexion coupée (Windows redémarre), nouvelle tentative")
        client.close()
        if horloge.secondes() > limite:
            raise ErreurConstruction(f"Windows n'a pas fini de s'installer après {delai // 60} min")
        time.sleep(20)


# Vérifie tout de suite que Windows lit les propriétés invitées (sinon le test du clone
# attendrait 30 min pour rien) : la valeur posée par l'hôte doit être relue dans la VM.
SONDE_WINDOWS = (
    "$ProgressPreference = 'SilentlyContinue'; $v = @(\"$env:SystemRoot\\System32\\VBoxControl.exe\", "
    "'C:\\Program Files\\Oracle\\VirtualBox Guest Additions\\VBoxControl.exe') | "
    "Where-Object { Test-Path $_ } | Select-Object -First 1; "
    "if (-not $v) { Write-Output 'VBoxControl introuvable'; exit 2 }; "
    "$r = & $v --nologo guestproperty get /ForgeWright/sonde; & $v --nologo guestproperty delete /ForgeWright/sonde; "
    "if ($r -match 'Value: ok') { Write-Output \"    ==> Propriétés invitées lues ($v)\"; exit 0 }; "
    "Write-Output \"Lecture impossible : $r\"; exit 1")


def verifier_proprietes_windows(vbox: VirtualBox, nom: str, client, suivre) -> None:
    vbox.definir_proprietes(nom, {"sonde": "ok"})
    code = base64.b64encode(SONDE_WINDOWS.encode("utf-16-le")).decode("ascii")
    commande = f"powershell -NoProfile -EncodedCommand {code}"
    if executer(client, commande, 120, suivre) != 0:
        raise ErreurConstruction("Windows ne lit pas les propriétés invitées de VirtualBox (VBoxControl).")


def construire_windows(params: Parametres, vbox: VirtualBox, modele, iso: Path, empreinte: str, msi_openssh: Path,
                       cle_publique: str, cle_privee: str, mot_de_passe: str, journal, afficher=print) -> Path:
    """Construit une version d'un modèle Windows (winserver2025-core, winserver2025-gui, win11) pour VirtualBox."""
    from forgewright.iso import creer_iso

    cd_additions = additions(vbox)
    chantier = Chantier(params, vbox, modele.nom, journal, afficher)
    suivre = chantier.suivre
    variables = dict(modele.variables)
    gabarits = DOSSIER_GABARITS / "windows"
    client_poste = variables.get("poste_client") == "true"
    admin = variables.get("admin_user", "Administrateur")
    reponses = rendre((gabarits / "autounattend.pkrtpl").read_text(encoding="utf-8"), {
        "build_password": mot_de_passe, "image_index": variables["image_index"], "admin_user": admin,
        "poste_client": client_poste, "connexion_auto": not client_poste, "pilotes_virtio": ""})
    journal.info("Modèle VirtualBox %s : construction de la version %s depuis %s", modele.nom, chantier.version,
                 iso.name)
    try:
        chantier.creer(4096, 61440, "82540EM", windows=True, controleur="sata")
        config = creer_iso(chantier.dossier / "config.iso", {
            "autounattend.xml": reponses.encode("utf-8"),
            "forgewright-ssh.ps1": (gabarits / "scripts" / "forgewright-ssh.ps1").read_bytes(),
            "openssh.msi": msi_openssh,
            "forgewright.pub": (cle_publique + "\n").encode("ascii"),
        }, volume="FW_CONFIG")
        vbox.attacher_dvd(chantier.nom, iso, port=PORT_ISO)
        vbox.attacher_dvd(chantier.nom, config, port=PORT_CONFIG)
        vbox.attacher_dvd(chantier.nom, "vide", port=PORT_ADDITIONS)
        suivre("==> Démarrage de la VM (sans interface)")
        vbox.demarrer(chantier.nom)
        time.sleep(2)
        # « Appuyez sur une touche pour démarrer à partir du CD » : tabulation, sans effet si la fenêtre
        # d'installation est déjà ouverte (voir constructeur.construire_windows).
        vbox.jouer(chantier.nom, [("touche", "tab"), ("attente", 1)] * 20)
        chantier.capturer("-demarrage")
        suivre("==> Installation de Windows (10 à 20 minutes)")
        try:
            client = attendre_windows_pret(chantier.port_ssh, admin, cle_privee, 5400,
                                            surveiller_installation(chantier, suivre))
        except Exception:
            chantier.capturer("-installation")
            raise
        suivre("==> Connecté en SSH, installation de Windows terminée")

        suivre("==> Guest Additions de VirtualBox")
        vbox.attacher_dvd(chantier.nom, cd_additions, port=PORT_ADDITIONS)
        time.sleep(5)
        envoyer_windows(client, (gabarits / "scripts" / "outils-virtualbox.ps1").read_bytes(),
                        r"C:\Windows\Temp\outils-virtualbox.ps1")
        if executer(client, r"powershell -NoProfile -ExecutionPolicy Bypass -File C:\Windows\Temp\outils-virtualbox.ps1",
                    1800, suivre) != 0:
            raise ErreurConstruction("Échec de l'installation des Guest Additions")
        executer(client, "shutdown /r /t 5", 60, afficher=lambda _: None)
        suivre("==> Redémarrage")
        client.close()
        time.sleep(45)
        client = connecter("127.0.0.1", admin, 1200, cle_privee=cle_privee, port=chantier.port_ssh)
        verifier_proprietes_windows(vbox, chantier.nom, client, suivre)

        preparer_windows(client, admin, cle_publique, client_poste, "virtualbox", suivre)
        suivre("==> Scellement (sysprep)")
        try:
            client.exec_command(
                "$a = New-ScheduledTaskAction -Execute powershell.exe -Argument '-NoProfile -ExecutionPolicy Bypass "
                "-File C:\\ForgeWright\\scellement.ps1'; "
                "$p = New-ScheduledTaskPrincipal -UserId 'S-1-5-18' -LogonType ServiceAccount -RunLevel Highest; "
                "Register-ScheduledTask -TaskName ForgeWrightScellement -Action $a -Principal $p -Force | Out-Null; "
                "Start-ScheduledTask -TaskName ForgeWrightScellement")
            time.sleep(10)
        finally:
            client.close()
        chantier.attendre_scellement()
        return chantier.finir(iso, empreinte, {"systeme": "windows", "utilisateur": admin})
    except BaseException as exc:
        erreur = chantier.echec(exc)
        if isinstance(exc, KeyboardInterrupt):
            raise
        raise erreur from None


# --- Tests sur un clone d'essai ------------------------------------------------------------------------------------

def tester(params: Parametres, vbox: VirtualBox, dossier: Path, journal, afficher=print) -> list[str]:
    """Clone lié d'essai : configuration par propriétés invitées, puis contrôles par les Guest Additions.
    Renvoie la liste des contrôles en échec (vide si tout va bien)."""
    from forgewright.coffre import generer_mot_de_passe

    infos = json.loads((dossier / "modele.json").read_text(encoding="utf-8"))
    if infos.get("systeme") == "opnsense":
        return tester_opnsense(params, vbox, dossier, journal, afficher)
    windows = infos.get("systeme") == "windows"
    modele, essai = infos["vm"], f"essai-{infos['modele']}-{datetime.now():%Y%m%d-%H%M%S}"
    utilisateur = infos.get("utilisateur", "forgewright")
    mdp = generer_mot_de_passe(16)
    nom_machine = "ESSAI-VBOX" if windows else "essai-deb"
    echecs = []
    verifier_vmware_arrete()
    afficher(f"Clone lié d'essai : {essai}")
    debut = horloge.secondes()
    vbox.cloner(modele, essai, dossier_essais(params))
    afficher(f"  créé en {horloge.secondes() - debut:.1f} s")
    try:
        vbox.definir_proprietes(essai, {"nom": nom_machine, "mdp": mdp})
        vbox.demarrer(essai)
        afficher("Premier démarrage (configuration par les propriétés invitées"
                 + (", Windows termine sa personnalisation : quelques minutes)..." if windows else ")..."))
        vbox.attendre_propriete(essai, "etat", "pret", 1800 if windows else 600)
        time.sleep(20 if windows else 10)  # service des Guest Additions prêt à lancer des commandes

        def controle(libelle: str, programme: str, *arguments: str, attendu: str = "") -> None:
            try:
                code, sortie = vbox.executer(essai, utilisateur, mdp, programme, *arguments, delai=120)
            except ErreurVirtualBox as exc:
                code, sortie = -1, str(exc)
            reussi = code == 0 and attendu.lower() in sortie.lower()
            afficher(f"  [{' ok ' if reussi else 'ÉCHEC'}] {libelle}" + ("" if reussi else f" : {sortie[-200:]}"))
            if not reussi:
                echecs.append(libelle)

        if windows:
            ps = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
            controle("nom de la machine", r"C:\Windows\System32\hostname.exe", attendu=nom_machine)
            controle("sysprep effectué", ps, "-NoProfile", "-Command",
                     "(Get-ItemProperty HKLM:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Setup\\State).ImageState",
                     attendu="IMAGE_STATE_COMPLETE")
            controle("Guest Additions actives", ps, "-NoProfile", "-Command", "(Get-Service VBoxService).Status",
                     attendu="Running")
            controle("serveur SSH actif", ps, "-NoProfile", "-Command", "(Get-Service sshd).Status", attendu="Running")
            controle("accès Internet (NAT)", ps, "-NoProfile", "-Command",
                     "(Resolve-DnsName www.microsoft.com -ErrorAction Stop | Select-Object -First 1).Name",
                     attendu="microsoft")
        else:
            controle("nom de la machine", "/usr/bin/hostname", attendu=nom_machine)
            controle("Guest Additions actives", "/usr/bin/systemctl", "is-active", "vboxadd-service", attendu="active")
            controle("accès Internet (NAT)", "/usr/bin/getent", "hosts", "deb.debian.org")
            controle("SSH par clé uniquement", "/usr/bin/grep", "-q", "PasswordAuthentication no",
                     "/etc/ssh/sshd_config.d/10-forgewright.conf")
        if vbox.lire_propriete(essai, "mdp"):
            echecs.append("mot de passe encore lisible dans les propriétés invitées")
            afficher("  [ÉCHEC] mot de passe encore lisible dans les propriétés invitées")
    finally:
        afficher("Suppression du clone d'essai...")
        try:
            vbox.supprimer(essai)
        except ErreurVirtualBox as exc:
            afficher(f"  suppression impossible : {exc}")
    journal.info("Test du modèle VirtualBox %s : %s", modele, "réussi" if not echecs else f"échecs : {echecs}")
    return echecs


tester_debian = tester  # nom de l'étape 1, gardé pour la commande modele-debian
