"""Construction des modèles de VM (golden images) avec le constructeur ForgeWright.

Principes :
- l'ISO doit être présent dans le dépôt local et son empreinte SHA-512 doit
  figurer dans un fichier de sommes officiel (*SHA512SUMS*) à côté de lui ;
- chaque construction produit une nouvelle version dans son propre dossier
  (modeles/<nom>/<AAAAMMJJ-HHMM>) : une version existante n'est jamais écrasée,
  car des clones liés peuvent en dépendre ;
- le mot de passe de construction est aléatoire, passé par l'environnement
  (jamais sur la ligne de commande) et verrouillé à la fin ;
- la clé privée SSH de ForgeWright est rangée dans le coffre chiffré, seule la clé
  publique est écrite en clair.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from dataclasses import dataclass
from datetime import datetime
from logging import Logger
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from forgewright import __version__
from forgewright.coffre import Coffre, generer_mot_de_passe
from forgewright.config import Parametres

DOSSIER_GABARITS = Path(__file__).parent / "gabarits"
SECRET_CLE_SSH = "ssh/forgewright"
FICHIER_CLE_PUBLIQUE = "forgewright_ed25519.pub"


class ErreurModele(Exception):
    """Erreur lors de la préparation ou de la construction d'un modèle."""


@dataclass(frozen=True)
class Modele:
    nom: str
    description: str
    motifs_iso: tuple[str, ...]
    systeme: str = "linux"
    utilisateur: str = "forgewright"
    gabarit: str = ""
    variables: tuple[tuple[str, str], ...] = ()

    @property
    def dossier_gabarits(self) -> Path:
        return DOSSIER_GABARITS / (self.gabarit or self.nom)

    @property
    def verification(self) -> str:
        """« sommes » : fichier de sommes officiel de l'éditeur ; « reference » : empreinte enregistrée."""
        return "sommes" if self.systeme == "linux" else "reference"

    @property
    def reglages(self) -> list[str]:
        """Réglages appliqués par ForgeWright, à signaler à l'utilisateur (différences avec une installation standard)."""
        if self.systeme == "opnsense":
            return ["mot de passe root aléatoire, remplacé par celui du lab au déploiement",
                    "zones, adresses et règles de filtrage appliquées au premier démarrage du clone"]
        communs = ["connexion SSH par clé uniquement (mots de passe refusés en SSH)"]
        if self.systeme == "windows":
            return communs + ["mise en veille et hibernation désactivées (une VM de labo ne doit pas s'endormir)"]
        return communs


ISO_SERVEUR_2025 = ("*SERVER_EVAL_x64FRE_fr-fr*.iso", "winserver2025*.iso")
ISO_WINDOWS_11 = ("*CLIENTENTERPRISEEVAL*fr-fr*.iso", "win11*.iso")
SERVEUR = (("guest_os_type", "windows2019srvnext-64"), ("poste_client", "false"))

CATALOGUE = {
    "debian13": Modele("debian13", "Debian 13 (trixie), base des serveurs Linux", ("debian-13*-amd64-netinst.iso",)),
    "winserver2025-core": Modele(
        "winserver2025-core", "Windows Server 2025 Standard évaluation, sans interface graphique (Core)",
        ISO_SERVEUR_2025, systeme="windows", utilisateur="Administrateur", gabarit="windows",
        variables=(("image_index", "1"), ("vm_name", "winserver2025-core")) + SERVEUR),
    "winserver2025-gui": Modele(
        "winserver2025-gui", "Windows Server 2025 Standard évaluation, avec expérience de bureau",
        ISO_SERVEUR_2025, systeme="windows", utilisateur="Administrateur", gabarit="windows",
        variables=(("image_index", "2"), ("vm_name", "winserver2025-gui")) + SERVEUR),
    "opnsense": Modele(
        "opnsense", "Pare-feu OPNsense (relie les zones du lab entre elles et à Internet)",
        ("OPNsense-*-dvd-amd64.iso",), systeme="opnsense", utilisateur="root", gabarit="opnsense"),
    "win11": Modele(
        "win11", "Windows 11 Entreprise évaluation (lab : contrôles TPM et Secure Boot contournés)",
        ISO_WINDOWS_11, systeme="windows", utilisateur="Administrateur", gabarit="windows",
        variables=(("image_index", "1"), ("vm_name", "win11"), ("guest_os_type", "windows11-64"),
                   ("poste_client", "true"))),
}


MODELE_LIBRE = "libre"   # machine vide avec l'ISO de l'utilisateur, installée à la main (pas de modèle à construire)


