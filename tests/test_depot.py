import hashlib
import io
from urllib.parse import urlsplit

import pytest

from forgewright import depot, diagnostic
from forgewright.config import Parametres

CONTENU = b"contenu iso " * 50000
NOM = "debian-13.8.0-amd64-netinst.iso"
SOMMES = f"{hashlib.sha512(CONTENU).hexdigest()}  {NOM}\n{'0' * 128}  debian-13.8.0-amd64-DVD-1.iso\n"


class Reponse(io.BytesIO):
    def __init__(self, donnees, status=200):
        super().__init__(donnees)
        self.status = status
        self.headers = {"Content-Length": str(len(donnees))}


def serveur(coupure_au_premier=False):
    etat = {"appels": 0}

    def ouvrir(requete, timeout=None):
        url = requete.full_url
        if url.endswith("SHA512SUMS"):
            return Reponse(SOMMES.encode())
        etat["appels"] += 1
        plage = requete.get_header("Range")
        if plage:
            debut = int(plage.split("=")[1].rstrip("-"))
            return Reponse(CONTENU[debut:], status=206)
        if coupure_au_premier and etat["appels"] == 1:
            reponse = Reponse(CONTENU[:100000])
            reponse.headers = {"Content-Length": str(len(CONTENU))}
            return reponse
        return Reponse(CONTENU)
    return ouvrir, etat


@pytest.fixture
def params(tmp_path, monkeypatch):
    monkeypatch.setenv("FORGEWRIGHT_RACINE", str(tmp_path / "ForgeWright"))
    monkeypatch.setattr(depot.time, "sleep", lambda _: None)
    p = Parametres.charger()
    p.initialiser()
    return p


def test_nom_iso_unique():
    assert depot.nom_iso(depot.lire_sommes(SOMMES), depot.SOURCES["debian13"]) == NOM


def test_recuperer(params):
    ouvrir, _ = serveur()
    iso = depot.recuperer(params, "debian13", afficher=lambda _: None, ouvrir=ouvrir)
    assert iso.read_bytes() == CONTENU
    assert (params.iso / "debian-13-SHA512SUMS").exists()
    assert not list(params.iso.glob("*.part"))


def test_reprise_apres_coupure(params):
    ouvrir, etat = serveur(coupure_au_premier=True)
    iso = depot.recuperer(params, "debian13", afficher=lambda _: None, ouvrir=ouvrir)
    assert iso.read_bytes() == CONTENU and etat["appels"] == 2


def test_deja_present(params):
    (params.iso / NOM).write_bytes(CONTENU)
    ouvrir, etat = serveur()
    depot.recuperer(params, "debian13", afficher=lambda _: None, ouvrir=ouvrir)
    assert etat["appels"] == 0


def test_fichier_tronque_remplace(params):
    (params.iso / NOM).write_bytes(CONTENU[:1000])
    ouvrir, _ = serveur()
    assert depot.recuperer(params, "debian13", afficher=lambda _: None, ouvrir=ouvrir).read_bytes() == CONTENU


def test_diagnostic_signale_les_manques(params, monkeypatch):
    monkeypatch.setattr(diagnostic.shutil, "which", lambda _: None)
    monkeypatch.setattr(diagnostic, "VMRUN_WINDOWS", [])
    monkeypatch.setattr(diagnostic, "regle_pare_feu_presente", lambda nom=None: False)
    controles = {c.nom: c for c in diagnostic.controler(params)}
    assert controles["VMware Workstation"].etat == diagnostic.ERREUR
    assert controles["ISO debian13"].solution == "forgewright depot telecharger debian13"
    assert controles["Coffre de secrets"].solution == "forgewright coffre creer"


SIGNE = "Valid|CN=Microsoft Windows, O=Microsoft Corporation, L=Redmond, S=Washington, C=US"


def test_enregistrer_iso_windows(params):
    iso = params.iso / "winserver2025-eval-fr.iso"
    iso.write_bytes(b"iso windows")
    signatures = lambda _: {"setup.exe": SIGNE, "sources\\setup.exe": SIGNE}
    empreinte = depot.enregistrer(params, iso, afficher=lambda _: None, lire_signatures=signatures)
    assert depot.verifier_reference(params, iso) == empreinte
    iso.write_bytes(b"iso modifiee")
    with pytest.raises(depot.ErreurDepot, match="modifié"):
        depot.verifier_reference(params, iso)


