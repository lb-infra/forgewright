"""Pilote Oracle VirtualBox, par l'outil officiel VBoxManage (signé par Oracle).

Mêmes principes que sous VMware : les VM d'un lab sont des clones liés d'un modèle (un instantané
« forgewright-base » du modèle, dont chaque clone ne stocke que les différences). La VM reçoit sa
configuration par des propriétés invitées (/ForgeWright/nom, /ForgeWright/ip...), l'équivalent des
variables guestinfo de VMware, lues dans la VM par les Guest Additions (VBoxControl), sans réseau.

L'Extension Pack de VirtualBox (licence distincte) n'est pas nécessaire : clavier virtuel et captures
d'écran passent par VBoxManage controlvm, les commandes dans la VM par VBoxManage guestcontrol.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from forgewright.processus import SANS_FENETRE
from forgewright import horloge

INSTANTANE_BASE = "forgewright-base"
VERROUILLEE = "tried to lock the machine"
PAS_PRET = "guest execution service is not ready"
DELAI_SERVICE = 120
PREFIXE_PROPRIETES = "/ForgeWright/"
# Codes clavier (jeu 1) appui puis relâchement, pour les touches que keyboardputstring ne sait pas taper.
CODES_TOUCHES = {"entree": ["1c", "9c"], "echap": ["01", "81"], "tab": ["0f", "8f"], "espace": ["39", "b9"],
                 "bas": ["e0", "50", "e0", "d0"], "haut": ["e0", "48", "e0", "c8"],
                 "gauche": ["e0", "4b", "e0", "cb"], "droite": ["e0", "4d", "e0", "cd"]}


class ErreurVirtualBox(Exception):
    """Erreur renvoyée par VBoxManage, ou délai dépassé."""


def trouver_vboxmanage() -> Path | None:
    """VBoxManage : dossier d'installation (variable posée par l'installateur Windows), sinon le PATH."""
    candidats = []
    if os.name == "nt":
        dossier = os.environ.get("VBOX_MSI_INSTALL_PATH") or os.environ.get("VBOX_INSTALL_PATH")
        if dossier:
            candidats.append(Path(dossier) / "VBoxManage.exe")
        candidats.append(Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Oracle" / "VirtualBox"
                         / "VBoxManage.exe")
    for candidat in candidats:
        if candidat.exists():
            return candidat
    trouve = shutil.which("VBoxManage") or shutil.which("vboxmanage")
    return Path(trouve) if trouve else None


def iso_guest_additions(vboxmanage: Path) -> Path | None:
    """ISO des Guest Additions livré avec VirtualBox (Windows : à côté de VBoxManage ; Linux : additions/)."""
    for candidat in (vboxmanage.parent / "VBoxGuestAdditions.iso",
                     Path("/usr/lib/virtualbox/additions/VBoxGuestAdditions.iso"),
                     Path("/usr/share/virtualbox/VBoxGuestAdditions.iso")):
        if candidat.exists():
            return candidat
    return None


def lire_machine(texte: str) -> dict[str, str]:
    """Sortie de « showvminfo --machinereadable » : cle="valeur" par ligne."""
    valeurs = {}
    for ligne in texte.splitlines():
        if "=" in ligne:
            cle, valeur = ligne.split("=", 1)
            valeurs[cle.strip().strip('"')] = valeur.strip().strip('"')
    return valeurs


def occupee(etat: str) -> bool:
    """VirtualBox travaille sur la VM (instantané, démarrage...) : il refuse tout arrêt jusqu'à la fin."""
    return "snapshot" in etat or etat in ("saving", "restoring", "starting", "stopping")


ETEINTE = ("poweroff", "aborted", "saved", "aborted-saved")