def systeme_de(modele: str) -> str:
    """Système d'un modèle : linux, windows, opnsense, ou « libre » (inconnu de ForgeWright)."""
    if modele == MODELE_LIBRE:
        return MODELE_LIBRE
    return CATALOGUE[modele].systeme


def obtenir(nom: str) -> Modele:
    if nom not in CATALOGUE:
        raise ErreurModele(f"Modèle inconnu « {nom} ». Disponibles : {', '.join(CATALOGUE)}")
    return CATALOGUE[nom]


def _cle_version(chemin: Path) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", chemin.name))


def trouver_iso(params: Parametres, modele: Modele) -> Path:
    """Renvoie l'ISO le plus récent correspondant au modèle (13.10 passe après 13.9)."""
    isos = sorted({iso for motif in modele.motifs_iso for iso in params.iso.glob(motif)}, key=_cle_version)
    if not isos:
        conseil = (f"Le télécharger avec « forgewright depot telecharger {modele.nom} »."
                   if modele.systeme in ("linux", "opnsense")
                   else "Le télécharger sur le Microsoft Evaluation Center, puis « forgewright depot enregistrer ».")
        raise ErreurModele(f"Aucun ISO « {' ou '.join(modele.motifs_iso)} » dans {params.iso}. {conseil}")
    return isos[-1]


def iso_ou_telechargement(params: Parametres, modele: Modele, afficher=print) -> Path:
    """ISO du modèle ; s'il manque (ex. supprimé par « forgewright depot nettoyer »), les ISO libres
    (Debian, OPNsense) sont retéléchargés depuis la source officielle et vérifiés."""
    try:
        return trouver_iso(params, modele)
    except ErreurModele:
        if modele.systeme not in ("linux", "opnsense"):
            raise
    from forgewright import depot
    afficher(f"ISO de {modele.nom} absent du dépôt : téléchargement depuis la source officielle.")
    try:
        depot.recuperer(params, modele.nom, afficher=afficher)
    except (depot.ErreurDepot, OSError) as exc:
        raise ErreurModele(f"ISO de {modele.nom} absent et téléchargement impossible ({exc}). Sans Internet, "
                           f"copier l'ISO dans {params.iso}.") from None
    return trouver_iso(params, modele)


def sha512(chemin: Path) -> str:
    empreinte = hashlib.sha512()
    with chemin.open("rb") as fichier:
        for bloc in iter(lambda: fichier.read(1024 * 1024), b""):
            empreinte.update(bloc)
    return empreinte.hexdigest()


def verifier(params: Parametres, modele: Modele, iso: Path) -> str:
    """Vérifie l'ISO et renvoie l'empreinte au format algo:valeur."""
    if modele.verification == "sommes":
        return "sha512:" + verifier_iso(iso)
    from forgewright.depot import verifier_reference
    return "sha256:" + verifier_reference(params, iso)


def verifier_iso(iso: Path) -> str:
    """Vérifie l'ISO contre un fichier de sommes officiel placé à côté de lui."""
    attendues: dict[str, str] = {}
    for sommes in iso.parent.glob("*SHA512SUMS*"):
        if sommes.suffix in (".sign", ".asc", ".gpg"):
            continue
        for ligne in sommes.read_text(encoding="utf-8", errors="replace").splitlines():
            morceaux = ligne.split()
            if len(morceaux) == 2:
                attendues[morceaux[1].lstrip("*")] = morceaux[0].lower()
    if iso.name not in attendues:
        raise ErreurModele(
            f"Aucune empreinte officielle pour {iso.name}. Lancer « forgewright depot telecharger » "
            f"pour récupérer l'ISO et ses sommes officielles."
        )
    calculee = sha512(iso)
    if calculee != attendues[iso.name]:
        raise ErreurModele(f"Empreinte incorrecte pour {iso.name} : fichier corrompu ou modifié.")
    return calculee


def cle_publique_ssh(params: Parametres, coffre: Coffre, maitre: str) -> str:
    """Renvoie la clé publique SSH de ForgeWright, et crée la paire au premier appel."""
    publique = params.coffre / FICHIER_CLE_PUBLIQUE
    if publique.exists() and SECRET_CLE_SSH in coffre.ouvrir(maitre):
        return publique.read_text(encoding="utf-8").strip()
    privee = Ed25519PrivateKey.generate()
    texte_prive = privee.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH, serialization.NoEncryption()
    ).decode("ascii")
    texte_public = privee.public_key().public_bytes(
        serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH
    ).decode("ascii") + " forgewright"
    coffre.definir(maitre, SECRET_CLE_SSH, texte_prive)
    publique.write_text(texte_public + "\n", encoding="utf-8")
    return texte_public


