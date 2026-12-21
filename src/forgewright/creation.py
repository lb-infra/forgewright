"""Formulaire « Créer mon lab » : du formulaire au fichier de topologie, avec les valeurs par défaut et le résumé.

Une seule règle : un champ laissé vide prend la valeur écrite en gris dans le champ. Ces valeurs sont calculées
ici, au même endroit pour l'aperçu en direct et pour la création : ce que l'étudiant voit est ce qui est créé.

Tout se range dans un projet (projets.py), choisi en premier. Trois façons de créer :
- « Une VM » : dans une zone du pare-feu du projet, ou seule sur le réseau NAT ou en bridge ;
- « Une infra » : un projet entier d'un coup, pare-feu OPNsense, zones à cocher et une ligne par machine ; sans
  pare-feu, les machines sont toutes en NAT ou en bridge ;
- le pare-feu seul (« Mon PC ») : on ajoute ensuite des VM une à une dans ses zones.
"""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from forgewright import assistant, catalogue, projets
from forgewright.assistant import PUBLIABLES, ZONES
from forgewright.config import Parametres
from forgewright.modeles import CATALOGUE
from forgewright.topologie import NOM_LAB, RESEAUX_SIMPLES, charger_donnees

NOMS_MODELES = {
    "debian13": "Debian 13",
    "winserver2025-core": "Windows Server, sans bureau",
    "winserver2025-gui": "Windows Server, avec bureau",
    "win11": "Windows 11",
    "libre": "Autre système (ISO)",
    "opnsense": "Pare-feu OPNsense",
}
# Taille du disque virtuel de chaque modèle (Go) : maximum que la VM peut occuper, fixé à la construction.
DISQUES = {"debian13": 20, "winserver2025-core": 60, "winserver2025-gui": 60, "win11": 60, "opnsense": 12}
PLACE_PAR_VM = 3   # Go réellement occupés par un clone lié au départ (ordre de grandeur)
# Fonctionnalités à cocher sous chaque machine : (clé, libellé, systèmes, ce qui est exigé)
FONCTIONS = {
    "ad": ("Active Directory", "serveur-windows"),
    "dns": ("DNS (installé avec Active Directory)", "serveur-windows"),
    "dhcp": ("DHCP (adresses des postes)", "serveur-windows"),
    "glpi": ("GLPI (parc et tickets)", "linux"),
    "nextcloud": ("Nextcloud (partage de fichiers)", "linux"),
    "mariadb": ("MariaDB (serveur de bases à part)", "linux"),
    "reverse-proxy": ("Reverse proxy HTTPS (nginx)", "linux"),
    "publier": ("Publier GLPI / Nextcloud en HTTPS", "linux"),
    "domaine": ("Joindre au domaine", "windows linux"),
}
# Une phrase par fonctionnalité : ce qu'elle apporte, dite simplement.
EXPLICATIONS = {
    "ad": "Crée ton domaine : annuaire des utilisateurs et noms des machines.",
    "dhcp": "Donne une adresse automatiquement aux postes. À cocher avec Active Directory.",
    "glpi": "Inventaire du parc et gestion des tickets.",
    "nextcloud": "Partage de fichiers, comme un Drive à toi.",
    "mariadb": "Serveur de bases à part, utilisé par GLPI et Nextcloud installés ensuite.",
    "reverse-proxy": "Porte d'entrée unique vers tes sites, en HTTPS.",
    "publier": "Ouvre GLPI ou Nextcloud en HTTPS depuis l'extérieur, à travers le reverse proxy.",
    "domaine": "Rattache la machine au domaine Active Directory de ce projet.",
}
PREFIXES = (("ad", "SRV-DC", True), ("glpi", "SRV-GLPI", False), ("nextcloud", "SRV-NC", False),
            ("mariadb", "SRV-BDD", False), ("reverse-proxy", "SRV-RP", False))
PREFIXES_MODELES = {"debian13": "SRV-LNX", "win11": "CLI-W11-", "libre": "VM-"}
TAILLES = {"16go": "Légère", "32go": "Confortable"}
ZONES_COCHEES = ("serveurs", "clients", "admin")


def famille(modele: str) -> str:
    """« serveur-windows windows », « windows », « linux » ou « libre » : décide des fonctionnalités affichées."""
    if modele.startswith("winserver"):
        return "serveur-windows windows"
    if modele == "libre" or modele not in CATALOGUE:
        return "libre"
    return CATALOGUE[modele].systeme


