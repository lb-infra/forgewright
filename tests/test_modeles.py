import hashlib

import pytest

from vforge import modeles
from vforge.coffre import Coffre
from vforge.config import Parametres

MAITRE = "mot-de-passe-maitre-solide"
DEBIAN = modeles.CATALOGUE["debian13"]


@pytest.fixture
def params(tmp_path, monkeypatch):
    monkeypatch.setenv("VFORGE_RACINE", str(tmp_path / "VForge"))
    p = Parametres.charger()
    p.initialiser()
    return p


def _iso(params, nom, contenu=b"iso de test", somme=True):
    chemin = params.iso / nom
    chemin.write_bytes(contenu)
    if somme:
        with (params.iso / "debian-13-SHA512SUMS").open("a") as f:
            f.write(f"{hashlib.sha512(contenu).hexdigest()}  {nom}\n")
    return chemin


def test_fichiers_packer_presents():
    for fichier in ("debian13.pkr.hcl", "preseed.pkrtpl", "scripts/preparation.sh"):
        assert (DEBIAN.dossier_packer / fichier).exists()


def test_modele_inconnu():
    with pytest.raises(modeles.ErreurModele, match="inconnu"):
        modeles.obtenir("windows98")


def test_iso_absent(params):
    with pytest.raises(modeles.ErreurModele, match="Aucun ISO"):
        modeles.trouver_iso(params, DEBIAN)


def test_iso_le_plus_recent(params):
    _iso(params, "debian-13.9.0-amd64-netinst.iso")
    _iso(params, "debian-13.10.0-amd64-netinst.iso")
    assert modeles.trouver_iso(params, DEBIAN).name == "debian-13.10.0-amd64-netinst.iso"


def test_iso_verifie(params):
    iso = _iso(params, "debian-13.7.0-amd64-netinst.iso")
    assert modeles.verifier_iso(iso) == hashlib.sha512(b"iso de test").hexdigest()


def test_iso_sans_somme_officielle(params):
    iso = _iso(params, "debian-13.7.0-amd64-netinst.iso", somme=False)
    with pytest.raises(modeles.ErreurModele, match="Aucune empreinte"):
        modeles.verifier_iso(iso)


def test_iso_corrompu(params):
    iso = _iso(params, "debian-13.7.0-amd64-netinst.iso")
    iso.write_bytes(b"iso modifiee")
    with pytest.raises(modeles.ErreurModele, match="incorrecte"):
        modeles.verifier_iso(iso)


def test_cle_ssh_dans_le_coffre(params):
    coffre = Coffre(params.coffre)
    coffre.creer(MAITRE)
    publique = modeles.cle_publique_ssh(params, coffre, MAITRE)
    assert publique.startswith("ssh-ed25519 ") and publique.endswith(" vforge")
    assert "OPENSSH PRIVATE KEY" in coffre.lire(MAITRE, modeles.SECRET_CLE_SSH)
    assert modeles.cle_publique_ssh(params, coffre, MAITRE) == publique
    assert not list(params.coffre.glob("*ed25519")), "la clé privée ne doit pas être en clair"


def test_mot_de_passe_hors_ligne_de_commande(params):
    env = modeles.environnement_packer(params, params.iso / "a.iso", "abc", params.modeles / "x", "Secret!1",
                                       "ssh-ed25519 AAAA vforge", headless=True)
    assert env["PKR_VAR_build_password"] == "Secret!1"
    assert env["PKR_VAR_iso_checksum"] == "sha512:abc"
    assert env["PKR_VAR_headless"] == "true"
    assert env["PACKER_CACHE_DIR"].startswith(str(params.racine))


def test_packer_absent(params, monkeypatch):
    monkeypatch.setattr(modeles.shutil, "which", lambda _: None)
    with pytest.raises(modeles.ErreurModele, match="Packer est introuvable"):
        modeles.construire(params, None, DEBIAN, MAITRE)


def _version(params, nom):
    dossier = params.modeles / "debian13" / nom
    dossier.mkdir(parents=True)
    (dossier / "modele.json").write_text("{}")
    (dossier / "disk-000001.vmdk").write_text("disque")
    return dossier


def test_nettoyage_garde_les_versions_utilisees(params):
    ancienne = _version(params, "20261205-2233")
    utilisee = _version(params, "20261205-2317")
    actuelle = _version(params, "20261206-1000")
    clone = params.labs / "lab1" / "srv"
    clone.mkdir(parents=True)
    (clone / "srv-cl1.vmdk").write_text(
        f'# Disk DescriptorFile\nparentFileNameHint="{utilisee / "disk-000001.vmdk"}"\n')
    apercu = modeles.nettoyer(params, None, DEBIAN, appliquer=False, afficher=lambda _: None)
    assert apercu == [ancienne] and ancienne.exists()

    class Journal:
        def info(self, *a): pass
    modeles.nettoyer(params, Journal(), DEBIAN, appliquer=True, afficher=lambda _: None)
    assert not ancienne.exists() and utilisee.exists() and actuelle.exists()
