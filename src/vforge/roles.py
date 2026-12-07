"""Rôles des machines d'un lab : forêt AD, DNS, DHCP, jonction au domaine.

Tout passe par les VMware Tools (copie du script dans la machine, exécution avec le
mot de passe du lab, récupération de son journal) : aucun accès réseau n'est
nécessaire depuis l'hôte, les zones restent isolées.

Ordre : contrôleurs de domaine (forêt, redémarrage, attente du domaine, DNS vers
Internet), puis serveurs DHCP, puis jonction des membres au domaine. Chaque rôle
appliqué est noté dans l'état du lab : un nouveau déploiement ne le refait pas.
"""

from __future__ import annotations

import time
from logging import Logger
from pathlib import Path

from vforge.modeles import CATALOGUE
from vforge.plan import Plan, VMPlanifiee
from vforge.vmware import ErreurVMware, VMware

DOSSIER_ROLES = Path(__file__).parent / "gabarits" / "roles"
POWERSHELL = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
# Dossier présent dans tous les modèles Windows (créé à leur construction) : la copie
# d'un fichier par les VMware Tools échoue si le dossier cible n'existe pas.
DOSSIER_INVITE = r"C:\VForge"


class ErreurRole(Exception):
    pass


class Executant:
    """Lance les scripts de rôle dans une machine Windows du lab."""

    def __init__(self, vmware: VMware, vmx: Path, utilisateur: str, mot_de_passe: str, journaux: Path,
                 afficher=print):
        self.vmware, self.vmx, self.utilisateur, self.mot_de_passe = vmware, vmx, utilisateur, mot_de_passe
        self.journaux, self.afficher = journaux, afficher

    def commande(self, programme: str, *arguments: str, delai: int = 120) -> bool:
        return self.vmware.executer_invite(self.vmx, self.utilisateur, self.mot_de_passe, programme,
                                           *arguments, delai=delai)

    def script(self, nom: str, *arguments: str, delai: int = 1800, redemarre: bool = False) -> None:
        """Copie et lance un script de rôle. redemarre : le script programme un redémarrage,
        son journal sera récupéré plus tard (recuperer_journal), une fois la machine revenue."""
        cible = f"{DOSSIER_INVITE}\\role-{nom}.ps1"
        try:
            self.vmware.copier_vers_invite(self.vmx, self.utilisateur, self.mot_de_passe,
                                           DOSSIER_ROLES / f"{nom}.ps1", cible)
        except ErreurVMware as exc:
            raise ErreurRole(f"Rôle {nom} : copie du script dans {self.vmx.stem} impossible ({exc})") from None
        reussi = self.commande(POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", cible,
                               *arguments, delai=delai)
        if reussi and redemarre:
            return
        lignes = self.recuperer_journal(nom)
        if not reussi:
            detail = next((l for l in lignes if l.startswith("ERREUR")), "voir le journal")
            raise ErreurRole(f"Rôle {nom} en échec : {detail} ({self.journaux / f'role-{nom}.log'})")

    def recuperer_journal(self, nom: str) -> list[str]:
        journal = self.journaux / f"role-{nom}.log"
        lignes: list[str] = []
        if self.vmware.copier_depuis_invite(self.vmx, self.utilisateur, self.mot_de_passe,
                                            f"{DOSSIER_INVITE}\\role-{nom}.log", journal):
            texte = journal.read_text(encoding="utf-8-sig", errors="replace")
            lignes = [l for l in texte.splitlines() if l.startswith(("==>", "ERREUR", "Déjà"))]
            for ligne in lignes:
                self.afficher(f"      {ligne}")
        return lignes

    def attendre(self, controle: tuple[str, ...] = (), delai: int = 1200) -> None:
        """Attend la machine (après un redémarrage qu'elle a programmé) et qu'un contrôle réussisse."""
        time.sleep(60)
        limite = time.monotonic() + delai
        controle = controle or (r"C:\Windows\System32\cmd.exe", "/c", "exit 0")
        while not self.commande(*controle, delai=60):
            if time.monotonic() > limite:
                raise ErreurRole(f"{self.vmx.stem} ne répond pas après son redémarrage ({delai // 60} min).")
            time.sleep(15)


