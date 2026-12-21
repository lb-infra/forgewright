"""Catalogue de l'interface : hyperviseurs présents, modèles construits, infrastructures prêtes à déployer.

Tout est lu sur le disque ou calculé depuis les fichiers de topologie : rien n'est modifié, sauf par
`copier_infra`, qui recopie un exemple dans le dossier des infrastructures de l'utilisateur avant un
déploiement (le lab garde ainsi un fichier stable, que l'on peut modifier, même après une mise à jour
de ForgeWright qui remplace les exemples livrés).
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path

from forgewright.config import Parametres
from forgewright.modeles import CATALOGUE
from forgewright.topologie import EXEMPLES, Topologie, charger, noms_services

HYPERVISEURS = {"vmware": "VMware Workstation", "virtualbox": "VirtualBox", "proxmox": "Proxmox VE"}
# Hyperviseurs pilotés depuis l'interface. Proxmox se pilote en ligne de commande (serveur distant à relier).
LOCAUX = ("vmware", "virtualbox")


def dossier_infras(params: Parametres) -> Path:
    """Infrastructures de l'utilisateur : exemples recopiés avant déploiement, fichiers écrits à la main."""
    return params.racine / "infras"


@dataclass
class Infra:
    fichier: Path
    origine: str                       # « exemple » (livré avec ForgeWright) ou « perso » (dossier infras)
    topo: Topologie | None
    erreurs: list[str]
    description: str = ""
    commandes: list[str] = field(default_factory=list)   # lignes de commande citées en tête du fichier

    @property
    def nom(self) -> str:
        return self.fichier.stem

    @property
    def lab(self) -> str:
        return self.topo.lab if self.topo else self.nom

    @property
    def modification(self) -> bool:
        """État cible d'un sujet de modification (« -modif ») : s'applique à un lab déjà déployé."""
        return self.nom.endswith("-modif")

    @property
    def proxmox(self) -> bool:
        """Lab prévu pour Proxmox VE (exemples pve-*) : déployé avec « forgewright proxmox deployer »."""
        return self.nom.startswith("pve-")


def _entete(fichier: Path) -> tuple[str, list[str]]:
    """Commentaires en tête du fichier : la description, et à part les commandes qu'ils citent."""
    texte, commandes = [], []
    for ligne in fichier.read_text(encoding="utf-8").splitlines():
        if not ligne.startswith("#"):
            break
        contenu = ligne.lstrip("#").strip()
        if contenu.startswith("forgewright "):
            commandes.append(contenu.split("  (")[0].strip())
        elif contenu and not contenu.startswith(("Vérification :", "Après déploiement :", "Infrastructure décrite avec")):
            texte.append(contenu)
    return " ".join(texte), commandes


def lire_infra(fichier: Path, origine: str) -> Infra:
    topo, erreurs = charger(fichier)
    description, commandes = _entete(fichier)
    return Infra(fichier, origine, topo, erreurs, description, commandes)


def infras(params: Parametres) -> list[Infra]:
    """Infrastructures de l'utilisateur d'abord, puis les exemples livrés qu'il n'a pas déjà recopiés."""
    liste: list[Infra] = []
    perso = dossier_infras(params)
    if perso.is_dir():
        liste += [lire_infra(f, "perso") for f in sorted(perso.glob("*.yml"))]
    deja = {i.nom for i in liste}
    liste += [lire_infra(f, "exemple") for f in sorted(EXEMPLES.glob("*.yml")) if f.stem not in deja]
    return liste


def trouver(params: Parametres, nom: str) -> Infra:
    for infra in infras(params):
        if infra.nom == nom:
            return infra
    raise ValueError(f"infrastructure inconnue : {nom}")


def copier_infra(params: Parametres, infra: Infra) -> Path:
    """Fichier à déployer : un exemple est recopié (avec son CSV d'utilisateurs) dans le dossier infras.

    Une copie déjà présente n'est jamais écrasée : elle peut avoir été modifiée par l'utilisateur.
    """
    if infra.origine == "perso":
        return infra.fichier
    cible_dossier = dossier_infras(params)
    cible_dossier.mkdir(parents=True, exist_ok=True)
    cible = cible_dossier / infra.fichier.name
    if not cible.exists():
        shutil.copy2(infra.fichier, cible)
    if infra.topo and infra.topo.utilisateurs:
        csv = infra.fichier.parent / infra.topo.utilisateurs   # chemin rendu absolu au chargement
        if csv.is_file() and not (cible_dossier / csv.name).exists():
            shutil.copy2(csv, cible_dossier / csv.name)   # le fichier de topologie le cite par son seul nom
    return cible


# Hyperviseurs et modèles -------------------------------------------------------------------------

def hyperviseurs() -> dict[str, dict]:
    """Présence de chaque hyperviseur sur ce PC (aucune VM n'est touchée)."""
    from forgewright.diagnostic import trouver_vmrun
    from forgewright.virtualbox import trouver_vboxmanage

    vmrun = trouver_vmrun()
    vboxmanage = trouver_vboxmanage()
    return {
        "vmware": {"present": bool(vmrun), "detail": str(vmrun) if vmrun else
                   "non installé (VMware Workstation Pro, gratuit, sur le site de Broadcom)"},
        "virtualbox": {"present": bool(vboxmanage), "detail": str(vboxmanage) if vboxmanage else
                       "non installé (Oracle VirtualBox 7, libre et gratuit, sur virtualbox.org)"},
        "proxmox": {"present": False, "detail": "serveur distant, piloté en ligne de commande (forgewright proxmox ...)"},
    }


