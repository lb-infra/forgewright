"""Emplacement des données de VForge.

Les données (ISO, modèles, labs, secrets, journaux) vivent hors du dépôt de
code, sous un dossier racine : C:\\VForge sous Windows, /srv/vforge sous Linux.
La variable d'environnement VFORGE_RACINE permet de choisir un autre dossier,
par exemple un disque externe ou un mini PC.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

SOUS_DOSSIERS = ("depot/iso", "depot/paquets", "modeles", "paquets", "labs", "coffre", "journaux")


def racine_par_defaut() -> Path:
    return Path("C:/VForge") if os.name == "nt" else Path("/srv/vforge")


@dataclass(frozen=True)
class Parametres:
    racine: Path

    @classmethod
    def charger(cls) -> "Parametres":
        return cls(Path(os.environ.get("VFORGE_RACINE") or racine_par_defaut()))

    @property
    def iso(self) -> Path:
        return self.racine / "depot" / "iso"

    @property
    def paquets(self) -> Path:
        return self.racine / "depot" / "paquets"


    @property
    def modeles(self) -> Path:
        return self.racine / "modeles"

    @property
    def modeles_compresses(self) -> Path:
        """Modèles compressés (VMDK streamOptimized et fiche), décompressés à la demande."""
        return self.racine / "paquets"

    @property
    def labs(self) -> Path:
        return self.racine / "labs"

    @property
    def coffre(self) -> Path:
        return self.racine / "coffre"

    @property
    def journaux(self) -> Path:
        return self.racine / "journaux"

    def dossiers(self) -> dict[str, Path]:
        return {nom: self.racine / nom for nom in SOUS_DOSSIERS}

    def initialiser(self) -> list[Path]:
        """Crée les dossiers manquants et renvoie ceux qui ont été créés."""
        crees = []
        for chemin in self.dossiers().values():
            if not chemin.exists():
                chemin.mkdir(parents=True)
                crees.append(chemin)
        return crees