@dataclass
class Ligne:
    """Une machine telle que tapée : champs vides compris."""
    cle: str
    modele: str = "debian13"
    nom: str = ""
    zone: str = ""
    ip: str = ""
    processeurs: str = ""
    memoire: str = ""       # Go
    disque: str = ""        # Go
    fonctions: set[str] = field(default_factory=set)
    paquets: str = ""
    script: str = ""
    iso: str = ""
    ancien: str = ""        # nom d'origine d'une machine déjà décrite (exemple ou infra à modifier)
    pris: dict = field(default_factory=dict)   # valeurs retenues, à écrire en gris dans les champs vides


@dataclass
class Composition:
    donnees: dict
    lignes: list[Ligne]
    nouvelle: bool = True                 # faux : modification d'une infra déjà déployée
    lab: str = ""
    erreurs: list[str] = field(default_factory=list)
    alertes: list[str] = field(default_factory=list)
    manquants: list[str] = field(default_factory=list)   # modèles à préparer d'abord
    plan: object = None
    memoire: int = 0                      # Mo à trouver en plus sur ce PC
    projet: str | None = projets.SANS     # projet où ranger ; None : à créer, sous le nom projet_nom
    projet_nom: str = ""
    pris: set[str] = field(default_factory=set)          # noms de VM déjà utilisés dans ce projet
    texte: str = ""


# Lecture du formulaire -------------------------------------------------------------------------------

def _un(champs: dict, cle: str) -> str:
    return (champs.get(cle) or [""])[0].strip()


def lire_ligne(champs: dict, cle: str) -> Ligne:
    v = lambda nom: _un(champs, f"{cle}_{nom}")  # noqa: E731
    return Ligne(cle, v("modele") or "debian13", v("nom"), v("zone"), v("ip"), v("processeurs"), v("memoire"),
                 v("disque"), set(champs.get(f"{cle}_f", [])), v("paquets"), v("script").strip('"'),
                 v("iso").strip('"'), v("ancien"))


def _nombre(texte: str, quoi: str, minimum: float, maximum: float, entier: bool = True) -> float:
    try:
        nombre = float(texte.replace(",", "."))
        if entier and nombre != int(nombre):
            raise ValueError
    except ValueError:
        raise ValueError(f"{quoi} : « {texte} » n'est pas un nombre") from None
    if not minimum <= nombre <= maximum:
        raise ValueError(f"{quoi} : entre {minimum:g} et {maximum:g}")
    return int(nombre) if entier else nombre


# Du fichier au formulaire (exemple, infra à modifier) ---------------------------------------------------

def lignes_de(donnees: dict) -> list[Ligne]:
    lignes = []
    for i, m in enumerate(donnees.get("machines", [])):
        services = noms_services_bruts(m)
        fonctions = {s for s in services if s in FONCTIONS}
        fonctions |= {"ad", "dns"} if "ad-foret" in m.get("roles", []) else set()
        fonctions |= {"dhcp"} if "dhcp" in m.get("roles", []) else set()
        fonctions |= {"domaine"} if m.get("domaine") else set()
        if any(isinstance(s, dict) and (next(iter(s.values())) or {}).get("publier") for s in m.get("services", [])):
            fonctions.add("publier")
        lignes.append(Ligne(f"m{i}", m["modele"], m["nom"], m.get("zone", ""), str(m.get("ip", "")),
                            str(m.get("processeurs") or ""), f"{m['memoire'] / 1024:g}" if m.get("memoire") else "",
                            str(m.get("disque") or ""), fonctions, " ".join(m.get("paquets", [])),
                            m.get("script", ""), m.get("iso", ""), m["nom"]))
    return lignes


def noms_services_bruts(machine: dict) -> list[str]:
    return [s if isinstance(s, str) else next(iter(s)) for s in machine.get("services", [])]


def lire_exemple(params: Parametres, exemple: str) -> dict:
    """Exemple comme point de départ : son propre numéro de site, chemins cités rendus absolus."""
    infra = catalogue.trouver(params, exemple)
    if infra.origine == "exemple" and (infra.modification or infra.proxmox):
        raise ValueError(f"l'exemple {exemple} ne se déploie pas depuis l'interface")
    donnees = yaml.safe_load(infra.fichier.read_text(encoding="utf-8"))
    donnees["site"]["id"] = assistant.site_libre(params)
    donnees.pop("profil", None)
    return donnees


def _projet(params: Parametres, champs: dict) -> tuple[str | None, str]:
    """(identifiant, nom) du projet choisi ; identifiant None : projet à créer."""
    choix = _un(champs, "projet")
    if choix in ("", "sans"):
        return projets.SANS, "Sans projet"
    if choix != "nouveau":
        if not projets.existe(params, choix):
            raise ValueError("projet inconnu : recharge la page")
        return choix, projets.nom(params, choix)
    return _projet_nomme(params, _un(champs, "projet_nom") or projets.nom_libre(params))


