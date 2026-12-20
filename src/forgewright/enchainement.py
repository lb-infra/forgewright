"""Construction et test de plusieurs modèles d'affilée, sans surveillance.

Le mot de passe maître est vérifié une seule fois au départ, le PC est empêché
de se mettre en veille pendant le travail, un échec n'arrête pas les modèles
suivants, et un bilan lisible est écrit dans les journaux à la fin.
"""
from __future__ import annotations

import ctypes
import os
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from logging import Logger
from pathlib import Path

from forgewright.coffre import Coffre
from forgewright.config import Parametres
from forgewright.modeles import CATALOGUE, Modele
from forgewright import horloge

# Valeurs de SetThreadExecutionState (API Windows) : rester éveillé tant que ForgeWright travaille.
ES_CONTINUOUS, ES_SYSTEM_REQUIRED, ES_DISPLAY_REQUIRED = 0x80000000, 0x00000001, 0x00000002


@contextmanager
def sans_veille():
    """Empêche la mise en veille automatique de Windows pendant le bloc.

    L'écran reste allumé lui aussi : sur les portables récents (veille moderne, « Modern Standby »), éteindre
    l'écran fait entrer le PC en veille, et ES_SYSTEM_REQUIRED seul ne l'en empêche pas. Rabattre le couvercle
    met toujours le PC en veille.
    """
    actif = os.name == "nt"
    if actif:
        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED)
    try:
        yield
    finally:
        if actif:
            ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS)


@dataclass
class Etape:
    modele: str
    construction: str = "non faite"
    test: str = "non fait"
    minutes: float = 0.0
    details: list[str] = field(default_factory=list)

    @property
    def reussie(self) -> bool:
        return self.construction.startswith("ok") and self.test.startswith("ok")


def choisir(noms: list[str]) -> list[Modele]:
    if not noms:
        return list(CATALOGUE.values())
    inconnus = [n for n in noms if n not in CATALOGUE]
    if inconnus:
        raise ValueError(f"Modèle(s) inconnu(s) : {', '.join(inconnus)}. Voir : forgewright modele liste")
    return [CATALOGUE[n] for n in noms]


def verifier_maitre(params: Parametres, maitre: str) -> None:
    """Échoue tout de suite si le mot de passe est faux, plutôt qu'au bout d'une heure. Le coffre entier est
    déchiffré : la clé SSH n'existe pas forcément encore (premier modèle, ou nouveau nom depuis la 2.1.0) et sera
    créée par la construction."""
    Coffre(params.coffre).ouvrir(maitre)


def ecrire_bilan(params: Parametres, etapes: list[Etape], debut: datetime) -> Path:
    fin = datetime.now()
    lignes = [f"Bilan ForgeWright du {debut:%d/%m/%Y %H:%M} au {fin:%d/%m/%Y %H:%M}", ""]
    for e in etapes:
        etat = "RÉUSSI" if e.reussie else "À REVOIR"
        lignes.append(f"[{etat}] {e.modele} - construction : {e.construction} - test : {e.test} - {e.minutes:.0f} min")
        lignes += [f"    {d}" for d in e.details]
    ok = sum(e.reussie for e in etapes)
    lignes += ["", f"{ok} modèle(s) sur {len(etapes)} prêts."]
    chemin = params.journaux / f"bilan-{debut:%Y%m%d-%H%M}.txt"
    chemin.write_text("\n".join(lignes) + "\n", encoding="utf-8")
    return chemin


def enchainer(params: Parametres, journal: Logger, choisis: list[Modele], maitre: str,
              construire, tester, tester_seulement: bool = False, afficher=print) -> tuple[list[Etape], Path]:
    """`construire(modele)` renvoie le dossier construit ; `tester(modele)` renvoie la liste des résultats."""
    debut = datetime.now()
    etapes: list[Etape] = []
    with sans_veille():
        for i, modele in enumerate(choisis, 1):
            etape = Etape(modele.nom)
            etapes.append(etape)
            depart = horloge.secondes()
            afficher("")
            afficher(f"===== [{i}/{len(choisis)}] {modele.nom} - {modele.description} =====")
            if tester_seulement:
                etape.construction = "ok (version existante)"
            else:
                try:
                    dossier = construire(modele)
                    etape.construction = f"ok ({dossier.name})"
                except KeyboardInterrupt:
                    etape.construction = "interrompue"
                    etapes_restantes = [Etape(m.nom) for m in choisis[i:]]
                    etapes += etapes_restantes
                    break
                except Exception as exc:  # un échec ne doit pas bloquer les modèles suivants
                    journal.exception("Construction de %s", modele.nom)
                    etape.construction = "ÉCHEC"
                    etape.details.append(f"construction : {exc}")
            if etape.construction.startswith("ok"):
                try:
                    resultats = tester(modele)
                    rates = [r for r in resultats if not r.reussi]
                    etape.test = "ok" if not rates else f"ÉCHEC ({len(rates)} contrôle(s))"
                    etape.details += [f"contrôle raté : {r.nom} - {r.detail}" for r in rates]
                except KeyboardInterrupt:
                    etape.test = "interrompu"
                    etape.minutes = (horloge.secondes() - depart) / 60
                    break
                except Exception as exc:
                    journal.exception("Test de %s", modele.nom)
                    etape.test = "ÉCHEC"
                    etape.details.append(f"test : {exc}")
            etape.minutes = (horloge.secondes() - depart) / 60
            afficher(f"----- {modele.nom} : {'prêt' if etape.reussie else 'à revoir'} ({etape.minutes:.0f} min)")
    return etapes, ecrire_bilan(params, etapes, debut)
