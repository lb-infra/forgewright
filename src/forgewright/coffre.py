"""Coffre de secrets chiffré.

Les secrets (mots de passe des labs, comptes de service) sont stockés dans un
seul fichier chiffré. La clé est dérivée d'un mot de passe maître avec scrypt,
puis le contenu est chiffré et authentifié avec Fernet (AES-128-CBC + HMAC-SHA256).
Le mot de passe maître n'est jamais enregistré.
"""

from __future__ import annotations

import base64
import json
import os
import secrets
import string
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

LONGUEUR_MIN_MAITRE = 12
SYMBOLES = "-_!@#%+="


class ErreurCoffre(Exception):
    """Erreur d'utilisation du coffre (mot de passe faux, secret absent...)."""


def _cle(mot_de_passe: str, sel: bytes) -> Fernet:
    kdf = Scrypt(salt=sel, length=32, n=2**15, r=8, p=1)
    return Fernet(base64.urlsafe_b64encode(kdf.derive(mot_de_passe.encode("utf-8"))))


def generer_mot_de_passe(longueur: int = 20, simple: bool = False) -> str:
    """Mot de passe aléatoire conforme à la complexité Active Directory.

    simple=True donne un mot de passe court et lisible pour le mode examen
    (par exemple Lab4821!), conforme lui aussi aux règles AD par défaut.
    """
    if simple:
        return f"Lab{secrets.randbelow(9000) + 1000}!"
    alphabet = string.ascii_letters + string.digits + SYMBOLES
    while True:
        mdp = "".join(secrets.choice(alphabet) for _ in range(longueur))
        if (any(c.islower() for c in mdp) and any(c.isupper() for c in mdp)
                and any(c.isdigit() for c in mdp) and any(c in SYMBOLES for c in mdp)):
            return mdp


class Coffre:
    FICHIER = "secrets.vfc"

    def __init__(self, dossier: Path) -> None:
        self.chemin = dossier / self.FICHIER

    def existe(self) -> bool:
        return self.chemin.exists()

    def creer(self, mot_de_passe: str) -> None:
        if self.existe():
            raise ErreurCoffre("Le coffre existe déjà.")
        if len(mot_de_passe) < LONGUEUR_MIN_MAITRE:
            raise ErreurCoffre(f"Le mot de passe maître doit faire au moins {LONGUEUR_MIN_MAITRE} caractères.")
        self._ecrire(mot_de_passe, os.urandom(16), {})

    def ouvrir(self, mot_de_passe: str) -> dict[str, str]:
        if not self.existe():
            raise ErreurCoffre("Aucun coffre : lancer d'abord « forgewright coffre creer ».")
        contenu = json.loads(self.chemin.read_text(encoding="utf-8"))
        sel = base64.b64decode(contenu["sel"])
        try:
            clair = _cle(mot_de_passe, sel).decrypt(contenu["donnees"].encode("ascii"))
        except InvalidToken:
            raise ErreurCoffre("Mot de passe maître incorrect, ou coffre modifié.") from None
        return json.loads(clair)

    def definir(self, mot_de_passe: str, nom: str, valeur: str) -> None:
        donnees = self.ouvrir(mot_de_passe)
        donnees[nom] = valeur
        self._ecrire(mot_de_passe, self._sel(), donnees)

    def lire(self, mot_de_passe: str, nom: str) -> str:
        donnees = self.ouvrir(mot_de_passe)
        if nom not in donnees:
            raise ErreurCoffre(f"Aucun secret nommé « {nom} ».")
        return donnees[nom]

    def supprimer(self, mot_de_passe: str, nom: str) -> None:
        donnees = self.ouvrir(mot_de_passe)
        if donnees.pop(nom, None) is None:
            raise ErreurCoffre(f"Aucun secret nommé « {nom} ».")
        self._ecrire(mot_de_passe, self._sel(), donnees)

    def _sel(self) -> bytes:
        return base64.b64decode(json.loads(self.chemin.read_text(encoding="utf-8"))["sel"])

    def _ecrire(self, mot_de_passe: str, sel: bytes, donnees: dict[str, str]) -> None:
        jeton = _cle(mot_de_passe, sel).encrypt(json.dumps(donnees).encode("utf-8"))
        contenu = {"version": 1, "sel": base64.b64encode(sel).decode("ascii"), "donnees": jeton.decode("ascii")}
        self.chemin.parent.mkdir(parents=True, exist_ok=True)
        temporaire = self.chemin.with_suffix(".tmp")
        temporaire.write_text(json.dumps(contenu), encoding="utf-8")
        if os.name != "nt":
            os.chmod(temporaire, 0o600)
        os.replace(temporaire, self.chemin)
