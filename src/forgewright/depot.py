"""Dépôt local d'ISO : téléchargement depuis la source officielle et vérification.

Le téléchargement reprend là où il s'est arrêté en cas de coupure (fichier .part),
puis l'ISO n'est gardé que si son empreinte SHA-512 correspond au fichier de
sommes officiel de l'éditeur, téléchargé en HTTPS depuis le même site.
"""

from __future__ import annotations

import re
import shutil
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from forgewright.processus import SANS_FENETRE
from forgewright.config import Parametres

TAILLE_BLOC = 1024 * 1024
ESSAIS = 5


class ErreurDepot(Exception):
    """Erreur de téléchargement ou de vérification d'un ISO."""


@dataclass(frozen=True)
class SourceIso:
    modele: str
    base: str
    fichier_sommes: str
    motif: str
    nom_sommes_local: str


SOURCES = {
    "debian13": SourceIso(
        modele="debian13",
        base="https://cdimage.debian.org/debian-cd/current/amd64/iso-cd/",
        fichier_sommes="SHA512SUMS",
        motif=r"^debian-13\.\d+\.\d+-amd64-netinst\.iso$",
        nom_sommes_local="debian-13-SHA512SUMS",
    ),
}


def lire_sommes(texte: str) -> dict[str, str]:
    sommes = {}
    for ligne in texte.splitlines():
        morceaux = ligne.split()
        if len(morceaux) == 2:
            sommes[morceaux[1].lstrip("*")] = morceaux[0].lower()
    return sommes


def nom_iso(sommes: dict[str, str], source: SourceIso) -> str:
    noms = [nom for nom in sommes if re.match(source.motif, nom)]
    if len(noms) != 1:
        raise ErreurDepot(f"Impossible de trouver un ISO unique dans {source.fichier_sommes} ({len(noms)} trouvé(s)).")
    return noms[0]


def telecharger(url: str, destination: Path, afficher=print, ouvrir=urllib.request.urlopen,
                essais: int = ESSAIS) -> None:
    """Télécharge url vers destination, avec reprise après coupure."""
    partiel = destination.with_name(destination.name + ".part")
    for essai in range(1, essais + 1):
        deja = partiel.stat().st_size if partiel.exists() else 0
        requete = urllib.request.Request(url, headers={"User-Agent": "ForgeWright"})
        if deja:
            requete.add_header("Range", f"bytes={deja}-")
        try:
            with ouvrir(requete, timeout=60) as reponse:
                reprise = deja and getattr(reponse, "status", 200) == 206
                if deja and not reprise:
                    deja = 0
                total = int(reponse.headers.get("Content-Length") or 0) + deja
                palier = 0
                with partiel.open("ab" if reprise else "wb") as sortie:
                    while bloc := reponse.read(TAILLE_BLOC):
                        sortie.write(bloc)
                        deja += len(bloc)
                        if total and deja * 10 // total > palier:
                            palier = deja * 10 // total
                            afficher(f"  {palier * 10} % ({deja / 1024**2:.0f} / {total / 1024**2:.0f} Mo)")
            if total and deja < total:
                raise OSError("transfert incomplet")
            partiel.replace(destination)
            return
        except OSError as exc:
            if essai == essais:
                raise ErreurDepot(f"Téléchargement impossible après {essais} essais : {exc}") from None
            afficher(f"  coupure ({exc}), reprise dans 5 s (essai {essai + 1}/{essais})")
            time.sleep(5)


