"""Fiche de chaque machine d'un lab : adresses, services, accès et flux.

La fiche répond aux questions qu'on se pose devant un lab (et que pose un jury) :
« quelle est l'adresse de GLPI ? avec quel compte j'entre sur le contrôleur ?
qu'est-ce qui a le droit de joindre la base ? ». Elle est calculée à partir du
plan, comme `forgewright lab plan` : rien n'est lu sur les machines, sauf l'état
allumé/éteint quand le lab est déployé.

Les mots de passe ne sont jamais écrits dans la fiche : chaque compte pointe vers
une clé du coffre, et le mot de passe n'est lu qu'à la demande, après le mot de
passe maître. L'export Markdown, destiné à la documentation, ne contient donc
aucun secret.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from forgewright.modeles import CATALOGUE
from forgewright.plan import Plan, VMPlanifiee

MASQUE = "******** (--secrets pour l'afficher)"

SYSTEMES = {
    "debian13": "Debian 13",
    "winserver2025-core": "Windows Server 2025 (Core, sans interface graphique)",
    "winserver2025-gui": "Windows Server 2025 (expérience de bureau)",
    "win11": "Windows 11 Entreprise",
    "opnsense": "OPNsense",
    "libre": "Système installé par vous (machine libre)",
}
ROLES = {
    "ad-foret": "contrôleur de domaine et DNS",
    "dhcp": "serveur DHCP",
    "pare-feu": "pare-feu et routeur entre les zones",
}
SERVICES = {
    "glpi": "GLPI (gestion de parc et assistance)",
    "mariadb": "serveur de bases MariaDB",
    "reverse-proxy": "reverse proxy HTTPS (nginx)",
    "nextcloud": "Nextcloud (partage de fichiers et agendas)",
    "proxmox": "hyperviseur Proxmox VE (imbriqué)",
}


@dataclass(frozen=True)
class Acces:
    usage: str
    identifiant: str
    cle: str | None = None      # clé du coffre qui garde le mot de passe, None si rien à afficher
    note: str = ""


@dataclass
class Fiche:
    nom: str
    systeme: str
    fonctions: list[str]
    reseau: list[str]
    services: list[str] = field(default_factory=list)
    acces: list[Acces] = field(default_factory=list)
    flux_entrants: list[str] = field(default_factory=list)
    flux_sortants: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def plan_simple(plan: Plan) -> bool:
    """Lab sans pare-feu : machines branchées directement sur le réseau du PC."""
    return not plan.pare_feu and not plan.segments


def _ip(adresse: str) -> str:
    return adresse.split("/")[0]


def _vlan(adresse: str) -> str:
    morceaux = _ip(adresse).split(".")
    return morceaux[2] if len(morceaux) == 4 else ""


def fiches(plan: Plan) -> list[Fiche]:
    """Une fiche par machine du plan, dans l'ordre du plan (pare-feu en premier)."""
    adresses = {_ip(vm.cartes[0].adresse): vm.nom for vm in plan.vms if vm.cartes[0].adresse != "dhcp"}
    controleur = next((vm for vm in plan.vms if "ad-foret" in vm.roles), None)
    return [_fiche(plan, vm, adresses, controleur) for vm in plan.vms]


