"""Labs sous VirtualBox (étape 3) : clones liés des modèles VirtualBox, un réseau interne par zone.

Même fichier de topologie et même plan que sous VMware. Chaque zone devient un réseau interne VirtualBox
(« intnet », isolé de l'hôte et des autres zones) nommé forgewright-<lab>-<zone> ; chaque machine est un clone
lié de la dernière version de son modèle, configurée au premier démarrage par les propriétés invitées
/ForgeWright/* (nom, adresse, passerelle, DNS, mot de passe), lues dans la VM par les Guest Additions.

Le pare-feu OPNsense relie les zones et les mène à Internet par sa carte NAT (WAN) ; tant que son modèle VirtualBox
n'est pas construit, il est laissé de côté (zones isolées, sans Internet). Rôles et services : mêmes scripts que
sous VMware, lancés dans les machines par VBoxManage guestcontrol (ExecutantVirtualBox). Pas encore pris en charge :
Windows 11 et le service imbriqué Proxmox, refusés avant toute création.
"""

from __future__ import annotations

from forgewright.reglages import vm_visibles

import json
import os
import re
import shutil
import time
from datetime import datetime
from logging import Logger
from pathlib import Path

from forgewright import horloge
from forgewright.config import Parametres
from forgewright.constructeur_virtualbox import (MODELES_PRIS_EN_CHARGE, dossier_modeles, version_courante,
                                                 verifier_vmware_arrete)
from forgewright.lab import DELAI_PRET, ErreurLab, adresse_mac, guestinfo_vm, mot_de_passe_lab
from forgewright.plan import Plan, VMPlanifiee
from forgewright.virtualbox import ErreurVirtualBox, VirtualBox, occupee

CARTE_RESEAU = {"windows": "82540EM", "linux": "virtio", "opnsense": "virtio"}
CIBLE_INTERNET = "1.1.1.1"
DELAI_ARRET = 180


def racine_labs(params: Parametres) -> Path:
    return dossier_modeles(params).parent / "labs"


def dossier_lab(params: Parametres, lab: str) -> Path:
    return racine_labs(params) / lab


def lire_etat(params: Parametres, lab: str) -> dict:
    chemin = dossier_lab(params, lab) / "etat.json"
    if not chemin.exists():
        return {"lab": lab, "hyperviseur": "virtualbox", "machines": {}}
    return json.loads(chemin.read_text(encoding="utf-8"))


def ecrire_etat(params: Parametres, etat: dict) -> None:
    chemin = dossier_lab(params, etat["lab"]) / "etat.json"
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_text(json.dumps(etat, indent=2, ensure_ascii=False), encoding="utf-8")


def labs_deployes(params: Parametres) -> list[str]:
    racine = racine_labs(params)
    return sorted(p.name for p in racine.iterdir() if (p / "etat.json").exists()) if racine.is_dir() else []


def nom_vm(lab: str, machine: str) -> str:
    """<lab>-<machine> ; VM seule : son nom, sans répétition (srv-web ou tp-glpi-srv-web -> tp-glpi-SRV-WEB)."""
    if lab == machine.lower():
        return machine
    return f"{lab.removesuffix('-' + machine.lower())}-{machine}"


def effacer_reste(params: Parametres, vbox: VirtualBox, lab: str, nom: str) -> None:
    """Reste d'une création interrompue : effacé, mais seulement s'il est dans le dossier de cette infra. Une VM
    de l'utilisateur qui porte le même nom n'est jamais touchée."""
    if nom not in vbox.vms():
        return
    fichier = vbox.machine(nom).get("CfgFile", "")
    if not fichier or not Path(fichier).resolve().is_relative_to(dossier_lab(params, lab).resolve()):
        raise ErreurLab(f"une VM {nom} existe déjà dans VirtualBox et n'a pas été créée par ForgeWright : choisis un "
                        "autre nom (rien n'a été modifié)")
    vbox.supprimer(nom)


def mac_virtualbox(lab: str, machine: str, numero: int) -> str:
    """Même MAC fixe que sous VMware, au format de VBoxManage (12 chiffres hexadécimaux, sans séparateur)."""
    return adresse_mac(lab, machine, numero).replace(":", "").upper()


def systeme(modele: str) -> str:
    return {"debian13": "linux", "opnsense": "opnsense"}.get(modele, "windows")


PORTS_HTTPS = (443, 8443, 9443, 10443, 11443)
PORTS_HTTP = (80, 8080, 9080, 10080, 11080)


def port_libre(candidats: tuple[int, ...], pris: set[int]) -> int:
    """Premier port de candidats libre sur 127.0.0.1 (et pas déjà réservé par un autre lab VirtualBox)."""
    import socket
    for port in candidats:
        if port in pris:
            continue
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as essai:
            if os.name != "nt":   # sous Linux, un port tout juste refermé resterait « pris » une minute
                essai.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                essai.bind(("127.0.0.1", port))
            except OSError:
                continue
        return port
    raise ErreurLab(f"Aucun port libre sur ce PC parmi {', '.join(map(str, candidats))} pour publier le lab.")


def ports_publication(params: Parametres, lab: str) -> dict[str, int]:
    """Ports du PC (127.0.0.1) redirigés vers le WAN du pare-feu pour les services publiés par le reverse proxy :
    443 et 80 si libres, sinon les suivants. Réservés une fois pour toutes dans l'état du lab."""
    etat = lire_etat(params, lab)
    if etat.get("acces"):
        return etat["acces"]
    pris = {port for autre in labs_deployes(params) if autre != lab
            for port in lire_etat(params, autre).get("acces", {}).values()}
    return {"https": port_libre(PORTS_HTTPS, pris), "http": port_libre(PORTS_HTTP, pris)}


def options_publication(ports: dict[str, int]) -> list[str]:
    """Redirections de la carte NAT (WAN) du pare-feu : le PC joint le reverse proxy par la publication
    80/443 déjà faite sur le WAN d'OPNsense."""
    return ["--natpf1", f"https,tcp,127.0.0.1,{ports['https']},,443",
            "--natpf1", f"http,tcp,127.0.0.1,{ports['http']},,80"]


