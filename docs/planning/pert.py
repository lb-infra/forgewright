import math

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Circle, FancyArrowPatch

from reseau import DEBUT, FICTIVES, TACHES, calculer, date_fin

ORANGE, HALO, GRIS, ENCRE, DOUX = "#E59A2F", "#FBE3C0", "#A9A9A9", "#333333", "#888888"
tot, tard, crit, fin = calculer()
POS = {1: (0, 0), 2: (1.5, 0), 3: (2.4, 1.7), 4: (3.0, 0), 5: (4.5, 0), 6: (5.4, 1.7), 7: (6.0, 0),
       8: (7.5, 0), 9: (8.6, -1.7), 10: (9.7, 0), 11: (11.2, 0), 12: (12.7, 0), 13: (14.2, 0)}
POS = {e: (x * 1.3, y) for e, (x, y) in POS.items()}  # place pour les libellés entre les cercles
R = 0.42
critiques_evts = {e for e in POS if tot[e] == tard[e]}
plt.rcParams["font.family"] = "DejaVu Sans"
fig, ax = plt.subplots(figsize=(20, 7), dpi=150)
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


DECALAGES = {"I": (0.0, -0.55), "J": (0.45, -0.1), "F": (0, 0.3), "B": (-0.35, 0.15), "H": (0, 0.28)}
for code, libelle, duree, d, a in TACHES:
    critique = code in crit
    rad = 0.0
    fleche(d, a, ORANGE if critique else GRIS, 2.6 if critique else 1.4, rad=rad, halo=critique)
    (x1, y1), (x2, y2) = POS[d], POS[a]
    dx, dy = DECALAGES.get(code, (0, 0.28))
    ax.text((x1 + x2) / 2 + dx, (y1 + y2) / 2 + dy, f"{code} ({duree} j)", ha="center", va="center",
            fontsize=14, fontweight="bold", color="#555555" if not critique else ENCRE,
            bbox=dict(facecolor="white", edgecolor="none", pad=1) if code in ("I",) else None)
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
    jour = DEBUT if tot[e] == 0 else date_fin(tot[e])
    ax.text(x, y - R - 0.22, jour.strftime("%d/%m"), ha="center", va="center", fontsize=10.5, color=DOUX)

chemin = " - ".join(c for c, *_ in TACHES if c in crit)
ax.text(-0.5, 2.75, "VForge - Chantier Proxmox : réseau PERT", fontsize=16, fontweight="bold", color=ENCRE)

# Légende
lx, ly = 0.2, -3.0
ax.add_patch(Circle((lx, ly), R, facecolor="white", edgecolor=ENCRE, lw=1.6))
ax.plot([lx - R, lx + R], [ly, ly], color=ENCRE, lw=1.1)
ax.plot([lx, lx], [ly - R, ly], color=ENCRE, lw=1.1)
ax.text(lx, ly + R * 0.45, "n°", ha="center", va="center", fontsize=11, fontweight="bold")
ax.text(lx - R * 0.48, ly - R * 0.45, "tôt", ha="center", va="center", fontsize=8)
ax.text(lx + R * 0.48, ly - R * 0.45, "tard", ha="center", va="center", fontsize=8)
ax.text(lx + 0.7, ly + 0.15, "Étape : numéro, date au plus tôt | date au plus tard", fontsize=12, color=ENCRE, va="center")
ax.text(lx + 0.7, ly - 0.3, "(en jours ouvrés depuis le 15/12/2026 ; date réelle sous le cercle)", fontsize=10.5,
        color=DOUX, va="center")
ax.add_patch(FancyArrowPatch((11.0, ly + 0.15), (11.9, ly + 0.15), arrowstyle="-", color=HALO, lw=10))
ax.add_patch(FancyArrowPatch((11.0, ly + 0.15), (11.9, ly + 0.15), arrowstyle="-|>,head_length=7,head_width=4",
                             color=ORANGE, lw=2.6))
ax.text(12.1, ly + 0.15, f"Chemin critique : {chemin} ({fin} jours)", fontsize=12, color=ENCRE, va="center")
ax.add_patch(FancyArrowPatch((11.0, ly - 0.35), (11.9, ly - 0.35), arrowstyle="-|>,head_length=7,head_width=4",
                             color=GRIS, lw=1.4, ls=(0, (4, 3))))
ax.text(12.1, ly - 0.35, "Tâche fictive (durée 0) : relie des étapes sans travail", fontsize=12, color=ENCRE, va="center")

ax.set_xlim(-0.7, 19.2)
ax.set_ylim(-3.7, 3.1)
fig.subplots_adjust(left=0.01, right=0.99, top=0.99, bottom=0.01)
fig.savefig("VForge - PERT chantier Proxmox.png")
fig.savefig("VForge - PERT chantier Proxmox.svg")
print("ok")