def recuperer(params: Parametres, nom_modele: str, afficher=print, ouvrir=urllib.request.urlopen) -> Path:
    """Télécharge l'ISO officiel le plus récent du modèle et le vérifie."""
    from forgewright.modeles import sha512

    if nom_modele == "opnsense":
        return recuperer_opnsense(params, afficher=afficher, ouvrir=ouvrir)
    if nom_modele not in SOURCES:
        raise ErreurDepot(f"Pas de téléchargement automatique pour « {nom_modele} ».")
    source = SOURCES[nom_modele]
    params.iso.mkdir(parents=True, exist_ok=True)

    afficher(f"Lecture des sommes officielles : {source.base}{source.fichier_sommes}")
    requete = urllib.request.Request(source.base + source.fichier_sommes, headers={"User-Agent": "ForgeWright"})
    with ouvrir(requete, timeout=60) as reponse:
        texte = reponse.read().decode("utf-8")
    sommes = lire_sommes(texte)
    nom = nom_iso(sommes, source)
    (params.iso / source.nom_sommes_local).write_text(texte, encoding="utf-8")

    iso = params.iso / nom
    if iso.exists() and sha512(iso) == sommes[nom]:
        afficher(f"{nom} est déjà présent et conforme.")
        return iso
    afficher(f"Téléchargement de {nom}")
    telecharger(source.base + nom, iso, afficher=afficher, ouvrir=ouvrir)
    afficher("Vérification de l'empreinte SHA-512...")
    if sha512(iso) != sommes[nom]:
        iso.unlink()
        raise ErreurDepot(f"Empreinte incorrecte pour {nom} : fichier supprimé, relancer le téléchargement.")
    afficher(f"{nom} téléchargé et conforme.")
    return iso


# --- ISO sans fichier de sommes officiel (Microsoft) -----------------------
#
# Microsoft ne publie pas de fichier de sommes pour les ISO d'évaluation. À
# l'import, ForgeWright vérifie la signature numérique Microsoft des programmes
# d'installation contenus dans l'ISO, puis enregistre son empreinte SHA-256
# comme référence : toute modification ultérieure du fichier sera détectée.

FICHIER_REFERENCES = "references-sha256.json"
PROGRAMMES_SIGNES = ("setup.exe", "sources\\setup.exe")


def sha256(chemin: Path) -> str:
    import hashlib

    empreinte = hashlib.sha256()
    with chemin.open("rb") as fichier:
        for bloc in iter(lambda: fichier.read(TAILLE_BLOC), b""):
            empreinte.update(bloc)
    return empreinte.hexdigest()


def _references(params: Parametres) -> dict:
    import json

    fichier = params.iso / FICHIER_REFERENCES
    return json.loads(fichier.read_text(encoding="utf-8")) if fichier.exists() else {}


def signatures_microsoft(iso: Path) -> dict[str, str]:
    """Monte l'ISO (Windows), lit la signature des programmes d'installation, démonte."""
    import json
    import subprocess

    fichiers = ",".join(f"'{p}'" for p in PROGRAMMES_SIGNES)
    script = (
        f"$iso = '{iso}'; $img = Mount-DiskImage -ImagePath $iso -PassThru -StorageType ISO; "
        "try { $lettre = ($img | Get-Volume).DriveLetter; $res = @{}; "
        f"foreach ($f in @({fichiers})) {{ $s = Get-AuthenticodeSignature (\"$($lettre):\\\" + $f); "
        "$res[$f] = \"$($s.Status)|$($s.SignerCertificate.Subject)\" }; $res | ConvertTo-Json -Compress } "
        "finally { Dismount-DiskImage -ImagePath $iso | Out-Null }"
    )
    resultat = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                              capture_output=True, text=True, timeout=180, **SANS_FENETRE)
    if resultat.returncode != 0:
        raise ErreurDepot(f"Lecture de l'ISO impossible : {resultat.stderr.strip()}")
    return json.loads(resultat.stdout)


def signature_valide(etat: str) -> bool:
    statut, _, sujet = etat.partition("|")
    return statut == "Valid" and "O=Microsoft Corporation" in sujet


