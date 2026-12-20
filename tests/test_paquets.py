import json
import logging
import os
import time

import pytest

from forgewright import paquets
from forgewright.config import Parametres
from forgewright.modeles import CATALOGUE

JOURNAL = logging.getLogger("t")


def convertir_simule(source, destination, type_disque):
    """Simule vmware-vdiskmanager : « compression » = moitié du contenu, « décompression » = contenu doublé."""
    donnees = source.read_bytes()
    destination.write_bytes(donnees[: len(donnees) // 2] if type_disque == 5 else donnees * 2)


@pytest.fixture
def params(tmp_path, monkeypatch):
    monkeypatch.setenv("FORGEWRIGHT_RACINE", str(tmp_path / "ForgeWright"))
    p = Parametres.charger()
    p.initialiser()
    return p


def _version(params, nom="win11", version="20261207-2237"):
    dossier = params.modeles / nom / version
    dossier.mkdir(parents=True)
    (dossier / "disk.vmdk").write_bytes(b"D" * 8000)
    (dossier / "disk-000001.vmdk").write_bytes(b"instantane")
    (dossier / "nvram").write_bytes(b"nvram")
    (dossier / f"{nom}.vmsd").write_text('snapshot0.displayName = "forgewright-base"\n', encoding="utf-8")
    (dossier / f"{nom}.vmx").write_text(
        'memsize = "4096"\nnumvcpus = "2"\nfirmware = "efi"\nguestOS = "windows11-64"\n'
        'nvme0:0.fileName = "disk-000001.vmdk"\nextendedConfigFile = "win11.vmxf"\n', encoding="utf-8")
    (dossier / "modele.json").write_text(json.dumps({"date": "2026-12-07T22:37:00", "duree_minutes": 35.2,
                                                     "iso": "win11.iso", "vforge": "0.1.0"}), encoding="utf-8")
    return dossier


def test_paquet_puis_compression_puis_decompression(params):
    modele = CATALOGUE["win11"]
    version = _version(params)
    sortie = []
    paquet = paquets.empaqueter(params, JOURNAL, modele, convertir=convertir_simule, afficher=sortie.append)
    assert paquet == params.modeles_compresses / "win11" / "20261207-2237"
    assert any("50% de place en moins" in l for l in sortie)
    fiche = paquets.lire_fiche(paquet)
    assert fiche["disque"]["taille_paquet"] == 4000 and fiche["disque"]["taille_decompresse"] == 8000
    assert fiche["materiel"]["memoire_mo"] == "4096" and "Microsoft" in fiche["licence"]
    assert any("veille" in r for r in fiche["reglages_imposes"])
    vmx = (paquet / "win11.vmx").read_text(encoding="utf-8")
    assert 'nvme0:0.fileName = "disk.vmdk"' in vmx and "extendedConfigFile" not in vmx
    assert not (paquet / "win11.vmsd").exists() and not (paquet / "disk-000001.vmdk").exists()
    # Deuxième appel : rien n'est refait.
    assert paquets.empaqueter(params, JOURNAL, modele, convertir=lambda *a: pytest.fail("reconverti"),
                              afficher=lambda _: None) == paquet

    # Utilisée récemment : gardée prête, et son paquet en double supprimé (un seul exemplaire).
    paquets.noter_utilisation(version)
    attendu = paquets.taille(paquet)
    assert paquets.compresser(params, JOURNAL, jours=30, appliquer=True, afficher=lambda _: None) == attendu
    assert version.exists() and not paquet.exists()

    # Inutilisée depuis 31 jours : aperçu (paquet estimé), puis compression (paquet recréé, forme prête supprimée).
    ancien = time.time() - 31 * 86400
    os.utime(version / paquets.MARQUE_UTILISATION, (ancien, ancien))
    apercu = []
    assert paquets.compresser(params, JOURNAL, jours=30, afficher=apercu.append) > 0
    assert any("paquet estimé" in l for l in apercu) and version.exists()
    assert paquets.compresser(params, JOURNAL, jours=30, appliquer=True, convertir=convertir_simule,
                              afficher=lambda _: None) > 0
    assert not version.exists() and paquets.etat(params, modele)["etat"].startswith("compressé")

    # Déploiement suivant : décompression automatique, empreinte vérifiée, paquet supprimé.
    prete = paquets.version_prete(params, JOURNAL, modele, convertir=convertir_simule, afficher=lambda _: None)
    assert prete == version and (prete / "disk.vmdk").stat().st_size == 8000
    assert (prete / "win11.vmx").exists() and (prete / "modele.json").exists() and not (prete / "fiche.json").exists()
    assert not paquets.paquets(params, modele) and paquets.etat(params, modele)["etat"] == "prêt (pas encore de paquet)"


def test_paquet_abime_refuse(params):
    modele = CATALOGUE["debian13"]
    version = _version(params, "debian13")
    paquet = paquets.empaqueter(params, JOURNAL, modele, convertir=convertir_simule, afficher=lambda _: None)
    (paquet / "disk.vmdk").write_bytes(b"corrompu")
    import shutil
    shutil.rmtree(version)
    with pytest.raises(paquets.ErreurPaquet, match="abîmé"):
        paquets.version_prete(params, JOURNAL, modele, convertir=convertir_simule, afficher=lambda _: None)
    assert "partageable" in paquets.lire_fiche(paquet)["licence"]


def test_clone_empeche_la_compression(params, monkeypatch):
    version = _version(params)
    paquets.empaqueter(params, JOURNAL, CATALOGUE["win11"], convertir=convertir_simule, afficher=lambda _: None)
    monkeypatch.setattr(paquets, "clones_dependants", lambda params, v: [v / "clone.vmdk"])
    sortie = []
    paquets.compresser(params, JOURNAL, jours=0, appliquer=True, afficher=sortie.append)
    assert version.exists() and any("utilisée par des clones" in l and "en double supprimé" in l for l in sortie)
    assert not paquets.paquets(params, CATALOGUE["win11"])


def test_seul_le_paquet_le_plus_recent_est_garde(params):
    modele = CATALOGUE["win11"]
    ancienne = _version(params, version="20261201-1000")
    paquets.empaqueter(params, JOURNAL, modele, ancienne, convertir=convertir_simule, afficher=lambda _: None)
    _version(params, version="20261207-2237")
    paquets.empaqueter(params, JOURNAL, modele, convertir=convertir_simule, afficher=lambda _: None)
    paquets.nettoyer_anciens(params, JOURNAL, modele, afficher=lambda _: None)
    assert [p.name for p in paquets.paquets(params, modele)] == ["20261207-2237"]


def test_modele_ouvert_refuse(params):
    version = _version(params)
    (version / "disk.vmdk.lck").mkdir()
    with pytest.raises(paquets.ErreurPaquet, match="ouvert"):
        paquets.empaqueter(params, JOURNAL, CATALOGUE["win11"], convertir=convertir_simule, afficher=lambda _: None)
