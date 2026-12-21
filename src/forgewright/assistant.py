"""Assistant de création et de modification d'une infrastructure, étape par étape.

L'assistant ne fait qu'écrire le fichier de topologie (YAML) dans le dossier des infrastructures : tout le
reste (plan, déploiement, vérification, modifications) reste le moteur habituel. L'infrastructure reste
ainsi décrite comme du code, lisible et modifiable à la main.

Les valeurs proposées suivent les conventions du projet : plan 10.<site>.<VLAN>.0/24, passerelle .254,
VLAN 10 serveurs, 20 clients, 30 DMZ, 99 administration ; contrôleur de domaine en .1, serveurs à partir de
.10, postes en DHCP ; noms SRV-xxx et CLI-xxx ; domaine en .internal.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from forgewright import catalogue
from forgewright.config import Parametres
from forgewright.modeles import CATALOGUE
from forgewright.topologie import NOM_LAB, charger, noms_services

ETAPES = ("hyperviseur", "ressources", "zones", "machines", "recapitulatif")
TITRES = {"hyperviseur": "Hyperviseur", "ressources": "Ressources du PC", "zones": "Réseau : pare-feu et zones",
          "machines": "Machines", "recapitulatif": "Récapitulatif et déploiement"}
# Organisations de zones proposées (les zones manquantes sont aussi créées à l'ajout d'une machine qui en a besoin).
PRESETS = {
    "minimale": ("Minimale", "serveurs et administration : pour quelques serveurs", ("serveurs", "admin")),
    "classique": ("Petite entreprise", "serveurs, postes clients, DMZ et administration : le cas de l'épreuve E6",
                  ("serveurs", "clients", "dmz", "admin")),
}

# Zones courantes : VLAN conventionnel et rôle, proposés dans l'étape des zones.
ZONES = {
    "serveurs": (10, "serveurs internes : annuaire, applications, bases"),
    "clients": (20, "postes des utilisateurs, adresses données par le DHCP"),
    "dmz": (30, "zone exposée : ce qui est publié vers l'extérieur (reverse proxy)"),
    "applis": (40, "applications métier séparées des serveurs d'infrastructure"),
    "stockage": (50, "partage de fichiers, sauvegardes, documentation"),
    "admin": (99, "administration : seule zone qui joint toutes les autres"),
}
POLITIQUES = {"base": "refus par défaut ; admin joint tout, clients joignent serveurs ; ouvertures de service "
                      "calculées automatiquement"}

# Services et rôles proposés selon le système du modèle.
ROLES_WINDOWS = {"ad-foret": "Active Directory (nouvelle forêt) et DNS", "dhcp": "serveur DHCP"}
SERVICES_LINUX = {"glpi": "GLPI (parc et assistance)", "nextcloud": "Nextcloud (fichiers partagés)",
                  "mariadb": "MariaDB (serveur de bases)", "reverse-proxy": "reverse proxy HTTPS (nginx)"}
PUBLIABLES = ("glpi", "nextcloud")


@dataclass(frozen=True)
class Profil:
    """Type de machine proposé à l'ajout, avec ses valeurs de départ."""
    cle: str
    titre: str
    description: str
    modele: str
    prefixe: str
    zone: str
    roles: tuple[str, ...] = ()
    services: tuple[str, ...] = ()
    domaine: bool = False
    dhcp: bool = False              # poste en DHCP
    premier_hote: int = 10
    numerote: bool = True           # SRV-DC01, SRV-DC02... ; sinon SRV-GLPI, puis SRV-GLPI2


