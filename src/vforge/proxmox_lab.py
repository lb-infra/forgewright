"""Déploiement d'un lab VForge dans Proxmox VE (tâche G du chantier Proxmox).

Même plan que sur VMware (vforge.plan) ; seuls les moyens changent :
- zones : une étiquette VLAN par zone sur le pont vmbr1 (au lieu d'un segment LAN VMware par zone) ;
- pare-feu : clone du modèle OPNsense 9010, configuré par un fichier JSON déposé par l'agent invité
  (les mêmes valeurs que guestinfo sous VMware) ;
- Debian : clone du modèle 9001, adresse, passerelle et DNS donnés par cloud-init ;
- vérification : commandes lancées dans les VM par l'agent invité, sans réseau d'administration.
Les rôles (AD, GLPI...) viendront aux tâches H et J.
"""

from __future__ import annotations

import json
import time

from vforge import proxmox as pxm
from vforge import proxmox_opnsense as po
from vforge.lab import adresse_mac, guestinfo_vm
from vforge.plan import Plan, VMPlanifiee

MODELES = {"opnsense": po.ID_MODELE_OPNSENSE, "debian13": pxm.ID_MODELE_DEBIAN}


def identifiants(plan: Plan, site: int) -> dict[str, int]:
    """VMID stables : 10000 + 100 x numéro de site + rang (site 8 : 10801, 10802...) ; jamais dans la plage
    des modèles (9000 à 9999)."""
    return {vm.nom: 10000 + 100 * site + rang for rang, vm in enumerate(plan.vms, start=1)}


def cartes_proxmox(vm: VMPlanifiee, lab: str, vlans: dict[str, int]) -> dict[str, str]:
    """net0, net1... : WAN sur vmbr0 (sans étiquette), chaque zone sur vmbr1 avec son VLAN ; MAC fixes."""
    reglages = {}
    for numero, carte in enumerate(vm.cartes):
        mac = adresse_mac(lab, vm.nom, numero)
        if carte.reseau == "nat":
            reglages[f"net{numero}"] = f"virtio={mac},bridge=vmbr0"
        else:
            reglages[f"net{numero}"] = f"virtio={mac},bridge={pxm.PONT_LAB},tag={vlans[carte.zone]}"
    return reglages


def config_pare_feu(vm: VMPlanifiee, mot_de_passe: str, plan: Plan, generation: int = 1) -> dict[str, str]:
    """Les valeurs guestinfo du pare-feu, sans le préfixe « vforge. », plus la génération."""
    valeurs = {cle.removeprefix("vforge."): valeur for cle, valeur in
               guestinfo_vm(vm, mot_de_passe, plan.lab, plan.domaine, plan.relais, plan).items()}
    valeurs["generation"] = str(generation)
    return valeurs


def _cloner(px, noeud, modele: int, vmid: int, nom: str, vm: VMPlanifiee, reglages: dict, afficher) -> None:
    if vmid in px.machines(noeud):
        afficher(f"  = {vm.nom} ({vmid}) : déjà déployée")
        return
    afficher(f"  + {vm.nom} ({vmid}) : clone lié du modèle {modele}")
    px.attendre_tache(noeud, px.requete("POST", f"/nodes/{noeud}/qemu/{modele}/clone",
                                        {"newid": vmid, "name": nom, "full": 0}))
    px.requete("PUT", f"/nodes/{noeud}/qemu/{vmid}/config",
               {"memory": vm.memoire, "cores": vm.processeurs, "onboot": 1, **reglages})


def _demarrer(px, noeud, vmid: int) -> None:
    if px.requete("GET", f"/nodes/{noeud}/qemu/{vmid}/status/current").get("status") != "running":
        px.attendre_tache(noeud, px.requete("POST", f"/nodes/{noeud}/qemu/{vmid}/status/start"))