def _projet_nomme(params: Parametres, nom: str) -> tuple[str | None, str]:
    """Projet de ce nom : celui qui existe, sinon un nouveau."""
    existant = projets.par_nom(params, nom) if projets.slug(nom) else None
    return (existant, projets.nom(params, existant)) if existant else (None, projets.valider_nom(params, nom))


def nom_libre(params: Parametres, base: str) -> str:
    """Premier nom d'infra libre : base, base-2, base-3..."""
    pris = {l["nom"] for l in catalogue.labs(params)}
    return next(n for n in [base] + [f"{base}-{i}" for i in range(2, 200)]
                if n not in pris and not assistant.existe(params, n))


def _lab_vm_seule(params: Parametres, nom: str, projet: str) -> str:
    """Identifiant d'une VM seule : son nom, précédé du projet si un autre projet a déjà une VM de ce nom."""
    base = projets.slug(nom) or "vm"
    if nom_libre(params, base) == base:
        return base
    prefixe = projets.slug(projet, 22) if projet else "autre"
    return nom_libre(params, f"{prefixe}-{base}")


# Composition -----------------------------------------------------------------------------------------------

def composer(params: Parametres, champs: dict) -> Composition:
    """Infrastructure décrite par le formulaire : valeurs par défaut choisies, erreurs et résumé. N'écrit rien."""
    if _un(champs, "onglet") == "vm":
        ligne = lire_ligne(champs, "v")
        if ligne.zone.startswith("infra:"):
            return _ajout_dans_infra(params, champs, ligne)
        return _vm_seule(params, champs, ligne)
    if _un(champs, "onglet") == "parefeu":
        return _pare_feu_seul(params, champs)
    return _infra(params, champs)


def _entete(params: Parametres, champs: dict) -> dict:
    hyperviseur = _un(champs, "hyperviseur")
    if hyperviseur not in catalogue.LOCAUX:
        raise ValueError("choisis un hyperviseur (VirtualBox ou VMware) dans « Mon environnement »")
    taille = _un(champs, "taille")
    return {"hyperviseur": hyperviseur, "profil": taille if taille in TAILLES else assistant.profil_conseille(),
            "mode": "examen" if _un(champs, "mode") != "standard" else "standard"}


def _vm_seule(params: Parametres, champs: dict, ligne: Ligne) -> Composition:
    entete = _entete(params, champs)
    projet, projet_nom = _projet(params, champs)
    reseau = ligne.zone if ligne.zone in RESEAUX_SIMPLES else "nat"
    ligne.fonctions -= {"ad", "dns", "dhcp", "mariadb", "reverse-proxy", "domaine", "publier"}   # demandent une zone
    erreurs: list[str] = []
    noms_pris = projets.noms_vm(params, projet) if projet is not None else set()
    nom = ligne.nom.upper() or _nom_defaut(ligne, noms_pris)
    lab = _lab_vm_seule(params, nom, projet_nom if projet != projets.SANS else "")
    donnees = {"lab": lab, **entete, "site": _site(params, champs, lab), "pare-feu": {"type": "aucun"},
               "machines": []}
    if nom in noms_pris:
        erreurs.append(f"« {projet_nom} » a déjà une VM {nom} : choisis un autre nom ou un autre projet")
    donnees["machines"].append(_machine(ligne, {}, nom, reseau, "dhcp", erreurs))
    _retenir(ligne, donnees["machines"][0], donnees, "adresse automatique")
    return _verifier(params, Composition(donnees, [ligne], True, lab, erreurs, projet=projet, projet_nom=projet_nom))


def en_place(params: Parametres, lab: str) -> dict:
    """Description d'une infra déployée, sans les machines d'un ajout qui a échoué (elles restent dans le fichier
    pour « Réessayer », mais ne doivent pas revenir toutes seules avec la VM suivante)."""
    donnees = assistant.lire(params, lab)
    etat = _etat_deploye(params, lab)
    if "plan" in etat:
        for nom in [m["nom"] for m in donnees.get("machines", []) if m["nom"] not in etat["machines"]]:
            assistant.retirer_machine(donnees, nom)
    return donnees


def _ajout_dans_infra(params: Parametres, champs: dict, ligne: Ligne) -> Composition:
    """Nouvelle machine dans une zone d'une infra déjà déployée : c'est une modification de cette infra."""
    _, lab, zone = (ligne.zone.split(":") + ["", ""])[:3]
    if not NOM_LAB.match(lab) or not assistant.existe(params, lab):
        raise ValueError(f"infra inconnue : {lab}")
    donnees = en_place(params, lab)
    if zone not in donnees.get("zones", {}):
        raise ValueError(f"zone inconnue dans {lab} : {zone}")
    donnees.setdefault("machines", [])
    projet = projets.place(params, projets.cle_lab(lab))
    if _un(champs, "projet") not in (projet, "sans" if projet == projets.SANS else projet):
        raise ValueError("cette zone est dans un autre projet : choisis d'abord le projet")
    lignes = lignes_de(donnees)
    ligne.zone = zone
    compo = _assembler(params, champs, donnees, lignes + [ligne], donnees["zones"], lab, donnees.get("hyperviseur"),
                       pris=projets.noms_vm(params, projet, sauf_lab=lab), projet=projet)
    if "ad" in ligne.fonctions and lignes:
        compo.alertes.append("Les VM déjà en place ne rejoignent pas le domaine toutes seules et gardent le DNS du pare-feu.")
    return compo


