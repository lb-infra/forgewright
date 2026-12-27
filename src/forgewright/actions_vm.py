"""Actions sur une seule VM : démarrer, arrêter, ouvrir l'écran, prendre un instantané, supprimer.

Deux sortes de VM, désignées de la même façon par « forgewright machine <action> <lab> <machine> » :
- une machine d'un lab déployé par ForgeWright : nom du lab, nom de la machine ;
- une VM adoptée (créée à la main dans l'hyperviseur, voir adoption.py) : @vmware ou @virtualbox, puis son
  identifiant (fichier .vmx ou identifiant VirtualBox) ou son nom. ForgeWright ne touche jamais à l'intérieur
  de ces VM : ni compte, ni commande, ni réglage.

Chaque action annonce ce qu'elle fait avant de le faire : le journal n'est jamais vide pendant une attente.
"""

from __future__ import annotations

import os
import subprocess
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from forgewright.processus import SANS_FENETRE
from forgewright import horloge
from forgewright.config import Parametres
from forgewright.reglages import vm_visibles

DELAI_ARRET = 180
ACTIONS = ("demarrer", "arreter", "console", "instantane", "supprimer", "reparer", "ouvrir", "fermer")


class ErreurAction(Exception):
    pass


@dataclass(frozen=True)
class Cible:
    hyperviseur: str
    nom: str           # nom affiché
    ref: str           # chemin du .vmx (VMware) ou nom de la VM (VirtualBox)
    lab: str = ""      # vide pour une VM adoptée


def trouver(params: Parametres, lab: str, machine: str) -> Cible:
    from forgewright import lab as labs
    from forgewright import virtualbox_lab as vl

    if lab.startswith("@"):
        return _adoptee(params, lab[1:], machine)
    for hyperviseur, module, cle in (("vmware", labs, "vmx"), ("virtualbox", vl, "vm")):
        machines = module.lire_etat(params, lab).get("machines", {})
        nom = next((n for n in machines if n.upper() == machine.upper()), None)
        if nom and machines[nom].get(cle):
            return Cible(hyperviseur, nom, machines[nom][cle], lab)
    raise ErreurAction(f"Machine {machine} absente du lab {lab} (lab non déployé ?)")


def _adoptee(params: Parametres, hyperviseur: str, machine: str) -> Cible:
    from forgewright import adoption

    vm = next((v for v in adoption.adoptees(params, hyperviseur) if machine in (v["ref"], v["nom"])), None)
    if vm is None:
        raise ErreurAction(f"VM {machine} : pas gérée avec ForgeWright (à adopter d'abord)")
    if hyperviseur == "vmware":
        if not Path(vm["ref"]).is_file():
            raise ErreurAction(f"{vm['nom']} n'existe plus dans VMware")
        return Cible("vmware", vm["nom"], vm["ref"])
    from forgewright.virtualbox import VirtualBox
    nom = VirtualBox().vms_uuid().get(vm["ref"])
    if nom is None:
        raise ErreurAction(f"{vm['nom']} n'existe plus dans VirtualBox")
    return Cible("virtualbox", nom, nom)


def _patienter(action, message, afficher) -> None:
    """Exécute action() et affiche message toutes les 15 s tant qu'elle n'est pas finie."""
    fini = threading.Event()
    debut = horloge.secondes()

    def battre() -> None:
        while not fini.wait(15):
            afficher(f"  ... {message} ({horloge.secondes() - debut:.0f} s)")

    threading.Thread(target=battre, daemon=True).start()
    try:
        action()
    finally:
        fini.set()


def demarrer(cible: Cible, afficher=print) -> None:
    afficher(f"Démarrage de {cible.nom}...")
    if cible.hyperviseur == "vmware":
        from forgewright.vmware import VMware
        VMware().demarrer(Path(cible.ref), interface=vm_visibles())
    else:
        from forgewright.constructeur_virtualbox import verifier_vmware_arrete
        from forgewright.virtualbox import VirtualBox
        verifier_vmware_arrete()   # un seul hyperviseur à la fois : message clair plutôt qu'une VM figée
        VirtualBox().demarrer(cible.ref, visible=vm_visibles())
    afficher(f"{cible.nom} démarrée.")


