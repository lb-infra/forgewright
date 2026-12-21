"""VM de l'hyperviseur créées sans ForgeWright, et celles que l'utilisateur a choisi de gérer avec lui (« adopter »).

Adopter une VM, c'est seulement la noter dans adoptees.json : elle n'est ni modifiée, ni déplacée, ni renommée.
ForgeWright peut alors la démarrer, l'arrêter, ouvrir son écran, prendre un instantané ou la supprimer, sans jamais
toucher à sa configuration interne. Les VM d'un même dossier de la bibliothèque VMware, ou d'un même groupe
VirtualBox, s'adoptent ensemble et s'affichent comme une petite infra au nom du dossier.
"""

from __future__ import annotations

import json
from pathlib import Path

from forgewright.config import Parametres

FICHIER = "adoptees.json"


def _lire(params: Parametres) -> list[dict]:
    try:
        donnees = json.loads((params.racine / FICHIER).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [v for v in donnees if isinstance(v, dict) and v.get("ref") and v.get("hyperviseur")]


def _ecrire(params: Parametres, liste: list[dict]) -> None:
    params.racine.mkdir(parents=True, exist_ok=True)
    (params.racine / FICHIER).write_text(json.dumps(liste, indent=2, ensure_ascii=False), encoding="utf-8")


def adoptees(params: Parametres, hyperviseur: str | None = None) -> list[dict]:
    """[{hyperviseur, ref, nom, groupe}] : ref est le fichier .vmx (VMware) ou l'identifiant (VirtualBox)."""
    return [v for v in _lire(params) if hyperviseur in (None, v["hyperviseur"])]


def adopter(params: Parametres, hyperviseur: str, refs: list[str]) -> list[dict]:
    """Seules des VM réellement présentes dans l'hyperviseur peuvent être adoptées (jamais un chemin arbitraire)."""
    connues = {v["ref"]: v for v in autres(params, hyperviseur)}
    nouvelles = []
    for ref in refs:
        if ref not in connues:
            raise ValueError("VM introuvable dans l'hyperviseur (ou déjà gérée par ForgeWright)")
        nouvelles.append({"hyperviseur": hyperviseur, "ref": ref, "nom": connues[ref]["nom"],
                          "groupe": connues[ref]["groupe"]})
    _ecrire(params, _lire(params) + nouvelles)
    return nouvelles


def relacher(params: Parametres, hyperviseur: str, refs: list[str]) -> None:
    """Oublie des VM adoptées ; elles restent intactes dans l'hyperviseur."""
    _ecrire(params, [v for v in _lire(params) if not (v["hyperviseur"] == hyperviseur and v["ref"] in refs)])


# Inventaire de l'hyperviseur -----------------------------------------------------------------------------

def inventaire(params: Parametres, hyperviseur: str) -> list[dict]:
    """Toutes les VM connues de l'hyperviseur : [{ref, nom, groupe, allumee}]."""
    return _virtualbox() if hyperviseur == "virtualbox" else _vmware()


def _virtualbox() -> list[dict]:
    from forgewright.virtualbox import VirtualBox

    vbox = VirtualBox()
    marche = set(vbox.en_marche())
    return [{"ref": uuid, "nom": nom, "groupe": None, "allumee": nom in marche} for uuid, nom in vbox.vms_uuid().items()]


def _groupe_virtualbox(uuid: str) -> str:
    from forgewright.virtualbox import ErreurVirtualBox, VirtualBox

    try:
        groupes = VirtualBox().machine(uuid).get("groups", "/")
    except ErreurVirtualBox:
        return ""
    return groupes.split(",")[0].strip("/").split("/")[-1]


def _vmware() -> list[dict]:
    from forgewright.bibliotheque import Bibliotheque, chemin_par_defaut
    from forgewright.vmware import VMware

    marche = {str(v).lower(): v for v in VMware().en_marche()}
    fichier = chemin_par_defaut()
    liste, vues = [], set()
    if fichier.exists():
        brut = fichier.read_bytes()
        try:
            texte = brut.decode("utf-8")
        except UnicodeDecodeError:
            texte = brut.decode("windows-1252", errors="replace")
        for vm in Bibliotheque(texte).machines():
            if vm["ref"].lower() in vues or not Path(vm["ref"]).is_file():
                continue
            vues.add(vm["ref"].lower())
            liste.append({**vm, "allumee": vm["ref"].lower() in marche})
    for cle, vmx in marche.items():   # VM en marche jamais ouverte dans la bibliothèque
        if cle not in vues:
            liste.append({"ref": str(vmx), "nom": vmx.stem, "groupe": "", "allumee": True})
    return liste


def autres(params: Parametres, hyperviseur: str) -> list[dict]:
    """VM de l'hyperviseur que ForgeWright n'a pas créées (ni labs, ni modèles) et qui ne sont pas déjà adoptées."""
    deja = {v["ref"].lower() for v in adoptees(params, hyperviseur)}
    if hyperviseur == "virtualbox":
        from forgewright import virtualbox_lab as vl
        siennes = {m["vm"] for lab in vl.labs_deployes(params) for m in vl.lire_etat(params, lab)["machines"].values()}
        liste = [v for v in inventaire(params, hyperviseur) if v["nom"] not in siennes
                 and not v["nom"].lower().startswith("forgewright-") and v["ref"].lower() not in deja]
        for vm in liste:
            vm["groupe"] = _groupe_virtualbox(vm["ref"])
        return liste
    racine = str(params.racine.resolve()).replace("\\", "/").lower().rstrip("/") + "/"
    return [v for v in inventaire(params, hyperviseur) if v["ref"].lower() not in deja
            and not v["ref"].replace("\\", "/").lower().startswith(racine)
            and not str(Path(v["ref"]).resolve()).replace("\\", "/").lower().startswith(racine)]
