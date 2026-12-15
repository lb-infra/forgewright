"""Déploiement, état et destruction d'un lab.

Le déploiement suit le plan (vforge.plan) : un clone lié par machine, branché
sur le segment LAN de sa zone, configuré par guestinfo (nom, adresse, mot de
passe), puis démarré. Chaque machine signale elle-même qu'elle est prête
(guestinfo.vforge.etat), sans passer par le réseau.

L'état du lab est noté dans labs/<lab>/etat.json, comme l'état de Terraform :
un deuxième déploiement ne recrée que ce qui manque, et la destruction ne
touche qu'aux machines que VForge a créées pour ce lab.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import time
from datetime import datetime
from logging import Logger
from pathlib import Path

from vforge.coffre import Coffre, ErreurCoffre, generer_mot_de_passe
from vforge.config import Parametres
from vforge.modeles import CATALOGUE, versions
from vforge.plan import Plan, VMPlanifiee, flux_autorise
from vforge.vmware import ErreurVMware, VMware

DELAI_PRET = 1800  # secondes accordées à chaque machine pour son premier démarrage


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
    version de VForge, profil changé) : arrêt propre, réglage, redémarrage. Renvoie True si elle a été ajustée."""
    voulus = {"memsize": str(vm.memoire), "numvcpus": str(vm.processeurs)}
    actuels = {cle: _valeur_vmx(vmx, cle) for cle in voulus}
    if actuels == voulus:
        return False
    afficher(f"  ~ {vm.nom} : {actuels['memsize']} -> {vm.memoire} Mo, {actuels['numvcpus']} -> {vm.processeurs} "
             "vCPU (arrêt propre, réglage, redémarrage)")
    if allumee:
        vmware.arreter(vmx)
    regler_vmx(vmx, voulus)
    vmware.demarrer(vmx)
    return True


def reglages_vm(vm: VMPlanifiee, segments_ids: dict[str, str], lab: str = "") -> dict[str, str]:
    """Matériel du clone : mémoire, processeurs, une carte par réseau du plan avec une MAC fixe.

    La première carte garde le modèle de carte du clone (e1000e pour Windows) ; les
    suivantes, ajoutées pour le pare-feu, sont en vmxnet3.
    """
    reglages = {"displayName": vm.nom, "memsize": str(vm.memoire), "numvcpus": str(vm.processeurs)}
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
        if carte.reseau == "nat":
            reglages[f"{prefixe}.connectionType"] = "nat"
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
        return {"vforge.cartes": cartes, "vforge.lan": "admin" if "admin" in zones else zones[0],
                "vforge.nom": vm.nom, "vforge.domaine": domaine, "vforge.mdp": mot_de_passe,
                "vforge.regles": next((r.removeprefix("regles-") for r in vm.roles if r.startswith("regles-")), "base"),
                "vforge.relais": ";".join(f"{zone}={serveur}" for zone, serveur in (relais or {}).items()),
                # « proxy|cible:port,... » : redirection 80/443 du WAN vers le proxy, flux proxy -> cibles
                "vforge.publication": (f"{plan.proxy}|" + ",".join(f"{ip}:{port}" for _, ip, port in plan.publies))
                                      if plan and plan.proxy else "",
                # « source|destination|protocole|port|motif;... » : flux de service entre zones
                "vforge.flux": ";".join("|".join(f) for f in plan.flux) if plan else ""}
    valeurs = {"vforge.nom": vm.nom, "vforge.ip": vm.cartes[0].adresse, "vforge.mdp": mot_de_passe}
    if vm.passerelle:
        valeurs["vforge.passerelle"] = vm.passerelle
    if vm.dns:
        valeurs["vforge.dns"] = vm.dns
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
    return dossier_lab(params, lab) / f"ac-vforge-{lab}.crt"


