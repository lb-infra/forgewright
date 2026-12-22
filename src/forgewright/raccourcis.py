"""Raccourci « ForgeWright » dans le menu Démarrer (Windows) ou la liste des applications (Linux).

Le raccourci lance l'interface avec l'interpréteur Python de l'installation (pythonw.exe sous Windows :
aucune fenêtre de console). Python est signé par la Python Software Foundation : le raccourci fonctionne
avec Smart App Control activé, sans exécutable ForgeWright à signer.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from forgewright.processus import SANS_FENETRE

NOM = "ForgeWright"
ICONES = Path(__file__).parent / "ressources" / "web"


class ErreurRaccourci(Exception):
    pass


def interpreteur_graphique() -> Path:
    """pythonw.exe à côté de python.exe (Windows), sinon l'interpréteur courant."""
    executable = Path(sys.executable)
    if os.name == "nt":
        sans_console = executable.with_name("pythonw.exe")
        if sans_console.exists():
            return sans_console
    return executable


def _powershell(script: str, variables: dict[str, str]) -> str:
    """Exécute un script PowerShell ; les chemins passent par l'environnement (aucun échappement à gérer)."""
    resultat = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                              capture_output=True, text=True, env=dict(os.environ, **variables), timeout=60, **SANS_FENETRE)
    if resultat.returncode != 0:
        raise ErreurRaccourci(f"PowerShell : {resultat.stderr.strip() or resultat.stdout.strip()}")
    return resultat.stdout.strip()


CREER_LNK = r"""
$ErrorActionPreference = 'Stop'
$dossiers = @([Environment]::GetFolderPath('Programs'))
if ($env:FW_BUREAU -eq '1') { $dossiers += [Environment]::GetFolderPath('Desktop') }
$shell = New-Object -ComObject WScript.Shell
foreach ($dossier in $dossiers) {
    $chemin = Join-Path $dossier 'ForgeWright.lnk'
    $lien = $shell.CreateShortcut($chemin)
    $lien.TargetPath = $env:FW_CIBLE
    $lien.Arguments = '-m forgewright web'
    $lien.WorkingDirectory = $env:USERPROFILE
    $lien.IconLocation = $env:FW_ICONE
    $lien.Description = 'ForgeWright : labs SISR (interface locale)'
    $lien.Save()
    Write-Output $chemin
}
"""

RETIRER_LNK = r"""
foreach ($dossier in @([Environment]::GetFolderPath('Programs'), [Environment]::GetFolderPath('Desktop'))) {
    $chemin = Join-Path $dossier 'ForgeWright.lnk'
    if (Test-Path $chemin) { Remove-Item $chemin; Write-Output $chemin }
}
"""


def fichier_desktop() -> Path:
    base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "applications" / "forgewright.desktop"


def contenu_desktop(python: Path) -> str:
    executable = f'"{python}"' if " " in str(python) else str(python)
    return ("[Desktop Entry]\nType=Application\nName=ForgeWright\n"
            "Comment=Labs SISR : déploiement et vérification d'infrastructures virtuelles\n"
            f"Exec={executable} -m forgewright web\nIcon={ICONES / 'forgewright.png'}\nTerminal=false\n"
            "Categories=Development;Education;System;\nStartupNotify=false\n")


def creer(bureau: bool = False) -> list[Path]:
    if os.name == "nt":
        sortie = _powershell(CREER_LNK, {"FW_CIBLE": str(interpreteur_graphique()),
                                         "FW_ICONE": str(ICONES / "forgewright.ico"), "FW_BUREAU": "1" if bureau else "0"})
        return [Path(ligne) for ligne in sortie.splitlines() if ligne.strip()]
    fichier = fichier_desktop()
    fichier.parent.mkdir(parents=True, exist_ok=True)
    fichier.write_text(contenu_desktop(interpreteur_graphique()), encoding="utf-8")
    fichier.chmod(0o755)
    return [fichier]


def retirer() -> list[Path]:
    if os.name == "nt":
        sortie = _powershell(RETIRER_LNK, {})
        return [Path(ligne) for ligne in sortie.splitlines() if ligne.strip()]
    fichier = fichier_desktop()
    if fichier.exists():
        fichier.unlink()
        return [fichier]
    return []
