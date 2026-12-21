import hashlib
import io
import json
from pathlib import Path

import pytest

from forgewright import depot, fiche, plan
from forgewright.config import Parametres
from forgewright.modifications import comparer, resume_plan
from forgewright.topologie import charger

EXEMPLES = Path(__file__).parent.parent / "src" / "forgewright" / "exemples"


@pytest.fixture
def params(tmp_path, monkeypatch):
    monkeypatch.setenv("FORGEWRIGHT_RACINE", str(tmp_path / "ForgeWright"))
    p = Parametres.charger()
    p.initialiser()
    return p


def test_nextcloud_derniere_corrective_de_la_branche_verifiee(params):
    contenu = b"archive nextcloud"
    empreinte = hashlib.sha256(contenu).hexdigest()
    versions = [
        {"tag_name": "v36.0.0", "assets": [{"name": "nextcloud-36.0.0.tar.bz2", "digest": "sha256:" + "0" * 64,
                                             "browser_download_url": "x"}]},
        {"tag_name": "v35.0.3", "assets": [
            {"name": "nextcloud-35.0.3.tar.bz2.asc", "digest": "sha256:" + "2" * 64, "browser_download_url": "z"},
            {"name": "nextcloud-35.0.3.tar.bz2", "digest": f"sha256:{empreinte}",
             "browser_download_url": "https://exemple/nextcloud-35.0.3.tar.bz2"}]},
        {"tag_name": "v35.0.2", "assets": [{"name": "nextcloud-35.0.2.tar.bz2", "digest": "sha256:" + "1" * 64,
                                             "browser_download_url": "y"}]},
        {"tag_name": "v35.0.4rc1", "prerelease": True, "assets": []},
    ]

    class Reponse(io.BytesIO):
        status = 200
        headers = {}
        def __enter__(self): return self
        def __exit__(self, *a): pass

    def ouvrir(requete, timeout=30):
        url = requete.full_url if hasattr(requete, "full_url") else requete
        return Reponse(json.dumps(versions).encode() if "api.github" in url else contenu)

    archive = depot.preparer_nextcloud(params, afficher=lambda _: None, ouvrir=ouvrir)
    assert archive.name == "nextcloud-35.0.3.tar.bz2" and archive.read_bytes() == contenu


def _plan(nom):
    topo, erreurs = charger(EXEMPLES / nom)
    assert not erreurs, erreurs
    return plan.planifier(topo)


def test_flux_publication_et_fiche_de_nextcloud():
    p = _plan("essai-web-nextcloud.yml")
    assert ("nextcloud", "10.5.10.12", 80) in p.publies
    # Même zone que le contrôleur et la base : aucun flux à ouvrir sur le pare-feu ; dans une autre zone,
    # seuls DNS + LDAPS vers le contrôleur et 3306 vers la base seraient ouverts.
    topo, _ = charger(EXEMPLES / "essai-web-nextcloud.yml")
    donnees = topo.model_dump(by_alias=True)
    donnees["zones"]["applis"] = {"vlan": 30}
    next(m for m in donnees["machines"] if m["nom"] == "SRV-NC")["zone"] = "applis"
    from forgewright.topologie import Topologie
    libelles = [f[4] for f in plan.planifier(Topologie.model_validate(donnees)).flux]
    assert any(l.startswith("SRV-NC vers SRV-DC01") and "annuaire de Nextcloud" in l for l in libelles)
    assert any(l.startswith("SRV-NC vers SRV-BDD") and "base de Nextcloud" in l for l in libelles)
    nc = next(vm for vm in p.vms if vm.nom == "SRV-NC")
    assert nc.dns == "10.5.10.1"  # DNS du domaine : nom du contrôleur pour LDAPS
    fiches = {f.nom: f for f in fiche.fiches(p)}
    texte = "\n".join(fiche.texte(fiches["SRV-NC"]))
    assert any("nextcloud.essai.internal" in s for s in fiches["SRV-NC"].services)
    assert any(a.identifiant == "nextcloud" for a in fiches["SRV-BDD"].acces)
    assert "svc-nextcloud" in texte and "Nextcloud" in texte


def test_ajout_de_nextcloud_a_un_lab_deploye():
    avant, apres = _plan("essai-web.yml"), _plan("essai-web-nextcloud.yml")
    changements = {c.cible: c for c in comparer(resume_plan(avant), apres)}
    assert all(c.possible for c in changements.values())
    assert any("base nextcloud créée" in a for a in changements["SRV-NC"].actions)
    assert "publication nextcloud" in changements
    assert any("seul proxy de confiance" in a for a in changements["publication nextcloud"].actions)
