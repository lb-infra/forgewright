"""Déploiement d'un lab ForgeWright dans Proxmox VE (tâche G du chantier Proxmox).

Même plan que sur VMware (forgewright.plan) ; seuls les moyens changent :
- zones : une étiquette VLAN par zone sur le pont vmbr1 (au lieu d'un segment LAN VMware par zone) ;
- pare-feu : clone du modèle OPNsense 9010, configuré par un fichier JSON déposé par l'agent invité
  (les mêmes valeurs que guestinfo sous VMware) ;
- Debian : clone du modèle 9001, adresse, passerelle et DNS donnés par cloud-init ;
- Windows : clone des modèles 9020 à 9022, nom, mot de passe et adresse dans C:\\ForgeWright\\config.json déposé par
  l'agent invité (les mêmes valeurs que guestinfo sous VMware) ;
- rôles (AD, DNS, DHCP, GLPI...) : les mêmes scripts que sur VMware, lancés par l'agent invité ;
- vérification : commandes lancées dans les VM par l'agent invité, sans réseau d'administration.
"""

from __future__ import annotations

import json
import time

from forgewright import proxmox as pxm
from forgewright import proxmox_opnsense as po
from forgewright import proxmox_windows as pw
from forgewright.lab import adresse_mac, guestinfo_vm
from forgewright.modeles import CATALOGUE
from forgewright.plan import Plan, VMPlanifiee
from forgewright import horloge

MODELES = {"opnsense": po.ID_MODELE_OPNSENSE, "debian13": pxm.ID_MODELE_DEBIAN, **pw.MODELES_WINDOWS}
TAILLE_PAR_AGENT = 40 * 1024  # au-delà, la VM télécharge le fichier depuis le PC (empreinte vérifiée)
POWERSHELL = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
DOSSIER_WINDOWS = "C:\\ForgeWright"
LANCEUR_ROLES = pw.SCRIPTS / "executer-role.ps1"


def est_windows(vm: VMPlanifiee) -> bool:
    return vm.modele in CATALOGUE and CATALOGUE[vm.modele].systeme == "windows"


