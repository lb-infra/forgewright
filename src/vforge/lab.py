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
import shutil
import time
from datetime import datetime
from logging import Logger
from pathlib import Path

from vforge.coffre import Coffre, ErreurCoffre, generer_mot_de_passe
from vforge.config import Parametres
from vforge.modeles import CATALOGUE, versions
from vforge.plan import Plan, VMPlanifiee
from vforge.vmware import VMware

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


def reglages_vm(vm: VMPlanifiee, segments_ids: dict[str, str], lab: str = "") -> dict[str, str]:
    """Matériel du clone : mémoire, processeurs, une carte par réseau du plan avec une MAC fixe.

    La première carte garde le modèle de carte du clone (e1000e pour Windows) ; les
    suivantes, ajoutées pour le pare-feu, sont en vmxnet3.
    """
    reglages = {"displayName": vm.nom, "memsize": str(vm.memoire), "numvcpus": str(vm.processeurs)}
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
                 relais: dict[str, str] | None = None) -> dict[str, str]:
    if vm.modele == "opnsense":
        cartes = ";".join(f"{adresse_mac(lab, vm.nom, i)}={c.zone}={c.adresse}"
                          for i, c in enumerate(vm.cartes))
        zones = [c.zone for c in vm.cartes if c.zone != "wan"]
        return {"vforge.cartes": cartes, "vforge.lan": "admin" if "admin" in zones else zones[0],
                "vforge.nom": vm.nom, "vforge.domaine": domaine, "vforge.mdp": mot_de_passe,
                "vforge.regles": next((r.removeprefix("regles-") for r in vm.roles if r.startswith("regles-")), "base"),
                "vforge.relais": ";".join(f"{zone}={serveur}" for zone, serveur in (relais or {}).items())}
    valeurs = {"vforge.nom": vm.nom, "vforge.ip": vm.cartes[0].adresse, "vforge.mdp": mot_de_passe}
    if vm.passerelle:
        valeurs["vforge.passerelle"] = vm.passerelle
    if vm.dns:
        valeurs["vforge.dns"] = vm.dns
    return valeurs


def secret_lab(params: Parametres, maitre: str, lab: str, nom: str) -> str:
    """Mot de passe d'un compte technique du lab (compte de service...), créé au besoin."""
    coffre = Coffre(params.coffre)
    cle = f"labs/{lab}/{nom}"
    if cle in coffre.ouvrir(maitre):
        return coffre.lire(maitre, cle)
    valeur = generer_mot_de_passe()
    coffre.definir(maitre, cle, valeur)
    return valeur


def _paquet(params: Parametres, nom: str, afficher=print) -> Path:
    from vforge import depot
    if nom == "glpi":
        return depot.preparer_glpi(params, afficher=lambda l: afficher(f"  {l}"))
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
    for vm in plan.vms:
        if vm.modele not in CATALOGUE:
            afficher(f"  - {vm.nom} : modèle {vm.modele} pas encore disponible, machine ignorée")
            continue
        deja = etat["machines"].get(vm.nom)
        if deja and Path(deja["vmx"]).exists():
            afficher(f"  = {vm.nom} : déjà déployée")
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
        vmware.definir_guestinfo(clone_vmx, guestinfo_vm(vm, mot_de_passe, plan.lab, plan.domaine, plan.relais))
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
    if any(vm.roles or vm.domaine for vm in plan.vms if vm.modele != "opnsense"):
        afficher("Rôles et services :")
        try:
            roles.appliquer(plan, etat, mot_de_passe, dossier_lab(params, plan.lab), journal, vmware=vmware,
                            afficher=afficher, enregistrer=lambda: ecrire_etat(params, etat),
                            secret=lambda nom: secret_lab(params, maitre, plan.lab, nom),
                            paquet=lambda nom: _paquet(params, nom, afficher))
        except roles.ErreurRole as exc:
            raise ErreurLab(f"{exc} Relancer « vforge lab deployer » reprend là où ça s'est arrêté.") from None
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
            if vmware.lire_variable_invite(Path(etat["machines"][nom]["vmx"]), "vforge.etat") == "pret":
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


def flux_autorise(politique: str, zone_source: str, zone_cible: str) -> bool:
    """Politique « base » du pare-feu VForge."""
    if zone_source == zone_cible or zone_source == "admin":
        return True
    return zone_source == "clients" and zone_cible == "serveurs"


def ping(vmware: VMware, vmx: Path, systeme: str, utilisateur: str, mot_de_passe: str, cible: str) -> bool:
    if systeme == "windows":
        return vmware.executer_invite(vmx, utilisateur, mot_de_passe, r"C:\Windows\System32\PING.EXE",
                                      "-n", "2", "-w", "2000", cible)
    return vmware.executer_invite(vmx, utilisateur, mot_de_passe, "/bin/ping", "-c", "2", "-W", "2", cible)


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

    # Services web : la page d'accueil répond sur la machine elle-même.
    for vm in machines:
        if "glpi" in vm.services and CATALOGUE[vm.modele].systeme == "linux":
            obtenu = vmware.executer_invite(Path(etat["machines"][vm.nom]["vmx"]), "vforge", mot_de_passe,
                                            "/usr/bin/curl", "-fsS", "-o", "/dev/null", "http://localhost/")
            resultats.append({"source": vm.nom, "test": "GLPI répond", "attendu": True, "obtenu": obtenu})
            afficher(f"  [{'ok' if obtenu else 'ÉCART':^5}] {vm.nom:<12} {'GLPI répond (HTTP)':<38} "
                     f"{'oui' if obtenu else 'non'}")
    return resultats
