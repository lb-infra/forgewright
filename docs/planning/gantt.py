from datetime import timedelta

import matplotlib
matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
from matplotlib.patches import Patch

from reseau import AUJOURDHUI, TACHES, VACANCES, calculer, date_debut, date_fin

ORANGE, GRIS, ENCRE, DOUX = "#E59A2F", "#C8CBD2", "#333333", "#777777"
tot, tard, crit, fin = calculer()
plt.rcParams["font.family"] = "DejaVu Sans"
fig, ax = plt.subplots(figsize=(14, 6.6), dpi=150)
n = len(TACHES)
for i, (code, libelle, duree, d, a) in enumerate(TACHES):
    y = n - 1 - i
    debut, finj = date_debut(tot[d]), date_fin(tot[d] + duree) + timedelta(days=1)
    couleur = ORANGE if code in crit else GRIS
    ax.barh(y, (finj - debut).days, left=debut, height=0.5, color=couleur, edgecolor="none", zorder=3)
    marge = tard[a] - tot[d] - duree
    texte_dates = debut.strftime("%d/%m") if duree == 1 else f"{debut:%d/%m} - {date_fin(tot[d] + duree):%d/%m}"
    x_texte = finj
    if marge:
        fin_marge = date_fin(tard[a]) + timedelta(days=1)
        ax.plot([finj, fin_marge], [y, y], color=GRIS, lw=1.2, ls=(0, (2, 2)), zorder=2)
        ax.plot([fin_marge, fin_marge], [y - 0.15, y + 0.15], color=GRIS, lw=1.2, zorder=2)
        x_texte = fin_marge
        texte_dates += f"  (marge totale {marge} j)"
    fin_chantier_num = mdates.date2num(date_fin(fin)) + 1
    if mdates.date2num(x_texte) < fin_chantier_num < mdates.date2num(x_texte) + 0.42 * len(texte_dates) + 1:
        ax.text(mdates.date2num(debut) - 0.6, y, texte_dates, va="center", ha="right", fontsize=9, color=DOUX)
    else:
        ax.text(mdates.date2num(x_texte) + 0.6, y, texte_dates, va="center", fontsize=9, color=DOUX)
    ax.text(-0.01, y, f"{code}   {libelle}", va="center", ha="right", fontsize=10.5, color=ENCRE,
            transform=ax.get_yaxis_transform())

ax.axvspan(VACANCES[0], VACANCES[1], color="#F2F2F2", zorder=0)
ax.text(VACANCES[0] + (VACANCES[1] - VACANCES[0]) / 2, -0.85, "Vacances de Noël", ha="center", fontsize=9, color="#999999")
ax.axvline(mdates.date2num(AUJOURDHUI) + 0.5, color=DOUX, lw=1.2, ls=(0, (4, 3)), zorder=1)
ax.text(mdates.date2num(AUJOURDHUI) + 0.5, n - 0.2, "Aujourd'hui : v1 terminée (14/12)", ha="center", fontsize=9.5, color="#555555")
fin_chantier = date_fin(fin) + timedelta(days=1)
ax.axvline(fin_chantier, color=ENCRE, lw=1.3, zorder=1)
ax.plot([fin_chantier], [n - 0.75], marker="D", color=ENCRE, ms=8, zorder=4)
ax.text(fin_chantier, n - 0.2, f"Fin du chantier Proxmox ({date_fin(fin):%d/%m})", ha="center", fontsize=9.5,
        color=ENCRE, fontweight="bold")

ax.set_ylim(-1.2, n + 0.1)
ax.set_xlim(AUJOURDHUI - timedelta(days=2), fin_chantier + timedelta(days=9))
ax.set_yticks([])
ax.xaxis.set_major_locator(mdates.WeekdayLocator(byweekday=mdates.MO))
ax.xaxis.set_major_formatter(mdates.DateFormatter("%d/%m"))
ax.tick_params(axis="x", colors=ENCRE, labelsize=10, length=0)
ax.grid(axis="x", color="#E6E6E6", lw=1, zorder=0)
for cote in ("top", "right", "left"):
    ax.spines[cote].set_visible(False)
ax.spines["bottom"].set_color("#CCCCCC")
ax.set_title("VForge - Chantier Proxmox : planning prévisionnel (jours ouvrés, 15/12/2026 - 14/01/2027)",
             loc="left", fontsize=12.5, color=ENCRE, fontweight="bold", pad=26, x=-0.27)
legende = [Patch(color=ORANGE, label="Chemin critique"), Patch(color=GRIS, label="Autre tâche"),
           plt.Line2D([0], [0], color=GRIS, lw=1.2, ls=(0, (2, 2)), label="Marge totale")]
ax.legend(handles=legende, loc="upper center", bbox_to_anchor=(0.5, -0.07), ncol=3, frameon=False, fontsize=10)
fig.subplots_adjust(left=0.24, right=0.97, top=0.88, bottom=0.14)
fig.savefig("VForge - Gantt chantier Proxmox.png")
fig.savefig("VForge - Gantt chantier Proxmox.svg")
print("ok")