PROFILS = [
    Profil("dc", "Contrôleur de domaine", "Windows Server 2025 : Active Directory, DNS et DHCP du domaine",
           "winserver2025-core", "SRV-DC", "serveurs", ("ad-foret", "dns", "dhcp"), premier_hote=1),
    Profil("windows", "Serveur Windows", "Windows Server 2025 avec bureau, membre du domaine",
           "winserver2025-gui", "SRV-WIN", "serveurs", domaine=True),
    Profil("glpi", "GLPI", "Debian 13 : gestion de parc et assistance, comptes de l'annuaire",
           "debian13", "SRV-GLPI", "serveurs", services=("glpi",), numerote=False),
    Profil("nextcloud", "Nextcloud", "Debian 13 : partage de fichiers et agendas",
           "debian13", "SRV-NC", "serveurs", services=("nextcloud",), numerote=False),
    Profil("mariadb", "Serveur de bases", "Debian 13 : MariaDB pour GLPI et Nextcloud",
           "debian13", "SRV-BDD", "serveurs", services=("mariadb",), numerote=False),
    Profil("proxy", "Reverse proxy HTTPS", "Debian 13 en DMZ : publie GLPI et Nextcloud en HTTPS",
           "debian13", "SRV-RP", "dmz", services=("reverse-proxy",), numerote=False),
    Profil("debian", "Serveur Debian", "Debian 13 vierge, avec les paquets de votre choix",
           "debian13", "SRV-LNX", "serveurs"),
    Profil("poste", "Poste Windows 11", "Poste client joint au domaine, adresse par le DHCP",
           "win11", "CLI-W11-", "clients", domaine=True, dhcp=True),
    Profil("libre", "Machine libre", "Système de votre choix depuis un ISO, installé par vous",
           "libre", "VM-", "serveurs"),
]
PAR_CLE = {p.cle: p for p in PROFILS}


# Fichier de l'infrastructure ------------------------------------------------------------------------

def chemin(params: Parametres, nom: str) -> Path:
    if not NOM_LAB.match(nom):
        raise ValueError("nom invalide : minuscules, chiffres et tirets (40 caractères au plus)")
    return catalogue.dossier_infras(params) / f"{nom}.yml"


def existe(params: Parametres, nom: str) -> bool:
    """L'infrastructure a-t-elle un fichier dans le dossier des infrastructures (et un nom valide) ?"""
    return bool(NOM_LAB.match(nom)) and chemin(params, nom).is_file()


def lire(params: Parametres, nom: str) -> dict:
    fichier = chemin(params, nom)
    if not fichier.is_file():
        raise ValueError(f"infrastructure inconnue : {nom}")
    return yaml.safe_load(fichier.read_text(encoding="utf-8")) or {}


def description(params: Parametres, nom: str) -> str:
    fichier = chemin(params, nom)
    return catalogue.lire_infra(fichier, "perso").description if fichier.is_file() else ""


def ecrire(params: Parametres, donnees: dict, texte: str = "") -> Path:
    """Écrit le fichier (description en commentaire de tête, clés dans un ordre lisible)."""
    fichier = chemin(params, donnees["lab"])
    fichier.parent.mkdir(parents=True, exist_ok=True)
    ordre = ("lab", "hyperviseur", "profil", "mode", "site", "zones", "pare-feu", "utilisateurs", "machines")
    propre = {cle: donnees[cle] for cle in ordre if cle in donnees and donnees[cle] not in (None, "")}
    propre.update({k: v for k, v in donnees.items() if k not in ordre and v not in (None, "")})
    entete = "".join(f"# {ligne}\n" for ligne in _couper(texte)) if texte else ""
    entete += "# Infrastructure décrite avec l'assistant de ForgeWright (modifiable à la main).\n"
    fichier.write_text(entete + yaml.safe_dump(propre, sort_keys=False, allow_unicode=True, width=110),
                       encoding="utf-8")
    return fichier


def _couper(texte: str, largeur: int = 110) -> list[str]:
    lignes, courante = [], ""
    for mot in " ".join(texte.split()).split(" "):
        if courante and len(courante) + 1 + len(mot) > largeur:
            lignes.append(courante)
            courante = mot
        else:
            courante = f"{courante} {mot}".strip()
    return lignes + ([courante] if courante else [])


def nouvelle(params: Parametres, nom: str, hyperviseur: str, texte: str = "") -> Path:
    """Infrastructure de départ : identité proposée, zones serveurs et admin, aucune machine."""
    if chemin(params, nom).exists():
        raise ValueError(f"une infrastructure {nom} existe déjà")
    donnees = {"lab": nom, "hyperviseur": hyperviseur, "profil": profil_conseille(), "mode": "examen",
               "site": {"id": site_libre(params), "domaine": domaine_conseille(nom), "netbios": netbios_conseille(nom)},
               "zones": {"serveurs": {"vlan": 10}, "admin": {"vlan": 99}}, "machines": []}
    return ecrire(params, donnees, texte)


