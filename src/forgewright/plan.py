"""Plan d'un lab : ce que ForgeWright va créer, calculé sans rien toucher.

Comme `terraform plan`, le plan se lit avant tout déploiement : réseaux, VM,
adresses, mémoire nécessaire et modèles manquants. Il est déterministe : deux
calculs sur le même fichier donnent le même plan, ce qui permet ensuite de
comparer le plan à l'état réel d'un lab déjà déployé.

Choix réseau : chaque zone est un « segment LAN » VMware, un réseau isolé créé
à la volée, sans droits administrateur et sans la limite des 20 réseaux vmnet.
Seul le pare-feu y est relié aux autres zones ; sa patte WAN est sur le NAT de
VMware pour l'accès à Internet. La configuration des machines (nom, adresse,
rôles) passe par les variables guestinfo des VMware Tools : elle n'a pas besoin
du réseau, donc elle fonctionne même dans une zone isolée et hors connexion.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from forgewright.modeles import CATALOGUE
from forgewright.topologie import (APPLICATIONS_ANNUAIRE, APPLICATIONS_BDD, PASSERELLE, RESEAUX_SIMPLES, ZONE_EXPOSEE, Machine, Topologie,  # noqa: F401
                               flux_autorise)

# Mémoire (Mo) et processeurs par modèle, selon le profil du PC hôte.
RESSOURCES = {
    "16go": {"debian13": (1024, 1), "winserver2025-core": (2048, 2), "winserver2025-gui": (3072, 2),
             "win11": (3072, 2), "opnsense": (1024, 1)},
    "32go": {"debian13": (2048, 2), "winserver2025-core": (3072, 2), "winserver2025-gui": (4096, 2),
             "win11": (4096, 2), "opnsense": (2048, 2)},
}
# Hôte Proxmox imbriqué (mémoire en Mo, vCPU)
# 32 Go : 16 Go, de quoi faire tenir un lab complet (contrôleur de domaine, GLPI, base, reverse proxy, poste
# Windows 11 : 9 Go de VM, plus le surcoût de QEMU et Proxmox lui-même ; avec 12 Go, l'hôte manquait de
# mémoire et tuait la plus grosse VM) ; il reste 10 Go à Windows et aux applications du PC (RESERVE_HOTE).
RESSOURCES_PROXMOX = {"16go": (4096, 2), "32go": (16384, 4)}
# Mémoire laissée à Windows et aux applications de l'hôte.
RESERVE_HOTE = {"16go": 6 * 1024, "32go": 10 * 1024}
MEMOIRE_HOTE = {"16go": 16 * 1024, "32go": 32 * 1024}
MODELE_PARE_FEU = "opnsense"
MODELE_LIBRE = "libre"   # machine vide avec l'ISO de l'utilisateur
# Services web publiés par le reverse proxy, sous <service>.<domaine>
SERVICES_WEB = ("glpi", "nextcloud")


@dataclass(frozen=True)
class Carte:
    reseau: str          # « nat », « pont » (bridge) ou nom du segment LAN
    adresse: str         # adresse/masque, « dhcp » ou « - » (pas d'adresse sur cette carte)
    zone: str = ""


@dataclass
class VMPlanifiee:
    nom: str
    modele: str
    memoire: int
    processeurs: int
    cartes: list[Carte]
    passerelle: str = ""
    dns: str = ""
    roles: list[str] = field(default_factory=list)
    services: list[str] = field(default_factory=list)
    domaine: bool = False
    paquets: list[str] = field(default_factory=list)   # paquets Debian installés en plus
    script: str = ""                                    # script de l'utilisateur exécuté sur la machine
    iso: str = ""                                       # machine libre : ISO monté
    disque: int = 0                                     # machine libre : taille du disque (Go)


@dataclass
class Plan:
    lab: str
    profil: str
    segments: dict[str, str]          # zone -> nom du segment LAN
    vms: list[VMPlanifiee]
    avertissements: list[str]
    domaine: str = ""
    netbios: str = ""
    # Serveur DHCP -> étendues (zone, réseau, début, fin, passerelle)
    etendues: dict[str, list[tuple[str, str, str, str, str]]] = field(default_factory=dict)
    # Zone sans serveur DHCP local -> adresse du serveur (relais sur le pare-feu)
    relais: dict[str, str] = field(default_factory=dict)
    # Publication web : adresse du reverse proxy et services relayés (nom, adresse, port)
    proxy: str = ""
    publies: list[tuple[str, str, int]] = field(default_factory=list)
    # Serveur de bases MariaDB : (nom, adresse), vide si chaque application garde sa base locale
    bdd: tuple[str, str] | None = None
    # Flux de service ouverts sur le pare-feu entre zones : (source, destination, protocole, port, motif)
    flux: list[tuple[str, str, str, str, str]] = field(default_factory=list)
    # Utilisateurs de l'annuaire (fichier CSV de la topologie)
    comptes: list = field(default_factory=list)
    examen: bool = False  # mode examen : mots de passe simples, pas de changement imposé

    @property
    def pare_feu(self) -> bool:
        return any(vm.modele == MODELE_PARE_FEU for vm in self.vms)

    @property
    def memoire_totale(self) -> int:
        return sum(vm.memoire for vm in self.vms)

    @property
    def modeles_utilises(self) -> list[str]:
        return sorted({vm.modele for vm in self.vms})


# Flux de service : seuls les ports dont un service a besoin sont ouverts entre deux zones,
# et seulement si la politique par zones ne les autorise pas déjà (moindre privilège).
FLUX_DOMAINE = [  # machine jointe au domaine -> contrôleur de domaine
    ("tcp/udp", "53", "DNS"), ("tcp/udp", "88", "Kerberos"), ("udp", "123", "heure"), ("tcp", "135", "RPC"),
    ("tcp/udp", "389", "LDAP signé"), ("tcp", "445", "SMB (stratégies de groupe)"),
    ("tcp/udp", "464", "mot de passe Kerberos"), ("tcp", "636", "LDAPS"), ("tcp", "3268-3269", "catalogue global"),
    ("tcp", "49152-65535", "RPC dynamique"),
]
FLUX_ANNUAIRE = [("tcp/udp", "53", "DNS"), ("tcp", "636", "LDAPS")]   # application -> annuaire (GLPI)
NOMS_APPLIS = {"glpi": "GLPI", "nextcloud": "Nextcloud"}
FLUX_BDD = [("tcp", "3306", "MariaDB")]                                # application -> serveur de bases


def calculer_flux(topo: Topologie) -> list[tuple[str, str, str, str, str]]:
    machines = [m for m in topo.machines if m.ip != "dhcp"]
    dc = next((m for m in machines if "ad-foret" in m.roles), None)
    bdd = next((m for m in machines if "mariadb" in _services(m)), None)
    flux, vus = [], set()

    def ouvrir(source, cible, liste, pour):
        if source.zone == cible.zone or flux_autorise(topo.pare_feu.regles, source.zone, cible.zone):
            return
        for protocole, port, motif in liste:
            cle = (topo.adresse(source), topo.adresse(cible), protocole, port)
            if cle not in vus:
                vus.add(cle)
                flux.append((*cle, f"{source.nom} vers {cible.nom} : {motif} ({pour})"))

    for m in machines:
        if dc and m is not dc and m.domaine:
            ouvrir(m, dc, FLUX_DOMAINE, "jonction au domaine")
        applis = [s for s in _services(m) if s in APPLICATIONS_ANNUAIRE]
        if dc and m is not dc and applis:
            ouvrir(m, dc, FLUX_ANNUAIRE, "annuaire de " + " et ".join(NOMS_APPLIS[s] for s in applis))
        bases = [s for s in _services(m) if s in APPLICATIONS_BDD]
        if bdd and m is not bdd and bases:
            ouvrir(m, bdd, FLUX_BDD, "base de " + " et ".join(NOMS_APPLIS[s] for s in bases))
    return flux


def nom_segment(lab: str, zone: str) -> str:
    return f"forgewright-{lab}-{zone}"


def _services(machine: Machine) -> list[str]:
    return [s if isinstance(s, str) else next(iter(s)) for s in machine.services]


def planifier(topo: Topologie, modeles_construits: set[str] | None = None) -> Plan:
    """Calcule le plan d'une topologie déjà validée (voir topologie.valider)."""
    profil = topo.profil
    segments = {zone: nom_segment(topo.lab, zone) for zone in topo.zones}
    reseau = lambda zone: f"10.{topo.site.id}.{topo.zones[zone].vlan}"  # noqa: E731
    avertissements: list[str] = []

    controleurs = [m for m in topo.machines if "ad-foret" in m.roles and m.ip != "dhcp"]
    dns_domaine = topo.adresse(controleurs[0]) if controleurs else ""
    zone_dc = controleurs[0].zone if controleurs else ""

    vms: list[VMPlanifiee] = []
    memoire, cpu = RESSOURCES[profil][MODELE_PARE_FEU]
    if not topo.sans_pare_feu:
        vms.append(VMPlanifiee(
            nom="FW-01", modele=MODELE_PARE_FEU, memoire=memoire, processeurs=cpu,
            cartes=[Carte("nat", "dhcp", "wan")] + [
                Carte(segments[z], f"{reseau(z)}.{PASSERELLE}/24", z) for z in topo.zones],
            roles=["pare-feu", f"regles-{topo.pare_feu.regles}"]))

    for m in topo.machines:
        if m.modele not in CATALOGUE and m.modele not in (MODELE_PARE_FEU, MODELE_LIBRE):
            avertissements.append(f"{m.nom} : modèle « {m.modele} » inconnu (voir forgewright modele liste).")
            continue
        memoire, cpu = RESSOURCES[profil].get(m.modele, (2048, 2))
        if "proxmox" in _services(m):  # hyperviseur imbriqué : de quoi faire tourner quelques VM
            memoire, cpu = RESSOURCES_PROXMOX[profil]
        memoire, cpu = m.memoire or memoire, m.processeurs or cpu   # valeurs choisies dans l'assistant
        if m.zone in RESEAUX_SIMPLES and m.zone not in topo.zones:
            vms.append(VMPlanifiee(
                nom=m.nom, modele=m.modele, memoire=memoire, processeurs=cpu,
                cartes=[Carte(m.zone, "dhcp", m.zone)], passerelle="", dns="",
                roles=list(m.roles), services=_services(m), domaine=False, paquets=list(m.paquets),
                script=m.script or "", iso=m.iso or "", disque=m.disque or 0))
            continue
        adresse = "dhcp" if m.ip == "dhcp" else f"{topo.adresse(m)}/24"
        # DNS : le contrôleur de domaine si le pare-feu laisse la zone le joindre (la DMZ ne parle pas
        # aux serveurs internes), sinon le résolveur du pare-feu.
        passerelle = f"{reseau(m.zone)}.{PASSERELLE}"
        # (ou si un flux de service l'ouvre : machine jointe, application qui lit l'annuaire)
        besoin_dc = m.domaine or any(s in APPLICATIONS_ANNUAIRE for s in _services(m))
        dns = dns_domaine if dns_domaine and (flux_autorise(topo.pare_feu.regles, m.zone, zone_dc)
                                              or (besoin_dc and m.zone != ZONE_EXPOSEE)) else passerelle
        vms.append(VMPlanifiee(
            nom=m.nom, modele=m.modele, memoire=memoire, processeurs=cpu,
            cartes=[Carte(segments[m.zone], adresse, m.zone)],
            passerelle="" if m.ip == "dhcp" else passerelle,
            dns="" if m.ip == "dhcp" else dns,
            roles=list(m.roles), services=_services(m), domaine=m.domaine,
            paquets=list(m.paquets), script=m.script or "", iso=m.iso or "", disque=m.disque or 0))

    plan = Plan(topo.lab, profil, segments, vms, avertissements, domaine=topo.site.domaine,
                netbios=topo.site.netbios)
    machines = {m.nom.upper(): m for m in topo.machines}
    for nom_zone, zone in topo.zones.items():
        if zone.dhcp is None:
            continue
        serveur = machines[zone.dhcp.serveur.upper()]
        debut, fin = zone.dhcp.plage
        plan.etendues.setdefault(serveur.nom, []).append(
            (nom_zone, f"{reseau(nom_zone)}.0", f"{reseau(nom_zone)}.{debut}", f"{reseau(nom_zone)}.{fin}",
             f"{reseau(nom_zone)}.{PASSERELLE}"))
        if serveur.zone != nom_zone and serveur.ip != "dhcp":
            plan.relais[nom_zone] = topo.adresse(serveur)
    proxies = [m for m in topo.machines if "reverse-proxy" in _services(m) and m.ip != "dhcp"]
    if proxies:
        plan.proxy = topo.adresse(proxies[0])
        plan.publies = [(service, topo.adresse(m), 80) for m in topo.machines if m.ip != "dhcp"
                        for service in _services(m) if service in SERVICES_WEB]

    plan.examen = topo.mode == "examen"
    if topo.utilisateurs:
        from forgewright import annuaire
        plan.comptes = annuaire.lire(Path(topo.utilisateurs))[0]

    serveurs_bdd = [m for m in topo.machines if "mariadb" in _services(m) and m.ip != "dhcp"]
    if serveurs_bdd:
        plan.bdd = (serveurs_bdd[0].nom, topo.adresse(serveurs_bdd[0]))

    plan.flux = calculer_flux(topo)

    budget = MEMOIRE_HOTE[profil] - RESERVE_HOTE[profil]
    if plan.memoire_totale > budget:
        avertissements.append(
            f"Mémoire : {plan.memoire_totale / 1024:.1f} Go pour les VM, au-delà des "
            f"{budget / 1024:.0f} Go conseillés avec le profil {profil}. Le PC risque de ralentir "
            "fortement : retirer une machine ou passer au profil 32go si le PC le permet.")
    if modeles_construits is not None:
        for nom in [m for m in plan.modeles_utilises if m != MODELE_LIBRE]:
            if nom not in CATALOGUE:
                avertissements.append(f"Modèle {nom} pas encore disponible dans ForgeWright (en cours de développement).")
            elif nom not in modeles_construits:
                avertissements.append(f"Modèle {nom} pas encore construit : forgewright modele preparer {nom}")
    return plan


