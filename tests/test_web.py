import http.client
import threading

import pytest

from forgewright import lab
from forgewright.config import Parametres
from forgewright.web import COOKIE, Interface


@pytest.fixture
def interface(tmp_path, monkeypatch):
    monkeypatch.setenv("FORGEWRIGHT_RACINE", str(tmp_path / "ForgeWright"))
    params = Parametres.charger()
    params.initialiser()
    # Nom piégé mais permis par Windows (« < » et « > » sont interdits dans un nom de dossier) : « & » et « ' »
    # doivent être échappés dans la page, comme tout texte venant des fichiers.
    lab.ecrire_etat(params, {"lab": "essai&web'", "profil": "16go", "fichier": str(tmp_path / "absent.yml"),
                             "machines": {}})
    (params.journaux / "verification-essai&web'-20261214-2000.log").write_text("<b>ok</b>", encoding="utf-8")
    app = Interface(params)
    fil = threading.Thread(target=app.serveur.serve_forever, daemon=True)
    fil.start()
    yield app
    app.serveur.shutdown()
    app.serveur.server_close()


def requete(app, chemin, methode="GET", cookie=None, hote=None, corps=None, origine=None, site=None):
    c = http.client.HTTPConnection("127.0.0.1", app.port, timeout=10)
    entetes = {"Host": hote or f"127.0.0.1:{app.port}"}
    if cookie:
        entetes["Cookie"] = f"{COOKIE}={cookie}"
    if origine:
        entetes["Origin"] = origine
    if site:
        entetes["Sec-Fetch-Site"] = site
    if corps is not None:
        entetes["Content-Type"] = "application/x-www-form-urlencoded"
    c.request(methode, chemin, body=corps, headers=entetes)
    r = c.getresponse()
    return r.status, dict(r.getheaders()), r.read().decode("utf-8")


def test_jeton_puis_cookie(interface):
    assert requete(interface, "/")[0] == 403
    assert requete(interface, "/?jeton=faux")[0] == 403
    statut, entetes, _ = requete(interface, f"/?jeton={interface.jeton}")
    assert statut == 303 and "HttpOnly" in entetes["Set-Cookie"] and "SameSite=Strict" in entetes["Set-Cookie"]
    statut, entetes, page = requete(interface, "/", cookie=interface.session)
    assert statut == 200 and "essai&amp;web&#x27;" in page and "essai&web'" not in page
    assert "default-src 'none'" in entetes["Content-Security-Policy"]


def test_hote_etranger_refuse(interface):
    # Protection contre le DNS rebinding : un autre nom d'hôte pointant vers 127.0.0.1 est refusé.
    assert requete(interface, f"/?jeton={interface.jeton}", hote=f"piege.exemple:{interface.port}")[0] == 403


def test_page_du_lab_et_journal_echappes(interface):
    statut, _, page = requete(interface, "/lab/essai%26web%27", cookie=interface.session)
    assert statut == 200 and "Indisponible" in page and "Mot de passe maître" in page
    statut, _, page = requete(interface, "/journal/verification-essai%26web%27-20261214-2000.log",
                              cookie=interface.session)
    assert statut == 200 and "&lt;b&gt;ok&lt;/b&gt;" in page
    assert requete(interface, "/journal/..%2F..%2Fcoffre.log", cookie=interface.session)[0] == 400


def test_envoi_de_formulaire_controle(interface):
    origine = f"http://127.0.0.1:{interface.port}"
    # Sans origine (formulaire d'un autre site) : refusé.
    assert requete(interface, "/lab/essai%26web%27/verifier", "POST", interface.session, corps="maitre=x")[0] == 403
    # Mot de passe maître faux (coffre absent) : refusé avant toute tâche.
    statut, _, page = requete(interface, "/lab/essai%26web%27/verifier", "POST", interface.session,
                              corps="maitre=faux", origine=origine)
    assert statut == 400 and "Action impossible" in page and not interface.taches
    # Edge : « Origin: null » mais Sec-Fetch-Site same-origin -> accepté (refusé ensuite pour le mot de passe).
    assert requete(interface, "/lab/essai%26web%27/verifier", "POST", interface.session, corps="maitre=faux",
                   origine="null", site="same-origin")[0] == 400
    # Autre site : refusé.
    assert requete(interface, "/lab/essai%26web%27/verifier", "POST", interface.session, corps="maitre=faux",
                   origine="null", site="cross-site")[0] == 403
