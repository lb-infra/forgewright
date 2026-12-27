"""Réutiliser un projet : le dupliquer sur ce PC, le partager dans un fichier, ouvrir celui d'un camarade.

Seule la description voyage (machines, rôles, zones), jamais les VM : chaque PC les reconstruit avec ses propres
modèles et ses propres mots de passe. Un projet dupliqué ou ouvert reçoit un numéro de site libre, donc son propre
réseau 10.<site>.x.x : l'original et la copie peuvent tourner en même temps.

Un fichier reçu vient d'un inconnu. Il ne peut rien faire exécuter : ni script, ni chemin de fichier, seulement des
clés et des valeurs connues, écrites avec des lettres, des chiffres et quelques signes.
"""

from __future__ import annotations

import copy
import json
import re

import yaml

from forgewright import assistant, catalogue, creation, projets
from forgewright.config import Parametres
from forgewright.modeles import CATALOGUE
from forgewright.topologie import charger_donnees, noms_services

FORMAT = 1
MARQUE = "forgewright-projet"
SUFFIXE = ".forgewright.yml"
TAILLE_MAX = 20000          # caractères : un projet de 20 machines en fait moins de 6000
INFRAS_MAX, MACHINES_MAX = 10, 20
CLES = {"hyperviseur", "profil", "mode", "site", "zones", "pare-feu", "machines"}
CLES_MACHINE = {"nom", "modele", "zone", "ip", "roles", "services", "domaine", "memoire", "processeurs", "paquets"}
ROLES = {"ad-foret", "dns", "dhcp"}
SERVICES = {"glpi", "nextcloud", "mariadb", "reverse-proxy", "proxmox"}
SIMPLE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,99}")


# Ce que contient un projet ------------------------------------------------------------------------------

def descriptions(params: Parametres, projet: str) -> tuple[list[dict], list[str]]:
    """(descriptions des infras et VM seules du projet, ce qui n'en a pas et reste donc de côté)."""
    dedans = projets.contenu(params, projet)
    trouvees, sans = [], [v["nom"] for v in dedans["adoptees"]]
    deployes = {l["nom"] for l in catalogue.labs(params) if l["machines"]}
    for lab in dedans["labs"]:
        if lab["nom"] not in deployes:
            continue
        if assistant.existe(params, lab["nom"]):
            trouvees.append(creation.en_place(params, lab["nom"]))
        else:
            sans.append(lab["nom"])
    for infra in catalogue.infras(params):   # décrites, pas encore créées
        if (infra.origine == "perso" and infra.topo and infra.nom == infra.lab and infra.lab not in deployes
                and projets.place(params, projets.cle_lab(infra.lab)) == projet):
            trouvees.append(assistant.lire(params, infra.lab))
    return trouvees, sans


# Partager ---------------------------------------------------------------------------------------------------

def _alleger(donnees: dict) -> tuple[dict, list[str]]:
    """Description sans rien de personnel : scripts, listes d'utilisateurs et chemins d'ISO restent sur ce PC."""
    donnees, retires = copy.deepcopy(donnees), []
    if donnees.get("utilisateurs"):
        retires.append("la liste d'utilisateurs")
    for m in list(donnees.get("machines", [])):
        if m.get("modele") == "libre":
            assistant.retirer_machine(donnees, m["nom"])
            retires.append(f"{m['nom']} (installée depuis ton ISO)")
        elif m.get("script"):
            retires.append(f"le script de {m['nom']}")
    donnees["machines"] = [{k: v for k, v in m.items() if k in CLES_MACHINE} for m in donnees.get("machines", [])]
    return {k: donnees[k] for k in donnees if k in CLES}, retires


def exportables(params: Parametres, projet: str) -> tuple[list[dict], list[str]]:
    """(descriptions à écrire dans le fichier, ce qui n'y sera pas)."""
    trouvees, sans = descriptions(params, projet)
    legeres, retires = [], [f"{n} (créée sans ForgeWright)" for n in sans]
    for donnees in trouvees:
        legere, ote = _alleger(donnees)
        retires += ote
        if legere["machines"] or legere.get("zones"):
            legeres.append(legere)
    return legeres, retires


