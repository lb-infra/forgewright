"""Modèles compressés : chaque version de modèle peut exister sous deux formes.

- « prêt » : modeles/<modèle>/<version>/, disque VMDK extensible, clonable en quelques secondes ;
- « compressé » : paquets/<modèle>/<version>/, disque converti au format VMDK streamOptimized (compressé, celui
  des fichiers OVA), accompagné de sa fiche (fiche.json). Un tel disque ne peut pas faire tourner une VM : il est
  décompressé à la demande, en quelques minutes, au lieu d'une reconstruction complète (30 à 40 min pour Windows).

Règle de sobriété : un seul exemplaire de chaque version sur le disque. Un modèle qu'aucun clone n'utilise et
qui n'a pas servi depuis JOURS_AVANT_COMPRESSION jours est compressé (paquet créé, forme prête supprimée :
forgewright modele compresser, forgewright espace --liberer) ; au déploiement suivant il est décompressé et son paquet
supprimé. Garder les deux formes doublerait presque la place prise (gain mesuré le 19/12/2026 : 23 à 26 % pour
Windows, 47 % pour Debian, 68 % pour OPNsense).
La conversion est faite par vmware-vdiskmanager, fourni avec VMware Workstation (type 5 : streamOptimized).

Les paquets Debian et OPNsense pourraient être partagés (logiciels libres) ; ceux de Windows restent personnels :
la licence de Microsoft interdit de redistribuer ses images, chacun construit les siens depuis l'ISO officielle.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import time
from datetime import datetime
from logging import Logger
from pathlib import Path
from typing import Callable

from forgewright.processus import SANS_FENETRE
from forgewright import __version__
from forgewright.config import Parametres
from forgewright.modeles import CATALOGUE, Modele, clones_dependants, versions
from forgewright import horloge

FORMAT = 1
DISQUE = "disk.vmdk"
FICHE = "fiche.json"
MARQUE_UTILISATION = "derniere-utilisation"
JOURS_AVANT_COMPRESSION = 30
LOGICIELS = {
    "linux": ["open-vm-tools (outils VMware)", "serveur OpenSSH (connexion par la clé de ForgeWright)",
              "script de premier démarrage ForgeWright (nom, adresse, mot de passe)"],
    "windows": ["VMware Tools", "serveur OpenSSH (connexion par la clé de ForgeWright)",
                "agent invité QEMU (pour Proxmox)", "script de premier démarrage ForgeWright (nom, adresse, mot de passe)"],
    "opnsense": ["open-vm-tools (outils VMware)", "script de premier démarrage ForgeWright (zones, règles, flux)"],
}

Convertir = Callable[[Path, Path, int], None]  # (source, destination, type vmware-vdiskmanager)


class ErreurPaquet(Exception):
    pass


def dossier(params: Parametres, modele: Modele | str) -> Path:
    nom = modele if isinstance(modele, str) else modele.nom
    return params.modeles_compresses / nom


def paquets(params: Parametres, modele: Modele | str) -> list[Path]:
    """Versions compressées complètes (fiche présente), de la plus ancienne à la plus récente."""
    base = dossier(params, modele)
    if not base.exists():
        return []
    return sorted(p for p in base.iterdir() if (p / FICHE).exists() and (p / DISQUE).exists())


def sha256(chemin: Path) -> str:
    empreinte = hashlib.sha256()
    with chemin.open("rb") as fichier:
        for bloc in iter(lambda: fichier.read(4 * 1024**2), b""):
            empreinte.update(bloc)
    return empreinte.hexdigest()


def taille(chemin: Path) -> int:
    if not chemin.exists():
        return 0
    return sum(f.stat().st_size for f in chemin.rglob("*") if f.is_file()) if chemin.is_dir() else chemin.stat().st_size


def convertir_vdiskmanager(source: Path, destination: Path, type_disque: int) -> None:
    """vmware-vdiskmanager -r source -t type destination (5 : streamOptimized, 0 : extensible en un fichier)."""
    from forgewright.constructeur import outil_vmware
    from forgewright.vmware import VMware

    outil = outil_vmware("vmware-vdiskmanager", VMware())
    resultat = subprocess.run([str(outil), "-r", str(source), "-t", str(type_disque), str(destination)],
                              capture_output=True, text=True, timeout=4 * 3600, **SANS_FENETRE)
    if resultat.returncode != 0 or not destination.exists():
        raise ErreurPaquet(f"Conversion du disque refusée par vmware-vdiskmanager : "
                           f"{(resultat.stdout + ' ' + resultat.stderr).strip()[-400:]}")


def _vmx(version: Path) -> Path:
    trouves = sorted(version.glob("*.vmx"))
    if not trouves:
        raise ErreurPaquet(f"Aucun fichier .vmx dans {version}")
    return trouves[0]


def vmx_autonome(texte: str) -> str:
    """Le .vmx du modèle pointe sur le disque de l'instantané (disk-000001.vmdk) : le paquet n'a que le disque de
    base, scellé. On le fait pointer sur disk.vmdk et on retire ce qui est propre à cette copie de la VM."""
    texte = re.sub(r'^(\S+\.fileName\s*=\s*)"disk-\d+\.vmdk"', rf'\1"{DISQUE}"', texte, flags=re.M | re.I)
    return "\n".join(l for l in texte.splitlines()
                     if not re.match(r"^\s*(extendedConfigFile|vmxstats\.filename|checkpoint\.)", l, re.I)) + "\n"


def _materiel(texte: str) -> dict[str, str]:
    valeurs = dict(re.findall(r'^\s*([\w.:]+)\s*=\s*"([^"]*)"', texte, re.M))
    return {"memoire_mo": valeurs.get("memsize", ""), "processeurs": valeurs.get("numvcpus", ""),
            "micrologiciel": valeurs.get("firmware", "bios"), "systeme_invite": valeurs.get("guestOS", "")}


def fiche(params: Parametres, modele: Modele, version: Path, disque: Path, texte_vmx: str) -> dict:
    infos = json.loads((version / "modele.json").read_text(encoding="utf-8"))
    windows = modele.systeme == "windows"
    return {
        "format": FORMAT,
        "modele": modele.nom,
        "description": modele.description,
        "version": version.name,
        "systeme": modele.systeme,
        "construit_le": infos.get("date", ""),
        "duree_construction_minutes": infos.get("duree_minutes"),
        "iso": infos.get("iso", ""),
        "empreinte_iso": infos.get("empreinte", ""),
        "forgewright_construction": infos.get("forgewright") or infos.get("vforge", ""),  # modèle construit avant le nouveau nom
        "forgewright_paquet": __version__,
        "compte": modele.utilisateur,
        "materiel": _materiel(texte_vmx),
        "reglages_imposes": modele.reglages,
        "logiciels_inclus": LOGICIELS.get(modele.systeme, []),
        "disque": {"format": "VMDK streamOptimized (compressé)", "taille_paquet": disque.stat().st_size,
                   "taille_decompresse": taille(version / DISQUE), "sha256": sha256(disque)},
        "licence": ("personnel : image Windows non redistribuable (licence Microsoft), à construire soi-même "
                    "depuis l'ISO officielle") if windows else "partageable (logiciel libre)",
        "empaquete_le": datetime.now().isoformat(timespec="seconds"),
    }


def lire_fiche(paquet: Path) -> dict:
    return json.loads((paquet / FICHE).read_text(encoding="utf-8"))


def empaqueter(params: Parametres, journal: Logger, modele: Modele, version: Path | None = None,
               convertir: Convertir = convertir_vdiskmanager, afficher=print) -> Path:
    """Crée le paquet compressé d'une version prête (la plus récente par défaut). Ne refait rien s'il existe."""
    construites = versions(params, modele)
    version = version or (construites[-1] if construites else None)
    if version is None:
        raise ErreurPaquet(f"Modèle {modele.nom} pas construit : rien à compresser.")
    cible = dossier(params, modele) / version.name
    if (cible / FICHE).exists():
        afficher(f"  {modele.nom} {version.name} : paquet déjà présent")
        return cible
    if any(version.glob("*.lck")):
        raise ErreurPaquet(f"{modele.nom} {version.name} est ouvert dans VMware (fichiers .lck) : le fermer d'abord.")
    if not (version / DISQUE).exists():
        raise ErreurPaquet(f"Disque {DISQUE} absent de {version}")
    temporaire = cible.with_name(cible.name + ".tmp")
    shutil.rmtree(temporaire, ignore_errors=True)
    temporaire.mkdir(parents=True)
    debut = horloge.secondes()
    afficher(f"  {modele.nom} {version.name} : compression du disque ({taille(version / DISQUE) / 1024**3:.1f} Go)...")
    try:
        convertir(version / DISQUE, temporaire / DISQUE, 5)
        texte = _vmx(version).read_text(encoding="utf-8", errors="replace")
        (temporaire / f"{modele.nom}.vmx").write_text(vmx_autonome(texte), encoding="utf-8")
        for nom in ("nvram", "modele.json"):
            if (version / nom).exists():
                shutil.copyfile(version / nom, temporaire / nom)
        donnees = fiche(params, modele, version, temporaire / DISQUE, texte)
        (temporaire / FICHE).write_text(json.dumps(donnees, indent=2, ensure_ascii=False), encoding="utf-8")
        temporaire.rename(cible)
    except BaseException:
        shutil.rmtree(temporaire, ignore_errors=True)
        raise
    gain = 1 - donnees["disque"]["taille_paquet"] / max(1, donnees["disque"]["taille_decompresse"])
    afficher(f"  {modele.nom} {version.name} : paquet créé en {(horloge.secondes() - debut) / 60:.1f} min, "
             f"{donnees['disque']['taille_paquet'] / 1024**3:.1f} Go ({gain:.0%} de place en moins)")
    journal.info("Modèle %s %s compressé : %.1f Go -> %.1f Go", modele.nom, version.name,
                 donnees["disque"]["taille_decompresse"] / 1024**3, donnees["disque"]["taille_paquet"] / 1024**3)
    return cible


def decompresser(params: Parametres, journal: Logger, modele: Modele, paquet: Path,
                 convertir: Convertir = convertir_vdiskmanager, afficher=print, garder_paquet: bool = False) -> Path:
    """Recrée la version prête depuis son paquet, après contrôle de l'empreinte du disque compressé."""
    cible = params.modeles / modele.nom / paquet.name
    if (cible / "modele.json").exists():
        return cible
    donnees = lire_fiche(paquet)
    afficher(f"  {modele.nom} {paquet.name} : vérification de l'empreinte du paquet...")
    if sha256(paquet / DISQUE) != donnees["disque"]["sha256"]:
        raise ErreurPaquet(f"Paquet {modele.nom} {paquet.name} abîmé (empreinte différente de sa fiche) : le supprimer "
                           f"(dossier {paquet}) puis reconstruire le modèle (forgewright modele construire {modele.nom}).")
    libre = shutil.disk_usage(params.modeles if params.modeles.exists() else params.racine).free
    besoin = donnees["disque"]["taille_decompresse"] + 2 * 1024**3
    if libre < besoin:
        raise ErreurPaquet(f"Place insuffisante pour décompresser {modele.nom} : {besoin / 1024**3:.1f} Go nécessaires, "
                           f"{libre / 1024**3:.1f} Go libres (forgewright espace).")
    temporaire = cible.with_name(cible.name + ".tmp")
    shutil.rmtree(temporaire, ignore_errors=True)
    temporaire.mkdir(parents=True)
    debut = horloge.secondes()
    afficher(f"  {modele.nom} {paquet.name} : décompression ({donnees['disque']['taille_decompresse'] / 1024**3:.1f} Go)...")
    try:
        convertir(paquet / DISQUE, temporaire / DISQUE, 0)
        for element in paquet.iterdir():
            if element.name not in (DISQUE, FICHE):
                shutil.copyfile(element, temporaire / element.name)
        temporaire.rename(cible)
    except BaseException:
        shutil.rmtree(temporaire, ignore_errors=True)
        raise
    if not garder_paquet:  # un seul exemplaire : il sera recréé à la prochaine compression
        shutil.rmtree(paquet)
    afficher(f"  {modele.nom} {paquet.name} : prêt ({(horloge.secondes() - debut) / 60:.1f} min)"
             + ("" if garder_paquet else ", paquet supprimé (un seul exemplaire)"))
    journal.info("Modèle %s %s décompressé depuis son paquet", modele.nom, paquet.name)
    return cible


