"""Déploiement, état et destruction d'un lab.

Le déploiement suit le plan (forgewright.plan) : un clone lié par machine, branché
sur le segment LAN de sa zone, configuré par guestinfo (nom, adresse, mot de
passe), puis démarré. Chaque machine signale elle-même qu'elle est prête
(guestinfo.forgewright.etat), sans passer par le réseau.

L'état du lab est noté dans labs/<lab>/etat.json, comme l'état de Terraform :
un deuxième déploiement ne recrée que ce qui manque, et la destruction ne
touche qu'aux machines que ForgeWright a créées pour ce lab.
"""

from __future__ import annotations

from forgewright.reglages import vm_visibles

import hashlib
import json
import re
import shutil
import time
from datetime import datetime
from logging import Logger
from pathlib import Path

from forgewright.coffre import Coffre, ErreurCoffre, generer_mot_de_passe
from forgewright.config import Parametres
from forgewright.modeles import CATALOGUE, MODELE_LIBRE, systeme_de
from forgewright.plan import Plan, VMPlanifiee, flux_autorise
from forgewright.vmware import ErreurVMware, VMware
from forgewright import horloge

DELAI_PRET = 1800  # secondes accordées à chaque machine pour son premier démarrage
# Sobriété : pas de fichier .vmem de la taille de la RAM à côté de chaque VM allumée (sous Windows, VMware
# s'appuie alors sur le fichier d'échange du système, qui ne grossit pas avec le nombre de VM).
REGLAGES_SOBRIETE = {"mainMem.useNamedFile": "FALSE"}
# Place à garder libre pour déployer : croissance d'un clone lié pendant ses premiers démarrages et ses rôles
# (Windows : mises à jour du magasin de composants, journaux), plus une marge pour le système.
PLACE_PAR_VM = 3 * 1024**3
MARGE_DISQUE = 5 * 1024**3


class ErreurLab(Exception):
    pass


def secret_admin(lab: str) -> str:
    return f"labs/{lab}/admin"


def identifiant_segment(nom: str) -> str:
    """Identifiant VMware d'un segment LAN, stable et dérivé de son nom."""
    octets = bytearray(hashlib.sha256(nom.encode("utf-8")).digest()[:16])
    octets[0] = 0x52
    hexa = [f"{o:02x}" for o in octets]
    return " ".join(hexa[:8]) + "-" + " ".join(hexa[8:])


def regler_vmx(vmx: Path, valeurs: dict[str, str]) -> None:
    """Remplace ou ajoute des réglages dans un .vmx (VM éteinte)."""
    cles = {cle.lower() for cle in valeurs}
    # Une MAC fixe remplace l'adresse générée héritée du modèle.
    cles |= {f"ethernet{i}.generatedaddress" for i in range(10)} | {f"ethernet{i}.generatedaddressoffset" for i in range(10)}
    lignes = [l for l in vmx.read_text(encoding="utf-8").splitlines()
              if l.split("=", 1)[0].strip().lower() not in cles]
    lignes += [f'{cle} = "{valeur}"' for cle, valeur in valeurs.items()]
    vmx.write_text("\n".join(lignes) + "\n", encoding="utf-8")


def adresse_mac(lab: str, machine: str, numero: int) -> str:
    """MAC fixe et stable (plage « statique » de VMware 00:50:56:00:00:00 à 3F:FF:FF)."""
    octets = hashlib.sha256(f"{lab}/{machine}/{numero}".encode("utf-8")).digest()
    return f"00:50:56:{octets[0] & 0x3F:02x}:{octets[1]:02x}:{octets[2]:02x}"


def _valeur_vmx(vmx: Path, cle: str) -> str:
    trouve = re.search(rf'^{re.escape(cle)}\s*=\s*"([^"]*)"', vmx.read_text(encoding="utf-8", errors="replace"),
                       re.M | re.I)
    return trouve.group(1) if trouve else ""


def ajuster_materiel(vmware: VMware, vmx: Path, vm: VMPlanifiee, allumee: bool, afficher=print) -> bool:
    """Machine déjà déployée dont le plan demande une autre mémoire ou un autre nombre de processeurs (nouvelle
    version de ForgeWright, profil changé) : arrêt propre, réglage, redémarrage. Renvoie True si elle a été ajustée."""
    voulus = {"memsize": str(vm.memoire), "numvcpus": str(vm.processeurs)}
    actuels = {cle: _valeur_vmx(vmx, cle) for cle in voulus}
    if actuels == voulus:
        return False
    afficher(f"  ~ {vm.nom} : {actuels['memsize']} -> {vm.memoire} Mo, {actuels['numvcpus']} -> {vm.processeurs} "
             "vCPU (arrêt propre, réglage, redémarrage)")
    if allumee:
        vmware.arreter(vmx)
    regler_vmx(vmx, voulus)
    vmware.demarrer(vmx, interface=vm_visibles())
    return True


def creer_vm_libre(params: Parametres, vmware: VMware, plan: Plan, vm: VMPlanifiee, segments_ids: dict) -> Path:
    """Machine vide branchée sur sa zone, disque neuf et ISO de l'utilisateur monté (installation à la main)."""
    from forgewright.constructeur import creer_disque

    iso = Path(vm.iso)
    if not iso.is_file():
        raise ErreurLab(f"{vm.nom} : ISO introuvable ({iso})")
    vmx = dossier_lab(params, plan.lab) / vm.nom / f"{vm.nom}.vmx"
    if vmx.parent.exists():  # reste d'un déploiement interrompu
        shutil.rmtree(vmx.parent)
    vmx.parent.mkdir(parents=True)
    creer_disque(vmware, vmx.parent / "disk.vmdk", (vm.disque or 40) * 1024)
    lignes = {".encoding": "UTF-8", "config.version": "8", "virtualHW.version": "19", "displayName": vm.nom,
              "guestOS": "other-64", "firmware": "bios", "sata0.present": "TRUE", "sata0:0.present": "TRUE",
              "sata0:0.fileName": "disk.vmdk", "sata0:1.present": "TRUE", "sata0:1.deviceType": "cdrom-image",
              "sata0:1.fileName": str(iso), "ethernet0.virtualDev": "e1000", "pciBridge0.present": "TRUE",
              "pciBridge4.present": "TRUE", "pciBridge4.virtualDev": "pcieRootPort", "pciBridge4.functions": "8",
              "vmci0.present": "TRUE", "usb.present": "TRUE", "sound.present": "FALSE", "floppy0.present": "FALSE"}
    vmx.write_text("".join(f'{cle} = "{valeur}"\n' for cle, valeur in lignes.items()), encoding="utf-8")
    regler_vmx(vmx, reglages_vm(vm, segments_ids, plan.lab))
    return vmx


