"""Affiche la section d'une version dans CHANGELOG.md (notes de la release GitHub), suivie de l'installation."""
import re
import sys
from pathlib import Path

version = sys.argv[1]
texte = Path(__file__).resolve().parent.parent.joinpath("CHANGELOG.md").read_text(encoding="utf-8")
morceau = re.search(rf"^## {re.escape(version)}\b.*?$\n(.*?)(?=^## |\Z)", texte, re.M | re.S)
if not morceau:
    sys.exit(f"Version {version} absente de CHANGELOG.md")
print(morceau.group(1).strip())
print(f"""
## Installation

Page de téléchargement, commandes Windows et Linux : https://lb-infra.github.io/forgewright/#telecharger

Le fichier `forgewright-{version}-py3-none-any.whl` s'installe dans un environnement Python (aucun exécutable à
signer : il fonctionne avec Smart App Control). Empreintes : `SHA256SUMS.txt`. Provenance :
`gh attestation verify forgewright-{version}-py3-none-any.whl --repo lb-infra/forgewright`.""")
