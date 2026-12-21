"""Modifications d'un lab déployé : comparaison entre le plan déployé et le fichier de topologie modifié.

Comme « terraform plan » : on montre tout ce qui va changer avant d'agir. Chaque changement est soit
applicable automatiquement (avec la liste de ce que ForgeWright fera), soit non pris en charge, avec la raison
et la marche à suivre. Rien n'est modifié ici.
"""

from __future__ import annotations

from forgewright.reglages import vm_visibles

from dataclasses import dataclass, field

from forgewright.plan import Plan
from forgewright.topologie import APPLICATIONS_BDD


@dataclass
class Changement:
    cible: str                      # machine ou élément du lab concerné
    resume: str                     # ce qui change, en une ligne
    actions: list[str] = field(default_factory=list)   # ce que ForgeWright fera
    possible: bool = True           # applicable automatiquement
    raison: str = ""                # si non applicable : pourquoi, et quoi faire


def _empreinte(script: str) -> str:
    from hashlib import sha256
    from pathlib import Path
    return sha256(Path(script).read_bytes()).hexdigest()[:12] if script and Path(script).is_file() else ""


def resume_plan(plan: Plan) -> dict:
    """Ce qu'il faut garder d'un plan déployé pour le comparer plus tard (enregistré dans etat.json)."""
    return {
        "domaine": plan.domaine,
        "zones": dict(plan.segments),
        "proxy": plan.proxy,
        "publies": [list(p) for p in plan.publies],
        "bdd": list(plan.bdd) if plan.bdd else None,
        "comptes": sorted(c.identifiant for c in plan.comptes),
        "relais": dict(plan.relais),
        "flux": [list(f) for f in plan.flux],
        "vms": {
            vm.nom: {"modele": vm.modele, "zone": vm.cartes[0].zone if vm.modele != "opnsense" else "",
                     "adresse": vm.cartes[0].adresse.split("/")[0], "roles": sorted(vm.roles),
                     "services": sorted(vm.services), "domaine": vm.domaine,
                     "memoire": vm.memoire, "processeurs": vm.processeurs, "paquets": sorted(vm.paquets),
                     "script": _empreinte(vm.script)}
            for vm in plan.vms
        },
    }