def interface_pont(vbox: VirtualBox) -> str:
    """Carte réseau du PC utilisée pour le bridge : celle qui mène à Internet, sinon la première active."""
    import socket

    cartes, courante = [], {}
    for ligne in vbox.vbox("list", "bridgedifs").splitlines() + ["Name: "]:
        cle, _, valeur = ligne.partition(":")
        if cle.strip() == "Name":
            if courante.get("Name"):
                cartes.append(courante)
            courante = {}
        courante[cle.strip()] = valeur.strip()
    actives = [c for c in cartes if c.get("Status", "").lower() == "up"
               and not c.get("IPAddress", "").startswith(("0.", "169.254."))]
    try:   # adresse du PC vers Internet : aucune donnée n'est envoyée (UDP non émis)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as essai:
            essai.connect(("1.1.1.1", 53))
            principale = essai.getsockname()[0]
    except OSError:
        principale = ""
    choisie = next((c for c in actives if c.get("IPAddress") == principale), actives[0] if actives else None)
    if choisie is None:
        raise ErreurLab("Bridge impossible : aucune carte réseau active sur ce PC. Choisir le réseau NAT.")
    return choisie["Name"]


def ports_web(params: Parametres, prefere: int = 0) -> int:
    """Port du PC (127.0.0.1) libre pour ouvrir le site d'une machine en NAT, que le PC ne joint pas directement."""
    pris = {port for autre in labs_deployes(params) for port in lire_etat(params, autre).get("acces", {}).values()}
    pris |= {m["port_web"] for autre in labs_deployes(params)
             for m in lire_etat(params, autre)["machines"].values() if m.get("port_web")}
    pris |= {(lire_etat(params, autre).get("passage") or {}).get("port") for autre in labs_deployes(params)} - {prefere, None, 0}
    return port_libre(((prefere,) if prefere else ()) + PORTS_HTTP[1:] + tuple(range(8081, 8100)), pris)


def options_vm(vm: VMPlanifiee, lab: str, pont: str = "") -> list[str]:
    """Mémoire, processeurs et une carte par réseau du plan (réseau interne de la zone, NAT ou bridge sur la carte
    « pont » du PC)."""
    # Pas de --groups : VirtualBox déplacerait le dossier de la VM dans un sous-dossier par groupe
    # (labs/<lab>/ForgeWright/<lab>/...). Les VM restent rangées dans labs/<lab>/<lab>-<machine>.
    options = ["--memory", str(vm.memoire), "--cpus", str(vm.processeurs)]
    for numero, carte in enumerate(vm.cartes, start=1):
        options += [f"--nic-type{numero}", CARTE_RESEAU[systeme(vm.modele)],
                    f"--macaddress{numero}", mac_virtualbox(lab, vm.nom, numero - 1)]
        if carte.reseau == "nat":
            options += [f"--nic{numero}", "nat"]
        elif carte.reseau == "pont":
            options += [f"--nic{numero}", "bridged", f"--bridgeadapter{numero}", pont]
        else:
            options += [f"--nic{numero}", "intnet", f"--intnet{numero}", carte.reseau]  # forgewright-<lab>-<zone>
    return options


def creer_vm_libre(params: Parametres, vbox: VirtualBox, plan: Plan, vm: VMPlanifiee, nom: str) -> None:
    """Machine vide branchée sur sa zone, disque neuf et ISO de l'utilisateur monté (installation à la main)."""
    iso = Path(vm.iso)
    if not iso.is_file():
        raise ErreurLab(f"{vm.nom} : ISO introuvable ({iso})")
    effacer_reste(params, vbox, plan.lab, nom)
    dossier = vbox.creer_vm(nom, "Other_64", dossier_lab(params, plan.lab))
    vbox.ranger(nom, f"/ForgeWright-{plan.lab}", dossier_lab(params, plan.lab))
    dossier = Path(vbox.machine(nom).get("CfgFile", str(dossier / f"{nom}.vbox"))).parent
    pont = interface_pont(vbox) if any(c.reseau == "pont" for c in vm.cartes) else ""
    vbox.regler(nom, *options_vm(vm, plan.lab, pont), "--firmware", "bios", "--ioapic", "on")
    vbox.ajouter_controleur(nom, "SATA")
    disque = dossier / f"{nom}.vdi"
    vbox.creer_disque(disque, (vm.disque or 40) * 1024)
    vbox.attacher_disque(nom, disque, port=0)
    vbox.attacher_dvd(nom, iso, port=1)


def proprietes(vm: VMPlanifiee, mot_de_passe: str, plan: Plan) -> dict[str, str]:
    """Les mêmes valeurs que les variables guestinfo de VMware, en propriétés invitées /ForgeWright/<clé>."""
    return {cle.removeprefix("forgewright."): valeur
            for cle, valeur in guestinfo_vm(vm, mot_de_passe, plan.lab, plan.domaine, plan.relais, plan).items()}


def machines(plan: Plan, pare_feu: bool = True) -> list[VMPlanifiee]:
    """Machines déployées sous VirtualBox : le pare-feu seulement si son modèle VirtualBox est construit."""
    return [vm for vm in plan.vms if pare_feu or vm.modele != "opnsense"]


def refus(plan: Plan) -> list[str]:
    """Ce que VirtualBox ne sait pas encore déployer : refusé avant de créer quoi que ce soit."""
    messages = []
    for vm in machines(plan, pare_feu=False):
        if vm.modele == "libre":
            continue
        if vm.modele not in MODELES_PRIS_EN_CHARGE:
            messages.append(f"{vm.nom} : modèle {vm.modele} pas encore pris en charge sous VirtualBox")
        elif "proxmox" in vm.services:
            messages.append(f"{vm.nom} : service Proxmox (hyperviseur imbriqué) pas encore pris en charge sous VirtualBox")
    return messages


