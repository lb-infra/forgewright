"""Charte graphique ForgeWright (direction « Braise » du site) appliquée aux plannings.

Couleurs du site adaptées à un fond clair (lisible à l'écran comme à l'impression) et police Montserrat, fournie
dans polices/ (licence SIL Open Font License, voir polices/OFL.txt) pour un rendu identique sur tous les PC.
"""
import logging
from pathlib import Path

import matplotlib.pyplot as plt
from matplotlib import font_manager

OR = "#E09A2B"       # chemin critique : l'or des titres du site, un ton plus soutenu pour un fond clair
HALO = "#F6DCAD"     # halo sous le chemin critique
BRAISE = "#C4553A"   # repère du jour
MITHRIL = "#3E9E78"  # tâche terminée
GRIS = "#CBC1B8"     # autre tâche : gris chaud
ENCRE = "#33303F"    # texte : le fond crépusculaire du site
DOUX = "#7C7069"     # texte secondaire
FOND = "#FBF8F3"     # crème très clair
GRILLE = "#EAE3DA"
REPOS = "#F1EAE1"    # vacances


def appliquer() -> None:
    logging.getLogger("matplotlib.font_manager").setLevel(logging.ERROR)  # graisses voisines choisies, sans bruit
    for police in sorted(Path(__file__).with_name("polices").glob("*.ttf")):
        font_manager.fontManager.addfont(str(police))
    plt.rcParams.update({
        "font.family": ["Montserrat", "DejaVu Sans"],  # DejaVu Sans pour les signes absents de Montserrat
        "figure.facecolor": FOND, "axes.facecolor": FOND, "savefig.facecolor": FOND,
        "text.color": ENCRE, "svg.fonttype": "path",  # SVG lisible même sans la police installée
    })