def _executant(vmware, etat, vm: VMPlanifiee, utilisateur: str, mot_de_passe: str, dossier: Path, afficher):
    return Executant(vmware, Path(etat["machines"][vm.nom]["vmx"]), utilisateur, mot_de_passe,
                     dossier / vm.nom, afficher)


def appliquer(plan: Plan, etat: dict, mot_de_passe: str, dossier: Path, journal: Logger,
              vmware: VMware | None = None, afficher=print, enregistrer=lambda: None) -> None:
    vmware = vmware or VMware()
    windows = [vm for vm in plan.vms if vm.nom in etat["machines"] and CATALOGUE[vm.modele].systeme == "windows"]

    def fait(vm, role):
        return role in etat["machines"][vm.nom].setdefault("roles", [])

    def noter(vm, role):
        etat["machines"][vm.nom]["roles"].append(role)
        journal.info("Lab %s : rôle %s appliqué sur %s", plan.lab, role, vm.nom)
        enregistrer()

    admin_domaine = f"{plan.netbios}\\Administrateur"
    controleurs = [vm for vm in windows if "ad-foret" in vm.roles]
    for vm in controleurs:
        if fait(vm, "ad-foret"):
            continue
        afficher(f"  {vm.nom} : forêt Active Directory {plan.domaine} (10 à 15 minutes)")
        local = _executant(vmware, etat, vm, "Administrateur", mot_de_passe, dossier, afficher)
        local.script("ad-foret", "-Domaine", plan.domaine, "-Netbios", plan.netbios, "-Mdp", mot_de_passe,
                     redemarre=True)
        afficher(f"  {vm.nom} : redémarrage, puis attente du domaine")
        domaine = _executant(vmware, etat, vm, admin_domaine, mot_de_passe, dossier, afficher)
        domaine.attendre((POWERSHELL, "-NoProfile", "-Command", "Get-ADDomain -ErrorAction Stop | Out-Null"),
                         delai=1800)
        domaine.recuperer_journal("ad-foret")
        domaine.script("ad-apres", "-Passerelle", vm.passerelle)
        noter(vm, "ad-foret")

    for vm in windows:
        if vm.nom not in plan.etendues or "dhcp" not in vm.roles or fait(vm, "dhcp"):
            continue
        afficher(f"  {vm.nom} : serveur DHCP ({', '.join(e[0] for e in plan.etendues[vm.nom])})")
        utilisateur = admin_domaine if "ad-foret" in vm.roles else "Administrateur"
        etendues = ";".join("|".join(e) for e in plan.etendues[vm.nom])
        _executant(vmware, etat, vm, utilisateur, mot_de_passe, dossier, afficher).script(
            "dhcp", "-Domaine", plan.domaine, "-Adresse", vm.cartes[0].adresse.split("/")[0],
            "-Dns", vm.dns or vm.cartes[0].adresse.split("/")[0], "-Etendues", etendues)
        noter(vm, "dhcp")

    for vm in plan.vms:
        if not vm.domaine or vm.nom not in etat["machines"] or fait(vm, "domaine"):
            continue
        if CATALOGUE[vm.modele].systeme != "windows":
            afficher(f"  {vm.nom} : jonction au domaine des machines Linux pas encore prise en charge")
            continue
        if not controleurs:
            raise ErreurRole(f"{vm.nom} : jonction demandée mais aucun contrôleur de domaine dans le lab.")
        afficher(f"  {vm.nom} : jonction au domaine {plan.domaine}")
        membre = _executant(vmware, etat, vm, "Administrateur", mot_de_passe, dossier, afficher)
        membre.script("jonction", "-Domaine", plan.domaine, "-Netbios", plan.netbios, "-Mdp", mot_de_passe,
                      redemarre=True)
        membre.attendre((POWERSHELL, "-NoProfile", "-Command",
                         "if (-not (Get-CimInstance Win32_ComputerSystem).PartOfDomain) { exit 1 }"))
        membre.recuperer_journal("jonction")
        noter(vm, "domaine")
