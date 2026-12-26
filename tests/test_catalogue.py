import os
from pathlib import Path

import pytest

from forgewright import catalogue, raccourcis
from forgewright.config import Parametres
from forgewright.topologie import EXEMPLES, resoudre


@pytest.fixture
def params(tmp_path, monkeypatch):
    monkeypatch.setenv("FORGEWRIGHT_RACINE", str(tmp_path / "ForgeWright"))
    p = Parametres.charger()
    p.initialiser()
    return p


def test_resoudre_un_exemple_par_son_nom(tmp_path):
    assert resoudre("exemples/essai-glpi.yml") == EXEMPLES / "essai-glpi.yml"
    assert resoudre("essai-glpi") == EXEMPLES / "essai-glpi.yml"
    # Chemin enregistré par un lab déployé avant le déplacement des exemples dans le paquet.
    assert resoudre(Path("C:/Dev/forgewright/exemples/essai-https-modif.yml")).name == "essai-https-modif.yml"
    propre = tmp_path / "essai-glpi.yml"
    propre.write_text("lab: x\n", encoding="utf-8")
    assert resoudre(propre) == propre            # un fichier existant passe toujours avant l'exemple
    assert resoudre(tmp_path / "absent.yml") == tmp_path / "absent.yml"


def test_catalogue_classe_les_exemples(params):
    infras = {i.nom: i for i in catalogue.infras(params)}
    assert infras["essai-https-modif"].modification and infras["pve-ad"].proxmox
    assert not any(i.erreurs for i in infras.values())
    assert infras["essai-glpi"].description.startswith("Essai de GLPI")
    assert "forgewright lab deployer exemples/essai-https.yml" in infras["essai-https"].commandes


def test_compatibilite_selon_l_hyperviseur(params):
    glpi = catalogue.trouver(params, "essai-glpi")
    ok, raisons = catalogue.compatibilite(params, glpi, "vmware", prets=set())
    assert not ok and "modèle debian13 à construire d'abord" in raisons
    ok, raisons = catalogue.compatibilite(params, glpi, "virtualbox", prets={"debian13", "winserver2025-core"})
    assert ok, raisons    # sans modèle OPNsense, VirtualBox déploie le lab sans pare-feu
    ok, raisons = catalogue.compatibilite(params, catalogue.trouver(params, "essai-ad"), "virtualbox",
                                          prets={"debian13", "winserver2025-core", "opnsense"})
    assert not ok and any("win11" in r for r in raisons)
    assert not catalogue.compatibilite(params, catalogue.trouver(params, "pve-ad"), "vmware", prets=set())[0]


def test_copie_d_un_exemple_avec_son_csv_sans_ecraser(params):
    web = catalogue.trouver(params, "essai-web")
    cible = catalogue.copier_infra(params, web)
    assert cible.parent == catalogue.dossier_infras(params)
    assert (cible.parent / "utilisateurs-essai.csv").is_file()
    cible.write_text(cible.read_text(encoding="utf-8") + "# modifié\n", encoding="utf-8")
    catalogue.copier_infra(params, web)
    assert cible.read_text(encoding="utf-8").endswith("# modifié\n")
    # La copie devient « mon infra » et masque l'exemple du même nom.
    perso = catalogue.trouver(params, "essai-web")
    assert perso.origine == "perso" and catalogue.copier_infra(params, perso) == cible


# Python refuse les chemins Linux sous Windows ; ce test tourne sous Linux à chaque envoi sur GitHub.
@pytest.mark.skipif(os.name == "nt", reason="raccourci .desktop : Linux seulement")
def test_raccourci_linux(tmp_path, monkeypatch):
    monkeypatch.setattr(raccourcis.os, "name", "posix")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    [fichier] = raccourcis.creer()
    texte = fichier.read_text(encoding="utf-8")
    assert "Exec=" in texte and "-m forgewright web" in texte and "forgewright.png" in texte
    assert raccourcis.retirer() == [fichier] and not fichier.exists()