class ExecutantVirtualBox:
    """Mêmes méthodes que roles.Executant (VMware Tools), par VBoxManage guestcontrol des Guest Additions :
    copie de fichiers et commandes lancées sous le compte demandé (« DOMAINE\\compte » pour un compte du domaine)."""

    def __init__(self, vbox: VirtualBox, vm: str, utilisateur: str, mot_de_passe: str, journaux: Path,
                 afficher=print, linux: bool = False):
        self.vbox, self.vm, self.utilisateur, self.mot_de_passe = vbox, vm, utilisateur, mot_de_passe
        self.journaux, self.afficher, self.linux = journaux, afficher, linux

    def deposer(self, source: Path, cible: str) -> None:
        from forgewright.roles import ErreurRole
        try:
            self.vbox.copier_vers(self.vm, self.utilisateur, self.mot_de_passe, source, cible)
        except ErreurVirtualBox as exc:
            raise ErreurRole(f"Copie de {source.name} dans {self.vm} impossible ({exc})") from None

    def commande(self, programme: str, *arguments: str, delai: int = 120) -> bool:
        try:
            code, _ = self.vbox.executer(self.vm, self.utilisateur, self.mot_de_passe, programme, *arguments,
                                         delai=delai)
        except ErreurVirtualBox:
            return False
        return code == 0

    def _journal(self, source: str, nom: str, prefixes: tuple[str, ...]) -> tuple[list[str], Path]:
        journal = self.journaux / f"role-{nom}.log"
        lignes: list[str] = []
        if self.vbox.copier_depuis(self.vm, self.utilisateur, self.mot_de_passe, source, journal):
            texte = journal.read_text(encoding="utf-8-sig", errors="replace")
            lignes = [l for l in texte.splitlines() if l.startswith(prefixes)]
            for ligne in lignes:
                self.afficher(f"      {ligne}")
        return lignes, journal

    def script_linux(self, nom: str, delai: int = 3600) -> None:
        from forgewright.roles import DOSSIER_ROLES, ErreurRole
        cible = f"/tmp/role-{nom}.sh"
        self.deposer(DOSSIER_ROLES / f"{nom}.sh", cible)
        # umask 022 : les commandes lancées par guestcontrol héritent d'un umask 077, et les fichiers créés
        # par le rôle (configuration de GLPI...) seraient illisibles pour les services (www-data).
        reussi = self.commande("/bin/sh", "-c", f"sudo sh -c 'umask 022; sh {cible}' > /tmp/role-{nom}.log 2>&1",
                               delai=delai)
        _, journal = self._journal(f"/tmp/role-{nom}.log", nom, ("==>", "Déjà"))
        if not reussi:
            fin = journal.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-1:] if journal.exists() else []
            raise ErreurRole(f"Rôle {nom} en échec : {fin[0] if fin else 'voir le journal'} ({journal})")

    def script(self, nom: str, *arguments: str, delai: int = 1800, redemarre: bool = False) -> None:
        from forgewright.roles import DOSSIER_INVITE, DOSSIER_ROLES, POWERSHELL, ErreurRole
        cible = f"{DOSSIER_INVITE}\\role-{nom}.ps1"
        self.deposer(DOSSIER_ROLES / f"{nom}.ps1", cible)
        reussi = self.commande(POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", cible,
                               *arguments, delai=delai)
        if redemarre:
            # Le script programme un redémarrage : la commande peut être coupée avant d'avoir rendu son code ;
            # le contrôle qui suit (attendre) dira si le rôle a réussi. Une erreur déjà écrite au journal
            # arrête tout de suite, sans attendre en vain le redémarrage.
            if not reussi:
                erreurs = [l for l in self.recuperer_journal(nom) if l.startswith("ERREUR")]
                if erreurs:
                    raise ErreurRole(f"Rôle {nom} en échec : {erreurs[0]} ({self.journaux / f'role-{nom}.log'})")
            return
        lignes = self.recuperer_journal(nom)
        if not reussi:
            detail = next((l for l in lignes if l.startswith("ERREUR")), "voir le journal")
            raise ErreurRole(f"Rôle {nom} en échec : {detail} ({self.journaux / f'role-{nom}.log'})")

    def recuperer_journal(self, nom: str) -> list[str]:
        from forgewright.roles import DOSSIER_INVITE
        return self._journal(f"{DOSSIER_INVITE}\\role-{nom}.log", nom, ("==>", "ERREUR", "Déjà"))[0]

    def attendre(self, controle: tuple[str, ...] = (), delai: int = 1200) -> None:
        """Attend la machine (après un redémarrage qu'elle a programmé) et qu'un contrôle réussisse."""
        from forgewright.roles import ErreurRole
        time.sleep(60 if not self.linux else 30)
        limite = horloge.secondes() + delai
        controle = controle or ((r"C:\Windows\System32\cmd.exe", "/c", "exit 0") if not self.linux else ("/bin/true",))
        while not self.commande(*controle, delai=60):
            if horloge.secondes() > limite:
                raise ErreurRole(f"{self.vm} ne répond pas après son redémarrage ({delai // 60} min).")
            time.sleep(15)