def _fiche(plan: Plan, vm: VMPlanifiee, adresses: dict[str, str], controleur: VMPlanifiee | None) -> Fiche:
    admin = f"labs/{plan.lab}/admin"
    systeme = CATALOGUE[vm.modele].systeme if vm.modele in CATALOGUE else ""
    fonctions = [ROLES[r] for r in vm.roles if r in ROLES]
    fonctions += [SERVICES.get(s, s) for s in vm.services]
    if vm.domaine:
        fonctions.append(f"membre du domaine {plan.domaine}")
    fiche = Fiche(vm.nom, SYSTEMES.get(vm.modele, vm.modele), fonctions or ["serveur"], [])

    # Réseau
    for carte in vm.cartes:
        if carte.reseau == "pont":
            fiche.reseau.append("bridge : même réseau que le PC, adresse donnée par la box ou le routeur")
            continue
        if carte.reseau == "nat" and plan_simple(plan):
            fiche.reseau.append("NAT de l'hyperviseur : Internet à travers le PC, adresse automatique")
            continue
        if carte.reseau == "nat":
            role = "WAN" if systeme == "opnsense" else "administration"
            fiche.reseau.append(f"{role} : NAT de l'hyperviseur (joignable depuis le PC), adresse donnée par son DHCP")
            continue
        vlan = _vlan(carte.adresse)
        fiche.reseau.append(f"zone {carte.zone}" + (f" (VLAN {vlan})" if vlan else "") + f" : {carte.adresse}")
    if vm.passerelle:
        fiche.reseau.append(f"passerelle {vm.passerelle}, DNS {vm.dns}")
    if vm.modele == "libre":
        carte = vm.cartes[0]
        fiche.notes.append("ISO monté au premier démarrage : installez le système depuis l'écran de la machine")
        if carte.adresse != "dhcp":
            fiche.notes.append(f"à saisir pendant l'installation : adresse {carte.adresse}, passerelle {vm.passerelle}, "
                               f"DNS {vm.dns}")
    if vm.paquets:
        fiche.services.append("paquets ajoutés : " + " ".join(vm.paquets))
    if vm.script:
        fiche.services.append(f"script personnalisé exécuté : {vm.script.replace(chr(92), '/').split('/')[-1]}")
    ip = _ip(vm.cartes[0].adresse)
    hote = "<adresse de la machine>" if ip == "dhcp" else ip
    if (vm.domaine or "ad-foret" in vm.roles) and plan.domaine:
        fiche.reseau.append(f"nom complet : {vm.nom.lower()}.{plan.domaine}")

    # Accès et services, selon le système puis selon chaque rôle
    if systeme == "opnsense":
        lan = [c for c in vm.cartes if c.reseau != "nat"]
        admin_zone = next((c for c in lan if c.zone == "admin"), lan[0] if lan else None)
        if admin_zone:
            fiche.services.append(f"interface web : https://{_ip(admin_zone.adresse)} (depuis la zone {admin_zone.zone})")
        fiche.acces.append(Acces("interface web et console", "root", admin))
        fiche.notes.append(f"{len(plan.flux)} flux de service ouverts entre les zones (détail sur la fiche de chaque machine)")
    elif systeme == "windows":
        if vm.domaine or "ad-foret" in vm.roles:
            fiche.acces.append(Acces("ouverture de session (domaine)", f"{plan.netbios}\\Administrateur", admin))
        else:
            fiche.acces.append(Acces("ouverture de session (compte local)", "Administrateur", admin))
        fiche.notes.append("SSH par clé uniquement ; console de l'hyperviseur avec le mot de passe")
    elif systeme == "linux":
        fiche.acces.append(Acces("console de l'hyperviseur (root verrouillé, administration par sudo)", "forgewright", admin))
        if vm.domaine:
            fiche.acces.append(Acces("connexion des comptes du domaine (SSSD, noms courts)", "prenom.nom",
                                     None, "mot de passe Active Directory de l'utilisateur"))
        fiche.notes.append("SSH par clé uniquement (mots de passe refusés en SSH)")

    if "ad-foret" in vm.roles:
        fiche.services.append(f"Active Directory {plan.domaine} (NetBIOS {plan.netbios}), DNS, LDAPS 636")
        fiche.acces.append(Acces("mode restauration des services d'annuaire (DSRM)", "Administrateur", admin))
        if plan.comptes:
            services = sorted({c.service for c in plan.comptes})
            changement = "" if plan.examen else ", à changer à la première connexion"
            fiche.services.append(f"annuaire : {len(plan.comptes)} utilisateur(s) dans "
                                  f"OU={plan.netbios}/Utilisateurs/<service> ({', '.join(services)})")
            fiche.acces.append(Acces("mot de passe initial des utilisateurs de l'annuaire", "prenom.nom", admin,
                                     f"identique au mot de passe du lab{changement}"))
    for zone, reseau, debut, fin, passerelle in plan.etendues.get(vm.nom, []):
        relais = " (relais DHCP sur le pare-feu)" if zone != vm.cartes[0].zone else ""
        fiche.services.append(f"DHCP zone {zone} : {debut} à {fin}, passerelle {passerelle}{relais}")
    if "glpi" in vm.services:
        public = f", publié en https://glpi.{plan.domaine}" if plan.proxy else ""
        fiche.services.append(f"GLPI : http://{hote}{public}")
        fiche.acces.append(Acces("GLPI, super-administrateur local", "glpi", admin,
                                 "comptes tech, normal et post-only désactivés"))
        if controleur:
            fiche.acces.append(Acces("GLPI, comptes du domaine (LDAPS)", "prenom.nom", None,
                                     "profil selon le groupe : GLPI-Admins, GLPI-Techniciens, sinon Self-Service"))
            fiche.acces.append(Acces(f"compte de service de lecture de l'annuaire (sur {controleur.nom})",
                                     "svc-glpi", f"labs/{plan.lab}/svc-glpi"))
        if plan.bdd:
            fiche.notes.append(f"base glpi sur {plan.bdd[0]} ({plan.bdd[1]}:3306)")
        else:
            fiche.notes.append("base glpi locale (MariaDB sur la même machine)")
    if "nextcloud" in vm.services:
        public = f", publié en https://nextcloud.{plan.domaine}" if plan.proxy else ""
        fiche.services.append(f"Nextcloud : http://{hote}{public}")
        fiche.acces.append(Acces("Nextcloud, administrateur local", "admin", admin, "groupe admin de Nextcloud"))
        if controleur:
            fiche.acces.append(Acces("Nextcloud, comptes du domaine (LDAPS)", "prenom.nom", None,
                                     "comptes actifs de l'annuaire ; groupes GG_<Service> visibles pour le partage"))
            fiche.acces.append(Acces(f"compte de service de lecture de l'annuaire (sur {controleur.nom})",
                                     "svc-nextcloud", f"labs/{plan.lab}/svc-nextcloud"))
        fiche.notes.append(f"base nextcloud sur {plan.bdd[0]} ({plan.bdd[1]}:3306)" if plan.bdd
                           else "base nextcloud locale (MariaDB sur la même machine)")
        fiche.notes.append("données hors de la racine web (/var/lib/nextcloud), tâches de fond par cron")
    if "proxmox" in vm.services:
        fiche.services.append("Proxmox VE : https://<adresse vue>:8006 (domaine « Proxmox VE authentication server »)")
        fiche.acces.append(Acces("interface web et API de Proxmox VE", "admin@pve", admin, "rôle Administrator sur /"))
        fiche.notes.append("hyperviseur imbriqué : nécessite VT-x exposé (vhv.enable) et Hyper-V désactivé sur l'hôte")
    if "mariadb" in vm.services:
        fiche.services.append(f"MariaDB : {ip}:3306 (n'écoute que sur cette adresse)")
        for base in ("glpi", "nextcloud"):
            for v in plan.vms:
                if base in v.services:
                    fiche.acces.append(Acces(f"base {base}, utilisable seulement depuis {v.nom} "
                                             f"({_ip(v.cartes[0].adresse)})", base, f"labs/{plan.lab}/bdd-{base}"))
        fiche.acces.append(Acces("administration MariaDB", "root", None, "sudo mariadb (authentification par socket)"))
    if "reverse-proxy" in vm.services:
        for service, cible, port in plan.publies:
            fiche.services.append(f"https://{service}.{plan.domaine} -> {cible}:{port}")
        fiche.notes.append("certificat signé par l'AC du lab (forgewright lab acces pour l'importer sur le PC)")

    # Flux ouverts sur le pare-feu qui concernent la machine, regroupés par machine et par usage
    groupes: dict[tuple[str, str, str], list[str]] = {}
    for source, destination, protocole, port, motif in plan.flux:
        if ip not in (source, destination):
            continue
        detail = motif.split(" : ", 1)[-1]
        service, _, usage = detail.rpartition(" (")
        sens = "vers" if source == ip else "depuis"
        autre = adresses.get(destination if source == ip else source, destination if source == ip else source)
        groupes.setdefault((sens, autre, usage.rstrip(")")), []).append(f"{service} {port}/{protocole}")
    if plan.proxy:
        if ip == plan.proxy:
            groupes[("depuis", "Internet (WAN du pare-feu)", "publication web")] = ["HTTP 80/tcp", "HTTPS 443/tcp"]
            for service, cible, port in plan.publies:
                groupes.setdefault(("vers", adresses.get(cible, cible), "publication web"), []).append(
                    f"{service} {port}/tcp")
        for service, cible, port in plan.publies:
            if cible == ip:
                groupes.setdefault(("depuis", adresses.get(plan.proxy, plan.proxy), "publication web"), []).append(
                    f"{service} {port}/tcp")
    for (sens, autre, usage), ports in groupes.items():
        ligne = f"{sens} {autre} ({usage}) : {', '.join(ports)}"
        (fiche.flux_sortants if sens == "vers" else fiche.flux_entrants).append(ligne)
    return fiche