def comparer(deploye: dict, plan: Plan) -> list[Changement]:
    """Différences entre le plan déployé (resume_plan) et le nouveau plan."""
    nouveau = resume_plan(plan)
    changements: list[Changement] = []
    if deploye["domaine"] != nouveau["domaine"]:
        changements.append(Changement(
            "domaine", f"{deploye['domaine']} -> {nouveau['domaine']}", possible=False,
            raison="renommer un domaine Active Directory est une opération lourde et risquée : détruire puis "
                   "redéployer le lab (forgewright lab detruire, puis forgewright lab deployer)."))

    anciennes, nouvelles = set(deploye["zones"]), set(nouveau["zones"])
    for zone in sorted(nouvelles - anciennes):
        changements.append(Changement(
            f"zone {zone}", "nouvelle zone", ["segment réseau isolé créé",
                                              f"pare-feu : nouvelle interface et passerelle de la zone {zone}",
                                              "règles de filtrage recalculées"]))
    for zone in sorted(anciennes - nouvelles):
        occupee = [n for n, vm in nouveau["vms"].items() if vm["zone"] == zone]
        changements.append(Changement(
            f"zone {zone}", "zone retirée", ["interface du pare-feu désactivée", "règles de filtrage recalculées"],
            possible=not occupee, raison=f"encore utilisée par {', '.join(occupee)}" if occupee else ""))

    for nom in sorted(set(nouveau["vms"]) - set(deploye["vms"])):
        vm = nouveau["vms"][nom]
        changements.append(Changement(
            nom, f"nouvelle machine ({vm['modele']}, zone {vm['zone']}, {vm['adresse']})",
            ["clone lié créé et démarré", "rôles et services appliqués"]
            + (["enregistrement DNS ajouté"] if vm["adresse"] != "dhcp" else [])
            + [f"MariaDB ({nouveau['bdd'][0]}) : base {base} créée, compte autorisé depuis {vm['adresse']} seulement"
               for base in vm["services"] if base in APPLICATIONS_BDD and nouveau["bdd"]]))
    for nom in sorted(set(deploye["vms"]) - set(nouveau["vms"])):
        dependants = [n for n, vm in nouveau["vms"].items() if _depend_de(vm, deploye["vms"][nom])]
        changements.append(Changement(
            nom, "machine retirée", ["machine éteinte et supprimée", "enregistrement DNS retiré"],
            possible=not dependants,
            raison=f"utilisée par {', '.join(dependants)} : retirer d'abord ce qui en dépend" if dependants else ""))

    for nom in sorted(set(deploye["vms"]) & set(nouveau["vms"])):
        avant, apres = deploye["vms"][nom], nouveau["vms"][nom]
        if "memoire" in avant and (avant["memoire"], avant["processeurs"]) != (apres["memoire"], apres["processeurs"]):
            changements.append(Changement(
                nom, f"matériel {avant['memoire']} Mo / {avant['processeurs']} vCPU -> {apres['memoire']} Mo / "
                     f"{apres['processeurs']} vCPU", ["machine arrêtée proprement, mémoire et processeurs ajustés, "
                                                      "machine redémarrée"]))
        for paquet in sorted(set(apres.get("paquets", [])) - set(avant.get("paquets", []))):
            changements.append(Changement(nom, f"paquet {paquet} ajouté", [f"apt-get install {paquet}"]))
        if apres.get("script") and apres.get("script") != avant.get("script", ""):
            changements.append(Changement(nom, "script personnalisé nouveau ou modifié", ["script exécuté sur la machine"]))
        if avant["modele"] != apres["modele"]:
            changements.append(Changement(
                nom, f"modèle {avant['modele']} -> {apres['modele']}", possible=False,
                raison="changer de système revient à une autre machine : la retirer du fichier, appliquer, "
                       "puis l'ajouter avec le nouveau modèle."))
            continue
        if (avant["zone"], avant["adresse"]) != (apres["zone"], apres["adresse"]):
            changements.append(_deplacement(nom, avant, apres, nouveau))
        for role in sorted(set(apres["roles"]) - set(avant["roles"])):
            changements.append(Changement(nom, f"rôle {role} ajouté", [f"rôle {role} appliqué"]))
        for service in sorted(set(apres["services"]) - set(avant["services"])):
            changements.append(Changement(nom, f"service {service} ajouté", [f"service {service} installé"]))
        for retire in sorted((set(avant["roles"]) - set(apres["roles"])) | (set(avant["services"]) - set(apres["services"]))):
            changements.append(Changement(
                nom, f"{retire} retiré", possible=False,
                raison="désinstaller proprement un rôle ou un service n'est pas pris en charge : recréer la "
                       "machine (la retirer du fichier, appliquer, puis la remettre)."))
        if apres["domaine"] and not avant["domaine"]:
            changements.append(Changement(nom, "jonction au domaine", [f"jonction au domaine {nouveau['domaine']}"]))
        elif avant["domaine"] and not apres["domaine"]:
            changements.append(Changement(nom, "sortie du domaine", possible=False,
                                          raison="sortir une machine du domaine n'est pas pris en charge."))

    avant_flux = {tuple(f[:4]): f[4] for f in deploye.get("flux", [])}
    apres_flux = {tuple(f[:4]): f[4] for f in nouveau["flux"]}
    ouverts = [apres_flux[c] for c in apres_flux if c not in avant_flux]
    fermes = [avant_flux[c] for c in avant_flux if c not in apres_flux]
    if ouverts or fermes:
        changements.append(Changement(
            "pare-feu", f"flux de service : {len(ouverts)} ouvert(s), {len(fermes)} fermé(s) (ports précis, d'une "
                        "machine vers une autre)",
            [f"ouvrir : {m}" for m in ouverts] + [f"fermer : {m}" for m in fermes]))

    for service in nouveaux_publies(deploye, nouveau):
        nom_web = f"{service}.{nouveau['domaine']}"
        rp = next((n for n, vm in nouveau["vms"].items() if "reverse-proxy" in vm["services"]), "reverse proxy")
        changements.append(Changement(
            f"publication {service}", f"{nom_web} publié en HTTPS par {rp}",
            [f"certificat de {nom_web} signé par l'autorité de certification du lab",
             f"{rp} : site HTTPS (TLS 1.2/1.3), HTTP redirigé vers HTTPS",
             f"pare-feu : 80 et 443 de l'adresse WAN redirigés vers {rp}, seul autorisé à joindre {service}"]
            + ([f"GLPI : adresse publique https://{nom_web} (liens des notifications)"] if service == "glpi" else [])
            + ([f"Nextcloud : liens en https://{nom_web}, {rp} seul proxy de confiance"]
               if service == "nextcloud" else [])
            + [f"test : https://{nom_web} répond depuis le PC avec un certificat valide"]))

    nouveaux_comptes = sorted(set(nouveau["comptes"]) - set(deploye["comptes"]))
    if nouveaux_comptes:
        changements.append(Changement("annuaire", f"{len(nouveaux_comptes)} utilisateur(s) ajouté(s)",
                                      ["comptes, OU et groupes créés (" + ", ".join(nouveaux_comptes[:5])
                                       + ("..." if len(nouveaux_comptes) > 5 else "") + ")"]))
    return changements


