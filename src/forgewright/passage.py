"""« Ouvrir depuis ce PC » : un site du projet (GLPI, Nextcloud) ouvert dans le navigateur, à travers le pare-feu.

Le réseau d'un projet n'est pas joignable depuis le PC. Deux portes à la suite, sous VirtualBox :
1. le pare-feu renvoie les ports web de son WAN vers la machine (même réglage que la publication HTTPS). Il ne se lit
   qu'au démarrage d'OPNsense : une nouvelle cible demande donc un redémarrage du pare-feu, une seule fois ;
2. VirtualBox renvoie un port de 127.0.0.1 vers ce WAN. Ouvert et fermé à chaud ; rien n'est joignable du réseau du PC.
Fermer retire la seconde porte : la première ne mène plus nulle part, et rouvrir est immédiat.

Une seule cible à la fois par projet : le pare-feu n'a qu'une adresse WAN. État gardé dans etat["passage"] :
{"machine", "cible" (adresse réglée dans le pare-feu), "port" (sur ce PC), "ouvert"}.
"""

from __future__ import annotations

import http.client
import time

from forgewright import horloge
from forgewright.config import Parametres

REGLE = "forgewright-pc"
SITES = {"glpi": "GLPI", "nextcloud": "Nextcloud"}
DELAI_SITE = 240


def _adresse(machine: dict) -> str:
    return str(machine.get("adresse", "")).split("/")[0]


def site(etat: dict, machine: str) -> str:
    """Service web de la machine que l'on peut ouvrir depuis ce PC ; "" si ce n'est pas prévu."""
    m = etat.get("machines", {}).get(machine)
    plan = etat.get("plan", {})
    if (not m or plan.get("proxy") or m.get("port_web") or _adresse(m) in ("", "dhcp", "-")
            or pare_feu(etat) is None or m.get("segment") in ("nat", "pont")):
        return ""
    return next((s for s in SITES if s in plan.get("vms", {}).get(machine, {}).get("services", [])), "")


def pare_feu(etat: dict) -> str | None:
    return next((n for n, m in etat.get("machines", {}).items() if m.get("modele") == "opnsense"), None)


def adresse(etat: dict, machine: str) -> str:
    """http://127.0.0.1:<port> si l'accès à cette machine est ouvert, sinon ""."""
    p = etat.get("passage") or {}
    if p.get("ouvert") and p.get("machine") == machine and p.get("cible") == _adresse(etat["machines"].get(machine, {})):
        return f"http://127.0.0.1:{p['port']}"
    return ""


def pret(etat: dict, machine: str) -> bool:
    """Le pare-feu mène déjà à cette machine : ouvrir ne demande pas de le redémarrer."""
    return bool((etat.get("passage") or {}).get("cible")) and etat["passage"]["cible"] == _adresse(etat["machines"][machine])


def regles_nat(vbox, vm: str) -> set[str]:
    """Noms des redirections déjà posées sur les cartes NAT d'une VM."""
    return {v.split(",", 1)[0] for c, v in vbox.machine(vm).items() if c.startswith("Forwarding(")}


def retirer_porte(vbox, vm: str) -> None:
    if REGLE in regles_nat(vbox, vm):
        _rediriger(vbox, vm, "delete", REGLE)


def oublier(vbox, etat: dict, machine: str) -> None:
    """Machine supprimée : la porte sur ce PC part avec elle. À appeler avant de la retirer de l'état."""
    if (etat.get("passage") or {}).get("machine") == machine:
        if etat["passage"].get("ouvert"):
            retirer_porte(vbox, etat["machines"][pare_feu(etat)]["vm"])
        etat["passage"] = {}


def _rediriger(vbox, vm: str, *regle: str) -> None:
    if vm in vbox.en_marche():
        vbox.vbox("controlvm", vm, "natpf1", *regle)
    else:
        vbox.regler(vm, "--natpf1", *regle)


def _repond(port: int) -> bool:
    """Réponse du site lui-même. Une erreur du serveur (5xx) veut dire qu'il démarre encore."""
    connexion = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connexion.request("GET", "/")
        return connexion.getresponse().status < 500
    except (OSError, http.client.HTTPException):
        return False
    finally:
        connexion.close()