class ExecutantProxmox:
    """Mêmes méthodes que roles.Executant (VMware Tools), par l'agent invité QEMU. Linux : les commandes
    tournent en root, le « sudo » des scripts de rôle est sans effet. Windows : les rôles passent par le
    lanceur executer-role.ps1 : sous le compte du domaine demandé (tâche planifiée temporaire), en SYSTEM pour
    un compte local."""

    def __init__(self, px: pxm.Proxmox, noeud: str, vmid: int, nom: str, journaux, ip_pc: str, afficher=print,
                 windows: bool = False, utilisateur: str = "", mot_de_passe: str = ""):
        self.px, self.noeud, self.vmid, self.nom = px, noeud, vmid, nom
        self.journaux, self.ip_pc, self.afficher = journaux, ip_pc, afficher
        self.windows, self.utilisateur, self.mot_de_passe = windows, utilisateur, mot_de_passe
        self.linux = not windows

    def _ecrire(self, cible: str, donnees: bytes) -> None:
        pxm.ecrire_fichier(self.px, self.noeud, self.vmid, cible, donnees)

    def deposer(self, source, cible: str) -> None:
        import hashlib

        from forgewright import constructeur
        from forgewright.roles import ErreurRole

        donnees = source.read_bytes()
        if len(donnees) <= TAILLE_PAR_AGENT:
            self._ecrire(cible, donnees)
            return
        # Gros fichier (archive GLPI, Nextcloud) : servi par le PC le temps du transfert, vérifié à l'arrivée.
        serveur = constructeur.demarrer_serveur(self.ip_pc, {"/fichier": donnees})
        try:
            url = f"http://{self.ip_pc}:{serveur.server_port}/fichier"
            if self.windows:
                commande = [POWERSHELL, "-NoProfile", "-Command",
                            f"curl.exe -fsS -o '{cible}' '{url}'; if ($LASTEXITCODE) {{ exit 1 }}; "
                            f"(Get-FileHash -Algorithm SHA256 '{cible}').Hash.ToLower()"]
            else:
                commande = ["sh", "-c", f"(curl -fsS -o '{cible}' '{url}' || wget -q -O '{cible}' '{url}') "
                                        f"&& sha256sum '{cible}'"]
            code, sortie, erreurs = pxm.executer(self.px, self.noeud, self.vmid, commande, delai=1800)
        finally:
            serveur.shutdown()
        if code != 0:
            raise ErreurRole(f"Copie de {source.name} dans {self.nom} impossible ({erreurs.strip()[-200:]})")
        if sortie.split()[:1] != [hashlib.sha256(donnees).hexdigest()]:
            raise ErreurRole(f"Copie de {source.name} dans {self.nom} : empreinte différente à l'arrivée.")

    def commande(self, programme: str, *arguments: str, delai: int = 120) -> bool:
        try:
            code, _, _ = pxm.executer(self.px, self.noeud, self.vmid, [programme, *arguments], delai=delai)
        except pxm.ErreurProxmox:
            return False
        return code == 0

    def script_linux(self, nom: str, delai: int = 3600) -> None:
        from forgewright.roles import DOSSIER_ROLES, ErreurRole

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

    def script(self, nom: str, *arguments: str, delai: int = 1800, redemarre: bool = False) -> None:
        """Rôle Windows : script et paramètres déposés par l'agent, lancés par executer-role.ps1 (tâche planifiée
        sous le compte du domaine demandé, SYSTEM pour un compte local). redemarre : le script programme un
        redémarrage, son journal sera récupéré après (recuperer_journal)."""
        import json

        from forgewright.roles import DOSSIER_ROLES, ErreurRole

        if len(arguments) % 2 or not all(a.startswith("-") for a in arguments[0::2]):
            raise ErreurRole(f"Rôle {nom} : paramètres attendus par paires « -Nom valeur ».")
        compte = self.utilisateur if "\\" in self.utilisateur else ""  # compte local : SYSTEM (voir le lanceur)
        donnees = {"parametres": {a[1:]: v for a, v in zip(arguments[0::2], arguments[1::2])},
                   "compte": compte, "mdp_compte": self.mot_de_passe if compte else ""}
        self._ecrire(f"{DOSSIER_WINDOWS}\\executer-role.ps1", LANCEUR_ROLES.read_bytes())
        self._ecrire(f"{DOSSIER_WINDOWS}\\role-{nom}.ps1", (DOSSIER_ROLES / f"{nom}.ps1").read_bytes())
        self._ecrire(f"{DOSSIER_WINDOWS}\\role-{nom}.json", json.dumps(donnees).encode("utf-8"))
        try:
            code, sortie, erreurs = pxm.executer(self.px, self.noeud, self.vmid, [
                POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                f"{DOSSIER_WINDOWS}\\executer-role.ps1", "-Nom", nom], delai=delai)
        except pxm.ErreurProxmox as exc:
            if redemarre:
                # Le rôle programme un redémarrage : l'agent peut disparaître avant la fin de la commande.
                # Le contrôle qui suit (attendre) dira si le rôle a réussi.
                self.afficher(f"      (agent invité interrompu, redémarrage probable : {str(exc)[:120]})")
                return
            code, sortie, erreurs = -1, "", f"ERREUR agent invité : {exc}"
        reussi = code == 0
        if reussi and redemarre:
            return
        lignes = self.recuperer_journal(nom)
        if not reussi:
            # Sans journal du rôle, ce que le lanceur a vu (sa sortie, son propre journal) dit où ça a bloqué.
            lanceur = self._lire(f"{DOSSIER_WINDOWS}\\lanceur-{nom}.log")
            indices = [l.strip() for l in (lanceur + "\n" + sortie + "\n" + erreurs).splitlines() if l.strip()]
            detail = next((l for l in lignes if l.startswith("ERREUR")), None) or \
                next((l for l in reversed(indices) if "ERREUR" in l), None) or \
                (indices[-1] if indices else "aucun journal")
            raise ErreurRole(f"Rôle {nom} en échec sur {self.nom} (code {code}) : {detail[-300:]} "
                             f"({self.journaux / f'role-{nom}.log'})")

    def _lire(self, chemin: str) -> str:
        try:
            return pxm.lire_fichier(self.px, self.noeud, self.vmid, chemin).lstrip("\ufeff")
        except pxm.ErreurProxmox:
            return ""

    def recuperer_journal(self, nom: str) -> list[str]:
        try:
            texte = pxm.lire_fichier(self.px, self.noeud, self.vmid, f"{DOSSIER_WINDOWS}\\role-{nom}.log")
        except pxm.ErreurProxmox:
            return []
        texte = texte.lstrip("\ufeff")
        journal = self.journaux / f"role-{nom}.log"
        journal.parent.mkdir(parents=True, exist_ok=True)
        journal.write_text(texte, encoding="utf-8")
        lignes = [l for l in texte.splitlines() if l.startswith(("==>", "ERREUR", "Déjà"))]
        for ligne in lignes:
            self.afficher(f"      {ligne}")
        return lignes

    def attendre(self, controle: tuple[str, ...] = (), delai: int = 1200) -> None:
        """Attend la machine (après un redémarrage qu'elle a programmé) et que le contrôle réussisse."""
        from forgewright.roles import ErreurRole

        time.sleep(60 if self.windows else 30)
        limite = horloge.secondes() + delai
        pxm.attendre_agent(self.px, self.noeud, self.vmid, delai=delai)
        while controle and not self.commande(*controle, delai=60):
            if horloge.secondes() > limite:
                raise ErreurRole(f"{self.nom} : contrôle en échec {delai // 60} min après le redémarrage.")
            time.sleep(15)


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
    """Les valeurs guestinfo du pare-feu, sans le préfixe « forgewright. », plus la génération."""
    valeurs = {cle.removeprefix("forgewright."): valeur for cle, valeur in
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
               # onboot 0 (sobriété) : les VM d'un lab ne se rallument pas seules au démarrage de l'hôte ;
               # on les lance quand le TP commence (forgewright proxmox demarrer).
               {"memory": vm.memoire, "cores": vm.processeurs, "onboot": 0, **reglages})