def deployer(params: Parametres, journal: Logger, plan: Plan, fichier: Path, maitre: str, examen: bool,
             vbox: VirtualBox | None = None, afficher=print) -> dict:
    messages = refus(plan)
    if messages:
        raise ErreurLab("Lab pas encore déployable sous VirtualBox :\n  - " + "\n  - ".join(messages))
    verifier_vmware_arrete()
    vbox = vbox or VirtualBox()
    etat = lire_etat(params, plan.lab)
    etat.update({"lab": plan.lab, "hyperviseur": "virtualbox", "fichier": str(fichier.resolve()),
                 "profil": plan.profil, "segments": plan.segments})
    mot_de_passe = mot_de_passe_lab(params, maitre, plan.lab, examen)
    existantes = set(vbox.vms())
    en_marche = set(vbox.en_marche())
    a_demarrer, rallumees = [], []
    pare_feu = version_courante(params, "opnsense") is not None
    if plan.pare_feu and not pare_feu:
        afficher("  ! modèle OPNsense VirtualBox pas encore construit (forgewright virtualbox modele opnsense) : "
                 "pare-feu laissé de côté, zones isolées les unes des autres, sans Internet")
    afficher("[étape 1/5] Création des machines (clones liés des modèles)")
    for vm in machines(plan, pare_feu):
        nom = etat["machines"].get(vm.nom, {}).get("vm") or nom_vm(plan.lab, vm.nom)
        if vm.nom in etat["machines"] and nom in existantes:
            if nom in en_marche:
                afficher(f"  = {vm.nom} : déjà déployée")
            else:
                vbox.demarrer(nom, visible=vm_visibles())
                afficher(f"  = {vm.nom} : déjà déployée, rallumée")
                rallumees.append(vm.nom)
            continue
        if vm.modele == "libre":
            creer_vm_libre(params, vbox, plan, vm, nom)
            etat["machines"][vm.nom] = {"vm": nom, "modele": vm.modele, "version": "", "systeme": "libre",
                                        "utilisateur": "", "adresse": vm.cartes[0].adresse, "segment": vm.cartes[0].reseau,
                                        "zone": vm.cartes[0].zone, "passerelle": vm.passerelle,
                                        "cree_le": datetime.now().isoformat(timespec="seconds"), "pret": True}
            ecrire_etat(params, etat)
            vbox.demarrer(nom, visible=True)   # l'installation se fait à l'écran : fenêtre toujours affichée
            afficher(f"  + {vm.nom} : machine libre créée, ISO monté : installez le système dans sa fenêtre")
            continue
        version = version_courante(params, vm.modele)
        if version is None:
            raise ErreurLab(f"Modèle VirtualBox {vm.modele} pas encore construit : "
                            f"forgewright virtualbox modele {vm.modele}")
        modele = version.name  # dossier de la version = nom de la VM modèle (forgewright-<modèle>-<version>)
        effacer_reste(params, vbox, plan.lab, nom)
        debut = horloge.secondes()
        vbox.assurer_instantane_base(modele)
        vbox.cloner(modele, nom, dossier_lab(params, plan.lab))
        vbox.ranger(nom, f"/ForgeWright-{plan.lab}", dossier_lab(params, plan.lab))   # dossier du lab dans VirtualBox
        options = options_vm(vm, plan.lab, interface_pont(vbox) if vm.cartes[0].reseau == "pont" else "")
        port_web = 0
        if vm.cartes[0].reseau == "nat" and set(vm.services) & {"glpi", "nextcloud"}:
            port_web = ports_web(params)
            options += ["--natpf1", f"web,tcp,127.0.0.1,{port_web},,80"]
            afficher(f"  ! {vm.nom} : site ouvert depuis ce PC sur http://127.0.0.1:{port_web}")
        if vm.modele == "opnsense" and plan.proxy:
            etat["acces"] = ports_publication(params, plan.lab)
            options += options_publication(etat["acces"])
            afficher(f"  ! publication web : https://<service>.{plan.domaine}"
                     f"{'' if etat['acces']['https'] == 443 else ':' + str(etat['acces']['https'])} depuis ce PC "
                     f"(forgewright virtualbox acces {fichier})")
        vbox.regler(nom, *options)
        vbox.definir_proprietes(nom, proprietes(vm, mot_de_passe, plan))
        etat["machines"][vm.nom] = {
            "vm": nom, "modele": vm.modele, "version": version.name, "systeme": systeme(vm.modele),
            "utilisateur": json.loads((version / "modele.json").read_text(encoding="utf-8")).get(
                "utilisateur", "forgewright" if systeme(vm.modele) == "linux" else "Administrateur"),
            "adresse": vm.cartes[0].adresse, "segment": vm.cartes[0].reseau, "zone": vm.cartes[0].zone,
            "passerelle": vm.passerelle,
            "cree_le": datetime.now().isoformat(timespec="seconds"), "pret": False}
        if port_web:
            etat["machines"][vm.nom]["port_web"] = port_web
        ecrire_etat(params, etat)
        journal.info("Lab VirtualBox %s : %s créée depuis %s", plan.lab, vm.nom, version.name)
        afficher(f"  + {vm.nom} : clone de {vm.modele} {version.name} ({horloge.secondes() - debut:.1f} s)")
        a_demarrer.append(vm.nom)

    afficher("[étape 2/5] Démarrage des machines")
    for machine in a_demarrer:
        vbox.demarrer(etat["machines"][machine]["vm"], visible=vm_visibles())
        afficher(f"  > {machine} : démarrée")
    afficher("[étape 3/5] Premier démarrage : nom, adresse et réseau de chaque machine")
    attendre_prets(vbox, etat, a_demarrer, afficher)
    attendre_reponse(vbox, etat, rallumees, mot_de_passe, afficher)   # un pare-feu tout juste rallumé ne laisse rien passer
    ecrire_etat(params, etat)

    afficher("[étape 4/5] Rôles et services (annuaire, DNS, DHCP, applications)")
    deployees = [vm for vm in machines(plan, pare_feu) if vm.modele != "opnsense"]
    if any(vm.roles or vm.domaine or vm.services or vm.paquets or vm.script for vm in deployees):
        from forgewright import roles
        from forgewright.lab import parametres_roles

        afficher("Rôles et services :")

        def fabrique(vm: VMPlanifiee, utilisateur: str) -> ExecutantVirtualBox:
            machine = etat["machines"][vm.nom]
            linux = machine.get("systeme") == "linux"
            return ExecutantVirtualBox(vbox, machine["vm"], "forgewright" if linux else utilisateur, mot_de_passe,
                                       dossier_lab(params, plan.lab) / vm.nom, afficher, linux=linux)

        reglages = parametres_roles(params, maitre, plan, etat, afficher)
        reglages["enregistrer"] = lambda: ecrire_etat(params, etat)  # état du lab VirtualBox, pas VMware
        try:
            roles.appliquer(plan, etat, mot_de_passe, dossier_lab(params, plan.lab), journal, fabrique=fabrique,
                            **reglages)
        except roles.ErreurRole as exc:
            raise ErreurLab(f"{exc} Relancer « forgewright virtualbox deployer » reprend là où ça s'est arrêté.") from None
    from forgewright.modifications import resume_plan
    etat["plan"] = resume_plan(plan)
    ecrire_etat(params, etat)
    return etat


DELAIS_FIGEE = (180, 300)   # sans signe de vie, une VM Linux est redémarrée après 3 min, puis après 5 min (une fois chacun)