def texte(fiche: Fiche, secrets: dict[str, str] | None = None, etat: dict | None = None) -> list[str]:
    """Fiche en lignes de texte. secrets : clé du coffre -> mot de passe, None pour masquer."""
    lignes = [f"{fiche.nom} - {fiche.systeme}", f"  Rôle      : {', '.join(fiche.fonctions)}"]
    if etat:
        etat_vm = "allumée" if etat.get("allumee") else "éteinte"
        if etat.get("vue"):
            etat_vm += f", adresse vue {etat['vue']}"
        lignes.append(f"  État      : {etat_vm}")
    lignes += ["  Réseau    :"] + [f"    {l}" for l in fiche.reseau]
    if fiche.services:
        lignes += ["  Services  :"] + [f"    {l}" for l in fiche.services]
    if fiche.acces:
        lignes.append("  Accès     :")
        for a in fiche.acces:
            lignes.append(f"    {a.usage}")
            mot = ""
            if a.cle:
                mot = secrets.get(a.cle, "(absent du coffre : lab non déployé ?)") if secrets is not None else MASQUE
            lignes.append(f"      {a.identifiant}" + (f" / {mot}" if mot else "") + (f" - {a.note}" if a.note else ""))
    if fiche.flux_sortants or fiche.flux_entrants:
        lignes.append("  Flux ouverts sur le pare-feu :")
        lignes += [f"    {l}" for l in fiche.flux_sortants + fiche.flux_entrants]
    if fiche.notes:
        lignes += ["  À savoir  :"] + [f"    {l}" for l in fiche.notes]
    return lignes