def exporter(params: Parametres, projet: str) -> str:
    """Contenu du fichier de partage."""
    legeres, _ = exportables(params, projet)
    if not legeres:
        raise ValueError("rien à partager : ce projet n'a pas de VM décrite par ForgeWright")
    nom = projets.nom(params, projet)
    # Aller-retour en JSON : un même objet cité deux fois s'écrirait « &id001 », refusé à la lecture.
    corps = json.loads(json.dumps({MARQUE: FORMAT, "projet": nom, "infras": legeres}))
    texte = ("# Projet ForgeWright partagé : à ouvrir dans « Mes VMs », avec « Ouvrir un projet partagé ».\n"
             "# Description seule : ni mot de passe, ni contenu de VM.\n"
             + yaml.safe_dump(corps, sort_keys=False, allow_unicode=True, width=110))
    if len(texte) > TAILLE_MAX:
        raise ValueError("projet trop gros pour être partagé")
    return texte


def nom_fichier(params: Parametres, projet: str) -> str:
    return projets.slug(projets.nom(params, projet)) + SUFFIXE


# Lire un fichier reçu -----------------------------------------------------------------------------------------

def _simples(valeur, ou: str, profondeur: int = 0) -> None:
    """Refuse tout texte qui n'est pas un simple nom : ces valeurs finissent dans des scripts et des commandes."""
    if profondeur > 8:
        raise ValueError(f"fichier refusé : {ou} est trop compliqué")
    if isinstance(valeur, dict):
        for cle, contenu in valeur.items():
            _simples(cle, ou, profondeur + 1)
            _simples(contenu, ou, profondeur + 1)
    elif isinstance(valeur, list):
        for contenu in valeur:
            _simples(contenu, ou, profondeur + 1)
    elif isinstance(valeur, str):
        if not SIMPLE.fullmatch(valeur):
            raise ValueError(f"fichier refusé : valeur inattendue dans {ou} ({valeur[:40]!r})")
    elif valeur is not None and not isinstance(valeur, (bool, int)):
        raise ValueError(f"fichier refusé : valeur inattendue dans {ou}")


def _controler(donnees, numero: int) -> dict:
    ou = f"l'infra {numero}"
    if not isinstance(donnees, dict) or not isinstance(donnees.get("machines"), list):
        raise ValueError(f"fichier refusé : {ou} n'est pas lisible")
    _simples(donnees, ou)
    inconnues = set(donnees) - CLES
    machines = donnees["machines"]
    if len(machines) > MACHINES_MAX:
        raise ValueError(f"fichier refusé : plus de {MACHINES_MAX} machines")
    for m in machines:
        if not isinstance(m, dict):
            raise ValueError(f"fichier refusé : {ou} n'est pas lisible")
        inconnues |= set(m) - CLES_MACHINE
    if inconnues:
        raise ValueError(f"fichier refusé : « {', '.join(sorted(map(str, inconnues)))} » n'a rien à faire dans un projet partagé")
    # « lab » manque dans le fichier : il est choisi sur ce PC, comme le numéro de site.
    topo, erreurs = charger_donnees({**copy.deepcopy(donnees), "lab": "partage"}, catalogue.EXEMPLES)
    if topo is None or erreurs:
        raise ValueError("fichier refusé : " + " ; ".join(erreurs[:3]))
    for m in topo.machines:
        if m.modele not in CATALOGUE or m.modele == "opnsense":
            raise ValueError(f"{m.nom} : le système « {m.modele} » n'existe pas dans ta version de ForgeWright")
        autres = (set(m.roles) - ROLES) | (set(noms_services(m)) - SERVICES)
        if autres:
            raise ValueError(f"{m.nom} : « {', '.join(sorted(autres))} » n'existe pas dans ta version de ForgeWright")
    return donnees


def lire(texte: str) -> tuple[str, list[dict]]:
    """(nom du projet, descriptions) d'un fichier de partage ; ValueError si quoi que ce soit étonne."""
    if len(texte) > TAILLE_MAX:
        raise ValueError("fichier trop gros pour un projet ForgeWright")
    texte = texte.lstrip("\ufeff")   # ajouté par le Bloc-notes
    try:
        if any(isinstance(ev, yaml.AliasEvent) for ev in yaml.parse(texte, Loader=yaml.SafeLoader)):
            raise ValueError("fichier refusé : il contient des renvois")
        contenu = yaml.safe_load(texte)
    except (yaml.YAMLError, RecursionError, UnicodeError):
        raise ValueError("ce fichier n'est pas un projet ForgeWright") from None
    if not isinstance(contenu, dict) or MARQUE not in contenu:
        raise ValueError("ce fichier n'est pas un projet ForgeWright (il se termine par .forgewright.yml)")
    if contenu[MARQUE] != FORMAT:
        raise ValueError("ce projet vient d'une version plus récente : mets ForgeWright à jour pour l'ouvrir")
    infras = contenu.get("infras")
    if not isinstance(infras, list) or not 1 <= len(infras) <= INFRAS_MAX:
        raise ValueError("ce fichier ne décrit aucune VM")
    lues = [_controler(d, i) for i, d in enumerate(infras, 1)]
    if sum(1 for d in lues if (d.get("pare-feu") or {}).get("type") != "aucun") > 1:
        raise ValueError("fichier refusé : un projet n'a qu'un pare-feu")
    noms = [m["nom"].upper() for d in lues for m in d["machines"]]
    if len(noms) != len(set(noms)):
        raise ValueError("fichier refusé : deux machines portent le même nom")
    nom = contenu.get("projet")
    return (" ".join(nom.split())[:projets.LONGUEUR] if isinstance(nom, str) and projets.slug(nom) else "Projet partagé"), lues