def enregistrer(params: Parametres, iso: Path, afficher=print, lire_signatures=signatures_microsoft) -> str:
    """Vérifie la signature Microsoft de l'ISO et enregistre son empreinte de référence."""
    import json

    if not iso.exists():
        raise ErreurDepot(f"Fichier introuvable : {iso}")
    if iso.parent.resolve() != params.iso.resolve():
        raise ErreurDepot(f"Placer d'abord l'ISO dans {params.iso}.")
    afficher("Vérification de la signature Microsoft des programmes d'installation...")
    signatures = lire_signatures(iso)
    for fichier, etat in signatures.items():
        afficher(f"  {fichier} : {etat.split('|')[0]}")
        if not signature_valide(etat):
            raise ErreurDepot(f"Signature Microsoft absente ou invalide sur {fichier} : ISO refusé.")
    afficher("Calcul de l'empreinte SHA-256...")
    empreinte = sha256(iso)
    references = _references(params)
    references[iso.name] = {"sha256": empreinte, "date": time.strftime("%Y-%m-%d %H:%M:%S"),
                            "signatures": signatures}
    (params.iso / FICHIER_REFERENCES).write_text(json.dumps(references, indent=2, ensure_ascii=False),
                                                 encoding="utf-8")
    return empreinte


def verifier_reference(params: Parametres, iso: Path) -> str:
    reference = _references(params).get(iso.name)
    if not reference:
        raise ErreurDepot(f"{iso.name} n'est pas encore enregistré : lancer « forgewright depot enregistrer {iso.name} ».")
    empreinte = sha256(iso)
    if empreinte != reference["sha256"]:
        raise ErreurDepot(f"{iso.name} a été modifié depuis son enregistrement : fichier refusé.")
    return empreinte


# --- OpenSSH pour Windows ---------------------------------------------------
#
# Windows Server 2025 intègre le serveur OpenSSH ; Windows 11 doit le télécharger
# depuis Windows Update, ce qui est lent et peu fiable pendant une construction
# automatique. ForgeWright utilise donc le paquet MSI officiel de Microsoft
# (github.com/PowerShell/Win32-OpenSSH), gardé dans le dépôt local pour
# fonctionner aussi hors ligne. Il est vérifié par son empreinte publiée par
# GitHub et, sous Windows, par la signature numérique de Microsoft.

API_OPENSSH = "https://api.github.com/repos/PowerShell/Win32-OpenSSH/releases/latest"
MOTIF_MSI_OPENSSH = r"^OpenSSH-Win64-v[\d.]+\.msi$"


def _signature_fichier(chemin: Path) -> str:
    import subprocess

    script = (f"$s = Get-AuthenticodeSignature '{chemin}'; "
              "\"$($s.Status)|$($s.SignerCertificate.Subject)\"")
    resultat = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                              capture_output=True, text=True, timeout=60, **SANS_FENETRE)
    return resultat.stdout.strip()


def preparer_openssh(params: Parametres, afficher=print, ouvrir=urllib.request.urlopen,
                     lire_signature=None) -> Path:
    """Renvoie le MSI OpenSSH du dépôt, en téléchargeant la dernière version si possible."""
    import json
    import os

    dossier = params.paquets / "openssh"
    dossier.mkdir(parents=True, exist_ok=True)
    locaux = sorted(dossier.glob("OpenSSH-Win64-v*.msi"), key=lambda p: [int(n) for n in re.findall(r"\d+", p.name)])
    try:
        requete = urllib.request.Request(API_OPENSSH, headers={"User-Agent": "ForgeWright",
                                                              "Accept": "application/vnd.github+json"})
        with ouvrir(requete, timeout=30) as reponse:
            version = json.loads(reponse.read().decode("utf-8"))
    except OSError as exc:
        if locaux:
            afficher(f"OpenSSH : hors ligne ({exc}), utilisation de {locaux[-1].name}")
            return locaux[-1]
        raise ErreurDepot(f"OpenSSH : téléchargement impossible et aucun paquet dans {dossier}.") from None

    actifs = [a for a in version.get("assets", []) if re.match(MOTIF_MSI_OPENSSH, a.get("name", ""))]
    if not actifs:
        raise ErreurDepot("OpenSSH : aucun paquet MSI 64 bits dans la dernière version publiée.")
    actif = actifs[0]
    msi = dossier / actif["name"]
    attendue = (actif.get("digest") or "").removeprefix("sha256:").lower()
    if not msi.exists():
        afficher(f"OpenSSH : téléchargement de {msi.name}")
        telecharger(actif["browser_download_url"], msi, afficher=afficher, ouvrir=ouvrir)
    if attendue and sha256(msi) != attendue:
        msi.unlink()
        raise ErreurDepot(f"OpenSSH : empreinte incorrecte pour {msi.name}, fichier supprimé.")
    if lire_signature is None and os.name == "nt":
        lire_signature = _signature_fichier
    if lire_signature and not signature_valide(lire_signature(msi)):
        msi.unlink()
        raise ErreurDepot(f"OpenSSH : signature Microsoft absente ou invalide sur {msi.name}, fichier supprimé.")
    afficher(f"OpenSSH : {msi.name} vérifié")
    return msi


