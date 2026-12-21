"""Modèle du fichier de topologie et règles de validation.

Le fichier de topologie (YAML) est la seule source de vérité d'un lab.
Ce module le charge, vérifie sa structure, puis applique les règles
métier définies dans le cahier des charges (section « Format du fichier
de topologie »). Toutes les erreurs sont collectées, pas seulement la première.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

NOM_MACHINE = re.compile(r"^[A-Za-z0-9-]{1,15}$")
# Nom de lab : sert de nom de dossier (Windows et Linux) et de préfixe des VM Proxmox, qui exige des minuscules.
NOM_LAB = re.compile(r"^[a-z0-9]([a-z0-9-]{0,38}[a-z0-9])?$")
NOM_DOMAINE = re.compile(r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
PASSERELLE = 254


class Dhcp(BaseModel):
    model_config = ConfigDict(extra="forbid")
    plage: tuple[int, int]
    serveur: str


class Zone(BaseModel):
    model_config = ConfigDict(extra="forbid")
    vlan: int = Field(ge=1, le=254)
    dhcp: Dhcp | None = None


class Site(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: int = Field(ge=1, le=254)
    domaine: str
    netbios: str


class PareFeu(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["opnsense", "aucun"] = "opnsense"   # « aucun » : VM branchées sur le réseau du PC (nat ou pont)
    regles: str = "base"


class Machine(BaseModel):
    model_config = ConfigDict(extra="forbid")
    nom: str
    modele: str
    zone: str
    ip: int | Literal["dhcp"]
    roles: list[str] = []
    services: list[str | dict] = []
    domaine: bool = False
    memoire: int | None = Field(default=None, ge=512, le=65536)    # Mo ; sinon la valeur du profil pour ce modèle
    processeurs: int | None = Field(default=None, ge=1, le=16)
    paquets: list[str] = []          # paquets Debian installés en plus (apt)
    script: str | None = None        # script à exécuter sur la machine (chemin relatif au fichier de topologie)
    iso: str | None = None           # modèle « libre » : ISO à monter, installation faite par l'utilisateur
    disque: int | None = Field(default=None, ge=8, le=2048)        # modèle « libre » : taille du disque en Go


class Topologie(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    lab: str
    profil: Literal["16go", "32go"] = "16go"
    mode: Literal["examen", "standard"] = "standard"
    site: Site
    zones: dict[str, Zone] = {}
    pare_feu: PareFeu = Field(default_factory=PareFeu, alias="pare-feu")
    machines: list[Machine]
    utilisateurs: str | None = None
    hyperviseur: Literal["vmware", "virtualbox", "proxmox"] | None = None   # choisi dans l'assistant

    @property
    def sans_pare_feu(self) -> bool:
        return self.pare_feu.type == "aucun"

    def adresse(self, machine: Machine) -> str:
        """Adresse IPv4 d'une machine selon le plan 10.<site>.<VLAN>.<hôte>."""
        if machine.ip == "dhcp":
            return "dhcp"
        vlan = self.zones[machine.zone].vlan
        return f"10.{self.site.id}.{vlan}.{machine.ip}"


def flux_autorise(politique: str, zone_source: str, zone_cible: str) -> bool:
    """Politique « base » du pare-feu ForgeWright (zone à zone)."""
    if zone_source == zone_cible or zone_source == "admin":
        return True
    return zone_source == "clients" and zone_cible == "serveurs"


def noms_services(machine: Machine) -> list[str]:
    return [s if isinstance(s, str) else next(iter(s)) for s in machine.services]


# Services qui placent leur base sur le serveur MariaDB du lab, s'il y en a un.
APPLICATIONS_BDD = ("glpi", "nextcloud")
# Services qui lisent les comptes de l'annuaire Active Directory (LDAPS), s'il y a un contrôleur.
APPLICATIONS_ANNUAIRE = ("glpi", "nextcloud")
# Zone spéciale : la carte de la machine est sur le réseau NAT de VMware (hors pare-feu du lab), pour
# qu'un hyperviseur imbriqué (Proxmox) soit administrable depuis le PC, comme un serveur physique.
ZONE_HOTE = "nat"
ZONE_PONT = "pont"
# Sans pare-feu, une machine est branchée directement sur le réseau du PC : « nat » (Internet à travers le PC)
# ou « pont » (bridge : la VM est sur le même réseau que le PC, comme un ordinateur de plus sur la box).
RESEAUX_SIMPLES = {ZONE_HOTE: "NAT", ZONE_PONT: "Bridge"}
# Ce qui exige des adresses fixes, donc les zones du pare-feu.
BESOIN_ZONES = {"ad-foret": "Active Directory", "dns": "DNS", "dhcp": "DHCP", "mariadb": "MariaDB à part",
                "reverse-proxy": "reverse proxy HTTPS", "proxmox": "Proxmox VE"}
# Zone exposée : aucun flux de service vers l'intérieur (seul le reverse proxy y joint ce qu'il publie).
ZONE_EXPOSEE = "dmz"


