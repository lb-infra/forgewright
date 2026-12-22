"""Diagnostic de l'installation : vérifie tout ce dont ForgeWright a besoin.

Chaque contrôle renvoie un état (ok, attention, erreur), un message et, si
possible, la commande qui corrige le problème. « forgewright diagnostic --corriger »
applique les corrections automatiques sûres.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from forgewright.processus import SANS_FENETRE
from forgewright.coffre import Coffre
from forgewright.config import Parametres
from forgewright.modeles import CATALOGUE, trouver_iso, ErreurModele

OK, ATTENTION, ERREUR = "ok", "attention", "erreur"
REGLE_PARE_FEU = "ForgeWright - Packer HTTP depuis VMnet8"
REGLE_PARE_FEU_HISTORIQUE = "VForge - Packer HTTP depuis VMnet8"  # créée par VForge 1.0.0, renommée par --corriger
CARTE_NAT = "VMware Network Adapter VMnet8"
PORTS_PACKER = "8100-8150"
VMRUN_WINDOWS = [
    Path(r"C:\Program Files (x86)\VMware\VMware Workstation\vmrun.exe"),
    Path(r"C:\Program Files\VMware\VMware Workstation\vmrun.exe"),
]


@dataclass
class Controle:
    nom: str
    etat: str
    message: str
    solution: str = ""


def _powershell(script: str) -> subprocess.CompletedProcess:
    return subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                          capture_output=True, text=True, timeout=60, **SANS_FENETRE)


def trouver_vmrun() -> Path | None:
    chemin = shutil.which("vmrun")
    if chemin:
        return Path(chemin)
    if os.name == "nt":
        return next((p for p in VMRUN_WINDOWS if p.exists()), None)
    return None


def _version(commande: list[str]) -> str:
    try:
        sortie = subprocess.run(commande, capture_output=True, text=True, timeout=30, **SANS_FENETRE)
        return (sortie.stdout or sortie.stderr).strip().splitlines()[0]
    except (OSError, IndexError, subprocess.SubprocessError):
        return "version inconnue"


def est_administrateur() -> bool:
    if os.name != "nt":
        return os.geteuid() == 0
    import ctypes
    return bool(ctypes.windll.shell32.IsUserAnAdmin())


def regle_pare_feu_presente(nom: str = REGLE_PARE_FEU) -> bool:
    return _powershell(f"Get-NetFirewallRule -DisplayName '{nom}' -ErrorAction Stop").returncode == 0


def renommer_regle_historique() -> None:
    """Donne son nom actuel à la règle créée par VForge 1.0.0 (mêmes ports, même réseau)."""
    resultat = _powershell(f"Set-NetFirewallRule -DisplayName '{REGLE_PARE_FEU_HISTORIQUE}' "
                           f"-NewDisplayName '{REGLE_PARE_FEU}' -ErrorAction Stop")
    if resultat.returncode != 0:
        raise RuntimeError(resultat.stderr.strip() or "renommage de la règle impossible")


def creer_regle_pare_feu() -> None:
    """Autorise le serveur de préconfiguration de ForgeWright, uniquement depuis le réseau NAT de VMware."""
    script = (
        f"$ip = (Get-NetIPAddress -InterfaceAlias '{CARTE_NAT}' -AddressFamily IPv4 -ErrorAction Stop).IPAddress; "
        "$reseau = $ip.Substring(0, $ip.LastIndexOf('.')) + '.0/24'; "
        f"New-NetFirewallRule -DisplayName '{REGLE_PARE_FEU}' -Direction Inbound -Action Allow -Protocol TCP "
        f"-LocalPort {PORTS_PACKER} -LocalAddress $ip -RemoteAddress $reseau -Profile Any -ErrorAction Stop | Out-Null"
    )
    resultat = _powershell(script)
    if resultat.returncode != 0:
        raise RuntimeError(resultat.stderr.strip() or "création de la règle impossible")


def controler(params: Parametres) -> list[Controle]:
    controles = []

    version = f"{sys.version_info.major}.{sys.version_info.minor}"
    etat = OK if sys.version_info >= (3, 12) else ERREUR
    controles.append(Controle("Python", etat, version, "" if etat == OK else "Installer Python 3.12 ou plus récent"))

    absents = [nom for nom, chemin in params.dossiers().items() if not chemin.exists()]
    controles.append(Controle("Dossiers de données", ERREUR if absents else OK,
                              f"manquants : {', '.join(absents)}" if absents else str(params.racine),
                              "forgewright diagnostic --corriger" if absents else ""))

    coffre = Coffre(params.coffre).existe()
    controles.append(Controle("Coffre de secrets", OK if coffre else ERREUR, "présent" if coffre else "absent",
                              "" if coffre else "forgewright coffre creer"))

    vmrun = trouver_vmrun()
    controles.append(Controle("VMware Workstation", OK if vmrun else ERREUR,
                              str(vmrun) if vmrun else "vmrun introuvable",
                              "" if vmrun else "Installer VMware Workstation Pro (gratuit)"))
    if vmrun:
        disques = vmrun.parent / ("vmware-vdiskmanager.exe" if os.name == "nt" else "vmware-vdiskmanager")
        controles.append(Controle("Outil de disques VMware", OK if disques.exists() else ERREUR,
                                  "présent" if disques.exists() else "vmware-vdiskmanager introuvable",
                                  "" if disques.exists() else "Réparer l'installation de VMware Workstation"))

    for modele in CATALOGUE.values():
        try:
            iso = trouver_iso(params, modele)
            controles.append(Controle(f"ISO {modele.nom}", OK, iso.name))
        except ErreurModele:
            controles.append(Controle(f"ISO {modele.nom}", ERREUR, "absent",
                                      f"forgewright depot telecharger {modele.nom}"))

    if os.name == "nt":
        presente = regle_pare_feu_presente()
        historique = not presente and regle_pare_feu_presente(REGLE_PARE_FEU_HISTORIQUE)
        etat = OK if presente else ATTENTION if historique else ERREUR
        message = ("règle présente" if presente else
                   "règle présente sous l'ancien nom VForge (elle fonctionne)" if historique else "règle absente")
        controles.append(Controle("Pare-feu (préconfiguration)", etat, message,
                                  "" if presente else "forgewright diagnostic --corriger (PowerShell en Administrateur)"))
    return controles


def corriger(params: Parametres, afficher=print) -> None:
    """Applique les corrections automatiques sûres."""
    crees = params.initialiser()
    if crees:
        afficher(f"Dossiers créés : {len(crees)}")
    if os.name == "nt" and not regle_pare_feu_presente():
        if not est_administrateur():
            afficher("Règle de pare-feu : relancer cette commande dans un PowerShell en Administrateur.")
        elif regle_pare_feu_presente(REGLE_PARE_FEU_HISTORIQUE):
            renommer_regle_historique()
            afficher(f"Règle de pare-feu renommée : {REGLE_PARE_FEU}")
        else:
            creer_regle_pare_feu()
            afficher(f"Règle de pare-feu créée : {REGLE_PARE_FEU}")