def reglages_vm(vm: VMPlanifiee, segments_ids: dict[str, str], lab: str = "") -> dict[str, str]:
    """Matériel du clone : mémoire, processeurs, une carte par réseau du plan avec une MAC fixe.

    La première carte garde le modèle de carte du clone (e1000e pour Windows) ; les
    suivantes, ajoutées pour le pare-feu, sont en vmxnet3.
    """
    reglages = {"displayName": vm.nom, "memsize": str(vm.memoire), "numvcpus": str(vm.processeurs),
                **REGLAGES_SOBRIETE}
    if "proxmox" in vm.services:
        # Virtualisation imbriquée : VT-x/EPT exposés à la VM (impossible si Hyper-V tourne sur l'hôte).
        reglages["vhv.enable"] = "TRUE"
    for numero, carte in enumerate(vm.cartes):
        prefixe = f"ethernet{numero}"
        reglages[f"{prefixe}.present"] = "TRUE"
        if numero:
            reglages[f"{prefixe}.virtualDev"] = "vmxnet3"
        reglages[f"{prefixe}.addressType"] = "static"
        reglages[f"{prefixe}.address"] = adresse_mac(lab, vm.nom, numero)
        if carte.reseau in ("nat", "pont"):
            reglages[f"{prefixe}.connectionType"] = "nat" if carte.reseau == "nat" else "bridged"
        else:
            reglages[f"{prefixe}.connectionType"] = "pvn"
            reglages[f"{prefixe}.pvnID"] = segments_ids[carte.reseau]
    return reglages


def guestinfo_vm(vm: VMPlanifiee, mot_de_passe: str, lab: str = "", domaine: str = "",
                 relais: dict[str, str] | None = None, plan: Plan | None = None) -> dict[str, str]:
    if vm.modele == "opnsense":
        cartes = ";".join(f"{adresse_mac(lab, vm.nom, i)}={c.zone}={c.adresse}"
                          for i, c in enumerate(vm.cartes))
        zones = [c.zone for c in vm.cartes if c.zone != "wan"]
        return {"forgewright.cartes": cartes, "forgewright.lan": "admin" if "admin" in zones else zones[0],
                "forgewright.nom": vm.nom, "forgewright.domaine": domaine, "forgewright.mdp": mot_de_passe,
                "forgewright.regles": next((r.removeprefix("regles-") for r in vm.roles if r.startswith("regles-")), "base"),
                "forgewright.relais": ";".join(f"{zone}={serveur}" for zone, serveur in (relais or {}).items()),
                # « proxy|cible:port,... » : redirection 80/443 du WAN vers le proxy, flux proxy -> cibles
                "forgewright.publication": (f"{plan.proxy}|" + ",".join(f"{ip}:{port}" for _, ip, port in plan.publies))
                                      if plan and plan.proxy else "",
                # « source|destination|protocole|port|motif;... » : flux de service entre zones
                "forgewright.flux": ";".join("|".join(f) for f in plan.flux) if plan else ""}
    valeurs = {"forgewright.nom": vm.nom, "forgewright.ip": vm.cartes[0].adresse, "forgewright.mdp": mot_de_passe}
    if vm.passerelle:
        valeurs["forgewright.passerelle"] = vm.passerelle
    if vm.dns:
        valeurs["forgewright.dns"] = vm.dns
    return valeurs


def parametres_roles(params: Parametres, maitre: str, plan: Plan, etat: dict, afficher=print) -> dict:
    """Ce que les rôles demandent au lab, quel que soit l'hyperviseur : secrets du coffre, archives vérifiées
    du dépôt, autorité de certification du lab, enregistrement de l'état."""
    return {"afficher": afficher, "enregistrer": lambda: ecrire_etat(params, etat),
            "secret": lambda nom: secret_lab(params, maitre, plan.lab, nom),
            "paquet": lambda nom: _paquet(params, nom, afficher),
            "ac": lambda: autorite(params, maitre, plan.lab, plan.domaine),
            "garder_secret": lambda nom, valeur: Coffre(params.coffre).definir(maitre, f"labs/{plan.lab}/{nom}", valeur)}


def secret_lab(params: Parametres, maitre: str, lab: str, nom: str) -> str:
    """Mot de passe d'un compte technique du lab (compte de service...), créé au besoin."""
    coffre = Coffre(params.coffre)
    cle = f"labs/{lab}/{nom}"
    if cle in coffre.ouvrir(maitre):
        return coffre.lire(maitre, cle)
    valeur = generer_mot_de_passe()
    coffre.definir(maitre, cle, valeur)
    return valeur


def fichier_ac(params: Parametres, lab: str) -> Path:
    return dossier_lab(params, lab) / f"ac-forgewright-{lab}.crt"