# Créer la copie --------------------------------------------------------------------------------------------------

def nom_propose(params: Parametres, base: str, suffixe: str = "") -> str:
    """« TP GLPI (copie) », puis « TP GLPI (copie 2) »... ; sans suffixe : « TP GLPI », puis « TP GLPI (2) »."""
    for n in range(1, 1000):
        fin = " ".join(x for x in (suffixe, str(n) if n > 1 else "") if x)
        fin = f" ({fin})" if fin else ""
        nom = base[:projets.LONGUEUR - len(fin)].rstrip() + fin
        if projets.par_nom(params, nom) is None and projets.slug(nom) != "sans-projet":
            return nom
    raise ValueError("choisis un nom de projet")


def _hyperviseur(voulu: str | None) -> str:
    """Celui de la description s'il est sur ce PC, sinon celui qui y est."""
    presents = [h for h in ("virtualbox", "vmware") if catalogue.hyperviseurs()[h]["present"]]
    return voulu if voulu in presents else (presents + [voulu if voulu in catalogue.LOCAUX else "virtualbox"])[0]


def preparer(params: Parametres, nom: str, sources: list[dict], ici: bool) -> list[creation.Composition]:
    """Compositions prêtes à enregistrer, avec un nom d'infra et un réseau libres. N'écrit rien.
    ici : copie d'un projet de ce PC (sa taille de VM est gardée)."""
    if not sources:
        raise ValueError("rien à copier : ce projet n'a pas de VM décrite par ForgeWright")
    sites = {i.topo.site.id for i in catalogue.infras(params) if i.topo and i.origine == "perso"}
    noms = {l["nom"] for l in catalogue.labs(params)} | {i.nom for i in catalogue.infras(params) if i.origine == "perso"}
    compos = []
    for source in sources:
        donnees = copy.deepcopy(source)
        seule = (donnees.get("pare-feu") or {}).get("type") == "aucun" and len(donnees["machines"]) == 1
        base = projets.slug(nom, 22 if seule else 36) or "projet"
        base = f"{base}-{projets.slug(donnees['machines'][0]['nom'])}" if seule else base
        lab = next(n for n in [base] + [f"{base}-{i}" for i in range(2, 200)] if n not in noms)
        libre = next((n for n in range(1, 255) if n not in sites), None)
        if libre is None:
            raise ValueError("plus aucun réseau libre : supprime d'abord un projet")
        noms.add(lab)
        sites.add(libre)
        donnees.update({"lab": lab, "hyperviseur": _hyperviseur(donnees.get("hyperviseur")),
                        "profil": donnees.get("profil") if ici and donnees.get("profil") else assistant.profil_conseille(),
                        "site": {**donnees["site"], "id": libre}})
        compo = creation.Composition(donnees, creation.lignes_de(donnees), True, lab, projet=None, projet_nom=nom)
        compos.append(creation._verifier(params, compo))
    return compos


def enregistrer(params: Parametres, nom: str, compos: list[creation.Composition]) -> str:
    """Crée le projet et écrit ses descriptions ; renvoie son identifiant. En cas d'échec, rien ne reste."""
    erreurs = [x for c in compos for x in c.erreurs]
    if erreurs:
        raise ValueError(" ; ".join(erreurs))
    projet = projets.creer(params, nom)
    try:
        for compo in compos:
            assistant.ecrire(params, compo.donnees)
            projets.ranger(params, projets.cle_lab(compo.lab), projet, derniere=True)
    except Exception:
        annuler(params, projet, compos)
        raise
    return projet


def annuler(params: Parametres, projet: str, compos: list[creation.Composition]) -> None:
    for compo in compos:
        assistant.chemin(params, compo.lab).unlink(missing_ok=True)
        projets.oublier(params, projets.cle_lab(compo.lab))
    projets.supprimer(params, projet)