def test_iso_windows_non_signe_refuse(params):
    iso = params.iso / "winserver2025-eval-fr.iso"
    iso.write_bytes(b"iso windows")
    signatures = lambda _: {"setup.exe": "NotSigned|", "sources\\setup.exe": SIGNE}
    with pytest.raises(depot.ErreurDepot, match="Signature"):
        depot.enregistrer(params, iso, afficher=lambda _: None, lire_signatures=signatures)
    with pytest.raises(depot.ErreurDepot, match="pas encore enregistré"):
        depot.verifier_reference(params, iso)


def test_modele_windows_trouve_son_iso(params):
    from forgewright import modeles
    (params.iso / "winserver2025-eval-fr.iso").write_bytes(b"x")
    modele = modeles.obtenir("winserver2025-core")
    assert modeles.trouver_iso(params, modele).name == "winserver2025-eval-fr.iso"
    assert modele.dossier_gabarits.name == "windows" and modele.verification == "reference"
    assert (modele.dossier_gabarits / "autounattend.pkrtpl").exists()
    (params.iso / "win11-enterprise-eval-26h2-fr.iso").write_bytes(b"x")
    assert modeles.trouver_iso(params, modeles.obtenir("win11")).name.startswith("win11")


def test_openssh_telecharge_et_verifie(params):
    import json

    contenu = b"msi openssh"
    version = {"assets": [
        {"name": "OpenSSH-Win64-v10.0.0.0.msi", "browser_download_url": "https://exemple/msi",
         "digest": "sha256:" + hashlib.sha256(contenu).hexdigest()},
        {"name": "OpenSSH-Win32-v10.0.0.0.msi", "browser_download_url": "https://exemple/32"},
    ]}

    def ouvrir(requete, timeout=None):
        if urlsplit(requete.full_url).hostname == "api.github.com":
            return Reponse(json.dumps(version).encode())
        return Reponse(contenu)

    msi = depot.preparer_openssh(params, afficher=lambda _: None, ouvrir=ouvrir, lire_signature=lambda _: SIGNE)
    assert msi.name == "OpenSSH-Win64-v10.0.0.0.msi" and msi.read_bytes() == contenu

    def hors_ligne(requete, timeout=None):
        raise OSError("pas de réseau")
    assert depot.preparer_openssh(params, afficher=lambda _: None, ouvrir=hors_ligne) == msi


def test_opnsense_telechargement_verifie(params, monkeypatch, tmp_path):
    import bz2, hashlib, io
    from forgewright import depot
    contenu = b"ISO OPNSENSE " * 1000
    compresse = bz2.compress(contenu)
    empreinte = hashlib.sha256(compresse).hexdigest()
    monkeypatch.setattr(depot, "EMPREINTE_OPNSENSE", empreinte)
    sommes = f"SHA256 ({depot.IMAGE_OPNSENSE}) = {empreinte}\n".encode()

    class Reponse(io.BytesIO):
        status = 200
        headers = {}
        def __enter__(self): return self
        def __exit__(self, *a): pass

    def ouvrir(requete, timeout=60):
        url = requete.full_url
        return Reponse(sommes if url.endswith(".sha256") else compresse)

    iso = depot.recuperer_opnsense(params, afficher=lambda _: None, ouvrir=ouvrir)
    assert iso.read_bytes() == contenu and not (params.iso / depot.IMAGE_OPNSENSE).exists()
    assert depot.verifier_reference(params, iso) == hashlib.sha256(contenu).hexdigest()

    # Sommes du serveur différentes de l'empreinte connue : refus.
    monkeypatch.setattr(depot, "EMPREINTE_OPNSENSE", "0" * 64)
    iso.unlink()
    with pytest.raises(depot.ErreurDepot, match="ne correspond pas"):
        depot.recuperer_opnsense(params, afficher=lambda _: None, ouvrir=ouvrir)


def test_glpi_derniere_corrective_verifiee(params):
    import hashlib, io, json
    from forgewright import depot
    contenu = b"archive glpi"
    empreinte = hashlib.sha256(contenu).hexdigest()
    versions = [
        {"tag_name": "12.0.2", "assets": [{"name": "glpi-12.0.2.tgz", "digest": "sha256:" + "0" * 64,
                                            "browser_download_url": "x"}]},
        {"tag_name": "11.0.10", "assets": [{"name": "glpi-11.0.10.tgz", "digest": f"sha256:{empreinte}",
                                             "browser_download_url": "https://exemple/glpi-11.0.10.tgz"}]},
        {"tag_name": "11.0.9", "assets": [{"name": "glpi-11.0.9.tgz", "digest": "sha256:" + "1" * 64,
                                            "browser_download_url": "y"}]},
        {"tag_name": "11.0.11-rc1", "prerelease": True, "assets": []},
    ]

    class Reponse(io.BytesIO):
        status = 200
        headers = {}
        def __enter__(self): return self
        def __exit__(self, *a): pass

    def ouvrir(requete, timeout=30):
        url = requete.full_url if hasattr(requete, "full_url") else requete
        return Reponse(json.dumps(versions).encode() if "api.github" in url else contenu)

    archive = depot.preparer_glpi(params, afficher=lambda _: None, ouvrir=ouvrir)
    assert archive.name == "glpi-11.0.10.tgz" and archive.read_bytes() == contenu