def _demarrer(px, noeud, vmid: int, memoire: int = 0) -> None:
    """Démarre la VM si besoin, après avoir vérifié que l'hôte a la mémoire libre : sans cela, Linux tue la plus
    grosse VM quand la mémoire manque (constaté : poste Windows 11 arrêté net en pleine jonction au domaine)."""
    if px.requete("GET", f"/nodes/{noeud}/qemu/{vmid}/status/current").get("status") != "running":
        if memoire:
            pw.verifier_memoire(px, noeud, memoire)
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
    debut = horloge.secondes()
    pare_feu = next(vm for vm in plan.vms if vm.modele == "opnsense")
    vmid_fw = ids[pare_feu.nom]
    deja = vmid_fw in px.machines(noeud)
    _cloner(px, noeud, MODELES["opnsense"], vmid_fw, f"{plan.lab}-{pare_feu.nom}".lower(), pare_feu,
            cartes_proxmox(pare_feu, plan.lab, vlans), afficher)
    _demarrer(px, noeud, vmid_fw, pare_feu.memoire)
    pxm.attendre_agent(px, noeud, vmid_fw, delai=600)
    if not deja:
        afficher(f"  {pare_feu.nom} : configuration (zones, règles, flux) déposée par l'agent invité, redémarrage")
        pxm.ecrire_fichier(px, noeud, vmid_fw, "/conf/forgewright/config.json",
                           json.dumps(config_pare_feu(pare_feu, mot_de_passe, plan)).encode("utf-8"))
        code, sortie, erreurs = pxm.executer(px, noeud, vmid_fw, ["/usr/local/bin/python3",
                                                                    "/usr/local/sbin/forgewright-premier-demarrage.py"])
        if code != 0:
            raise pxm.ErreurProxmox(f"{pare_feu.nom} : configuration refusée ({(erreurs or sortie).strip()[-400:]})")
        etat = pxm.lire_fichier(px, noeud, vmid_fw, "/var/db/forgewright/etat").strip()
        if etat != "pret":
            raise pxm.ErreurProxmox(f"{pare_feu.nom} : configuration en échec ({etat})")
        px.attendre_tache(noeud, px.requete("POST", f"/nodes/{noeud}/qemu/{vmid_fw}/status/reboot"))
        time.sleep(20)
        pxm.attendre_agent(px, noeud, vmid_fw, delai=600)

    nouvelles_windows = []
    for vm in plan.vms:
        if vm is pare_feu:
            continue
        if est_windows(vm):
            # Pas de cloud-init sous Windows : la configuration est déposée par l'agent au premier démarrage.
            if ids[vm.nom] not in px.machines(noeud):
                nouvelles_windows.append(vm)
            _cloner(px, noeud, MODELES[vm.modele], ids[vm.nom], f"{plan.lab}-{vm.nom}".lower(), vm,
                    cartes_proxmox(vm, plan.lab, vlans), afficher)
        else:
            carte = vm.cartes[0]
            ipconfig = f"ip={carte.adresse}" + (f",gw={vm.passerelle}" if vm.passerelle else "")
            _cloner(px, noeud, MODELES[vm.modele], ids[vm.nom], f"{plan.lab}-{vm.nom}".lower(), vm, {
                **cartes_proxmox(vm, plan.lab, vlans), "ipconfig0": ipconfig,
                "nameserver": vm.dns or vm.passerelle, "searchdomain": plan.domaine,
                "ciuser": "forgewright", "cipassword": mot_de_passe}, afficher)
        _demarrer(px, noeud, ids[vm.nom], vm.memoire)
    for vm in nouvelles_windows:
        configurer_windows(px, noeud, ids[vm.nom], vm, mot_de_passe, afficher)
    for vm in plan.vms:
        if vm is not pare_feu:
            pxm.attendre_agent(px, noeud, ids[vm.nom], delai=1200)
    afficher(f"Lab {plan.lab} prêt dans Proxmox en {(horloge.secondes() - debut) / 60:.0f} min.")
    return ids