def valider(topo: Topologie) -> list[str]:
    """Applique les règles métier et renvoie la liste des erreurs (vide si tout va bien)."""
    erreurs: list[str] = []
    machines = {m.nom.upper(): m for m in topo.machines}

    # Règle 0 : nom de lab portable
    if not NOM_LAB.match(topo.lab):
        erreurs.append(f"lab « {topo.lab} » : nom invalide (40 caractères maximum, minuscules, chiffres et tirets, "
                       "sans tiret au début ni à la fin), car il sert de nom de dossier sous Windows comme sous Linux.")

    # Règle 1 : noms de machine valides et uniques
    vus: set[str] = set()
    for m in topo.machines:
        if not NOM_MACHINE.match(m.nom):
            erreurs.append(f"{m.nom} : nom invalide (15 caractères maximum, lettres, chiffres et tirets).")
        if m.nom.upper() in vus:
            erreurs.append(f"{m.nom} : nom déjà utilisé par une autre machine.")
        vus.add(m.nom.upper())

    # Règle 2 : domaine valide et jamais en .local
    domaine = topo.site.domaine.lower()
    if domaine.endswith(".local"):
        erreurs.append(f"{topo.site.domaine} : le suffixe .local est réservé à mDNS, utiliser .internal ou un sous-domaine possédé.")
    elif not NOM_DOMAINE.match(domaine):
        erreurs.append(f"{topo.site.domaine} : nom de domaine invalide.")
    if not NOM_MACHINE.match(topo.site.netbios):
        erreurs.append(f"{topo.site.netbios} : nom NetBIOS invalide (15 caractères maximum).")

    # VLAN uniques
    vlans: dict[int, str] = {}
    for nom_zone, zone in topo.zones.items():
        if zone.vlan in vlans:
            erreurs.append(f"Zones {vlans[zone.vlan]} et {nom_zone} : même VLAN {zone.vlan}.")
        vlans[zone.vlan] = nom_zone

    # Règle 3 : zone existante, IP dans la plage et unique, .254 réservée
    ips: dict[tuple[str, int], str] = {}
    if topo.sans_pare_feu and topo.zones:
        erreurs.append("Sans pare-feu, il n'y a pas de zones : cocher le pare-feu OPNsense ou retirer les zones.")
    if not topo.sans_pare_feu and not topo.zones:
        erreurs.append("Le pare-feu a besoin d'au moins une zone.")
    for m in topo.machines:
        if topo.sans_pare_feu:
            if m.zone not in RESEAUX_SIMPLES:
                erreurs.append(f"{m.nom} : sans pare-feu, le réseau est « nat » ou « pont » (pas « {m.zone} »).")
            elif m.ip != "dhcp":
                erreurs.append(f"{m.nom} : sans pare-feu, l'adresse est donnée automatiquement (ip: dhcp).")
            besoins = [BESOIN_ZONES[b] for b in m.roles + noms_services(m) if b in BESOIN_ZONES]
            if besoins:
                erreurs.append(f"{m.nom} : besoin d'adresses fixes ({', '.join(besoins)}) : cocher le pare-feu "
                               "OPNsense et ses zones.")
            continue
        if m.zone == ZONE_HOTE:
            # Réseau NAT de VMware, joignable depuis le PC : réservé à un hyperviseur (Proxmox) à administrer.
            if m.ip != "dhcp" or "proxmox" not in noms_services(m):
                erreurs.append(f"{m.nom} : la zone « {ZONE_HOTE} » est réservée à un hôte Proxmox, avec ip: dhcp.")
            continue
        if m.zone not in topo.zones:
            erreurs.append(f"{m.nom} : zone « {m.zone} » inconnue.")
            continue
        if m.ip == "dhcp":
            if topo.zones[m.zone].dhcp is None:
                erreurs.append(f"{m.nom} : IP en DHCP mais aucun DHCP n'est prévu dans la zone {m.zone}.")
            continue
        if not 1 <= m.ip <= 253:
            erreurs.append(f"{m.nom} : hôte {m.ip} hors plage (1 à 253, .{PASSERELLE} réservée à la passerelle).")
        cle = (m.zone, m.ip)
        if cle in ips:
            erreurs.append(f"{m.nom} : IP {topo.adresse(m)} déjà attribuée à {ips[cle]}.")
        ips[cle] = m.nom
        plage = topo.zones[m.zone].dhcp
        if plage and plage.plage[0] <= m.ip <= plage.plage[1]:
            erreurs.append(f"{m.nom} : IP fixe {topo.adresse(m)} dans la plage DHCP de la zone {m.zone}.")

    # Règle 4 : DHCP cohérent (plage valide, serveur déclaré avec le rôle dhcp)
    for nom_zone, zone in topo.zones.items():
        if zone.dhcp is None:
            continue
        debut, fin = zone.dhcp.plage
        if not 1 <= debut <= fin <= 253:
            erreurs.append(f"Zone {nom_zone} : plage DHCP {debut}-{fin} invalide.")
        serveur = machines.get(zone.dhcp.serveur.upper())
        if serveur is None:
            erreurs.append(f"Zone {nom_zone} : serveur DHCP {zone.dhcp.serveur} non déclaré.")
        elif "dhcp" not in serveur.roles:
            erreurs.append(f"Zone {nom_zone} : {serveur.nom} n'a pas le rôle dhcp.")

    # Règle 5 : une machine jointe au domaine exige un contrôleur de domaine
    dc = [m for m in topo.machines if "ad-foret" in m.roles]
    for m in topo.machines:
        if m.domaine and not dc:
            erreurs.append(f"{m.nom} : jonction au domaine demandée mais aucun contrôleur de domaine (rôle ad-foret).")
        elif m.domaine and m.zone == ZONE_EXPOSEE:
            erreurs.append(f"{m.nom} : une machine de la zone {ZONE_EXPOSEE} ne rejoint pas le domaine (un serveur "
                           "exposé ne porte pas d'identité du domaine).")

    # Règle 6 : serveur de bases à IP fixe, joignable par les applications à travers le pare-feu
    bdd = [m for m in topo.machines if "mariadb" in noms_services(m)]
    if len(bdd) > 1:
        erreurs.append(f"Un seul serveur MariaDB par lab ({', '.join(m.nom for m in bdd)}).")
    for serveur in bdd[:1]:
        if serveur.ip == "dhcp":
            erreurs.append(f"{serveur.nom} : un serveur de bases a besoin d'une IP fixe.")
        for m in topo.machines:
            for service in noms_services(m):
                if service in APPLICATIONS_BDD and ZONE_EXPOSEE in (m.zone, serveur.zone) and m.zone != serveur.zone:
                    erreurs.append(f"{m.nom} ({service}) et {serveur.nom} : pas de flux de base de données depuis "
                                   f"ou vers la zone {ZONE_EXPOSEE}.")

    # Règle 7 : machine libre (ISO de l'utilisateur, installée à la main) ; paquets et script sur Debian
    for m in topo.machines:
        if m.modele == "libre":
            if not m.iso:
                erreurs.append(f"{m.nom} : une machine libre a besoin d'un fichier ISO (champ iso).")
            if m.roles or m.services or m.domaine:
                erreurs.append(f"{m.nom} : machine libre installée à la main, sans rôle, service ni jonction automatiques.")
        if (m.paquets or m.script) and not m.modele.startswith("debian"):
            erreurs.append(f"{m.nom} : paquets et script supplémentaires seulement sur une machine Debian.")

    return erreurs


