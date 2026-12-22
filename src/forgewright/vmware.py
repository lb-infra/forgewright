"""Pilote VMware Workstation, par l'outil officiel vmrun (signé par VMware).

Les VM sont des clones liés d'un modèle : le clone ne stocke que ses
différences avec un instantané du modèle, d'où une création en quelques
secondes et quelques Mo sur le disque. Le modèle ne doit donc jamais être
modifié ni supprimé tant qu'un clone en dépend.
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
from forgewright.diagnostic import trouver_vmrun
from forgewright import horloge

INSTANTANE_BASE = "forgewright-base"
BAUX_WINDOWS = Path(r"C:\ProgramData\VMware\vmnetdhcp.leases")


def fichiers_baux_dhcp() -> list[Path]:
    """Fichiers de baux du serveur DHCP intégré à VMware (réseaux NAT et privés)."""
    if os.name == "nt":
        return [BAUX_WINDOWS] if BAUX_WINDOWS.exists() else []
    return sorted(Path("/etc/vmware").glob("vmnet*/dhcpd/dhcpd.leases"))


def mac_de_la_vm(vmx: Path) -> str | None:
    """Adresse MAC de la première carte réseau, telle que VMware l'a générée au démarrage."""
    if not vmx.exists():
        return None
    valeurs = {}
    for ligne in vmx.read_text(encoding="utf-8", errors="replace").splitlines():
        if "=" in ligne:
            cle, valeur = ligne.split("=", 1)
            valeurs[cle.strip().lower()] = valeur.strip().strip('"').lower()
    return valeurs.get("ethernet0.generatedaddress") or valeurs.get("ethernet0.address")


def ip_par_bail(mac: str, fichiers: list[Path]) -> str | None:
    """Dernière adresse attribuée à cette MAC par le DHCP de VMware."""
    meilleure, debut_max = None, ""
    for fichier in fichiers:
        texte = fichier.read_text(encoding="utf-8", errors="replace")
        for ip, corps in re.findall(r"lease\s+([\d.]+)\s*\{(.*?)\}", texte, flags=re.S):
            if f"hardware ethernet {mac};" not in corps.lower():
                continue
            debut = re.search(r"starts\s+\d\s+([\d/: ]+);", corps)
            cle = debut.group(1) if debut else ""
            if cle >= debut_max:
                meilleure, debut_max = ip, cle
    return meilleure


class ErreurVMware(Exception):
    """Erreur renvoyée par vmrun ou délai dépassé."""


def encoder_vmx(valeur: str) -> str:
    """Encodage des valeurs de .vmx : « | » -> |7C, « " » -> |22 (format des fichiers de configuration VMware)."""
    return valeur.replace("|", "|7C").replace('"', "|22")


