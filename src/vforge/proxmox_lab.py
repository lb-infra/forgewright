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
TAILLE_PAR_AGENT = 40 * 1024  # au-delà, la VM télécharge le fichier depuis le PC (empreinte vérifiée)


class ExecutantProxmox:
    """Mêmes méthodes que roles.Executant (VMware Tools), par l'agent invité QEMU. Les commandes tournent en
    root dans la VM : le « sudo » des scripts de rôle est sans effet."""

    linux = True

    def __init__(self, px: pxm.Proxmox, noeud: str, vmid: int, nom: str, journaux, ip_pc: str, afficher=print):
        self.px, self.noeud, self.vmid, self.nom = px, noeud, vmid, nom
        self.journaux, self.ip_pc, self.afficher = journaux, ip_pc, afficher

    def deposer(self, source, cible: str) -> None:
        import hashlib

        from vforge import constructeur
        from vforge.roles import ErreurRole

        donnees = source.read_bytes()
        if len(donnees) <= TAILLE_PAR_AGENT:
            pxm.ecrire_fichier(self.px, self.noeud, self.vmid, cible, donnees)
            return
        # Gros fichier (archive GLPI, Nextcloud) : servi par le PC le temps du transfert, vérifié à l'arrivée.
        serveur = constructeur.demarrer_serveur(self.ip_pc, {"/fichier": donnees})
        try:
            url = f"http://{self.ip_pc}:{serveur.server_port}/fichier"
            code, _, erreurs = pxm.executer(self.px, self.noeud, self.vmid, ["sh", "-c",
                                            f"curl -fsS -o '{cible}' '{url}' || wget -q -O '{cible}' '{url}'"],
                                            delai=1800)
        finally:
            serveur.shutdown()
        if code != 0:
            raise ErreurRole(f"Copie de {source.name} dans {self.nom} impossible ({erreurs.strip()[-200:]})")
        _, sortie, _ = pxm.executer(self.px, self.noeud, self.vmid, ["sha256sum", cible])
        if sortie.split()[:1] != [hashlib.sha256(donnees).hexdigest()]:
            raise ErreurRole(f"Copie de {source.name} dans {self.nom} : empreinte différente à l'arrivée.")

    def commande(self, programme: str, *arguments: str, delai: int = 120) -> bool:
        try:
            code, _, _ = pxm.executer(self.px, self.noeud, self.vmid, [programme, *arguments], delai=delai)
        except pxm.ErreurProxmox:
            return False
        return code == 0

    def script_linux(self, nom: str, delai: int = 3600) -> None:
        from vforge.roles import DOSSIER_ROLES, ErreurRole

        cible = f"/tmp/role-{nom}.sh"
        self.deposer(DOSSIER_ROLES / f"{nom}.sh", cible)
        reussi = self.commande("/bin/sh", "-c", f"sh {cible} > /tmp/role-{nom}.log 2>&1", delai=delai)
        journal = self.journaux / f"role-{nom}.log"
        journal.parent.mkdir(parents=True, exist_ok=True)
        try:
            texte = pxm.lire_fichier(self.px, self.noeud, self.vmid, f"/tmp/role-{nom}.log")
        except pxm.ErreurProxmox:
            texte = ""
        journal.write_text(texte, encoding="utf-8")
        for ligne in texte.splitlines():
            if ligne.startswith(("==>", "Déjà")):
                self.afficher(f"      {ligne}")
        if not reussi:
            fin = texte.strip().splitlines()[-1:]
            raise ErreurRole(f"Rôle {nom} en échec : {fin[0] if fin else 'voir le journal'} ({journal})")

    def script(self, nom: str, *arguments: str, **_options) -> None:
        from vforge.roles import ErreurRole
        raise ErreurRole(f"{self.nom} : les rôles Windows dans Proxmox arrivent à la tâche J ({nom}).")

    def attendre(self, controle: tuple[str, ...] = (), delai: int = 1200) -> None:
        time.sleep(30)
        pxm.attendre_agent(self.px, self.noeud, self.vmid, delai=delai)
        if controle and not self.commande(*controle, delai=60):
            from vforge.roles import ErreurRole
            raise ErreurRole(f"{self.nom} : contrôle en échec après le redémarrage.")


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


CONTROLES_SERVICES = {
    "glpi": ("GLPI répond (HTTP)", "curl -fsS -o /dev/null http://localhost/"),
    "nextcloud": ("Nextcloud répond (status.php)", "curl -fsS http://localhost/status.php | grep -q installed..true"),
    "mariadb": ("MariaDB répond", "mariadb-admin ping >/dev/null"),
    "reverse-proxy": ("reverse proxy HTTPS", "curl -sk -o /dev/null https://localhost/"),
}


def verifier_services(px: pxm.Proxmox, plan: Plan, ids: dict[str, int], afficher=print) -> list[dict]:
    noeud = px.noeud()
    resultats = []
    for vm in plan.vms:
        for service in vm.services:
            if service not in CONTROLES_SERVICES:
                continue
            libelle, commande = CONTROLES_SERVICES[service]
            code, _, _ = pxm.executer(px, noeud, ids[vm.nom], ["bash", "-c", commande], delai=60)
            resultats.append({"source": vm.nom, "test": libelle, "attendu": True, "obtenu": code == 0})
            afficher(f"  [{'ok' if code == 0 else 'ÉCART':^5}] {vm.nom:<12} {libelle:<34} {'oui' if code == 0 else 'non'}")
    return resultats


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


def detruire(px: pxm.Proxmox, plan: Plan, site: int, afficher=print) -> int:
    """Arrête et supprime les VM du lab dans Proxmox (jamais les modèles : numéros hors 9000-9999)."""
    noeud = px.noeud()
    presentes = px.machines(noeud)
    supprimees = 0
    for nom, vmid in identifiants(plan, site).items():
        if vmid in presentes:
            afficher(f"  - {nom} ({vmid}) : arrêtée et supprimée")
            pxm._supprimer(px, noeud, vmid)
            supprimees += 1
    return supprimees
