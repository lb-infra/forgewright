"""Réseau PERT prévisionnel global de VForge (activités sur flèches), tiré de planning_global.py."""
import math

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Circle, FancyArrowPatch

from planning_global import DEBUT, FICTIVES, TACHES, calculer, date_fin

ORANGE, HALO, GRIS, ENCRE, DOUX = "#E59A2F", "#FBE3C0", "#A9A9A9", "#333333", "#888888"
tot, tard, crit, fin = calculer()
POS = {1: (0, 0), 2: (1.5, 0), 3: (3, 0), 4: (4.5, 0), 5: (6, 0), 6: (7.5, 0), 7: (9, 0),
       8: (10.2, 2.4), 9: (10.2, 4.2), 10: (12, 3.3), 11: (10.8, 0), 12: (11.6, -2.2), 13: (12.6, 0),
       14: (14.1, 0), 15: (15.6, 0), 16: (15.6, -2.2), 17: (17.1, 0), 18: (18.6, 0), 19: (18.6, -2.2),
       20: (20.1, 0)}
POS = {e: (x * 1.35, y) for e, (x, y) in POS.items()}  # place pour les libellés entre les cercles
R = 0.42
critiques_evts = {e for e in POS if tot[e] == tard[e]}
plt.rcParams["font.family"] = "DejaVu Sans"
fig, ax = plt.subplots(figsize=(26, 11), dpi=150)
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


COURBES = {"T11": 0.32}  # 5 -> 11 passe sous la chaîne principale
LIBELLES = {"T11": (0, -1.25), "T15": (0.2, 0.3), "T7": (-0.35, 0.3), "T8": (-0.55, 0.35), "T9": (0.2, -0.3),
            "T10": (0.2, 0.3), "T12": (-0.45, -0.2), "T17": (-0.3, -0.35), "T20": (-0.3, -0.35)}
for code, libelle, duree, d, a, _etat in TACHES:
    critique = code in crit
    fleche(d, a, ORANGE if critique else GRIS, 2.6 if critique else 1.4, rad=COURBES.get(code, 0.0), halo=critique)
    (x1, y1), (x2, y2) = POS[d], POS[a]
    dx, dy = LIBELLES.get(code, (0, 0.3))
    ax.text((x1 + x2) / 2 + dx, (y1 + y2) / 2 + dy, f"{code} ({duree} j)", ha="center", va="center",
            fontsize=12.5, fontweight="bold", color=ENCRE if critique else "#555555")
for d, a in FICTIVES:
    critique = d in critiques_evts and a in critiques_evts and tot[d] == tot[a]
    fleche(d, a, ORANGE if critique else GRIS, 2.2 if critique else 1.4, style=(0, (4, 3)), halo=critique)

for e, (x, y) in POS.items():
    critique = e in critiques_evts
    couleur = ORANGE if critique else ENCRE
    ax.add_patch(Circle((x, y), R, facecolor="white", edgecolor=couleur, lw=2.6 if critique else 1.6, zorder=3))
    ax.plot([x - R, x + R], [y, y], color=couleur, lw=1.2, zorder=4)
    ax.plot([x, x], [y - R, y], color=couleur, lw=1.2, zorder=4)
    ax.text(x, y + R * 0.45, str(e), ha="center", va="center", fontsize=14, fontweight="bold", color=ENCRE, zorder=5)
    ax.text(x - R * 0.48, y - R * 0.45, str(tot[e]), ha="center", va="center", fontsize=10.5, color=ENCRE, zorder=5)
    ax.text(x + R * 0.48, y - R * 0.45, str(tard[e]), ha="center", va="center", fontsize=10.5, color=ENCRE, zorder=5)
    jour = DEBUT if tot[e] == 0 else date_fin(tot[e])
    ax.text(x, y - R - 0.22, jour.strftime("%d/%m"), ha="center", va="center", fontsize=10, color=DOUX)

chemin = " - ".join(c for c, *_ in TACHES if c in crit)
ax.text(-0.5, 5.3, "VForge - Réseau PERT prévisionnel global", fontsize=17, fontweight="bold", color=ENCRE)

# Tableau des tâches (rappel des libellés) et légende
for i, (code, libelle, duree, *_r) in enumerate(TACHES):
    colonne, ligne = divmod(i, 7)
    ax.text(-0.5 + colonne * 9.4, -3.6 - ligne * 0.42, f"{code}  {libelle}", fontsize=10.5,
            color=ENCRE if code in crit else "#555555", fontweight="bold" if code in crit else "normal")
lx, ly = 0.2, 3.6
ax.add_patch(Circle((lx, ly), R, facecolor="white", edgecolor=ENCRE, lw=1.6))
ax.plot([lx - R, lx + R], [ly, ly], color=ENCRE, lw=1.1)
ax.plot([lx, lx], [ly - R, ly], color=ENCRE, lw=1.1)
ax.text(lx, ly + R * 0.45, "n°", ha="center", va="center", fontsize=11, fontweight="bold")
ax.text(lx - R * 0.48, ly - R * 0.45, "tôt", ha="center", va="center", fontsize=8)
ax.text(lx + R * 0.48, ly - R * 0.45, "tard", ha="center", va="center", fontsize=8)
ax.text(lx + 0.7, ly + 0.15, "Étape : numéro, date au plus tôt | au plus tard", fontsize=11.5, color=ENCRE, va="center")
ax.text(lx + 0.7, ly - 0.3, f"(en jours ouvrés depuis le {DEBUT:%d/%m/%Y} ; date sous le cercle)", fontsize=10,
        color=DOUX, va="center")
ax.add_patch(FancyArrowPatch((0.0, 2.3), (0.9, 2.3), arrowstyle="-", color=HALO, lw=10))
ax.add_patch(FancyArrowPatch((0.0, 2.3), (0.9, 2.3), arrowstyle="-|>,head_length=7,head_width=4", color=ORANGE, lw=2.6))
ax.text(1.1, 2.3, f"Chemin critique ({fin} jours, fin le {date_fin(fin):%d/%m/%Y})", fontsize=11.5, color=ENCRE, va="center")
ax.add_patch(FancyArrowPatch((0.0, 1.75), (0.9, 1.75), arrowstyle="-|>,head_length=7,head_width=4",
                             color=GRIS, lw=1.4, ls=(0, (4, 3))))
ax.text(1.1, 1.75, "Tâche fictive (durée 0) : relie des étapes sans travail", fontsize=11.5, color=ENCRE, va="center")
ax.text(1.1, 1.25, f"Chemin critique : {chemin}", fontsize=10.5, color=DOUX, va="center")

ax.set_xlim(-0.7, 27.7)
ax.set_ylim(-6.7, 5.7)
fig.subplots_adjust(left=0.01, right=0.99, top=0.99, bottom=0.01)
fig.savefig("VForge - PERT global du projet.png")
fig.savefig("VForge - PERT global du projet.svg")
print("ok")
