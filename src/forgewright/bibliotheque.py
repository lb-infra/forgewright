"""Bibliothèque de VMware Workstation : les VM des labs rangées dans un dossier « ForgeWright », un sous-dossier par lab.

vmrun crée et démarre les VM sans les inscrire dans la bibliothèque (le volet de gauche de Workstation) :
sans ce module, l'utilisateur ne les voit pas et doit passer par Fichier > Ouvrir. La bibliothèque est un
simple fichier texte de Workstation (inventory.vmls, dans %APPDATA%\\VMware sous Windows) :

    vmlist8.config = "folder8"              <- dossier (Type 2)
    vmlist8.Type = "2"
    vmlist8.DisplayName = "ForgeWright"
    vmlist8.ParentID = "0"                  <- 0 : racine de la bibliothèque
    vmlist51.config = "C:\\ForgeWright\\labs\\essai-web\\SRV-BDD\\SRV-BDD.vmx"
    vmlist51.ParentID = "8"                 <- rangée dans le dossier 8

Workstation garde la bibliothèque en mémoire et réécrit le fichier en quittant : une modification faite pendant
qu'il est ouvert serait perdue. Le fichier n'est donc modifié que Workstation fermé (sinon la synchronisation est
reportée au prochain passage), avec une copie de sauvegarde. Seules les entrées des VM rangées sous le dossier
des labs de ForgeWright sont ajoutées, déplacées ou retirées : le reste de la bibliothèque n'est jamais touché.
Les modèles n'y sont volontairement pas inscrits : les allumer ou les modifier casserait les clones liés.
"""

from __future__ import annotations

import os
import re
import secrets
import shutil
import subprocess
from pathlib import Path, PureWindowsPath

from forgewright.processus import SANS_FENETRE

DOSSIER_RACINE = "ForgeWright"
DOSSIER_HISTORIQUE = "VForge"  # nom du dossier avant la version 2.0.0, renommé au premier passage
LIGNE = re.compile(r'^\s*([^=]+?)\s*=\s*"(.*)"\s*$')
ENTREE = re.compile(r"^vmlist(\d+)\.(.+)$", re.I)


def chemin_par_defaut() -> Path:
    if os.name == "nt":
        return Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / "VMware" / "inventory.vmls"
    return Path.home() / ".vmware" / "inventory.vmls"


def workstation_ouvert() -> bool:
    """Vrai si l'interface de Workstation tourne (vmware.exe ; les VM lancées par vmrun sont des vmware-vmx)."""
    try:
        if os.name == "nt":
            sortie = subprocess.run(["tasklist", "/FI", "IMAGENAME eq vmware.exe", "/NH"], capture_output=True,
                                    text=True, timeout=30, **SANS_FENETRE).stdout
            return "vmware.exe" in sortie.lower()
        return subprocess.run(["pgrep", "-x", "vmware"], capture_output=True, timeout=30, **SANS_FENETRE).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return True  # dans le doute, on ne touche pas au fichier


def _cle(chemin: str | Path) -> str:
    # realpath suit les jonctions : après la migration, C:\\VForge (jonction) et C:\\ForgeWright désignent la même VM.
    return os.path.normcase(os.path.realpath(str(chemin))).replace("\\", "/").lower()


def _uuid_vmx(vmx: Path) -> str:
    try:
        texte = vmx.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    trouve = re.search(r'^uuid\.bios\s*=\s*"([^"]+)"', texte, re.M | re.I)
    return trouve.group(1) if trouve else ""


