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
    return r.status, dict(r.getheaders()), r.read().decode("utf-8", errors="replace")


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
    statut, _, page = requete(interface, "/lab/vmware/essai%26web%27", cookie=interface.session)
    assert statut == 200 and "Indisponible" in page and "Mot de passe maître" in page and "Détruire le lab" in page
    statut, _, page = requete(interface, "/journal/verification-essai%26web%27-20261214-2000.log",
                              cookie=interface.session)
    assert statut == 200 and "&lt;b&gt;ok&lt;/b&gt;" in page
    assert requete(interface, "/journal/..%2F..%2Fcoffre.log", cookie=interface.session)[0] == 400


def test_envoi_de_formulaire_controle(interface):
    origine = f"http://127.0.0.1:{interface.port}"
    # Sans origine (formulaire d'un autre site) : refusé.
    assert requete(interface, "/lab/vmware/essai%26web%27/verifier", "POST", interface.session, corps="maitre=x")[0] == 403
    # Mot de passe maître faux (coffre absent) : refusé avant toute tâche.
    statut, _, page = requete(interface, "/lab/vmware/essai%26web%27/verifier", "POST", interface.session,
                              corps="maitre=faux", origine=origine)
    assert statut == 400 and "Action impossible" in page and not interface.taches
    # Edge : « Origin: null » mais Sec-Fetch-Site same-origin -> accepté (refusé ensuite pour le mot de passe).
    assert requete(interface, "/lab/vmware/essai%26web%27/verifier", "POST", interface.session, corps="maitre=faux",
                   origine="null", site="same-origin")[0] == 400
    # Autre site : refusé.
    assert requete(interface, "/lab/vmware/essai%26web%27/verifier", "POST", interface.session, corps="maitre=faux",
                   origine="null", site="cross-site")[0] == 403


def attendre(tache, delai=60):
    import time
    fin = time.time() + delai
    while not tache.fin and time.time() < fin:
        time.sleep(0.2)
    return tache.fin


def test_ressources_statiques_et_politique(interface):
    statut, entetes, css = requete(interface, "/static/style.css", cookie=interface.session)
    assert statut == 200 and entetes["Content-Type"].startswith("text/css") and "--or" in css
    assert requete(interface, "/static/polices/montserrat-latin-800-normal.woff2", cookie=interface.session)[0] == 200
    assert requete(interface, "/static/..%2F..%2Fweb.py", cookie=interface.session)[0] == 404
    assert requete(interface, "/static/style.css")[0] == 403   # sans session
    _, entetes, _ = requete(interface, "/", cookie=interface.session)
    assert "script-src 'self'" in entetes["Content-Security-Policy"] and "unsafe-inline" not in entetes["Content-Security-Policy"]


def test_catalogue_et_fiche_d_une_infra(interface):
    statut, _, page = requete(interface, "/infras", cookie=interface.session)
    assert statut == 200 and "essai-glpi" in page and "Sujets de modification" in page and "Proxmox VE" in page
    statut, _, page = requete(interface, "/infra/essai-glpi", cookie=interface.session)
    assert statut == 200 and "SRV-GLPI" in page and "10.6.10.0/24" in page and "Commande équivalente" in page
    assert "forgewright lab deployer essai-glpi.yml" in page
    statut, _, page = requete(interface, "/modeles", cookie=interface.session)
    assert statut == 200 and "winserver2025-core" in page and "ISO à fournir" in page
    assert requete(interface, "/infra/inconnue", cookie=interface.session)[0] == 400


def test_deploiement_refuse_sans_hyperviseur_ni_coffre(interface):
    origine = f"http://127.0.0.1:{interface.port}"
    statut, _, page = requete(interface, "/infra/essai-glpi/deployer", "POST", interface.session,
                              corps="hyperviseur=vmware&maitre=x", origine=origine)
    assert statut == 400 and "Action impossible" in page and not interface.taches


def test_tache_reelle_et_mot_de_passe_par_tube(interface):
    # Création du coffre par la commande « forgewright coffre creer » lancée en sous-processus : le mot de passe
    # passe par l'entrée standard (aucune invite interactive possible), puis le coffre s'ouvre avec lui.
    from forgewright.coffre import Coffre

    origine = f"http://127.0.0.1:{interface.port}"
    statut, entetes, _ = requete(interface, "/coffre/creer", "POST", interface.session,
                                 corps="maitre=motdepasse-essai&confirmation=motdepasse-essai", origine=origine)
    assert statut == 303 and entetes["Location"].startswith("/tache/")
    tache = next(iter(interface.taches.values()))
    assert attendre(tache) == "réussie", tache.lignes
    Coffre(interface.params.coffre).ouvrir("motdepasse-essai")
    statut, _, page = requete(interface, entetes["Location"], cookie=interface.session)
    assert statut == 200 and "forgewright coffre creer" in page and "Terminée avec succès" in page
    statut, _, suite = requete(interface, entetes["Location"] + "/lignes?depuis=0", cookie=interface.session)
    assert statut == 200 and '"fin": true' in suite
    # Confirmation différente : refusé sans tâche.
    statut, _, _ = requete(interface, "/coffre/creer", "POST", interface.session,
                           corps="maitre=motdepasse-essai&confirmation=autre-chose-xx", origine=origine)
    assert statut == 400 and len(interface.taches) == 1


def test_quitter_refuse_pendant_une_tache(interface):
    from forgewright.web import Tache

    origine = f"http://127.0.0.1:{interface.port}"
    tache = Tache("Essai", "essai", ["version"], "/")
    interface.taches[tache.id] = tache
    statut, _, page = requete(interface, "/quitter", "POST", interface.session, corps="", origine=origine)
    assert statut == 400 and "Fermeture impossible" in page


def test_mots_de_passe_du_lab_a_la_demande(interface, tmp_path):
    from forgewright import virtualbox_lab as vl
    from forgewright.coffre import Coffre
    from forgewright.topologie import EXEMPLES

    params = interface.params
    coffre = Coffre(params.coffre)
    coffre.creer("motdepasse-essai")
    coffre.definir("motdepasse-essai", "labs/essai-glpi/admin", "Secret-Du-Lab-42")
    vl.ecrire_etat(params, {"lab": "essai-glpi", "hyperviseur": "virtualbox",
                            "fichier": str(EXEMPLES / "essai-glpi.yml"), "machines": {}})
    origine = f"http://127.0.0.1:{interface.port}"
    statut, _, page = requete(interface, "/lab/virtualbox/essai-glpi", cookie=interface.session)
    assert statut == 200 and "Secret-Du-Lab-42" not in page and "Afficher les mots de passe" in page
    statut, _, page = requete(interface, "/lab/virtualbox/essai-glpi/secrets", "POST", interface.session,
                              corps="maitre=faux-mot-de-passe", origine=origine)
    assert statut == 400 and "Secret-Du-Lab-42" not in page
    statut, entetes, page = requete(interface, "/lab/virtualbox/essai-glpi/secrets", "POST", interface.session,
                                    corps="maitre=motdepasse-essai", origine=origine)
    assert statut == 200 and "Secret-Du-Lab-42" in page and entetes["Cache-Control"] == "no-store"