def _pare_feu_seul(params: Parametres, champs: dict) -> Composition:
    """Pare-feu OPNsense et ses zones, sans autre machine : les VM viendront une à une."""
    projet, nom = _projet(params, champs)
    if projet == projets.SANS:
        raise ValueError("un pare-feu va dans un projet : choisis-en un, ou crée-le")
    if projet and projets.infra(params, projet):
        raise ValueError(f"le projet « {nom} » a déjà son pare-feu")
    demande = {**champs, "onglet": ["infra"], "infra": [""], "exemple": [""], "nom": [nom], "pare_feu": ["1"], "ligne": [],
               "zone": champs.get("pf_zone", []), "zperso_nom": [], "zperso_vlan": [], "site": [""], "domaine": [""], "netbios": [""]}
    return _infra(params, {c: v for c, v in demande.items() if not c.startswith("vlan_")})


def _site(params: Parametres, champs: dict, lab: str, base: dict | None = None, domaine: bool = False) -> dict:
    base = base or {}
    numero = _un(champs, "site")
    choisi = _un(champs, "domaine").lower() if domaine else ""
    nom = choisi or base.get("domaine") or assistant.domaine_conseille(lab)
    netbios = _un(champs, "netbios").upper() if domaine else ""
    if not netbios:
        netbios = base["netbios"] if base.get("netbios") and nom == base.get("domaine") else assistant.netbios_conseille(nom)
    return {"id": _nombre(numero, "numéro de site", 1, 254) if numero else base.get("id") or assistant.site_libre(params),
            "domaine": nom, "netbios": netbios}


def _infra(params: Parametres, champs: dict) -> Composition:
    origine, exemple = _un(champs, "infra"), _un(champs, "exemple")
    base: dict = {}
    if origine:
        base = assistant.lire(params, origine)
    elif exemple:
        base = lire_exemple(params, exemple)
    deployee = origine and any(l["nom"] == origine for l in catalogue.labs(params))
    erreurs: list[str] = []
    lignes = [lire_ligne(champs, cle) for cle in champs.get("ligne", []) if re.fullmatch(r"m\w{1,12}", cle)][:20]
    avec_pare_feu = _un(champs, "pare_feu") == "1"
    if origine:
        lab, projet = origine, projets.place(params, projets.cle_lab(origine))
        projet_nom = projets.nom(params, projet)
    else:
        voulu = _un(champs, "nom") or (exemple if exemple and projets.par_nom(params, exemple) is None else projets.nom_libre(params))
        try:
            projet, projet_nom = _projet_nomme(params, voulu)
        except ValueError as exc:
            erreurs.append(str(exc))
            projet, projet_nom = None, projets.nom_libre(params)
        lab = nom_libre(params, projets.slug(projet_nom, 36))
        if projet and avec_pare_feu and projets.infra(params, projet):
            erreurs.append(f"le projet « {projet_nom} » a déjà son pare-feu : ajoute tes machines avec l'onglet « Une VM », ou change de nom")
    pris = projets.noms_vm(params, projet, sauf_lab=lab) if projet is not None else set()
    donnees = copy.deepcopy(base)
    donnees.update({"lab": lab, **_entete(params, champs)})
    a_un_domaine = any("ad" in l.fonctions for l in lignes)
    donnees["site"] = base["site"] if deployee else _site(params, champs, lab, base.get("site"), a_un_domaine)
    if not a_un_domaine:
        donnees.pop("utilisateurs", None)
    if avec_pare_feu:
        if donnees.get("pare-feu", {}).get("type") == "aucun":
            donnees.pop("pare-feu")
        zones = _zones(champs, base.get("zones", {}), erreurs)
    else:
        donnees["pare-feu"], zones = {"type": "aucun"}, {}
        reseau = _un(champs, "reseau")
        for ligne in lignes:
            ligne.zone = reseau if reseau in RESEAUX_SIMPLES else "nat"
            ligne.ip = ""
            ligne.fonctions.discard("publier")
    return _assembler(params, champs, donnees, lignes, zones, lab, donnees["hyperviseur"], erreurs, bool(deployee),
                      pris, projet, projet_nom)