def test_nettoyage_du_depot(params):
    from forgewright import depot as d
    (params.racine / "depot" / "packer-cache").mkdir(parents=True)
    (params.racine / "depot" / "packer-cache" / "x.iso").write_bytes(b"0" * 10)
    params.iso.mkdir(parents=True, exist_ok=True)
    for nom in ("debian-13.1.0-amd64-netinst.iso", "debian-13.2.0-amd64-netinst.iso"):
        (params.iso / nom).write_bytes(b"0" * 100)
    (params.iso / "OPNsense-26.7-dvd-amd64.iso").write_bytes(b"0" * 100)
    (params.iso / "OPNsense-26.7-dvd-amd64.iso.bz2").write_bytes(b"0" * 50)
    version = params.modeles / "debian13" / "20261207-1751"
    version.mkdir(parents=True)
    (version / "modele.json").write_text("{}")
    elements = {e["chemin"].name: e for e in d.a_nettoyer(params)}
    assert elements["packer-cache"]["supprimable"]
    assert elements["debian-13.1.0-amd64-netinst.iso"]["supprimable"]          # ancienne version
    assert elements["debian-13.2.0-amd64-netinst.iso"]["supprimable"]          # modèle construit, retéléchargeable
    assert not elements["OPNsense-26.7-dvd-amd64.iso"]["supprimable"]          # modèle pas encore construit
    assert elements["OPNsense-26.7-dvd-amd64.iso.bz2"]["supprimable"]          # archive décompressée
    libere = d.nettoyer(params, list(elements.values()))
    assert libere == 10 + 100 + 100 + 50
    assert (params.iso / "OPNsense-26.7-dvd-amd64.iso").exists()
    assert not (params.racine / "depot" / "packer-cache").exists()


def test_iso_partage_par_deux_modeles_compte_une_fois(params):
    from forgewright import depot as d
    from forgewright.modeles import CATALOGUE
    params.iso.mkdir(parents=True, exist_ok=True)
    iso = params.iso / "winserver2025-eval-fr.iso"
    iso.write_bytes(b"0" * 100)
    for nom in ("winserver2025-core", "winserver2025-gui"):
        if iso.name not in {i.name for motif in CATALOGUE[nom].motifs_iso for i in params.iso.glob(motif)}:
            return  # motifs différents : pas de partage à tester
        (params.modeles / nom / "20261207-2210").mkdir(parents=True)
        (params.modeles / nom / "20261207-2210" / "modele.json").write_text("{}")
    elements = [e for e in d.a_nettoyer(params, windows=True) if e["chemin"] == iso]
    assert len(elements) == 1 and elements[0]["supprimable"]
    assert "winserver2025-core, winserver2025-gui" in elements[0]["raison"]
    assert d.nettoyer(params, elements) == 100


def test_diagnostic_regle_pare_feu_a_l_ancien_nom(params, monkeypatch):
    """Règle créée par VForge 1.0.0 : elle fonctionne, --corriger lui donne son nom actuel."""
    monkeypatch.setattr(diagnostic.os, "name", "nt")
    monkeypatch.setattr(diagnostic, "regle_pare_feu_presente",
                        lambda nom=diagnostic.REGLE_PARE_FEU: nom == diagnostic.REGLE_PARE_FEU_HISTORIQUE)
    controle = next(c for c in diagnostic.controler(params) if c.nom == "Pare-feu (préconfiguration)")
    assert controle.etat == diagnostic.ATTENTION and "ancien nom" in controle.message
    renommee = []
    monkeypatch.setattr(diagnostic, "est_administrateur", lambda: True)
    monkeypatch.setattr(diagnostic, "renommer_regle_historique", lambda: renommee.append(True))
    monkeypatch.setattr(diagnostic, "creer_regle_pare_feu", lambda: pytest.fail("règle recréée"))
    sortie = []
    diagnostic.corriger(params, afficher=sortie.append)
    assert renommee and any("renommée" in l for l in sortie)