def markdown(plan: Plan, liste: list[Fiche]) -> str:
    """Fiches au format Markdown, pour la documentation du lab. Aucun mot de passe n'y figure."""
    sortie = [f"# Lab {plan.lab} - fiches des machines", ""]
    if plan.domaine:
        sortie += [f"Domaine {plan.domaine} (NetBIOS {plan.netbios}). Les mots de passe sont dans le coffre "
                   f"ForgeWright : `forgewright lab fiche <topologie> --secrets`.", ""]
    for f in liste:
        sortie += [f"## {f.nom}", "", f"- **Système** : {f.systeme}", f"- **Rôle** : {', '.join(f.fonctions)}"]
        sortie += ["- **Réseau** :"] + [f"  - {l}" for l in f.reseau]
        if f.services:
            sortie += ["- **Services** :"] + [f"  - {l}" for l in f.services]
        if f.acces:
            sortie += ["", "| Usage | Identifiant | Mot de passe | Remarque |", "| --- | --- | --- | --- |"]
            sortie += [f"| {a.usage} | `{a.identifiant}` | {'coffre : `' + a.cle + '`' if a.cle else '-'} "
                       f"| {a.note or '-'} |" for a in f.acces]
            sortie.append("")
        flux = f.flux_sortants + f.flux_entrants
        if flux:
            sortie += ["- **Flux ouverts sur le pare-feu** :"] + [f"  - {l}" for l in flux]
        if f.notes:
            sortie += ["- **À savoir** :"] + [f"  - {l}" for l in f.notes]
        sortie.append("")
    return "\n".join(sortie)