def _zones(champs: dict, anciennes: dict, erreurs: list[str]) -> dict:
    """Zones cochées : {nom: {vlan}} ; le troisième nombre de l'adresse est le VLAN."""
    zones: dict[str, dict] = {}
    vlans: dict[int, str] = {}

    def ajouter(nom: str, texte: str, defaut: int | None) -> None:
        if not re.fullmatch(r"[a-z][a-z0-9-]{0,19}", nom) or nom in RESEAUX_SIMPLES:
            erreurs.append(f"zone « {nom} » : minuscules, chiffres et tirets, 20 caractères au plus")
            return
        if nom in zones:
            erreurs.append(f"la zone {nom} est en double")
            return
        try:
            vlan = int(_nombre(texte, f"zone {nom}", 1, 254)) if texte else defaut
        except ValueError as exc:
            erreurs.append(str(exc))
            return
        if vlan is None:
            erreurs.append(f"zone {nom} : indique son numéro (VLAN)")
        elif vlan in vlans:
            erreurs.append(f"zones {vlans[vlan]} et {nom} : même adresse ({vlan})")
        else:
            vlans[vlan] = nom
            zones[nom] = {"vlan": vlan, **{k: v for k, v in anciennes.get(nom, {}).items() if k not in ("vlan", "dhcp")}}

    for nom in dict.fromkeys(champs.get("zone", [])):
        ajouter(nom, _un(champs, f"vlan_{nom}"), ZONES.get(nom, (None,))[0])
    for nom, vlan in zip(champs.get("zperso_nom", []), champs.get("zperso_vlan", [])):
        if nom.strip():
            ajouter(nom.strip().lower(), vlan.strip(), None)
    if not zones and not erreurs:
        erreurs.append("coche au moins une zone (ou décoche le pare-feu)")
    return zones


def _nom_defaut(ligne: Ligne, pris: set[str]) -> str:
    prefixe, numerote = next(((p, n) for cle, p, n in PREFIXES if cle in ligne.fonctions),
                             (PREFIXES_MODELES.get(ligne.modele, "SRV-WIN"), True))
    candidats = ([f"{prefixe}{n:02d}" for n in range(1, 100)] if numerote
                 else [prefixe] + [f"{prefixe}{n}" for n in range(2, 100)])
    return next(c for c in candidats if c not in pris)


def _machine(ligne: Ligne, ancienne: dict, nom: str, zone: str, ip, erreurs: list[str]) -> dict:
    """Machine du fichier de topologie ; ce que le formulaire ne montre pas est repris de l'ancienne description."""
    systeme = famille(ligne.modele)
    f = {c for c in ligne.fonctions if c in FONCTIONS and set(FONCTIONS[c][1].split()) & set(systeme.split())}
    machine = {"nom": nom, "modele": ligne.modele, "zone": zone, "ip": ip}
    roles = [r for r in ancienne.get("roles", []) if r not in ("ad-foret", "dns", "dhcp")]
    if "ad" in f:
        roles += ["ad-foret", "dns"]
    if "dhcp" in f:
        roles.append("dhcp")
        if "ad" not in f:
            erreurs.append(f"{nom} : le DHCP s'installe avec Active Directory, coche les deux sur la même machine")
    if roles:
        machine["roles"] = roles
    detail = {next(iter(s)): next(iter(s.values())) or {} for s in ancienne.get("services", []) if isinstance(s, dict)}
    services: list = []
    for service in ("glpi", "nextcloud", "mariadb", "reverse-proxy"):
        if service not in f:
            continue
        options = {k: v for k, v in detail.get(service, {}).items() if k != "publier"}
        if service in PUBLIABLES and "publier" in f:
            options["publier"] = detail.get(service, {}).get("publier") or {"via": "reverse-proxy", "https": True}
        services.append({service: options} if options else service)
    services += [s for s in ancienne.get("services", []) if (s if isinstance(s, str) else next(iter(s))) not in FONCTIONS]
    if "publier" in f and not f & set(PUBLIABLES):
        erreurs.append(f"{nom} : pour publier en HTTPS, coche aussi GLPI ou Nextcloud")
    if services:
        machine["services"] = services
    if "domaine" in f and "ad" not in f:
        machine["domaine"] = True
    try:
        if ligne.processeurs:
            machine["processeurs"] = int(_nombre(ligne.processeurs, f"{nom}, CPU", 1, 16))
        if ligne.memoire:
            machine["memoire"] = int(_nombre(ligne.memoire, f"{nom}, RAM (Go)", 0.5, 64, entier=False) * 1024)
        if ligne.modele == "libre":
            machine["disque"] = int(_nombre(ligne.disque, f"{nom}, disque (Go)", 8, 2048)) if ligne.disque else 40
    except ValueError as exc:
        erreurs.append(str(exc))
    if ligne.modele == "libre":
        machine["iso"] = ligne.iso
        if not ligne.iso:
            erreurs.append(f"{nom} : indique le fichier ISO du système à installer")
        elif not ligne.iso.lower().endswith(".iso") or not Path(ligne.iso).is_file():
            erreurs.append(f"{nom} : fichier ISO introuvable ({ligne.iso})")
        machine = {k: v for k, v in machine.items() if v != ""}
    if systeme == "linux":
        paquets = [p for p in re.split(r"[\s,]+", ligne.paquets) if p]
        if any(not re.fullmatch(r"[a-z0-9][a-z0-9+.-]*", p) for p in paquets):
            erreurs.append(f"{nom}, paquets : noms Debian séparés par des espaces")
        elif paquets:
            machine["paquets"] = paquets
        if ligne.script:
            machine["script"] = ligne.script
    return machine