def relais_modifies(deploye: dict, nouveau: dict) -> bool:
    """Relais DHCP du pare-feu à refaire ? (contrôleur de domaine ajouté après le pare-feu)

    Labs déployés avant la 2.6.0 : relais pas mémorisés ; un serveur DHCP déjà en place avait déjà les siens."""
    if "relais" not in deploye:
        return bool(nouveau["relais"]) and not any("dhcp" in vm["roles"] for vm in deploye["vms"].values())
    return deploye["relais"] != nouveau["relais"]


def nouveaux_publies(deploye: dict, nouveau: dict) -> list[str]:
    """Services web publiés par le nouveau plan et pas par le plan déployé."""
    if not nouveau["proxy"]:
        return []
    avant = {p[0] for p in deploye.get("publies", [])} if deploye.get("proxy") else set()
    return sorted({p[0] for p in nouveau["publies"]} - avant)


def _depend_de(vm: dict, cible: dict) -> bool:
    """La machine vm utilise-t-elle le serveur cible (contrôleur de domaine, base de données) ?"""
    applis = set(vm["services"]) & {"glpi", "nextcloud"}
    if "ad-foret" in cible["roles"] and (vm["domaine"] or applis):
        return True
    return "mariadb" in cible["services"] and bool(applis)


def _deplacement(nom: str, avant: dict, apres: dict, nouveau: dict) -> Changement:
    """Changement de zone ou d'adresse d'une machine, avec tout ce qui en dépend."""
    resume = (f"zone {avant['zone']} -> {apres['zone']}, " if avant["zone"] != apres["zone"] else "") \
        + f"adresse {avant['adresse']} -> {apres['adresse']}"
    if "ad-foret" in avant["roles"]:
        return Changement(nom, resume, possible=False,
                          raison="déplacer le contrôleur de domaine change l'adresse de l'annuaire et du DNS pour "
                                 "toutes les machines : non pris en charge, redéployer le lab.")
    if not apres["modele"].startswith("debian"):
        return Changement(nom, resume, possible=False,
                          raison="déplacer une machine Windows n'est pas encore automatisé : la retirer du fichier, "
                                 "appliquer, puis la remettre dans sa nouvelle zone.")
    if "mariadb" in apres["services"]:
        return Changement(nom, resume, possible=False,
                          raison="déplacer le serveur de bases demande de reconfigurer ses applications : "
                                 "pas encore automatisé.")
    actions = []
    if avant["zone"] != apres["zone"]:
        actions.append(f"carte réseau rebranchée sur le segment de la zone {apres['zone']}")
    actions += [f"adresse {apres['adresse']}, passerelle et DNS de la zone appliqués",
                "enregistrement DNS mis à jour"]
    for appli, libelle in (("glpi", "GLPI"), ("nextcloud", "Nextcloud")):
        if appli in apres["services"] and nouveau["proxy"]:
            actions.append(f"reverse proxy : {libelle} redirigé vers la nouvelle adresse")
            actions.append(f"pare-feu : flux du reverse proxy vers {libelle} mis à jour")
        if appli in apres["services"] and nouveau["bdd"]:
            actions.append(f"MariaDB ({nouveau['bdd'][0]}) : compte {appli} autorisé depuis la nouvelle adresse seulement")
    if "nextcloud" in apres["services"]:
        actions.append("Nextcloud : nouvelle adresse ajoutée aux domaines de confiance")
    if "reverse-proxy" in apres["services"]:
        actions.append("pare-feu : redirection 80/443 vers la nouvelle adresse du reverse proxy")
    actions.append("vérification complète (lab verifier), retour automatique à l'instantané en cas d'échec")
    return Changement(nom, resume, actions)