def arreter(cible: Cible, afficher=print) -> None:
    """Arrêt propre (comme un appui court sur le bouton), forcé seulement si le système ne répond pas."""
    afficher(f"Arrêt de {cible.nom} demandé : son système s'éteint proprement (jusqu'à {DELAI_ARRET // 60} min)...")
    if cible.hyperviseur == "vmware":
        from forgewright.lab import _arreter_vm
        from forgewright.vmware import VMware
        resultat = []
        _patienter(lambda: resultat.append(_arreter_vm(VMware(), Path(cible.ref))), f"{cible.nom} s'éteint encore", afficher)
        afficher(f"{cible.nom} : {resultat[0]}.")
        return
    from forgewright.virtualbox import VirtualBox
    vbox = VirtualBox()
    vbox.arreter(cible.ref, afficher=afficher)
    vbox.attendre_arret(cible.ref, DELAI_ARRET, eteindre_ensuite=True, afficher=afficher, insister=True)
    afficher(f"{cible.nom} arrêtée.")


def console(cible: Cible, afficher=print) -> None:
    from forgewright import fenetre as fenetres

    afficher(f"Ouverture de l'écran de {cible.nom}...")
    if cible.hyperviseur == "vmware":
        if hasattr(os, "startfile"):
            os.startfile(cible.ref)  # noqa: S606 (.vmx associé à VMware Workstation)
        else:
            subprocess.Popen(["vmware", cible.ref], **SANS_FENETRE)  # noqa: S603,S607
        fenetres.montrer(lambda titre: "VMware Workstation" in titre, attente=10)
        afficher(f"Écran de {cible.nom} ouvert dans VMware Workstation.")
        return
    from forgewright.virtualbox import VirtualBox
    vbox = VirtualBox()
    ecran = lambda titre: fenetres.ecran_virtualbox(titre, cible.ref if cible.lab else cible.nom)  # noqa: E731
    if fenetres.montrer(ecran):   # déjà ouvert, peut-être derrière les autres fenêtres ou réduit
        afficher(f"Écran de {cible.nom} ramené au premier plan.")
        return
    if cible.ref not in vbox.en_marche():
        vbox.demarrer(cible.ref, visible=True)
    else:
        # Fenêtre rattachée à la VM en marche (mode « separate ») ; une VM lancée en arrière-plan
        # (« headless ») n'a pas d'écran à rattacher : la rallumer avec les fenêtres affichées.
        dossier = Path(vbox.vboxmanage).parent
        fenetre = next((dossier / n for n in ("VirtualBoxVM.exe", "VirtualBoxVM", "VirtualBox.exe", "VirtualBox")
                        if (dossier / n).exists()), None)
        if fenetre is None:
            raise ErreurAction("Programme d'affichage de VirtualBox introuvable : ouvrir la VM depuis le gestionnaire.")
        subprocess.Popen([str(fenetre), "--startvm", cible.ref, "--separate"],  # noqa: S603
                         **SANS_FENETRE)
    fenetres.montrer(ecran, attente=15)
    afficher(f"Écran de {cible.nom} ouvert dans VirtualBox.")


def instantane(cible: Cible, afficher=print) -> str:
    """Instantané d'une VM, visible et restaurable dans l'hyperviseur (gestionnaire d'instantanés)."""
    nom = f"manuel-{datetime.now():%Y%m%d-%H%M%S}"
    afficher(f"Instantané « {nom} » de {cible.nom}...")
    if cible.hyperviseur == "vmware":
        from forgewright.vmware import VMware
        _patienter(lambda: VMware().prendre_instantane(Path(cible.ref), nom), "instantané en cours", afficher)
    else:
        from forgewright.virtualbox import VirtualBox
        vbox = VirtualBox()
        allumee = cible.ref in vbox.en_marche()   # jamais à chaud : voir virtualbox_lab.photographier
        if allumee:
            afficher(f"{cible.nom} s'éteint proprement, elle sera rallumée juste après.")
            vbox.arreter(cible.ref, afficher=afficher)
            vbox.attendre_arret(cible.ref, DELAI_ARRET, afficher=afficher, insister=True)
        try:
            vbox.prendre_instantane_eteinte(cible.ref, nom)
        finally:
            if allumee:
                vbox.demarrer(cible.ref, visible=vm_visibles())
    afficher(f"Instantané « {nom} » pris. Pour y revenir : gestionnaire d'instantanés de "
             f"{'VMware' if cible.hyperviseur == 'vmware' else 'VirtualBox'}.")
    return nom