def autorite(params: Parametres, maitre: str, lab: str, domaine: str) -> tuple[str, str]:
    """AC du lab : clé et certificat dans le coffre ; certificat (public) aussi dans le dossier du lab,
    pour être approuvé sur le PC (voir « forgewright lab acces »)."""
    from forgewright import pki
    coffre = Coffre(params.coffre)
    cles = coffre.ouvrir(maitre)
    if f"labs/{lab}/ac-cle" in cles and f"labs/{lab}/ac-certificat" in cles:
        cle, certificat = coffre.lire(maitre, f"labs/{lab}/ac-cle"), coffre.lire(maitre, f"labs/{lab}/ac-certificat")
    else:
        cle, certificat = pki.creer_ac(lab, domaine)
        coffre.definir(maitre, f"labs/{lab}/ac-cle", cle)
        coffre.definir(maitre, f"labs/{lab}/ac-certificat", certificat)
    fichier_ac(params, lab).parent.mkdir(parents=True, exist_ok=True)
    fichier_ac(params, lab).write_text(certificat, encoding="ascii")
    return cle, certificat


def _paquet(params: Parametres, nom: str, afficher=print) -> Path:
    from forgewright import depot
    if nom == "glpi":
        return depot.preparer_glpi(params, afficher=lambda l: afficher(f"  {l}"))
    if nom == "nextcloud":
        return depot.preparer_nextcloud(params, afficher=lambda l: afficher(f"  {l}"))
    raise ErreurLab(f"Paquet inconnu : {nom}")


def dossier_lab(params: Parametres, lab: str) -> Path:
    return params.labs / lab


def lire_etat(params: Parametres, lab: str) -> dict:
    chemin = dossier_lab(params, lab) / "etat.json"
    if not chemin.exists():
        return {"lab": lab, "machines": {}}
    return json.loads(chemin.read_text(encoding="utf-8"))


def ecrire_etat(params: Parametres, etat: dict) -> None:
    chemin = dossier_lab(params, etat["lab"]) / "etat.json"
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_text(json.dumps(etat, indent=2, ensure_ascii=False), encoding="utf-8")


def mot_de_passe_lab(params: Parametres, maitre: str, lab: str, examen: bool) -> str:
    """Mot de passe administrateur commun aux machines du lab, gardé dans le coffre."""
    coffre = Coffre(params.coffre)
    if secret_admin(lab) in coffre.ouvrir(maitre):
        return coffre.lire(maitre, secret_admin(lab))
    mot_de_passe = generer_mot_de_passe(simple=examen)
    coffre.definir(maitre, secret_admin(lab), mot_de_passe)
    return mot_de_passe


def deployer(params: Parametres, journal: Logger, plan: Plan, fichier: Path, maitre: str,
             examen: bool, vmware: VMware | None = None, afficher=print) -> dict:
    vmware = vmware or VMware()
    etat = lire_etat(params, plan.lab)
    etat.update({"lab": plan.lab, "fichier": str(fichier.resolve()), "profil": plan.profil,
                 "segments": plan.segments})
    mot_de_passe = mot_de_passe_lab(params, maitre, plan.lab, examen)
    segments_ids = {nom: identifiant_segment(nom) for nom in plan.segments.values()}

    a_demarrer = []
    try:
        en_marche = {str(v).lower() for v in vmware.en_marche()}
    except ErreurVMware:
        en_marche = set()
    a_creer = [vm for vm in plan.vms if vm.modele in CATALOGUE and not (
        etat["machines"].get(vm.nom) and Path(etat["machines"][vm.nom]["vmx"]).exists())]
    verifier_place(params, len(a_creer))
    afficher("[étape 1/4] Création des machines (clones liés des modèles)")
    for vm in plan.vms:
        if vm.modele == MODELE_LIBRE:
            deja = etat["machines"].get(vm.nom)
            if deja and Path(deja["vmx"]).exists():
                if str(Path(deja["vmx"])).lower() not in en_marche:
                    vmware.demarrer(Path(deja["vmx"]), interface=True)
                afficher(f"  = {vm.nom} : machine libre déjà créée")
                continue
            vmx = creer_vm_libre(params, vmware, plan, vm, segments_ids)
            etat["machines"][vm.nom] = {"vmx": str(vmx), "modele": vm.modele, "version": "", "systeme": MODELE_LIBRE,
                                        "adresse": vm.cartes[0].adresse, "segment": vm.cartes[0].reseau,
                                        "cree_le": datetime.now().isoformat(timespec="seconds"), "pret": True}
            ecrire_etat(params, etat)
            vmware.demarrer(vmx, interface=True)   # l'installation se fait à l'écran : fenêtre toujours affichée
            afficher(f"  + {vm.nom} : machine libre créée, ISO monté : installez le système dans sa fenêtre")
            continue
        if vm.modele not in CATALOGUE:
            afficher(f"  - {vm.nom} : modèle {vm.modele} pas encore disponible, machine ignorée")
            continue
        deja = etat["machines"].get(vm.nom)
        if deja and Path(deja["vmx"]).exists():
            if ajuster_materiel(vmware, Path(deja["vmx"]), vm, str(Path(deja["vmx"])).lower() in en_marche,
                                afficher):
                continue
            if str(Path(deja["vmx"])).lower() in en_marche:
                afficher(f"  = {vm.nom} : déjà déployée")
            else:
                # Machine éteinte ou suspendue (redémarrage du PC...) : vmrun start la rallume ou la reprend.
                vmware.demarrer(Path(deja["vmx"]), interface=vm_visibles())
                afficher(f"  = {vm.nom} : déjà déployée, rallumée")
            continue
        from forgewright import paquets
        try:
            version = paquets.version_prete(params, journal, CATALOGUE[vm.modele], afficher=afficher)
        except paquets.ErreurPaquet as exc:
            raise ErreurLab(str(exc)) from None
        if version is None:
            raise ErreurLab(f"Modèle {vm.modele} pas encore construit : forgewright modele preparer {vm.modele}")
        from forgewright.modeles import identifiants_a_jour, message_ancien_modele
        if not identifiants_a_jour(version):
            raise ErreurLab(message_ancien_modele(vm.modele))
        paquets.noter_utilisation(version)
        construites = [version]
        modele_vmx = construites[-1] / f"{vm.modele}.vmx"
        clone_vmx = dossier_lab(params, plan.lab) / vm.nom / f"{vm.nom}.vmx"
        if clone_vmx.parent.exists():  # reste d'un déploiement interrompu
            shutil.rmtree(clone_vmx.parent)
        debut = horloge.secondes()
        vmware.assurer_instantane_base(modele_vmx)
        vmware.cloner(modele_vmx, clone_vmx, f"{plan.lab}-{vm.nom}")
        regler_vmx(clone_vmx, reglages_vm(vm, segments_ids, plan.lab))
        vmware.definir_guestinfo(clone_vmx, guestinfo_vm(vm, mot_de_passe, plan.lab, plan.domaine, plan.relais, plan))
        etat["machines"][vm.nom] = {
            "vmx": str(clone_vmx), "modele": vm.modele, "version": construites[-1].name,
            "adresse": vm.cartes[0].adresse, "segment": vm.cartes[0].reseau,
            "cree_le": datetime.now().isoformat(timespec="seconds"), "pret": False}
        ecrire_etat(params, etat)
        journal.info("Lab %s : %s créée depuis %s %s", plan.lab, vm.nom, vm.modele, construites[-1].name)
        afficher(f"  + {vm.nom} : clone de {vm.modele} {construites[-1].name} ({horloge.secondes() - debut:.1f} s)")
        a_demarrer.append(vm.nom)

    afficher("[étape 2/4] Démarrage et premier démarrage des machines")
    for nom in a_demarrer:
        vmware.demarrer(Path(etat["machines"][nom]["vmx"]), interface=vm_visibles())
        afficher(f"  > {nom} : démarrée")

    attendre_prets(vmware, etat, a_demarrer, afficher)
    ecrire_etat(params, etat)

    afficher("[étape 3/4] Rôles et services (annuaire, DNS, DHCP, applications)")
    from forgewright import roles
    if any(vm.roles or vm.domaine or vm.services or vm.paquets or vm.script for vm in plan.vms if vm.modele != "opnsense"):
        afficher("Rôles et services :")
        try:
            roles.appliquer(plan, etat, mot_de_passe, dossier_lab(params, plan.lab), journal, vmware=vmware,
                            **parametres_roles(params, maitre, plan, etat, afficher))
        except roles.ErreurRole as exc:
            raise ErreurLab(f"{exc} Relancer « forgewright lab deployer » reprend là où ça s'est arrêté.") from None
    # Plan déployé, pour comparer avec une version modifiée du fichier (forgewright lab plan-modif).
    from forgewright.modifications import resume_plan
    etat["plan"] = resume_plan(plan)
    ecrire_etat(params, etat)
    afficher("[étape 4/4] Lab prêt")
    return etat


