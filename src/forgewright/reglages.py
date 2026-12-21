"""Réglages de l'utilisateur, gardés dans le dossier de données (reglages.json)."""

from __future__ import annotations

import json

from forgewright.config import Parametres

DEFAUTS = {"vm_visibles": True}   # fenêtres des VM affichées dans l'hyperviseur (sinon en arrière-plan)


def lire(params: Parametres | None = None) -> dict:
    params = params or Parametres.charger()
    try:
        valeurs = json.loads((params.racine / "reglages.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        valeurs = {}
    return {**DEFAUTS, **{k: v for k, v in valeurs.items() if k in DEFAUTS}}


def ecrire(params: Parametres, **valeurs) -> dict:
    actuels = {**lire(params), **{k: v for k, v in valeurs.items() if k in DEFAUTS}}
    params.racine.mkdir(parents=True, exist_ok=True)
    (params.racine / "reglages.json").write_text(json.dumps(actuels, indent=2), encoding="utf-8")
    return actuels


def vm_visibles() -> bool:
    return bool(lire().get("vm_visibles", True))
