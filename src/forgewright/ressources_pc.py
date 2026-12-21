"""Ressources du PC utiles avant de monter une infra : mémoire, disque des données, processeur.

Lues sans droits administrateur et sans dépendance : GlobalMemoryStatusEx (kernel32) sous Windows,
/proc/meminfo sous Linux ; espace libre du disque qui porte le dossier de données.
"""

from __future__ import annotations

import ctypes
import os
import shutil
from pathlib import Path


def memoire() -> tuple[int, int]:
    """(totale, disponible) en octets ; (0, 0) si illisible."""
    if os.name == "nt":
        class Etat(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        etat = Etat()
        etat.dwLength = ctypes.sizeof(Etat)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(etat)):
            return etat.ullTotalPhys, etat.ullAvailPhys
        return 0, 0
    try:
        valeurs = {}
        for ligne in Path("/proc/meminfo").read_text().splitlines():
            cle, _, reste = ligne.partition(":")
            valeurs[cle] = int(reste.split()[0]) * 1024
        return valeurs.get("MemTotal", 0), valeurs.get("MemAvailable", 0)
    except (OSError, ValueError, IndexError):
        return 0, 0


def disque(chemin: Path) -> tuple[int, int]:
    """(total, libre) en octets du disque qui porte chemin (ou son premier parent existant)."""
    for candidat in (chemin, *chemin.parents):
        if candidat.exists():
            usage = shutil.disk_usage(candidat)
            return usage.total, usage.free
    return 0, 0


def resume(racine: Path) -> dict:
    totale, dispo = memoire()
    disque_total, disque_libre = disque(racine)
    return {"memoire_totale": totale, "memoire_dispo": dispo, "disque_total": disque_total,
            "disque_libre": disque_libre, "processeurs": os.cpu_count() or 0}


def go(octets: int) -> str:
    return f"{octets / 1024**3:.0f} Go" if octets >= 10 * 1024**3 else f"{octets / 1024**3:.1f} Go"