def supprimer(params: Parametres, cible: Cible, afficher=print) -> None:
    """Supprime la VM et ses disques. Machine d'un lab : refusé si une autre en dépend, et retirée de l'infrastructure."""
    if cible.lab:
        _retirer_du_lab(params, cible, afficher)
        return
    from forgewright import adoption
    afficher(f"Suppression de {cible.nom} et de ses disques...")
    ref = _effacer(cible, None)
    adoption.relacher(params, cible.hyperviseur, [ref])
    afficher(f"{cible.nom} supprimée.")


def reparer(params: Parametres, cible: Cible, afficher=print) -> None:
    """VM d'une infra que VirtualBox n'affiche plus alors que ses fichiers sont là ; aucun fichier n'est effacé."""
    if cible.hyperviseur != "virtualbox" or not cible.lab:
        raise ErreurAction("Réparation prévue seulement pour les VM d'une infra VirtualBox.")
    from forgewright.virtualbox import VirtualBox
    from forgewright.virtualbox_lab import dossier_lab
    afficher(f"Recherche de ce qui empêche VirtualBox d'ouvrir {cible.nom}...")
    VirtualBox().reparer(cible.ref, dossier_lab(params, cible.lab), afficher=afficher)
    afficher(f"{cible.nom} est de nouveau utilisable.")


def _effacer(cible: Cible, racine: Path | None) -> str:
    """Efface la VM ; renvoie son identifiant d'adoption (relevé avant l'effacement)."""
    if cible.hyperviseur == "vmware":
        from forgewright.vmware import VMware
        VMware().supprimer(Path(cible.ref), racine_autorisee=racine)
        return cible.ref
    from forgewright.virtualbox import VirtualBox
    vbox = VirtualBox()
    ref = next((u for u, n in vbox.vms_uuid().items() if n == cible.ref), cible.ref)
    vbox.supprimer(cible.ref)
    return ref


def _retirer_du_lab(params: Parametres, cible: Cible, afficher) -> None:
    from forgewright import assistant
    from forgewright import lab as labs
    from forgewright import virtualbox_lab as vl
    from forgewright.modifications import _depend_de
    from forgewright.topologie import charger

    module = labs if cible.hyperviseur == "vmware" else vl
    etat = module.lire_etat(params, cible.lab)
    if etat["machines"][cible.nom]["modele"] == "opnsense":
        raise ErreurAction("Le pare-feu relie toutes les zones : pour l'enlever, supprimer l'infra entière.")
    if len(etat["machines"]) == 1:   # avec un pare-feu, il peut rester seul : on y ajoute ensuite d'autres VM
        raise ErreurAction(f"{cible.nom} est la dernière machine : supprimer l'infra {cible.lab} entière.")
    vms = etat.get("plan", {}).get("vms", {})
    dependants = [n for n, vm in vms.items() if cible.nom in vms and n != cible.nom and _depend_de(vm, vms[cible.nom])]
    if dependants:
        raise ErreurAction(f"{cible.nom} est utilisée par {', '.join(dependants)} : les supprimer d'abord.")
    if assistant.existe(params, cible.lab):
        # Le fichier de l'infrastructure suit ; s'il devenait invalide, rien n'est supprimé.
        fichier = assistant.chemin(params, cible.lab)
        avant = fichier.read_text(encoding="utf-8")
        donnees = assistant.lire(params, cible.lab)
        assistant.retirer_machine(donnees, cible.nom)
        assistant.ecrire(params, donnees, assistant.description(params, cible.lab))
        erreurs = charger(fichier)[1]
        if erreurs:
            fichier.write_text(avant, encoding="utf-8")
            raise ErreurAction(f"Suppression impossible : {' ; '.join(erreurs)}")
    else:
        avant, fichier = None, None
    afficher(f"Suppression de {cible.nom} et de ses disques...")
    try:
        _effacer(cible, params.labs)
    except Exception:
        if fichier:
            fichier.write_text(avant, encoding="utf-8")
        raise
    if cible.hyperviseur == "virtualbox":
        from forgewright import passage
        from forgewright.virtualbox import VirtualBox
        passage.oublier(VirtualBox(), etat, cible.nom)
    del etat["machines"][cible.nom]
    # Flux et publications gardés dans le plan mémorisé : la prochaine modification les verra en trop et
    # nettoiera les règles du pare-feu.
    vms.pop(cible.nom, None)
    module.ecrire_etat(params, etat)
    afficher(f"{cible.nom} supprimée de l'infra {cible.lab}.")
