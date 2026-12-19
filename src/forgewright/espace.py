"""Place occupée par ForgeWright sur le disque, et libération de ce qui ne sert plus.

« forgewright espace » montre poste par poste ce qui occupe la place (modèles, labs, dépôt d'ISO, journaux) et ce qui
peut partir sans rien casser. « forgewright espace --liberer » fait le ménage sûr en une fois :
- anciennes versions de modèles qu'aucun clone n'utilise, et paquets compressés de ces anciennes versions ;
- un seul exemplaire par modèle : modèle inutilisé depuis 30 jours compressé, paquet en double supprimé ;
- ISO retéléchargeables dont le modèle est construit (jamais les ISO Windows, à refournir à la main) ;
- journaux et captures d'écran de plus de JOURS_JOURNAUX jours (le journal général du mois est gardé) ;
- mémoire des labs suspendus (.vmem, .vmss) : les machines sont reprises puis éteintes proprement.
Les labs eux-mêmes ne sont jamais détruits automatiquement : la commande indique comment le faire.
"""

from __future__ import annotations

import shutil
import time
from logging import Logger
from pathlib import Path

from forgewright import depot, modeles
from forgewright.config import Parametres

JOURS_JOURNAUX = 14
FICHIERS_MEMOIRE = ("*.vmem", "*.vmss")


def taille(chemin: Path) -> int:
    if not chemin.exists():
        return 0
    if chemin.is_file():
        return chemin.stat().st_size
    total = 0
    for f in chemin.rglob("*"):
        try:
            if f.is_file():
                total += f.stat().st_size
        except OSError:  # fichier verrouillé ou disparu entre-temps
            pass
    return total


def _anciens_journaux(params: Parametres, jours: int = JOURS_JOURNAUX) -> list[Path]:
    if not params.journaux.exists():
        return []
    limite = time.time() - jours * 86400
    anciens = []
    for element in params.journaux.iterdir():
        if element.name.startswith(("forgewright-", "vforge-")) or element.name == "virtio":  # journal général (et celui
            # d'avant le changement de nom), pilotes en cache
            continue
        try:
            if element.stat().st_mtime < limite:
                anciens.append(element)
        except OSError:
            pass
    return anciens


def bilan(params: Parametres, en_marche: set[str] | None = None) -> dict:
    """Ce qui occupe la place, et ce qui est récupérable sans rien casser (tailles en octets)."""
    from forgewright import lab as labs

    lignes = []
    from forgewright import paquets

    # Modèles : version actuelle gardée, anciennes versions inutilisées récupérables ; un seul exemplaire par
    # version : forme prête inutilisée depuis JOURS_AVANT_COMPRESSION jours compressée, paquet en double supprimé.
    plan = {(c["modele"], c["version"].name): c for c in paquets.compressibles(params)}
    for modele in modeles.CATALOGUE.values():
        construites = modeles.versions(params, modele)
        if not construites:
            continue
        anciennes = [v for v in construites[:-1] if not modeles.clones_dependants(params, v)]
        recup, details, actions = sum(taille(v) for v in anciennes), [], []
        if anciennes:
            details.append(f"{len(anciennes)} ancienne(s) inutilisée(s)")
            actions.append("forgewright modele nettoyer --appliquer")
        for v in construites:
            c = plan.get((modele.nom, v.name))
            if not c or v in anciennes or c["action"] == "garder":
                continue
            if c["action"] == "doublon":
                recup += c["taille_paquet"]
                details.append("paquet en double")
            else:
                estime = c["taille_paquet"] or int(c["taille"] * (0.75 if modele.systeme == "windows" else 0.5))
                recup += c["taille"] - (0 if c["taille_paquet"] else estime)
                details.append(f"inutilisée depuis {paquets.JOURS_AVANT_COMPRESSION} jours, compressible")
            actions.append(f"forgewright modele compresser {modele.nom} --jours {paquets.JOURS_AVANT_COMPRESSION} --appliquer")
        lignes.append({"categorie": "Modèles", "nom": modele.nom, "taille": sum(taille(v) for v in construites),
                       "recuperable": recup,
                       "detail": f"version {construites[-1].name} prête" + "".join(f", {d}" for d in details),
                       "action": " ; ".join(dict.fromkeys(actions))})
    for modele in modeles.CATALOGUE.values():
        compresses = paquets.paquets(params, modele)
        if compresses:
            lignes.append({"categorie": "Modèles compressés", "nom": modele.nom,
                           "taille": sum(taille(p) for p in compresses), "recuperable": 0,
                           "detail": f"paquet {compresses[-1].name} (forgewright modele fiche {modele.nom})", "action": ""})
    # Labs : taille, état, mémoire laissée sur le disque par une suspension.
    en_marche = en_marche or set()
    for nom in labs.labs_deployes(params):
        etat = labs.lire_etat(params, nom)
        dossier = labs.dossier_lab(params, nom)
        if etat.get("hyperviseur") == "proxmox":
            lignes.append({"categorie": "Labs", "nom": nom, "taille": taille(dossier), "recuperable": 0,
                           "detail": "dans Proxmox (la place est prise sur l'hôte Proxmox)", "action": ""})
            continue
        vmx = [Path(m["vmx"]) for m in etat["machines"].values() if m.get("vmx")]
        allumees = sum(str(v).lower() in en_marche for v in vmx)
        suspendues = [v for v in vmx if str(v).lower() not in en_marche and labs.suspendue(v)]
        memoire = sum(taille(f) for v in suspendues for motif in FICHIERS_MEMOIRE for f in v.parent.glob(motif))
        if allumees:
            detail = f"{allumees} machine(s) allumée(s) sur {len(vmx)}"
        elif suspendues:
            detail = f"{len(suspendues)} machine(s) suspendue(s) : mémoire sur le disque"
        else:
            detail = f"{len(vmx)} machine(s) éteinte(s)"
        action = f"forgewright lab arreter {nom}" if allumees or suspendues else ""
        lignes.append({"categorie": "Labs", "nom": nom, "taille": taille(dossier), "recuperable": memoire,
                       "detail": detail, "action": action, "detruire": f"forgewright lab detruire {nom}"})
    # Dossiers de labs sans état : clones d'essai, ou journaux et certificat d'un lab Proxmox (ses machines sont
    # dans Proxmox). Signalés seulement ; un dossier vide n'est pas listé.
    for dossier in sorted(params.labs.iterdir()) if params.labs.exists() else []:
        if not dossier.is_dir() or (dossier / "etat.json").exists() or not any(dossier.iterdir()):
            continue
        if dossier.name == "_essais":
            detail, action = "clones d'essai de modèles", "forgewright essais nettoyer"
        elif any(dossier.rglob("*.vmx")):
            detail, action = "machines sans état de lab (reste d'un déploiement interrompu)", ""
        else:
            detail, action = "journaux de rôles et certificat (lab Proxmox : machines dans Proxmox)", ""
        lignes.append({"categorie": "Labs", "nom": dossier.name, "taille": taille(dossier), "recuperable": 0,
                       "detail": detail, "action": action})
    # Dépôt d'ISO et de paquets.
    elements = depot.a_nettoyer(params)
    total_depot = taille(params.racine / "depot")
    if total_depot:
        recuperable = sum(e["taille"] for e in elements if e["supprimable"])
        lignes.append({"categorie": "Dépôt", "nom": "ISO et paquets", "taille": total_depot,
                       "recuperable": recuperable, "detail": f"{len(elements)} élément(s) examiné(s)",
                       "action": "forgewright depot nettoyer --appliquer" if recuperable else ""})
    # Journaux et captures.
    anciens = _anciens_journaux(params)
    if params.journaux.exists():
        lignes.append({"categorie": "Journaux", "nom": "journaux et captures", "taille": taille(params.journaux),
                       "recuperable": sum(taille(a) for a in anciens),
                       "detail": f"{len(anciens)} élément(s) de plus de {JOURS_JOURNAUX} jours",
                       "action": "forgewright espace --liberer" if anciens else ""})
    disque = shutil.disk_usage(params.racine if params.racine.exists() else Path.home())
    return {"lignes": lignes, "total": sum(l["taille"] for l in lignes),
            "recuperable": sum(l["recuperable"] for l in lignes),
            "disque_total": disque.total, "disque_libre": disque.free}