def version_prete(params: Parametres, journal: Logger, modele: Modele, convertir: Convertir = convertir_vdiskmanager,
                  afficher=print, garder_paquet: bool = False) -> Path | None:
    """Version la plus récente du modèle, décompressée si elle n'existe que sous forme de paquet."""
    pretes, compressees = versions(params, modele), paquets(params, modele)
    if compressees and (not pretes or compressees[-1].name > pretes[-1].name):
        afficher(f"Modèle {modele.nom} compressé : décompression avant le clonage")
        return decompresser(params, journal, modele, compressees[-1], convertir, afficher, garder_paquet)
    return pretes[-1] if pretes else None


def noter_utilisation(version: Path) -> None:
    (version / MARQUE_UTILISATION).write_text(datetime.now().isoformat(timespec="seconds"), encoding="utf-8")


def derniere_utilisation(version: Path) -> float:
    for chemin in (version / MARQUE_UTILISATION, version / "modele.json"):
        if chemin.exists():
            return chemin.stat().st_mtime
    return 0.0


def compressibles(params: Parametres, jours: int = JOURS_AVANT_COMPRESSION, nom: str = "") -> list[dict]:
    """Ce que la compression ferait, version prête par version prête. Chaque entrée : modele, version (dossier),
    action (« compresser », « doublon » : paquet en trop à côté d'une forme prête gardée, « garder »), raison,
    taille (forme prête), taille_paquet (paquet existant, 0 sinon)."""
    limite = time.time() - jours * 86400
    resultat = []
    for modele in CATALOGUE.values():
        if nom and modele.nom != nom:
            continue
        avec_paquet = {p.name: p for p in paquets(params, modele)}
        for version in versions(params, modele):
            raison = ""
            if clones_dependants(params, version):
                raison = "utilisée par des clones"
            elif derniere_utilisation(version) > limite:
                raison = f"utilisée il y a moins de {jours} jours"
            paquet = avec_paquet.get(version.name)
            action = "compresser" if not raison else ("doublon" if paquet else "garder")
            resultat.append({"modele": modele.nom, "version": version, "action": action, "raison": raison,
                             "taille": taille(version), "taille_paquet": taille(paquet) if paquet else 0})
    return resultat