def config_windows(vm: VMPlanifiee, mot_de_passe: str) -> dict[str, str]:
    """Les valeurs guestinfo d'une machine Windows (nom, adresse, passerelle, DNS, mot de passe), sans le
    préfixe « forgewright. » : le script de premier démarrage les lit dans config.json sous Proxmox."""
    return {cle.removeprefix("forgewright."): valeur for cle, valeur in guestinfo_vm(vm, mot_de_passe).items()}


def configurer_windows(px: pxm.Proxmox, noeud: str, vmid: int, vm: VMPlanifiee, mot_de_passe: str,
                       afficher=print, delai: int = 2400) -> None:
    """Premier démarrage d'un clone Windows : dépose sa configuration et attend qu'il signale « pret »
    (personnalisation de Windows, nom, adresse, puis redémarrage du renommage)."""
    afficher(f"  {vm.nom} : personnalisation de Windows, configuration déposée par l'agent invité (5 à 15 min)")
    pxm.attendre_agent(px, noeud, vmid, delai=delai)
    pxm.ecrire_fichier(px, noeud, vmid, f"{DOSSIER_WINDOWS}\\config.json",
                       json.dumps(config_windows(vm, mot_de_passe)).encode("utf-8"))
    limite = horloge.secondes() + delai
    while True:
        try:
            etat = pxm.lire_fichier(px, noeud, vmid, f"{DOSSIER_WINDOWS}\\etat").lstrip("\ufeff").strip()
        except pxm.ErreurProxmox:  # fichier pas encore écrit, ou VM en train de redémarrer
            etat = ""
        if etat == "pret":
            return
        if etat:
            raise pxm.ErreurProxmox(f"{vm.nom} : premier démarrage en échec ({etat}).")
        if horloge.secondes() > limite:
            raise pxm.ErreurProxmox(f"{vm.nom} : premier démarrage non terminé après {delai // 60} min.")
        time.sleep(15)


