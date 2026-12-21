"""Schéma réseau d'un projet, dessiné en SVG à partir de ses fichiers de topologie et de ses VM.

Fond blanc et polices du système : le même dessin sert à l'écran, dans un compte rendu et à l'impression. Aucun mot de
passe n'y figure. Tout texte venant d'un fichier est échappé.
"""

from __future__ import annotations

import html
from dataclasses import dataclass, field

COLONNE, MARGE, CARTE, ESPACE, TETE = 250, 30, 74, 12, 62
ENCRE, GRIS, TRAIT, OR, FOND = "#2b2530", "#6a5f58", "#8d7f74", "#b9741a", "#fdf6ea"
POLICE = "font-family='Segoe UI, Arial, sans-serif'"
SERVICES = {"ad-foret": "Active Directory", "dns": "DNS", "dhcp": "DHCP", "glpi": "GLPI", "nextcloud": "Nextcloud",
            "mariadb": "MariaDB", "reverse-proxy": "Reverse proxy", "proxmox": "Proxmox VE"}


@dataclass
class Vm:
    nom: str
    systeme: str
    adresse: str
    services: list[str] = field(default_factory=list)


@dataclass
class Bloc:
    """Une zone derrière le pare-feu, ou un réseau simple (NAT, bridge...)."""
    titre: str
    detail: str
    vms: list[Vm] = field(default_factory=list)


@dataclass
class Reseau:
    """Un pare-feu et ses zones ; pare_feu vide : blocs reliés directement à Internet."""
    pare_feu: str
    blocs: list[Bloc]


def _t(x: float, y: float, texte: str, taille: int = 13, gras: bool = False, couleur: str = ENCRE, milieu: bool = False) -> str:
    return (f"<text x='{x:g}' y='{y:g}' font-size='{taille}' fill='{couleur}' font-weight='{700 if gras else 400}' "
            f"text-anchor='{'middle' if milieu else 'start'}'>{html.escape(texte, quote=True)}</text>")


def _court(texte: str, longueur: int) -> str:
    return texte if len(texte) <= longueur else texte[:longueur - 3].rstrip(", ") + "..."


def _hauteur(bloc: Bloc) -> int:
    return TETE + max(1, len(bloc.vms)) * (CARTE + ESPACE) + 6


def _bloc(bloc: Bloc, x: float, y: float, hauteur: float) -> str:
    dessin = (f"<rect x='{x:g}' y='{y:g}' width='{COLONNE}' height='{hauteur:g}' rx='10' fill='{FOND}' stroke='{OR}' stroke-width='1.5'/>"
              + _t(x + 14, y + 25, _court(bloc.titre, 28), 15, True) + _t(x + 14, y + 45, _court(bloc.detail, 38), 12, couleur=GRIS))
    haut = y + TETE
    if not bloc.vms:
        dessin += _t(x + 14, haut + 26, "aucune VM", 12, couleur=GRIS)
    for vm in bloc.vms:
        dessin += (f"<rect x='{x + 12:g}' y='{haut:g}' width='{COLONNE - 24}' height='{CARTE}' rx='7' fill='#ffffff' stroke='{TRAIT}'/>"
                   + _t(x + 24, haut + 22, _court(vm.nom, 24), 14, True) + _t(x + 24, haut + 41, _court(f"{vm.systeme} - {vm.adresse}", 34), 12)
                   + _t(x + 24, haut + 60, _court(", ".join(vm.services), 34), 12, couleur=OR))
        haut += CARTE + ESPACE
    return dessin


