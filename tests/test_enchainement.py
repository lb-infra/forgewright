from types import SimpleNamespace
from pathlib import Path
import logging

import pytest

from forgewright import enchainement
from forgewright.config import Parametres
from forgewright.modeles import CATALOGUE


@pytest.fixture
def params(tmp_path, monkeypatch):
    monkeypatch.setenv("FORGEWRIGHT_RACINE", str(tmp_path / "ForgeWright"))
    p = Parametres.charger()
    p.initialiser()
    return p


def test_choisir_tous_et_inconnu():
    assert len(enchainement.choisir([])) == len(CATALOGUE)
    with pytest.raises(ValueError, match="inconnu"):
        enchainement.choisir(["windows98"])


def test_un_echec_n_arrete_pas_la_suite(params):
    params.journaux.mkdir(parents=True, exist_ok=True)
    choisis = enchainement.choisir(["debian13", "win11"])

    def construire(m):
        if m.nom == "debian13":
            raise RuntimeError("disque plein")
        return Path("20261207-0100")

    tester = lambda m: [SimpleNamespace(nom="SSH", reussi=True, detail="")]
    etapes, bilan = enchainement.enchainer(params, logging.getLogger("t"), choisis, "x",
                                           construire, tester, afficher=lambda _: None)
    assert [e.reussie for e in etapes] == [False, True]
    assert etapes[0].test == "non fait"
    texte = bilan.read_text(encoding="utf-8")
    assert "disque plein" in texte and "1 modèle(s) sur 2 prêts" in texte


def test_ctrl_c_arrete_toute_la_serie(params):
    choisis = enchainement.choisir(["debian13", "win11"])

    def construire(m):
        raise KeyboardInterrupt

    etapes, bilan = enchainement.enchainer(params, logging.getLogger("t"), choisis, "x",
                                           construire, lambda m: [], afficher=lambda _: None)
    assert [e.construction for e in etapes] == ["interrompue", "non faite"]


def test_mot_de_passe_verifie_sans_cle_ssh(tmp_path, monkeypatch):
    """Coffre sans clé SSH (installation neuve, ou clé renommée en 2.1.0) : seul le mot de passe compte."""
    from forgewright.coffre import Coffre, ErreurCoffre
    monkeypatch.setenv("FORGEWRIGHT_RACINE", str(tmp_path / "ForgeWright"))
    p = Parametres.charger()
    p.initialiser()
    Coffre(p.coffre).creer("maitre-de-test-1")
    enchainement.verifier_maitre(p, "maitre-de-test-1")
    with pytest.raises(ErreurCoffre):
        enchainement.verifier_maitre(p, "mauvais-mot-de-passe")
