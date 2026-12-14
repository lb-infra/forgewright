from datetime import timedelta

import matplotlib
matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
from matplotlib.patches import Patch, Rectangle

from planning_global import AUJOURDHUI, JALONS, PHASES, SANS_SEANCE, VACANCES, calculer

ORANGE, GRIS, ENCRE, DOUX = "#E59A2F", "#C8CBD2", "#333333", "#777777"
tot, tard, crit, fin = calculer()
plt.rcParams["font.family"] = "DejaVu Sans"
fig, ax = plt.subplots(figsize=(15, 7.4), dpi=150)
n = len(PHASES)
num = mdates.date2num


def barre(y, debut, finj, couleur, a_venir):
    x0, x1 = num(debut), num(finj) + 1
    if a_venir:
        ax.add_patch(Rectangle((x0, y - 0.25), x1 - x0, 0.5, fill=False, edgecolor="#A0A0A0", lw=1.3,
                               ls=(0, (4, 3)), zorder=3))
    else:
        ax.add_patch(Rectangle((x0, y - 0.25), x1 - x0, 0.5, color=couleur, zorder=3))


for i, (code, libelle, duree, d, a, periodes, realisee) in enumerate(PHASES):
    y = n - 1 - i
    couleur = ORANGE if code in crit else GRIS
    for k, (debut, finj) in enumerate(periodes):
        a_venir = realisee is None and k == 1
        barre(y, debut, finj, couleur, a_venir)
    if len(periodes) == 2 and realisee:
        texte = f"{periodes[0][0]:%d/%m} et {periodes[1][0]:%d/%m}"
    elif realisee is None:
        texte = f"A à F faites le {periodes[0][0]:%d/%m} ; G à M à venir ({periodes[1][0]:%d/%m} - {periodes[1][1]:%d/%m})"
    else:
        debut, finj = periodes[0]
        texte = f"{debut:%d/%m}" if debut == finj else f"{debut:%d/%m} - {finj:%d/%m}"
    fin_barres = max(f for _, f in periodes)
    if realisee is None:  # texte dans la barre « à venir »
        debut2, fin2 = periodes[1]
        ax.text((num(debut2) + num(fin2) + 1) / 2, y, texte, va="center", ha="center", fontsize=9, color=DOUX)
    else:
        ax.text(num(fin_barres) + 1.5, y, texte, va="center", fontsize=9, color=DOUX)
    ax.text(-0.01, y, f"{code}   {libelle}", va="center", ha="right", fontsize=10.5, color=ENCRE,
            transform=ax.get_yaxis_transform())

for (debut, finj), nom in ((SANS_SEANCE, "Sans séance VForge"), (VACANCES, "Vacances de Noël")):
    ax.axvspan(num(debut), num(finj) + 1, color="#F2F2F2", zorder=0)
    ax.text((num(debut) + num(finj) + 1) / 2, -0.9, nom, ha="center", fontsize=9, color="#999999")
ax.axvline(num(AUJOURDHUI) + 1, color=DOUX, lw=1.2, ls=(0, (4, 3)), zorder=1)
for jour, nom in JALONS:
    x = num(jour) + 1
    ax.axvline(x, color=ENCRE, lw=1.3, zorder=1)
    ax.plot([x], [n - 0.65], marker="D", color=ENCRE, ms=8, zorder=4)
    ax.text(x, n + 0.1, nom, ha="center", fontsize=9.5, color=ENCRE, fontweight="bold")

ax.set_ylim(-1.3, n + 0.4)
ax.set_xlim(num(PHASES[0][5][0][0]) - 1, num(JALONS[-1][0]) + 6)
ax.set_yticks([])
ax.xaxis.set_major_locator(mdates.WeekdayLocator(byweekday=mdates.MO))
ax.xaxis.set_major_formatter(mdates.DateFormatter("%d/%m"))
ax.tick_params(axis="x", colors=ENCRE, labelsize=10, length=0)
ax.grid(axis="x", color="#E6E6E6", lw=1, zorder=0)
for cote in ("top", "right", "left"):
    ax.spines[cote].set_visible(False)
ax.spines["bottom"].set_color("#CCCCCC")
ax.set_title("VForge - Planning global du projet (03/12/2026 - 14/01/2027)", loc="left", fontsize=12.5,
             color=ENCRE, fontweight="bold", pad=30, x=-0.3)
legende = [Patch(color=ORANGE, label="Chemin critique (réalisé)"), Patch(color=GRIS, label="Autre phase (réalisée)"),
           Patch(facecolor="white", edgecolor="#A0A0A0", ls="--", label="À venir")]
ax.legend(handles=legende, loc="upper center", bbox_to_anchor=(0.45, -0.07), ncol=3, frameon=False, fontsize=10)
fig.subplots_adjust(left=0.26, right=0.98, top=0.88, bottom=0.13)
fig.savefig("VForge - Gantt global du projet.png")
fig.savefig("VForge - Gantt global du projet.svg")
print("ok")