# --- Application -------------------------------------------------------------------------------------

def appliquer(params, journal, plan: Plan, fichier, maitre: str, examen: bool, vmware=None, afficher=print) -> int:
    """Fait passer le lab déployé au plan du fichier modifié. Instantané avant ; si une étape ou la
    vérification échoue, retour à l'instantané et suppression des machines ajoutées. Renvoie le nombre
    de changements appliqués."""
    from datetime import datetime
    from pathlib import Path

    from forgewright import lab
    from forgewright.vmware import VMware

    vmware = vmware or VMware()
    etat = lab.lire_etat(params, plan.lab)
    if "plan" not in etat:
        raise lab.ErreurLab(f"Le lab {plan.lab} n'a pas de plan mémorisé : le redéployer une fois.")
    deploye = etat["plan"]
    changements = comparer(deploye, plan)
    bloquants = [c for c in changements if not c.possible]
    if bloquants:
        raise lab.ErreurLab("Changements non pris en charge : " + " ; ".join(f"{c.cible} ({c.raison})" for c in bloquants))
    if not changements:
        return 0

    nom_instantane = "avant-" + datetime.now().strftime("%m%d-%H%M")
    afficher(f"Instantané de sécurité « {nom_instantane} »")
    lab.instantane(params, plan.lab, nom_instantane, vmware=vmware, afficher=afficher)
    machines_avant = set(etat["machines"])
    try:
        _appliquer(params, journal, plan, fichier, maitre, examen, deploye, vmware, afficher)
        afficher("Vérification :")
        resultats = lab.verifier(params, plan, maitre, vmware=vmware, afficher=afficher)
        ecarts = [r for r in resultats if r["attendu"] != r["obtenu"]]
        if ecarts:
            raise lab.ErreurLab(f"{len(ecarts)} test(s) en écart après la modification")
    except Exception as exc:
        afficher(f"Échec : {exc}")
        afficher(f"Retour à l'instantané « {nom_instantane} » :")
        etat = lab.lire_etat(params, plan.lab)
        for nom in sorted(set(etat["machines"]) - machines_avant):  # machines ajoutées : supprimées
            vmware.supprimer(Path(etat["machines"][nom]["vmx"]), racine_autorisee=lab.dossier_lab(params, plan.lab))
            del etat["machines"][nom]
            afficher(f"  - {nom} : supprimée")
        etat["plan"] = deploye
        lab.ecrire_etat(params, etat)
        lab.restaurer(params, plan.lab, nom_instantane, vmware=vmware, afficher=afficher)
        lab.supprimer_instantane(params, plan.lab, nom_instantane, vmware=vmware, afficher=lambda _: None)
        raise lab.ErreurLab(f"Modification annulée, le lab est revenu à son état d'avant ({exc}).") from None
    lab.supprimer_instantane(params, plan.lab, nom_instantane, vmware=vmware, afficher=lambda _: None)
    afficher(f"Instantané « {nom_instantane} » supprimé (modification validée).")
    # Machines retirées du fichier : supprimées seulement une fois la modification validée (une machine
    # supprimée ne reviendrait pas avec l'instantané en cas de retour arrière).
    etat = lab.lire_etat(params, plan.lab)
    for nom in sorted(set(deploye["vms"]) - {vm.nom for vm in plan.vms}):
        if nom in etat["machines"]:
            vmware.supprimer(Path(etat["machines"][nom]["vmx"]), racine_autorisee=lab.dossier_lab(params, plan.lab))
            del etat["machines"][nom]
            afficher(f"  - {nom} : machine retirée et supprimée")
    lab.ecrire_etat(params, etat)
    return len(changements)