def compresser(params: Parametres, journal: Logger, jours: int = JOURS_AVANT_COMPRESSION, appliquer: bool = False,
               nom: str = "", convertir: Convertir = convertir_vdiskmanager, afficher=print) -> int:
    """Un seul exemplaire par version : compresse les modèles qui ne servent pas (paquet créé si besoin, forme
    prête supprimée) et supprime le paquet en double des modèles gardés prêts. Renvoie la place libérée (ou
    récupérable en aperçu, déduction faite des paquets à créer, estimés d'après le gain mesuré)."""
    total = 0
    for element in compressibles(params, jours, nom):
        version, libelle = element["version"], f"{element['modele']} {element['version'].name}"
        if element["action"] == "garder":
            afficher(f"  {libelle} : gardée prête ({element['raison']})")
            continue
        if element["action"] == "doublon":
            total += element["taille_paquet"]
            afficher(f"  {libelle} : gardée prête ({element['raison']}), paquet en double "
                     f"{'supprimé' if appliquer else 'à supprimer'} ({element['taille_paquet'] / 1024**3:.1f} Go)")
            if appliquer:
                shutil.rmtree(dossier(params, element["modele"]) / version.name)
            continue
        modele = CATALOGUE[element["modele"]]
        if not appliquer:
            paquet = element["taille_paquet"] or int(element["taille"] * (0.75 if modele.systeme == "windows" else 0.5))
            total += element["taille"] - (0 if element["taille_paquet"] else paquet)
            afficher(f"  {libelle} : à compresser (forme prête de {element['taille'] / 1024**3:.1f} Go supprimée, "
                     f"paquet {'déjà créé' if element['taille_paquet'] else 'estimé à'} {paquet / 1024**3:.1f} Go)")
            continue
        avant = element["taille_paquet"]
        empaqueter(params, journal, modele, version, convertir=convertir, afficher=afficher)
        nouveau = taille(dossier(params, modele) / version.name)
        shutil.rmtree(version)
        total += element["taille"] - (nouveau if not avant else 0)
        afficher(f"  {libelle} : compressée (forme prête supprimée, paquet de {nouveau / 1024**3:.1f} Go)")
        journal.info("Modèle %s compressé : forme prête supprimée", libelle)
    return total


