"""Rôles des machines d'un lab : forêt AD, DNS, DHCP, jonction au domaine.

Tout passe par les VMware Tools (copie du script dans la machine, exécution avec le
mot de passe du lab, récupération de son journal) : aucun accès réseau n'est
nécessaire depuis l'hôte, les zones restent isolées.

Ordre : contrôleurs de domaine (forêt, redémarrage, attente du domaine, DNS vers
Internet), puis serveurs DHCP, puis jonction des membres au domaine. Chaque rôle
appliqué est noté dans l'état du lab : un nouveau déploiement ne le refait pas.
"""

from __future__ import annotations

import hashlib

import shlex
import time
from logging import Logger
from pathlib import Path

from forgewright import annuaire, pki
from forgewright.coffre import generer_mot_de_passe
from forgewright.modeles import CATALOGUE, systeme_de
from forgewright.plan import Plan, VMPlanifiee
from forgewright.topologie import APPLICATIONS_BDD
from forgewright.vmware import ErreurVMware, VMware
from forgewright import horloge

DOSSIER_ROLES = Path(__file__).parent / "gabarits" / "roles"
POWERSHELL = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
# Dossier présent dans tous les modèles Windows (créé à leur construction) : la copie
# d'un fichier par les VMware Tools échoue si le dossier cible n'existe pas.
DOSSIER_INVITE = r"C:\ForgeWright"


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
        limite = horloge.secondes() + delai
        controle = controle or (r"C:\Windows\System32\cmd.exe", "/c", "exit 0")
        while not self.commande(*controle, delai=60):
            if horloge.secondes() > limite:
                raise ErreurRole(f"{self.vmx.stem} ne répond pas après son redémarrage ({delai // 60} min).")
            time.sleep(15)


TAILLE_STOCKAGE_PROXMOX_MO = 80 * 1024  # disque dynamique : n'occupe sur le PC que ce que les VM écrivent


def ajouter_disque_proxmox(vmware: VMware, vmx: Path, afficher=print) -> bool:
    """Ajoute un second disque (stockage des VM de Proxmox) s'il manque. Renvoie True si la machine a redémarré."""
    from forgewright.constructeur import creer_disque
    from forgewright.lab import regler_vmx

    if "nvme0:1.present" in vmx.read_text(encoding="utf-8", errors="replace").lower():
        return False
    afficher(f"  {vmx.stem} : ajout d'un disque de {TAILLE_STOCKAGE_PROXMOX_MO // 1024} Go pour les VM (arrêt, ajout, redémarrage)")
    vmware.arreter(vmx)
    creer_disque(vmware, vmx.parent / "stockage-vm.vmdk", TAILLE_STOCKAGE_PROXMOX_MO)
    regler_vmx(vmx, {"nvme0:1.present": "TRUE", "nvme0:1.fileName": "stockage-vm.vmdk"})
    vmware.demarrer(vmx)
    return True


def redemarrer_linux(executant: "Executant") -> None:
    """Redémarre une machine Linux et attend que les VMware Tools répondent de nouveau."""
    executant.commande("/bin/sh", "-c", "sudo systemctl reboot", delai=30)  # la connexion se coupe : sans importance
    executant.attendre(controle=("/bin/true",), delai=900)


def _executant(vmware, etat, vm: VMPlanifiee, utilisateur: str, mot_de_passe: str, dossier: Path, afficher,
               fabrique=None):
    """Exécutant d'une machine : VMware Tools par défaut ; fabrique(vm, utilisateur) pour un autre hyperviseur
    (Proxmox : agent invité QEMU), avec les mêmes méthodes."""
    if fabrique:
        return fabrique(vm, utilisateur)
    linux = systeme_de(vm.modele) == "linux"
    return Executant(vmware, Path(etat["machines"][vm.nom]["vmx"]), "forgewright" if linux else utilisateur,
                     mot_de_passe, dossier / vm.nom, afficher, linux=linux)


def base_dn(domaine: str) -> str:
    return ",".join(f"DC={partie}" for partie in domaine.split("."))


