"""Permet de lancer ForgeWright avec « python -m forgewright »."""

import os
import sys

# Lancé par le raccourci (pythonw.exe, sans console) : pas de sortie standard. Les messages partent dans le vide
# plutôt que de faire échouer l'affichage.
for _flux in ("stdout", "stderr"):
    if getattr(sys, _flux) is None:
        setattr(sys, _flux, open(os.devnull, "w", encoding="utf-8"))

from forgewright.cli import app  # noqa: E402

app(prog_name="forgewright")
