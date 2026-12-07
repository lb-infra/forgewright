"""Plan d'un lab : ce que VForge va créer, calculé sans rien toucher.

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

from vforge.modeles import CATALOGUE
from vforge.topologie import PASSERELLE, Machine, Topologie

# Mémoire (Mo) et processeurs par modèle, selon le profil du PC hôte.
RESSOURCES = {
    "16go": {"debian13": (1024, 1), "winserver2025-core": (2048, 2), "winserver2025-gui": (3072, 2),
             "win11": (3072, 2), "opnsense": (1024, 1)},
    "32go": {"debian13": (2048, 2), "winserver2025-core": (3072, 2), "winserver2025-gui": (4096, 2),
             "win11": (4096, 2), "opnsense": (2048, 2)},
}
# Mémoire laissée à Windows et aux applications de l'hôte.
RESERVE_HOTE = {"16go": 6 * 1024, "32go": 10 * 1024}
MEMOIRE_HOTE = {"16go": 16 * 1024, "32go": 32 * 1024}
MODELE_PARE_FEU = "opnsense"


@dataclass(frozen=True)
class Carte:
    reseau: str          # « nat » ou nom du segment LAN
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

    @property
    def memoire_totale(self) -> int:
        return sum(vm.memoire for vm in self.vms)

    @property
    def modeles_utilises(self) -> list[str]:
        return sorted({vm.modele for vm in self.vms})


def nom_segment(lab: str, zone: str) -> str:
    return f"vforge-{lab}-{zone}"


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

    vms: list[VMPlanifiee] = []
    memoire, cpu = RESSOURCES[profil][MODELE_PARE_FEU]
    vms.append(VMPlanifiee(
        nom="FW-01", modele=MODELE_PARE_FEU, memoire=memoire, processeurs=cpu,
        cartes=[Carte("nat", "dhcp", "wan")] + [
            Carte(segments[z], f"{reseau(z)}.{PASSERELLE}/24", z) for z in topo.zones],
        roles=["pare-feu", f"regles-{topo.pare_feu.regles}"]))

    for m in topo.machines:
        if m.modele not in CATALOGUE and m.modele != MODELE_PARE_FEU:
            avertissements.append(f"{m.nom} : modèle « {m.modele} » inconnu (voir vforge modele liste).")
            continue
        memoire, cpu = RESSOURCES[profil].get(m.modele, (2048, 2))
        adresse = "dhcp" if m.ip == "dhcp" else f"{topo.adresse(m)}/24"
        # Le contrôleur de domaine se sert de lui-même comme DNS ; les autres de lui, sinon du pare-feu.
        passerelle = f"{reseau(m.zone)}.{PASSERELLE}"
        dns = dns_domaine if dns_domaine else passerelle
        vms.append(VMPlanifiee(
            nom=m.nom, modele=m.modele, memoire=memoire, processeurs=cpu,
            cartes=[Carte(segments[m.zone], adresse, m.zone)],
            passerelle="" if m.ip == "dhcp" else passerelle,
            dns="" if m.ip == "dhcp" else dns,
            roles=list(m.roles), services=_services(m), domaine=m.domaine))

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

    budget = MEMOIRE_HOTE[profil] - RESERVE_HOTE[profil]
    if plan.memoire_totale > budget:
        avertissements.append(
            f"Mémoire : {plan.memoire_totale / 1024:.1f} Go pour les VM, au-delà des "
            f"{budget / 1024:.0f} Go conseillés avec le profil {profil}. Le PC risque de ralentir "
            "fortement : retirer une machine ou passer au profil 32go si le PC le permet.")
    if modeles_construits is not None:
        for nom in plan.modeles_utilises:
            if nom not in CATALOGUE:
                avertissements.append(f"Modèle {nom} pas encore disponible dans VForge (en cours de développement).")
            elif nom not in modeles_construits:
                avertissements.append(f"Modèle {nom} pas encore construit : vforge modele preparer {nom}")
    return plan


def decrire(plan: Plan) -> list[str]:
    """Plan en lignes de texte lisibles, pour la ligne de commande et le futur rapport."""
    lignes = [f"Lab {plan.lab} (profil {plan.profil})", "", "Réseaux isolés (segments LAN VMware) :"]
    lignes += [f"  + {segment}  (zone {zone})" for zone, segment in plan.segments.items()]
    lignes += ["", "Machines :"]
    for vm in plan.vms:
        lignes.append(f"  + {vm.nom:<12} {vm.modele:<20} {vm.memoire / 1024:.1f} Go, {vm.processeurs} vCPU")
        for carte in vm.cartes:
            reseau = "NAT VMware (Internet)" if carte.reseau == "nat" else carte.reseau
            lignes.append(f"      carte {carte.zone or '-':<9} {carte.adresse:<17} sur {reseau}")
        if vm.passerelle:
            lignes.append(f"      passerelle {vm.passerelle}, DNS {vm.dns}")
        details = vm.roles + vm.services + (["jonction au domaine"] if vm.domaine else [])
        if details:
            lignes.append(f"      rôles et services : {', '.join(details)}")
    lignes += ["", f"Mémoire des VM : {plan.memoire_totale / 1024:.1f} Go au total"]
    if plan.avertissements:
        lignes += ["", "À savoir :"] + [f"  ! {a}" for a in plan.avertissements]
    return lignes
