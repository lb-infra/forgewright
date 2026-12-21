"""Fichier d'une infrastructure et valeurs proposées (le formulaire « Créer mon lab » est dans creation.py).

L'interface ne fait qu'écrire le fichier de topologie (YAML) dans le dossier des infrastructures : tout le
reste (plan, déploiement, vérification, modifications) reste le moteur habituel. L'infrastructure reste
ainsi décrite comme du code, lisible et modifiable à la main.

Les valeurs proposées suivent les conventions du projet : plan 10.<site>.<VLAN>.0/24, passerelle .254,
VLAN 10 serveurs, 20 clients, 30 DMZ, 99 administration ; contrôleur de domaine en .1, serveurs à partir de
.10, postes en DHCP ; noms SRV-xxx et CLI-xxx ; domaine en .internal.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from forgewright import catalogue
from forgewright.config import Parametres
from forgewright.topologie import NOM_LAB

# Zones courantes : VLAN conventionnel et rôle.
ZONES = {
    "serveurs": (10, "serveurs internes : annuaire, applications, bases"),
    "clients": (20, "postes des utilisateurs, adresses données par le DHCP"),
    "dmz": (30, "zone exposée : ce qui est publié vers l'extérieur (reverse proxy)"),
    "applis": (40, "applications métier séparées des serveurs d'infrastructure"),
    "stockage": (50, "partage de fichiers, sauvegardes, documentation"),
    "admin": (99, "administration : seule zone qui joint toutes les autres"),
}
PUBLIABLES = ("glpi", "nextcloud")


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
    entete += "# Infrastructure décrite avec l'interface de ForgeWright (modifiable à la main).\n"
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


# Valeurs proposées ----------------------------------------------------------------------------------

def profil_conseille() -> str:
    """32go seulement si le PC a vraiment de la mémoire libre (pas seulement installée) : 24 Go disponibles."""
    from forgewright.ressources_pc import memoire
    totale, disponible = memoire()
    return "32go" if totale >= 30 * 1024**3 and disponible >= 24 * 1024**3 else "16go"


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


def retirer_machine(donnees: dict, nom: str) -> None:
    for zone in donnees.get("zones", {}).values():
        if zone.get("dhcp", {}).get("serveur") == nom:
            zone.pop("dhcp")
    donnees["machines"] = [m for m in donnees.get("machines", []) if m["nom"] != nom]
