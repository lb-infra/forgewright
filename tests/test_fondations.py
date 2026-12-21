import pytest
from typer.testing import CliRunner

from forgewright.cli import app
from forgewright.coffre import Coffre, ErreurCoffre, generer_mot_de_passe
from forgewright.config import SOUS_DOSSIERS, Parametres
from forgewright.journal import obtenir_journal

MAITRE = "mot-de-passe-maitre-solide"


@pytest.fixture
def params(tmp_path, monkeypatch):
    monkeypatch.setenv("FORGEWRIGHT_RACINE", str(tmp_path / "ForgeWright"))
    return Parametres.charger()


def test_initialisation(params):
    crees = params.initialiser()
    assert len(crees) == len(SOUS_DOSSIERS)
    assert params.initialiser() == []


def test_journal_ecrit_dans_un_fichier(params):
    obtenir_journal(params).info("test du journal")
    contenu = next(params.journaux.glob("*.log")).read_text(encoding="utf-8")
    assert "test du journal" in contenu


def test_coffre_aller_retour(params):
    coffre = Coffre(params.coffre)
    coffre.creer(MAITRE)
    coffre.definir(MAITRE, "lab1/admin", "Secret123!")
    assert coffre.lire(MAITRE, "lab1/admin") == "Secret123!"
    assert "Secret123!" not in coffre.chemin.read_text(encoding="utf-8")


def test_coffre_mauvais_mot_de_passe(params):
    coffre = Coffre(params.coffre)
    coffre.creer(MAITRE)
    with pytest.raises(ErreurCoffre, match="incorrect"):
        coffre.ouvrir("mauvais-mot-de-passe")


def test_coffre_maitre_trop_court(params):
    with pytest.raises(ErreurCoffre, match="12 caractères"):
        Coffre(params.coffre).creer("court")


def test_coffre_suppression(params):
    coffre = Coffre(params.coffre)
    coffre.creer(MAITRE)
    coffre.definir(MAITRE, "a", "b")
    coffre.supprimer(MAITRE, "a")
    assert coffre.ouvrir(MAITRE) == {}


def test_mots_de_passe_generes():
    mdp = generer_mot_de_passe()
    assert len(mdp) == 20
    assert any(c.isupper() for c in mdp) and any(c.isdigit() for c in mdp)
    simple = generer_mot_de_passe(simple=True)
    assert simple.startswith("Lab") and simple.endswith("!") and len(simple) == 8


def test_cli_init_et_coffre(params):
    runner = CliRunner()
    assert runner.invoke(app, ["init"]).exit_code == 0
    resultat = runner.invoke(app, ["coffre", "creer"], input=f"{MAITRE}\n{MAITRE}\n")
    assert resultat.exit_code == 0
    resultat = runner.invoke(app, ["coffre", "ajouter", "lab1/admin", "--generer", "--simple"], input=f"{MAITRE}\n")
    assert resultat.exit_code == 0
    resultat = runner.invoke(app, ["coffre", "liste"], input=f"{MAITRE}\n")
    assert "lab1/admin" in resultat.output
    journal = next(params.journaux.glob("*.log")).read_text(encoding="utf-8")
    assert "lab1/admin" in journal and "Lab" not in journal.split("lab1/admin")[0][-5:]



def test_ancien_dossier_de_donnees_repris(tmp_path, monkeypatch):
    """Installation faite sous l'ancien nom : l'ancien dossier (ou VFORGE_RACINE) sert tant qu'il n'est pas migré."""
    from forgewright import config
    nouveau, ancien = tmp_path / "ForgeWright", tmp_path / "VForge"
    monkeypatch.setattr(config, "RACINE", nouveau)
    monkeypatch.setattr(config, "RACINE_HISTORIQUE", ancien)
    monkeypatch.setattr(config, "RACINE_PERSONNELLE", nouveau)   # Linux : dossier personnel de l'étudiant
    monkeypatch.delenv("FORGEWRIGHT_RACINE", raising=False)
    monkeypatch.delenv("VFORGE_RACINE", raising=False)
    assert Parametres.charger().racine == nouveau          # installation neuve
    ancien.mkdir()
    assert Parametres.charger().racine == ancien           # données de VForge 1.0.0 pas encore déplacées
    nouveau.mkdir()
    assert Parametres.charger().racine == nouveau          # migration faite
    monkeypatch.setenv("VFORGE_RACINE", str(tmp_path / "disque"))
    assert Parametres.charger().racine == tmp_path / "disque"
    monkeypatch.setenv("FORGEWRIGHT_RACINE", str(tmp_path / "autre"))
    assert Parametres.charger().racine == tmp_path / "autre"