def decrire(plan: Plan) -> list[str]:
    """Plan en lignes de texte lisibles, pour la ligne de commande et le futur rapport."""
    lignes = [f"Lab {plan.lab} (profil {plan.profil})", "", "Réseaux isolés (segments LAN VMware) :"]
    lignes += [f"  + {segment}  (zone {zone})" for zone, segment in plan.segments.items()]
    lignes += ["", "Machines :"]
    for vm in plan.vms:
        lignes.append(f"  + {vm.nom:<12} {vm.modele:<20} {vm.memoire / 1024:.1f} Go, {vm.processeurs} vCPU")
        for carte in vm.cartes:
            reseau = {"nat": "NAT VMware (Internet)", "pont": "bridge (réseau du PC)"}.get(carte.reseau, carte.reseau)
            lignes.append(f"      carte {carte.zone or '-':<9} {carte.adresse:<17} sur {reseau}")
        if vm.passerelle:
            lignes.append(f"      passerelle {vm.passerelle}, DNS {vm.dns}")
        details = vm.roles + vm.services + (["jonction au domaine"] if vm.domaine else [])
        if details:
            lignes.append(f"      rôles et services : {', '.join(details)}")
    if plan.comptes:
        services = sorted({c.service for c in plan.comptes})
        lignes += ["", f"Annuaire : {len(plan.comptes)} utilisateur(s), {len(services)} service(s) "
                       f"({', '.join(services)})"]
    lignes += ["", f"Mémoire des VM : {plan.memoire_totale / 1024:.1f} Go au total"]
    if plan.avertissements:
        lignes += ["", "À savoir :"] + [f"  ! {a}" for a in plan.avertissements]
    return lignes
