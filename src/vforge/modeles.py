"""Construction des modèles de VM (golden images) avec Packer.

Principes :
- l'ISO doit être présent dans le dépôt local et son empreinte SHA-512 doit
  figurer dans un fichier de sommes officiel (*SHA512SUMS*) à côté de lui ;
- chaque construction produit une nouvelle version dans son propre dossier
  (modeles/<nom>/<AAAAMMJJ-HHMM>) : une version existante n'est jamais écrasée,
  car des clones liés peuvent en dépendre ;
- le mot de passe de construction est aléatoire, passé par l'environnement
  (jamais sur la ligne de commande) et verrouillé à la fin ;
- la clé privée SSH de VForge est rangée dans le coffre chiffré, seule la clé
  publique est écrite en clair.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from datetime import datetime
from logging import Logger
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from vforge import __version__
from vforge.coffre import Coffre, generer_mot_de_passe
from vforge.config import Parametres

DOSSIER_PACKER = Path(__file__).parent / "packer"
SECRET_CLE_SSH = "ssh/vforge"
FICHIER_CLE_PUBLIQUE = "vforge_ed25519.pub"


class ErreurModele(Exception):
    """Erreur lors de la préparation ou de la construction d'un modèle."""


@dataclass(frozen=True)
class Modele:
    nom: str
    description: str
    motif_iso: str

    @property
    def dossier_packer(self) -> Path:
        return DOSSIER_PACKER / self.nom


CATALOGUE = {
    "debian13": Modele("debian13", "Debian 13 (trixie), base des serveurs Linux", "debian-13*-amd64-netinst.iso"),
}


def obtenir(nom: str) -> Modele:
    if nom not in CATALOGUE:
        raise ErreurModele(f"Modèle inconnu « {nom} ». Disponibles : {', '.join(CATALOGUE)}")
    return CATALOGUE[nom]


def _cle_version(chemin: Path) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", chemin.name))


def trouver_iso(params: Parametres, modele: Modele) -> Path:
    """Renvoie l'ISO le plus récent correspondant au modèle (13.10 passe après 13.9)."""
    isos = sorted(params.iso.glob(modele.motif_iso), key=_cle_version)
    if not isos:
        raise ErreurModele(f"Aucun ISO « {modele.motif_iso} » dans {params.iso}. "
                           f"Le télécharger avec « vforge depot telecharger {modele.nom} ».")
    return isos[-1]


def sha512(chemin: Path) -> str:
    empreinte = hashlib.sha512()
    with chemin.open("rb") as fichier:
        for bloc in iter(lambda: fichier.read(1024 * 1024), b""):
            empreinte.update(bloc)
    return empreinte.hexdigest()


def verifier_iso(iso: Path) -> str:
    """Vérifie l'ISO contre un fichier de sommes officiel placé à côté de lui."""
    attendues: dict[str, str] = {}
    for sommes in iso.parent.glob("*SHA512SUMS*"):
        if sommes.suffix in (".sign", ".asc", ".gpg"):
            continue
        for ligne in sommes.read_text(encoding="utf-8", errors="replace").splitlines():
            morceaux = ligne.split()
            if len(morceaux) == 2:
                attendues[morceaux[1].lstrip("*")] = morceaux[0].lower()
    if iso.name not in attendues:
        raise ErreurModele(
            f"Aucune empreinte officielle pour {iso.name}. Lancer « vforge depot telecharger » "
            f"pour récupérer l'ISO et ses sommes officielles."
        )
    calculee = sha512(iso)
    if calculee != attendues[iso.name]:
        raise ErreurModele(f"Empreinte incorrecte pour {iso.name} : fichier corrompu ou modifié.")
    return calculee


def cle_publique_ssh(params: Parametres, coffre: Coffre, maitre: str) -> str:
    """Renvoie la clé publique SSH de VForge, et crée la paire au premier appel."""
    publique = params.coffre / FICHIER_CLE_PUBLIQUE
    if publique.exists() and SECRET_CLE_SSH in coffre.ouvrir(maitre):
        return publique.read_text(encoding="utf-8").strip()
    privee = Ed25519PrivateKey.generate()
    texte_prive = privee.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH, serialization.NoEncryption()
    ).decode("ascii")
    texte_public = privee.public_key().public_bytes(
        serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH
    ).decode("ascii") + " vforge"
    coffre.definir(maitre, SECRET_CLE_SSH, texte_prive)
    publique.write_text(texte_public + "\n", encoding="utf-8")
    return texte_public