def attendre_prets(vmware: VMware, etat: dict, noms: list[str], afficher=print, delai: int = DELAI_PRET) -> None:
    """Attend que chaque machine signale la fin de son premier démarrage."""
    if not noms:
        return
    afficher("Premier démarrage des machines (Windows : quelques minutes) :")
    restantes = set(noms)
    debut = horloge.secondes()
    prochain = debut + 60
    while restantes:
        for nom in sorted(restantes):
            signal = vmware.lire_variable_invite(Path(etat["machines"][nom]["vmx"]), "forgewright.etat")
            if signal.startswith("erreur"):
                raise ErreurLab(f"{nom} signale une erreur au premier démarrage : {signal[6:].strip(' :')}"
                                f" (détails : forgewright lab diagnostic {etat['lab']} {nom})")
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
        time.sleep(10)


COMMANDES_DIAGNOSTIC = {
    "opnsense": "dmesg -a; echo; echo '=== premier démarrage ForgeWright'; cat /var/log/forgewright-premier-demarrage.log;"
                " echo; echo '=== interfaces'; ifconfig -a; echo; echo '=== NAT'; pfctl -s nat;"
                " echo; echo '=== règles'; pfctl -s rules",
    "linux": "sudo journalctl -b --no-pager | tail -n 400; echo; echo '=== réseau'; ip address; ip route;"
             " echo; echo '=== journaux des rôles'; tail -n 100 /tmp/role-*.log",
}


def diagnostic(params: Parametres, lab: str, nom: str, maitre: str, vmware: VMware | None = None,
               afficher=print) -> list[Path]:
    """Récupère dans le dossier du lab ce que la machine a vu (messages de démarrage, réseau, filtrage),
    par les VMware Tools avec le compte du lab : aucun réseau n'est nécessaire."""
    vmware = vmware or VMware()
    etat = lire_etat(params, lab)
    if nom not in etat["machines"]:
        raise ErreurLab(f"Pas de machine {nom} dans le lab {lab} : {', '.join(etat['machines']) or 'aucune'}.")
    machine = etat["machines"][nom]
    vmx, modele = Path(machine["vmx"]), CATALOGUE[machine["modele"]]
    if vmx not in set(vmware.en_marche()):
        raise ErreurLab(f"{nom} est éteinte.")
    afficher(f"  état signalé (guestinfo forgewright.etat) : {vmware.lire_variable_invite(vmx, 'forgewright.etat') or 'rien'}")
    afficher(f"  adresse vue par les VMware Tools : {vmware.lire_variable_invite(vmx, 'ip') or 'aucune'}")
    commande = COMMANDES_DIAGNOSTIC.get(modele.systeme)
    if not commande:
        afficher("  (Windows : les journaux des rôles sont déjà dans le dossier du lab)")
        return []
    utilisateur = "root" if modele.systeme == "opnsense" else "forgewright"
    mot_de_passe = Coffre(params.coffre).lire(maitre, secret_admin(lab))
    dossier = dossier_lab(params, lab) / nom
    horodatage = datetime.now().strftime("%Y%m%d-%H%M%S")
    if not vmware.executer_invite(vmx, utilisateur, mot_de_passe, "/bin/sh", "-c",
                                  f"( {commande} ) > /tmp/forgewright-diagnostic.txt 2>&1", delai=120):
        afficher(f"  connexion refusée pour {utilisateur} avec le mot de passe du lab : la configuration du premier"
                 " démarrage n'a pas été écrite (le mot de passe est appliqué en dernier).")
        return []
    fichiers = []
    for source, cible in (("/tmp/forgewright-diagnostic.txt", f"diagnostic-{horodatage}.txt"),
                          ("/conf/config.xml", f"config-{horodatage}.xml")):
        if source == "/conf/config.xml" and modele.systeme != "opnsense":
            continue
        if vmware.copier_depuis_invite(vmx, utilisateur, mot_de_passe, source, dossier / cible):
            fichiers.append(dossier / cible)
            afficher(f"  {dossier / cible}")
    return fichiers


