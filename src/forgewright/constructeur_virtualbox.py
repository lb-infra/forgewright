"""Construction et test des modèles ForgeWright sous Oracle VirtualBox.

Même déroulé que sous VMware (constructeur.py), avec les outils de VirtualBox :
1. VM créée par VBoxManage (disque VDI, carte réseau NAT avec redirection SSH vers 127.0.0.1) ;
2. démarrage sans interface ; la commande d'installation est tapée au clavier virtuel (controlvm
   keyboardputstring), la préconfiguration est servie par un petit serveur web local, que la VM joint par
   l'adresse 10.0.2.2 du NAT de VirtualBox (le PC lui-même) ;
3. préparation par SSH : mises à jour, Guest Additions (compilées depuis le CD livré avec VirtualBox),
   clé SSH de ForgeWright, configuration des clones au premier démarrage ;
4. scellement, arrêt, retrait des CD, compactage du disque, instantané de base pour les clones liés.

Les modèles VirtualBox vivent à part des modèles VMware : <racine>/virtualbox/modeles/<modèle>/<version>.
"""

from __future__ import annotations

import json
import shlex
import socket
import time
from datetime import datetime
from pathlib import Path

from forgewright import __version__, horloge
from forgewright.config import Parametres
from forgewright.constructeur import (DOSSIER_GABARITS, ErreurConstruction, connecter, demarrer_serveur,
                                      executer, rendre)
from forgewright.virtualbox import ErreurVirtualBox, VirtualBox, iso_guest_additions

IP_PC_VUE_DU_NAT = "10.0.2.2"  # le PC, vu d'une VM en NAT VirtualBox (redirigé vers 127.0.0.1)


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


