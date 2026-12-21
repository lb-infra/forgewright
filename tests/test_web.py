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
    assert statut == 200 and "Indisponible" in page and "Mot de passe maître" in page and "Détruire le lab" in page and "Tout arrêter" in page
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


def test_exemples_modeles_et_activite(interface):
    statut, _, page = requete(interface, "/exemples", cookie=interface.session)
    assert statut == 200 and "essai-glpi" in page and "pve-ad" not in page
    statut, _, page = requete(interface, "/exemple/essai-glpi", cookie=interface.session)
    assert statut == 200 and "SRV-GLPI" in page and "10.6.10.0/24" in page and "Utiliser cet exemple" in page
    statut, _, page = requete(interface, "/modeles", cookie=interface.session)
    assert statut == 200 and "winserver2025-core" in page and "ISO à fournir" in page
    statut, entetes, corps = requete(interface, "/activite", cookie=interface.session)
    assert statut == 200 and entetes["Content-Type"].startswith("application/json") and '"en_cours": 0' in corps
    assert requete(interface, "/exemple/inconnue", cookie=interface.session)[0] == 400
    statut, _, page = requete(interface, "/", cookie=interface.session)
    assert "Premiers pas" in page and "ACTIVITÉ" in page and "class='braises'" in page


def test_assistant_de_bout_en_bout(interface):
    """Création guidée : nom, identité, zones, contrôleur de domaine, DHCP des postes, poste client, récapitulatif."""
    import yaml
    from forgewright import assistant

    origine = f"http://127.0.0.1:{interface.port}"
    envoyer = lambda chemin, corps: requete(interface, chemin, "POST", interface.session, corps=corps, origine=origine)  # noqa: E731
    statut, entetes, _ = envoyer("/creer", "nom=tp-durand&hyperviseur=vmware&description=TP+de+test&exemple=")
    assert statut == 303 and entetes["Location"] == "/infra/tp-durand?etape=ressources"
    assert assistant.existe(interface.params, "tp-durand")
    assert envoyer("/creer", "nom=tp-durand&hyperviseur=vmware&exemple=")[0] == 400   # nom déjà pris
    for etape in assistant.ETAPES:
        statut, _, page = requete(interface, f"/infra/tp-durand?etape={etape}", cookie=interface.session)
        assert statut == 200, etape
    statut, entetes, _ = envoyer("/infra/tp-durand/identite",
                                 "description=TP&domaine=tp-durand.internal&netbios=&site=12&profil=16go&mode=examen")
    assert statut == 303 and entetes["Location"].endswith("etape=recapitulatif")
    assert envoyer("/infra/tp-durand/zone/ajouter", "zone=clients&vlan=20")[0] == 303
    assert envoyer("/infra/tp-durand/zone/ajouter", "zone=autre&vlan=20")[0] == 400       # VLAN déjà pris
    statut, _, page = requete(interface, "/infra/tp-durand?etape=machines&profil=dc", cookie=interface.session)
    assert statut == 200 and "SRV-DC01" in page and "Active Directory" in page and "Domaine Active Directory à créer" in page
    corps = ("ancien=&nom=SRV-DC01&modele=winserver2025-core&zone=serveurs&adressage=fixe&ip=1&roles=ad-foret&roles=dhcp"
             "&memoire=&processeurs=&domaine_ad=durand.internal&netbios=")
    assert envoyer("/infra/tp-durand/machine/enregistrer", corps)[0] == 303
    statut, _, page = requete(interface, "/infra/tp-durand?etape=machines&profil=poste", cookie=interface.session)
    assert "CLI-W11-01" in page and "Joindre la machine au domaine durand.internal" in page
    corps = "ancien=&nom=CLI-W11-01&modele=win11&zone=clients&adressage=dhcp&ip=&domaine=1&memoire=4096&processeurs="
    assert envoyer("/infra/tp-durand/machine/enregistrer", corps)[0] == 303
    donnees = yaml.safe_load(assistant.chemin(interface.params, "tp-durand").read_text(encoding="utf-8"))
    assert donnees["site"] == {"id": 12, "domaine": "durand.internal", "netbios": "DURAND"}
    assert donnees["zones"]["clients"] == {"vlan": 20, "dhcp": {"plage": [100, 200], "serveur": "SRV-DC01"}}
    assert donnees["machines"][0]["roles"] == ["ad-foret", "dns", "dhcp"]
    assert donnees["machines"][1] == {"nom": "CLI-W11-01", "modele": "win11", "zone": "clients", "ip": "dhcp",
                                      "domaine": True, "memoire": 4096}
    assert not assistant.bilan(interface.params, "tp-durand").erreurs
    statut, _, page = requete(interface, "/infra/tp-durand?etape=recapitulatif", cookie=interface.session)
    assert statut == 200 and "Déployer l'infrastructure" in page and "10.12.20.0/24" in page
    statut, entetes, texte = requete(interface, "/infra/tp-durand/documentation", cookie=interface.session)
    assert statut == 200 and "CLI-W11-01" in texte and "attachment" in entetes["Content-Disposition"]
    # Le contrôleur de domaine ne peut pas quitter l'infra tant qu'il sert le DHCP : retirer la zone d'abord ? non,
    # retirer la machine retire le DHCP qu'elle assurait.
    assert envoyer("/infra/tp-durand/machine/SRV-DC01/retirer", "")[0] == 303
    donnees = yaml.safe_load(assistant.chemin(interface.params, "tp-durand").read_text(encoding="utf-8"))
    assert "dhcp" not in donnees["zones"]["clients"]
    assert envoyer("/infra/tp-durand/supprimer", "confirmer=autre")[0] == 400
    assert envoyer("/infra/tp-durand/supprimer", "confirmer=tp-durand")[0] == 303
    assert not assistant.existe(interface.params, "tp-durand")