def deployer(px: pxm.Proxmox, plan: Plan, vlans: dict[str, int], site: int, mot_de_passe: str,
             afficher=print) -> dict[str, int]:
    noeud = px.noeud()
    pxm.assurer_pont_vlan(px, noeud, afficher=afficher)
    ids = identifiants(plan, site)
    for vm in plan.vms:
        if vm.modele not in MODELES:
            raise pxm.ErreurProxmox(f"{vm.nom} : modèle {vm.modele} pas encore disponible dans Proxmox "
                                    f"(possibles : {', '.join(MODELES)}).")
    debut = time.monotonic()
    pare_feu = next(vm for vm in plan.vms if vm.modele == "opnsense")
    vmid_fw = ids[pare_feu.nom]
    deja = vmid_fw in px.machines(noeud)
    _cloner(px, noeud, MODELES["opnsense"], vmid_fw, f"{plan.lab}-{pare_feu.nom}".lower(), pare_feu,
            cartes_proxmox(pare_feu, plan.lab, vlans), afficher)
    _demarrer(px, noeud, vmid_fw)
    pxm.attendre_agent(px, noeud, vmid_fw, delai=600)
    if not deja:
        afficher(f"  {pare_feu.nom} : configuration (zones, règles, flux) déposée par l'agent invité, redémarrage")
        pxm.ecrire_fichier(px, noeud, vmid_fw, "/conf/vforge/config.json",
                           json.dumps(config_pare_feu(pare_feu, mot_de_passe, plan)).encode("utf-8"))
        code, sortie, erreurs = pxm.executer(px, noeud, vmid_fw, ["/usr/local/bin/python3",
                                                                    "/usr/local/sbin/vforge-premier-demarrage.py"])
        if code != 0:
            raise pxm.ErreurProxmox(f"{pare_feu.nom} : configuration refusée ({(erreurs or sortie).strip()[-400:]})")
        etat = pxm.lire_fichier(px, noeud, vmid_fw, "/var/db/vforge/etat").strip()
        if etat != "pret":
            raise pxm.ErreurProxmox(f"{pare_feu.nom} : configuration en échec ({etat})")
        px.attendre_tache(noeud, px.requete("POST", f"/nodes/{noeud}/qemu/{vmid_fw}/status/reboot"))
        time.sleep(20)
        pxm.attendre_agent(px, noeud, vmid_fw, delai=600)

    for vm in plan.vms:
        if vm is pare_feu:
            continue
        carte = vm.cartes[0]
        ipconfig = f"ip={carte.adresse}" + (f",gw={vm.passerelle}" if vm.passerelle else "")
        _cloner(px, noeud, MODELES[vm.modele], ids[vm.nom], f"{plan.lab}-{vm.nom}".lower(), vm, {
            **cartes_proxmox(vm, plan.lab, vlans), "ipconfig0": ipconfig,
            "nameserver": vm.dns or vm.passerelle, "searchdomain": plan.domaine,
            "ciuser": "vforge", "cipassword": mot_de_passe}, afficher)
        _demarrer(px, noeud, ids[vm.nom])
    for vm in plan.vms:
        if vm is not pare_feu:
            pxm.attendre_agent(px, noeud, ids[vm.nom], delai=600)
    afficher(f"Lab {plan.lab} prêt dans Proxmox en {(time.monotonic() - debut) / 60:.0f} min.")
    return ids


def verifier(px: pxm.Proxmox, plan: Plan, ids: dict[str, int], afficher=print) -> list[dict]:
    """Depuis chaque machine Debian : passerelle, Internet (à travers le pare-feu), et les autres zones,
    qui doivent être bloquées sauf flux de service ouverts par le plan."""
    noeud = px.noeud()
    autorises = {(source, destination) for source, destination, *_ in plan.flux}
    debians = [vm for vm in plan.vms if vm.modele != "opnsense"]
    resultats = []

    def tester(vm, libelle, adresse, attendu, port=22):
        # ping, ou à défaut une connexion TCP (l'image cloud n'a pas toujours ping)
        commande = (f"ping -c 2 -W 2 {adresse} >/dev/null 2>&1 || "
                    f"timeout 4 bash -c 'echo > /dev/tcp/{adresse}/{port}' 2>/dev/null")
        code, _, _ = pxm.executer(px, noeud, ids[vm.nom], ["bash", "-c", commande], delai=60)
        obtenu = code == 0
        resultats.append({"source": vm.nom, "test": libelle, "attendu": attendu, "obtenu": obtenu})
        etat = "ok" if obtenu == attendu else "ÉCART"
        afficher(f"  [{etat:^5}] {vm.nom:<12} {libelle:<34} {'passe' if obtenu else 'bloqué'} "
                 f"(attendu : {'passe' if attendu else 'bloqué'})")

    for vm in debians:
        tester(vm, f"passerelle {vm.passerelle}", vm.passerelle, True, port=53)
        tester(vm, "Internet (1.1.1.1)", "1.1.1.1", True, port=53)
        for autre in debians:
            if autre is vm or autre.cartes[0].zone == vm.cartes[0].zone:
                continue
            adresse = autre.cartes[0].adresse.split("/")[0]
            tester(vm, f"{autre.nom} ({autre.cartes[0].zone}, {adresse})", adresse,
                   (vm.nom, autre.nom) in autorises)
    return resultats
