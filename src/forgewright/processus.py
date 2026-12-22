"""Lancement des outils en ligne de commande (VBoxManage, vmrun, PowerShell...) sans fenêtre noire sous Windows.

Ouverte par son raccourci (pythonw.exe), l'interface n'a pas de console : Windows en créerait une, visible, à chaque
commande lancée, donc à chaque lecture de l'état des VM. Tout appel à subprocess reçoit ces options.
"""

from __future__ import annotations

import subprocess

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)   # 0 hors de Windows : sans effet
SANS_FENETRE = {"creationflags": CREATE_NO_WINDOW}