def depuis_exemple(params: Parametres, exemple: str, nom: str, hyperviseur: str) -> Path:
    """Nouvelle infrastructure recopiée d'un exemple, sous un autre nom (son propre plan d'adressage)."""
    infra = catalogue.trouver(params, exemple)
    donnees = yaml.safe_load(infra.fichier.read_text(encoding="utf-8"))
    if chemin(params, nom).exists():
        raise ValueError(f"une infrastructure {nom} existe déjà")
    donnees["lab"], donnees["hyperviseur"] = nom, hyperviseur
    if nom != exemple:
        donnees["site"]["id"] = site_libre(params)
    if infra.topo and infra.topo.utilisateurs:
        catalogue.copier_infra(params, infra)   # le fichier d'utilisateurs suit dans le dossier infras
    return ecrire(params, donnees, infra.description)


# Valeurs proposées ----------------------------------------------------------------------------------

def profil_conseille() -> str:
    """32go seulement si le PC a vraiment de la mémoire libre (pas seulement installée) : 24 Go disponibles."""
    from forgewright.ressources_pc import memoire
    totale, disponible = memoire()
    return "32go" if totale >= 30 * 1024**3 and disponible >= 24 * 1024**3 else "16go"


def appliquer_preset(donnees: dict, preset: str) -> None:
    zones = donnees.setdefault("zones", {})
    for nom in PRESETS[preset][2]:
        if nom not in zones:
            zones[nom] = {"vlan": ZONES[nom][0]}
    completer_dhcp(donnees)


def assurer_zone(donnees: dict, zone: str) -> None:
    """Zone courante (clients, DMZ...) créée avec son VLAN conventionnel si une machine y est placée."""
    zones = donnees.setdefault("zones", {})
    if zone not in zones and zone in ZONES:
        zones[zone] = {"vlan": ZONES[zone][0]}


def controleur(donnees: dict) -> dict | None:
    return next((m for m in donnees.get("machines", []) if "ad-foret" in m.get("roles", [])), None)


def completer_dhcp(donnees: dict) -> None:
    """DHCP des zones qui ont des postes en DHCP, assuré par le contrôleur de domaine (rôle dhcp) s'il existe."""
    dc = controleur(donnees)
    if not dc or "dhcp" not in dc.get("roles", []):
        return
    for nom, zone in donnees.get("zones", {}).items():
        if not zone.get("dhcp") and any(m.get("zone") == nom and m.get("ip") == "dhcp" for m in donnees["machines"]):
            zone["dhcp"] = {"plage": [100, 200], "serveur": dc["nom"]}


def domaine_conseille(nom: str) -> str:
    base = re.sub(r"[^a-z0-9-]", "", nom.lower()).strip("-") or "lab"
    return f"{base}.internal"


def netbios_conseille(domaine_ou_nom: str) -> str:
    premier = domaine_ou_nom.split(".")[0]
    return re.sub(r"[^A-Z0-9]", "", premier.upper())[:15] or "LAB"


def site_libre(params: Parametres) -> int:
    """Premier numéro de site (10.<site>.x.x) qu'aucune autre infrastructure n'utilise."""
    pris = {i.topo.site.id for i in catalogue.infras(params) if i.topo and i.origine == "perso"}
    return next(n for n in range(1, 255) if n not in pris)


def nom_machine(donnees: dict, prefixe: str, numerote: bool = True) -> str:
    noms = {m["nom"].upper() for m in donnees.get("machines", [])}
    if not numerote:
        return next(c for c in [prefixe] + [f"{prefixe}{n}" for n in range(2, 100)] if c.upper() not in noms)
    for n in range(1, 100):
        candidat = f"{prefixe}{n:02d}"
        if candidat.upper() not in noms:
            return candidat
    return prefixe


def hote_libre(donnees: dict, zone: str, depart: int = 10) -> int:
    pris = {m["ip"] for m in donnees.get("machines", []) if m.get("zone") == zone and m.get("ip") != "dhcp"}
    dhcp = (donnees.get("zones", {}).get(zone) or {}).get("dhcp")
    plage = range(dhcp["plage"][0], dhcp["plage"][1] + 1) if dhcp else range(0)
    return next(n for n in list(range(depart, 254)) + list(range(1, depart)) if n not in pris and n not in plage)


