"""Projets : dossiers nommés dans lesquels « Mes VMs » range les infras, les VM seules et les VM adoptées.

Un projet n'est qu'un rangement, noté dans projets.json : ni les VM ni leurs fichiers ne changent de place. Une infra
(un pare-feu et les VM de ses zones) se range d'un bloc. Un projet a au plus un pare-feu, et un nom de VM n'y sert
qu'une fois ; deux projets différents peuvent chacun avoir leur FW-01 et leur SRV-DC01.

Ce qui n'est dans aucun projet s'affiche dans « Sans projet ». Supprimer un projet n'y supprime aucune VM.
"""

from __future__ import annotations

import functools
import json
import re
import threading
import time
import unicodedata

from forgewright.config import Parametres

FICHIER = "projets.json"
SANS = ""          # identifiant de « Sans projet »
LONGUEUR = 40
_verrou = threading.RLock()   # l'interface traite plusieurs demandes à la fois


def _seul(fonction):
    @functools.wraps(fonction)
    def protegee(*arguments, **options):
        with _verrou:
            return fonction(*arguments, **options)
    return protegee


def cle_lab(nom: str) -> str:
    return f"lab:{nom}"


def cle_adoptee(hyperviseur: str, ref: str) -> str:
    return f"vm:{hyperviseur}:{ref}"


def slug(texte: str, longueur: int = LONGUEUR) -> str:
    """« Épreuve E6 » -> « epreuve-e6 » : sert d'identifiant, de nom d'infra et de début de domaine."""
    sans_accents = unicodedata.normalize("NFKD", texte).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", sans_accents.lower()).strip("-")[:longueur].strip("-")


