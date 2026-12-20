"""Gantt prévisionnel global de ForgeWright (dates tirées du réseau PERT de planning_global.py)."""
from datetime import timedelta

import matplotlib
matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
from matplotlib.patches import Patch

from charte import DOUX, ENCRE, GRILLE, GRIS, MITHRIL, OR, REPOS, appliquer
from planning_global import DEBUT, POINT, TACHES, VACANCES, calculer, date_debut, date_fin

appliquer()
tot, tard, crit, fin = calculer()
n = len(TACHES)
fig, ax = plt.subplots(figsize=(16, 9.8), dpi=150)
fin_projet = date_fin(fin) + timedelta(days=1)
for i, (code, libelle, duree, d, a, etat) in enumerate(TACHES):
    y = n - 1 - i
    debut, finj = date_debut(tot[d]), date_fin(tot[d] + duree) + timedelta(days=1)
    couleur = OR if code in crit else GRIS
    # État au point d'avancement : fait = barre pleine, en cours = hachurée, à venir = contour seul.
    ax.barh(y, (finj - debut).days, left=debut, height=0.56, color=couleur if etat == "fait" else "none",
            edgecolor=couleur, hatch="////" if etat == "en cours" else None, lw=1.6, zorder=3)
    marge = tard[a] - tot[d] - duree
    texte = f"{debut:%d/%m} - {date_fin(tot[d] + duree):%d/%m}  ({duree} j)"
    x_texte = finj
    if marge:
        fin_marge = date_fin(tard[a]) + timedelta(days=1)
        ax.plot([finj, fin_marge], [y, y], color=GRIS, lw=1.2, ls=(0, (2, 2)), zorder=2)
        ax.plot([fin_marge, fin_marge], [y - 0.15, y + 0.15], color=GRIS, lw=1.2, zorder=2)
        x_texte = fin_marge
        texte += f"  marge {marge} j"
    if etat == "fait":
        texte = "✓  " + texte
    couleur_texte = MITHRIL if etat == "fait" else DOUX
    # Texte à droite de la barre, sauf s'il croiserait la ligne de fin du projet : alors à gauche
    if mdates.date2num(x_texte) < mdates.date2num(fin_projet) + 0.5 < mdates.date2num(x_texte) + 0.42 * len(texte) + 1:
        ax.text(mdates.date2num(debut) - 0.6, y, texte, va="center", ha="right", fontsize=9, color=couleur_texte)
    else:
        ax.text(mdates.date2num(x_texte) + 0.6, y, texte, va="center", fontsize=9, color=couleur_texte)
    ax.text(-0.01, y, f"{code}   {libelle}", va="center", ha="right", fontsize=10.5,
            color=ENCRE if etat != "fait" else DOUX, fontweight="bold" if code in crit and etat != "fait" else "normal",
            transform=ax.get_yaxis_transform())

ax.axvspan(VACANCES[0], VACANCES[1], color=REPOS, zorder=0)
ax.text(VACANCES[0] + (VACANCES[1] - VACANCES[0]) / 2, -0.95, "Vacances de Noël", ha="center", fontsize=9, color=DOUX)
ax.axvline(fin_projet, color=ENCRE, lw=1.3, zorder=1)
ax.plot([fin_projet], [n - 0.6], marker="D", color=OR, ms=9, zorder=4)
ax.text(fin_projet - timedelta(hours=14), n - 0.6, f"Prêt pour l'oral E6 ({date_fin(fin):%d/%m/%Y})  ", ha="right",
        va="center", fontsize=9.5,
        color=ENCRE, fontweight="bold")

ax.set_ylim(-1.3, n + 0.3)
ax.set_xlim(DEBUT - timedelta(days=2), fin_projet + timedelta(days=12))
ax.set_yticks([])
ax.xaxis.set_major_locator(mdates.WeekdayLocator(byweekday=mdates.MO))
ax.xaxis.set_major_formatter(mdates.DateFormatter("%d/%m"))
ax.tick_params(axis="x", colors=ENCRE, labelsize=10, length=0)
ax.grid(axis="x", color=GRILLE, lw=1, zorder=0)
for cote in ("top", "right", "left"):
    ax.spines[cote].set_visible(False)
ax.spines["bottom"].set_color(GRIS)
ax.set_title(f"FORGEWRIGHT - PLANNING PRÉVISIONNEL GLOBAL", loc="left", fontsize=15, color=ENCRE,
             fontweight="heavy", pad=34, x=-0.33)
ax.text(-0.33, 1.025, f"Prévisionnel en jours ouvrés, du {DEBUT:%d/%m/%Y} au {date_fin(fin):%d/%m/%Y} ({fin} jours) - "
        f"état des tâches au {POINT:%d/%m/%Y}", transform=ax.transAxes, fontsize=10.5, color=DOUX)
legende = [Patch(facecolor=OR, edgecolor=OR, label="Chemin critique"),
           Patch(facecolor=GRIS, edgecolor=GRIS, label="Autre tâche"),
           Patch(facecolor=DOUX, edgecolor=DOUX, label="✓ Fait"),
           Patch(facecolor="none", edgecolor=DOUX, hatch="////", label="En cours"),
           Patch(facecolor="none", edgecolor=DOUX, label="À venir"),
           plt.Line2D([0], [0], color=GRIS, lw=1.2, ls=(0, (2, 2)), label="Marge totale")]
ax.legend(handles=legende, loc="upper center", bbox_to_anchor=(0.5, -0.05), ncol=6, frameon=False, fontsize=10)
fig.subplots_adjust(left=0.27, right=0.98, top=0.91, bottom=0.09)
fig.savefig("ForgeWright - Gantt global du projet.png")
fig.savefig("ForgeWright - Gantt global du projet.svg")
print("ok")
