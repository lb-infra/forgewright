"""Construction des modèles de VM (golden images) avec Packer.

Principes :
- l'ISO doit être présent dans le dépôt local et son empreinte SHA-512 doit
  figurer dans un fichier de sommes officiel (*SHA512SUMS*) à côté de lui ;
- chaque construction produit une nouvelle version dans son propre dossier
  (modeles/<nom>/<AAAAMMJJ-HHMM>) : une version existante n'est jamais écrasée,
  car des clones liés peuvent en dépendre ;
- le mot de passe de construction est aléatoire, passé par l'environnement
  (jamais sur la ligne de commande) et verrouillé à la fin ;
- la clé privée SSH de VForge est rangée dans le coffre chiffré, seule la clé
  publique est écrite en clair.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from datetime import datetime
from logging import Logger
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from vforge import __version__
from vforge.coffre import Coffre, generer_mot_de_passe
from vforge.config import Parametres

DOSSIER_PACKER = Path(__file__).parent / "packer"
SECRET_CLE_SSH = "ssh/vforge"
FICHIER_CLE_PUBLIQUE = "vforge_ed25519.pub"


class ErreurModele(Exception):
    """Erreur lors de la préparation ou de la construction d'un modèle."""


@dataclass(frozen=True)
class Modele:
    nom: str
    description: str
    motifs_iso: tuple[str, ...]
    systeme: str = "linux"
    utilisateur: str = "vforge"
    gabarit: str = ""
    variables: tuple[tuple[str, str], ...] = ()

    @property
    def dossier_packer(self) -> Path:
        return DOSSIER_PACKER / (self.gabarit or self.nom)

    @property
    def verification(self) -> str:
        """« sommes » : fichier de sommes officiel de l'éditeur ; « reference » : empreinte enregistrée."""
        return "sommes" if self.systeme == "linux" else "reference"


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
    "win11": Modele(
        "win11", "Windows 11 Entreprise évaluation (lab : contrôles TPM et Secure Boot contournés)",
        ISO_WINDOWS_11, systeme="windows", utilisateur="Administrateur", gabarit="windows",
        variables=(("image_index", "1"), ("vm_name", "win11"), ("guest_os_type", "windows11-64"),
                   ("poste_client", "true"))),
}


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
        conseil = (f"Le télécharger avec « vforge depot telecharger {modele.nom} »." if modele.systeme == "linux"
                   else "Le télécharger sur le Microsoft Evaluation Center, puis « vforge depot enregistrer ».")
        raise ErreurModele(f"Aucun ISO « {' ou '.join(modele.motifs_iso)} » dans {params.iso}. {conseil}")
    return isos[-1]


def sha512(chemin: Path) -> str:
    empreinte = hashlib.sha512()
    with chemin.open("rb") as fichier:
        for bloc in iter(lambda: fichier.read(1024 * 1024), b""):
            empreinte.update(bloc)
    return empreinte.hexdigest()


def verifier(params: Parametres, modele: Modele, iso: Path) -> str:
    """Vérifie l'ISO et renvoie l'empreinte au format attendu par Packer (algo:valeur)."""
    if modele.verification == "sommes":
        return "sha512:" + verifier_iso(iso)
    from vforge.depot import verifier_reference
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
            f"Aucune empreinte officielle pour {iso.name}. Lancer « vforge depot telecharger » "
            f"pour récupérer l'ISO et ses sommes officielles."
        )
    calculee = sha512(iso)
    if calculee != attendues[iso.name]:
        raise ErreurModele(f"Empreinte incorrecte pour {iso.name} : fichier corrompu ou modifié.")
    return calculee


def cle_publique_ssh(params: Parametres, coffre: Coffre, maitre: str) -> str:
    """Renvoie la clé publique SSH de VForge, et crée la paire au premier appel."""
    publique = params.coffre / FICHIER_CLE_PUBLIQUE
    if publique.exists() and SECRET_CLE_SSH in coffre.ouvrir(maitre):
        return publique.read_text(encoding="utf-8").strip()
    privee = Ed25519PrivateKey.generate()
    texte_prive = privee.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH, serialization.NoEncryption()
    ).decode("ascii")
    texte_public = privee.public_key().public_bytes(
        serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH
    ).decode("ascii") + " vforge"
    coffre.definir(maitre, SECRET_CLE_SSH, texte_prive)
    publique.write_text(texte_public + "\n", encoding="utf-8")
    return texte_public


def iso_outils_windows() -> Path:
    """ISO des VMware Tools pour Windows, livré dans le dossier de VMware Workstation."""
    from vforge.diagnostic import trouver_vmrun

    vmrun = trouver_vmrun()
    if vmrun:
        for candidat in (vmrun.parent / "windows.iso", vmrun.parent / "isoimages" / "windows.iso"):
            if candidat.exists():
                return candidat
    raise ErreurModele("ISO des VMware Tools pour Windows (windows.iso) introuvable dans le dossier de "
                       "VMware Workstation : réparer ou mettre à jour l'installation de VMware Workstation.")


def trouver_packer() -> str:
    chemin = shutil.which("packer")
    if not chemin:
        raise ErreurModele("Packer est introuvable : vérifier son installation et la variable PATH.")
    return chemin


def versions(params: Parametres, modele: Modele) -> list[Path]:
    dossier = params.modeles / modele.nom
    if not dossier.exists():
        return []
    return sorted(p for p in dossier.iterdir() if (p / "modele.json").exists())


