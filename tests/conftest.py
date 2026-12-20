"""Réglages communs aux tests."""
import sys

# Les tests chargent des scripts des gabarits (premier démarrage d'OPNsense) : sans cache Python dans ces dossiers,
# l'installation par pip ne voit pas de faux paquet « __pycache__ » parmi les gabarits.
sys.dont_write_bytecode = True