class VMware:
    def __init__(self, vmrun: Path | None = None) -> None:
        chemin = vmrun or trouver_vmrun()
        if not chemin:
            raise ErreurVMware("vmrun introuvable : VMware Workstation est-il installé ?")
        self.vmrun = str(chemin)

    def _vmrun(self, *arguments: str, delai: int = 120) -> str:
        commande = [self.vmrun, "-T", "ws", *arguments]
        # Nom de l'opération pour les messages (après les identifiants -gu/-gp éventuels).
        operation = arguments[4] if arguments[:1] == ("-gu",) and len(arguments) > 4 else arguments[0]
        # La sortie passe par un fichier temporaire et non par un tube : au
        # démarrage, vmrun lance le processus de la VM, qui hérite des tubes et
        # les garderait ouverts, ce qui bloquerait la lecture indéfiniment.
        with tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace") as sortie_fichier:
            try:
                resultat = subprocess.run(commande, stdin=subprocess.DEVNULL, stdout=sortie_fichier,
                                          stderr=subprocess.STDOUT, timeout=delai, **SANS_FENETRE)
            except subprocess.TimeoutExpired:
                raise ErreurVMware(f"vmrun {operation} : pas de réponse après {delai} s") from None
            sortie_fichier.seek(0)
            sortie = sortie_fichier.read().strip()
        if resultat.returncode != 0 or sortie.startswith("Error"):
            raise ErreurVMware(f"vmrun {operation} : {sortie or 'échec'}")
        return sortie

    def en_marche(self) -> list[Path]:
        lignes = self._vmrun("list").splitlines()[1:]
        return [Path(ligne.strip()) for ligne in lignes if ligne.strip()]

    def instantanes(self, vmx: Path) -> list[str]:
        return [l.strip() for l in self._vmrun("listSnapshots", str(vmx)).splitlines()[1:] if l.strip()]

    def assurer_instantane_base(self, vmx: Path) -> None:
        """Crée l'instantané du modèle dont dépendent les clones liés, s'il manque."""
        if INSTANTANE_BASE not in self.instantanes(vmx):
            self._vmrun("snapshot", str(vmx), INSTANTANE_BASE)

    def prendre_instantane(self, vmx: Path, nom: str) -> None:
        """Instantané d'une VM ; allumée, sa mémoire est enregistrée (reprise sans redémarrage)."""
        self._vmrun("snapshot", str(vmx), nom, delai=600)

    def restaurer_instantane(self, vmx: Path, nom: str) -> None:
        self._vmrun("revertToSnapshot", str(vmx), nom, delai=600)

    def supprimer_instantane(self, vmx: Path, nom: str) -> None:
        self._vmrun("deleteSnapshot", str(vmx), nom, delai=600)

    def cloner(self, modele_vmx: Path, clone_vmx: Path, nom: str) -> None:
        if clone_vmx.exists():
            raise ErreurVMware(f"Une VM existe déjà : {clone_vmx}")
        clone_vmx.parent.mkdir(parents=True, exist_ok=True)
        self._vmrun("clone", str(modele_vmx), str(clone_vmx), "linked",
                    f"-snapshot={INSTANTANE_BASE}", f"-cloneName={nom}")

    @staticmethod
    def definir_guestinfo(vmx: Path, valeurs: dict[str, str]) -> None:
        """Ajoute des variables guestinfo au .vmx (VM éteinte), lues par la VM au démarrage."""
        lignes = [l for l in vmx.read_text(encoding="utf-8").splitlines()
                  if not any(l.lower().startswith(f"guestinfo.{cle}".lower()) for cle in valeurs)]
        # Dans un .vmx, « | » introduit un code hexadécimal (|22 = guillemet) : « |10 » deviendrait un caractère
        # de contrôle. On encode donc « | » et « " » comme VMware, pour que la VM lise la valeur exacte.
        lignes += [f'guestinfo.{cle} = "{encoder_vmx(valeur)}"' for cle, valeur in valeurs.items()]
        vmx.write_text("\n".join(lignes) + "\n", encoding="utf-8")

    @staticmethod
    def retirer_guestinfo(vmx: Path, cles: list[str]) -> bool:
        """Retire des variables guestinfo du .vmx (VM éteinte). Vrai si une ligne a été retirée."""
        texte = vmx.read_text(encoding="utf-8")
        lignes = [l for l in texte.splitlines()
                  if not any(l.strip().lower().startswith(f"guestinfo.{cle}".lower()) for cle in cles)]
        if len(lignes) == len(texte.splitlines()):
            return False
        vmx.write_text("\n".join(lignes) + "\n", encoding="utf-8")
        return True

    def lire_variable_invite(self, vmx: Path, nom: str) -> str:
        """Variable guestinfo posée par la VM elle-même (vide si absente ou illisible)."""
        try:
            return self._vmrun("readVariable", str(vmx), "guestVar", nom, delai=30)
        except ErreurVMware:
            return ""

    def executer_invite(self, vmx: Path, utilisateur: str, mot_de_passe: str, programme: str,
                        *arguments: str, delai: int = 60) -> bool:
        """Lance un programme dans la VM (VMware Tools) ; vrai s'il se termine avec le code 0."""
        try:
            self._vmrun("-gu", utilisateur, "-gp", mot_de_passe, "runProgramInGuest", str(vmx),
                        programme, *arguments, delai=delai)
            return True
        except ErreurVMware:
            return False

    def copier_vers_invite(self, vmx: Path, utilisateur: str, mot_de_passe: str, source: Path, cible: str) -> None:
        # Délai selon la taille : les VMware Tools copient parfois à moins de 1 Mo/s (archive Nextcloud : 240 Mo).
        taille_mo = source.stat().st_size / 1024**2 if source.exists() else 0
        self._vmrun("-gu", utilisateur, "-gp", mot_de_passe, "CopyFileFromHostToGuest", str(vmx),
                    str(source), cible, delai=int(120 + 2 * taille_mo))

    def copier_depuis_invite(self, vmx: Path, utilisateur: str, mot_de_passe: str, source: str, cible: Path) -> bool:
        try:
            self._vmrun("-gu", utilisateur, "-gp", mot_de_passe, "CopyFileFromGuestToHost", str(vmx),
                        source, str(cible), delai=120)
            return True
        except ErreurVMware:
            return False

    def demarrer(self, vmx: Path, interface: bool = False) -> None:
        self._vmrun("start", str(vmx), "gui" if interface else "nogui", delai=180)

    def adresse_ip(self, vmx: Path, delai: int = 300, afficher=lambda _: None) -> str:
        """Attend l'adresse IP de la VM.

        Deux sources : les outils VMware de la VM (vmrun getGuestIPAddress), et à
        défaut le serveur DHCP de VMware, en cherchant le bail de la MAC de la VM.
        """
        debut = horloge.secondes()
        limite = debut + delai
        prochain = debut + 30
        derniere_erreur = ""
        while horloge.secondes() < limite:
            if horloge.secondes() >= prochain:
                afficher(f"  toujours en attente de l'adresse IP ({horloge.secondes() - debut:.0f} s)"
                         + (f" - vmrun : {derniere_erreur}" if derniere_erreur else ""))
                prochain += 30
            try:
                ip = self._vmrun("getGuestIPAddress", str(vmx), delai=30)
                if re.fullmatch(r"\d+\.\d+\.\d+\.\d+", ip):
                    return ip
            except ErreurVMware as exc:
                derniere_erreur = str(exc)
            mac = mac_de_la_vm(vmx)
            ip = ip_par_bail(mac, fichiers_baux_dhcp()) if mac else None
            if ip:
                afficher(f"  adresse trouvée par le DHCP de VMware (MAC {mac})"
                         + (f" - vmrun : {derniere_erreur}" if derniere_erreur else ""))
                return ip
            time.sleep(3)
        raise ErreurVMware(f"Pas d'adresse IP pour {vmx.name} après {delai} s ({derniere_erreur})")

    def arreter(self, vmx: Path, force: bool = False) -> None:
        self._vmrun("stop", str(vmx), "hard" if force else "soft", delai=180)

    def supprimer(self, vmx: Path, racine_autorisee: Path | None = None) -> None:
        """Supprime la VM et ses fichiers.

        Si vmrun refuse (VM encore ouverte dans l'interface de VMware, droits),
        et seulement si la VM est éteinte et rangée sous racine_autorisee, son
        dossier est supprimé directement.
        """
        try:
            if vmx in self.en_marche():
                self.arreter(vmx, force=True)
            self._vmrun("deleteVM", str(vmx), delai=180)
        except ErreurVMware as exc:
            if vmx in self.en_marche():
                raise ErreurVMware(f"{exc}. Fermer la VM dans VMware Workstation puis relancer.") from None
            if racine_autorisee is None or racine_autorisee.resolve() not in vmx.resolve().parents:
                raise
            shutil.rmtree(vmx.parent)
        dossier = vmx.parent
        if dossier.exists() and not any(dossier.iterdir()):
            dossier.rmdir()
