"""Création de petites images ISO (fichiers de configuration pour l'installation Windows)."""

from __future__ import annotations

import io
from pathlib import Path

import pycdlib


def creer_iso(destination: Path, fichiers: dict[str, bytes | Path], volume: str = "FORGEWRIGHT") -> Path:
    """Écrit un ISO contenant les fichiers donnés (nom -> contenu ou chemin), noms longs Joliet."""
    image = pycdlib.PyCdlib()
    image.new(joliet=3, vol_ident=volume)
    for numero, (nom, contenu) in enumerate(sorted(fichiers.items())):
        donnees = contenu.read_bytes() if isinstance(contenu, Path) else contenu
        nom_court = f"/F{numero:06d}.DAT;1"
        image.add_fp(io.BytesIO(donnees), len(donnees), nom_court, joliet_path=f"/{nom}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    image.write(str(destination))
    image.close()
    return destination
