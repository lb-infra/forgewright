import hashlib

import pytest

from forgewright import modeles
from forgewright.coffre import Coffre
from forgewright.config import Parametres

MAITRE = "mot-de-passe-maitre-solide"
DEBIAN = modeles.CATALOGUE["debian13"]


@pytest.fixture
def params(tmp_path, monkeypatch):
    monkeypatch.setenv("FORGEWRIGHT_RACINE", str(tmp_path / "ForgeWright"))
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


def test_fichiers_de_gabarits_presents():
    for fichier in ("preseed.pkrtpl", "scripts/preparation.sh"):
        assert (DEBIAN.dossier_gabarits / fichier).exists()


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
    assert publique.startswith("ssh-ed25519 ") and publique.endswith(" forgewright")
    assert "OPENSSH PRIVATE KEY" in coffre.lire(MAITRE, modeles.SECRET_CLE_SSH)
    assert modeles.cle_publique_ssh(params, coffre, MAITRE) == publique
    assert not list(params.coffre.glob("*ed25519")), "la clé privée ne doit pas être en clair"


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


def test_iso_libre_retelecharge_s_il_manque(tmp_path, monkeypatch):
    from forgewright import depot, modeles
    from forgewright.config import Parametres
    monkeypatch.setenv("FORGEWRIGHT_RACINE", str(tmp_path / "ForgeWright"))
    params = Parametres.charger()
    params.initialiser()
    appels = []

    def recuperer(p, nom, afficher=print):
        appels.append(nom)
        (p.iso / "OPNsense-26.7-dvd-amd64.iso").write_bytes(b"iso")

    monkeypatch.setattr(depot, "recuperer", recuperer)
    iso = modeles.iso_ou_telechargement(params, modeles.CATALOGUE["opnsense"], afficher=lambda _: None)
    assert iso.name == "OPNsense-26.7-dvd-amd64.iso" and appels == ["opnsense"]
    # Windows : pas de téléchargement (l'ISO doit être fourni), l'erreur d'origine est conservée.
    import pytest
    with pytest.raises(modeles.ErreurModele, match="Microsoft Evaluation Center"):
        modeles.iso_ou_telechargement(params, modeles.CATALOGUE["win11"], afficher=lambda _: None)


def test_clone_cree_sous_l_ancien_nom_garde_sa_version(params):
    """Clone lié créé sous C:\\VForge (avant le changement de nom) : sa version de modèle n'est pas supprimée."""
    _version(params, "20261205-2233")
    utilisee = _version(params, "20261205-2317")
    _version(params, "20261206-1000")
    clone = params.labs / "lab1" / "srv"
    clone.mkdir(parents=True)
    ancien = f"C:\\VForge\\modeles\\{DEBIAN.nom}\\{utilisee.name}\\disk-000001.vmdk"
    (clone / "srv-cl1.vmdk").write_text(f'# Disk DescriptorFile\nparentFileNameHint="{ancien}"\n')
    assert modeles.clones_dependants(params, utilisee)
    assert utilisee not in modeles.nettoyer(params, None, DEBIAN, appliquer=False, afficher=lambda _: None)


def test_modele_aux_anciens_identifiants_signale(tmp_path):
    """Modèle construit avant la 2.1.0 (compte vforge, C:\\VForge dans la VM) : à reconstruire."""
    from forgewright.modeles import identifiants_a_jour, message_ancien_modele
    ancien, actuel = tmp_path / "ancien", tmp_path / "actuel"
    ancien.mkdir(), actuel.mkdir()
    (ancien / "modele.json").write_text('{"vforge": "1.0.0"}', encoding="utf-8")
    (actuel / "modele.json").write_text('{"identifiants": "forgewright"}', encoding="utf-8")
    assert not identifiants_a_jour(ancien) and identifiants_a_jour(actuel)
    assert not identifiants_a_jour(tmp_path / "absent")
    assert "forgewright modele preparer win11" in message_ancien_modele("win11")