# --- Sobriété : place disque, arrêt et démarrage des labs ---------------------------------------------

def verifier_place(params: Parametres, nouvelles: int) -> None:
    """Refuse de cloner si le disque risque de se remplir pendant le déploiement (VM bloquées, disque saturé)."""
    if not nouvelles:
        return
    params.labs.mkdir(parents=True, exist_ok=True)
    libre = shutil.disk_usage(params.labs).free
    besoin = nouvelles * PLACE_PAR_VM + MARGE_DISQUE
    if libre < besoin:
        raise ErreurLab(f"Espace disque insuffisant pour {nouvelles} nouvelle(s) machine(s) : {besoin / 1024**3:.0f} Go "
                        f"conseillés, {libre / 1024**3:.1f} Go libres. Voir ce qui occupe la place et en libérer : "
                        "forgewright espace")


def suspendue(vmx: Path) -> bool:
    """VM suspendue : sa mémoire est sur le disque (.vmss, souvent un .vmem de la taille de sa RAM)."""
    return any(vmx.parent.glob("*.vmss"))


def _famille(machine: dict) -> int:
    """Ordre d'arrêt : postes, puis serveurs, puis annuaire, puis pare-feu (l'inverse pour le démarrage)."""
    modele = CATALOGUE.get(machine.get("modele", ""))
    if modele and modele.systeme == "opnsense":
        return 3
    if any(r.startswith("ad-") or r == "samba-ad" for r in machine.get("roles", [])):
        return 2
    if machine.get("modele") == "win11":
        return 0
    return 1


def groupes_arret(etat: dict) -> list[list[str]]:
    groupes: dict[int, list[str]] = {}
    for nom, machine in etat["machines"].items():
        groupes.setdefault(_famille(machine), []).append(nom)
    return [sorted(groupes[f]) for f in sorted(groupes)]


def _arreter_vm(vmware: VMware, vmx: Path) -> str:
    """Arrêt propre (le système s'éteint lui-même) ; arrêt forcé si les outils de la VM ne répondent pas."""
    try:
        vmware.arreter(vmx)
        return "arrêtée"
    except ErreurVMware:
        if vmx not in set(vmware.en_marche()):
            return "arrêtée"
        vmware.arreter(vmx, force=True)
        return "arrêt forcé (pas de réponse à l'arrêt propre)"


def arreter(params: Parametres, lab: str, vmware: VMware | None = None, afficher=print) -> int:
    """Éteint proprement les machines d'un lab, sans suspension : plus rien ne tourne ni n'occupe la mémoire
    du PC, et aucun fichier de mémoire ne reste sur le disque. Renvoie le nombre de machines arrêtées."""
    vmware = vmware or VMware()
    etat = lire_etat(params, lab)
    if etat.get("hyperviseur") == "proxmox":
        raise ErreurLab(f"Le lab {lab} tourne dans Proxmox : forgewright proxmox arreter {etat.get('hote', '<lab hôte>')} "
                        f"{etat.get('fichier', '<topologie>')}")
    if not etat["machines"]:
        raise ErreurLab(f"Le lab {lab} n'est pas déployé.")
    from concurrent.futures import ThreadPoolExecutor

    nombre = 0
    for groupe in groupes_arret(etat):
        allumees = {str(v).lower() for v in vmware.en_marche()}
        a_arreter = []
        for nom in groupe:
            vmx = Path(etat["machines"][nom]["vmx"])
            if not vmx.exists():
                continue
            if str(vmx).lower() in allumees:
                a_arreter.append((nom, vmx))
            elif suspendue(vmx):
                # Reprise puis arrêt propre : jeter la suspension reviendrait à débrancher la machine.
                afficher(f"  {nom} : suspendue, reprise pour l'éteindre proprement")
                vmware.demarrer(vmx, interface=vm_visibles())
                a_arreter.append((nom, vmx))
        if not a_arreter:
            continue
        for nom, _ in a_arreter:
            afficher(f"  > {nom} : arrêt demandé, son système s'éteint...")
        with ThreadPoolExecutor(max_workers=len(a_arreter)) as groupe_taches:
            for (nom, _), resultat in zip(a_arreter, groupe_taches.map(lambda e: _arreter_vm(vmware, e[1]), a_arreter)):
                afficher(f"  {nom} : {resultat}")
                nombre += 1
    allumees = {str(v).lower() for v in vmware.en_marche()}
    for machine in etat["machines"].values():
        vmx = Path(machine["vmx"])
        if not vmx.exists() or str(vmx).lower() in allumees:
            continue
        # Machines d'avant ce réglage : appliqué maintenant qu'elles sont éteintes.
        if _valeur_vmx(vmx, "mainMem.useNamedFile").upper() != "FALSE":
            regler_vmx(vmx, REGLAGES_SOBRIETE)
        # Mot de passe du premier démarrage : lu et effacé en mémoire par la machine, mais toujours écrit dans son
        # .vmx sur le disque du PC. Il est dans le coffre : on le retire du fichier dès que la machine est éteinte.
        VMware.retirer_guestinfo(vmx, ["forgewright.mdp"])
    return nombre