class VirtualBox:
    def __init__(self, vboxmanage: Path | None = None, executer=None) -> None:
        chemin = vboxmanage or trouver_vboxmanage()
        if not chemin:
            raise ErreurVirtualBox("VBoxManage introuvable : VirtualBox est-il installé ? "
                                   "(https://www.virtualbox.org/wiki/Downloads)")
        self.vboxmanage = str(chemin)
        self._executer = executer or self._lancer

    # --- Appel de VBoxManage -------------------------------------------------------------------------

    def _lancer(self, commande: list[str], delai: int) -> tuple[int, str]:
        # Sortie dans un fichier et non un tube : startvm lance un processus qui hériterait du tube (voir vmware.py).
        with tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace") as sortie:
            try:
                resultat = subprocess.run(commande, stdin=subprocess.DEVNULL, stdout=sortie,
                                          stderr=subprocess.STDOUT, timeout=delai, **SANS_FENETRE)
            except subprocess.TimeoutExpired:
                return -1, f"pas de réponse après {delai} s"
            sortie.seek(0)
            return resultat.returncode, sortie.read().strip()

    def vbox(self, *arguments: str, delai: int = 120, accepter_echec: bool = False) -> str:
        code, sortie = self._executer([self.vboxmanage, "-q", *arguments], delai)
        if code != 0 and not accepter_echec:
            raise ErreurVirtualBox(f"VBoxManage {arguments[0]} : {sortie[-600:] or 'échec'}")
        return sortie

    # --- Informations ----------------------------------------------------------------------------------

    def version(self) -> str:
        return self.vbox("--version").splitlines()[-1].strip()

    def infos_hote(self) -> dict[str, str]:
        valeurs = {}
        for ligne in self.vbox("list", "hostinfo").splitlines():
            if ":" in ligne:
                cle, valeur = ligne.split(":", 1)
                valeurs[cle.strip()] = valeur.strip()
        return valeurs

    def vms(self) -> list[str]:
        """Noms des VM enregistrées."""
        return [l.split('"')[1] for l in self.vbox("list", "vms").splitlines() if l.startswith('"')]

    def vms_uuid(self) -> dict[str, str]:
        """{identifiant : nom} des VM enregistrées (l'identifiant ne change pas si la VM est renommée)."""
        return {l.rsplit("{", 1)[1].rstrip("} "): l.split('"')[1]
                for l in self.vbox("list", "vms").splitlines() if l.startswith('"') and "{" in l}

    def en_marche(self) -> list[str]:
        return [l.split('"')[1] for l in self.vbox("list", "runningvms").splitlines() if l.startswith('"')]

    def machine(self, nom: str) -> dict[str, str]:
        for essai in range(10):
            try:
                return lire_machine(self.vbox("showvminfo", nom, "--machinereadable"))
            except ErreurVirtualBox as exc:   # VM en train de s'ouvrir : VirtualBox la réserve quelques secondes
                if VERROUILLEE not in str(exc) or essai == 9:
                    raise
                time.sleep(2)

    def etat(self, nom: str) -> str:
        """running, poweroff, saved, paused, aborted..."""
        return self.machine(nom).get("VMState", "")

    def disques(self) -> list[dict[str, str]]:
        """Disques connus de VirtualBox : UUID, Parent UUID, State, Location..."""
        disques = []
        for bloc in re.split(r"\n\s*\n", self.vbox("list", "hdds")):
            valeurs = {c.strip(): v.strip() for c, v in (l.split(":", 1) for l in bloc.splitlines() if ":" in l)}
            if "UUID" in valeurs:
                disques.append(valeurs)
        return disques

    def reparer(self, nom: str, dossier: Path, afficher=print) -> None:
        """Rend à VirtualBox une VM de ce dossier qu'il ne sait plus ouvrir. Deux causes traitées : VM sortie de sa
        liste (réinscrite), ou disque d'instantané effacé mais resté dans sa liste (PC coupé au mauvais moment). Seule la
        liste de VirtualBox change : aucun fichier n'est effacé."""
        fichier = next(iter(sorted(dossier.rglob(f"{nom}.vbox"))), None)
        if fichier is None:
            raise ErreurVirtualBox(f"les fichiers de {nom} n'existent plus : supprime l'infra, puis recrée-la")
        for _ in range(10):   # un disque fantôme peut en cacher un autre
            if nom in self.vms():
                return
            cause = self._refus(fichier)
            if cause is None:
                afficher("  VM absente de la liste de VirtualBox : réinscription")
                self.vbox("registervm", str(fichier))
                continue
            disques = self.disques()
            parents = {d.get("Parent UUID") for d in disques}
            fantome = next((d for d in disques if d["UUID"] not in parents and d.get("Location")
                            and Path(d["Location"]).is_relative_to(fichier.parent) and not Path(d["Location"]).exists()), None)
            if fantome is None:
                raise ErreurVirtualBox(f"VirtualBox refuse d'ouvrir {nom}, et ce cas n'est pas réparable automatiquement : {cause}")
            afficher(f"  Disque effacé mais encore dans la liste de VirtualBox : {Path(fantome['Location']).name}, retiré de la liste")
            self.vbox("closemedium", "disk", fantome["UUID"])
            time.sleep(2)   # VirtualBox relit la VM
        raise ErreurVirtualBox(f"{nom} reste refusée par VirtualBox malgré la réparation")

    def _refus(self, fichier: Path) -> str | None:
        """Raison donnée par VirtualBox pour une VM « inaccessible » de ce fichier ; None si elle n'est pas dans sa liste."""
        for ligne in self.vbox("list", "vms").splitlines():
            if not ligne.startswith('"<inaccessible>"'):
                continue
            detail = self.vbox("showvminfo", ligne.rsplit("{", 1)[1].rstrip("} "), accepter_echec=True)
            chemin = next((l.split(":", 1)[1].strip() for l in detail.splitlines() if l.startswith("Config file:")), "")
            if chemin and os.path.normcase(chemin) == os.path.normcase(str(fichier)):
                return " ".join(detail.partition("Access error details:")[2].split())[:400] or "raison inconnue"
        return None

    # --- Création ----------------------------------------------------------------------------------------

    def creer_vm(self, nom: str, type_os: str, dossier_parent: Path) -> Path:
        """Crée et enregistre une VM ; renvoie son dossier (dossier_parent / nom)."""
        dossier_parent.mkdir(parents=True, exist_ok=True)
        self.vbox("createvm", "--name", nom, "--ostype", type_os, "--basefolder", str(dossier_parent), "--register")
        return dossier_parent / nom

    def regler(self, nom: str, *options: str) -> None:
        self.vbox("modifyvm", nom, *options)

    def creer_disque(self, chemin: Path, taille_mo: int) -> None:
        self.vbox("createmedium", "disk", "--filename", str(chemin), "--size", str(taille_mo), "--format", "VDI")

    def ajouter_controleur(self, nom: str, controleur: str = "SATA", ports: int = 4, cache_hote: bool = True) -> None:
        # Sans cache de l'hôte pour Windows (réglage par défaut de VirtualBox, E/S asynchrones) : avec le cache,
        # l'installation de Windows 11 se fige sur « AHCI#0: Port 0 reset » (disque sans réponse pour la VM).
        self.vbox("storagectl", nom, "--name", controleur, "--add", "sata", "--controller", "IntelAhci",
                  "--portcount", str(ports), "--hostiocache", "on" if cache_hote else "off")

    def ajouter_controleur_nvme(self, nom: str, controleur: str = "NVMe") -> None:
        """Contrôleur NVMe : disque de Windows 11 (Debian reste sur SATA, NVMe s'y figeait au redémarrage)."""
        self.vbox("storagectl", nom, "--name", controleur, "--add", "pcie", "--controller", "NVMe",
                  "--portcount", "1", "--hostiocache", "off")

    def ajouter_controleur_sas(self, nom: str, controleur: str = "SAS") -> None:
        """Contrôleur LSI Logic SAS : disque de Windows 11 (pilote intégré à Windows), à la place de SATA (AHCI)
        sur lequel l'installation de Windows 11 se fige (« AHCI#0: Port 0 reset »)."""
        self.vbox("storagectl", nom, "--name", controleur, "--add", "sas", "--controller", "LSILogicSAS",
                  "--portcount", "1", "--hostiocache", "off")

    def attacher_disque(self, nom: str, disque: Path, port: int = 0, controleur: str = "SATA",
                        discard: bool = True) -> None:
        # discard + nonrotational : la VM signale les blocs libérés (TRIM), le compactage les récupère.
        # Sans discard pour Windows : chaque TRIM d'un bloc VDI entier déplace des blocs dans le fichier,
        # et les rafales de TRIM de l'installation de Windows 11 figent le disque (« AHCI Port 0 reset »).
        self.vbox("storageattach", nom, "--storagectl", controleur, "--port", str(port), "--device", "0",
                  "--type", "hdd", "--medium", str(disque), "--discard", "on" if discard else "off",
                  "--nonrotational", "on")

    def attacher_dvd(self, nom: str, iso: Path | None | str, port: int, controleur: str = "SATA") -> None:
        """Insère un ISO dans le lecteur du port indiqué ; iso=None retire le lecteur (sans erreur s'il n'y en a
        déjà plus), "vide" laisse un lecteur sans disque (où l'on pourra insérer un ISO VM allumée)."""
        medium = "emptydrive" if iso == "vide" else str(iso) if iso else "none"
        self.vbox("storageattach", nom, "--storagectl", controleur, "--port", str(port), "--device", "0",
                  "--type", "dvddrive", "--medium", medium, accepter_echec=iso is None)

    def compacter(self, disque: Path) -> None:
        self.vbox("modifymedium", "disk", str(disque), "--compact", delai=3600)

    # --- Marche et arrêt ---------------------------------------------------------------------------------

    def demarrer(self, nom: str, visible: bool = False) -> None:
        """Démarre la VM : fenêtre détachable (« separate ») si visible, sinon en arrière-plan (« headless »).
        Une VM « separate » tourne indépendamment de sa fenêtre : la fermer ne l'éteint pas, et le gestionnaire
        de VirtualBox peut la rouvrir (bouton Afficher)."""
        self.vbox("startvm", nom, "--type", "separate" if visible else "headless", delai=180)

    def attendre_disponible(self, nom: str, delai: int = 120, afficher=None) -> None:
        """Attend la fin d'un instantané ou d'un changement d'état : d'ici là, VirtualBox refuse tout arrêt."""
        limite, dit = horloge.secondes() + delai, False
        while True:
            etat = self.etat(nom)
            if not occupee(etat):
                return
            if horloge.secondes() > limite:
                raise ErreurVirtualBox(f"{nom} : VirtualBox est encore occupé par un instantané (état « {etat} ») et refuse d'arrêter "
                                       "la VM. Réessaie dans quelques minutes ; si rien ne change, redémarre le PC.")
            if afficher and not dit:
                afficher(f"  ... {nom} : VirtualBox termine un instantané, l'arrêt suivra")
                dit = True
            time.sleep(5)

    def systeme_demarre(self, nom: str) -> bool:
        """Le système de la VM a chargé ses Guest Additions : une VM figée au démarrage n'arrive jamais jusque-là."""
        try:
            if self.machine(nom).get("GuestAdditionsRunLevel", "0") != "0":
                return True
        except ErreurVirtualBox:
            return False   # simple surveillance : une lecture refusée ne doit jamais faire échouer l'action en cours
        return self.vbox("guestproperty", "get", nom, "/VirtualBox/GuestInfo/OS/Product", accepter_echec=True).startswith("Value:")

    def arreter(self, nom: str, force: bool = False, afficher=None) -> None:
        self.attendre_disponible(nom, afficher=afficher)
        if self.etat(nom) not in ("running", "paused", "stuck"):
            return
        self.vbox("controlvm", nom, "poweroff" if force else "acpipowerbutton", delai=120)

    def attendre_arret(self, nom: str, delai: int, eteindre_ensuite: bool = False, afficher=None, insister: bool = False) -> None:
        """insister : après « arreter », appuie à nouveau sur le bouton d'alimentation toutes les 20 s. Un système qui
        démarre encore n'écoute pas ce bouton, et l'appui est perdu (constaté : Debian à la 19e seconde, 3 min d'attente
        pour rien). Une fois l'arrêt commencé, un appui de plus est sans effet."""
        debut = horloge.secondes()
        limite, prochain, appui = debut + delai, debut + 15, debut + 20
        while horloge.secondes() < limite:
            if self.etat(nom) in ETEINTE:
                return
            if afficher and horloge.secondes() >= prochain:
                afficher(f"  ... {nom} s'éteint encore ({horloge.secondes() - debut:.0f} s)")
                prochain += 15
            if insister and horloge.secondes() >= appui:
                self.vbox("controlvm", nom, "acpipowerbutton", accepter_echec=True)   # elle vient peut-être de s'éteindre
                appui += 20
            time.sleep(5)
        if eteindre_ensuite:
            if afficher:
                afficher(f"  ! {nom} ne répond pas après {delai} s : arrêt forcé")
            self.arreter(nom, force=True)
            for _ in range(12):   # annoncer « arrêtée » seulement si c'est vrai
                if self.etat(nom) in ETEINTE:
                    return
                time.sleep(5)
            raise ErreurVirtualBox(f"{nom} : même l'arrêt forcé n'a pas marché (état « {self.etat(nom)} »)")
        raise ErreurVirtualBox(f"{nom} ne s'est pas éteinte en {delai // 60} min")

    # --- Clavier et écran (sans Extension Pack) ------------------------------------------------------------

    def taper(self, nom: str, texte: str, morceau: int = 12) -> None:
        """Tape du texte (clavier QWERTY, comme GRUB et l'installateur) par petits morceaux : envoyé d'un bloc,
        un long texte peut perdre des caractères si la VM lit son clavier moins vite qu'on ne le remplit."""
        for debut in range(0, len(texte), morceau):
            self.vbox("controlvm", nom, "keyboardputstring", texte[debut:debut + morceau])
            time.sleep(0.15)

    def touche(self, nom: str, touche: str) -> None:
        self.vbox("controlvm", nom, "keyboardputscancode", *CODES_TOUCHES[touche])

    def jouer(self, nom: str, actions: list[tuple]) -> None:
        """Même format que vnc.ClientVNC.jouer : ("texte", "..."), ("touche", "entree"), ("attente", 3)."""
        for action, valeur in actions:
            if action == "texte":
                self.taper(nom, valeur)
            elif action == "touche":
                self.touche(nom, valeur)
            elif action == "attente":
                time.sleep(valeur)

    def capturer(self, nom: str, destination: Path) -> None:
        destination.parent.mkdir(parents=True, exist_ok=True)
        self.vbox("controlvm", nom, "screenshotpng", str(destination))

    # --- Propriétés invitées (configuration des clones) ------------------------------------------------------

    def definir_proprietes(self, nom: str, valeurs: dict[str, str]) -> None:
        for cle, valeur in valeurs.items():
            self.vbox("guestproperty", "set", nom, PREFIXE_PROPRIETES + cle, valeur)

    def lire_propriete(self, nom: str, cle: str) -> str:
        """Valeur d'une propriété invitée, "" si elle n'existe pas."""
        sortie = self.vbox("guestproperty", "get", nom, PREFIXE_PROPRIETES + cle, accepter_echec=True)
        return sortie.split("Value:", 1)[1].strip() if sortie.startswith("Value:") else ""

    def attendre_propriete(self, nom: str, cle: str, attendue: str, delai: int) -> None:
        limite = horloge.secondes() + delai
        while horloge.secondes() < limite:
            if self.lire_propriete(nom, cle) == attendue:
                return
            if self.etat(nom) in ("poweroff", "aborted"):
                raise ErreurVirtualBox(f"{nom} s'est arrêtée avant d'être prête")
            time.sleep(5)
        raise ErreurVirtualBox(f"{nom} : pas prête après {delai // 60} min (propriété {cle})")

    # --- Commandes dans la VM (Guest Additions) --------------------------------------------------------------

    @staticmethod
    def identite(utilisateur: str, mot_de_passe: str) -> list[str]:
        """Options d'identité de guestcontrol ; « DOMAINE\\compte » devient --domain DOMAINE --username compte
        (Windows ouvre la session d'un compte du domaine, pas d'un compte local du même nom)."""
        options = ["--password", mot_de_passe]
        if "\\" in utilisateur:
            domaine, compte = utilisateur.split("\\", 1)
            return ["--username", compte, "--domain", domaine, *options]
        return ["--username", utilisateur, *options]

    def _invite(self, commande: list[str], delai: int) -> tuple[int, str]:
        """guestcontrol, relancé tant que le service de la VM n'est pas prêt : il démarre après le reste du système, et
        une VM peut se dire prête une seconde avant lui. Rien n'a été exécuté dans ce cas : relancer est sans risque."""
        limite = horloge.secondes() + DELAI_SERVICE
        while True:
            code, sortie = self._executer(commande, delai)
            if code == 0 or PAS_PRET not in sortie or horloge.secondes() > limite:
                return code, sortie
            time.sleep(3)

    def executer(self, nom: str, utilisateur: str, mot_de_passe: str, programme: str, *arguments: str,
                 delai: int = 300) -> tuple[int, str]:
        """Lance un programme dans la VM et renvoie (code de sortie, sortie)."""
        commande = [self.vboxmanage, "-q", "guestcontrol", nom, "run", "--exe", programme,
                    *self.identite(utilisateur, mot_de_passe), "--timeout", str(delai * 1000),
                    "--wait-stdout", "--wait-stderr", "--", *arguments]  # après « -- » : les arguments seuls
        return self._invite(commande, delai + 30)

    def copier_vers(self, nom: str, utilisateur: str, mot_de_passe: str, source: Path, cible: str) -> None:
        """Copie un fichier du PC vers la VM sous le chemin complet cible (nom de fichier compris).
        VirtualBox 7.2 : « copyto <source> <destination> » ; --target-directory y désigne la destination
        elle-même, d'où l'erreur « already exists and is a directory » avec un dossier."""
        taille_mo = source.stat().st_size / 1024**2
        code, sortie = self._invite([self.vboxmanage, "-q", "guestcontrol", nom, "copyto",
                                     *self.identite(utilisateur, mot_de_passe), str(source), cible], int(120 + 2 * taille_mo))
        if code != 0:
            raise ErreurVirtualBox(f"VBoxManage guestcontrol : {sortie[-400:] or 'échec'}")

    def copier_depuis(self, nom: str, utilisateur: str, mot_de_passe: str, source: str, cible: Path) -> bool:
        """Copie un fichier de la VM vers le PC (cible : chemin complet) ; False si impossible."""
        cible.parent.mkdir(parents=True, exist_ok=True)
        cible.unlink(missing_ok=True)  # pas de faux succès avec une copie d'un passage précédent
        self._invite([self.vboxmanage, "-q", "guestcontrol", nom, "copyfrom", *self.identite(utilisateur, mot_de_passe),
                      source, str(cible)], 120)
        return cible.exists()

    # --- Instantanés et clones ---------------------------------------------------------------------------------

    def instantanes(self, nom: str) -> list[str]:
        sortie = self.vbox("snapshot", nom, "list", "--machinereadable", accepter_echec=True)
        return [v for c, v in lire_machine(sortie).items() if c.startswith("SnapshotName")]

    def prendre_instantane_eteinte(self, nom: str, etiquette: str) -> None:
        """VM éteinte à l'instant : VirtualBox peut la garder verrouillée quelques secondes, d'où les nouveaux essais."""
        for essai in range(6):
            try:
                self.vbox("snapshot", nom, "take", etiquette, delai=600)
                return
            except ErreurVirtualBox:
                if essai == 5:
                    raise
                time.sleep(5)

    def assurer_instantane_base(self, nom: str) -> None:
        if INSTANTANE_BASE not in self.instantanes(nom):
            self.vbox("snapshot", nom, "take", INSTANTANE_BASE, delai=600)

    def cloner(self, modele: str, nom: str, dossier_parent: Path) -> None:
        """Clone lié depuis l'instantané de base du modèle, enregistré sous dossier_parent / nom."""
        if nom in self.vms():
            raise ErreurVirtualBox(f"Une VM VirtualBox porte déjà ce nom : {nom}")
        dossier_parent.mkdir(parents=True, exist_ok=True)
        self.vbox("clonevm", modele, "--snapshot", INSTANTANE_BASE, "--options", "link", "--name", nom,
                  "--basefolder", str(dossier_parent), "--register", delai=600)

    def ranger(self, nom: str, groupe: str, dossier_parent: Path) -> None:
        """Range la VM dans un groupe du gestionnaire de VirtualBox (un dossier par infrastructure).

        Changer de groupe peut faire déplacer le dossier de la VM par VirtualBox (sous-dossier du nom du
        groupe) : la VM est alors replacée dans dossier_parent, pour que les fichiers restent rangés par lab.
        """
        self.vbox("modifyvm", nom, "--groups", groupe, accepter_echec=True)
        fichier = Path(self.machine(nom).get("CfgFile", ""))
        if fichier.name and fichier.parent.parent.resolve() != dossier_parent.resolve():
            self.vbox("movevm", nom, "--type", "basic", "--folder", str(dossier_parent), accepter_echec=True, delai=600)

    def supprimer(self, nom: str) -> None:
        """Arrête puis supprime la VM et ses disques propres (un modèle garde les siens tant qu'un clone en dépend)."""
        if nom not in self.vms():
            return
        self.arreter(nom, force=True)
        self.attendre_arret(nom, 60, eteindre_ensuite=True)
        self.vbox("unregistervm", nom, "--delete", delai=600)
