"""Petit rendu Markdown vers HTML pour les procédures d'entraînement (fichiers livrés avec ForgeWright).

Seulement ce qu'elles utilisent : titres, paragraphes, listes, tableaux, blocs de commandes, gras et code. Tout le
texte est échappé : une valeur du lab ne peut pas ajouter de balise.
"""

from __future__ import annotations

import html
import re


def _ligne(texte: str) -> str:
    morceaux = re.split(r"(`[^`]+`)", texte)
    rendu = ""
    for m in morceaux:
        if len(m) > 2 and m[0] == m[-1] == "`":
            rendu += f"<code>{html.escape(m[1:-1])}</code>"
        else:
            rendu += re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", html.escape(m))
    return rendu


def rendre(texte: str, niveau: int = 2) -> str:
    """niveau : décalage des titres (# devient h<niveau + 1>)."""
    lignes, sortie, i = texte.splitlines(), [], 0
    while i < len(lignes):
        l = lignes[i]
        if l.startswith("```"):
            bloc = []
            i += 1
            while i < len(lignes) and not lignes[i].startswith("```"):
                bloc.append(lignes[i])
                i += 1
            sortie.append(f"<pre class='commande'>{html.escape(chr(10).join(bloc))}</pre>")
        elif m := re.match(r"(#{1,4}) (.+)", l):
            n = min(6, len(m[1]) + niveau)
            sortie.append(f"<h{n}>{_ligne(m[2])}</h{n}>")
        elif l.startswith("|"):
            rangs = []
            while i < len(lignes) and lignes[i].startswith("|"):
                rangs.append([c.strip() for c in lignes[i].strip().strip("|").split("|")])
                i += 1
            i -= 1
            corps = [r for r in rangs[1:] if not all(re.fullmatch(r":?-+:?", c) for c in r)]
            sortie.append("<div class='defile'><table><thead><tr>" + "".join(f"<th scope='col'>{_ligne(c)}</th>" for c in rangs[0])
                          + "</tr></thead><tbody>" + "".join("<tr>" + "".join(f"<td>{_ligne(c)}</td>" for c in r) + "</tr>" for r in corps)
                          + "</tbody></table></div>")
        elif l.startswith("- "):
            points = []
            while i < len(lignes) and lignes[i].startswith("- "):
                points.append(f"<li>{_ligne(lignes[i][2:])}</li>")
                i += 1
            i -= 1
            sortie.append(f"<ul>{''.join(points)}</ul>")
        elif l.strip():
            sortie.append(f"<p>{_ligne(l)}</p>")
        i += 1
    return "".join(sortie)