class Bibliotheque:
    def __init__(self, texte: str = "") -> None:
        self.encodage = "windows-1252"
        self.entrees: dict[int, dict[str, str]] = {}
        self.index: list[dict[str, str]] = []   # métadonnées de recherche de Workstation (index<N>.*)
        self.autres: list[tuple[str, str]] = []
        index: dict[int, dict[str, str]] = {}
        for ligne in texte.splitlines():
            trouve = LIGNE.match(ligne)
            if not trouve:
                continue
            cle, valeur = trouve.groups()
            if cle.lower() == ".encoding":
                self.encodage = valeur
                continue
            entree = ENTREE.match(cle)
            if entree:
                self.entrees.setdefault(int(entree.group(1)), {})[entree.group(2)] = valeur
                continue
            numero = re.match(r"^index(\d+)\.(.+)$", cle, re.I)
            if numero:
                index.setdefault(int(numero.group(1)), {})[numero.group(2)] = valeur
            elif cle.lower() != "index.count":
                self.autres.append((cle, valeur))
        self.index = [index[n] for n in sorted(index)]

    # --- lecture -------------------------------------------------------------------------------------------
    def _champ(self, numero: int, nom: str) -> str:
        return next((v for k, v in self.entrees[numero].items() if k.lower() == nom.lower()), "")

    def dossiers(self, parent: int) -> dict[str, int]:
        return {self._champ(n, "DisplayName"): n for n in self.entrees
                if self._champ(n, "Type") == "2" and self._champ(n, "ParentID") == str(parent)}

    def machines(self) -> list[dict]:
        """VM de la bibliothèque : fichier .vmx, nom affiché et dossier qui les contient (« » à la racine)."""
        dossiers = {str(n): self._champ(n, "DisplayName") for n in self.entrees if self._champ(n, "Type") == "2"}
        return [{"ref": self._champ(n, "config"), "nom": self._champ(n, "DisplayName") or
                 PureWindowsPath(self._champ(n, "config")).stem, "groupe": dossiers.get(self._champ(n, "ParentID"), "")}
                for n in sorted(self.entrees) if self._champ(n, "config").lower().endswith(".vmx")]

    def vm(self, vmx: str | Path) -> int | None:
        cible = _cle(vmx)
        return next((n for n in self.entrees
                     if self._champ(n, "Type") != "2" and self._champ(n, "config")
                     and _cle(self._champ(n, "config")) == cible), None)

    def enfants(self, parent: int) -> list[int]:
        return [n for n in self.entrees if self._champ(n, "ParentID") == str(parent)]

    # --- modification --------------------------------------------------------------------------------------
    def _nouveau_numero(self) -> int:
        return max(self.entrees, default=0) + 1

    def _rang(self, parent: int) -> str:
        return str(len(self.enfants(parent)))

    def dossier(self, nom: str, parent: int = 0) -> int:
        """Numéro du dossier, créé s'il manque."""
        existant = self.dossiers(parent).get(nom)
        if existant is not None:
            return existant
        numero = self._nouveau_numero()
        brut = secrets.token_hex(16)
        uuid = " ".join(brut[i:i + 2] for i in range(0, 16, 2)) + "-" + " ".join(brut[i:i + 2] for i in range(16, 32, 2))
        self.entrees[numero] = {"config": f"folder{numero}", "Type": "2", "DisplayName": nom,
                                "ParentID": str(parent), "ItemID": str(numero), "SeqID": self._rang(parent),
                                "IsFavorite": "FALSE", "UUID": f"folder:{uuid}", "Expanded": "TRUE"}
        return numero

    def ranger_vm(self, vmx: Path, nom: str, parent: int) -> str:
        """Ajoute la VM dans le dossier, ou l'y déplace. Renvoie « ajoutée », « déplacée » ou « »."""
        numero = self.vm(vmx)
        if numero is not None:
            entree = self.entrees[numero]
            if self._champ(numero, "ParentID") == str(parent) and self._champ(numero, "DisplayName") == nom:
                return ""
            for cle in [c for c in entree if c.lower() in ("parentid", "displayname", "seqid")]:
                del entree[cle]
            entree.update({"DisplayName": nom, "ParentID": str(parent), "SeqID": self._rang(parent)})
            return "déplacée"
        numero = self._nouveau_numero()
        entree = {"config": str(vmx), "DisplayName": nom, "ParentID": str(parent), "ItemID": str(numero),
                  "SeqID": self._rang(parent), "IsFavorite": "FALSE", "IsClone": "TRUE", "CfgVersion": "8",
                  "State": "normal"}
        uuid = _uuid_vmx(vmx)
        if uuid:
            entree["UUID"] = uuid
        entree["IsCfgPathNormalized"] = "TRUE"
        self.entrees[numero] = entree
        return "ajoutée"

    def retirer(self, numero: int) -> None:
        chemin = self._champ(numero, "config")
        del self.entrees[numero]
        if chemin and self._champ_type_vm(chemin):
            self.index = [i for i in self.index if _cle(i.get("id", "")) != _cle(chemin)]

    @staticmethod
    def _champ_type_vm(chemin: str) -> bool:
        return chemin.lower().endswith(".vmx")

    # --- écriture ------------------------------------------------------------------------------------------
    def texte(self) -> str:
        lignes = [f'.encoding = "{self.encodage}"']
        for numero in sorted(self.entrees):
            lignes += [f'vmlist{numero}.{cle} = "{valeur}"' for cle, valeur in self.entrees[numero].items()]
        lignes += [f'{cle} = "{valeur}"' for cle, valeur in self.autres]
        for rang, entree in enumerate(self.index):
            lignes += [f'index{rang}.{cle} = "{valeur}"' for cle, valeur in entree.items()]
        lignes.append(f'index.count = "{len(self.index)}"')
        return "\r\n".join(lignes) + "\r\n"


