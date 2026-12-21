"""Emplacement des données de ForgeWright.

Les données (ISO, modèles, labs, secrets, journaux) vivent hors du dépôt de
code, sous un dossier racine : C:\\ForgeWright sous Windows ; sous Linux ~/ForgeWright (dossier personnel,
sans droits administrateur), ou /srv/forgewright s'il existe déjà (installations antérieures à la 2.4.0).
La variable d'environnement FORGEWRIGHT_RACINE permet de choisir un autre dossier,
par exemple un disque externe ou un mini PC.

Le projet s'appelait VForge jusqu'à la version 1.0.0 : si seul l'ancien dossier
(C:\\VForge, /srv/vforge) existe, il est repris tel quel, et l'ancienne variable
VFORGE_RACINE est encore lue. Rien n'est déplacé automatiquement.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

SOUS_DOSSIERS = ("depot/iso", "depot/paquets", "modeles", "paquets", "labs", "coffre", "journaux")


RACINE = Path("C:/ForgeWright") if os.name == "nt" else Path("/srv/forgewright")
RACINE_PERSONNELLE = Path.home() / "ForgeWright"   # Linux : installation sans droits administrateur
RACINE_HISTORIQUE = Path("C:/VForge") if os.name == "nt" else Path("/srv/vforge")


def racine_par_defaut() -> Path:
    if not RACINE.exists() and RACINE_HISTORIQUE.is_dir():
        return RACINE_HISTORIQUE  # installation faite sous l'ancien nom (VForge 1.0.0), pas encore migrée
    if os.name != "nt" and not RACINE.exists():
        return RACINE_PERSONNELLE   # paquet installé par un étudiant : pas d'accès en écriture à /srv
    return RACINE


@dataclass(frozen=True)
class Parametres:
    racine: Path

    @classmethod
    def charger(cls) -> "Parametres":
        choisie = os.environ.get("FORGEWRIGHT_RACINE") or os.environ.get("VFORGE_RACINE")
        return cls(Path(choisie) if choisie else racine_par_defaut())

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