def liberer(params: Parametres, journal: Logger, vmware=None, afficher=print, convertir=None) -> int:
    """Ménage sûr (voir l'en-tête du module). Renvoie la place réellement libérée en octets."""
    from forgewright import lab as labs
    from forgewright import paquets

    avant = shutil.disk_usage(params.racine).free
    afficher("Anciennes versions des modèles :")
    for modele in modeles.CATALOGUE.values():
        modeles.nettoyer(params, journal, modele, appliquer=True, afficher=lambda l: afficher(f"  {modele.nom} {l.strip()}"))
    afficher(f"Un seul exemplaire par modèle (compression des modèles inutilisés depuis "
             f"{paquets.JOURS_AVANT_COMPRESSION} jours, paquets en double) :")
    for modele in modeles.CATALOGUE.values():
        paquets.nettoyer_anciens(params, journal, modele, afficher=afficher)
    paquets.compresser(params, journal, appliquer=True, afficher=afficher, **({"convertir": convertir} if convertir else {}))
    afficher("Dépôt :")
    elements = [e for e in depot.a_nettoyer(params) if e["supprimable"]]
    for e in elements:
        afficher(f"  {e['chemin'].name} : supprimé ({e['raison']})")
    depot.nettoyer(params, elements)
    if not elements:
        afficher("  rien à supprimer")
    afficher(f"Journaux et captures de plus de {JOURS_JOURNAUX} jours :")
    anciens = _anciens_journaux(params)
    for element in anciens:
        if element.is_dir():
            shutil.rmtree(element, ignore_errors=True)
        else:
            element.unlink(missing_ok=True)
    afficher(f"  {len(anciens)} élément(s) supprimé(s)")
    # Labs suspendus : la mémoire sur le disque disparaît quand la machine est éteinte proprement.
    a_eteindre = []
    for nom in labs.labs_deployes(params):
        etat = labs.lire_etat(params, nom)
        if etat.get("hyperviseur") != "proxmox" and any(
                labs.suspendue(Path(m["vmx"])) for m in etat["machines"].values() if m.get("vmx")):
            a_eteindre.append(nom)
    if a_eteindre:
        from forgewright.vmware import VMware

        vmware = vmware or VMware()
        for nom in a_eteindre:
            afficher(f"Lab {nom} suspendu : reprise puis arrêt propre")
            labs.arreter(params, nom, vmware=vmware, afficher=afficher)
    libere = max(0, shutil.disk_usage(params.racine).free - avant)
    journal.info("Espace : %.1f Go libérés", libere / 1024**3)
    return libere