class Veille:
    """Linux se fige parfois au tout début de son démarrage sous VirtualBox 7.2 (constaté : écran arrêté à la 15e seconde,
    disque jamais écrit). L'attendre ne sert à rien : extinction complète puis nouveau démarrage, deux fois au plus."""

    def __init__(self, vbox: VirtualBox, etat: dict, noms, afficher=print):
        self.vbox, self.afficher = vbox, afficher
        self.suivies = {n: [etat["machines"][n]["vm"], horloge.secondes(), 0] for n in noms
                        if etat["machines"][n].get("systeme") == "linux"}

    def passer(self) -> set[str]:
        """À appeler pendant une attente ; renvoie les VM Linux pas encore vues vivantes."""
        for nom, suivi in list(self.suivies.items()):
            vm, depuis, essais = suivi
            if self.vbox.systeme_demarre(vm):
                del self.suivies[nom]
            elif essais == len(DELAIS_FIGEE):
                continue   # déjà redémarrée deux fois : le délai général décidera
            elif horloge.secondes() - depuis > DELAIS_FIGEE[essais]:
                self.afficher(f"  ! {nom} est figée au démarrage (aucun signe de vie en {DELAIS_FIGEE[essais] // 60} min) : "
                              "redémarrage complet")
                self.vbox.arreter(vm, force=True)
                self.vbox.attendre_arret(vm, 60, eteindre_ensuite=True)
                self.vbox.demarrer(vm, visible=vm_visibles())
                suivi[1:] = [horloge.secondes(), essais + 1]
        return set(self.suivies)


def attendre_prets(vbox: VirtualBox, etat: dict, noms: list[str], afficher=print, delai: int = DELAI_PRET) -> None:
    """Attend que chaque machine signale la fin de son premier démarrage (propriété /ForgeWright/etat)."""
    if not noms:
        return
    afficher("Premier démarrage des machines (Windows : quelques minutes) :")
    restantes = set(noms)
    debut = horloge.secondes()
    prochain = debut + 60
    veille = Veille(vbox, etat, noms, afficher)
    while restantes:
        for nom in sorted(restantes):
            signal = vbox.lire_propriete(etat["machines"][nom]["vm"], "etat")
            if signal.startswith("erreur"):
                raise ErreurLab(f"{nom} signale une erreur au premier démarrage : {signal[6:].strip(' :')}")
            if signal == "pret":
                etat["machines"][nom]["pret"] = True
                restantes.discard(nom)
                afficher(f"  ok {nom} prête ({horloge.secondes() - debut:.0f} s)")
        if not restantes:
            break
        if horloge.secondes() - debut > delai:
            raise ErreurLab(f"Machines pas prêtes après {delai // 60} min : {', '.join(sorted(restantes))}")
        if horloge.secondes() >= prochain:
            afficher(f"  ... en attente : {', '.join(sorted(restantes))} ({horloge.secondes() - debut:.0f} s)")
            prochain += 60
        veille.passer()
        time.sleep(10)


def utilisateur(machine: dict) -> str:
    return machine.get("utilisateur") or ("forgewright" if machine.get("systeme") == "linux" else "Administrateur")


def joignable(vbox: VirtualBox, machine: dict, mot_de_passe: str, cible: str, cible_windows: bool) -> bool:
    """Depuis l'intérieur de la machine : ping vers une Debian ; vers un Windows, qui ne répond pas au ping
    (pare-feu de Windows), connexion TCP au port SSH (ouvert sur tous les profils réseau)."""
    linux = machine.get("systeme") == "linux"
    if not cible_windows:
        programme, arguments = (("/usr/bin/ping", ("-c", "2", "-W", "2", cible)) if linux else
                                (r"C:\Windows\System32\PING.EXE", ("-n", "2", "-w", "2000", cible)))
    elif linux:
        programme, arguments = "/bin/bash", ("-c", f"timeout 4 bash -c '</dev/tcp/{cible}/22' 2>/dev/null")
    else:
        programme = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
        arguments = ("-NoProfile", "-Command",
                     f"if ((New-Object Net.Sockets.TcpClient).ConnectAsync('{cible}', 22).Wait(4000)) {{ exit 0 }}"
                     " else { exit 1 }")
    try:
        code, _ = vbox.executer(machine["vm"], utilisateur(machine), mot_de_passe, programme, *arguments, delai=60)
    except ErreurVirtualBox:
        return False
    return code == 0


def lancer(vbox: VirtualBox, machine: dict, mot_de_passe: str, programme: str, *arguments: str,
           delai: int = 60) -> bool:
    try:
        code, _ = vbox.executer(machine["vm"], utilisateur(machine), mot_de_passe, programme, *arguments, delai=delai)
    except ErreurVirtualBox:
        return False
    return code == 0


def _insister(essai, attendu: bool, limite: float) -> bool:
    """Résultat de l'essai ; ce qui doit passer est retenté jusqu'à la limite (un pare-feu qui finit de démarrer)."""
    obtenu = essai()
    while attendu and not obtenu and horloge.secondes() < limite:
        time.sleep(5)
        obtenu = essai()
    return obtenu


def verifier(params: Parametres, lab: str, maitre: str, vbox: VirtualBox | None = None,
             afficher=print, plan: Plan | None = None, patience: int = 0) -> list[dict]:
    """Depuis chaque machine (sauf le pare-feu) : passerelle et Internet quand le pare-feu est là, puis les autres
    machines, joignables ou non selon la politique « base » du pare-feu (sans pare-feu : seulement la même zone).

    patience : secondes laissées en tout, après des redémarrages, à ce qui doit passer pour se mettre à passer."""
    from forgewright.topologie import flux_autorise

    limite = horloge.secondes() + patience

    vbox = vbox or VirtualBox()
    etat = lire_etat(params, lab)
    mot_de_passe = mot_de_passe_lab(params, maitre, lab, examen=False)
    tous = etat["machines"]
    pare_feu = any(m.get("systeme") == "opnsense" for m in tous.values())
    machines_lab = {nom: m for nom, m in tous.items() if m.get("systeme") not in ("opnsense", "libre")}
    resultats = []

    def controle(source: str, description: str, cible: str, windows: bool, attendu: bool) -> None:
        obtenu = _insister(lambda: joignable(vbox, machines_lab[source], mot_de_passe, cible, windows), attendu, limite)
        ligne = {"source": source, "cible": description, "attendu": attendu, "obtenu": obtenu, "ok": attendu == obtenu}
        resultats.append(ligne)
        afficher(f"  [{' ok ' if ligne['ok'] else 'ÉCART'}] {source:<12} {description:<40} "
                 f"{'passe' if obtenu else 'bloqué'} (attendu : {'passe' if attendu else 'bloqué'})")

    for source, depuis in machines_lab.items():
        if pare_feu and depuis.get("passerelle"):
            controle(source, f"passerelle {depuis['passerelle']}", depuis["passerelle"], False, True)
            controle(source, f"Internet ({CIBLE_INTERNET})", CIBLE_INTERNET, False, True)
        for cible, vers in machines_lab.items():
            if cible == source or vers["adresse"] in ("dhcp", "-"):
                continue
            adresse = vers["adresse"].split("/")[0]
            windows = vers.get("systeme") == "windows"
            if pare_feu and depuis.get("zone") and vers.get("zone"):
                attendu = flux_autorise("base", depuis["zone"], vers["zone"])
            else:
                attendu = depuis["segment"] == vers["segment"]
            controle(source, f"{cible} ({vers.get('zone') or vers['segment']}, {adresse}, "
                             f"{'SSH' if windows else 'ping'})", adresse, windows, attendu)
    if plan is not None:
        resultats += verifier_services(params, plan, etat, mot_de_passe, vbox, afficher, limite)
    return resultats