def _lire(params: Parametres) -> dict:
    try:
        with _verrou:
            donnees = json.loads((params.racine / FICHIER).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        donnees = {}
    donnees = donnees if isinstance(donnees, dict) else {}
    projets = [p for p in donnees.get("projets", []) if isinstance(p, dict) and p.get("id") and p.get("nom")]
    connus = {p["id"] for p in projets} | {SANS}
    return {"projets": projets, "places": {c: p for c, p in donnees.get("places", {}).items() if p in connus},
            "ouverts": [i for i in donnees.get("ouverts", []) if i in connus],
            "dernier": donnees.get("dernier", SANS) if donnees.get("dernier") in connus else SANS}


def _ecrire(params: Parametres, donnees: dict) -> None:
    params.racine.mkdir(parents=True, exist_ok=True)
    provisoire = params.racine / f"{FICHIER}.tmp"
    provisoire.write_text(json.dumps(donnees, indent=2, ensure_ascii=False), encoding="utf-8")
    for essai in range(20):   # jamais de fichier à moitié écrit ; Windows refuse le temps qu'un autre le lise
        try:
            provisoire.replace(params.racine / FICHIER)
            return
        except PermissionError:
            if essai == 19:
                raise
            time.sleep(0.05)


def liste(params: Parametres) -> list[dict]:
    """[{id, nom}], dans l'ordre de création."""
    return _lire(params)["projets"]


def nom(params: Parametres, identifiant: str) -> str:
    return next((p["nom"] for p in liste(params) if p["id"] == identifiant), "Sans projet")


def existe(params: Parametres, identifiant: str) -> bool:
    return any(p["id"] == identifiant for p in liste(params))


def par_nom(params: Parametres, texte: str) -> str | None:
    """Identifiant du projet qui porte ce nom (majuscules et accents ignorés), ou None."""
    return next((p["id"] for p in liste(params) if slug(p["nom"]) == slug(texte)), None)


def dernier(params: Parametres) -> str:
    """Projet de la dernière création : proposé d'office à la suivante."""
    return _lire(params)["dernier"]


def nom_libre(params: Parametres) -> str:
    """« Projet 1 », « Projet 2 »... : premier nom que rien n'utilise."""
    return next(f"Projet {n}" for n in range(1, 1000) if par_nom(params, f"Projet {n}") is None)


def valider_nom(params: Parametres, texte: str, sauf: str = SANS) -> str:
    propre = " ".join(texte.split())
    if not propre or len(propre) > LONGUEUR or not slug(propre):
        raise ValueError(f"nom de projet : entre 1 et {LONGUEUR} caractères, avec au moins une lettre ou un chiffre")
    if slug(propre) == "sans-projet":
        raise ValueError("« Sans projet » est déjà le nom de la zone des VM non rangées")
    deja = par_nom(params, propre)
    if deja is not None and deja != sauf:
        raise ValueError(f"un projet s'appelle déjà « {nom(params, deja)} »")
    return propre


@_seul
def creer(params: Parametres, texte: str) -> str:
    propre = valider_nom(params, texte)
    donnees = _lire(params)
    pris = {p["id"] for p in donnees["projets"]}
    base = slug(propre)
    identifiant = next(i for i in [base] + [f"{base}-{n}" for n in range(2, 1000)] if i not in pris)
    donnees["projets"].append({"id": identifiant, "nom": propre})
    _ecrire(params, donnees)
    return identifiant


@_seul
def renommer(params: Parametres, identifiant: str, texte: str) -> None:
    propre = valider_nom(params, texte, identifiant)
    donnees = _lire(params)
    projet = next((p for p in donnees["projets"] if p["id"] == identifiant), None)
    if projet is None:
        raise ValueError("projet inconnu")
    projet["nom"] = propre
    _ecrire(params, donnees)


@_seul
def supprimer(params: Parametres, identifiant: str) -> None:
    """Le rangement disparaît, les VM restent : elles passent dans « Sans projet »."""
    donnees = _lire(params)
    if not any(p["id"] == identifiant for p in donnees["projets"]):
        raise ValueError("projet inconnu")
    donnees["projets"] = [p for p in donnees["projets"] if p["id"] != identifiant]
    donnees["places"] = {c: SANS if p == identifiant else p for c, p in donnees["places"].items()}
    donnees["dernier"] = SANS if donnees["dernier"] == identifiant else donnees["dernier"]
    _ecrire(params, donnees)


@_seul
def ranger(params: Parametres, cle: str, identifiant: str, derniere: bool = False) -> None:
    donnees = _lire(params)
    if identifiant != SANS and not any(p["id"] == identifiant for p in donnees["projets"]):
        raise ValueError("projet inconnu")
    donnees["places"][cle] = identifiant
    if derniere:   # création : le projet s'ouvre et sera proposé la prochaine fois
        donnees["dernier"] = identifiant
        donnees["ouverts"] = [*{*donnees["ouverts"], identifiant}]
    _ecrire(params, donnees)


def ouverts(params: Parametres) -> set[str]:
    return set(_lire(params)["ouverts"])


@_seul
def noter_volet(params: Parametres, identifiant: str, ouvert: bool) -> None:
    """Volet ouvert ou replié : retrouvé au prochain lancement."""
    donnees = _lire(params)
    donnees["ouverts"] = [*(({*donnees["ouverts"]} | {identifiant}) if ouvert else ({*donnees["ouverts"]} - {identifiant}))]
    _ecrire(params, donnees)


@_seul
def oublier(params: Parametres, cle: str) -> None:
    """Infra ou VM supprimée : sa place n'est plus notée (le projet reste, même vide)."""
    donnees = _lire(params)
    if donnees["places"].pop(cle, None) is not None:
        _ecrire(params, donnees)


def place(params: Parametres, cle: str) -> str:
    return _lire(params)["places"].get(cle, SANS)


@_seul
def synchroniser(params: Parametres, labs: list[dict]) -> None:
    """Infras créées avant la version 2.6.0, ou en ligne de commande : chacune reçoit un projet à son nom. Pareil
    pour les VM adoptées d'un même dossier de l'hyperviseur.

    Les VM seules restent dans « Sans projet » tant que l'utilisateur ne les range pas."""
    from forgewright import adoption

    places = _lire(params)["places"]
    for lab in labs:
        if cle_lab(lab["nom"]) in places or lab["seule"] or not lab["machines"]:
            continue
        _ranger_sous(params, cle_lab(lab["nom"]), lab["nom"])
    for vm in adoption.adoptees(params):
        if vm.get("groupe") and cle_adoptee(vm["hyperviseur"], vm["ref"]) not in places:
            _ranger_sous(params, cle_adoptee(vm["hyperviseur"], vm["ref"]), vm["groupe"])


def _ranger_sous(params: Parametres, cle: str, texte: str) -> None:
    """Dans le projet de ce nom, créé et ouvert s'il n'existe pas ; « Sans projet » si le nom ne convient pas."""
    try:
        identifiant = par_nom(params, texte) if slug(texte) else None
        if identifiant is None:
            identifiant = creer(params, texte)
            noter_volet(params, identifiant, True)
    except ValueError:
        identifiant = SANS
    ranger(params, cle, identifiant)


# Contenu d'un projet ---------------------------------------------------------------------------------

def contenu(params: Parametres, identifiant: str) -> dict:
    """{labs, adoptees} rangés dans ce projet : labs du catalogue, VM adoptées de adoption.py."""
    from forgewright import adoption, catalogue

    labs = catalogue.labs(params)
    synchroniser(params, labs)
    places = _lire(params)["places"]
    return {"labs": [l for l in labs if places.get(cle_lab(l["nom"]), SANS) == identifiant],
            "adoptees": [v for v in adoption.adoptees(params)
                         if places.get(cle_adoptee(v["hyperviseur"], v["ref"]), SANS) == identifiant]}


def noms_vm(params: Parametres, identifiant: str, sauf_lab: str = "", sauf_ref: str = "") -> set[str]:
    """Noms de VM déjà pris dans ce projet, en majuscules."""
    from forgewright.creation import _etat_deploye

    dedans = contenu(params, identifiant)
    noms = {m.upper() for l in dedans["labs"] if l["nom"] != sauf_lab
            for m in _etat_deploye(params, l["nom"]).get("machines", {})}
    return noms | {v["nom"].upper() for v in dedans["adoptees"] if v["ref"] != sauf_ref}


def infra(params: Parametres, identifiant: str) -> dict | None:
    """Infra avec pare-feu de ce projet (au plus une), ou None."""
    return next((l for l in contenu(params, identifiant)["labs"] if l["pare_feu"]), None) if identifiant else None


def deplacer(params: Parametres, cle: str, identifiant: str) -> None:
    """Change une infra, une VM seule ou une VM adoptée de projet, si rien n'y fait double emploi."""
    from forgewright import adoption, catalogue
    from forgewright.creation import _etat_deploye

    if identifiant != SANS:   # « Sans projet » accepte tout
        sorte, _, reste = cle.partition(":")
        if sorte == "lab":
            lab = next((l for l in catalogue.labs(params) if l["nom"] == reste), None)
            if lab is None:
                raise ValueError("infra inconnue")
            autre = infra(params, identifiant)
            if lab["pare_feu"] and autre and autre["nom"] != reste:
                raise ValueError(f"le projet « {nom(params, identifiant)} » a déjà son pare-feu : un seul par projet")
            siens = {m.upper() for m in _etat_deploye(params, reste).get("machines", {})}
            doubles = siens & noms_vm(params, identifiant, sauf_lab=reste)
        else:
            hyperviseur, _, ref = reste.partition(":")
            vm = next((v for v in adoption.adoptees(params, hyperviseur) if v["ref"] == ref), None)
            if vm is None:
                raise ValueError("VM inconnue")
            doubles = {vm["nom"].upper()} & noms_vm(params, identifiant, sauf_ref=ref)
        if doubles:
            raise ValueError(f"« {nom(params, identifiant)} » a déjà une VM nommée {', '.join(sorted(doubles))}")
    ranger(params, cle, identifiant)