EXEMPLES = Path(__file__).parent / "exemples"


def resoudre(chemin: Path | str) -> Path:
    """Fichier de topologie tel qu'indiqué, ou à défaut l'exemple fourni du même nom.

    « exemples/essai-glpi.yml », « essai-glpi.yml » et « essai-glpi » désignent l'exemple livré avec ForgeWright
    quand aucun fichier de ce nom n'existe : les commandes du guide marchent avec le dépôt cloné comme avec le
    paquet installé (où les exemples sont rangés dans le paquet).
    """
    chemin = Path(chemin)
    if chemin.is_file():
        return chemin
    nom = chemin.name if chemin.suffix in (".yml", ".yaml") else f"{chemin.name}.yml"
    exemple = EXEMPLES / nom
    return exemple if exemple.is_file() else chemin


def charger(chemin: Path) -> tuple[Topologie | None, list[str]]:
    """Charge un fichier de topologie. Renvoie (topologie, erreurs)."""
    try:
        donnees = yaml.safe_load(chemin.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        return None, [f"Lecture impossible : {exc}"]
    return charger_donnees(donnees, chemin.parent)


def charger_donnees(donnees: dict, dossier: Path) -> tuple[Topologie | None, list[str]]:
    """Topologie déjà lue (ou décrite dans l'interface) ; dossier : base des chemins relatifs qu'elle cite."""
    try:
        topo = Topologie.model_validate(donnees)
    except ValidationError as exc:
        return None, [
            f"{'.'.join(str(p) for p in err['loc'])} : {err['msg']}" for err in exc.errors()
        ]
    erreurs = valider(topo)
    if topo.utilisateurs:
        # Fichier CSV des utilisateurs : chemin relatif au fichier de topologie.
        from forgewright import annuaire
        csv_utilisateurs = (dossier / topo.utilisateurs).resolve()
        topo.utilisateurs = str(csv_utilisateurs)
        if not [m for m in topo.machines if "ad-foret" in m.roles]:
            erreurs.append("utilisateurs : un fichier d'utilisateurs exige un contrôleur de domaine (rôle ad-foret).")
        erreurs += annuaire.lire(csv_utilisateurs)[1]
    for m in topo.machines:   # script et ISO : chemins relatifs au fichier de topologie
        if m.script:
            m.script = str((dossier / m.script).resolve())
            if not Path(m.script).is_file():
                erreurs.append(f"{m.nom} : script introuvable ({m.script}).")
        if m.iso:
            m.iso = str((dossier / m.iso).resolve())
    return topo, erreurs