def verifier_services(params: Parametres, plan: Plan, etat: dict, mot_de_passe: str, vbox: VirtualBox,
                      afficher=print, limite: float = 0) -> list[dict]:
    """Les mêmes contrôles de service que « forgewright lab verifier » sous VMware : chaque flux de service
    TCP passe et un port témoin vers la même cible reste bloqué, GLPI et Nextcloud répondent, et les services
    publiés s'ouvrent en HTTPS depuis ce PC (127.0.0.1, redirection NAT du pare-feu, AC du lab)."""
    from forgewright.lab import fichier_ac, port_temoin, requete_https

    machines = {nom: m for nom, m in etat["machines"].items() if m.get("systeme") not in ("opnsense", "libre")}
    par_adresse = {m["adresse"].split("/")[0]: (nom, m) for nom, m in machines.items()}
    vms = {vm.nom: vm for vm in plan.vms}
    resultats = []

    def noter(source: str, description: str, attendu: bool, obtenu: bool, detail: str = "") -> None:
        resultats.append({"source": source, "cible": description, "attendu": attendu, "obtenu": obtenu,
                          "ok": attendu == obtenu})
        afficher(f"  [{' ok ' if attendu == obtenu else 'ÉCART'}] {source:<12} {description[:40]:<40} "
                 f"{detail or ('passe' if obtenu else 'bloqué')}"
                 f"{'' if detail else ' (attendu : ' + ('passe' if attendu else 'bloqué') + ')'}")

    temoins = set()
    for source_ip, cible_ip, protocole, port, motif in plan.flux:
        if source_ip not in par_adresse:
            continue
        source, depuis = par_adresse[source_ip]
        if depuis.get("systeme") != "linux":
            continue
        essais = []
        if "tcp" in protocole and "-" not in port:
            essais.append((port, True, motif.split(" : ", 1)[-1]))
        if (source_ip, cible_ip) not in temoins:
            temoins.add((source_ip, cible_ip))
            cible = par_adresse.get(cible_ip)
            port_ferme, libelle_ferme = port_temoin(vms.get(cible[0]) if cible else None)
            essais.append((port_ferme, False, libelle_ferme))
        for numero, attendu, libelle in essais:
            obtenu = lancer(vbox, depuis, mot_de_passe, "/bin/bash", "-c",
                            f"timeout 4 bash -c '</dev/tcp/{cible_ip}/{numero}' 2>/dev/null")
            nom_cible = par_adresse[cible_ip][0] if cible_ip in par_adresse else cible_ip
            noter(source, f"{nom_cible} port {numero} ({libelle})", attendu, obtenu)

    for nom, machine in machines.items():
        vm = vms.get(nom)
        if not vm or machine.get("systeme") != "linux":
            continue
        if "glpi" in vm.services:
            obtenu = _insister(lambda: lancer(vbox, machine, mot_de_passe, "/usr/bin/curl", "-fsS", "-o", "/dev/null",
                                              "http://localhost/"), True, limite)
            noter(nom, "GLPI répond (HTTP)", True, obtenu, "oui" if obtenu else "non")
        if "nextcloud" in vm.services:
            obtenu = _insister(lambda: lancer(vbox, machine, mot_de_passe, "/bin/sh", "-c",
                                              "curl -fsS http://localhost/status.php | grep -q installed..true"), True, limite)
            noter(nom, "Nextcloud répond (status.php)", True, obtenu, "oui" if obtenu else "non")

    if plan.proxy and etat.get("acces"):
        port = etat["acces"]["https"]
        for service, _, _ in plan.publies:
            nom = f"{service}.{plan.domaine}"
            statut = requete_https("127.0.0.1", nom, fichier_ac(params, plan.lab), port=port)
            noter("PC", f"https://{nom}{'' if port == 443 else ':' + str(port)}", True, statut[:1] in ("2", "3"),
                  statut or "pas de réponse")
    return resultats


FIN_JOURNAL = re.compile(r"Console: Machine state changed to '(\w+)'")