def iso_outils_windows() -> Path:
    """ISO des VMware Tools pour Windows, livré dans le dossier de VMware Workstation."""
    from forgewright.diagnostic import trouver_vmrun

    vmrun = trouver_vmrun()
    if vmrun:
        for candidat in (vmrun.parent / "windows.iso", vmrun.parent / "isoimages" / "windows.iso"):
            if candidat.exists():
                return candidat
    raise ErreurModele("ISO des VMware Tools pour Windows (windows.iso) introuvable dans le dossier de "
                       "VMware Workstation : réparer ou mettre à jour l'installation de VMware Workstation.")


def versions(params: Parametres, modele: Modele) -> list[Path]:
    dossier = params.modeles / modele.nom
    if not dossier.exists():
        return []
    return sorted(p for p in dossier.iterdir() if (p / "modele.json").exists())


IDENTIFIANTS = "forgewright"  # noms techniques gravés dans la VM (compte, dossiers, variables) depuis la 2.1.0


def identifiants_a_jour(version: Path) -> bool:
    """Faux pour un modèle construit avant la 2.1.0 : ses VM portent encore les noms VForge (compte vforge,
    C:\\VForge, guestinfo.vforge.*) que ForgeWright ne sait plus piloter."""
    try:
        infos = json.loads((version / "modele.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return infos.get("identifiants") == IDENTIFIANTS


def message_ancien_modele(nom: str) -> str:
    return (f"Modèle {nom} construit avant ForgeWright 2.1.0 (noms techniques VForge dans la VM) : "
            f"le reconstruire avec « forgewright modele preparer {nom} ».")


def disponible(params: Parametres, modele: Modele) -> bool:
    """Modèle utilisable pour un lab : version prête, ou paquet compressé décompressé au déploiement."""
    from forgewright import paquets
    return bool(versions(params, modele) or paquets.paquets(params, modele))


def construire(params: Parametres, journal: Logger, modele: Modele, maitre: str,
               afficher=print) -> Path:
    """Construit une nouvelle version du modèle avec le constructeur ForgeWright et renvoie son dossier."""
    from forgewright import constructeur
    from forgewright.vmware import VMware

    vmware = VMware()
    iso = iso_ou_telechargement(params, modele, afficher)
    afficher(f"ISO : {iso.name} - vérification de l'empreinte...")
    empreinte = verifier(params, modele, iso)
    afficher("Empreinte conforme.")

    coffre = Coffre(params.coffre)
    cle_publique = cle_publique_ssh(params, coffre, maitre)
    cle_privee = coffre.lire(maitre, SECRET_CLE_SSH)
    variables = dict(modele.variables)
    msi_openssh = outils = None
    if modele.systeme == "windows":
        from forgewright.depot import preparer_openssh
        outils = iso_outils_windows()
        msi_openssh = preparer_openssh(params, afficher=afficher)

    version = datetime.now().strftime("%Y%m%d-%H%M")
    sortie = params.modeles / modele.nom / version
    if sortie.exists():
        raise ErreurModele(f"La version {version} existe déjà : attendre une minute et relancer.")
    params.journaux.mkdir(parents=True, exist_ok=True)
    journal_construction = params.journaux / f"construction-{modele.nom}-{version}.log"

    def suivre(ligne: str) -> None:
        horodatee = f"{datetime.now():%H:%M:%S} {ligne}"
        afficher(horodatee)
        with journal_construction.open("a", encoding="utf-8") as fichier:
            fichier.write(horodatee + "\n")

    journal.info("Modèle %s : construction de la version %s depuis %s", modele.nom, version, iso.name)
    mot_de_passe = generer_mot_de_passe(24)
    debut = datetime.now()
    try:
        if modele.systeme == "windows":
            constructeur.construire_windows(sortie, iso, outils, msi_openssh, variables, mot_de_passe,
                                            cle_publique, cle_privee, vmware,
                                            capture_echec=params.journaux / f"ecran-{modele.nom}-{version}.png",
                                            afficher=suivre)
        elif modele.systeme == "opnsense":
            constructeur.construire_opnsense(sortie, iso, mot_de_passe, vmware,
                                             captures=params.journaux / f"captures-opnsense-{version}",
                                             afficher=suivre)
        else:
            constructeur.construire_debian(sortie, iso, mot_de_passe, cle_publique, vmware, afficher=suivre)
    except (constructeur.ErreurConstruction, KeyboardInterrupt, Exception) as exc:
        suivre("Échec ou interruption : arrêt de la VM et suppression de la construction inachevée")
        vmx = sortie / f"{variables.get('vm_name', modele.nom)}.vmx"
        try:
            if vmx in vmware.en_marche():
                vmware.arreter(vmx, force=True)
        except Exception:  # noqa: BLE001 - le nettoyage ne doit jamais masquer l'erreur d'origine
            pass
        journal_vm = sortie / "vmware.log"
        if journal_vm.exists():  # gardé pour comprendre l'échec, le reste est supprimé
            shutil.copyfile(journal_vm, params.journaux / f"vmware-{modele.nom}-{version}.log")
        shutil.rmtree(sortie, ignore_errors=True)
        if isinstance(exc, KeyboardInterrupt):
            journal.warning("Modèle %s : construction interrompue par l'utilisateur", modele.nom)
            raise  # Ctrl+C arrête tout, y compris une série de modèles
        journal.error("Modèle %s : échec de la construction : %s", modele.nom, exc)
        raise ErreurModele(f"{exc} Détails : {journal_construction}") from None

    duree = datetime.now() - debut
    infos = {
        "modele": modele.nom,
        "version": version,
        "date": datetime.now().isoformat(timespec="seconds"),
        "duree_minutes": round(duree.total_seconds() / 60, 1),
        "iso": iso.name,
        "empreinte": empreinte,
        "systeme": modele.systeme,
        "utilisateur": modele.utilisateur,
        "constructeur": "forgewright",
        "forgewright": __version__,
        "identifiants": IDENTIFIANTS,
    }
    (sortie / "modele.json").write_text(json.dumps(infos, indent=2, ensure_ascii=False), encoding="utf-8")
    journal.info("Modèle %s : version %s construite en %.0f min dans %s", modele.nom, version,
                 duree.total_seconds() / 60, sortie)
    # Sobriété : les versions précédentes qu'aucun clone n'utilise partent tout de suite (7 à 20 Go chacune).
    afficher("Nettoyage des anciennes versions du modèle :")
    nettoyer(params, journal, modele, appliquer=True, afficher=afficher)
    # Un paquet d'une version précédente n'a plus lieu d'être : la nouvelle version la remplace.
    from forgewright import paquets
    paquets.nettoyer_anciens(params, journal, modele, afficher=afficher)
    return sortie


def _normaliser(chemin: str, base: Path) -> str:
    chemin = chemin.replace("\\", "/")
    complet = Path(chemin) if (Path(chemin).is_absolute() or re.match(r"^[A-Za-z]:/", chemin)) else base / chemin
    # realpath suit les jonctions (C:\\VForge -> C:\\ForgeWright après le changement de nom du projet).
    return os.path.normcase(os.path.realpath(str(complet))).replace("\\", "/").lower()


def clones_dependants(params: Parametres, version: Path) -> list[Path]:
    """Disques de VM (sous labs/) dont le disque parent est dans cette version du modèle.

    Un clone lié note le chemin de son disque parent (parentFileNameHint) dans
    l'en-tête de son fichier .vmdk : on le lit sans charger tout le disque.
    Par prudence, un disque illisible (VM allumée, verrou) compte comme dépendant.
    """
    cible = _normaliser(str(version.resolve()), version) + "/"
    # Même version désignée par un autre chemin racine (clone créé sous C:\\VForge, avant le changement de nom) :
    # la fin du chemin, modeles/<modèle>/<version>/, suffit à la reconnaître. Dans le doute, on garde la version.
    fin = "/" + "/".join(version.parts[-3:]).lower() + "/"
    dependants = []
    if not params.labs.exists():
        return dependants
    for disque in params.labs.rglob("*.vmdk"):
        try:
            with disque.open("rb") as fichier:
                entete = fichier.read(65536).decode("latin-1", errors="replace")
        except OSError:
            dependants.append(disque)
            continue
        for ligne in entete.splitlines():
            if ligne.lower().startswith("parentfilenamehint"):
                parent = _normaliser(ligne.split("=", 1)[1].strip().strip('"'), disque.parent)
                if parent.startswith(cible) or fin in parent:
                    dependants.append(disque)
    return dependants


def nettoyer(params: Parametres, journal: Logger, modele: Modele, appliquer: bool = False,
             afficher=print) -> list[Path]:
    """Supprime les anciennes versions qu'aucun clone n'utilise. La plus récente est toujours gardée."""
    construites = versions(params, modele)
    supprimables = []
    for version in construites[:-1]:
        dependants = clones_dependants(params, version)
        if dependants:
            afficher(f"  {version.name} : gardée, utilisée par {len(dependants)} disque(s) de VM")
            continue
        supprimables.append(version)
        afficher(f"  {version.name} : inutilisée" + (" - supprimée" if appliquer else " - à supprimer"))
        if appliquer:
            shutil.rmtree(version)
            journal.info("Modèle %s : version %s supprimée", modele.nom, version.name)
    if construites:
        afficher(f"  {construites[-1].name} : version actuelle, gardée")
    return supprimables