def autorite(params: Parametres, maitre: str, lab: str, domaine: str) -> tuple[str, str]:
    """AC du lab : clé et certificat dans le coffre ; certificat (public) aussi dans le dossier du lab,
    pour être approuvé sur le PC (voir « vforge lab acces »)."""
    from vforge import pki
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
    from vforge import depot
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
    for vm in plan.vms:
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
                vmware.demarrer(Path(deja["vmx"]))
                afficher(f"  = {vm.nom} : déjà déployée, rallumée")
            continue
        construites = versions(params, CATALOGUE[vm.modele])
        if not construites:
            raise ErreurLab(f"Modèle {vm.modele} pas encore construit : vforge modele preparer {vm.modele}")
        modele_vmx = construites[-1] / f"{vm.modele}.vmx"
        clone_vmx = dossier_lab(params, plan.lab) / vm.nom / f"{vm.nom}.vmx"
        if clone_vmx.parent.exists():  # reste d'un déploiement interrompu
            shutil.rmtree(clone_vmx.parent)
        debut = time.monotonic()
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
        afficher(f"  + {vm.nom} : clone de {vm.modele} {construites[-1].name} ({time.monotonic() - debut:.1f} s)")
        a_demarrer.append(vm.nom)

    for nom in a_demarrer:
        vmware.demarrer(Path(etat["machines"][nom]["vmx"]))
        afficher(f"  > {nom} : démarrée")

    attendre_prets(vmware, etat, a_demarrer, afficher)
    ecrire_etat(params, etat)

    from vforge import roles
    if any(vm.roles or vm.domaine or vm.services for vm in plan.vms if vm.modele != "opnsense"):
        afficher("Rôles et services :")
        try:
            roles.appliquer(plan, etat, mot_de_passe, dossier_lab(params, plan.lab), journal, vmware=vmware,
                            **parametres_roles(params, maitre, plan, etat, afficher))
        except roles.ErreurRole as exc:
            raise ErreurLab(f"{exc} Relancer « vforge lab deployer » reprend là où ça s'est arrêté.") from None
    # Plan déployé, pour comparer avec une version modifiée du fichier (vforge lab plan-modif).
    from vforge.modifications import resume_plan
    etat["plan"] = resume_plan(plan)
    ecrire_etat(params, etat)
    return etat


def attendre_prets(vmware: VMware, etat: dict, noms: list[str], afficher=print, delai: int = DELAI_PRET) -> None:
    """Attend que chaque machine signale la fin de son premier démarrage."""
    if not noms:
        return
    afficher("Premier démarrage des machines (Windows : quelques minutes) :")
    restantes = set(noms)
    debut = time.monotonic()
    prochain = debut + 60
    while restantes:
        for nom in sorted(restantes):
            signal = vmware.lire_variable_invite(Path(etat["machines"][nom]["vmx"]), "vforge.etat")
            if signal.startswith("erreur"):
                raise ErreurLab(f"{nom} signale une erreur au premier démarrage : {signal[6:].strip(' :')}"
                                f" (détails : vforge lab diagnostic {etat['lab']} {nom})")
            if signal == "pret":
                etat["machines"][nom]["pret"] = True
                restantes.discard(nom)
                afficher(f"  ok {nom} prête ({time.monotonic() - debut:.0f} s)")
        if not restantes:
            break
        if time.monotonic() - debut > delai:
            raise ErreurLab(f"Machines pas prêtes après {delai // 60} min : {', '.join(sorted(restantes))}")
        if time.monotonic() >= prochain:
            afficher(f"  ... en attente : {', '.join(sorted(restantes))} ({time.monotonic() - debut:.0f} s)")
            prochain += 60
        time.sleep(10)