CONTROLES_SERVICES = {
    "glpi": ("GLPI répond (HTTP)", "curl -fsS -o /dev/null http://localhost/"),
    "nextcloud": ("Nextcloud répond (status.php)", "curl -fsS http://localhost/status.php | grep -q installed..true"),
    "mariadb": ("MariaDB répond", "mariadb-admin ping >/dev/null"),
    "reverse-proxy": ("reverse proxy HTTPS", "curl -sk -o /dev/null https://localhost/"),
}


# Rôles Windows : contrôle PowerShell lancé dans la machine (SYSTEM) ; {domaine} et {nom} remplacés par
# remplir() et non par str.format, qui prendrait les accolades de PowerShell pour des champs.
CONTROLES_ROLES = {
    "ad-foret": ("domaine AD {domaine} répond", "Get-ADDomain -ErrorAction Stop | Out-Null"),
    "dns": ("DNS résout {nom}.{domaine}",
            "Resolve-DnsName {nom}.{domaine} -Server 127.0.0.1 -DnsOnly -ErrorAction Stop | Out-Null"),
    "dhcp": ("DHCP : étendue(s) active(s)",
             "if (-not (Get-DhcpServerv4Scope -ErrorAction Stop | Where-Object State -eq Active)) { exit 1 }"),
}
JONCTION = {"linux": "realm list --name-only | grep -qix {domaine}",
            "windows": "if (-not (Get-CimInstance Win32_ComputerSystem).PartOfDomain) { exit 1 }"}


def remplir(modele: str, domaine: str, nom: str = "") -> str:
    return modele.replace("{domaine}", domaine).replace("{nom}", nom)


def commande_vm(vm: VMPlanifiee, script: str) -> list[str]:
    if est_windows(vm):
        return [POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script]
    return ["bash", "-c", script]


def verifier_services(px: pxm.Proxmox, plan: Plan, ids: dict[str, int], afficher=print) -> list[dict]:
    """Services (GLPI, MariaDB...), rôles Windows (AD, DNS, DHCP) et jonctions au domaine, contrôlés dans
    chaque machine par l'agent invité."""
    noeud = px.noeud()
    resultats = []

    def controler(vm, libelle, script):
        code, _, _ = pxm.executer(px, noeud, ids[vm.nom], commande_vm(vm, script), delai=120)
        resultats.append({"source": vm.nom, "test": libelle, "attendu": True, "obtenu": code == 0})
        afficher(f"  [{'ok' if code == 0 else 'ÉCART':^5}] {vm.nom:<12} {libelle:<34} {'oui' if code == 0 else 'non'}")

    for vm in plan.vms:
        for service in vm.services:
            if service in CONTROLES_SERVICES:
                controler(vm, *CONTROLES_SERVICES[service])
        if est_windows(vm):
            for role in vm.roles:
                if role in CONTROLES_ROLES:
                    libelle, script = CONTROLES_ROLES[role]
                    controler(vm, remplir(libelle, plan.domaine, vm.nom), remplir(script, plan.domaine, vm.nom))
        if vm.domaine:
            script = remplir(JONCTION["windows" if est_windows(vm) else "linux"], plan.domaine)
            controler(vm, f"membre du domaine {plan.domaine}", script)
    return resultats


