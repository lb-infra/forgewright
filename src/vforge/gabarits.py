"""Rendu des gabarits de réponses automatiques (preseed Debian, autounattend Windows).

Syntaxe reprise de Packer pour ne pas réécrire les gabarits déjà validés :
${variable} pour une valeur, et %{ if variable ~} ... %{ endif ~} pour un bloc
conditionnel (variable booléenne).
"""

from __future__ import annotations

import re

_BLOC = re.compile(r"%\{\s*if\s+(\w+)\s*~?\}\n?(.*?)%\{\s*endif\s*~?\}\n?", re.S)
_VALEUR = re.compile(r"\$\{(\w+)\}")


class ErreurGabarit(Exception):
    """Variable manquante dans un gabarit."""


def rendre(texte: str, variables: dict[str, object]) -> str:
    def bloc(m: re.Match) -> str:
        if m.group(1) not in variables:
            raise ErreurGabarit(f"Variable de gabarit manquante : {m.group(1)}")
        return m.group(2) if variables[m.group(1)] in (True, "true", "1") else ""

    def valeur(m: re.Match) -> str:
        if m.group(1) not in variables:
            raise ErreurGabarit(f"Variable de gabarit manquante : {m.group(1)}")
        return str(variables[m.group(1)])

    return _VALEUR.sub(valeur, _BLOC.sub(bloc, texte))