def trouver_packer() -> str:
    chemin = shutil.which("packer")
    if not chemin:
        raise ErreurModele("Packer est introuvable : vérifier son installation et la variable PATH.")
    return chemin


def versions(params: Parametres, modele: Modele) -> list[Path]:
    dossier = params.modeles / modele.nom
    if not dossier.exists():
        return []
    return sorted(p for p in dossier.iterdir() if (p / "modele.json").exists())


def environnement_packer(params: Parametres, iso: Path, empreinte: str, sortie: Path,
                         mot_de_passe: str, cle_publique: str, headless: bool) -> dict[str, str]:
    env = dict(os.environ)
    env.update({
        "PACKER_PLUGIN_PATH": str(params.plugins_packer),
        "PACKER_CACHE_DIR": str(params.racine / "depot" / "packer-cache"),
        "CHECKPOINT_DISABLE": "1",
        "PKR_VAR_iso_url": iso.as_posix(),
        "PKR_VAR_iso_checksum": f"sha512:{empreinte}",
        "PKR_VAR_output_directory": sortie.as_posix(),
        "PKR_VAR_build_password": mot_de_passe,
        "PKR_VAR_ssh_public_key": cle_publique,
        "PKR_VAR_headless": "true" if headless else "false",
    })
    return env


def _executer(commande: list[str], env: dict[str, str], journal_packer: Path, afficher) -> int:
    with journal_packer.open("a", encoding="utf-8") as sortie:
        sortie.write(f"$ {' '.join(commande)}\n")
        processus = subprocess.Popen(commande, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     text=True, encoding="utf-8", errors="replace")
        interrompu = False
        while True:
            try:
                for ligne in processus.stdout:
                    sortie.write(ligne)
                    sortie.flush()
                    afficher(ligne.rstrip())
                break
            except KeyboardInterrupt:
                # Ctrl+C est aussi reçu par Packer : on le laisse éteindre la VM
                # et supprimer ses fichiers avant de rendre la main.
                interrompu = True
                afficher("Interruption demandée : Packer arrête la VM et nettoie, patienter...")
        code = processus.wait()
        if interrompu:
            raise ErreurModele("Construction interrompue. La VM et ses fichiers ont été nettoyés par Packer.")
        return code


def construire(params: Parametres, journal: Logger, modele: Modele, maitre: str,
               headless: bool = True, afficher=print) -> Path:
    """Construit une nouvelle version du modèle et renvoie son dossier."""
    packer = trouver_packer()
    iso = trouver_iso(params, modele)
    afficher(f"ISO : {iso.name} - vérification de l'empreinte SHA-512...")
    empreinte = verifier_iso(iso)
    afficher("Empreinte conforme à la somme officielle.")

    coffre = Coffre(params.coffre)
    cle_publique = cle_publique_ssh(params, coffre, maitre)

    version = datetime.now().strftime("%Y%m%d-%H%M")
    sortie = params.modeles / modele.nom / version
    if sortie.exists():
        raise ErreurModele(f"La version {version} existe déjà : attendre une minute et relancer.")
    params.plugins_packer.mkdir(parents=True, exist_ok=True)
    params.journaux.mkdir(parents=True, exist_ok=True)
    journal_packer = params.journaux / f"packer-{modele.nom}-{version}.log"

    env = environnement_packer(params, iso, empreinte, sortie, generer_mot_de_passe(24), cle_publique, headless)
    journal.info("Modèle %s : construction de la version %s depuis %s", modele.nom, version, iso.name)
    dossier = str(modele.dossier_packer)
    for etape in (["init", dossier], ["validate", dossier], ["build", "-timestamp-ui", dossier]):
        afficher(f"==> packer {etape[0]}")
        code = _executer([packer, *etape], env, journal_packer, afficher)
        if code != 0:
            journal.error("Modèle %s : échec de « packer %s » (code %d)", modele.nom, etape[0], code)
            raise ErreurModele(f"Échec de « packer {etape[0]} ». Détails : {journal_packer}")

    infos = {
        "modele": modele.nom,
        "version": version,
        "date": datetime.now().isoformat(timespec="seconds"),
        "iso": iso.name,
        "sha512": empreinte,
        "vforge": __version__,
    }
    (sortie / "modele.json").write_text(json.dumps(infos, indent=2, ensure_ascii=False), encoding="utf-8")
    journal.info("Modèle %s : version %s construite dans %s", modele.nom, version, sortie)
    return sortie
