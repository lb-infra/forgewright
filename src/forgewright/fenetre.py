"""Ouverture de l'interface comme une application : fenêtre à part, sans barre d'adresse ni onglets.

Edge (installé avec Windows) ou Chrome/Chromium savent ouvrir une adresse en « mode application » (--app) :
l'interface a sa propre fenêtre et son icône dans la barre des tâches, comme un logiciel installé. Sans ces
navigateurs, la page s'ouvre dans le navigateur par défaut.

Une seule interface à la fois : son adresse est notée dans le dossier de données (fichier interface.json,
lisible par l'utilisateur seulement). Un second double-clic sur le raccourci rouvre la fenêtre de l'interface
déjà lancée au lieu d'en démarrer une autre.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import urllib.request
import webbrowser
from pathlib import Path

FICHIER = "interface.json"


def navigateur_application() -> str | None:
    """Navigateur capable du mode application, ou None."""
    if os.name == "nt":
        candidats = [Path(os.environ.get(v, "")) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
                     for v in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
        candidats += [Path(os.environ.get(v, "")) / "Google" / "Chrome" / "Application" / "chrome.exe"
                      for v in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")]
        return next((str(c) for c in candidats if c.is_file()), None)
    for nom in ("microsoft-edge", "google-chrome", "chromium", "chromium-browser"):
        if shutil.which(nom):
            return shutil.which(nom)
    return None


def ouvrir(adresse: str) -> None:
    navigateur = navigateur_application()
    if navigateur:
        try:
            subprocess.Popen([navigateur, f"--app={adresse}", "--window-size=1440,920"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return
        except OSError:
            pass
    webbrowser.open(adresse)


def noter(racine: Path, port: int, jeton: str) -> Path:
    chemin = racine / FICHIER
    chemin.write_text(json.dumps({"port": port, "jeton": jeton, "pid": os.getpid()}), encoding="utf-8")
    try:
        chemin.chmod(0o600)
    except OSError:
        pass
    return chemin


def oublier(racine: Path) -> None:
    chemin = racine / FICHIER
    try:
        if json.loads(chemin.read_text(encoding="utf-8")).get("pid") == os.getpid():
            chemin.unlink()
    except (OSError, ValueError):
        pass


def deja_lancee(racine: Path) -> str | None:
    """Adresse (avec jeton) de l'interface déjà lancée et qui répond, sinon None."""
    try:
        infos = json.loads((racine / FICHIER).read_text(encoding="utf-8"))
        port, jeton = int(infos["port"]), str(infos["jeton"])
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/sante", timeout=2) as reponse:
            if reponse.read() != b"forgewright":
                return None
        return f"http://127.0.0.1:{port}/?jeton={jeton}"
    except (OSError, ValueError, KeyError):
        return None
