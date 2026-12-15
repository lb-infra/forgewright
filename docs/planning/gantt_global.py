"""Gantt prévisionnel global de VForge (dates tirées du réseau PERT de planning_global.py)."""
from datetime import timedelta

import matplotlib
matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
from matplotlib.patches import Patch

from planning_global import DEBUT, TACHES, VACANCES, calculer, date_debut, date_fin

ORANGE, GRIS, ENCRE, DOUX = "#E59A2F", "#C8CBD2", "#333333", "#777777"
tot, tard, crit, fin = calculer()
plt.rcParams["font.family"] = "DejaVu Sans"
n = len(TACHES)
fig, ax = plt.subplots(figsize=(16, 9.5), dpi=150)
fin_projet = date_fin(fin) + timedelta(days=1)
for i, (code, libelle, duree, d, a, _etat) in enumerate(TACHES):
    y = n - 1 - i
    debut, finj = date_debut(tot[d]), date_fin(tot[d] + duree) + timedelta(days=1)
    ax.barh(y, (finj - debut).days, left=debut, height=0.55, color=ORANGE if code in crit else GRIS,
            edgecolor="none", zorder=3)
    marge = tard[a] - tot[d] - duree
    texte = f"{debut:%d/%m} - {date_fin(tot[d] + duree):%d/%m}  ({duree} j)"
    x_texte = finj
    if marge:
        fin_marge = date_fin(tard[a]) + timedelta(days=1)
        ax.plot([finj, fin_marge], [y, y], color=GRIS, lw=1.2, ls=(0, (2, 2)), zorder=2)
        ax.plot([fin_marge, fin_marge], [y - 0.15, y + 0.15], color=GRIS, lw=1.2, zorder=2)
        x_texte = fin_marge
        texte += f"  marge {marge} j"
    # Texte à droite de la barre, sauf s'il croiserait la ligne de fin du projet : alors à gauche
    if mdates.date2num(x_texte) < mdates.date2num(fin_projet) + 0.5 < mdates.date2num(x_texte) + 0.42 * len(texte) + 1:
        ax.text(mdates.date2num(debut) - 0.6, y, texte, va="center", ha="right", fontsize=9, color=DOUX)
    else:
        ax.text(mdates.date2num(x_texte) + 0.6, y, texte, va="center", fontsize=9, color=DOUX)
    ax.text(-0.01, y, f"{code}   {libelle}", va="center", ha="right", fontsize=10.5, color=ENCRE,
            transform=ax.get_yaxis_transform())

ax.axvspan(VACANCES[0], VACANCES[1], color="#F2F2F2", zorder=0)
ax.text(VACANCES[0] + (VACANCES[1] - VACANCES[0]) / 2, -0.95, "Vacances de Noël", ha="center", fontsize=9,
        color="#999999")
ax.axvline(fin_projet, color=ENCRE, lw=1.3, zorder=1)
ax.plot([fin_projet], [n - 0.6], marker="D", color=ENCRE, ms=8, zorder=4)
ax.text(fin_projet, n - 0.05, f"Prêt pour l'oral E6 ({date_fin(fin):%d/%m/%Y})", ha="center", fontsize=9.5,
        color=ENCRE, fontweight="bold")

ax.set_ylim(-1.3, n + 0.3)
ax.set_xlim(DEBUT - timedelta(days=2), fin_projet + timedelta(days=12))
ax.set_yticks([])
ax.xaxis.set_major_locator(mdates.WeekdayLocator(byweekday=mdates.MO))
ax.xaxis.set_major_formatter(mdates.DateFormatter("%d/%m"))
ax.tick_params(axis="x", colors=ENCRE, labelsize=10, length=0)
ax.grid(axis="x", color="#E6E6E6", lw=1, zorder=0)
for cote in ("top", "right", "left"):
    ax.spines[cote].set_visible(False)
ax.spines["bottom"].set_color("#CCCCCC")
ax.set_title(f"VForge - Planning prévisionnel global (jours ouvrés, {DEBUT:%d/%m/%Y} - {date_fin(fin):%d/%m/%Y}, "
             f"{fin} jours)", loc="left", fontsize=13, color=ENCRE, fontweight="bold", pad=26, x=-0.33)
legende = [Patch(color=ORANGE, label="Chemin critique"), Patch(color=GRIS, label="Autre tâche"),
           plt.Line2D([0], [0], color=GRIS, lw=1.2, ls=(0, (2, 2)), label="Marge totale")]
ax.legend(handles=legende, loc="upper center", bbox_to_anchor=(0.5, -0.05), ncol=3, frameon=False, fontsize=10)
fig.subplots_adjust(left=0.27, right=0.98, top=0.92, bottom=0.09)
fig.savefig("VForge - Gantt global du projet.png")
fig.savefig("VForge - Gantt global du projet.svg")
print("ok")