def synchroniser(labs: dict[str, dict[str, Path]], racine_labs: Path, fichier: Path | None = None,
                 ouvert=workstation_ouvert) -> dict:
    """Range les VM existantes des labs dans ForgeWright/<lab> et retire les entrées de VM de labs disparues.

    labs : {lab: {machine: chemin du .vmx}}. Renvoie {"reporte": bool, "ajoutees": [...], "deplacees": [...],
    "retirees": [...]} ; rien n'est écrit si Workstation est ouvert ou s'il n'y a rien à changer."""
    fichier = fichier or chemin_par_defaut()
    bilan = {"reporte": False, "ajoutees": [], "deplacees": [], "retirees": [], "fichier": fichier}
    if ouvert():
        bilan["reporte"] = True
        return bilan
    texte = ""
    if fichier.exists():
        brut = fichier.read_bytes()
        entete = re.search(rb'^\.encoding\s*=\s*"([^"]+)"', brut, re.M)
        texte = brut.decode(entete.group(1).decode("ascii") if entete else "utf-8", errors="replace")
    biblio = Bibliotheque(texte)
    racine = _cle(racine_labs) + "/"

    # Entrées de VM de labs dont le .vmx n'existe plus (lab détruit, machine retirée).
    vivantes = {_cle(vmx) for machines in labs.values() for vmx in machines.values() if vmx.exists()}
    for numero in list(biblio.entrees):
        chemin = biblio._champ(numero, "config")
        if chemin.lower().endswith(".vmx") and _cle(chemin).startswith(racine) and _cle(chemin) not in vivantes:
            nom = biblio._champ(numero, "DisplayName") or PureWindowsPath(chemin).stem
            biblio.retirer(numero)
            bilan["retirees"].append(nom)

    # Dossier créé par VForge 1.0.0 : renommé (s'il n'y a pas déjà un dossier ForgeWright), son contenu est gardé.
    historique = biblio.dossiers(0).get(DOSSIER_HISTORIQUE)
    if historique is not None and DOSSIER_RACINE not in biblio.dossiers(0):
        entree = biblio.entrees[historique]
        for cle in [c for c in entree if c.lower() == "displayname"]:
            del entree[cle]
        entree["DisplayName"] = DOSSIER_RACINE
        bilan["deplacees"].append(f"dossier {DOSSIER_HISTORIQUE} renommé {DOSSIER_RACINE}")

    if any(vmx.exists() for machines in labs.values() for vmx in machines.values()):
        dossier_racine = biblio.dossier(DOSSIER_RACINE)
        for lab, machines in sorted(labs.items()):
            presentes = {nom: vmx for nom, vmx in machines.items() if vmx.exists()}
            if not presentes:
                continue
            dossier_lab = biblio.dossier(lab, dossier_racine)
            for nom, vmx in sorted(presentes.items()):
                action = biblio.ranger_vm(vmx, nom, dossier_lab)
                if action == "ajoutée":
                    bilan["ajoutees"].append(f"{lab}/{nom}")
                elif action == "déplacée":
                    bilan["deplacees"].append(f"{lab}/{nom}")

    # Dossiers de labs vides (lab détruit), puis le dossier ForgeWright lui-même (ou l'ancien dossier VForge, s'il
    # reste à côté d'un dossier ForgeWright) s'il ne contient plus rien.
    for nom_racine in (DOSSIER_RACINE, DOSSIER_HISTORIQUE):
        numero_racine = biblio.dossiers(0).get(nom_racine)
        if numero_racine is None:
            continue
        for nom, numero in biblio.dossiers(numero_racine).items():
            if not biblio.enfants(numero) and nom not in labs:
                del biblio.entrees[numero]
        if not biblio.enfants(numero_racine):
            del biblio.entrees[numero_racine]

    if not (bilan["ajoutees"] or bilan["deplacees"] or bilan["retirees"]):
        nouveau = biblio.texte()
        if not texte or Bibliotheque(texte).texte() == nouveau:
            return bilan
    contenu = biblio.texte()
    try:
        donnees = contenu.encode(biblio.encodage)
    except (UnicodeEncodeError, LookupError):  # chemin hors de l'encodage du fichier : passage en UTF-8
        biblio.encodage = "UTF-8"
        donnees = biblio.texte().encode("utf-8")
    fichier.parent.mkdir(parents=True, exist_ok=True)
    if fichier.exists():
        shutil.copyfile(fichier, fichier.with_name(fichier.name + ".forgewright.bak"))
    temporaire = fichier.with_name(fichier.name + ".forgewright.tmp")
    temporaire.write_bytes(donnees)
    os.replace(temporaire, fichier)
    return bilan


def labs_existants(params) -> dict[str, dict[str, Path]]:
    """Machines VMware de tous les labs, d'après leur etat.json (les labs dans Proxmox n'ont pas de .vmx)."""
    import json

    labs: dict[str, dict[str, Path]] = {}
    if not params.labs.exists():
        return labs
    for etat in sorted(params.labs.glob("*/etat.json")):
        try:
            donnees = json.loads(etat.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        machines = {nom: Path(m["vmx"]) for nom, m in donnees.get("machines", {}).items() if m.get("vmx")}
        if machines:
            labs[donnees.get("lab", etat.parent.name)] = machines
    return labs