def _peut_etre_occupee(dossier: Path) -> bool:
    """Le journal de la VM ne se termine pas par un arrêt. Lu sur le disque : pas un appel à VirtualBox par VM éteinte."""
    try:
        with open(dossier / "Logs" / "VBox.log", "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 400_000))
            etats = FIN_JOURNAL.findall(f.read().decode("utf-8", errors="replace"))
    except OSError:
        return False
    return bool(etats) and etats[-1] not in ("PoweredOff", "Saved", "Aborted", "AbortedSaved")


def etat_lab(params: Parametres, lab: str, vbox: VirtualBox | None = None) -> list[dict]:
    vbox = vbox or VirtualBox()
    etat = lire_etat(params, lab)
    if not etat["machines"]:
        return []
    existantes, en_marche = set(vbox.vms()), set(vbox.en_marche())
    dossiers = {f.stem: f.parent for f in dossier_lab(params, lab).rglob("*.vbox")}
    lignes = []
    for nom, m in etat["machines"].items():
        allumee, vue, prise = m["vm"] in en_marche, "", False
        if not allumee and m["vm"] in existantes and m["vm"] in dossiers and _peut_etre_occupee(dossiers[m["vm"]]):
            # Pendant un instantané, VirtualBox retire la VM de « list runningvms » alors qu'elle n'est pas éteinte.
            try:
                prise = occupee(vbox.etat(m["vm"]))
            except ErreurVirtualBox:
                pass
        if allumee and m["adresse"] == "dhcp":   # adresse reçue, publiée par les Guest Additions
            sortie = vbox.vbox("guestproperty", "get", m["vm"], "/VirtualBox/GuestInfo/Net/0/V4/IP", accepter_echec=True)
            vue = sortie.split("Value:", 1)[1].strip() if sortie.startswith("Value:") else ""
        lignes.append({"nom": nom, "modele": m["modele"], "adresse": m["adresse"], "vue": vue,
                       "existe": m["vm"] in existantes, "allumee": allumee or prise, "occupee": prise, "pret": m.get("pret", False),
                       "port_web": m.get("port_web", 0)})
    return lignes


def ordre_arret(etat: dict, noms) -> list[str]:
    """Postes, serveurs, annuaire, puis pare-feu ; l'inverse au démarrage."""
    from forgewright.lab import groupes_arret
    return [n for groupe in groupes_arret(etat) for n in groupe if n in noms]


def photographier(vbox: VirtualBox, etat: dict, noms, nom: str, afficher=print) -> list[str]:
    """Instantané de VM éteintes : celles qui tournent sont arrêtées proprement, photographiées, puis rallumées.

    Jamais à chaud : « snapshot take --live » peut tourner sans fin (constaté : 30 min sur une Debian de 1 Go), et la
    VM refuse tout arrêt pendant ce temps. À froid, c'est immédiat, plus léger (pas de mémoire à écrire), et un retour
    redémarre des machines saines, à l'heure. Si une VM ne s'éteint pas, rien n'est photographié. Renvoie les VM
    rallumées."""
    ordre = ordre_arret(etat, set(noms))
    vm = {n: etat["machines"][n]["vm"] for n in ordre}
    marche = set(vbox.en_marche())
    allumees, eteintes, pris = [n for n in ordre if vm[n] in marche], [], []
    if allumees:
        afficher("  VM éteintes proprement le temps de l'instantané, puis rallumées")
    try:
        for n in allumees:
            vbox.arreter(vm[n], afficher=afficher)
            eteintes.append(n)
            vbox.attendre_arret(vm[n], DELAI_ARRET, afficher=afficher, insister=True)
        for n in ordre:
            vbox.prendre_instantane_eteinte(vm[n], nom)
            pris.append(n)
            afficher(f"  {n} : instantané")
    except Exception:
        for n in pris:   # instantané incomplet : ce qui a été pris est retiré
            vbox.vbox("snapshot", vm[n], "delete", nom, delai=900, accepter_echec=True)
        raise
    finally:
        encore = set(vbox.en_marche())
        for n in reversed(eteintes):
            if vm[n] not in encore:
                vbox.demarrer(vm[n], visible=vm_visibles())
    if allumees:   # une VM figée au rallumage passerait pour « en marche »
        veille, limite = Veille(vbox, etat, allumees, afficher), horloge.secondes() + sum(DELAIS_FIGEE) + 180
        while veille.passer():
            if horloge.secondes() > limite:
                afficher(f"  ! {', '.join(sorted(veille.suivies))} : pas de signe de vie, ouvre son écran pour voir")
                break
            time.sleep(5)
    return allumees


def attendre_reponse(vbox: VirtualBox, etat: dict, noms, mot_de_passe: str, afficher=print, delai: int = 300) -> None:
    """Après un redémarrage : attend que chaque système réponde (et que le pare-feu ait retrouvé son adresse)."""
    for n in noms:
        m, limite = etat["machines"][n], horloge.secondes() + delai
        if m.get("systeme") == "libre":
            continue
        afficher(f"  {n} : redémarrage...")

        def repond() -> bool:
            if m.get("systeme") == "opnsense":
                sortie = vbox.vbox("guestproperty", "get", m["vm"], "/VirtualBox/GuestInfo/Net/0/V4/IP", accepter_echec=True)
                return sortie.startswith("Value:")
            programme = ((r"C:\Windows\System32\cmd.exe", "/c", "exit 0") if m.get("systeme") == "windows" else ("/bin/sh", "-c", "true"))
            return lancer(vbox, m, mot_de_passe, *programme)
        veille = Veille(vbox, etat, [n], afficher)
        while not repond():
            if veille.passer() and veille.suivies[n][2]:   # redémarrée : son délai repart
                limite = max(limite, veille.suivies[n][1] + delai)
            if horloge.secondes() > limite:
                if m.get("systeme") == "opnsense":   # adresse pas publiée : la suite dira si le réseau marche
                    break
                raise ErreurLab(f"{n} ne répond pas {delai // 60} min après son redémarrage.")
            time.sleep(5)


def instantane(params: Parametres, lab: str, nom: str, vbox: VirtualBox | None = None, afficher=print,
               noms: set[str] | None = None) -> float:
    """Instantané des machines du lab, éteintes le temps de le prendre, avec l'état des rôles."""
    vbox = vbox or VirtualBox()
    etat = lire_etat(params, lab)
    machines = {n: m for n, m in etat["machines"].items() if noms is None or n in noms}
    if not machines:
        raise ErreurLab(f"Le lab {lab} n'est pas déployé.")
    if nom in etat.get("instantanes", {}):
        raise ErreurLab(f"L'instantané « {nom} » existe déjà.")
    if shutil.disk_usage(dossier_lab(params, lab)).free < 2 * 1024**3:
        raise ErreurLab("Espace disque insuffisant pour l'instantané : moins de 2 Go libres.")
    debut = horloge.secondes()
    photographier(vbox, etat, machines, nom, afficher)
    etat.setdefault("instantanes", {})[nom] = {"date": datetime.now().isoformat(timespec="seconds"),
                                               "roles": {n: list(m.get("roles", [])) for n, m in machines.items()},
                                               "passage": dict(etat.get("passage") or {})}
    ecrire_etat(params, etat)
    return horloge.secondes() - debut


def effacer_departs_perdus(params: Parametres, lab: str, vbox: VirtualBox | None = None) -> None:
    """Points de départ et instantanés d'entraînement présents dans VirtualBox mais notés nulle part (instantané interrompu) : place rendue."""
    vbox = vbox or VirtualBox()
    etat = lire_etat(params, lab)
    connus = set(etat.get("instantanes", {}))
    for m in etat["machines"].values():
        for nom in vbox.instantanes(m["vm"]):
            if nom.startswith(("depart-", "entrainement-")) and nom not in connus:
                vbox.vbox("snapshot", m["vm"], "delete", nom, delai=1800, accepter_echec=True)


def restaurer(params: Parametres, lab: str, nom: str, vbox: VirtualBox | None = None, afficher=print) -> float:
    """Remet les machines dans l'état de l'instantané, puis les rallume."""
    vbox = vbox or VirtualBox()
    etat = lire_etat(params, lab)
    if nom not in etat.get("instantanes", {}):
        raise ErreurLab(f"Pas d'instantané « {nom} » pour le lab {lab}.")
    verifier_vmware_arrete()
    debut, comprises = horloge.secondes(), etat["instantanes"][nom]["roles"]
    for n, m in etat["machines"].items():
        if n not in comprises:
            afficher(f"  {n} : pas dans « {nom} », inchangée")
            continue
        afficher(f"  {n} : retour à « {nom} »")
        vbox.arreter(m["vm"], force=True)   # son état actuel est abandonné : inutile de l'éteindre proprement
        vbox.attendre_arret(m["vm"], 120, eteindre_ensuite=True)
        vbox.vbox("snapshot", m["vm"], "restore", nom, delai=900)
        m["roles"] = list(comprises[n])
    if any(etat["machines"][n]["modele"] == "opnsense" for n in comprises if n in etat["machines"]):
        # L'accès depuis ce PC vit dans le pare-feu : il redevient ce qu'il était au moment de l'instantané.
        etat["passage"] = dict(etat["instantanes"][nom].get("passage") or {})
    ecrire_etat(params, etat)
    for n in reversed(ordre_arret(etat, set(comprises))):
        if n in etat["machines"]:
            vbox.demarrer(etat["machines"][n]["vm"], visible=vm_visibles())
    return horloge.secondes() - debut


def supprimer_instantane(params: Parametres, lab: str, nom: str, vbox: VirtualBox | None = None, afficher=print) -> None:
    vbox = vbox or VirtualBox()
    etat = lire_etat(params, lab)
    comprises = etat.get("instantanes", {}).pop(nom, {}).get("roles", {})
    for n in comprises:
        if n in etat["machines"]:
            vbox.vbox("snapshot", etat["machines"][n]["vm"], "delete", nom, delai=1800, accepter_echec=True)
            afficher(f"  {n} : « {nom} » supprimé")
    ecrire_etat(params, etat)


def arreter(params: Parametres, lab: str, vbox: VirtualBox | None = None, afficher=print) -> int:
    """Arrêt propre (bouton d'alimentation ACPI), forcé après DELAI_ARRET secondes."""
    vbox = vbox or VirtualBox()
    etat = lire_etat(params, lab)
    en_marche = set(vbox.en_marche())
    noms = [(nom, m["vm"]) for nom, m in etat["machines"].items() if m["vm"] in en_marche]
    echecs, demandees = [], []
    for nom, vm in noms:
        try:
            vbox.arreter(vm, afficher=afficher)
            demandees.append((nom, vm))
            afficher(f"  > {nom} : arrêt demandé, son système s'éteint...")
        except ErreurVirtualBox as exc:   # une VM bloquée n'empêche pas d'éteindre les autres
            echecs.append(str(exc))
    for nom, vm in demandees:
        try:
            vbox.attendre_arret(vm, DELAI_ARRET, eteindre_ensuite=True, afficher=afficher, insister=True)
            afficher(f"  - {nom} : arrêtée")
        except ErreurVirtualBox as exc:
            echecs.append(str(exc))
    if echecs:
        raise ErreurLab(" ; ".join(echecs))
    return len(noms)


def demarrer(params: Parametres, lab: str, vbox: VirtualBox | None = None, afficher=print) -> int:
    verifier_vmware_arrete()
    vbox = vbox or VirtualBox()
    etat = lire_etat(params, lab)
    en_marche = set(vbox.en_marche())
    nombre = 0
    for nom, m in etat["machines"].items():
        if m["vm"] not in en_marche:
            vbox.demarrer(m["vm"], visible=vm_visibles())
            afficher(f"  > {nom} : démarrée")
            nombre += 1
    return nombre


def detruire(params: Parametres, journal: Logger, lab: str, maitre: str | None = None,
             vbox: VirtualBox | None = None, afficher=print) -> int:
    from forgewright.coffre import Coffre, ErreurCoffre

    vbox = vbox or VirtualBox()
    etat = lire_etat(params, lab)
    nombre = 0
    for nom, m in list(etat["machines"].items()):
        vbox.supprimer(m["vm"])
        nombre += 1
        afficher(f"  - {nom} : supprimée")
        del etat["machines"][nom]
        ecrire_etat(params, etat)
    dossier = dossier_lab(params, lab)
    if dossier.exists():
        shutil.rmtree(dossier)
    # Mêmes secrets que le lab VMware du même nom : gardés si ce lab existe aussi sous VMware.
    from forgewright import lab as labs_vmware
    if maitre and not labs_vmware.lire_etat(params, lab)["machines"]:
        coffre = Coffre(params.coffre)
        for cle in [c for c in coffre.ouvrir(maitre) if c.startswith(f"labs/{lab}/")]:
            try:
                coffre.supprimer(maitre, cle)
            except ErreurCoffre:
                pass
    journal.info("Lab VirtualBox %s détruit (%d machine(s))", lab, nombre)
    return nombre


def acces(params: Parametres, plan: Plan) -> dict:
    """Ce qu'il faut sur le PC pour ouvrir les services publiés : noms à résoudre vers 127.0.0.1 (redirection de la
    carte NAT du pare-feu), ports utilisés, certificat de l'AC du lab à approuver."""
    from forgewright.lab import fichier_ac
    etat = lire_etat(params, plan.lab)
    return {"ports": etat.get("acces", {}), "noms": [f"{service}.{plan.domaine}" for service, _, _ in plan.publies],
            "ac": fichier_ac(params, plan.lab), "sujet": f"AC ForgeWright {plan.lab}"}
