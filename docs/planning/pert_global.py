import math

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Circle, FancyArrowPatch

from planning_global import FICTIVES, PHASES, calculer

ORANGE, HALO, GRIS, ENCRE, DOUX = "#E59A2F", "#FBE3C0", "#A9A9A9", "#333333", "#888888"
tot, tard, crit, fin = calculer()
TACHES = [(c, l, d, a, b) for c, l, d, a, b, *_ in PHASES]
POS = {1: (0, 0), 2: (2.0, 0), 3: (4.0, 0), 4: (6.0, 0), 5: (8.0, 0), 11: (12.5, 0), 12: (18.6, 0),
       6: (9.6, 2.0), 7: (11.4, 2.0), 8: (13.2, 2.0), 9: (15.0, 2.0), 10: (16.8, 2.0)}
# Date réelle de chaque étape : fin de la dernière phase qui y arrive (début du projet pour l'étape 1)
DATES = {1: PHASES[0][5][0][0]}
for _c, _l, _d, _de, _a, _periodes, _r in PHASES:
    DATES[_a] = max(DATES.get(_a, _periodes[-1][1]), _periodes[-1][1])
R = 0.42
critiques_evts = {e for e in POS if tot[e] == tard[e]}
plt.rcParams["font.family"] = "DejaVu Sans"
fig, ax = plt.subplots(figsize=(20, 7.6), dpi=150)
ax.set_aspect("equal")
ax.axis("off")


def bord(p, q):
    (x1, y1), (x2, y2) = POS[p], POS[q]
    d = math.hypot(x2 - x1, y2 - y1)
    ux, uy = (x2 - x1) / d, (y2 - y1) / d
    return (x1 + ux * R, y1 + uy * R), (x2 - ux * (R + 0.02), y2 - uy * (R + 0.02))


def fleche(p, q, couleur, largeur, style="-", rad=0.0, halo=False):
    a, b = bord(p, q)
    if halo:
        ax.add_patch(FancyArrowPatch(a, b, arrowstyle="-", color=HALO, lw=10, connectionstyle=f"arc3,rad={rad}", zorder=1))
    ax.add_patch(FancyArrowPatch(a, b, arrowstyle="-|>,head_length=7,head_width=4", color=couleur, lw=largeur,
                                 ls=style, connectionstyle=f"arc3,rad={rad}", zorder=2, shrinkA=0, shrinkB=0))


DECALAGES = {"P5": (-0.55, 0.0), "P8": (0, 1.45), "P9": (0, -0.3), "P10": (0, -0.3), "P11": (0.55, 0.0), "P12": (0, 0.28), "P13": (0, 0.28)}
COURBES = {"P8": -0.75}
for code, libelle, duree, d, a in TACHES:
    critique = code in crit
    rad = COURBES.get(code, 0.0)
    fleche(d, a, ORANGE if critique else GRIS, 2.6 if critique else 1.4, rad=rad, halo=critique)
    (x1, y1), (x2, y2) = POS[d], POS[a]
    dx, dy = DECALAGES.get(code, (0, 0.28))
    ax.text((x1 + x2) / 2 + dx, (y1 + y2) / 2 + dy, f"{code} ({duree} j)", ha="center", va="center",
            fontsize=13, fontweight="bold", color="#555555" if not critique else ENCRE)
for d, a in FICTIVES:
    fleche(d, a, GRIS, 1.4, style=(0, (4, 3)))

for e, (x, y) in POS.items():
    critique = e in critiques_evts
    couleur = ORANGE if critique else ENCRE
    ax.add_patch(Circle((x, y), R, facecolor="white", edgecolor=couleur, lw=2.6 if critique else 1.6, zorder=3))
    ax.plot([x - R, x + R], [y, y], color=couleur, lw=1.2, zorder=4)
    ax.plot([x, x], [y - R, y], color=couleur, lw=1.2, zorder=4)
    ax.text(x, y + R * 0.45, str(e), ha="center", va="center", fontsize=15, fontweight="bold", color=ENCRE, zorder=5)
    ax.text(x - R * 0.48, y - R * 0.45, str(tot[e]), ha="center", va="center", fontsize=11.5, color=ENCRE, zorder=5)
    ax.text(x + R * 0.48, y - R * 0.45, str(tard[e]), ha="center", va="center", fontsize=11.5, color=ENCRE, zorder=5)
    ax.text(x, y - R - 0.22, DATES[e].strftime("%d/%m") + (" (prévue)" if e == 12 else ""), ha="center",
            va="center", fontsize=10.5, color=DOUX)

chemin = " - ".join(c for c, *_ in TACHES if c in crit)
ax.text(-0.5, 3.85, "VForge - Réseau PERT global du projet (phases P1 à P13)", fontsize=16, fontweight="bold", color=ENCRE)

# Légende
lx, ly = 0.2, -1.9
ax.add_patch(Circle((lx, ly), R, facecolor="white", edgecolor=ENCRE, lw=1.6))
ax.plot([lx - R, lx + R], [ly, ly], color=ENCRE, lw=1.1)
ax.plot([lx, lx], [ly - R, ly], color=ENCRE, lw=1.1)
ax.text(lx, ly + R * 0.45, "n°", ha="center", va="center", fontsize=11, fontweight="bold")
ax.text(lx - R * 0.48, ly - R * 0.45, "tôt", ha="center", va="center", fontsize=8)
ax.text(lx + R * 0.48, ly - R * 0.45, "tard", ha="center", va="center", fontsize=8)
ax.text(lx + 0.7, ly + 0.15, "Étape : numéro, date au plus tôt | date au plus tard", fontsize=12, color=ENCRE, va="center")
ax.text(lx + 0.7, ly - 0.3, "(en jours de travail depuis le 03/12/2026 ; date réelle sous le cercle)", fontsize=10.5,
        color=DOUX, va="center")
ax.add_patch(FancyArrowPatch((11.0, ly + 0.15), (11.9, ly + 0.15), arrowstyle="-", color=HALO, lw=10))
ax.add_patch(FancyArrowPatch((11.0, ly + 0.15), (11.9, ly + 0.15), arrowstyle="-|>,head_length=7,head_width=4",
                             color=ORANGE, lw=2.6))
ax.text(12.1, ly + 0.15, f"Chemin critique : {chemin} ({fin} jours)", fontsize=12, color=ENCRE, va="center")
ax.add_patch(FancyArrowPatch((11.0, ly - 0.35), (11.9, ly - 0.35), arrowstyle="-|>,head_length=7,head_width=4",
                             color=GRIS, lw=1.4))
ax.text(12.1, ly - 0.35, "Phase hors chemin critique (14 jours de marge)", fontsize=12, color=ENCRE, va="center")

ax.set_xlim(-0.7, 19.4)
ax.set_ylim(-2.6, 4.2)
fig.subplots_adjust(left=0.01, right=0.99, top=0.99, bottom=0.01)
fig.savefig("VForge - PERT global du projet.png")
fig.savefig("VForge - PERT global du projet.svg")
print("ok")