def test_depuis_un_exemple(interface):
    from forgewright import assistant

    origine = f"http://127.0.0.1:{interface.port}"
    statut, _, _ = requete(interface, "/creer", "POST", interface.session,
                           corps="nom=ma-glpi&hyperviseur=virtualbox&exemple=essai-web", origine=origine)
    assert statut == 303
    texte = assistant.chemin(interface.params, "ma-glpi").read_text(encoding="utf-8")
    assert "lab: ma-glpi" in texte and "hyperviseur: virtualbox" in texte and "SRV-RP" in texte
    assert (assistant.chemin(interface.params, "ma-glpi").parent / "utilisateurs-essai.csv").is_file()
    assert not assistant.bilan(interface.params, "ma-glpi").erreurs


def test_deploiement_refuse_sans_hyperviseur_ni_coffre(interface):
    origine = f"http://127.0.0.1:{interface.port}"
    requete(interface, "/creer", "POST", interface.session, corps="nom=essai-x&hyperviseur=vmware&exemple=essai-glpi",
            origine=origine)
    statut, _, page = requete(interface, "/infra/essai-x/deployer", "POST", interface.session,
                              corps="maitre=x", origine=origine)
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


def test_assistant_sans_controleur_et_organisation_toute_prete(interface):
    """Un débutant : GLPI seul, sans domaine demandé ; zones créées par l'organisation « petite entreprise »."""
    import yaml
    from forgewright import assistant

    origine = f"http://127.0.0.1:{interface.port}"
    envoyer = lambda chemin, corps: requete(interface, chemin, "POST", interface.session, corps=corps, origine=origine)  # noqa: E731
    envoyer("/creer", "nom=test-assistant&hyperviseur=virtualbox&exemple=")
    statut, _, page = requete(interface, "/infra/test-assistant?etape=machines&profil=glpi", cookie=interface.session)
    assert "ajoutez d'abord un contrôleur de domaine" in page and "name='domaine'" not in page and "DHCP (postes)" not in page
    corps = "ancien=&nom=SRV-GLPI&modele=debian13&zone=serveurs&adressage=fixe&ip=10&services=glpi&memoire=&processeurs="
    assert envoyer("/infra/test-assistant/machine/enregistrer", corps)[0] == 303
    statut, _, page = requete(interface, "/infra/test-assistant?etape=recapitulatif", cookie=interface.session)
    assert "Vérifications avant déploiement" in page and "Tapez le mot de passe maître" in page
    assert envoyer("/infra/test-assistant/zones/classique", "")[0] == 303
    zones = yaml.safe_load(assistant.chemin(interface.params, "test-assistant").read_text(encoding="utf-8"))["zones"]
    assert set(zones) == {"serveurs", "clients", "dmz", "admin"} and zones["dmz"] == {"vlan": 30}