def appliquer(plan: Plan, etat: dict, mot_de_passe: str, dossier: Path, journal: Logger,
              vmware: VMware | None = None, afficher=print, enregistrer=lambda: None,
              secret=lambda nom: "", paquet=lambda nom: None, ac=lambda: ("", ""),
              garder_secret=lambda nom, valeur: None, fabrique=None) -> None:
    """secret(nom) : mot de passe gardé dans le coffre (créé au besoin) ;
    paquet(nom) : archive vérifiée du dépôt (ex. « glpi ») ;
    ac() : (clé, certificat) PEM de l'autorité de certification du lab (créée au besoin)."""
    vmware = vmware or (None if fabrique else VMware())
    windows = [vm for vm in plan.vms if vm.nom in etat["machines"] and systeme_de(vm.modele) == "windows"]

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
        local = _executant(vmware, etat, vm, "Administrateur", mot_de_passe, dossier, afficher, fabrique)
        local.script("ad-foret", "-Domaine", plan.domaine, "-Netbios", plan.netbios, "-Mdp", mot_de_passe,
                     redemarre=True)
        afficher(f"  {vm.nom} : redémarrage, puis attente du domaine")
        domaine = _executant(vmware, etat, vm, admin_domaine, mot_de_passe, dossier, afficher, fabrique)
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
        _executant(vmware, etat, vm, utilisateur, mot_de_passe, dossier, afficher, fabrique).script(
            "dhcp", "-Domaine", plan.domaine, "-Adresse", vm.cartes[0].adresse.split("/")[0],
            "-Dns", vm.dns or vm.cartes[0].adresse.split("/")[0], "-Etendues", etendues)
        noter(vm, "dhcp")

    for vm in plan.vms:
        if not vm.domaine or vm.nom not in etat["machines"] or fait(vm, "domaine"):
            continue
        if not controleurs:
            raise ErreurRole(f"{vm.nom} : jonction demandée mais aucun contrôleur de domaine dans le lab.")
        if systeme_de(vm.modele) == "linux":
            afficher(f"  {vm.nom} : jonction au domaine {plan.domaine} (realmd, SSSD)")
            linux = _executant(vmware, etat, vm, "forgewright", mot_de_passe, dossier, afficher, fabrique)
            parametres = dossier / vm.nom / "role-jonction-linux.env"
            parametres.parent.mkdir(parents=True, exist_ok=True)
            parametres.write_text(f"DOMAINE={shlex.quote(plan.domaine)}\nMDP={shlex.quote(mot_de_passe)}\n",
                                  encoding="utf-8", newline="\n")
            try:
                linux.deposer(parametres, "/tmp/role-jonction-linux.env")
            finally:
                parametres.unlink()  # contient le mot de passe de l'administrateur du domaine
            linux.script_linux("jonction-linux")
            noter(vm, "domaine")
            continue
        if systeme_de(vm.modele) != "windows":
            raise ErreurRole(f"{vm.nom} : jonction au domaine non prise en charge pour {vm.modele}.")
        afficher(f"  {vm.nom} : jonction au domaine {plan.domaine}")
        membre = _executant(vmware, etat, vm, "Administrateur", mot_de_passe, dossier, afficher, fabrique)
        membre.script("jonction", "-Domaine", plan.domaine, "-Netbios", plan.netbios, "-Mdp", mot_de_passe,
                      redemarre=True)
        membre.attendre((POWERSHELL, "-NoProfile", "-Command",
                         "if (-not (Get-CimInstance Win32_ComputerSystem).PartOfDomain) { exit 1 }"))
        membre.recuperer_journal("jonction")
        noter(vm, "domaine")

    # --- Services --------------------------------------------------------------
    controleur = controleurs[0] if controleurs else None

    def sur_controleur(nom, *arguments):
        _executant(vmware, etat, controleur, admin_domaine, mot_de_passe, dossier, afficher, fabrique).script(nom, *arguments)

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

    # LDAPS : Windows Server 2025 refuse les liaisons LDAP simples non chiffrées (signature exigée).
    if controleur and not fait(controleur, "ldaps"):
        fqdn = f"{controleur.nom}.{plan.domaine}".lower()
        afficher(f"  {controleur.nom} : LDAPS (certificat de l'AC du lab pour {fqdn})")
        cle_ac, certificat_ac = ac()
        cle, certificat = pki.emettre(cle_ac, certificat_ac, [fqdn], rsa_2048=True)
        mdp_pfx = generer_mot_de_passe(24)
        executant = _executant(vmware, etat, controleur, admin_domaine, mot_de_passe, dossier, afficher, fabrique)
        fichiers = {"ldaps.pfx": pki.pfx(cle, certificat, certificat_ac, mdp_pfx),
                    "ac-lab.crt": certificat_ac.encode("ascii")}
        for nom, contenu in fichiers.items():
            fichier = dossier / controleur.nom / nom
            fichier.parent.mkdir(parents=True, exist_ok=True)
            fichier.write_bytes(contenu)
            try:
                executant.deposer(fichier, f"{DOSSIER_INVITE}\\{nom}")
            finally:
                fichier.unlink()  # la clé privée ne reste pas sur le disque de l'hôte
        executant.script("ldaps", "-Pfx", f"{DOSSIER_INVITE}\\ldaps.pfx", "-Mdp", mdp_pfx,
                         "-Ac", f"{DOSSIER_INVITE}\\ac-lab.crt", "-Nom", fqdn)
        noter(controleur, "ldaps")

    # Annuaire : OU, groupes et utilisateurs du fichier CSV de la topologie.
    if controleur and plan.comptes and not fait(controleur, "annuaire"):
        afficher(f"  {controleur.nom} : annuaire ({len(plan.comptes)} utilisateur(s))")
        fichier = dossier / controleur.nom / "annuaire.csv"
        fichier.parent.mkdir(parents=True, exist_ok=True)
        fichier.write_text(annuaire.vers_csv_windows(plan.comptes), encoding="utf-8-sig", newline="")
        executant = _executant(vmware, etat, controleur, admin_domaine, mot_de_passe, dossier, afficher, fabrique)
        try:
            executant.deposer(fichier, f"{DOSSIER_INVITE}\\annuaire.csv")
        finally:
            fichier.unlink()
        executant.script("annuaire", "-Csv", f"{DOSSIER_INVITE}\\annuaire.csv", "-Racine", plan.netbios,
                         "-Mdp", mot_de_passe, "-Changer", "0" if plan.examen else "1")
        noter(controleur, "annuaire")

    # Serveur de bases dédié : une base par application, accès réservé à l'adresse de l'application.
    serveur_bdd = next((vm for vm in services if plan.bdd and vm.nom == plan.bdd[0]), None)
    if serveur_bdd and not fait(serveur_bdd, "mariadb"):
        if systeme_de(serveur_bdd.modele) != "linux":
            raise ErreurRole(f"{serveur_bdd.nom} : MariaDB est déployé sur Debian dans ForgeWright.")
        applications = [(service, vm.cartes[0].adresse.split("/")[0]) for vm in services
                        for service in vm.services if service in APPLICATIONS_BDD]
        afficher(f"  {serveur_bdd.nom} : serveur MariaDB ({', '.join(b for b, _ in applications) or 'aucune base'})")
        bases = ";".join(f"{base}|{client}|{secret('bdd-' + base)}" for base, client in applications)
        executant = _executant(vmware, etat, serveur_bdd, "forgewright", mot_de_passe, dossier, afficher, fabrique)
        parametres = dossier / serveur_bdd.nom / "role-mariadb.env"
        parametres.parent.mkdir(parents=True, exist_ok=True)
        parametres.write_text(f"ADRESSE={shlex.quote(plan.bdd[1])}\nBASES={shlex.quote(bases)}\n",
                              encoding="utf-8", newline="\n")
        try:
            executant.deposer(parametres, "/tmp/role-mariadb.env")
        finally:
            parametres.unlink()  # contient des mots de passe : jamais laissé sur le disque de l'hôte
        executant.script_linux("mariadb")
        noter(serveur_bdd, "mariadb")

    for vm in services:
        if "glpi" not in vm.services or fait(vm, "glpi"):
            continue
        if systeme_de(vm.modele) != "linux":
            raise ErreurRole(f"{vm.nom} : GLPI est déployé sur Debian dans ForgeWright.")
        archive = paquet("glpi")
        compte = "svc-glpi"
        mdp_ldap = secret(compte)
        if controleur:
            afficher(f"  {controleur.nom} : compte de service {compte} (lecture de l'annuaire pour GLPI)")
            sur_controleur("compte-service", "-Nom", compte, "-Mdp", mdp_ldap,
                           "-Description", "ForgeWright : lecture de l'annuaire par GLPI")
        afficher(f"  {vm.nom} : GLPI {archive.stem.removeprefix('glpi-')} (5 à 10 minutes)")
        executant = _executant(vmware, etat, vm, "forgewright", mot_de_passe, dossier, afficher, fabrique)
        executant.deposer(archive, f"/tmp/{archive.name}")
        parametres = dossier / vm.nom / "role-glpi.env"
        parametres.parent.mkdir(parents=True, exist_ok=True)
        valeurs = {"VERSION": archive.stem.removeprefix("glpi-"), "ARCHIVE": f"/tmp/{archive.name}",
                   "MDP_ADMIN": mot_de_passe, "DOMAINE": plan.domaine, "BASEDN": base_dn(plan.domaine),
                   "DC": f"{controleur.nom}.{plan.domaine}".lower() if controleur else "",
                   "COMPTE_LDAP": compte, "MDP_LDAP": mdp_ldap, "NOM_WEB": f"glpi.{plan.domaine}",
                   "URL_PUBLIQUE": f"https://glpi.{plan.domaine}" if plan.proxy else "",
                   "BDD_HOTE": plan.bdd[1] if plan.bdd else "", "BDD_MDP": secret("bdd-glpi") if plan.bdd else ""}
        parametres.write_text("".join(f"{cle}={shlex.quote(valeur)}\n" for cle, valeur in valeurs.items()),
                              encoding="utf-8", newline="\n")
        try:
            executant.deposer(parametres, "/tmp/role-glpi.env")
        finally:
            parametres.unlink()  # contient des mots de passe : jamais laissé sur le disque de l'hôte
        if controleur:  # AC du lab, pour vérifier le certificat LDAPS du contrôleur
            fichier_ac = dossier / vm.nom / "forgewright-ac.crt"
            fichier_ac.write_text(ac()[1], encoding="ascii", newline="\n")
            executant.deposer(fichier_ac, "/tmp/forgewright-ac.crt")
            fichier_ac.unlink()
        executant.script_linux("glpi")
        noter(vm, "glpi")

    for vm in services:
        if "nextcloud" not in vm.services or fait(vm, "nextcloud"):
            continue
        if systeme_de(vm.modele) != "linux":
            raise ErreurRole(f"{vm.nom} : Nextcloud est déployé sur Debian dans ForgeWright.")
        archive = paquet("nextcloud")
        compte = "svc-nextcloud"
        mdp_ldap = secret(compte) if controleur else ""
        if controleur:
            afficher(f"  {controleur.nom} : compte de service {compte} (lecture de l'annuaire pour Nextcloud)")
            sur_controleur("compte-service", "-Nom", compte, "-Mdp", mdp_ldap,
                           "-Description", "ForgeWright : lecture de l'annuaire par Nextcloud")
        version = archive.name.removeprefix("nextcloud-").removesuffix(".tar.bz2")
        afficher(f"  {vm.nom} : Nextcloud {version} (5 à 10 minutes)")
        executant = _executant(vmware, etat, vm, "forgewright", mot_de_passe, dossier, afficher, fabrique)
        executant.deposer(archive, f"/tmp/{archive.name}")
        parametres = dossier / vm.nom / "role-nextcloud.env"
        parametres.parent.mkdir(parents=True, exist_ok=True)
        valeurs = {"VERSION": version, "ARCHIVE": f"/tmp/{archive.name}", "MDP_ADMIN": mot_de_passe,
                   "NOM_WEB": f"nextcloud.{plan.domaine}",
                   # Sans pare-feu, l'adresse est donnée par le DHCP : elle n'est pas connue d'avance, tout nom est admis.
                   "ADRESSE": "*" if vm.cartes[0].adresse == "dhcp" else vm.cartes[0].adresse.split("/")[0],
                   "URL_PUBLIQUE": f"https://nextcloud.{plan.domaine}" if plan.proxy else "", "PROXY": plan.proxy,
                   "BDD_HOTE": plan.bdd[1] if plan.bdd else "", "BDD_MDP": secret("bdd-nextcloud") if plan.bdd else "",
                   "DC": f"{controleur.nom}.{plan.domaine}".lower() if controleur else "", "DOMAINE": plan.domaine,
                   "BASEDN": base_dn(plan.domaine), "COMPTE_LDAP": compte, "MDP_LDAP": mdp_ldap}
        parametres.write_text("".join(f"{cle}={shlex.quote(valeur)}\n" for cle, valeur in valeurs.items()),
                              encoding="utf-8", newline="\n")
        try:
            executant.deposer(parametres, "/tmp/role-nextcloud.env")
        finally:
            parametres.unlink()  # contient des mots de passe : jamais laissé sur le disque de l'hôte
        if controleur:  # AC du lab, pour vérifier le certificat LDAPS du contrôleur
            fichier_ac = dossier / vm.nom / "forgewright-ac.crt"
            fichier_ac.write_text(ac()[1], encoding="ascii", newline="\n")
            executant.deposer(fichier_ac, "/tmp/forgewright-ac.crt")
            fichier_ac.unlink()
        executant.script_linux("nextcloud")
        noter(vm, "nextcloud")

    for vm in services:
        if "reverse-proxy" not in vm.services or fait(vm, "reverse-proxy"):
            continue
        if systeme_de(vm.modele) != "linux":
            raise ErreurRole(f"{vm.nom} : le reverse proxy est déployé sur Debian dans ForgeWright.")
        noms = [f"{service}.{plan.domaine}" for service, _, _ in plan.publies]
        if not noms:
            afficher(f"  {vm.nom} : aucun service web à publier, reverse proxy ignoré")
            continue
        afficher(f"  {vm.nom} : reverse proxy HTTPS ({', '.join(noms)})")
        cle_ac, certificat_ac = ac()
        cle, certificat = pki.emettre(cle_ac, certificat_ac, noms)
        executant = _executant(vmware, etat, vm, "forgewright", mot_de_passe, dossier, afficher, fabrique)
        sites = ";".join(f"{service}.{plan.domaine}|{ip}:{port}" for service, ip, port in plan.publies)
        temporaires = {"forgewright-web.crt": certificat + certificat_ac, "forgewright-web.key": cle,
                       "role-reverse-proxy.env": f"SITES={shlex.quote(sites)}\n"}
        for nom, contenu in temporaires.items():
            fichier = dossier / vm.nom / nom
            fichier.parent.mkdir(parents=True, exist_ok=True)
            fichier.write_text(contenu, encoding="utf-8", newline="\n")
            try:
                executant.deposer(fichier, f"/tmp/{nom}")
            finally:
                fichier.unlink()  # la clé privée ne reste pas sur le disque de l'hôte
        executant.script_linux("reverse-proxy")
        noter(vm, "reverse-proxy")

    for vm in services:
        if "proxmox" not in vm.services or fait(vm, "proxmox"):
            continue
        if vm.modele != "debian13":
            raise ErreurRole(f"{vm.nom} : Proxmox VE s'installe sur le modèle debian13 (méthode officielle).")
        executant = _executant(vmware, etat, vm, "forgewright", mot_de_passe, dossier, afficher, fabrique)
        if not fait(vm, "proxmox-noyau"):
            afficher(f"  {vm.nom} : Proxmox VE, phase 1 (dépôt, noyau Proxmox), puis redémarrage")
            executant.script_linux("proxmox-noyau")
            noter(vm, "proxmox-noyau")
            redemarrer_linux(executant)
        afficher(f"  {vm.nom} : Proxmox VE, phase 2 (paquets, compte admin@pve), puis redémarrage")
        parametres = dossier / vm.nom / "role-proxmox.env"
        parametres.parent.mkdir(parents=True, exist_ok=True)
        parametres.write_text(f"MDP={shlex.quote(mot_de_passe)}\n", encoding="utf-8", newline="\n")
        try:
            executant.deposer(parametres, "/tmp/role-proxmox.env")
        finally:
            parametres.unlink()  # mot de passe : jamais laissé sur le disque de l'hôte
        executant.script_linux("proxmox")
        redemarrer_linux(executant)
        if not executant.commande("/bin/sh", "-c", "pveversion && curl -sk -o /dev/null https://localhost:8006/",
                                  delai=60):
            raise ErreurRole(f"{vm.nom} : Proxmox VE ne répond pas après le redémarrage (pveversion, port 8006).")
        noter(vm, "proxmox")

    for vm in services:
        if "proxmox" not in vm.services or fait(vm, "proxmox-reseau"):
            continue
        executant = _executant(vmware, etat, vm, "forgewright", mot_de_passe, dossier, afficher, fabrique)
        afficher(f"  {vm.nom} : pont réseau vmbr0 pour les VM de Proxmox, puis redémarrage")
        executant.script_linux("proxmox-reseau")
        redemarrer_linux(executant)
        if not executant.commande("/bin/sh", "-c", "ip -4 -br addr show vmbr0 | grep -q '[0-9]\\.'", delai=60):
            raise ErreurRole(f"{vm.nom} : le pont vmbr0 n'a pas d'adresse après le redémarrage.")
        noter(vm, "proxmox-reseau")

    for vm in services:
        if "proxmox" not in vm.services or fait(vm, "proxmox-forgewright"):
            continue
        executant = _executant(vmware, etat, vm, "forgewright", mot_de_passe, dossier, afficher, fabrique)
        vmx = Path(etat["machines"][vm.nom]["vmx"])
        if ajouter_disque_proxmox(vmware, vmx, afficher):
            executant.attendre(controle=("/bin/true",), delai=900)
        afficher(f"  {vm.nom} : stockage des VM, jeton d'API de ForgeWright, realm Proxmox VE par défaut")
        executant.script_linux("proxmox-forgewright")
        jeton = dossier / vm.nom / "proxmox-jeton.txt"
        try:
            if not vmware.copier_depuis_invite(vmx, "forgewright", mot_de_passe, "/tmp/forgewright-jeton", jeton):
                raise ErreurRole(f"{vm.nom} : jeton d'API introuvable dans la machine.")
            garder_secret("proxmox-jeton", jeton.read_text(encoding="utf-8").strip())
        finally:
            jeton.unlink(missing_ok=True)  # secret : rangé dans le coffre, jamais laissé sur le disque
            executant.commande("/bin/sh", "-c", "rm -f /tmp/forgewright-jeton", delai=30)
        noter(vm, "proxmox-forgewright")

    # Paquets Debian et script choisis par l'utilisateur (assistant : machine Debian personnalisée).
    for vm in [v for v in plan.vms if v.nom in etat["machines"] and systeme_de(v.modele) == "linux"]:
        if vm.paquets:
            cle = "paquets:" + ",".join(sorted(vm.paquets))
            if not fait(vm, cle):
                executant = _executant(vmware, etat, vm, "forgewright", mot_de_passe, dossier, afficher, fabrique)
                liste = " ".join(shlex.quote(p) for p in vm.paquets)
                afficher(f"  {vm.nom} : paquets {liste}")
                if not executant.commande("/bin/sh", "-c", "sudo DEBIAN_FRONTEND=noninteractive apt-get update -q "
                                          f"&& sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -q {liste}",
                                          delai=1800):
                    raise ErreurRole(f"{vm.nom} : installation de {liste} en échec (nom de paquet Debian exact ?)")
                noter(vm, cle)
        if vm.script:
            script = Path(vm.script)
            cle = "script:" + hashlib.sha256(script.read_bytes()).hexdigest()[:12]
            if not fait(vm, cle):
                executant = _executant(vmware, etat, vm, "forgewright", mot_de_passe, dossier, afficher, fabrique)
                afficher(f"  {vm.nom} : script {script.name}")
                executant.deposer(script, "/tmp/forgewright-script.sh")
                if not executant.commande("/bin/sh", "-c", "sudo sh /tmp/forgewright-script.sh "
                                          "> /tmp/forgewright-script.log 2>&1", delai=3600):
                    raise ErreurRole(f"{vm.nom} : script {script.name} en échec (journal dans la machine : "
                                     "/tmp/forgewright-script.log)")
                noter(vm, cle)