def demarrer(params: Parametres, lab: str, vmware: VMware | None = None, afficher=print) -> int:
    """Rallume les machines d'un lab déployé : pare-feu d'abord, puis annuaire, serveurs et postes."""
    vmware = vmware or VMware()
    etat = lire_etat(params, lab)
    if etat.get("hyperviseur") == "proxmox":
        raise ErreurLab(f"Le lab {lab} tourne dans Proxmox : forgewright proxmox demarrer {etat.get('hote', '<lab hôte>')} "
                        f"{etat.get('fichier', '<topologie>')}")
    if not etat["machines"]:
        raise ErreurLab(f"Le lab {lab} n'est pas déployé.")
    allumees = {str(v).lower() for v in vmware.en_marche()}
    nombre = 0
    for groupe in reversed(groupes_arret(etat)):
        for nom in groupe:
            vmx = Path(etat["machines"][nom]["vmx"])
            if not vmx.exists() or str(vmx).lower() in allumees:
                continue
            vmware.demarrer(vmx, interface=vm_visibles())
            afficher(f"  {nom} : démarrée")
            nombre += 1
    return nombre


def labs_deployes(params: Parametres) -> list[str]:
    return sorted(p.parent.name for p in params.labs.glob("*/etat.json")) if params.labs.exists() else []


# --- Instantanés du lab -----------------------------------------------------------------------------

PREFIXE_INSTANTANE = "forgewright-"
NOM_INSTANTANE = re.compile(r"^[a-z0-9][a-z0-9-]{0,29}$")


def _memoire_vmx(vmx: Path) -> int:
    """Mémoire de la VM en Mo (ligne memsize du .vmx)."""
    trouve = re.search(r'^memsize\s*=\s*"(\d+)"', vmx.read_text(encoding="utf-8", errors="replace"), re.M)
    return int(trouve.group(1)) if trouve else 0


def instantane(params: Parametres, lab: str, nom: str = "initial", vmware: VMware | None = None,
               afficher=print, noms: set[str] | None = None) -> float:
    """Instantané de toutes les machines du lab, avec l'état des rôles. Renvoie la durée en secondes.

    VM allumées : la mémoire est enregistrée (fichier de la taille de la RAM), la restauration
    reprend sans redémarrage. L'espace disque est vérifié avant de commencer."""
    vmware = vmware or VMware()
    if not NOM_INSTANTANE.match(nom):
        raise ErreurLab(f"Nom d'instantané « {nom} » invalide (minuscules, chiffres et tirets, 30 caractères au plus).")
    etat = lire_etat(params, lab)
    if not etat["machines"]:
        raise ErreurLab(f"Le lab {lab} n'est pas déployé.")
    if nom in etat.get("instantanes", {}):
        raise ErreurLab(f"L'instantané « {nom} » existe déjà : forgewright lab supprimer-instantane {lab} {nom}")
    allumees = set(vmware.en_marche())
    machines = {n: Path(m["vmx"]) for n, m in etat["machines"].items() if noms is None or n in noms}
    besoin = sum(_memoire_vmx(vmx) for vmx in machines.values() if vmx in allumees) * 1024**2 + 2 * 1024**3
    libre = shutil.disk_usage(dossier_lab(params, lab)).free
    if libre < besoin:
        raise ErreurLab(f"Espace disque insuffisant : {besoin / 1024**3:.1f} Go nécessaires (mémoire des VM "
                        f"allumées et marge), {libre / 1024**3:.1f} Go libres. Libérer de la place "
                        "(forgewright depot nettoyer, forgewright modele nettoyer) ou éteindre des VM.")
    debut = horloge.secondes()
    # Toutes les VM en même temps : chacune écrit sa mémoire de son côté (7 min en série pour 5 VM).
    from concurrent.futures import ThreadPoolExecutor

    def prendre(element):
        machine, vmx = element
        vmware.prendre_instantane(vmx, PREFIXE_INSTANTANE + nom)
        return machine, vmx in allumees, horloge.secondes() - debut

    with ThreadPoolExecutor(max_workers=len(machines)) as groupe:
        for machine, memoire, ecoule in groupe.map(prendre, machines.items()):
            afficher(f"  {machine} : instantané{' (mémoire comprise)' if memoire else ''} ({ecoule:.0f} s)")
    etat.setdefault("instantanes", {})[nom] = {
        "date": datetime.now().isoformat(timespec="seconds"),
        "roles": {n: list(m.get("roles", [])) for n, m in etat["machines"].items() if n in machines},
    }
    ecrire_etat(params, etat)
    return horloge.secondes() - debut


def restaurer(params: Parametres, lab: str, nom: str = "initial", vmware: VMware | None = None,
              afficher=print) -> float:
    """Remet tout le lab dans l'état de l'instantané (machines et état des rôles). Renvoie la durée."""
    vmware = vmware or VMware()
    etat = lire_etat(params, lab)
    if nom not in etat.get("instantanes", {}):
        disponibles = ", ".join(etat.get("instantanes", {})) or "aucun"
        raise ErreurLab(f"Pas d'instantané « {nom} » pour le lab {lab} (disponibles : {disponibles}).")
    debut = horloge.secondes()
    comprises = etat["instantanes"][nom].get("roles", {})
    for machine, donnees in etat["machines"].items():
        vmx = Path(donnees["vmx"])
        if machine not in comprises:  # machine ajoutée après l'instantané : elle n'en a pas
            afficher(f"  {machine} : pas dans « {nom} », inchangée")
            continue
        afficher(f"  {machine} : retour à « {nom} »")
        vmware.restaurer_instantane(vmx, PREFIXE_INSTANTANE + nom)
        vmware.demarrer(vmx, interface=vm_visibles())  # reprend là où la VM en était (instantané à chaud) ou redémarre
    for machine, roles in etat["instantanes"][nom]["roles"].items():
        if machine in etat["machines"]:
            etat["machines"][machine]["roles"] = list(roles)
    ecrire_etat(params, etat)
    return horloge.secondes() - debut