# --- OPNsense ---------------------------------------------------------------
#
# L'image d'installation officielle (dvd, compressée en bzip2) est téléchargée
# depuis le serveur du projet. Son empreinte SHA-256 est vérifiée deux fois :
# contre le fichier de sommes publié avec la version, et contre l'empreinte
# inscrite dans ForgeWright, recopiée de l'annonce officielle de la version (forum
# OPNsense). Un serveur compromis ne peut donc pas substituer une image.
# Une fois décompressé, l'ISO est enregistré comme référence (SHA-256), comme
# les ISO Windows, pour détecter toute modification ultérieure.

VERSION_OPNSENSE = "26.7"
BASE_OPNSENSE = f"https://pkg.opnsense.org/releases/{VERSION_OPNSENSE}/"
IMAGE_OPNSENSE = f"OPNsense-{VERSION_OPNSENSE}-dvd-amd64.iso.bz2"
SOMMES_OPNSENSE = f"OPNsense-{VERSION_OPNSENSE}-checksums-amd64.sha256"
# Annonce de la version 26.7 (forum.opnsense.org, sujet 52375).
EMPREINTE_OPNSENSE = "95cafedda6d5b22ce832e249dc2309110fbee19f813ad78cf28bb3d387186bfb"


def lire_sommes_bsd(texte: str) -> dict[str, str]:
    """Format BSD : « SHA256 (fichier) = empreinte »."""
    sommes = {}
    for ligne in texte.splitlines():
        trouve = re.match(r"^SHA256 \((.+)\) = ([0-9a-fA-F]{64})$", ligne.strip())
        if trouve:
            sommes[trouve.group(1)] = trouve.group(2).lower()
    return sommes


def decompresser_bz2(source: Path, destination: Path, afficher=print) -> None:
    import bz2

    partiel = destination.with_name(destination.name + ".part")
    with bz2.open(source, "rb") as entree, partiel.open("wb") as sortie:
        ecrit = 0
        while bloc := entree.read(TAILLE_BLOC):
            sortie.write(bloc)
            ecrit += len(bloc)
            if ecrit % (256 * TAILLE_BLOC) < TAILLE_BLOC:
                afficher(f"  {ecrit / 1024**2:.0f} Mo décompressés")
    partiel.replace(destination)


