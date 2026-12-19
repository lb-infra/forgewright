"""Utilisateurs du lab décrits dans un fichier CSV (comme un export RH ou Excel).

Format : UTF-8 (BOM accepté), séparateur « ; », une ligne d'en-tête :

    prenom;nom;service;fonction;groupes
    Camille;Durand;Informatique;Technicienne support;GLPI-Techniciens
    Hugo;Martin;Comptabilité;Comptable;

- service : une OU par service sous OU=<NETBIOS>/OU=Utilisateurs, et un groupe global GG_<Service> ;
- groupes (facultatif) : groupes supplémentaires séparés par « , » (ex. GLPI-Techniciens, GLPI-Admins) ;
- identifiant calculé : prenom.nom en minuscules sans accents, 20 caractères au plus, homonymes numérotés.

Le fichier est validé sur le PC, avant tout déploiement : une erreur arrête le plan avec son numéro de ligne.
"""

from __future__ import annotations

import csv
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

COLONNES = ("prenom", "nom", "service", "fonction", "groupes")
# Caractères refusés dans un nom d'OU ou de groupe (spéciaux dans un nom distinctif LDAP ou dans le CSV transmis).
INTERDITS = re.compile(r'[,+"\\<>;=/#|]')
LONGUEUR_IDENTIFIANT = 20  # sAMAccountName


@dataclass
class Compte:
    prenom: str
    nom: str
    service: str
    fonction: str = ""
    groupes: list[str] = field(default_factory=list)
    identifiant: str = ""

    @property
    def groupe_service(self) -> str:
        return f"GG_{sans_accents(self.service).replace(' ', '-')}"


def sans_accents(texte: str) -> str:
    return unicodedata.normalize("NFKD", texte).encode("ascii", "ignore").decode("ascii")


def identifiant_de(prenom: str, nom: str) -> str:
    brut = f"{prenom}.{nom}".lower()
    propre = re.sub(r"[^a-z0-9.-]", "", re.sub(r"[\s']+", "-", sans_accents(brut)))
    return propre[:LONGUEUR_IDENTIFIANT].strip(".-")


def lire(chemin: Path) -> tuple[list[Compte], list[str]]:
    """Lit et valide le CSV. Renvoie (comptes, erreurs) ; aucune erreur = fichier utilisable."""
    try:
        texte = chemin.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        return [], [f"{chemin.name} : encodage non UTF-8 (dans Excel : Enregistrer sous, CSV UTF-8)."]
    except OSError as exc:
        return [], [f"{chemin.name} : lecture impossible ({exc})."]
    lignes = list(csv.reader(texte.splitlines(), delimiter=";"))
    if not lignes:
        return [], [f"{chemin.name} : fichier vide."]
    entete = [c.strip().lower() for c in lignes[0]]
    manquantes = [c for c in COLONNES[:3] if c not in entete]
    if manquantes:
        return [], [f"{chemin.name} : colonnes manquantes ({', '.join(manquantes)}) ; attendu : {';'.join(COLONNES)}."]

    comptes, erreurs, pris = [], [], set()
    for numero, ligne in enumerate(lignes[1:], start=2):
        if not any(c.strip() for c in ligne):
            continue
        valeurs = {c: (ligne[i].strip() if i < len(ligne) else "") for i, c in enumerate(entete)}
        prenom, nom, service = valeurs.get("prenom", ""), valeurs.get("nom", ""), valeurs.get("service", "")
        groupes = [g.strip() for g in valeurs.get("groupes", "").split(",") if g.strip()]
        probleme = None
        if not (prenom and nom and service):
            probleme = "prénom, nom et service sont obligatoires"
        elif any(INTERDITS.search(v) for v in [prenom, nom, service, valeurs.get("fonction", ""), *groupes]):
            probleme = 'caractère interdit (, + " \\ < > ; = / # |)'
        elif "'" in service or any("'" in g for g in groupes):
            probleme = "apostrophe interdite dans un nom de service ou de groupe"
        elif len(service) > 60 or any(len(g) > 60 for g in groupes):
            probleme = "nom de service ou de groupe trop long (60 caractères au plus)"
        elif not identifiant_de(prenom, nom):
            probleme = "identifiant impossible à former à partir du prénom et du nom"
        if probleme:
            erreurs.append(f"{chemin.name}, ligne {numero} : {probleme}.")
            continue
        base = identifiant_de(prenom, nom)
        identifiant, n = base, 2
        while identifiant in pris:  # homonymes : camille.durand, camille.durand2...
            identifiant = f"{base[:LONGUEUR_IDENTIFIANT - len(str(n))]}{n}"
            n += 1
        pris.add(identifiant)
        comptes.append(Compte(prenom, nom, service, valeurs.get("fonction", ""), groupes, identifiant))
    if not comptes and not erreurs:
        erreurs.append(f"{chemin.name} : aucun utilisateur.")
    return comptes, erreurs


def vers_csv_windows(comptes: list[Compte]) -> str:
    """CSV transmis au contrôleur de domaine (identifiants déjà calculés), lu par Import-Csv."""
    lignes = ["Identifiant;Prenom;Nom;Service;Fonction;GroupeService;Groupes"]
    for c in comptes:
        lignes.append(";".join([c.identifiant, c.prenom, c.nom, c.service, c.fonction, c.groupe_service,
                                ",".join(c.groupes)]))
    return "\r\n".join(lignes) + "\r\n"