def machine_proposee(donnees: dict, cle: str) -> dict:
    """Machine pré-remplie pour un profil : nom, zone (créée à l'enregistrement si besoin), adresse libre, rôles."""
    profil = PAR_CLE[cle]
    zones = donnees.get("zones", {})
    zone = profil.zone if (profil.zone in zones or profil.zone in ZONES) else next(iter(zones), "serveurs")
    machine = {"nom": nom_machine(donnees, profil.prefixe, profil.numerote), "modele": profil.modele, "zone": zone}
    dc = controleur(donnees)
    if profil.dhcp and dc:
        machine["ip"] = "dhcp"   # le DHCP de la zone sera assuré par le contrôleur de domaine
    else:
        essai = dict(donnees, zones={**zones, zone: zones.get(zone, {"vlan": ZONES.get(zone, (1, ""))[0]})})
        machine["ip"] = hote_libre(essai, zone, profil.premier_hote)
    if profil.roles:
        machine["roles"] = list(profil.roles)
    if profil.services:
        machine["services"] = list(profil.services)
    if profil.domaine and dc and zone != "dmz":
        machine["domaine"] = True
    if profil.cle == "libre":
        machine["disque"] = 40
    return machine


def systeme(modele: str) -> str:
    if modele == "libre":
        return "libre"
    return CATALOGUE[modele].systeme if modele in CATALOGUE else ""


# Modifications du fichier ---------------------------------------------------------------------------

def regler_identite(donnees: dict, domaine: str, netbios: str, site: int, profil: str, mode: str) -> None:
    donnees["site"] = {"id": int(site), "domaine": domaine.strip().lower(),
                       "netbios": (netbios.strip().upper() or netbios_conseille(domaine))}
    donnees["profil"], donnees["mode"] = profil, mode


def ajouter_zone(donnees: dict, nom: str, vlan: int, dhcp: bool = False) -> None:
    nom = nom.strip().lower()
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,19}", nom):
        raise ValueError("nom de zone : minuscules, chiffres et tirets, 20 caractères au plus")
    zones = donnees.setdefault("zones", {})
    if nom in zones:
        raise ValueError(f"la zone {nom} existe déjà")
    if any(z.get("vlan") == vlan for z in zones.values()):
        raise ValueError(f"le VLAN {vlan} est déjà utilisé")
    zones[nom] = {"vlan": int(vlan)}
    if dhcp:
        regler_dhcp(donnees, nom, True)


def regler_dhcp(donnees: dict, zone: str, actif: bool) -> None:
    """DHCP d'une zone : assuré par le contrôleur de domaine (relais sur le pare-feu), plage .100 à .200."""
    if not actif:
        donnees["zones"][zone].pop("dhcp", None)
        return
    dc = next((m for m in donnees.get("machines", []) if "ad-foret" in m.get("roles", [])), None)
    if not dc:
        raise ValueError("le DHCP est assuré par le contrôleur de domaine : ajoutez-le d'abord (étape Machines)")
    if "dhcp" not in dc.setdefault("roles", []):
        dc["roles"].append("dhcp")
    donnees["zones"][zone]["dhcp"] = {"plage": [100, 200], "serveur": dc["nom"]}


def retirer_zone(donnees: dict, nom: str) -> None:
    occupee = [m["nom"] for m in donnees.get("machines", []) if m.get("zone") == nom]
    if occupee:
        raise ValueError(f"la zone {nom} contient encore {', '.join(occupee)}")
    donnees["zones"].pop(nom, None)


def enregistrer_machine(donnees: dict, machine: dict, ancien_nom: str | None = None) -> None:
    machines = donnees.setdefault("machines", [])
    if ancien_nom:
        index = next((i for i, m in enumerate(machines) if m["nom"] == ancien_nom), None)
        if index is None:
            raise ValueError(f"machine inconnue : {ancien_nom}")
        machines[index] = machine
        for zone in donnees.get("zones", {}).values():   # le serveur DHCP renommé reste le serveur DHCP
            if zone.get("dhcp", {}).get("serveur") == ancien_nom:
                zone["dhcp"]["serveur"] = machine["nom"]
    else:
        if any(m["nom"].upper() == machine["nom"].upper() for m in machines):
            raise ValueError(f"le nom {machine['nom']} est déjà pris")
        machines.append(machine)
    assurer_zone(donnees, machine["zone"])
    completer_dhcp(donnees)


def retirer_machine(donnees: dict, nom: str) -> None:
    for zone in donnees.get("zones", {}).values():
        if zone.get("dhcp", {}).get("serveur") == nom:
            zone.pop("dhcp")
    donnees["machines"] = [m for m in donnees.get("machines", []) if m["nom"] != nom]