def recuperer_opnsense(params: Parametres, afficher=print, ouvrir=urllib.request.urlopen) -> Path:
    import json

    params.iso.mkdir(parents=True, exist_ok=True)
    iso = params.iso / IMAGE_OPNSENSE.removesuffix(".bz2")
    reference = _references(params).get(iso.name)
    if iso.exists() and reference and sha256(iso) == reference["sha256"]:
        afficher(f"{iso.name} est déjà présent et conforme.")
        return iso

    afficher(f"Lecture des sommes officielles : {BASE_OPNSENSE}{SOMMES_OPNSENSE}")
    requete = urllib.request.Request(BASE_OPNSENSE + SOMMES_OPNSENSE, headers={"User-Agent": "ForgeWright"})
    with ouvrir(requete, timeout=60) as reponse:
        sommes = lire_sommes_bsd(reponse.read().decode("utf-8"))
    if sommes.get(IMAGE_OPNSENSE) != EMPREINTE_OPNSENSE:
        raise ErreurDepot("Le fichier de sommes du serveur OPNsense ne correspond pas à l'empreinte connue "
                          "de ForgeWright : téléchargement refusé.")

    compresse = params.iso / IMAGE_OPNSENSE
    if not (compresse.exists() and sha256(compresse) == EMPREINTE_OPNSENSE):
        afficher(f"Téléchargement de {IMAGE_OPNSENSE}")
        telecharger(BASE_OPNSENSE + IMAGE_OPNSENSE, compresse, afficher=afficher, ouvrir=ouvrir)
        afficher("Vérification de l'empreinte SHA-256...")
        if sha256(compresse) != EMPREINTE_OPNSENSE:
            compresse.unlink()
            raise ErreurDepot(f"Empreinte incorrecte pour {IMAGE_OPNSENSE} : fichier supprimé, relancer le téléchargement.")
    afficher("Décompression de l'image...")
    decompresser_bz2(compresse, iso, afficher=afficher)
    references = _references(params)
    references[iso.name] = {"sha256": sha256(iso), "date": time.strftime("%Y-%m-%d %H:%M:%S"),
                            "origine": f"{BASE_OPNSENSE}{IMAGE_OPNSENSE} (SHA-256 {EMPREINTE_OPNSENSE})"}
    (params.iso / FICHIER_REFERENCES).write_text(json.dumps(references, indent=2, ensure_ascii=False),
                                                 encoding="utf-8")
    compresse.unlink()  # l'ISO suffit ; son empreinte de référence protège la suite
    afficher(f"{iso.name} téléchargé, vérifié et prêt.")
    return iso


# --- GLPI ----------------------------------------------------------------------
#
# Archive officielle publiée sur GitHub (glpi-project/glpi), dernière version
# corrective de la branche choisie, vérifiée par l'empreinte SHA-256 que GitHub
# publie pour chaque fichier d'une version. Gardée dans le dépôt : un lab
# suivant n'a pas besoin d'Internet pour l'archive.

API_GLPI = "https://api.github.com/repos/glpi-project/glpi/releases?per_page=50"
BRANCHE_GLPI = "11.0"


def preparer_glpi(params: Parametres, branche: str = BRANCHE_GLPI, afficher=print,
                  ouvrir=urllib.request.urlopen) -> Path:
    import json

    dossier = params.paquets / "glpi"
    dossier.mkdir(parents=True, exist_ok=True)
    cle = lambda p: [int(n) for n in re.findall(r"\d+", p.name)]  # noqa: E731
    locaux = sorted(dossier.glob(f"glpi-{branche}.*.tgz"), key=cle)
    try:
        requete = urllib.request.Request(API_GLPI, headers={"User-Agent": "ForgeWright",
                                                           "Accept": "application/vnd.github+json"})
        with ouvrir(requete, timeout=30) as reponse:
            versions = json.loads(reponse.read().decode("utf-8"))
    except OSError as exc:
        if locaux:
            afficher(f"GLPI : hors ligne ({exc}), utilisation de {locaux[-1].name}")
            return locaux[-1]
        raise ErreurDepot(f"GLPI : téléchargement impossible et aucune archive dans {dossier}.") from None

    candidates = []
    for version in versions:
        nom = version.get("tag_name", "")
        if version.get("prerelease") or version.get("draft") or not re.fullmatch(rf"{re.escape(branche)}\.\d+", nom):
            continue
        actif = next((a for a in version.get("assets", []) if a.get("name") == f"glpi-{nom}.tgz"), None)
        if actif:
            candidates.append(([int(n) for n in nom.split(".")], actif))
    if not candidates:
        raise ErreurDepot(f"GLPI : aucune version {branche}.x publiée trouvée.")
    _, actif = max(candidates, key=lambda c: c[0])
    archive = dossier / actif["name"]
    attendue = (actif.get("digest") or "").removeprefix("sha256:").lower()
    if not attendue:
        raise ErreurDepot(f"GLPI : pas d'empreinte publiée pour {archive.name}, téléchargement refusé.")
    if not (archive.exists() and sha256(archive) == attendue):
        afficher(f"GLPI : téléchargement de {archive.name}")
        telecharger(actif["browser_download_url"], archive, afficher=afficher, ouvrir=ouvrir)
        if sha256(archive) != attendue:
            archive.unlink()
            raise ErreurDepot(f"GLPI : empreinte incorrecte pour {archive.name}, fichier supprimé.")
    afficher(f"GLPI : {archive.name} vérifié")
    return archive


