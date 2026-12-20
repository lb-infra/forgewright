"""Horloge des délais d'attente, arrêtée pendant la veille du PC.

Sous Windows, time.monotonic() continue d'avancer pendant la veille : un PC qui s'endort au milieu d'une
construction se réveille avec un délai déjà écoulé, et la construction échoue pour rien. Windows fournit une
horloge qui ne compte pas la veille (QueryUnbiasedInterruptTime, en centaines de nanosecondes). Sous Linux,
time.monotonic() ne compte déjà pas la mise en veille.
"""
import ctypes
import os
import time


def secondes() -> float:
    """Secondes écoulées depuis un instant fixe, hors veille du PC."""
    if os.name == "nt":
        valeur = ctypes.c_ulonglong()
        if ctypes.windll.kernel32.QueryUnbiasedInterruptTime(ctypes.byref(valeur)):
            return valeur.value / 10_000_000
    return time.monotonic()