def verifier(px: pxm.Proxmox, plan: Plan, ids: dict[str, int], afficher=print) -> list[dict]:
    """Depuis chaque machine à adresse fixe (Debian ou Windows) : passerelle, Internet (à travers le pare-feu), et les autres zones,
    qui doivent être bloquées sauf flux de service ouverts par le plan."""
    noeud = px.noeud()
    autorises = {(source, destination) for source, destination, *_ in plan.flux}
    machines = [vm for vm in plan.vms if vm.modele != "opnsense" and vm.cartes[0].adresse != "dhcp"]
    resultats = []

    def tester(vm, libelle, adresse, attendu, port=22):
        # ping, ou à défaut une connexion TCP (l'image cloud n'a pas toujours ping ; le pare-feu de Windows
        # refuse le ping entrant, mais le port SSH des modèles ForgeWright est ouvert)
        if est_windows(vm):
            script = (f"if (Test-Connection -Count 2 -Quiet {adresse}) {{ exit 0 }}; "
                      f"$c = New-Object Net.Sockets.TcpClient; "
                      f"try {{ if ($c.ConnectAsync('{adresse}', {port}).Wait(4000)) {{ exit 0 }} }} catch {{}}; exit 1")
        else:
            script = (f"ping -c 2 -W 2 {adresse} >/dev/null 2>&1 || "
                      f"timeout 4 bash -c 'echo > /dev/tcp/{adresse}/{port}' 2>/dev/null")
        code, _, _ = pxm.executer(px, noeud, ids[vm.nom], commande_vm(vm, script), delai=60)
        obtenu = code == 0
        resultats.append({"source": vm.nom, "test": libelle, "attendu": attendu, "obtenu": obtenu})
        etat = "ok" if obtenu == attendu else "ÉCART"
        afficher(f"  [{etat:^5}] {vm.nom:<12} {libelle:<34} {'passe' if obtenu else 'bloqué'} "
                 f"(attendu : {'passe' if attendu else 'bloqué'})")

    for vm in machines:
        tester(vm, f"passerelle {vm.passerelle}", vm.passerelle, True, port=53)
        tester(vm, "Internet (1.1.1.1)", "1.1.1.1", True, port=53)
        for autre in machines:
            if autre is vm or autre.cartes[0].zone == vm.cartes[0].zone:
                continue
            adresse = autre.cartes[0].adresse.split("/")[0]
            tester(vm, f"{autre.nom} ({autre.cartes[0].zone}, {adresse})", adresse,
                   (vm.nom, autre.nom) in autorises)
    return resultats


def _ordre(plan: Plan) -> list[VMPlanifiee]:
    """Ordre de démarrage : pare-feu, annuaire, serveurs, postes (l'inverse pour l'arrêt)."""
    def rang(vm: VMPlanifiee) -> int:
        if vm.modele == "opnsense":
            return 0
        if "ad-foret" in vm.roles:
            return 1
        return 3 if vm.modele == "win11" else 2
    return sorted(plan.vms, key=rang)


def arreter(px: pxm.Proxmox, plan: Plan, site: int, afficher=print, delai: int = 180) -> int:
    """Arrêt propre des VM du lab (signal ACPI ou agent invité), forcé après le délai. Renvoie le nombre arrêté."""
    noeud = px.noeud()
    ids = identifiants(plan, site)
    presentes = px.machines(noeud)
    nombre = 0
    for vm in reversed(_ordre(plan)):
        vmid = ids[vm.nom]
        if presentes.get(vmid, {}).get("status") != "running":
            continue
        px.attendre_tache(noeud, px.requete("POST", f"/nodes/{noeud}/qemu/{vmid}/status/shutdown",
                                            {"timeout": delai, "forceStop": 1}), delai=delai + 60)
        afficher(f"  {vm.nom} ({vmid}) : arrêtée")
        nombre += 1
    return nombre


def demarrer(px: pxm.Proxmox, plan: Plan, site: int, afficher=print) -> int:
    """Rallume les VM du lab dans l'ordre, après vérification de la mémoire libre de l'hôte pour chacune."""
    noeud = px.noeud()
    ids = identifiants(plan, site)
    presentes = px.machines(noeud)
    nombre = 0
    for vm in _ordre(plan):
        vmid = ids[vm.nom]
        if vmid not in presentes or presentes[vmid].get("status") == "running":
            continue
        _demarrer(px, noeud, vmid, vm.memoire)
        afficher(f"  {vm.nom} ({vmid}) : démarrée")
        nombre += 1
    return nombre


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