def dessiner(titre: str, reseaux: list[Reseau]) -> str:
    reseaux = [r for r in reseaux if r.blocs]
    colonnes = max(1, sum(len(r.blocs) for r in reseaux))
    largeur = max(620, MARGE * 2 + colonnes * COLONNE + (colonnes - 1) * 24)
    haut_blocs = 330 if any(r.pare_feu for r in reseaux) else 210
    corps = max([_hauteur(b) for r in reseaux for b in r.blocs] or [80])
    hauteur = haut_blocs + corps + 50
    centre = largeur / 2
    dessin = (f"<rect width='{largeur}' height='{hauteur}' fill='#ffffff'/>" + _t(MARGE, 40, titre, 20, True)
              + f"<rect x='{centre - 80:g}' y='70' width='160' height='46' rx='23' fill='#eaf1f7' stroke='#5c7896' stroke-width='1.5'/>"
              + _t(centre, 99, "Internet", 15, True, milieu=True))
    x = (largeur - colonnes * COLONNE - (colonnes - 1) * 24) / 2
    for reseau in reseaux:
        fin = x + len(reseau.blocs) * COLONNE + (len(reseau.blocs) - 1) * 24
        milieu = (x + fin) / 2
        ligne = lambda d: f"<path d='{d}' fill='none' stroke='{TRAIT}' stroke-width='2'/>"  # noqa: E731
        if reseau.pare_feu:
            dessin += (ligne(f"M{centre:g} 116V146H{milieu:g}V176") + f"<rect x='{milieu - 110:g}' y='176' width='220' height='64' rx='10' "
                       f"fill='#fbe3d6' stroke='#b4472e' stroke-width='1.5'/>" + _t(milieu, 203, reseau.pare_feu, 15, True, milieu=True)
                       + _t(milieu, 224, "pare-feu OPNsense, WAN en NAT", 12, couleur=GRIS, milieu=True))
        depart, coude = (240, 284) if reseau.pare_feu else (116, 146)
        origine = milieu if reseau.pare_feu else centre
        for bloc in reseau.blocs:
            axe = x + COLONNE / 2
            dessin += ligne(f"M{origine:g} {depart}V{coude}H{axe:g}V{haut_blocs}") + _bloc(bloc, x, haut_blocs, _hauteur(bloc))
            x += COLONNE + 24
    if not reseaux:
        dessin += _t(centre, 190, "Ce projet n'a pas encore de VM.", 14, couleur=GRIS, milieu=True)
    return (f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 {largeur} {hauteur}' width='{largeur}' height='{hauteur}' role='img' "
            f"aria-label='{html.escape('Schéma réseau : ' + titre, quote=True)}' {POLICE}>{dessin}</svg>")


def reseaux(params, contenu: dict) -> tuple[list[Reseau], list[str]]:
    """Réseaux d'un projet (voir projets.contenu) et noms des infras dont la description est illisible."""
    from forgewright.creation import NOMS_MODELES, _etat_deploye
    from forgewright.topologie import RESEAUX_SIMPLES, charger, noms_services

    sortie: list[Reseau] = []
    simples: dict[str, Bloc] = {}
    illisibles = []
    details = {"nat": "Internet à travers ce PC", "pont": "même réseau que ce PC"}
    for lab in contenu["labs"]:
        from pathlib import Path
        topo = charger(Path(lab["fichier"]))[0] if lab["fichier"] else None
        if topo is None:
            illisibles.append(lab["nom"])
            continue
        blocs = {}
        if not topo.sans_pare_feu:
            for nom, z in topo.zones.items():
                base = f"10.{topo.site.id}.{z.vlan}"
                blocs[nom] = Bloc(f"Zone {nom}", f"{base}.0/24, passerelle {base}.254")
        presentes = _etat_deploye(params, lab["nom"])["machines"]
        for m in topo.machines:
            if m.nom not in presentes:   # ajout qui a échoué : décrite, mais pas là
                continue
            services = list(dict.fromkeys(SERVICES.get(s, s) for s in [*m.roles, *noms_services(m)]))
            if m.domaine:
                services.append(f"membre de {topo.site.domaine}")
            adresse = "adresse automatique" if m.zone in RESEAUX_SIMPLES else "DHCP" if m.ip == "dhcp" else topo.adresse(m)
            vm = Vm(m.nom, NOMS_MODELES.get(m.modele, m.modele).replace("Windows Server, ", "Server, "), adresse, services)
            if m.zone in blocs:
                blocs[m.zone].vms.append(vm)
            else:
                simples.setdefault(m.zone, Bloc(RESEAUX_SIMPLES[m.zone], details[m.zone])).vms.append(vm)
        if blocs:
            sortie.append(Reseau("FW-01", list(blocs.values())))
    if simples:
        sortie.append(Reseau("", list(simples.values())))
    if contenu["adoptees"]:
        sortie.append(Reseau("", [Bloc("Créées sans ForgeWright", "réseau réglé dans l'hyperviseur",
                                       [Vm(v["nom"], {"vmware": "VMware", "virtualbox": "VirtualBox"}[v["hyperviseur"]], "réseau inconnu")
                                        for v in contenu["adoptees"]])]))
    return sortie, illisibles