def supprimer_instantane(params: Parametres, lab: str, nom: str, vmware: VMware | None = None,
                         afficher=print) -> None:
    vmware = vmware or VMware()
    etat = lire_etat(params, lab)
    if nom not in etat.get("instantanes", {}):
        raise ErreurLab(f"Pas d'instantané « {nom} » pour le lab {lab}.")
    comprises = etat["instantanes"][nom].get("roles", {})
    for machine, donnees in etat["machines"].items():
        if machine not in comprises:  # machine ajoutée après l'instantané : rien à supprimer
            continue
        vmx = Path(donnees["vmx"])
        if PREFIXE_INSTANTANE + nom not in vmware.instantanes(vmx):  # déjà supprimé (reprise après échec)
            afficher(f"  {machine} : « {nom} » déjà supprimé")
            continue
        afficher(f"  {machine} : suppression de « {nom} »")
        vmware.supprimer_instantane(vmx, PREFIXE_INSTANTANE + nom)
    del etat["instantanes"][nom]
    ecrire_etat(params, etat)


def etat_lab(params: Parametres, lab: str, vmware: VMware | None = None) -> list[dict]:
    vmware = vmware or VMware()
    etat = lire_etat(params, lab)
    en_marche = set(vmware.en_marche()) if etat["machines"] else set()
    lignes = []
    for nom, machine in etat["machines"].items():
        vmx = Path(machine["vmx"])
        allumee = vmx in en_marche
        vue = ""
        if allumee:
            # Adresse réellement prise, publiée par les VMware Tools de la machine (guestinfo.ip).
            # vmrun getGuestIPAddress échoue sur les VM lancées sans interface : on lit la variable.
            vue = vmware.lire_variable_invite(vmx, "ip")
        lignes.append({"nom": nom, "modele": machine["modele"], "adresse": machine["adresse"], "vue": vue,
                       "existe": vmx.exists(), "allumee": allumee, "pret": machine.get("pret", False)})
    return lignes


def acces(params: Parametres, plan: Plan, vmware: VMware | None = None) -> dict:
    """Ce qu'il faut sur le PC pour ouvrir les services publiés : adresse WAN du pare-feu (vue sur VMnet8),
    noms à résoudre vers elle, certificat de l'AC du lab à approuver."""
    vmware = vmware or VMware()
    etat = lire_etat(params, plan.lab)
    adresse = ""
    for machine in etat["machines"].values():
        vmx = Path(machine["vmx"])
        if machine["modele"] == "opnsense" and vmx in set(vmware.en_marche()):
            adresse = vmware.lire_variable_invite(vmx, "ip")
    return {"adresse": adresse, "noms": [f"{service}.{plan.domaine}" for service, _, _ in plan.publies],
            "ac": fichier_ac(params, plan.lab), "sujet": f"AC ForgeWright {plan.lab}"}


def detruire(params: Parametres, journal: Logger, lab: str, maitre: str | None = None,
             vmware: VMware | None = None, afficher=print) -> int:
    vmware = vmware or VMware()
    etat = lire_etat(params, lab)
    dossier = dossier_lab(params, lab)
    nombre = 0
    for nom, machine in list(etat["machines"].items()):
        vmx = Path(machine["vmx"])
        if vmx.exists():
            vmware.supprimer(vmx, racine_autorisee=params.labs)
            nombre += 1
        afficher(f"  - {nom} : supprimée")
        del etat["machines"][nom]
        ecrire_etat(params, etat)
    if dossier.exists():
        shutil.rmtree(dossier)
    if maitre:
        coffre = Coffre(params.coffre)
        for cle in [c for c in coffre.ouvrir(maitre) if c.startswith(f"labs/{lab}/")]:
            try:
                coffre.supprimer(maitre, cle)
            except ErreurCoffre:  # secret déjà absent
                pass
    journal.info("Lab %s détruit (%d machine(s))", lab, nombre)
    return nombre


# --- Vérification du cloisonnement -------------------------------------------
#
# Des pings lancés depuis l'intérieur de chaque machine (VMware Tools, avec le mot
# de passe du lab) vérifient que la politique de filtrage est réellement appliquée :
# ce qui doit passer passe, ce qui doit être bloqué l'est.

CIBLE_INTERNET = "1.1.1.1"


def ping(vmware: VMware, vmx: Path, systeme: str, utilisateur: str, mot_de_passe: str, cible: str) -> bool:
    if systeme == "windows":
        return vmware.executer_invite(vmx, utilisateur, mot_de_passe, r"C:\Windows\System32\PING.EXE",
                                      "-n", "2", "-w", "2000", cible)
    return vmware.executer_invite(vmx, utilisateur, mot_de_passe, "/bin/ping", "-c", "2", "-W", "2", cible)


def port_joignable(vmware: VMware, vmx: Path, mot_de_passe: str, adresse: str, port: str) -> bool:
    """Depuis une Debian : une connexion TCP s'établit-elle vers adresse:port (en 4 s au plus) ?
    Seule une connexion établie compte : un pare-feu qui bloque peut refuser aussi vite qu'un port fermé."""
    return vmware.executer_invite(vmx, "forgewright", mot_de_passe, "/bin/bash", "-c",
                                  f"timeout 4 bash -c '</dev/tcp/{adresse}/{port}' 2>/dev/null")


def port_temoin(cible: VMPlanifiee | None) -> tuple[str, str]:
    """Port qui écoute sur la cible sans être ouvert par un flux de service : s'il est joignable,
    le pare-feu laisse passer plus que nécessaire."""
    if cible and "ad-foret" in cible.roles:
        return "9389", "services web Active Directory, non ouvert"
    return "22", "SSH, non ouvert"


