"""Rôles des machines d'un lab : forêt AD, DNS, DHCP, jonction au domaine.

Tout passe par les VMware Tools (copie du script dans la machine, exécution avec le
mot de passe du lab, récupération de son journal) : aucun accès réseau n'est
nécessaire depuis l'hôte, les zones restent isolées.

Ordre : contrôleurs de domaine (forêt, redémarrage, attente du domaine, DNS vers
Internet), puis serveurs DHCP, puis jonction des membres au domaine. Chaque rôle
appliqué est noté dans l'état du lab : un nouveau déploiement ne le refait pas.
"""

from __future__ import annotations

import shlex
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


# Services web qui reçoivent un alias DNS à leur nom (glpi.<domaine>...).
ALIAS_WEB = ("glpi", "nextcloud")


class Executant:
    """Lance les scripts de rôle dans une machine du lab (Windows : PowerShell ; Linux : sh avec sudo)."""

    def __init__(self, vmware: VMware, vmx: Path, utilisateur: str, mot_de_passe: str, journaux: Path,
                 afficher=print, linux: bool = False):
        self.vmware, self.vmx, self.utilisateur, self.mot_de_passe = vmware, vmx, utilisateur, mot_de_passe
        self.journaux, self.afficher, self.linux = journaux, afficher, linux

    def deposer(self, source: Path, cible: str) -> None:
        try:
            self.vmware.copier_vers_invite(self.vmx, self.utilisateur, self.mot_de_passe, source, cible)
        except ErreurVMware as exc:
            raise ErreurRole(f"Copie de {source.name} dans {self.vmx.stem} impossible ({exc})") from None

    def script_linux(self, nom: str, delai: int = 3600) -> None:
        cible = f"/tmp/role-{nom}.sh"
        self.deposer(DOSSIER_ROLES / f"{nom}.sh", cible)
        reussi = self.commande("/bin/sh", "-c", f"sudo sh {cible} > /tmp/role-{nom}.log 2>&1", delai=delai)
        journal = self.journaux / f"role-{nom}.log"
        lignes: list[str] = []
        if self.vmware.copier_depuis_invite(self.vmx, self.utilisateur, self.mot_de_passe,
                                            f"/tmp/role-{nom}.log", journal):
            lignes = [l for l in journal.read_text(encoding="utf-8", errors="replace").splitlines()
                      if l.startswith(("==>", "Déjà"))]
            for ligne in lignes:
                self.afficher(f"      {ligne}")
        if not reussi:
            fin = journal.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-1:] if journal.exists() else []
            raise ErreurRole(f"Rôle {nom} en échec : {fin[0] if fin else 'voir le journal'} ({journal})")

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
    linux = CATALOGUE[vm.modele].systeme == "linux"
    return Executant(vmware, Path(etat["machines"][vm.nom]["vmx"]), "vforge" if linux else utilisateur,
                     mot_de_passe, dossier / vm.nom, afficher, linux=linux)


def base_dn(domaine: str) -> str:
    return ",".join(f"DC={partie}" for partie in domaine.split("."))


def appliquer(plan: Plan, etat: dict, mot_de_passe: str, dossier: Path, journal: Logger,
              vmware: VMware | None = None, afficher=print, enregistrer=lambda: None,
              secret=lambda nom: "", paquet=lambda nom: None) -> None:
    """secret(nom) : mot de passe gardé dans le coffre (créé au besoin) ;
    paquet(nom) : archive vérifiée du dépôt (ex. « glpi »)."""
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

    # --- Services --------------------------------------------------------------
    controleur = controleurs[0] if controleurs else None

    def sur_controleur(nom, *arguments):
        _executant(vmware, etat, controleur, admin_domaine, mot_de_passe, dossier, afficher).script(nom, *arguments)

    services = [vm for vm in plan.vms if vm.nom in etat["machines"] and vm.services]
    if controleur and not fait(controleur, "dns-lab"):
        fixes = [vm for vm in plan.vms if vm.modele != "opnsense" and vm is not controleur
                 and vm.cartes[0].adresse != "dhcp"]
        alias = [f"{service}={vm.nom}" for vm in services for service in vm.services if service in ALIAS_WEB]
        afficher(f"  {controleur.nom} : enregistrements DNS du lab")
        sur_controleur("dns", "-Domaine", plan.domaine,
                       "-Enregistrements", ";".join(f"{vm.nom}={vm.cartes[0].adresse.split('/')[0]}" for vm in fixes),
                       "-Alias", ";".join(alias))
        noter(controleur, "dns-lab")

    for vm in services:
        if "glpi" not in vm.services or fait(vm, "glpi"):
            continue
        if CATALOGUE[vm.modele].systeme != "linux":
            raise ErreurRole(f"{vm.nom} : GLPI est déployé sur Debian dans VForge.")
        archive = paquet("glpi")
        compte = "svc-glpi"
        mdp_ldap = secret(compte)
        if controleur:
            afficher(f"  {controleur.nom} : compte de service {compte} (lecture de l'annuaire pour GLPI)")
            sur_controleur("compte-service", "-Nom", compte, "-Mdp", mdp_ldap,
                           "-Description", "VForge : lecture de l'annuaire par GLPI")
        afficher(f"  {vm.nom} : GLPI {archive.stem.removeprefix('glpi-')} (5 à 10 minutes)")
        executant = _executant(vmware, etat, vm, "vforge", mot_de_passe, dossier, afficher)
        executant.deposer(archive, f"/tmp/{archive.name}")
        parametres = dossier / vm.nom / "role-glpi.env"
        parametres.parent.mkdir(parents=True, exist_ok=True)
        valeurs = {"VERSION": archive.stem.removeprefix("glpi-"), "ARCHIVE": f"/tmp/{archive.name}",
                   "MDP_ADMIN": mot_de_passe, "DOMAINE": plan.domaine, "BASEDN": base_dn(plan.domaine),
                   "DC": controleur.cartes[0].adresse.split("/")[0] if controleur else "",
                   "COMPTE_LDAP": compte, "MDP_LDAP": mdp_ldap, "NOM_WEB": f"glpi.{plan.domaine}"}
        parametres.write_text("".join(f"{cle}={shlex.quote(valeur)}\n" for cle, valeur in valeurs.items()),
                              encoding="utf-8", newline="\n")
        try:
            executant.deposer(parametres, "/tmp/role-glpi.env")
        finally:
            parametres.unlink()  # contient des mots de passe : jamais laissé sur le disque de l'hôte
        executant.script_linux("glpi")
        noter(vm, "glpi")