def environnement_packer(params: Parametres, iso: Path, empreinte: str, sortie: Path,
                         mot_de_passe: str, cle_publique: str, headless: bool) -> dict[str, str]:
    env = dict(os.environ)
    env.update({
        "PACKER_PLUGIN_PATH": str(params.plugins_packer),
        "PACKER_CACHE_DIR": str(params.racine / "depot" / "packer-cache"),
        "CHECKPOINT_DISABLE": "1",
        "PKR_VAR_iso_url": iso.as_posix(),
        "PKR_VAR_iso_checksum": empreinte if ":" in empreinte else f"sha512:{empreinte}",
        "PKR_VAR_output_directory": sortie.as_posix(),
        "PKR_VAR_build_password": mot_de_passe,
        "PKR_VAR_ssh_public_key": cle_publique,
        "PKR_VAR_headless": "true" if headless else "false",
    })
    return env


def _executer(commande: list[str], env: dict[str, str], journal_packer: Path, afficher) -> int:
    with journal_packer.open("a", encoding="utf-8") as sortie:
        sortie.write(f"$ {' '.join(commande)}\n")
        processus = subprocess.Popen(commande, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     text=True, encoding="utf-8", errors="replace")
        interrompu = False
        while True:
            try:
                for ligne in processus.stdout:
                    sortie.write(ligne)
                    sortie.flush()
                    afficher(ligne.rstrip())
                break
            except KeyboardInterrupt:
                # Ctrl+C est aussi reçu par Packer : on le laisse éteindre la VM
                # et supprimer ses fichiers avant de rendre la main.
                interrompu = True
                afficher("Interruption demandée : Packer arrête la VM et nettoie, patienter...")
        code = processus.wait()
        if interrompu:
            raise ErreurModele("Construction interrompue. La VM et ses fichiers ont été nettoyés par Packer.")
        return code


def construire(params: Parametres, journal: Logger, modele: Modele, maitre: str,
               headless: bool = True, afficher=print) -> Path:
    """Construit une nouvelle version du modèle et renvoie son dossier."""
    packer = trouver_packer()
    iso = trouver_iso(params, modele)
    afficher(f"ISO : {iso.name} - vérification de l'empreinte...")
    empreinte = verifier(params, modele, iso)
    afficher("Empreinte conforme.")

    coffre = Coffre(params.coffre)
    cle_publique = cle_publique_ssh(params, coffre, maitre)

    version = datetime.now().strftime("%Y%m%d-%H%M")
    sortie = params.modeles / modele.nom / version
    if sortie.exists():
        raise ErreurModele(f"La version {version} existe déjà : attendre une minute et relancer.")
    params.plugins_packer.mkdir(parents=True, exist_ok=True)
    params.journaux.mkdir(parents=True, exist_ok=True)
    journal_packer = params.journaux / f"packer-{modele.nom}-{version}.log"

    env = environnement_packer(params, iso, empreinte, sortie, generer_mot_de_passe(24), cle_publique, headless)
    env.update({f"PKR_VAR_{cle}": valeur for cle, valeur in modele.variables})
    if modele.systeme == "windows":
        from vforge.depot import preparer_openssh
        env["PKR_VAR_tools_iso"] = iso_outils_windows().as_posix()
        env["PKR_VAR_openssh_msi"] = preparer_openssh(params, afficher=afficher).as_posix()
    journal.info("Modèle %s : construction de la version %s depuis %s", modele.nom, version, iso.name)
    dossier = str(modele.dossier_packer)
    etapes = [["validate", dossier], ["build", "-timestamp-ui", dossier]]
    # « packer init » seulement si le module VMware manque : sinon il cherche à chaque
    # fois une version plus récente, que Smart App Control bloque (fichier non signé
    # téléchargé dans Temp), et il exige Internet alors que VForge doit fonctionner hors ligne.
    if not any(params.plugins_packer.rglob("packer-plugin-vmware_*")):
        etapes.insert(0, ["init", dossier])
    for etape in etapes:
        afficher(f"==> packer {etape[0]}")
        code = _executer([packer, *etape], env, journal_packer, afficher)
        if code != 0:
            journal.error("Modèle %s : échec de « packer %s » (code %d)", modele.nom, etape[0], code)
            raise ErreurModele(f"Échec de « packer {etape[0]} ». Détails : {journal_packer}")

    infos = {
        "modele": modele.nom,
        "version": version,
        "date": datetime.now().isoformat(timespec="seconds"),
        "iso": iso.name,
        "empreinte": empreinte,
        "systeme": modele.systeme,
        "utilisateur": modele.utilisateur,
        "vforge": __version__,
    }
    (sortie / "modele.json").write_text(json.dumps(infos, indent=2, ensure_ascii=False), encoding="utf-8")
    journal.info("Modèle %s : version %s construite dans %s", modele.nom, version, sortie)
    return sortie


def _normaliser(chemin: str, base: Path) -> str:
    chemin = chemin.replace("\\", "/")
    complet = Path(chemin) if (Path(chemin).is_absolute() or re.match(r"^[A-Za-z]:/", chemin)) else base / chemin
    return os.path.normcase(os.path.normpath(str(complet))).replace("\\", "/").lower()


def clones_dependants(params: Parametres, version: Path) -> list[Path]:
    """Disques de VM (sous labs/) dont le disque parent est dans cette version du modèle.

    Un clone lié note le chemin de son disque parent (parentFileNameHint) dans
    l'en-tête de son fichier .vmdk : on le lit sans charger tout le disque.
    Par prudence, un disque illisible (VM allumée, verrou) compte comme dépendant.
    """
    cible = _normaliser(str(version.resolve()), version) + "/"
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
                if parent.startswith(cible):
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
