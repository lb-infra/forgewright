"""Planning global de VForge : phases réalisées (dates réelles du journal de projet) et à venir.

Réseau PERT en jours de travail ; chaque phase porte ses dates réelles (ou prévues) pour le Gantt.
"""
from datetime import date

# code, libellé, durée (jours de travail), événement de départ, d'arrivée, périodes [(début, fin)], réalisée
D = date
PHASES = [
    ("P1", "Cadrage et cahier des charges", 1, 1, 2, [(D(2026, 12, 3), D(2026, 12, 3))], True),
    ("P2", "Fondations : dépôt, coffre, CLI", 2, 2, 3, [(D(2026, 12, 4), D(2026, 12, 5))], True),
    ("P3", "Modèles Debian, Windows, OPNsense", 3, 3, 4, [(D(2026, 12, 5), D(2026, 12, 7))], True),
    ("P4", "Réseau, pare-feu, déploiement", 1, 4, 5, [(D(2026, 12, 7), D(2026, 12, 7))], True),
    ("P5", "Active Directory et utilisateurs", 2, 5, 6, [(D(2026, 12, 7), D(2026, 12, 9))], True),
    ("P6", "Services : GLPI, MariaDB, HTTPS", 2, 6, 7, [(D(2026, 12, 8), D(2026, 12, 9))], True),
    ("P7", "Instantanés et modifications", 1, 7, 8, [(D(2026, 12, 9), D(2026, 12, 9))], True),
    ("P8", "Mode entraînement E6, procédures", 2, 8, 10,
     [(D(2026, 12, 9), D(2026, 12, 9)), (D(2026, 12, 14), D(2026, 12, 14))], True),
    ("P9", "Nextcloud, passage en HTTPS", 1, 8, 9, [(D(2026, 12, 14), D(2026, 12, 14))], True),
    ("P10", "Interface web locale", 1, 9, 10, [(D(2026, 12, 14), D(2026, 12, 14))], True),
    ("P11", "Note de justification, guide", 1, 10, 12, [(D(2026, 12, 14), D(2026, 12, 14))], True),
    ("P12", "Proxmox imbriqué, pilotage par l'API", 1, 5, 11, [(D(2026, 12, 14), D(2026, 12, 14))], True),
    ("P13", "Chantier Proxmox (zoom : tâches A à M)", 21, 11, 12,
     [(D(2026, 12, 14), D(2026, 12, 14)), (D(2026, 12, 15), D(2027, 1, 14))], None),  # A à F faites le 14/12
]
FICTIVES = []
JALONS = [(D(2026, 12, 14), "Aujourd'hui : v1 complète (14/12)"), (D(2027, 1, 14), "Fin du chantier Proxmox (14/01)")]
SANS_SEANCE = (D(2026, 12, 10), D(2026, 12, 13))
VACANCES = (D(2026, 12, 19), D(2027, 1, 4))
AUJOURDHUI = D(2026, 12, 14)


def calculer():
    arcs = [(d, a, duree) for _, _, duree, d, a, *_ in PHASES] + [(d, a, 0) for d, a in FICTIVES]
    evts = sorted({e for d, a, _ in arcs for e in (d, a)})
    tot = {e: 0 for e in evts}
    for e in evts:
        for d, a, duree in arcs:
            if a == e:
                tot[e] = max(tot[e], tot[d] + duree)
    fin = max(tot.values())
    tard = {e: fin for e in evts}
    for e in reversed(evts):
        for d, a, duree in arcs:
            if d == e:
                tard[e] = min(tard[e], tard[a] - duree)
    crit = {c for c, _, duree, d, a, *_ in PHASES if tot[d] == tard[d] and tot[a] == tard[a] and tot[d] + duree == tot[a]}
    return tot, tard, crit, fin


if __name__ == "__main__":
    tot, tard, crit, fin = calculer()
    print(fin, sorted(crit, key=lambda c: int(c[1:])))
    print({e: (tot[e], tard[e]) for e in tot})