def construire_debian(params: Parametres, vbox: VirtualBox, iso: Path, empreinte: str, cle_publique: str,
                      mot_de_passe: str, journal, afficher=print) -> Path:
    """Construit une version du modèle debian13 pour VirtualBox et renvoie son dossier."""
    verifier_vmware_arrete()
    additions = iso_guest_additions(Path(vbox.vboxmanage))
    if not additions:
        raise ErreurConstruction("CD des Guest Additions introuvable dans le dossier de VirtualBox : réinstaller "
                                 "VirtualBox en gardant les options par défaut.")
    version = datetime.now().strftime("%Y%m%d-%H%M")
    nom = nom_vm_modele("debian13", version)
    parent = dossier_modeles(params) / "debian13"
    if (parent / version).exists() or nom in vbox.vms():
        raise ErreurConstruction(f"La version {version} existe déjà : attendre une minute et relancer.")
    params.journaux.mkdir(parents=True, exist_ok=True)
    journal_construction = params.journaux / f"construction-virtualbox-debian13-{version}.log"

    def suivre(ligne: str) -> None:
        horodatee = f"{datetime.now():%H:%M:%S} {ligne}"
        afficher(horodatee)
        with journal_construction.open("a", encoding="utf-8") as fichier:
            fichier.write(horodatee + "\n")

    gabarits = DOSSIER_GABARITS / "debian13"
    # Disque en SATA (/dev/sda) : le contrôleur NVMe de VirtualBox peut se figer au redémarrage de fin d'installation.
    preseed = rendre((gabarits / "preseed.pkrtpl").read_text(encoding="utf-8"),
                     {"build_password": mot_de_passe, "disque": "/dev/sda"})
    serveur = demarrer_serveur("127.0.0.1", {"/preseed.cfg": preseed.encode("utf-8")})
    port_ssh = port_local_libre()
    debut = datetime.now()
    journal.info("Modèle VirtualBox debian13 : construction de la version %s depuis %s", version, iso.name)
    dossier = parent / nom
    disque = dossier / "disk.vdi"
    try:
        suivre("==> Création de la VM et du disque virtuel")
        dossier = vbox.creer_vm(nom, "Debian12_64", parent)
        vbox.regler(nom, "--memory", "2048", "--cpus", "2", "--firmware", "efi", "--rtc-use-utc", "on",
                    "--graphicscontroller", "vmsvga", "--vram", "16", "--audio-enabled", "off",
                    # localhostreachable : depuis VirtualBox 7, la VM ne joint plus le PC (10.0.2.2 -> 127.0.0.1)
                    # sans cette option ; il lui faut la préconfiguration servie par le PC.
                    "--nic1", "nat", "--nic-type1", "virtio", "--nat-localhostreachable1", "on",
                    "--nat-pf1", f"ssh,tcp,127.0.0.1,{port_ssh},,22",
                    "--boot1", "disk", "--boot2", "dvd", "--boot3", "none", "--boot4", "none")
        disque = dossier / "disk.vdi"
        vbox.creer_disque(disque, 20480)
        vbox.ajouter_controleur(nom)
        vbox.attacher_disque(nom, disque, port=0)
        vbox.attacher_dvd(nom, iso, port=1)
        # Lecteur des Guest Additions vide pendant l'installation : l'installateur Debian prendrait ce second CD
        # pour une source de paquets et échouerait à configurer APT. Le CD est inséré après l'installation.
        vbox.attacher_dvd(nom, "vide", port=2)
        suivre("==> Démarrage de la VM (sans interface)")
        vbox.demarrer(nom)
        time.sleep(12)  # menu GRUB du CD
        suivre("==> Commande d'installation tapée dans la VM")
        url = f"http://{IP_PC_VUE_DU_NAT}:{serveur.server_port}/preseed.cfg"
        vbox.jouer(nom, [
            ("texte", "c"), ("attente", 3),
            ("texte", f"linux /install.amd/vmlinuz auto=true priority=critical url={url} "
                      "locale=fr_FR.UTF-8 keymap=fr hostname=debian13 domain= interface=auto --- quiet"),
            ("touche", "entree"), ("attente", 1),
            ("texte", "initrd /install.amd/initrd.gz"), ("touche", "entree"), ("attente", 1),
            ("texte", "boot"), ("touche", "entree"),
        ])
        vbox.capturer(nom, params.journaux / f"ecran-virtualbox-debian13-{version}-demarrage.png")
        suivre("==> Installation de Debian (environ 5 à 10 minutes)")
        client = connecter("127.0.0.1", "forgewright", 3600, mot_de_passe=mot_de_passe, port=port_ssh,
                           afficher=suivre)
        serveur.shutdown()
        suivre("==> Connecté en SSH, préparation (CD des Guest Additions inséré)")
        vbox.attacher_dvd(nom, additions, port=2)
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
        suivre("==> Attente de l'arrêt (scellement)")
        vbox.attendre_arret(nom, 900)
        suivre("==> Retrait des CD et de la redirection SSH, compactage du disque")
        vbox.attacher_dvd(nom, None, port=1)
        vbox.attacher_dvd(nom, None, port=2)
        vbox.regler(nom, "--nat-pf1", "delete", "ssh", "--nat-localhostreachable1", "off")
        vbox.compacter(disque)
        vbox.assurer_instantane_base(nom)
    except BaseException as exc:
        serveur.shutdown()
        suivre("Échec ou interruption : arrêt de la VM et suppression de la construction inachevée")
        try:
            if nom in vbox.en_marche():
                vbox.capturer(nom, params.journaux / f"ecran-virtualbox-debian13-{version}.png")
            vbox.supprimer(nom)
        except Exception:  # noqa: BLE001 - le nettoyage ne doit jamais masquer l'erreur d'origine
            pass
        if isinstance(exc, KeyboardInterrupt):
            raise
        journal.error("Modèle VirtualBox debian13 : échec de la construction : %s", exc)
        raise ErreurConstruction(f"{exc} Détails : {journal_construction}") from None

    duree = datetime.now() - debut
    from forgewright.modeles import IDENTIFIANTS
    infos = {"modele": "debian13", "version": version, "hyperviseur": "virtualbox", "vm": nom,
             "date": datetime.now().isoformat(timespec="seconds"),
             "duree_minutes": round(duree.total_seconds() / 60, 1), "iso": iso.name, "empreinte": empreinte,
             "systeme": "linux", "utilisateur": "forgewright", "virtualbox": vbox.version(),
             "constructeur": "forgewright", "forgewright": __version__, "identifiants": IDENTIFIANTS}
    (dossier / "modele.json").write_text(json.dumps(infos, indent=2, ensure_ascii=False), encoding="utf-8")
    journal.info("Modèle VirtualBox debian13 : version %s construite en %.0f min", version,
                 duree.total_seconds() / 60)
    suivre(f"==> Modèle prêt : {nom} ({duree.total_seconds() / 60:.0f} min)")
    return dossier