def machine_depuis_formulaire(champs: dict, donnees: dict) -> dict:
    """Machine décrite par le formulaire de l'étape Machines (cases à cocher, champs libres)."""
    valeur = lambda cle: (champs.get(cle) or [""])[0].strip()  # noqa: E731
    modele = valeur("modele")
    machine = {"nom": valeur("nom").upper(), "modele": modele, "zone": valeur("zone")}
    machine["ip"] = "dhcp" if valeur("ip") in ("dhcp", "") and valeur("adressage") == "dhcp" else int(valeur("ip") or 0)
    if valeur("adressage") == "dhcp":
        machine["ip"] = "dhcp"
    roles = [r for r in champs.get("roles", []) if r in ROLES_WINDOWS]
    if "ad-foret" in roles:
        roles.insert(roles.index("ad-foret") + 1, "dns")
    if roles:
        machine["roles"] = roles
    services = []
    for service in champs.get("services", []):
        if service not in SERVICES_LINUX:
            continue
        if service in PUBLIABLES and service in champs.get("publier", []):
            services.append({service: {"publier": {"via": "reverse-proxy", "https": True}}})
        else:
            services.append(service)
    if services:
        machine["services"] = services
    if valeur("domaine") == "1":
        machine["domaine"] = True
    for cle, minimum in (("memoire", 512), ("processeurs", 1), ("disque", 8)):
        if valeur(cle):
            nombre = int(valeur(cle))
            if nombre < minimum:
                raise ValueError(f"{cle} : {minimum} au minimum")
            machine[cle] = nombre
    paquets = [p for p in re.split(r"[\s,]+", valeur("paquets")) if p]
    if any(not re.fullmatch(r"[a-z0-9][a-z0-9+.-]*", p) for p in paquets):
        raise ValueError("paquets : noms Debian séparés par des espaces (minuscules, chiffres, + . -)")
    if paquets:
        machine["paquets"] = paquets
    if valeur("iso"):
        machine["iso"] = valeur("iso").strip('"')
    if valeur("script"):
        script = Path(valeur("script").strip('"'))
        if not script.is_file():
            raise ValueError(f"script introuvable : {script}")
        machine["script"] = str(script)
    return machine


# Contrôle -------------------------------------------------------------------------------------------

@dataclass
class Bilan:
    erreurs: list[str] = field(default_factory=list)
    alertes: list[str] = field(default_factory=list)
    memoire: int = 0          # Mo demandés par les VM
    plan: object = None
    topo: object = None


def bilan(params: Parametres, nom: str) -> Bilan:
    """Erreurs de validation, plan et besoins de l'infrastructure par rapport au PC."""
    from forgewright import plan as plans
    from forgewright.ressources_pc import resume

    resultat = Bilan()
    topo, erreurs = charger(chemin(params, nom))
    resultat.erreurs = list(erreurs)
    if topo is None:
        return resultat
    resultat.topo = topo
    if not topo.machines:
        resultat.erreurs.append("aucune machine : ajoutez-en au moins une à l'étape Machines")
    hyperviseur = topo.hyperviseur or "vmware"
    prets = catalogue.modeles_prets(params, hyperviseur) if hyperviseur in catalogue.LOCAUX else set()
    plan = plans.planifier(topo, prets)
    resultat.plan, resultat.memoire = plan, plan.memoire_totale
    pc = resume(params.racine)
    if pc["memoire_totale"] and resultat.memoire * 1024**2 > pc["memoire_totale"] * 0.8:
        resultat.alertes.append(f"les VM demandent {resultat.memoire / 1024:.1f} Go de mémoire, pour "
                                f"{pc['memoire_totale'] / 1024**3:.0f} Go dans le PC : allégez l'infra ou passez "
                                "des machines en mémoire réduite")
    for vm in plan.vms:
        if vm.modele in CATALOGUE and vm.modele not in prets and hyperviseur in catalogue.LOCAUX:
            resultat.alertes.append(f"{vm.nom} : modèle {vm.modele} pas encore construit pour "
                                    f"{catalogue.HYPERVISEURS[hyperviseur]} (page Modèles de VM)")
    for nom_service in ("glpi", "nextcloud"):
        publie = [m for m in topo.machines for s in m.services if isinstance(s, dict) and nom_service in s]
        if publie and not any("reverse-proxy" in noms_services(m) for m in topo.machines):
            resultat.erreurs.append(f"{nom_service} publié en HTTPS mais aucun reverse proxy : ajoutez-en un en DMZ")
    return resultat
