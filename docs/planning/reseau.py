"""Chantier Proxmox de ForgeWright : tâches, réseau PERT (activités sur flèches), calcul des dates."""
from datetime import date, timedelta

# code, libellé, durée (jours ouvrés), événement de départ, événement d'arrivée
TACHES = [
    ("A", "Cadrage technique", 1, 1, 2),
    ("B", "Pont vmbr1 compatible VLAN", 1, 2, 3),
    ("C", "Pilotage par l'agent QEMU", 2, 2, 4),
    ("D", "Modèle Debian avec agent", 2, 4, 5),
    ("E", "Debian dans une zone, tests", 2, 5, 7),
    ("F", "Modèle OPNsense sur Proxmox", 4, 3, 6),
    ("G", "Pare-feu et zones du lab", 3, 7, 8),
    ("H", "Rôles Linux par l'agent", 4, 8, 10),
    ("I", "Modèles Windows (virtio)", 5, 4, 9),
    ("J", "Rôles Windows (AD, DNS, DHCP)", 3, 9, 10),
    ("K", "Recette sur SRV-PVE", 2, 10, 11),
    ("L", "Mini-PC et switch Zyxel", 3, 11, 12),
    ("M", "Documentation et oral", 2, 12, 13),
]
FICTIVES = [(3, 5), (6, 7), (8, 9)]  # numéros croissants dans le sens des flèches  # tâches fictives (durée 0)
DEBUT = date(2026, 12, 15)
FERIES = {date(2026, 12, 25), date(2027, 1, 1)}
VACANCES = (date(2026, 12, 19), date(2027, 1, 4))  # vacances de Noël, zone B (Angers)
AUJOURDHUI = date(2026, 12, 14)


def jours_ouvres():
    j, liste = DEBUT, []
    while len(liste) < 80:
        if j.weekday() < 5 and j not in FERIES:
            liste.append(j)
        j += timedelta(days=1)
    return liste


OUVRES = jours_ouvres()


def date_debut(n):  # début du jour ouvré n (0 = premier jour)
    return OUVRES[n]


def date_fin(n):  # fin d'une tâche qui se termine après n jours ouvrés
    return OUVRES[n - 1]


def calculer():
    arcs = [(d, a, duree) for _, _, duree, d, a in TACHES] + [(d, a, 0) for d, a in FICTIVES]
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
    critiques = {c for c, _, duree, d, a in TACHES if tot[d] == tard[d] and tot[a] == tard[a] and tot[d] + duree == tot[a]}
    return tot, tard, critiques, fin


if __name__ == "__main__":
    tot, tard, crit, fin = calculer()
    print("durée", fin, "jours ouvrés ; fin", date_fin(fin))
    for c, l, duree, d, a in TACHES:
        marge = tard[a] - tot[d] - duree
        print(c, l, duree, "début", date_debut(tot[d]), "fin", date_fin(tot[d] + duree), "marge", marge, "*" if c in crit else "")
    print({e: (tot[e], tard[e]) for e in tot})