def _hote(ligne: Ligne, nom: str, zone: str, site: int, vlan: int, erreurs: list[str]):
    """Adresse tapée : vide (None), « dhcp », dernier nombre, ou adresse complète de la zone."""
    texte = ligne.ip.lower()
    if not texte:
        return None
    if texte in ("dhcp", "auto"):
        return "dhcp"
    morceaux = texte.split("/")[0].split(".")
    if len(morceaux) == 4:
        if morceaux[:3] != ["10", str(site), str(vlan)]:
            erreurs.append(f"{nom} : l'adresse doit être dans la zone {zone} (10.{site}.{vlan}.x)")
            return None
        texte = morceaux[3]
    try:
        return int(_nombre(texte, f"{nom}, adresse IP", 1, 253))
    except ValueError as exc:
        erreurs.append(str(exc))
        return None


def _assembler(params: Parametres, champs: dict, donnees: dict, lignes: list[Ligne], zones: dict, lab: str,
               hyperviseur: str | None, erreurs: list[str] | None = None, deployee: bool = True,
               pris: set[str] | None = None, projet: str | None = projets.SANS, projet_nom: str = "") -> Composition:
    erreurs = [] if erreurs is None else erreurs
    compo = Composition(donnees, lignes, not deployee, lab, erreurs, projet=projet, projet_nom=projet_nom or projets.nom(params, projet or ""),
                        pris=pris or set())
    anciennes = {m["nom"]: m for m in donnees.get("machines", [])}
    simple = donnees.get("pare-feu", {}).get("type") == "aucun"

    # Publication HTTPS demandée sans reverse proxy : il est ajouté tout seul, dans la DMZ.
    if any("publier" in l.fonctions for l in lignes) and not any("reverse-proxy" in l.fonctions for l in lignes) and not simple:
        lignes = lignes + [Ligne("auto", fonctions={"reverse-proxy"}, zone="dmz")]
        if "dmz" not in zones:
            libre = next(v for v in [ZONES["dmz"][0], *range(100, 255)] if v not in {z["vlan"] for z in zones.values()})
            zones["dmz"] = {"vlan": libre}
        compo.alertes.append("Un reverse proxy (SRV-RP) est ajouté dans la DMZ pour publier en HTTPS.")
    donnees["zones"] = zones
    if simple:
        donnees.pop("zones", None)

    # 1. Noms : ceux qui sont tapés d'abord, puis les noms proposés.
    pris = set(compo.pris) | ({"FW-01"} if not simple else set())
    noms: dict[str, str] = {}
    for ligne in lignes:
        if ligne.nom:
            noms[ligne.cle] = ligne.nom.upper()
            if ligne.nom.upper() in pris and not ligne.ancien:
                erreurs.append(f"« {compo.projet_nom} » a déjà une VM {ligne.nom.upper()} : choisis un autre nom")
            pris.add(ligne.nom.upper())
    for ligne in lignes:
        if not ligne.nom:
            noms[ligne.cle] = _nom_defaut(ligne, pris)
            pris.add(noms[ligne.cle])

    # 2. Zone de chaque machine, puis DHCP servi par le contrôleur de domaine.
    place: dict[str, str] = {}
    for ligne in lignes:
        voulue = "dmz" if "reverse-proxy" in ligne.fonctions else "clients" if ligne.modele == "win11" else "serveurs"
        defaut = voulue if voulue in zones else next(iter(zones), "nat")
        if ligne.zone in RESEAUX_SIMPLES and anciennes.get(ligne.ancien, {}).get("zone") == ligne.zone:
            place[ligne.cle] = ligne.zone   # hôte Proxmox d'un lab existant : hors des zones, gardé tel quel
            continue
        place[ligne.cle] = ligne.zone if (ligne.zone in zones or simple) and ligne.zone else defaut
        if ligne.zone and ligne.zone not in zones and not simple:
            erreurs.append(f"{noms[ligne.cle]} : la zone {ligne.zone} n'est pas cochée")
    serveur = next((l for l in lignes if {"ad", "dhcp"} <= l.fonctions and l.modele.startswith("winserver")), None)
    avant = {n: z.get("dhcp") for n, z in (assistant.lire(params, lab) if deployee else {}).get("zones", {}).items()}
    for nom, zone in zones.items():
        postes = any(place[l.cle] == nom and (l.ip.lower() in ("dhcp", "auto") or (not l.ip and l.modele == "win11"))
                     for l in lignes)
        if serveur and (postes or nom == "clients" or avant.get(nom)):
            ancien = avant.get(nom) or {}
            zone["dhcp"] = {"plage": ancien.get("plage", [100, 200]), "serveur": noms[serveur.cle]}
        else:
            zone.pop("dhcp", None)

    # 3. Adresses : celles qui sont tapées d'abord, puis la première libre de la zone.
    site = donnees["site"]["id"]
    hotes: dict[str, object] = {}
    occupes: dict[str, set] = {z: set() for z in zones}
    for ligne in lignes:
        zone = place[ligne.cle]
        if simple or zone in RESEAUX_SIMPLES:
            hotes[ligne.cle] = "dhcp"
        elif zone in zones:
            hotes[ligne.cle] = _hote(ligne, noms[ligne.cle], zone, site, zones[zone]["vlan"], erreurs)
            occupes[zone].add(hotes[ligne.cle])
    for ligne in lignes:
        zone = place[ligne.cle]
        if hotes.get(ligne.cle) is None and zone in zones:
            if ligne.modele == "win11" and zones[zone].get("dhcp"):
                hotes[ligne.cle] = "dhcp"
                continue
            plage = (zones[zone].get("dhcp") or {}).get("plage", [0, -1])
            depart = 1 if "ad" in ligne.fonctions else 10
            hotes[ligne.cle] = next(n for n in [*range(depart, 254), *range(1, depart)]
                                    if n not in occupes[zone] and not plage[0] <= n <= plage[1])
            occupes[zone].add(hotes[ligne.cle])

    machines = []
    for ligne in lignes:
        machine = _machine(ligne, anciennes.get(ligne.ancien, {}), noms[ligne.cle], place[ligne.cle],
                           hotes.get(ligne.cle, 10), erreurs)
        machines.append(machine)
        zone = zones.get(machine["zone"])
        adresse = ("adresse automatique" if simple or not zone else "DHCP" if machine["ip"] == "dhcp"
                   else f"10.{site}.{zone['vlan']}.{machine['ip']}")
        _retenir(ligne, machine, donnees, adresse)
    donnees["machines"] = machines
    if not lignes and simple:   # avec un pare-feu, il peut être installé seul
        erreurs.append("ajoute au moins une machine")
    if simple and len(lignes) > 1 and hyperviseur == "virtualbox" and place[lignes[0].cle] == "nat":
        compo.alertes.append("Sous VirtualBox, les VM en NAT ont Internet mais ne se voient pas entre elles : "
                             "choisis Bridge, ou coche le pare-feu OPNsense.")
    return _verifier(params, compo)