# --- Nextcloud -----------------------------------------------------------------------------------
#
# Archive officielle publiée sur GitHub (nextcloud-releases/server, étiquettes « v35.0.3 »), dernière
# version corrective de la branche choisie, vérifiée par l'empreinte SHA-256 que GitHub publie pour
# chaque fichier. Branche 35 : maintenue jusqu'en septembre 2027, compatible PHP 8.4 (Debian 13).

API_NEXTCLOUD = "https://api.github.com/repos/nextcloud-releases/server/releases?per_page=50"
BRANCHE_NEXTCLOUD = "35"


def preparer_nextcloud(params: Parametres, branche: str = BRANCHE_NEXTCLOUD, afficher=print,
                       ouvrir=urllib.request.urlopen) -> Path:
    import json

    dossier = params.paquets / "nextcloud"
    dossier.mkdir(parents=True, exist_ok=True)
    cle = lambda p: [int(n) for n in re.findall(r"\d+", p.name)]  # noqa: E731
    locaux = sorted(dossier.glob(f"nextcloud-{branche}.*.tar.bz2"), key=cle)
    try:
        requete = urllib.request.Request(API_NEXTCLOUD, headers={"User-Agent": "ForgeWright",
                                                                "Accept": "application/vnd.github+json"})
        with ouvrir(requete, timeout=30) as reponse:
            versions = json.loads(reponse.read().decode("utf-8"))
    except OSError as exc:
        if locaux:
            afficher(f"Nextcloud : hors ligne ({exc}), utilisation de {locaux[-1].name}")
            return locaux[-1]
        raise ErreurDepot(f"Nextcloud : téléchargement impossible et aucune archive dans {dossier}.") from None

    candidates = []
    for version in versions:
        nom = version.get("tag_name", "").removeprefix("v")
        if version.get("prerelease") or version.get("draft") or not re.fullmatch(rf"{re.escape(branche)}\.\d+\.\d+", nom):
            continue
        actif = next((a for a in version.get("assets", []) if a.get("name") == f"nextcloud-{nom}.tar.bz2"), None)
        if actif:
            candidates.append(([int(n) for n in nom.split(".")], actif))
    if not candidates:
        raise ErreurDepot(f"Nextcloud : aucune version {branche}.x publiée trouvée.")
    _, actif = max(candidates, key=lambda c: c[0])
    archive = dossier / actif["name"]
    attendue = (actif.get("digest") or "").removeprefix("sha256:").lower()
    if not attendue:
        raise ErreurDepot(f"Nextcloud : pas d'empreinte publiée pour {archive.name}, téléchargement refusé.")
    if not (archive.exists() and sha256(archive) == attendue):
        afficher(f"Nextcloud : téléchargement de {archive.name} (environ 250 Mo)")
        telecharger(actif["browser_download_url"], archive, afficher=afficher, ouvrir=ouvrir)
        if sha256(archive) != attendue:
            archive.unlink()
            raise ErreurDepot(f"Nextcloud : empreinte incorrecte pour {archive.name}, fichier supprimé.")
    afficher(f"Nextcloud : {archive.name} vérifié")
    return archive


