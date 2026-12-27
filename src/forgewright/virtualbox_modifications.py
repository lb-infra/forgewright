"""Modifications d'un lab VirtualBox déployé : même comparaison et mêmes garanties que sous VMware.

Instantané de chaque machine avant d'agir ; si une étape ou la vérification échoue, chaque machine revient à
son instantané et les machines ajoutées sont supprimées. Les machines retirées du fichier ne sont supprimées
qu'une fois la modification validée.

Ce qui est appliqué : nouvelles machines, rôles et services, jonction au domaine, utilisateurs de l'annuaire,
mémoire et processeurs, déplacement d'une Debian dans une autre zone ou à une autre adresse, nouvelles zones et
flux du pare-feu, publication HTTPS. Les changements non pris en charge sont refusés avant toute action, avec
la raison (voir modifications.comparer).
"""

from __future__ import annotations

from datetime import datetime

from forgewright import passage
from forgewright.modifications import comparer, nouveaux_publies, relais_modifies, resume_plan
from forgewright.plan import Plan
from forgewright.topologie import APPLICATIONS_BDD


def appliquer(params, journal, plan: Plan, fichier, maitre: str, examen: bool, vbox=None, afficher=print) -> int:
    from forgewright import virtualbox_lab as vl
    from forgewright.lab import ErreurLab
    from forgewright.virtualbox import VirtualBox

    vbox = vbox or VirtualBox()
    etat = vl.lire_etat(params, plan.lab)
    if "plan" not in etat:
        raise ErreurLab(f"Le lab {plan.lab} n'a pas de plan mémorisé : le redéployer une fois.")
    deploye = etat["plan"]
    changements = comparer(deploye, plan)
    bloquants = [c for c in changements if not c.possible]
    if bloquants:
        raise ErreurLab("Changements non pris en charge : " + " ; ".join(f"{c.cible} ({c.raison})" for c in bloquants))
    if not changements:
        return 0

    nom_instantane = "avant-" + datetime.now().strftime("%m%d-%H%M")
    machines_avant, passage_avant = dict(etat["machines"]), dict(etat.get("passage") or {})
    afficher(f"[étape 1/4] Instantané de sécurité « {nom_instantane} » de chaque machine")
    rallumees = vl.photographier(vbox, etat, machines_avant, nom_instantane, afficher)
    try:
        vl.attendre_reponse(vbox, etat, reversed(rallumees), vl.mot_de_passe_lab(params, maitre, plan.lab, examen), afficher)
        afficher("[étape 2/4] Application des changements")
        _appliquer(params, journal, plan, fichier, maitre, examen, deploye, vbox, afficher)
        afficher("[étape 3/4] Vérification du lab modifié")
        resultats = vl.verifier(params, plan.lab, maitre, vbox=vbox, afficher=afficher, plan=plan, patience=120)
        echecs = [r for r in resultats if not r["ok"]]
        if echecs:
            raise ErreurLab(f"{len(echecs)} contrôle(s) en échec après la modification")
    except Exception as exc:
        afficher(f"Échec : {exc}")
        afficher(f"Retour à l'instantané « {nom_instantane} » :")
        etat = vl.lire_etat(params, plan.lab)
        for nom in sorted(set(etat["machines"]) - set(machines_avant)):   # machines ajoutées : supprimées
            vbox.supprimer(etat["machines"][nom]["vm"])
            afficher(f"  - {nom} : supprimée")
        for nom, machine in machines_avant.items():
            vbox.arreter(machine["vm"], force=True)
            vbox.attendre_arret(machine["vm"], 120, eteindre_ensuite=True)
            vbox.vbox("snapshot", machine["vm"], "restore", nom_instantane, delai=900)
            vbox.vbox("snapshot", machine["vm"], "delete", nom_instantane, delai=900, accepter_echec=True)
            if nom in rallumees:   # éteinte par l'utilisateur avant la modification : elle le reste
                vbox.demarrer(machine["vm"], visible=_visibles())
            afficher(f"  < {nom} : revenue à son état d'avant{'' if nom in rallumees else ', éteinte'}")
        etat["machines"], etat["plan"], etat["passage"] = machines_avant, deploye, passage_avant
        vl.ecrire_etat(params, etat)
        raise ErreurLab(f"Modification annulée, le lab est revenu à son état d'avant ({exc}).") from None

    afficher("[étape 4/4] Modification validée : instantanés supprimés")
    etat = vl.lire_etat(params, plan.lab)
    for machine in machines_avant.values():
        vbox.vbox("snapshot", machine["vm"], "delete", nom_instantane, delai=900, accepter_echec=True)
    for nom in sorted(set(deploye["vms"]) - {vm.nom for vm in plan.vms}):
        if nom in etat["machines"]:
            vbox.supprimer(etat["machines"][nom]["vm"])
            passage.oublier(vbox, etat, nom)
            del etat["machines"][nom]
            afficher(f"  - {nom} : machine retirée et supprimée")
    vl.ecrire_etat(params, etat)
    if not set(etat["machines"]) - set(machines_avant):   # une VM ajoutée, elle, a besoin de son pare-feu
        for nom in vl.ordre_arret(etat, set(etat["machines"]) - set(rallumees)):
            vbox.arreter(etat["machines"][nom]["vm"])
            vbox.attendre_arret(etat["machines"][nom]["vm"], 180, eteindre_ensuite=True, insister=True)
            afficher(f"  - {nom} : éteinte, comme avant la modification")
    return len(changements)