def _retenir(ligne: Ligne, machine: dict, donnees: dict, adresse: str) -> None:
    """Valeurs affichées en gris dans les champs vides de la ligne."""
    from forgewright.plan import RESSOURCES

    memoire, processeurs = RESSOURCES[donnees["profil"]].get(ligne.modele, (2048, 2))
    ligne.pris = {"nom": machine["nom"], "zone": machine["zone"], "ip": adresse, "memoire": f"{memoire / 1024:g}",
                  "processeurs": str(processeurs),
                  "disque": "40" if ligne.modele == "libre" else str(DISQUES.get(ligne.modele, ""))}


# Vérification et résumé -----------------------------------------------------------------------------------------

def _verifier(params: Parametres, compo: Composition) -> Composition:
    from forgewright import plan as plans
    from forgewright.ressources_pc import resume

    topo, erreurs = charger_donnees(copy.deepcopy(compo.donnees), catalogue.dossier_infras(params))
    if compo.donnees.get("utilisateurs"):   # le fichier d'utilisateurs d'un exemple est recopié à la création
        erreurs = [x for x in erreurs if "tilisateurs" not in x and ".csv" not in x]
    if any("a déjà une VM" in x for x in compo.erreurs):   # déjà dit, et mieux
        erreurs = [x for x in erreurs if "nom déjà utilisé" not in x]
    compo.erreurs += [x for x in erreurs if x not in compo.erreurs]
    if topo is None:
        return compo
    try:
        topo.utilisateurs = None
        plan = plans.planifier(topo)
    except (KeyError, StopIteration, ValueError):   # description incohérente : ses erreurs sont déjà listées
        return compo
    compo.plan = plan
    hyperviseur = compo.donnees["hyperviseur"] if compo.donnees.get("hyperviseur") else "vmware"
    deja = 0
    if not compo.nouvelle:
        deja = sum(vm.get("memoire", 0) for vm in _etat_deploye(params, compo.lab).get("plan", {}).get("vms", {}).values())
    compo.memoire = max(0, plan.memoire_totale - deja)
    _doublons_bridge(params, compo)
    pc = resume(params.racine)
    if pc["memoire_totale"] and compo.memoire * 1024**2 > pc["memoire_dispo"]:
        compo.alertes.append(f"Mémoire insuffisante en ce moment : {compo.memoire / 1024:.1f} Go demandés, "
                             f"{pc['memoire_dispo'] / 1024**3:.1f} Go libres. Ferme des applications ou d'autres VM, choisis la "
                             "taille « légère » ou retire une machine.")
    nouvelles = len(plan.vms) - len(_etat_deploye(params, compo.lab).get("machines", {})) if not compo.nouvelle else len(plan.vms)
    besoin = max(0, nouvelles) * PLACE_PAR_VM + 5
    if nouvelles > 0 and pc["disque_libre"] < besoin * 1024**3:
        compo.alertes.append(f"Disque presque plein : {besoin} Go conseillés, {pc['disque_libre'] / 1024**3:.0f} Go libres.")
    if hyperviseur in catalogue.LOCAUX:
        prets = catalogue.modeles_prets(params, hyperviseur)
        if hyperviseur == "virtualbox":
            from forgewright import virtualbox_lab as vl
            compo.erreurs += vl.refus(plan)
            from forgewright.constructeur_virtualbox import MODELES_PRIS_EN_CHARGE as pris_en_charge
        else:
            pris_en_charge = CATALOGUE
        compo.manquants = sorted({vm.modele for vm in plan.vms if vm.modele in pris_en_charge and vm.modele not in prets})
    return compo


