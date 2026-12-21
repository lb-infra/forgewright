"""Planning prévisionnel global de ForgeWright, du cadrage à l'oral E6.

Style prévisionnel : chaque tâche a une durée estimée en jours ouvrés, et les tâches s'enchaînent sans
interruption depuis le 01/12/2026 (les périodes sans séance sont comptées comme des jours de travail). Le
réseau PERT (activités sur flèches) donne les dates au plus tôt et au plus tard et le chemin critique ; le
Gantt en tire les dates. L'état d'avancement (réalisé, en cours, à venir) est celui du 21/12/2026.
"""
from datetime import date, timedelta

# code, libellé, durée (jours ouvrés), événement de départ, d'arrivée, état
TACHES = [
    ("T1", "Cadrage, cahier des charges, choix techniques", 3, 1, 2, "fait"),
    ("T2", "Fondations : dépôt Git, coffre chiffré, CLI", 3, 2, 3, "fait"),
    ("T3", "Modèles Debian, Windows, OPNsense (VMware)", 5, 3, 4, "fait"),
    ("T4", "Réseau, pare-feu, déploiement des labs", 3, 4, 5, "fait"),
    ("T5", "Active Directory, DNS, DHCP, annuaire", 4, 5, 6, "fait"),
    ("T6", "Services : GLPI, MariaDB, reverse proxy HTTPS", 4, 6, 7, "fait"),
    ("T7", "Instantanés et modifications (demandes du jury)", 2, 7, 8, "fait"),
    ("T8", "Nextcloud", 2, 7, 9, "fait"),
    ("T9", "Mode entraînement E6 et procédures", 3, 8, 10, "fait"),
    ("T10", "Interface web locale", 3, 9, 10, "fait"),
    ("T11", "Proxmox : pont VLAN, agent invité, modèles Linux", 5, 5, 11, "fait"),
    ("T12", "Proxmox : labs et rôles Linux", 4, 11, 12, "fait"),
    ("T13", "Proxmox : modèles et rôles Windows", 5, 11, 13, "fait"),
    ("T14", "Proxmox : recette complète", 2, 13, 14, "fait"),
    ("T15", "Note de justification et guide (v1)", 2, 10, 15, "fait"),
    ("T16", "Matériel : mini-PC et switch Zyxel", 4, 14, 15, "en cours"),
    ("T17", "Fournisseur VirtualBox (version 2.2.0)", 5, 14, 16, "fait"),
    ("T18", "Docs finales, version téléchargeable 2.4.0, site", 3, 15, 17, "fait"),
    ("T19", "Infrastructure de l'épreuve E6", 6, 17, 18, "à venir"),
    ("T20", "Portfolio E5 et site de présentation", 4, 17, 19, "en cours"),
    ("T21", "Répétition de l'oral E6", 2, 18, 20, "à venir"),
]
# Tâches fictives (durée 0) : les rôles Linux de Proxmox reprennent les services faits sous VMware (7 -> 11),
# la recette attend les labs Linux (12 -> 13), la documentation finale attend VirtualBox (16 -> 17), la
# répétition attend le portfolio (19 -> 20).
FICTIVES = [(7, 11), (12, 13), (16, 17), (19, 20)]
DEBUT = date(2026, 12, 1)
FERIES = {date(2026, 12, 25), date(2027, 1, 1)}
VACANCES = (date(2026, 12, 19), date(2027, 1, 4))  # vacances de Noël, zone B (Angers)
POINT = date(2026, 12, 21)  # date du point d'avancement


def _jours_ouvres():
    j, liste = DEBUT, []
    while len(liste) < 120:
        if j.weekday() < 5 and j not in FERIES:
            liste.append(j)
        j += timedelta(days=1)
    return liste


OUVRES = _jours_ouvres()


def date_debut(n):  # début du jour ouvré n (0 = premier jour)
    return OUVRES[n]


def date_fin(n):  # dernier jour d'une tâche qui se termine après n jours ouvrés
    return OUVRES[n - 1]


def calculer():
    arcs = [(d, a, duree) for _, _, duree, d, a, _ in TACHES] + [(d, a, 0) for d, a in FICTIVES]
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
    critiques = {c for c, _, duree, d, a, _ in TACHES
                 if tot[d] == tard[d] and tot[a] == tard[a] and tot[d] + duree == tot[a]}
    return tot, tard, critiques, fin


if __name__ == "__main__":
    tot, tard, crit, fin = calculer()
    print("durée", fin, "jours ouvrés ; fin", date_fin(fin))
    for c, l, duree, d, a, etat in TACHES:
        marge = tard[a] - tot[d] - duree
        print(f"{c:<4} {l:<50} {duree} j  {date_debut(tot[d]):%d/%m} - {date_fin(tot[d] + duree):%d/%m}  "
              f"marge {marge}  {'*' if c in crit else ''} {etat}")
