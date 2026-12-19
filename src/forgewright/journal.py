"""Journal des actions de ForgeWright.

Chaque action est horodatée dans un fichier par mois
(journaux/forgewright-AAAA-MM.log). Aucun secret ne doit y être écrit.
"""

from __future__ import annotations

import logging
from datetime import date

from forgewright.config import Parametres

FORMAT = "%(asctime)s | %(levelname)-8s | %(message)s"


def obtenir_journal(params: Parametres) -> logging.Logger:
    journal = logging.getLogger("forgewright")
    for ancien in list(journal.handlers):
        journal.removeHandler(ancien)
        ancien.close()
    params.journaux.mkdir(parents=True, exist_ok=True)
    fichier = params.journaux / f"forgewright-{date.today():%Y-%m}.log"
    gestionnaire = logging.FileHandler(fichier, encoding="utf-8")
    gestionnaire.setFormatter(logging.Formatter(FORMAT, datefmt="%Y-%m-%d %H:%M:%S"))
    journal.addHandler(gestionnaire)
    journal.setLevel(logging.INFO)
    journal.propagate = False
    return journal