def modeles(params: Parametres) -> list[dict]:
    """Chaque modèle de VM : description, ISO présent, version construite pour VMware et pour VirtualBox."""
    from forgewright import constructeur_virtualbox as cv
    from forgewright import paquets
    from forgewright.modeles import ErreurModele, disponible, trouver_iso

    liste = []
    for modele in CATALOGUE.values():
        try:
            iso = trouver_iso(params, modele).name
        except ErreurModele:
            iso = ""
        etat = paquets.etat(params, modele)
        version_vbox = cv.version_courante(params, modele.nom)
        liste.append({
            "nom": modele.nom, "description": modele.description, "systeme": modele.systeme, "iso": iso,
            "iso_auto": modele.systeme in ("linux", "opnsense"),   # téléchargé et vérifié automatiquement
            "reglages": list(modele.reglages),
            "vmware": {"pret": disponible(params, modele), "etat": etat["etat"],
                       "taille": etat["taille_pretes"] + etat["taille_paquets"]},
            "virtualbox": {"pris_en_charge": modele.nom in cv.MODELES_PRIS_EN_CHARGE, "pret": bool(version_vbox),
                           "version": version_vbox.name if version_vbox else ""},
        })
    return liste


def modeles_prets(params: Parametres, hyperviseur: str) -> set[str]:
    from forgewright import constructeur_virtualbox as cv
    from forgewright.modeles import disponible

    if hyperviseur == "virtualbox":
        return {m for m in cv.MODELES_PRIS_EN_CHARGE if cv.version_courante(params, m)}
    return {m.nom for m in CATALOGUE.values() if disponible(params, m)}


def compatibilite(params: Parametres, infra: Infra, hyperviseur: str,
                  prets: set[str] | None = None) -> tuple[bool, list[str]]:
    """L'infrastructure peut-elle être déployée tout de suite sur cet hyperviseur ? Et sinon pourquoi."""
    from forgewright import plan as plans
    from forgewright.plan import MODELE_PARE_FEU

    if infra.erreurs or not infra.topo:
        return False, ["fichier de topologie invalide"]
    if infra.modification:
        return False, ["sujet de modification : s'applique à un lab déjà déployé (forgewright lab appliquer)"]
    if infra.proxmox:
        return hyperviseur == "proxmox", ([] if hyperviseur == "proxmox" else ["lab prévu pour Proxmox VE"])
    if hyperviseur == "proxmox":
        return False, ["Proxmox VE : déploiement en ligne de commande (forgewright proxmox deployer)"]
    prets = modeles_prets(params, hyperviseur) if prets is None else prets
    plan = plans.planifier(infra.topo, prets)
    raisons = []
    if hyperviseur == "virtualbox":
        from forgewright import virtualbox_lab as vl
        raisons += vl.refus(plan)
    voulus = sorted({vm.modele for vm in plan.vms})
    for modele in voulus:
        if modele in prets:
            continue
        if hyperviseur == "virtualbox" and modele == MODELE_PARE_FEU:
            continue   # sous VirtualBox, un lab sans modèle OPNsense est déployé sans pare-feu (zones isolées)
        if not any(modele in r for r in raisons):
            raisons.append(f"modèle {modele} à construire d'abord")
    return not raisons, raisons


def resume(infra: Infra) -> dict:
    """Zones, machines et services d'une infrastructure, pour les cartes du catalogue."""
    if not infra.topo:
        return {"zones": [], "machines": [], "services": []}
    topo = infra.topo
    machines = [{"nom": m.nom, "modele": m.modele, "zone": m.zone, "adresse": topo.adresse(m),
                 "roles": list(m.roles), "services": noms_services(m)} for m in topo.machines]
    services = sorted({s for m in machines for s in m["services"]} | {r for m in machines for r in m["roles"]})
    zones = [{"nom": z, "vlan": zone.vlan, "reseau": f"10.{topo.site.id}.{zone.vlan}.0/24"} for z, zone in topo.zones.items()]
    return {"zones": zones, "machines": machines, "services": services}


# Labs déployés -----------------------------------------------------------------------------------

def _fichier(etat: dict) -> str:
    """Topologie d'un lab déployé : le chemin enregistré, ou l'exemple livré du même nom s'il a été déplacé
    (avant la 2.4.0, les exemples étaient dans le dossier exemples du dépôt)."""
    from forgewright.topologie import resoudre
    return str(resoudre(etat["fichier"])) if etat.get("fichier") else ""


def labs(params: Parametres) -> list[dict]:
    """Labs déployés sous VMware et sous VirtualBox, avec leur fichier de topologie."""
    from forgewright import lab
    from forgewright import virtualbox_lab as vl

    liste = []
    for hyperviseur, module in (("vmware", lab), ("virtualbox", vl)):
        for nom in module.labs_deployes(params):
            etat = module.lire_etat(params, nom)
            machines = etat.get("machines", {})
            pare_feu = any(m.get("modele") == "opnsense" for m in machines.values())
            liste.append({"nom": nom, "hyperviseur": hyperviseur, "fichier": _fichier(etat), "machines": len(machines),
                          "instantanes": len(etat.get("instantanes", {})), "pare_feu": pare_feu,
                          # VM seule : créée par l'onglet « Une VM », sans pare-feu ni zone (machine unique en NAT ou bridge)
                          "seule": len(machines) == 1 and not etat.get("segments") and not pare_feu,
                          "complet": "plan" in etat})   # plan mémorisé seulement à la fin de la création
    return liste
