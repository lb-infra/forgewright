"""Dépôt local d'ISO : téléchargement depuis la source officielle et vérification.

Le téléchargement reprend là où il s'est arrêté en cas de coupure (fichier .part),
puis l'ISO n'est gardé que si son empreinte SHA-512 correspond au fichier de
sommes officiel de l'éditeur, téléchargé en HTTPS depuis le même site.
"""

from __future__ import annotations

import re
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from vforge.config import Parametres

TAILLE_BLOC = 1024 * 1024
ESSAIS = 5


class ErreurDepot(Exception):
    """Erreur de téléchargement ou de vérification d'un ISO."""


@dataclass(frozen=True)
class SourceIso:
    modele: str
    base: str
    fichier_sommes: str
    motif: str
    nom_sommes_local: str


SOURCES = {
    "debian13": SourceIso(
        modele="debian13",
        base="https://cdimage.debian.org/debian-cd/current/amd64/iso-cd/",
        fichier_sommes="SHA512SUMS",
        motif=r"^debian-13\.\d+\.\d+-amd64-netinst\.iso$",
        nom_sommes_local="debian-13-SHA512SUMS",
    ),
}


def lire_sommes(texte: str) -> dict[str, str]:
    sommes = {}
    for ligne in texte.splitlines():
        morceaux = ligne.split()
        if len(morceaux) == 2:
            sommes[morceaux[1].lstrip("*")] = morceaux[0].lower()
    return sommes


def nom_iso(sommes: dict[str, str], source: SourceIso) -> str:
    noms = [nom for nom in sommes if re.match(source.motif, nom)]
    if len(noms) != 1:
        raise ErreurDepot(f"Impossible de trouver un ISO unique dans {source.fichier_sommes} ({len(noms)} trouvé(s)).")
    return noms[0]


def telecharger(url: str, destination: Path, afficher=print, ouvrir=urllib.request.urlopen,
                essais: int = ESSAIS) -> None:
    """Télécharge url vers destination, avec reprise après coupure."""
    partiel = destination.with_name(destination.name + ".part")
    for essai in range(1, essais + 1):
        deja = partiel.stat().st_size if partiel.exists() else 0
        requete = urllib.request.Request(url, headers={"User-Agent": "VForge"})
        if deja:
            requete.add_header("Range", f"bytes={deja}-")
        try:
            with ouvrir(requete, timeout=60) as reponse:
                reprise = deja and getattr(reponse, "status", 200) == 206
                if deja and not reprise:
                    deja = 0
                total = int(reponse.headers.get("Content-Length") or 0) + deja
                palier = 0
                with partiel.open("ab" if reprise else "wb") as sortie:
                    while bloc := reponse.read(TAILLE_BLOC):
                        sortie.write(bloc)
                        deja += len(bloc)
                        if total and deja * 10 // total > palier:
                            palier = deja * 10 // total
                            afficher(f"  {palier * 10} % ({deja / 1024**2:.0f} / {total / 1024**2:.0f} Mo)")
            if total and deja < total:
                raise OSError("transfert incomplet")
            partiel.replace(destination)
            return
        except OSError as exc:
            if essai == essais:
                raise ErreurDepot(f"Téléchargement impossible après {essais} essais : {exc}") from None
            afficher(f"  coupure ({exc}), reprise dans 5 s (essai {essai + 1}/{essais})")
            time.sleep(5)


def recuperer(params: Parametres, nom_modele: str, afficher=print, ouvrir=urllib.request.urlopen) -> Path:
    """Télécharge l'ISO officiel le plus récent du modèle et le vérifie."""
    from vforge.modeles import sha512

    if nom_modele not in SOURCES:
        raise ErreurDepot(f"Pas de téléchargement automatique pour « {nom_modele} ».")
    source = SOURCES[nom_modele]
    params.iso.mkdir(parents=True, exist_ok=True)

    afficher(f"Lecture des sommes officielles : {source.base}{source.fichier_sommes}")
    requete = urllib.request.Request(source.base + source.fichier_sommes, headers={"User-Agent": "VForge"})
    with ouvrir(requete, timeout=60) as reponse:
        texte = reponse.read().decode("utf-8")
    sommes = lire_sommes(texte)
    nom = nom_iso(sommes, source)
    (params.iso / source.nom_sommes_local).write_text(texte, encoding="utf-8")

    iso = params.iso / nom
    if iso.exists() and sha512(iso) == sommes[nom]:
        afficher(f"{nom} est déjà présent et conforme.")
        return iso
    afficher(f"Téléchargement de {nom}")
    telecharger(source.base + nom, iso, afficher=afficher, ouvrir=ouvrir)
    afficher("Vérification de l'empreinte SHA-512...")
    if sha512(iso) != sommes[nom]:
        iso.unlink()
        raise ErreurDepot(f"Empreinte incorrecte pour {nom} : fichier supprimé, relancer le téléchargement.")
    afficher(f"{nom} téléchargé et conforme.")
    return iso