# --- Nettoyage du dépôt -------------------------------------------------------------------------------

RESTES_PACKER = ("packer-cache", "packer-plugins")  # Packer n'est plus utilisé depuis le 06/12/2026


def taille(chemin: Path) -> int:
    if chemin.is_file():
        return chemin.stat().st_size
    return sum(f.stat().st_size for f in chemin.rglob("*") if f.is_file())


def a_nettoyer(params: Parametres, windows: bool = False) -> list[dict]:
    """Ce qui peut quitter le dépôt sans rien casser. Chaque entrée : chemin, taille, raison, supprimable.

    - restes de Packer ;
    - ISO dont un modèle est déjà construit : Debian et OPNsense se retéléchargent seuls (empreinte vérifiée) ;
      les ISO Windows ne sont proposés qu'avec windows=True, car il faudrait les refournir pour reconstruire ;
    - anciennes versions d'un même ISO et archives déjà décompressées (.bz2).
    """
    from forgewright.modeles import CATALOGUE, _cle_version, disponible

    elements = []
    for nom in RESTES_PACKER:
        dossier = params.racine / "depot" / nom
        if dossier.exists():
            elements.append({"chemin": dossier, "taille": taille(dossier), "supprimable": True,
                             "raison": "reste de Packer, plus utilisé"})
    # Un même ISO peut servir à plusieurs modèles (Server Core et GUI) : une seule entrée par fichier.
    usages: dict[Path, list] = {}
    for modele in CATALOGUE.values():
        isos = sorted({i for motif in modele.motifs_iso for i in params.iso.glob(motif)}, key=_cle_version)
        for iso in isos:
            usages.setdefault(iso, []).append((modele, iso == isos[-1]))
    for iso, modeles in sorted(usages.items()):
        noms = ", ".join(m.nom for m, _ in modeles)
        actuels = [m for m, recent in modeles if recent]
        non_construits = [m.nom for m in actuels if not disponible(params, m)]
        if not actuels:
            raison, supprimable = f"ancienne version de l'ISO ({noms})", True
        elif non_construits:
            raison, supprimable = f"nécessaire : modèle {', '.join(non_construits)} pas encore construit", False
        elif all(m.systeme in ("linux", "opnsense") for m in actuels):
            raison, supprimable = f"modèle {noms} construit, ISO retéléchargeable (forgewright depot telecharger)", True
        else:
            raison = (f"modèle {noms} construit ; pour le reconstruire il faudra refournir l'ISO"
                      " (Microsoft Evaluation Center) puis « forgewright depot enregistrer »")
            supprimable = windows
        elements.append({"chemin": iso, "taille": taille(iso), "supprimable": supprimable, "raison": raison})
    for archive in params.iso.glob("*.bz2"):
        if archive.with_suffix("").exists():
            elements.append({"chemin": archive, "taille": taille(archive), "supprimable": True,
                             "raison": "archive déjà décompressée"})
    return elements


def nettoyer(params: Parametres, elements: list[dict]) -> int:
    """Supprime les éléments supprimables (dans le dépôt uniquement) ; renvoie la place libérée en octets."""
    racine = (params.racine / "depot").resolve()
    libere = 0
    for element in elements:
        chemin = element["chemin"]
        if not element["supprimable"] or racine not in chemin.resolve().parents:
            continue
        if chemin.is_dir():
            shutil.rmtree(chemin)
        else:
            chemin.unlink(missing_ok=True)
        libere += element["taille"]
    return libere