COMMANDES_DIAGNOSTIC = {
    "opnsense": "dmesg -a; echo; echo '=== premier démarrage VForge'; cat /var/log/vforge-premier-demarrage.log;"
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
    afficher(f"  état signalé (guestinfo vforge.etat) : {vmware.lire_variable_invite(vmx, 'vforge.etat') or 'rien'}")
    afficher(f"  adresse vue par les VMware Tools : {vmware.lire_variable_invite(vmx, 'ip') or 'aucune'}")
    commande = COMMANDES_DIAGNOSTIC.get(modele.systeme)
    if not commande:
        afficher("  (Windows : les journaux des rôles sont déjà dans le dossier du lab)")
        return []
    utilisateur = "root" if modele.systeme == "opnsense" else "vforge"
    mot_de_passe = Coffre(params.coffre).lire(maitre, secret_admin(lab))
    dossier = dossier_lab(params, lab) / nom
    horodatage = datetime.now().strftime("%Y%m%d-%H%M%S")
    if not vmware.executer_invite(vmx, utilisateur, mot_de_passe, "/bin/sh", "-c",
                                  f"( {commande} ) > /tmp/vforge-diagnostic.txt 2>&1", delai=120):
        afficher(f"  connexion refusée pour {utilisateur} avec le mot de passe du lab : la configuration du premier"
                 " démarrage n'a pas été écrite (le mot de passe est appliqué en dernier).")
        return []
    fichiers = []
    for source, cible in (("/tmp/vforge-diagnostic.txt", f"diagnostic-{horodatage}.txt"),
                          ("/conf/config.xml", f"config-{horodatage}.xml")):
        if source == "/conf/config.xml" and modele.systeme != "opnsense":
            continue
        if vmware.copier_depuis_invite(vmx, utilisateur, mot_de_passe, source, dossier / cible):
            fichiers.append(dossier / cible)
            afficher(f"  {dossier / cible}")
    return fichiers


# --- Instantanés du lab -----------------------------------------------------------------------------

PREFIXE_INSTANTANE = "vforge-"
NOM_INSTANTANE = re.compile(r"^[a-z0-9][a-z0-9-]{0,29}$")


def _memoire_vmx(vmx: Path) -> int:
    """Mémoire de la VM en Mo (ligne memsize du .vmx)."""
    trouve = re.search(r'^memsize\s*=\s*"(\d+)"', vmx.read_text(encoding="utf-8", errors="replace"), re.M)
    return int(trouve.group(1)) if trouve else 0


def instantane(params: Parametres, lab: str, nom: str = "initial", vmware: VMware | None = None,
               afficher=print) -> float:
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
        raise ErreurLab(f"L'instantané « {nom} » existe déjà : vforge lab supprimer-instantane {lab} {nom}")
    allumees = set(vmware.en_marche())
    machines = {n: Path(m["vmx"]) for n, m in etat["machines"].items()}
    besoin = sum(_memoire_vmx(vmx) for vmx in machines.values() if vmx in allumees) * 1024**2 + 2 * 1024**3
    libre = shutil.disk_usage(dossier_lab(params, lab)).free
    if libre < besoin:
        raise ErreurLab(f"Espace disque insuffisant : {besoin / 1024**3:.1f} Go nécessaires (mémoire des VM "
                        f"allumées et marge), {libre / 1024**3:.1f} Go libres. Libérer de la place "
                        "(vforge depot nettoyer, vforge modele nettoyer) ou éteindre des VM.")
    debut = time.monotonic()
    # Toutes les VM en même temps : chacune écrit sa mémoire de son côté (7 min en série pour 5 VM).
    from concurrent.futures import ThreadPoolExecutor

    def prendre(element):
        machine, vmx = element
        vmware.prendre_instantane(vmx, PREFIXE_INSTANTANE + nom)
        return machine, vmx in allumees, time.monotonic() - debut

    with ThreadPoolExecutor(max_workers=len(machines)) as groupe:
        for machine, memoire, ecoule in groupe.map(prendre, machines.items()):
            afficher(f"  {machine} : instantané{' (mémoire comprise)' if memoire else ''} ({ecoule:.0f} s)")
    etat.setdefault("instantanes", {})[nom] = {
        "date": datetime.now().isoformat(timespec="seconds"),
        "roles": {n: list(m.get("roles", [])) for n, m in etat["machines"].items()},
    }
    ecrire_etat(params, etat)
    return time.monotonic() - debut


def restaurer(params: Parametres, lab: str, nom: str = "initial", vmware: VMware | None = None,
              afficher=print) -> float:
    """Remet tout le lab dans l'état de l'instantané (machines et état des rôles). Renvoie la durée."""
    vmware = vmware or VMware()
    etat = lire_etat(params, lab)
    if nom not in etat.get("instantanes", {}):
        disponibles = ", ".join(etat.get("instantanes", {})) or "aucun"
        raise ErreurLab(f"Pas d'instantané « {nom} » pour le lab {lab} (disponibles : {disponibles}).")
    debut = time.monotonic()
    comprises = etat["instantanes"][nom].get("roles", {})
    for machine, donnees in etat["machines"].items():
        vmx = Path(donnees["vmx"])
        if machine not in comprises:  # machine ajoutée après l'instantané : elle n'en a pas
            afficher(f"  {machine} : ajoutée après « {nom} », inchangée")
            continue
        afficher(f"  {machine} : retour à « {nom} »")
        vmware.restaurer_instantane(vmx, PREFIXE_INSTANTANE + nom)
        vmware.demarrer(vmx)  # reprend là où la VM en était (instantané à chaud) ou redémarre
    for machine, roles in etat["instantanes"][nom]["roles"].items():
        if machine in etat["machines"]:
            etat["machines"][machine]["roles"] = list(roles)
    ecrire_etat(params, etat)
    return time.monotonic() - debut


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
        if CATALOGUE[machine["modele"]].systeme == "opnsense" and vmx in set(vmware.en_marche()):
            adresse = vmware.lire_variable_invite(vmx, "ip")
    return {"adresse": adresse, "noms": [f"{service}.{plan.domaine}" for service, _, _ in plan.publies],
            "ac": fichier_ac(params, plan.lab), "sujet": f"AC VForge {plan.lab}"}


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
    return vmware.executer_invite(vmx, "vforge", mot_de_passe, "/bin/bash", "-c",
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
    machines = [vm for vm in plan.vms if vm.modele != "opnsense" and vm.nom in etat["machines"]]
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
            if cible is source or CATALOGUE[cible.modele].systeme != "linux" or cible.cartes[0].adresse == "dhcp":
                continue
            adresse = cible.cartes[0].adresse.split("/")[0]
            attendu = flux_autorise("base", source.cartes[0].zone, cible.cartes[0].zone)
            controle(source, f"{cible.nom} ({cible.cartes[0].zone}, {adresse})", adresse, attendu)

    # Flux de service : chaque port TCP ouvert passe, et un port témoin vers la même cible reste bloqué.
    par_adresse = {vm.cartes[0].adresse.split("/")[0]: vm for vm in machines}
    temoins = set()
    for source_ip, cible_ip, protocole, port, motif in plan.flux:
        source = par_adresse.get(source_ip)
        if not source or CATALOGUE[source.modele].systeme != "linux":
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
        if "glpi" in vm.services and CATALOGUE[vm.modele].systeme == "linux":
            obtenu = vmware.executer_invite(Path(etat["machines"][vm.nom]["vmx"]), "vforge", mot_de_passe,
                                            "/usr/bin/curl", "-fsS", "-o", "/dev/null", "http://localhost/")
            resultats.append({"source": vm.nom, "test": "GLPI répond", "attendu": True, "obtenu": obtenu})
            afficher(f"  [{'ok' if obtenu else 'ÉCART':^5}] {vm.nom:<12} {'GLPI répond (HTTP)':<38} "
                     f"{'oui' if obtenu else 'non'}")

        if "nextcloud" in vm.services and CATALOGUE[vm.modele].systeme == "linux":
            obtenu = vmware.executer_invite(Path(etat["machines"][vm.nom]["vmx"]), "vforge", mot_de_passe, "/bin/sh",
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
        with socket.create_connection((adresse, port), timeout=delai) as brut, \
                contexte.wrap_socket(brut, server_hostname=nom) as tls:
            tls.sendall(f"GET / HTTP/1.1\r\nHost: {nom}\r\nConnection: close\r\n\r\n".encode("ascii"))
            ligne = tls.recv(256).split(b"\r\n", 1)[0].decode("latin-1")
        return ligne.split(" ", 1)[1] if ligne.startswith("HTTP/") else f"réponse inattendue : {ligne}"
    except ssl.SSLCertVerificationError as exc:
        return f"certificat refusé : {exc.verify_message}"
    except (OSError, ssl.SSLError) as exc:
        return f"échec : {exc}"