def ouvrir(params: Parametres, maitre: str, lab: str, machine: str, vbox=None, afficher=print) -> str:
    from forgewright import virtualbox_lab as vl
    from forgewright.lab import ErreurLab
    from forgewright.reglages import vm_visibles
    from forgewright.virtualbox import VirtualBox
    from forgewright.virtualbox_modifications import redemarrer

    etat = vl.lire_etat(params, lab)
    service = site(etat, machine)
    if not service:
        raise ErreurLab(f"{machine} : pas de site à ouvrir depuis ce PC (GLPI ou Nextcloud, dans une zone du pare-feu, "
                        "sous VirtualBox et sans reverse proxy).")
    vl.verifier_vmware_arrete()
    vbox = vbox or VirtualBox()
    nom_pf, cible = pare_feu(etat), _adresse(etat["machines"][machine])
    vm_pf, vm = etat["machines"][nom_pf]["vm"], etat["machines"][machine]["vm"]
    ancien = etat.get("passage") or {}

    afficher(f"[étape 1/3] {nom_pf} : passage vers {SITES[service]} ({cible})")
    if vm not in vbox.en_marche():
        vbox.demarrer(vm, visible=vm_visibles())
        afficher(f"  {machine} : démarrée")
    if not pret(etat, machine):
        if ancien.get("ouvert"):
            afficher(f"  L'accès à {ancien['machine']} se ferme : un seul site à la fois par projet")
        retirer_porte(vbox, vm_pf)
        generation = etat.get("generation_pare_feu", 1) + 1
        afficher(f"  {nom_pf} redémarre avec sa nouvelle règle (1 à 2 min)")
        etat["machines"][nom_pf]["pret"] = False
        # Les autres valeurs (zones, flux, relais) sont restées dans la VM : seules ces deux-là changent.
        redemarrer(vbox, vm_pf, [], {"publication": f"{cible}|", "generation": str(generation)})
        etat["generation_pare_feu"] = generation
        etat["passage"] = {"machine": machine, "cible": "", "port": 0, "ouvert": False}
        vl.ecrire_etat(params, etat)
        vl.attendre_prets(vbox, etat, [nom_pf], afficher, delai=600)
        etat["passage"]["cible"] = cible
        vl.ecrire_etat(params, etat)
    elif vm_pf not in vbox.en_marche():
        vbox.demarrer(vm_pf, visible=vm_visibles())
        afficher(f"  {nom_pf} : démarré")
    else:
        afficher("  Déjà en place : pas de redémarrage")

    afficher("[étape 2/3] Ouverture sur ce PC seulement (127.0.0.1)")
    if service == "nextcloud":   # Nextcloud refuse les adresses qu'il ne connaît pas
        mot_de_passe = vl.mot_de_passe_lab(params, maitre, lab, examen=False)
        vl.attendre_reponse(vbox, etat, [machine], mot_de_passe, afficher)
        if not vl.lancer(vbox, etat["machines"][machine], mot_de_passe, "/usr/bin/sudo", "-u", "www-data", "php",
                         "/var/www/nextcloud/occ", "config:system:set", "trusted_domains", "9", "--value=127.0.0.1"):
            raise ErreurLab(f"{machine} : adresse de ce PC refusée par Nextcloud.")
    retirer_porte(vbox, vm_pf)
    port = vl.ports_web(params, prefere=ancien.get("port", 0))
    _rediriger(vbox, vm_pf, f"{REGLE},tcp,127.0.0.1,{port},,80")
    etat["passage"] = {"machine": machine, "cible": cible, "port": port, "ouvert": True}
    vl.ecrire_etat(params, etat)

    afficher(f"[étape 3/3] {SITES[service]} : attente de sa réponse")
    limite = horloge.secondes() + DELAI_SITE
    while not _repond(port):
        if horloge.secondes() > limite:
            fermer(params, lab, machine, vbox, lambda t: None)
            raise ErreurLab(f"{SITES[service]} ne répond pas à travers {nom_pf} après {DELAI_SITE // 60} min : accès refermé. "
                            f"Ouvre l'écran de {machine} pour voir si elle a bien démarré, puis réessaie.")
        time.sleep(5)
    afficher(f"{SITES[service]} est ouvert : http://127.0.0.1:{port}")
    return f"http://127.0.0.1:{port}"


def fermer(params: Parametres, lab: str, machine: str = "", vbox=None, afficher=print) -> None:
    from forgewright import virtualbox_lab as vl
    from forgewright.virtualbox import VirtualBox

    etat = vl.lire_etat(params, lab)
    p = etat.get("passage") or {}
    if not p.get("ouvert") or (machine and p.get("machine") != machine):
        afficher("Cet accès est déjà fermé.")
        return
    retirer_porte(vbox or VirtualBox(), etat["machines"][pare_feu(etat)]["vm"])
    p["ouvert"] = False
    vl.ecrire_etat(params, etat)
    afficher(f"Accès à {p['machine']} fermé : plus rien ne passe depuis ce PC.")
