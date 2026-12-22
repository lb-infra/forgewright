"""Actions sur plusieurs VM à la fois : tout un projet, ou toutes les VM que ForgeWright gère (fin de séance).

« Point de départ » : instantané de toute une infra (ou d'une VM seule), pris à la fin de sa création et refait après
chaque modification réussie. « Revenir au départ » y ramène tout le projet, pour refaire un TP autant de fois que
l'on veut. Les VM créées sans ForgeWright n'en ont pas : elles ne sont jamais ramenées en arrière.

Une VM ou une infra qui échoue n'arrête pas les autres : les échecs sont donnés à la fin.
"""

from __future__ import annotations

from datetime import datetime

from forgewright import projets
from forgewright.config import Parametres


class ErreurSeance(Exception):
    pass


def _module(hyperviseur: str):
    from forgewright import lab as labs
    from forgewright import virtualbox_lab as vl
    return labs if hyperviseur == "vmware" else vl


def _pour_chacun(dedans: dict, sur_lab, sur_adoptee, afficher) -> int:
    nombre, echecs = 0, []
    taches = [(l["nom"], sur_lab, l) for l in dedans["labs"] if l["machines"]]
    taches += [(v["nom"], sur_adoptee, v) for v in dedans["adoptees"]] if sur_adoptee else []
    for nom, action, element in taches:
        try:
            nombre += action(element)
        except Exception as exc:  # noqa: BLE001 - les autres continuent, l'échec est rappelé à la fin
            afficher(f"  ! {nom} : {exc}")
            echecs.append(f"{nom} : {exc}")
    if echecs:
        raise ErreurSeance(" ; ".join(echecs))
    return nombre


def _allumees(params: Parametres, hyperviseurs: set[str]) -> set[tuple[str, str]]:
    """VM en marche : {(hyperviseur, identifiant en minuscules)}, pour ne toucher qu'aux VM adoptées concernées."""
    from forgewright import adoption
    return {(h, v["ref"].lower()) for h in hyperviseurs for v in adoption.inventaire(params, h) if v["allumee"]}


def arreter(params: Parametres, dedans: dict, afficher=print) -> int:
    from forgewright import actions_vm

    marche = _allumees(params, {v["hyperviseur"] for v in dedans["adoptees"]}) if dedans["adoptees"] else set()

    def une(vm: dict) -> int:
        if (vm["hyperviseur"], vm["ref"].lower()) not in marche:
            return 0
        actions_vm.arreter(actions_vm.trouver(params, f"@{vm['hyperviseur']}", vm["ref"]), afficher)
        return 1
    return _pour_chacun(dedans, lambda l: _module(l["hyperviseur"]).arreter(params, l["nom"], afficher=afficher), une, afficher)


def demarrer(params: Parametres, dedans: dict, afficher=print) -> int:
    from forgewright import actions_vm

    marche = _allumees(params, {v["hyperviseur"] for v in dedans["adoptees"]}) if dedans["adoptees"] else set()

    def une(vm: dict) -> int:
        if (vm["hyperviseur"], vm["ref"].lower()) in marche:
            return 0
        actions_vm.demarrer(actions_vm.trouver(params, f"@{vm['hyperviseur']}", vm["ref"]), afficher)
        return 1
    return _pour_chacun(dedans, lambda l: _module(l["hyperviseur"]).demarrer(params, l["nom"], afficher=afficher), une, afficher)


def tout(params: Parametres) -> dict:
    """Toutes les infras et toutes les VM adoptées, tous projets confondus."""
    from forgewright import adoption, catalogue
    return {"labs": catalogue.labs(params), "adoptees": adoption.adoptees(params)}


# Point de départ -------------------------------------------------------------------------------------

def depart(params: Parametres, hyperviseur: str, lab: str) -> str:
    """Date du point de départ de cette infra (« 21/12 à 18:40 »), ou une chaîne vide. Un point de départ pris avant
    l'ajout d'une VM ne compte plus : y revenir remettrait le pare-feu dans un état où cette VM n'existe pas."""
    etat = _module(hyperviseur).lire_etat(params, lab)
    note = etat.get("instantanes", {}).get(etat.get("depart", ""))
    if note and any(n not in note["roles"] and m["modele"] != "libre" for n, m in etat["machines"].items()):
        return ""
    return f"{datetime.fromisoformat(note['date']):%d/%m à %H:%M}" if note else ""


def poser_depart(params: Parametres, hyperviseur: str, lab: str, afficher=print, automatique: bool = False) -> None:
    """Prend le nouveau point de départ, puis seulement efface l'ancien : il y en a toujours un d'utilisable.

    automatique (fin d'une création) : les VM installées à la main depuis un ISO n'y sont pas, leur système n'est
    pas encore là. Elles y entrent quand l'utilisateur refait lui-même le point de départ."""
    module = _module(hyperviseur)
    etat = module.lire_etat(params, lab)
    noms = {n for n, m in etat["machines"].items() if not (automatique and m["modele"] == "libre")}
    if not noms:
        return
    ancien = etat.get("depart", "")
    nouveau = f"depart-{datetime.now():%m%d-%H%M%S%f}"
    afficher(f"Point de départ de {lab} (instantané de {len(noms)} VM)...")
    module.instantane(params, lab, nouveau, afficher=afficher, noms=noms)
    etat = module.lire_etat(params, lab)
    etat["depart"] = nouveau
    module.ecrire_etat(params, etat)
    if ancien in etat.get("instantanes", {}):
        module.supprimer_instantane(params, lab, ancien, afficher=lambda _: None)
    if hyperviseur == "virtualbox":
        module.effacer_departs_perdus(params, lab)
    afficher(f"Point de départ de {lab} prêt.")


def poser_departs(params: Parametres, dedans: dict, afficher=print) -> int:
    def un(lab: dict) -> int:
        poser_depart(params, lab["hyperviseur"], lab["nom"], afficher)
        return 1
    return _pour_chacun(dedans, un, None, afficher)


def revenir(params: Parametres, dedans: dict, afficher=print) -> int:
    """Ramène chaque infra à son point de départ : tout ce qui a été fait depuis dans ces VM est perdu."""
    if not any(depart(params, l["hyperviseur"], l["nom"]) for l in dedans["labs"]):
        raise ErreurSeance("aucun point de départ dans ce projet")

    def un(lab: dict) -> int:
        module = _module(lab["hyperviseur"])
        if not depart(params, lab["hyperviseur"], lab["nom"]):
            afficher(f"  = {lab['nom']} : pas de point de départ, inchangée")
            return 0
        afficher(f"{lab['nom']} : retour au point de départ")
        module.restaurer(params, lab["nom"], module.lire_etat(params, lab["nom"])["depart"], afficher=afficher)
        return 1
    return _pour_chacun(dedans, un, None, afficher)


def contenu(params: Parametres, projet: str) -> dict:
    """Contenu d'un projet donné par son identifiant ou son nom ; « sans-projet » pour les VM non rangées."""
    if projets.slug(projet) == "sans-projet":
        return projets.contenu(params, projets.SANS)
    identifiant = projet if projets.existe(params, projet) else projets.par_nom(params, projet)
    if identifiant is None:
        raise ErreurSeance(f"projet inconnu : {projet} (forgewright projet liste)")
    return projets.contenu(params, identifiant)