def tester_debian(params: Parametres, vbox: VirtualBox, dossier: Path, journal, afficher=print) -> list[str]:
    """Clone lié d'essai : configuration par propriétés invitées, puis contrôles par les Guest Additions.
    Renvoie la liste des contrôles en échec (vide si tout va bien)."""
    from forgewright.constructeur import mot_de_passe_vnc  # 8 caractères aléatoires, suffisant pour un essai

    infos = json.loads((dossier / "modele.json").read_text(encoding="utf-8"))
    modele, essai = infos["vm"], f"essai-debian13-{datetime.now():%Y%m%d-%H%M%S}"
    mdp = "Essai-" + mot_de_passe_vnc()
    echecs = []
    verifier_vmware_arrete()
    afficher(f"Clone lié d'essai : {essai}")
    debut = horloge.secondes()
    vbox.cloner(modele, essai, dossier_essais(params))
    afficher(f"  créé en {horloge.secondes() - debut:.1f} s")
    try:
        vbox.definir_proprietes(essai, {"nom": "essai-deb", "mdp": mdp})
        vbox.demarrer(essai)
        afficher("Premier démarrage (configuration par les propriétés invitées)...")
        vbox.attendre_propriete(essai, "etat", "pret", 600)
        time.sleep(10)  # service des Guest Additions prêt à lancer des commandes

        def controle(libelle: str, programme: str, *arguments: str, attendu: str = "") -> None:
            try:
                code, sortie = vbox.executer(essai, "forgewright", mdp, programme, *arguments, delai=60)
            except ErreurVirtualBox as exc:
                code, sortie = -1, str(exc)
            reussi = code == 0 and attendu in sortie
            afficher(f"  [{' ok ' if reussi else 'ÉCHEC'}] {libelle}" + ("" if reussi else f" : {sortie[-200:]}"))
            if not reussi:
                echecs.append(libelle)

        controle("nom de la machine", "/usr/bin/hostname", attendu="essai-deb")
        controle("Guest Additions actives", "/usr/bin/systemctl", "is-active", "vboxadd-service", attendu="active")
        if vbox.lire_propriete(essai, "mdp"):
            echecs.append("mot de passe encore lisible dans les propriétés invitées")
            afficher("  [ÉCHEC] mot de passe encore lisible dans les propriétés invitées")
        controle("accès Internet (NAT)", "/usr/bin/getent", "hosts", "deb.debian.org")
        controle("SSH par clé uniquement", "/usr/bin/grep", "-q", "PasswordAuthentication no",
                 "/etc/ssh/sshd_config.d/10-forgewright.conf")
    finally:
        afficher("Suppression du clone d'essai...")
        try:
            vbox.supprimer(essai)
        except ErreurVirtualBox as exc:
            afficher(f"  suppression impossible : {exc}")
    journal.info("Test du modèle VirtualBox %s : %s", modele, "réussi" if not echecs else f"échecs : {echecs}")
    return echecs