def nettoyer_anciens(params: Parametres, journal: Logger, modele: Modele, afficher=print) -> int:
    """Garde le paquet de la version la plus récente du modèle (prête ou compressée) et supprime les autres."""
    noms = sorted({v.name for v in versions(params, modele)} | {p.name for p in paquets(params, modele)})
    libere = 0
    for paquet in paquets(params, modele):
        if noms and paquet.name != noms[-1]:
            libere += taille(paquet)
            shutil.rmtree(paquet)
            afficher(f"  paquet {modele.nom} {paquet.name} : supprimé (version plus récente disponible)")
            journal.info("Paquet %s %s supprimé", modele.nom, paquet.name)
    return libere


def etat(params: Parametres, modele: Modele) -> dict:
    pretes, compressees = versions(params, modele), paquets(params, modele)
    if pretes and compressees and compressees[-1].name >= pretes[-1].name:
        libelle = "prêt (paquet compressé disponible)"
    elif pretes:
        libelle = "prêt (pas encore de paquet)"
    elif compressees:
        libelle = "compressé (décompressé au prochain déploiement)"
    else:
        libelle = "à construire"
    return {"modele": modele.nom, "etat": libelle, "pretes": pretes, "paquets": compressees,
            "taille_pretes": sum(taille(v) for v in pretes), "taille_paquets": sum(taille(p) for p in compressees)}