def _appliquer(params, journal, plan, fichier, maitre, examen, deploye, vmware, afficher) -> None:
    from pathlib import Path

    from forgewright import lab

    etat = lab.lire_etat(params, plan.lab)
    mot_de_passe = lab.mot_de_passe_lab(params, maitre, plan.lab, examen)
    segments_ids = {s: lab.identifiant_segment(s) for s in plan.segments.values()}
    par_nom = {vm.nom: vm for vm in plan.vms}
    nouveau = resume_plan(plan)

    def oublier(machine: str, role: str) -> None:  # le rôle sera rejoué par le déploiement
        if machine in etat["machines"] and role in etat["machines"][machine].get("roles", []):
            etat["machines"][machine]["roles"].remove(role)

    def services_de(service: str) -> list[str]:
        return [n for n, vm in nouveau["vms"].items() if service in vm["services"]]

    deplacees = [n for n in nouveau["vms"] if n in deploye["vms"]
                 and (deploye["vms"][n]["zone"], deploye["vms"][n]["adresse"])
                 != (nouveau["vms"][n]["zone"], nouveau["vms"][n]["adresse"])]
    for nom in deplacees:
        vm, vmx = par_nom[nom], Path(etat["machines"][nom]["vmx"])
        afficher(f"  {nom} : déplacement vers {nouveau['vms'][nom]['zone']} ({nouveau['vms'][nom]['adresse']})")
        # Le script de premier démarrage réappliquera l'adresse depuis les nouvelles valeurs guestinfo.
        if not vmware.executer_invite(vmx, "forgewright", mot_de_passe, "/usr/bin/sudo", "rm", "-f",
                                      "/var/lib/forgewright/premier-demarrage.fait"):
            raise lab.ErreurLab(f"{nom} : préparation du déplacement impossible (compte forgewright refusé).")
        vmware.arreter(vmx)
        lab.regler_vmx(vmx, lab.reglages_vm(vm, segments_ids, plan.lab))
        vmware.definir_guestinfo(vmx, lab.guestinfo_vm(vm, mot_de_passe, plan.lab, plan.domaine, plan.relais, plan))
        vmware.demarrer(vmx, interface=vm_visibles())
        lab.attendre_prets(vmware, etat, [nom], afficher, delai=300)
        etat["machines"][nom].update(adresse=vm.cartes[0].adresse, segment=vm.cartes[0].reseau)
        for dc in [n for n, v in nouveau["vms"].items() if "ad-foret" in v["roles"]]:
            oublier(dc, "dns-lab")
        if "nextcloud" in vm.services:
            vmware.executer_invite(vmx, "forgewright", mot_de_passe, "/usr/bin/sudo", "-u", "www-data", "php",
                                   "/var/www/nextcloud/occ", "config:system:set", "trusted_domains", "2",
                                   f"--value={vm.cartes[0].adresse.split('/')[0]}")
        if set(vm.services) & {"glpi", "nextcloud"}:
            for machine in services_de("reverse-proxy"):
                oublier(machine, "reverse-proxy")
            for machine in services_de("mariadb"):
                oublier(machine, "mariadb")
        if "reverse-proxy" in vm.services:
            oublier(nom, "reverse-proxy")

    if set(nouveau["comptes"]) - set(deploye["comptes"]):
        for dc in [n for n, v in nouveau["vms"].items() if "ad-foret" in v["roles"]]:
            oublier(dc, "annuaire")

    publies = nouveaux_publies(deploye, nouveau)
    if publies:  # le reverse proxy déjà en place reçoit les nouveaux sites (rôle rejoué)
        for machine in services_de("reverse-proxy"):
            oublier(machine, "reverse-proxy")
    ajoutees = set(nouveau["vms"]) - set(deploye["vms"])
    if ajoutees or publies:  # enregistrements et alias DNS des nouvelles machines (rôle rejoué, idempotent)
        for dc in [n for n, v in nouveau["vms"].items() if "ad-foret" in v["roles"]]:
            oublier(dc, "dns-lab")
    if any(set(nouveau["vms"][n]["services"]) & set(APPLICATIONS_BDD) for n in ajoutees):
        for machine in services_de("mariadb"):  # une base de plus sur le serveur MariaDB (rôle idempotent)
            oublier(machine, "mariadb")

    # Pare-feu : nouvelle configuration (zones, flux, publication) appliquée au redémarrage.
    pare_feu = next((vm for vm in plan.vms if vm.modele == "opnsense"), None)
    if pare_feu and (deplacees or nouveau["zones"] != deploye["zones"] or nouveau["flux"] != deploye.get("flux", [])
                     or relais_modifies(deploye, nouveau) or nouveau["proxy"] != deploye["proxy"] or nouveau["publies"] != deploye["publies"]):
        vmx = Path(etat["machines"][pare_feu.nom]["vmx"])
        generation = etat.get("generation_pare_feu", 1) + 1
        afficher(f"  {pare_feu.nom} : nouvelle configuration (génération {generation})")
        # Cartes dans un ordre stable : chaque zone déjà déployée garde sa carte (même numéro, même MAC),
        # les nouvelles zones prennent les cartes suivantes.
        ordre = etat.get("cartes_pare_feu") or ["wan", *deploye["zones"]]
        pare_feu.cartes.sort(key=lambda c: (ordre.index(c.zone) if c.zone in ordre else len(ordre)))
        vmware.arreter(vmx)
        lab.regler_vmx(vmx, lab.reglages_vm(pare_feu, segments_ids, plan.lab))
        valeurs = lab.guestinfo_vm(pare_feu, mot_de_passe, plan.lab, plan.domaine, plan.relais, plan)
        valeurs["forgewright.generation"] = str(generation)
        vmware.definir_guestinfo(vmx, valeurs)
        vmware.demarrer(vmx, interface=vm_visibles())
        try:
            lab.attendre_prets(vmware, etat, [pare_feu.nom], afficher, delai=300)
        except lab.ErreurLab as exc:
            # Journaux du pare-feu récupérés avant le retour à l'instantané, qui les effacerait.
            afficher(f"  {pare_feu.nom} : récupération du diagnostic avant le retour arrière")
            try:
                fichiers = lab.diagnostic(params, plan.lab, pare_feu.nom, maitre, vmware=vmware, afficher=afficher)
            except Exception as erreur:  # noqa: BLE001 - le diagnostic ne doit pas cacher l'échec d'origine
                fichiers, _ = [], afficher(f"  diagnostic impossible : {erreur}")
            ou = f" Diagnostic : {fichiers[0].parent}" if fichiers else ""
            raise lab.ErreurLab(f"{pare_feu.nom} : nouvelle configuration non appliquée ({exc}).{ou}") from None
        etat["generation_pare_feu"] = generation
        etat["cartes_pare_feu"] = [c.zone for c in pare_feu.cartes]
    lab.ecrire_etat(params, etat)

    # Nouvelles machines, rôles et services à (re)jouer : le déploiement ne refait que ce qui manque.
    lab.deployer(params, journal, plan, fichier, maitre, examen, vmware=vmware, afficher=afficher)

    if "glpi" in publies:  # GLPI déjà installé : son adresse publique passe en HTTPS
        etat = lab.lire_etat(params, plan.lab)
        url = f"https://glpi.{plan.domaine}"
        for nom in services_de("glpi"):
            afficher(f"  {nom} : adresse publique de GLPI -> {url}")
            if not vmware.executer_invite(Path(etat["machines"][nom]["vmx"]), "forgewright", mot_de_passe,
                                          "/usr/bin/sudo", "-u", "www-data", "php", "/var/www/glpi/bin/console",
                                          "config:set", "--context=core", "url_base", url):
                raise lab.ErreurLab(f"{nom} : adresse publique de GLPI non modifiée.")
    if "nextcloud" in publies:  # Nextcloud déjà installé : liens en HTTPS, reverse proxy de confiance
        etat = lab.lire_etat(params, plan.lab)
        for nom in services_de("nextcloud"):
            afficher(f"  {nom} : Nextcloud derrière le reverse proxy -> https://nextcloud.{plan.domaine}")
            for reglage in (["overwriteprotocol", "--value=https"],
                            ["overwritehost", f"--value=nextcloud.{plan.domaine}"],
                            ["overwrite.cli.url", f"--value=https://nextcloud.{plan.domaine}"],
                            ["trusted_proxies", "0", f"--value={plan.proxy}"]):
                if not vmware.executer_invite(Path(etat["machines"][nom]["vmx"]), "forgewright", mot_de_passe,
                                              "/usr/bin/sudo", "-u", "www-data", "php", "/var/www/nextcloud/occ",
                                              "config:system:set", *reglage):
                    raise lab.ErreurLab(f"{nom} : réglage {reglage[0]} de Nextcloud non modifié.")