def verifier(params: Parametres, plan: Plan, maitre: str, vmware: VMware | None = None, afficher=print) -> list[dict]:
    vmware = vmware or VMware()
    etat = lire_etat(params, plan.lab)
    mot_de_passe = Coffre(params.coffre).lire(maitre, secret_admin(plan.lab))
    machines = [vm for vm in plan.vms if vm.modele not in ("opnsense", MODELE_LIBRE) and vm.nom in etat["machines"]]
    resultats = []

    def controle(source: VMPlanifiee, description: str, cible: str, attendu: bool) -> None:
        modele = CATALOGUE[source.modele]
        obtenu = ping(vmware, Path(etat["machines"][source.nom]["vmx"]), modele.systeme,
                      modele.utilisateur, mot_de_passe, cible)
        resultats.append({"source": source.nom, "test": description, "attendu": attendu, "obtenu": obtenu})
        marque = "ok" if obtenu == attendu else "ÉCART"
        afficher(f"  [{marque:^5}] {source.nom:<12} {description:<38} "
                 f"{'passe' if obtenu else 'bloqué'} (attendu : {'passe' if attendu else 'bloqué'})")

    for source in machines:
        if source.passerelle:
            controle(source, f"passerelle {source.passerelle}", source.passerelle, True)
            controle(source, f"Internet ({CIBLE_INTERNET})", CIBLE_INTERNET, True)
        for cible in machines:
            # Windows refuse le ping entrant par défaut : seules les cibles Linux servent de témoin.
            if cible is source or systeme_de(cible.modele) != "linux" or cible.cartes[0].adresse == "dhcp":
                continue
            adresse = cible.cartes[0].adresse.split("/")[0]
            attendu = flux_autorise("base", source.cartes[0].zone, cible.cartes[0].zone)
            controle(source, f"{cible.nom} ({cible.cartes[0].zone}, {adresse})", adresse, attendu)

    # Flux de service : chaque port TCP ouvert passe, et un port témoin vers la même cible reste bloqué.
    par_adresse = {vm.cartes[0].adresse.split("/")[0]: vm for vm in machines}
    temoins = set()
    for source_ip, cible_ip, protocole, port, motif in plan.flux:
        source = par_adresse.get(source_ip)
        if not source or systeme_de(source.modele) != "linux":
            continue
        vmx = Path(etat["machines"][source.nom]["vmx"])
        essais = []
        if "tcp" in protocole and "-" not in port:
            essais.append((port, True, motif.split(" : ", 1)[-1]))
        if (source_ip, cible_ip) not in temoins:
            temoins.add((source_ip, cible_ip))
            port_ferme, libelle_ferme = port_temoin(par_adresse.get(cible_ip))
            essais.append((port_ferme, False, libelle_ferme))
        for numero, attendu, libelle in essais:
            obtenu = port_joignable(vmware, vmx, mot_de_passe, cible_ip, numero)
            cible = par_adresse.get(cible_ip)
            description = f"{cible.nom if cible else cible_ip} port {numero} ({libelle})"
            resultats.append({"source": source.nom, "test": description, "attendu": attendu, "obtenu": obtenu})
            afficher(f"  [{'ok' if obtenu == attendu else 'ÉCART':^5}] {source.nom:<12} {description[:38]:<38} "
                     f"{'passe' if obtenu else 'bloqué'} (attendu : {'passe' if attendu else 'bloqué'})")

    # Services web : la page d'accueil répond sur la machine elle-même.
    for vm in machines:
        if "glpi" in vm.services and systeme_de(vm.modele) == "linux":
            obtenu = vmware.executer_invite(Path(etat["machines"][vm.nom]["vmx"]), "forgewright", mot_de_passe,
                                            "/usr/bin/curl", "-fsS", "-o", "/dev/null", "http://localhost/")
            resultats.append({"source": vm.nom, "test": "GLPI répond", "attendu": True, "obtenu": obtenu})
            afficher(f"  [{'ok' if obtenu else 'ÉCART':^5}] {vm.nom:<12} {'GLPI répond (HTTP)':<38} "
                     f"{'oui' if obtenu else 'non'}")

        if "nextcloud" in vm.services and systeme_de(vm.modele) == "linux":
            obtenu = vmware.executer_invite(Path(etat["machines"][vm.nom]["vmx"]), "forgewright", mot_de_passe, "/bin/sh",
                                            "-c", "curl -fsS http://localhost/status.php | grep -q installed..true")
            resultats.append({"source": vm.nom, "test": "Nextcloud répond", "attendu": True, "obtenu": obtenu})
            afficher(f"  [{'ok' if obtenu else 'ÉCART':^5}] {vm.nom:<12} {'Nextcloud répond (status.php)':<38} "
                     f"{'oui' if obtenu else 'non'}")

    # Publication : depuis ce PC, comme un visiteur d'Internet (pare-feu WAN, NAT, reverse proxy, AC du lab).
    if plan.proxy:
        infos = acces(params, plan, vmware)
        for nom in infos["noms"]:
            statut = requete_https(infos["adresse"], nom, infos["ac"]) if infos["adresse"] else ""
            obtenu = statut[:1] in ("2", "3")
            resultats.append({"source": "PC", "test": f"https://{nom}", "attendu": True, "obtenu": obtenu})
            afficher(f"  [{'ok' if obtenu else 'ÉCART':^5}] {'PC (WAN)':<12} {'https://' + nom:<38} "
                     f"{statut or 'pas de réponse'}")
    return resultats


def requete_https(adresse: str, nom: str, ac: Path, delai: float = 15, port: int = 443) -> str:
    """GET / sur adresse:443 en présentant nom (SNI et Host) ; certificat vérifié avec l'AC du lab seule.
    Renvoie la ligne de statut (« 302 Found »…) ou la raison de l'échec."""
    import socket
    import ssl
    try:
        contexte = ssl.create_default_context(cafile=str(ac))
        contexte.minimum_version = ssl.TLSVersion.TLSv1_2
        with socket.create_connection((adresse, port), timeout=delai) as brut, \
                contexte.wrap_socket(brut, server_hostname=nom) as tls:
            tls.sendall(f"GET / HTTP/1.1\r\nHost: {nom}\r\nConnection: close\r\n\r\n".encode("ascii"))
            ligne = tls.recv(256).split(b"\r\n", 1)[0].decode("latin-1")
        return ligne.split(" ", 1)[1] if ligne.startswith("HTTP/") else f"réponse inattendue : {ligne}"
    except ssl.SSLCertVerificationError as exc:
        return f"certificat refusé : {exc.verify_message}"
    except (OSError, ssl.SSLError) as exc:
        return f"échec : {exc}"