def _doublons_bridge(params: Parametres, compo: Composition) -> None:
    """Deux VM en bridge du même nom se gênent : elles sont toutes les deux sur le vrai réseau."""
    siennes = {m["nom"].upper() for m in compo.donnees["machines"] if m["zone"] == "pont"}
    if not siennes:
        return
    autres = {n.upper() for l in catalogue.labs(params) if l["nom"] != compo.lab
              for n, m in _etat_deploye(params, l["nom"])["machines"].items() if m.get("segment") == "pont"}
    if siennes & autres:
        compo.alertes.append(f"{', '.join(sorted(siennes & autres))} : une autre VM en bridge porte ce nom. Sur le vrai réseau, "
                             "elles se gêneront : change le nom, ou n'allume pas les deux en même temps.")


def verifier_hyperviseur(compo: Composition) -> None:
    """Au moment de créer : une VM VirtualBox de ce nom, créée sans ForgeWright, bloque la création (et reste intacte)."""
    if not compo.nouvelle or compo.donnees.get("hyperviseur") != "virtualbox":
        return
    from forgewright.virtualbox import ErreurVirtualBox, VirtualBox
    from forgewright.virtualbox_lab import nom_vm
    try:
        presentes = {n.upper() for n in VirtualBox().vms()}
    except (ErreurVirtualBox, OSError):
        return   # la création dira elle-même ce qui ne va pas
    doubles = [nom_vm(compo.lab, vm.nom) for vm in compo.plan.vms if nom_vm(compo.lab, vm.nom).upper() in presentes]
    if doubles:
        raise ValueError(f"VirtualBox a déjà une VM {', '.join(doubles)}, créée sans ForgeWright : choisis un autre nom")


def _etat_deploye(params: Parametres, lab: str) -> dict:
    from forgewright import lab as labs
    from forgewright import virtualbox_lab as vl

    etat = labs.lire_etat(params, lab)
    return etat if etat.get("machines") else vl.lire_etat(params, lab)


def enregistrer(params: Parametres, compo: Composition, exemple: str = "") -> Path:
    """Écrit le fichier de l'infrastructure (et recopie le fichier d'utilisateurs d'un exemple)."""
    texte = assistant.description(params, compo.lab)
    if exemple:
        infra = catalogue.trouver(params, exemple)
        texte = texte or infra.description
        if compo.donnees.get("utilisateurs") and infra.topo and infra.topo.utilisateurs:
            import shutil
            source, cible = Path(infra.topo.utilisateurs), catalogue.dossier_infras(params) / Path(infra.topo.utilisateurs).name
            cible.parent.mkdir(parents=True, exist_ok=True)
            if not cible.exists():
                shutil.copy2(source, cible)
            compo.donnees["utilisateurs"] = cible.name
    return assistant.ecrire(params, compo.donnees, texte)


