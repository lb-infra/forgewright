"""Ouverture de l'interface comme une application : fenêtre à part, sans barre d'adresse ni onglets.

Edge (installé avec Windows) ou Chrome/Chromium savent ouvrir une adresse en « mode application » (--app) :
l'interface a sa propre fenêtre et son icône dans la barre des tâches, comme un logiciel installé. Sans ces
navigateurs, la page s'ouvre dans le navigateur par défaut.

Une seule interface à la fois : son adresse est notée dans le dossier de données (fichier interface.json,
lisible par l'utilisateur seulement). Un second double-clic sur le raccourci rouvre la fenêtre de l'interface
déjà lancée au lieu d'en démarrer une autre ; si c'est une ancienne version, elle est d'abord fermée (sauf si une
tâche y tourne).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import urllib.request
import webbrowser
from pathlib import Path

from forgewright.processus import SANS_FENETRE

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
                             **SANS_FENETRE)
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


def deja_lancee(racine: Path) -> tuple[str, str] | None:
    """(adresse avec jeton, version) de l'interface déjà lancée et qui répond, sinon None."""
    try:
        infos = json.loads((racine / FICHIER).read_text(encoding="utf-8"))
        port, jeton = int(infos["port"]), str(infos["jeton"])
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/sante", timeout=2) as reponse:
            texte = reponse.read(100).decode("utf-8", errors="replace")
        if not texte.startswith("forgewright"):
            return None
        return f"http://127.0.0.1:{port}/?jeton={jeton}", texte.removeprefix("forgewright").strip() or "2.4.0"
    except (OSError, ValueError, KeyError):
        return None


def fermer(adresse: str, attente: float = 10) -> bool:
    """Ferme une interface restée ouverte (après une mise à jour). Faux si elle refuse : une tâche y tourne encore."""
    import http.client
    import time
    import urllib.parse

    url = urllib.parse.urlsplit(adresse)
    base = f"http://127.0.0.1:{url.port}"
    try:
        c = http.client.HTTPConnection("127.0.0.1", url.port, timeout=5)
        c.request("GET", f"/?{url.query}")
        reponse = c.getresponse()
        reponse.read()
        cookie = (reponse.getheader("Set-Cookie") or "").split(";")[0]
        c.close()
        c = http.client.HTTPConnection("127.0.0.1", url.port, timeout=5)
        c.request("POST", "/quitter", body="", headers={"Cookie": cookie, "Origin": base,
                                                         "Content-Type": "application/x-www-form-urlencoded"})
        if c.getresponse().status != 200:
            return False
        c.close()
    except (OSError, http.client.HTTPException):
        return False
    limite = time.monotonic() + attente
    while time.monotonic() < limite:
        try:
            urllib.request.urlopen(f"{base}/sante", timeout=1).close()
        except OSError:
            return True
        time.sleep(0.3)
    return False


def fermer_fenetre(titre: str, attente: float = 4) -> bool:
    """Ferme la fenêtre d'application qui affiche exactement ce titre (Windows), comme un clic sur sa croix.

    Un onglet du navigateur a un autre titre (« ... - Microsoft Edge ») : le navigateur de l'utilisateur n'est jamais
    fermé. Une page web ne peut pas fermer elle-même une fenêtre qu'elle n'a pas ouverte."""
    import time

    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        rappel_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        user32.EnumWindows.argtypes = [rappel_type, wintypes.LPARAM]
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.IsWindowVisible.argtypes = [wintypes.HWND]
        user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        trouvees = []

        def regarder(fenetre, _):
            texte, classe = ctypes.create_unicode_buffer(256), ctypes.create_unicode_buffer(64)
            user32.GetWindowTextW(fenetre, texte, 256)
            user32.GetClassNameW(fenetre, classe, 64)
            if texte.value == titre and classe.value.startswith("Chrome_WidgetWin") and user32.IsWindowVisible(fenetre):
                trouvees.append(fenetre)
            return True
        rappel = rappel_type(regarder)
        limite = time.monotonic() + attente
        while not trouvees and time.monotonic() < limite:
            time.sleep(0.25)
            user32.EnumWindows(rappel, 0)
        time.sleep(0.8 if trouvees else 0)   # le temps de lire que c'est fermé
        for fenetre in trouvees:
            user32.PostMessageW(fenetre, 0x0010, 0, 0)   # WM_CLOSE
        return bool(trouvees)
    except (OSError, AttributeError, ValueError):
        return False   # la page le dit : la fenêtre se ferme à la main


def ecran_virtualbox(titre: str, vm: str) -> bool:
    """Titre de la fenêtre de cette VM : « <vm> [En fonction] - Oracle VirtualBox », ou « <vm> (<instantané>) [...] - ... »."""
    return titre.startswith(f"{vm} ") and "VirtualBox" in titre


def montrer(reconnaitre, attente: float = 0) -> bool:
    """Amène au premier plan la première fenêtre dont le titre convient à reconnaitre(titre), même réduite (Windows).

    attente : secondes laissées à une fenêtre qui s'ouvre. Vrai si elle a été trouvée. Windows refuse le premier plan à
    un programme sans fenêtre, sauf s'il vient d'envoyer une entrée : un déplacement de souris nul suffit (même procédé
    que PowerToys). Sinon, la réduire puis la restaurer l'active aussi."""
    import time

    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        rappel_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        user32.EnumWindows.argtypes = [rappel_type, wintypes.LPARAM]
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        for nom in ("IsWindowVisible", "IsIconic", "SetForegroundWindow"):
            getattr(user32, nom).argtypes = [wintypes.HWND]
        user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.mouse_event.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_size_t]
        user32.mouse_event.restype = None
        trouvees = []

        def regarder(fenetre, _):
            texte = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(fenetre, texte, 256)
            if user32.IsWindowVisible(fenetre) and reconnaitre(texte.value):
                trouvees.append(fenetre)
            return True
        rappel = rappel_type(regarder)
        limite = time.monotonic() + attente
        while True:
            user32.EnumWindows(rappel, 0)
            if trouvees or time.monotonic() >= limite:
                break
            time.sleep(0.3)
        if not trouvees:
            return False
        fenetre, REDUIRE, RESTAURER = trouvees[0], 6, 9
        if user32.IsIconic(fenetre):
            user32.ShowWindow(fenetre, RESTAURER)
        user32.mouse_event(0x0001, 0, 0, 0, 0)   # déplacement de zéro pixel
        user32.SetForegroundWindow(fenetre)
        time.sleep(0.2)
        if user32.GetForegroundWindow() != fenetre:
            user32.ShowWindow(fenetre, REDUIRE)
            user32.ShowWindow(fenetre, RESTAURER)
            user32.SetForegroundWindow(fenetre)
        return True
    except (OSError, AttributeError, ValueError):
        return False


def version_installee() -> str:
    """Version écrite sur le disque : elle change dès la mise à jour, même si cette instance tourne encore."""
    try:
        texte = (Path(__file__).parent / "__init__.py").read_text(encoding="utf-8")
    except OSError:
        return ""
    trouve = re.search(r'__version__\s*=\s*"([^"]+)"', texte)
    return trouve.group(1) if trouve else ""


def relancer(python: str) -> None:
    """Rouvre ForgeWright dans un nouveau processus, indépendant de celui qui se ferme."""
    options = {}
    if os.name == "nt":
        options["creationflags"] = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        options["start_new_session"] = True
    subprocess.Popen([python, "-m", "forgewright", "web"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, **options)