def _visibles() -> bool:
    from forgewright.reglages import vm_visibles
    return vm_visibles()


def redemarrer(vbox, nom_vm: str, reglages: list[str], proprietes: dict | None = None) -> None:
    """Arrêt propre, réglages de la VM éteinte (cartes, mémoire...), propriétés invitées, puis redémarrage."""
    vbox.arreter(nom_vm)
    vbox.attendre_arret(nom_vm, 180, eteindre_ensuite=True, insister=True)
    if reglages:
        vbox.regler(nom_vm, *reglages)
    if proprietes:
        vbox.definir_proprietes(nom_vm, proprietes)
    vbox.demarrer(nom_vm, visible=_visibles())


def _appliquer(params, journal, plan, fichier, maitre, examen, deploye, vbox, afficher) -> None:
    from forgewright import virtualbox_lab as vl
    from forgewright.lab import ErreurLab

    etat = vl.lire_etat(params, plan.lab)
    mot_de_passe = vl.mot_de_passe_lab(params, maitre, plan.lab, examen)
    par_nom = {vm.nom: vm for vm in plan.vms}
    nouveau = resume_plan(plan)

    def oublier(machine: str, role: str) -> None:  # le rôle sera rejoué par le déploiement
        if machine in etat["machines"] and role in etat["machines"][machine].get("roles", []):
            etat["machines"][machine]["roles"].remove(role)

    def services_de(service: str) -> list[str]:
        return [n for n, vm in nouveau["vms"].items() if service in vm["services"]]

    def controleurs() -> list[str]:
        return [n for n, v in nouveau["vms"].items() if "ad-foret" in v["roles"]]

    communes = [n for n in nouveau["vms"] if n in deploye["vms"] and n in etat["machines"]]

    # Mémoire et processeurs.
    for nom in communes:
        avant, apres = deploye["vms"][nom], nouveau["vms"][nom]
        if "memoire" in avant and (avant["memoire"], avant["processeurs"]) != (apres["memoire"], apres["processeurs"]):
            afficher(f"  {nom} : {apres['memoire']} Mo, {apres['processeurs']} vCPU")
            redemarrer(vbox, etat["machines"][nom]["vm"],
                        ["--memory", str(apres["memoire"]), "--cpus", str(apres["processeurs"])])
            # Pas attendre_prets : la VM ne signale « prête » qu'à son tout premier démarrage, déjà passé ici.
            vl.attendre_reponse(vbox, etat, [nom], mot_de_passe, afficher)

    # Déplacements (Debian seulement, refusés sinon par la comparaison).
    deplacees = [n for n in communes if (deploye["vms"][n]["zone"], deploye["vms"][n]["adresse"])
                 != (nouveau["vms"][n]["zone"], nouveau["vms"][n]["adresse"])]
    for nom in deplacees:
        vm, machine = par_nom[nom], etat["machines"][nom]
        afficher(f"  {nom} : déplacement vers {nouveau['vms'][nom]['zone']} ({nouveau['vms'][nom]['adresse']})")
        # Le script de premier démarrage réappliquera l'adresse depuis les nouvelles propriétés invitées.
        if not vl.lancer(vbox, machine, mot_de_passe, "/usr/bin/sudo", "rm", "-f",
                         "/var/lib/forgewright/premier-demarrage.fait"):
            raise ErreurLab(f"{nom} : préparation du déplacement impossible (compte forgewright refusé).")
        machine["pret"] = False
        redemarrer(vbox, machine["vm"], vl.options_vm(vm, plan.lab, vl.interface_pont(vbox) if vm.cartes[0].reseau == "pont" else ""), vl.proprietes(vm, mot_de_passe, plan))
        vl.attendre_prets(vbox, etat, [nom], afficher, delai=600)
        machine.update(adresse=vm.cartes[0].adresse, segment=vm.cartes[0].reseau, zone=vm.cartes[0].zone,
                       passerelle=vm.passerelle)
        for dc in controleurs():
            oublier(dc, "dns-lab")
        if "nextcloud" in vm.services:
            vl.lancer(vbox, machine, mot_de_passe, "/usr/bin/sudo", "-u", "www-data", "php", "/var/www/nextcloud/occ",
                      "config:system:set", "trusted_domains", "2", f"--value={vm.cartes[0].adresse.split('/')[0]}")
        if set(vm.services) & {"glpi", "nextcloud"}:
            for autre in services_de("reverse-proxy") + services_de("mariadb"):
                oublier(autre, "reverse-proxy")
                oublier(autre, "mariadb")
        if "reverse-proxy" in vm.services:
            oublier(nom, "reverse-proxy")

    if set(nouveau["comptes"]) - set(deploye["comptes"]):
        for dc in controleurs():
            oublier(dc, "annuaire")
    publies = nouveaux_publies(deploye, nouveau)
    if publies:
        for machine in services_de("reverse-proxy"):
            oublier(machine, "reverse-proxy")
    ajoutees = set(nouveau["vms"]) - set(deploye["vms"])
    if ajoutees or publies:
        for dc in controleurs():
            oublier(dc, "dns-lab")
    if any(set(nouveau["vms"][n]["services"]) & set(APPLICATIONS_BDD) for n in ajoutees):
        for machine in services_de("mariadb"):
            oublier(machine, "mariadb")

    # Pare-feu : nouvelles zones, flux ou publication, appliqués au redémarrage (génération suivante).
    pare_feu = next((vm for vm in plan.vms if vm.modele == "opnsense"), None)
    if pare_feu and pare_feu.nom in etat["machines"] and (
            deplacees or nouveau["zones"] != deploye["zones"] or nouveau["flux"] != deploye.get("flux", [])
            or relais_modifies(deploye, nouveau) or nouveau["proxy"] != deploye["proxy"] or nouveau["publies"] != deploye["publies"]):
        machine = etat["machines"][pare_feu.nom]
        generation = etat.get("generation_pare_feu", 1) + 1
        afficher(f"  {pare_feu.nom} : nouvelle configuration (génération {generation})")
        # Chaque zone déjà déployée garde sa carte (même numéro, même adresse MAC) ; les nouvelles suivent.
        ordre = etat.get("cartes_pare_feu") or ["wan", *deploye["zones"]]
        pare_feu.cartes.sort(key=lambda c: (ordre.index(c.zone) if c.zone in ordre else len(ordre)))
        options = vl.options_vm(pare_feu, plan.lab)
        if plan.proxy:
            etat["acces"] = etat.get("acces") or vl.ports_publication(params, plan.lab)
            posees = passage.regles_nat(vbox, machine["vm"])   # une redirection du même nom serait refusée
            regles = vl.options_publication(etat["acces"])
            options += [x for i in range(0, len(regles), 2) if regles[i + 1].split(",")[0] not in posees for x in regles[i:i + 2]]
        valeurs = vl.proprietes(pare_feu, mot_de_passe, plan)
        ouvert = etat.get("passage") or {}
        if ouvert.get("cible"):   # accès depuis ce PC : suit la machine, ou laisse la place au reverse proxy
            suivie = etat["machines"].get(ouvert["machine"])
            if plan.proxy or not suivie or ouvert["machine"] not in par_nom:
                passage.retirer_porte(vbox, machine["vm"])
                etat["passage"] = {}
            else:
                ouvert["cible"] = suivie["adresse"].split("/")[0]
                valeurs["publication"] = f"{ouvert['cible']}|"
        valeurs["generation"] = str(generation)
        machine["pret"] = False
        redemarrer(vbox, machine["vm"], options, valeurs)
        vl.attendre_prets(vbox, etat, [pare_feu.nom], afficher, delai=600)
        etat["generation_pare_feu"] = generation
        etat["cartes_pare_feu"] = [c.zone for c in pare_feu.cartes]
    vl.ecrire_etat(params, etat)

    # Nouvelles machines, rôles et services à (re)jouer : le déploiement ne refait que ce qui manque.
    vl.deployer(params, journal, plan, fichier, maitre, examen, vbox=vbox, afficher=afficher)

    etat = vl.lire_etat(params, plan.lab)
    if "glpi" in publies:  # GLPI déjà installé : son adresse publique passe en HTTPS
        url = f"https://glpi.{plan.domaine}"
        for nom in services_de("glpi"):
            afficher(f"  {nom} : adresse publique de GLPI -> {url}")
            if not vl.lancer(vbox, etat["machines"][nom], mot_de_passe, "/usr/bin/sudo", "-u", "www-data", "php",
                             "/var/www/glpi/bin/console", "config:set", "--context=core", "url_base", url):
                raise ErreurLab(f"{nom} : adresse publique de GLPI non modifiée.")
    if "nextcloud" in publies:  # Nextcloud déjà installé : liens en HTTPS, reverse proxy de confiance
        for nom in services_de("nextcloud"):
            afficher(f"  {nom} : Nextcloud derrière le reverse proxy -> https://nextcloud.{plan.domaine}")
            for reglage in (["overwriteprotocol", "--value=https"], ["overwritehost", f"--value=nextcloud.{plan.domaine}"],
                            ["overwrite.cli.url", f"--value=https://nextcloud.{plan.domaine}"],
                            ["trusted_proxies", "0", f"--value={plan.proxy}"]):
                if not vl.lancer(vbox, etat["machines"][nom], mot_de_passe, "/usr/bin/sudo", "-u", "www-data", "php",
                                 "/var/www/nextcloud/occ", "config:system:set", *reglage):
                    raise ErreurLab(f"{nom} : réglage {reglage[0]} de Nextcloud non modifié.")
