import http.client
import json
import threading
import time

import pytest

from forgewright import lab
from forgewright.coffre import Coffre
from forgewright.config import Parametres
from forgewright.web import COOKIE, Interface, Tache

MAITRE = "motdepasse-essai"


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
    Coffre(params.coffre).creer(MAITRE)
    app = Interface(params)
    app.deverrouiller(MAITRE)
    fil = threading.Thread(target=app.serveur.serve_forever, daemon=True)
    fil.start()
    yield app
    app.serveur.shutdown()
    app.serveur.server_close()


def requete(app, chemin, methode="GET", cookie=None, hote=None, corps=None, origine=None, site=None, script=False):
    c = http.client.HTTPConnection("127.0.0.1", app.port, timeout=10)
    entetes = {"Host": hote or f"127.0.0.1:{app.port}"}
    if cookie:
        entetes["Cookie"] = f"{COOKIE}={cookie}"
    if origine:
        entetes["Origin"] = origine
    if script:
        entetes["X-ForgeWright"] = "1"
    if site:
        entetes["Sec-Fetch-Site"] = site
    if corps is not None:
        entetes["Content-Type"] = "application/x-www-form-urlencoded"
    c.request(methode, chemin, body=corps, headers=entetes)
    r = c.getresponse()
    return r.status, dict(r.getheaders()), r.read().decode("utf-8", errors="replace")


def poster(app, chemin, corps="", script=True):
    return requete(app, chemin, "POST", app.session, corps=corps, origine=f"http://127.0.0.1:{app.port}", script=script)


def attendre(tache, delai=60):
    fin = time.time() + delai
    while not tache.fin and time.time() < fin:
        time.sleep(0.1)
    return tache.fin


@pytest.fixture
def virtualbox(monkeypatch):
    """VirtualBox « installé », modèles Debian et OPNsense prêts ; aucune commande n'est lancée pour de vrai."""
    from forgewright import adoption, catalogue
    from forgewright import virtualbox_lab as vl

    presents = {"vmware": {"present": False, "detail": ""}, "virtualbox": {"present": True, "detail": ""},
                "proxmox": {"present": False, "detail": ""}}
    monkeypatch.setattr(catalogue, "hyperviseurs", lambda: presents)
    monkeypatch.setattr(catalogue, "modeles_prets", lambda params, h: {"debian13", "opnsense"} if h == "virtualbox" else set())
    monkeypatch.setattr(vl, "etat_lab", lambda params, nom: [
        {"nom": n, "modele": m["modele"], "adresse": m["adresse"], "vue": "", "existe": True, "allumee": True, "pret": True}
        for n, m in vl.lire_etat(params, nom)["machines"].items()])
    parc = [{"ref": "uuid-1", "nom": "R1", "groupe": "TP Routage", "allumee": True},
            {"ref": "uuid-2", "nom": "R2", "groupe": "TP Routage", "allumee": False},
            {"ref": "uuid-3", "nom": "Kali", "groupe": "", "allumee": False}]
    monkeypatch.setattr(adoption, "inventaire", lambda params, h: [dict(v) for v in parc] if h == "virtualbox" else [])
    monkeypatch.setattr(adoption, "_groupe_virtualbox", lambda uuid: next(v["groupe"] for v in parc if v["ref"] == uuid))


@pytest.fixture
def lancements(interface, monkeypatch):
    """Remplace le lancement des commandes : note ce qui serait lancé, la tâche reste « en cours »."""
    notes = []

    def lancer(titre, cible, arguments, retour, avec_maitre=False, action="", lab="", hyperviseur="", apres=None, concerne=()):
        if any(interface.occupe(c) for c in (cible, *concerne)):
            raise ValueError("une action est déjà en cours dessus : attends qu'elle se termine")
        tache = Tache(titre, cible, arguments, retour, action, lab, hyperviseur, concerne)
        interface.taches[tache.id] = tache
        notes.append((arguments, avec_maitre))
        return tache
    monkeypatch.setattr(interface, "lancer", lancer)
    return notes


def lab_glpi(interface, complet=True):
    """Lab test-assistant (pare-feu et GLPI) déployé sous VirtualBox, tel que l'écrit ForgeWright."""
    from forgewright import assistant, plan as plans
    from forgewright import virtualbox_lab as vl
    from forgewright.modifications import resume_plan
    from forgewright.topologie import charger

    fichier = assistant.ecrire(interface.params, {
        "lab": "test-assistant", "hyperviseur": "virtualbox", "profil": "16go", "mode": "examen",
        "site": {"id": 4, "domaine": "test.internal", "netbios": "TEST"}, "zones": {"serveurs": {"vlan": 10}, "admin": {"vlan": 99}},
        "machines": [{"nom": "SRV-GLPI", "modele": "debian13", "zone": "serveurs", "ip": 10, "services": ["glpi"]},
                     {"nom": "SRV-LNX01", "modele": "debian13", "zone": "serveurs", "ip": 11}]})
    plan = plans.planifier(charger(fichier)[0])
    etat = {"lab": "test-assistant", "hyperviseur": "virtualbox", "fichier": str(fichier), "segments": plan.segments,
            "machines": {vm.nom: {"vm": f"test-assistant-{vm.nom}", "modele": vm.modele, "adresse": vm.cartes[0].adresse} for vm in plan.vms}}
    if complet:
        etat["plan"] = resume_plan(plan)
    vl.ecrire_etat(interface.params, etat)
    return fichier


# Sécurité ------------------------------------------------------------------------------------------------

def test_jeton_puis_cookie(interface):
    assert requete(interface, "/")[0] == 403
    assert requete(interface, "/?jeton=faux")[0] == 403
    statut, entetes, _ = requete(interface, f"/?jeton={interface.jeton}")
    assert statut == 303 and "HttpOnly" in entetes["Set-Cookie"] and "SameSite=Strict" in entetes["Set-Cookie"]
    statut, entetes, page = requete(interface, "/lab/vmware/essai%26web%27", cookie=interface.session)
    assert statut == 200 and "essai&amp;web&#x27;" in page and "essai&web'" not in page
    assert "default-src 'none'" in entetes["Content-Security-Policy"] and "unsafe-inline" not in entetes["Content-Security-Policy"]


def test_hote_etranger_refuse(interface):
    # Protection contre le DNS rebinding : un autre nom d'hôte pointant vers 127.0.0.1 est refusé.
    assert requete(interface, f"/?jeton={interface.jeton}", hote=f"piege.exemple:{interface.port}")[0] == 403


def test_origine_des_envois(interface):
    chemin = "/lab/vmware/essai%26web%27/action-inconnue"
    assert requete(interface, chemin, "POST", interface.session, corps="")[0] == 403                       # sans origine
    assert requete(interface, chemin, "POST", interface.session, corps="", origine="null", site="cross-site")[0] == 403
    assert requete(interface, chemin, "POST", None, corps="", origine=f"http://127.0.0.1:{interface.port}")[0] == 403
    # Edge : « Origin: null » mais Sec-Fetch-Site same-origin -> accepté (puis refusé : action inconnue).
    assert requete(interface, chemin, "POST", interface.session, corps="", origine="null", site="same-origin")[0] == 400


def test_rien_n_est_servi_tant_que_verrouille(interface, lancements):
    interface.verrouiller()
    for chemin in ("/", "/creer", "/modeles", "/guide", "/lab/vmware/essai%26web%27", "/journal/x.log"):
        statut, _, page = requete(interface, chemin, cookie=interface.session)
        assert statut == 200 and "Déverrouiller" in page and "essai&amp;web" not in page.replace("%26", "")
    for chemin in ("/activite", "/fragment/mes-vms", "/fragment/autres"):
        assert requete(interface, chemin, cookie=interface.session)[0] == 423
    for chemin in ("/creer", "/creer/apercu", "/lab/vmware/essai%26web%27/demarrer", "/adopter/virtualbox", "/modele/vmware/debian13/construire"):
        assert poster(interface, chemin)[0] == 423
    assert not lancements
    statut, _, page = poster(interface, "/deverrouiller", "maitre=mauvais-mot-de-passe&retour=/guide", script=False)
    assert statut == 400 and "incorrect" in page and not interface.deverrouille
    statut, entetes, _ = poster(interface, "/deverrouiller", f"maitre={MAITRE}&retour=/guide", script=False)
    assert statut == 303 and entetes["Location"] == "/guide" and interface.deverrouille
    for piege in ("//piege.exemple", "https://piege.exemple", "/%5Cpiege.exemple"):   # jamais vers un autre site
        assert poster(interface, "/deverrouiller", f"maitre={MAITRE}&retour={piege}", script=False)[1]["Location"] == "/"


def test_premier_lancement_choisit_son_mot_de_passe(tmp_path, monkeypatch):
    monkeypatch.setenv("FORGEWRIGHT_RACINE", str(tmp_path / "neuf"))
    params = Parametres.charger()
    params.initialiser()
    app = Interface(params)
    threading.Thread(target=app.serveur.serve_forever, daemon=True).start()
    try:
        assert "Bienvenue" in requete(app, "/", cookie=app.session)[2]
        statut, _, page = poster(app, "/coffre/creer", "maitre=court&confirmation=court", script=False)
        assert statut == 400 and "12 caractères" in page
        assert poster(app, "/coffre/creer", f"maitre={MAITRE}&confirmation=autre-chose-xx", script=False)[0] == 400
        assert not app.coffre_existe()
        assert poster(app, "/coffre/creer", f"maitre={MAITRE}&confirmation={MAITRE}", script=False)[0] == 303
        Coffre(params.coffre).ouvrir(MAITRE)
        assert "Premiers pas" in requete(app, "/", cookie=app.session)[2]
    finally:
        app.serveur.shutdown()
        app.serveur.server_close()


def test_ressources_statiques(interface):
    statut, entetes, css = requete(interface, "/static/style.css", cookie=interface.session)
    assert statut == 200 and entetes["Content-Type"].startswith("text/css") and "--or" in css
    assert requete(interface, "/static/polices/montserrat-latin-800-normal.woff2", cookie=interface.session)[0] == 200
    assert requete(interface, "/static/..%2F..%2Fweb.py", cookie=interface.session)[0] == 404
    assert requete(interface, "/static/style.css")[0] == 403   # sans session


# Pages ---------------------------------------------------------------------------------------------------

def test_ouvre_sur_les_vms_presentation_au_premier_lancement(interface, virtualbox, monkeypatch):
    from forgewright import adoption
    monkeypatch.setattr(interface, "labs", lambda: [])
    monkeypatch.setattr(adoption, "adoptees", lambda *a: [])
    assert "Premiers pas" in requete(interface, "/", cookie=interface.session)[2]
    monkeypatch.setattr(interface, "labs", lambda: [{"nom": "tp"}])
    statut, entetes, _ = requete(interface, "/", cookie=interface.session)
    assert statut == 303 and entetes["Location"] == "/creer#mes-vms"


def test_connexion_ouvrir_glpi_depuis_ce_pc(interface, virtualbox, lancements):
    from forgewright import virtualbox_lab as vl
    lab_glpi(interface)
    etat = vl.lire_etat(interface.params, "test-assistant")
    voir = lambda: requete(interface, "/fragment/vm/virtualbox/test-assistant/SRV-GLPI/connexion", cookie=interface.session)[2]  # noqa: E731
    adresse = etat["machines"]["SRV-GLPI"]["adresse"].split("/")[0]
    page = voir()
    assert "Ouvrir depuis ce PC" in page and "seront effacées" in page
    etat["passage"] = {"machine": "SRV-GLPI", "cible": adresse, "port": 8080, "ouvert": True}
    vl.ecrire_etat(interface.params, etat)
    page = voir()
    assert "href='http://127.0.0.1:8080'" in page and "Fermer l’accès" in page and "seront effacées" not in page
    etat["passage"]["ouvert"] = False
    vl.ecrire_etat(interface.params, etat)
    assert "Accès immédiat" in voir()
    assert poster(interface, "/lab/virtualbox/test-assistant/vm/SRV-GLPI/ouvrir")[0] == 200
    assert lancements[-1] == (["machine", "ouvrir", "test-assistant", "SRV-GLPI"], True)
    page = voir()   # pendant l'ouverture : l'avancement remplace le bouton
    assert "Ouverture de GLPI en cours" in page and "data-suivre" in page and "Ouvrir depuis ce PC</button>" not in page


def test_site_pret_ouvert_dans_le_navigateur(interface, virtualbox, monkeypatch):
    import webbrowser

    from forgewright import virtualbox_lab as vl
    ouvertes, apres = [], []
    monkeypatch.setattr(webbrowser, "open", ouvertes.append)

    class Fausse:
        id = "t1"
    monkeypatch.setattr(interface, "lancer", lambda *_, **o: apres.append(o["apres"]) or Fausse())
    lab_glpi(interface)
    assert poster(interface, "/lab/virtualbox/test-assistant/vm/SRV-GLPI/ouvrir")[0] == 200
    etat = vl.lire_etat(interface.params, "test-assistant")
    etat["passage"] = {"machine": "SRV-GLPI", "cible": etat["machines"]["SRV-GLPI"]["adresse"].split("/")[0], "port": 8080, "ouvert": True}
    vl.ecrire_etat(interface.params, etat)
    apres[0]()
    assert ouvertes == ["http://127.0.0.1:8080"]


def test_accueil_guide_et_modeles(interface, virtualbox):
    page = requete(interface, "/infos", cookie=interface.session)[2]
    assert "Premiers pas" in page and "Ce PC" in page and "class='bouton geant' href='/creer'" in page and "Comment ça marche" in page
    guide = requete(interface, "/guide", cookie=interface.session)[2]
    creer = requete(interface, "/creer", cookie=interface.session)[2]
    import re
    for ancre in set(re.findall(r"href='/guide#([a-z]+)'", creer)):   # chaque « ? » mène à une vraie section
        assert f"id='{ancre}'" in guide, ancre
    modeles = requete(interface, "/modeles", cookie=interface.session)[2]
    assert "Windows Server, sans bureau" in modeles and "ISO à fournir" in modeles and "name='maitre'" not in modeles
    assert requete(interface, "/gestion", cookie=interface.session)[1]["Location"] == "/creer#mes-vms"
    assert requete(interface, "/nulle-part", cookie=interface.session)[0] == 404


def test_page_du_lab_et_journal_echappes(interface):
    statut, _, page = requete(interface, "/lab/vmware/essai%26web%27", cookie=interface.session)
    assert statut == 200 and "Indisponible" in page and "essai&web'" not in page
    statut, _, page = requete(interface, "/journal/verification-essai%26web%27-20261214-2000.log", cookie=interface.session)
    assert statut == 200 and "&lt;b&gt;ok&lt;/b&gt;" in page
    assert requete(interface, "/journal/..%2F..%2Fcoffre.log", cookie=interface.session)[0] == 400


# Création --------------------------------------------------------------------------------------------------

def test_apercu_puis_creation_d_une_vm(interface, virtualbox, lancements):
    from forgewright import assistant

    formulaire = "onglet=vm&hyperviseur=virtualbox&v_modele=debian13&v_nom=&v_zone=nat"
    statut, _, corps = poster(interface, "/creer/apercu", formulaire)
    apercu = json.loads(corps)
    assert statut == 200 and apercu["lignes"]["v"]["nom"] == "SRV-LNX01" and "Créer la VM" in apercu["resume"] and "mémoire libre" in apercu["resume"]
    assert not assistant.existe(interface.params, "srv-lnx01")   # l'aperçu n'écrit rien
    statut, _, corps = poster(interface, "/creer", formulaire)
    assert statut == 200 and json.loads(corps)["projet"] == "sans"
    arguments, avec_maitre = lancements[0]
    assert arguments[:2] == ["virtualbox", "deployer"] and arguments[2].endswith("srv-lnx01.yml") and avec_maitre
    assert assistant.lire(interface.params, "srv-lnx01")["pare-feu"] == {"type": "aucun"}
    assert arguments[-1] == "--depart"
    page = requete(interface, "/creer", cookie=interface.session)[2]
    assert "Création de SRV-LNX01" in page and MAITRE not in page
    liste = requete(interface, "/fragment/mes-vms", cookie=interface.session)[2]
    assert "Sans projet" in liste and "SRV-LNX01" in liste and "création..." in liste   # visible tout de suite


def test_creation_refusee_sans_rien_ecrire(interface, virtualbox, lancements, monkeypatch):
    from forgewright import assistant

    statut, _, corps = poster(interface, "/creer", "onglet=vm&hyperviseur=virtualbox&v_modele=winserver2025-core&v_zone=nat")
    assert statut == 400 and "préparer d'abord" in json.loads(corps)["erreur"]
    statut, _, corps = poster(interface, "/creer", "onglet=infra&hyperviseur=virtualbox&pare_feu=1&nom=!!!&zone=serveurs&ligne=m0")
    assert statut == 400 and "nom de projet" in json.loads(corps)["erreur"]
    monkeypatch.setattr(interface, "lancer", lambda *a, **k: (_ for _ in ()).throw(ValueError("refus")))
    assert poster(interface, "/creer", "onglet=vm&hyperviseur=virtualbox&v_modele=debian13&projet=nouveau&projet_nom=TP")[0] == 400
    from forgewright import projets
    assert projets.liste(interface.params) == []
    assert not assistant.existe(interface.params, "srv-lnx01") and not lancements


def test_infra_en_place_modifiee(interface, virtualbox, lancements):
    lab_glpi(interface)
    page = requete(interface, "/creer?infra=test-assistant", cookie=interface.session)[2]
    assert "Modifier <em>test-assistant" in page and "value='SRV-GLPI'" in page
    formulaire = ("onglet=infra&infra=test-assistant&nom=test-assistant&hyperviseur=virtualbox&taille=16go&pare_feu=1&zone=serveurs&zone=admin"
                  "&vlan_serveurs=10&vlan_admin=99&ligne=m0&m0_modele=debian13&m0_nom=SRV-GLPI&m0_ancien=SRV-GLPI&m0_zone=serveurs&m0_ip=10"
                  "&m0_f=glpi&m0_memoire=2,5&ligne=m1&m1_modele=debian13&m1_nom=SRV-LNX01&m1_ancien=SRV-LNX01&m1_zone=serveurs&m1_ip=11")
    resume = json.loads(poster(interface, "/creer/apercu", formulaire)[2])["resume"]
    assert "2560 Mo" in resume and "Appliquer les modifications" in resume
    assert poster(interface, "/creer", formulaire)[0] == 200
    assert lancements[0][0][1] == "appliquer" and "--oui" in lancements[0][0]


def test_suivi_sous_le_bouton(interface, virtualbox):
    lab_glpi(interface)
    tache = Tache("Création de TP", "lab-test-assistant", [], "/", "deployer", "test-assistant", "virtualbox")
    interface.taches[tache.id] = tache
    lire = lambda: requete(interface, "/fragment/suivi", cookie=interface.session)[2]  # noqa: E731
    tache.afficher("[étape 2/5] Démarrage des machines")
    assert "étape 2 sur 5" in lire() and "Voir le journal" in lire()
    tache.fin = "réussie"
    assert "terminé" in lire()
    assert poster(interface, f"/tache/{tache.id}/vu")[0] == 200 and lire() == ""
    tache.fin, tache.vue = "échec (code 1)", False
    tache.afficher("SRV-GLPI signale une erreur <au premier démarrage>")
    assert "&lt;au premier démarrage&gt;" in lire() and "Réessayer" in lire()


# Projets -----------------------------------------------------------------------------------------------------

def test_projet_de_bout_en_bout(interface, virtualbox, lancements):
    from forgewright import projets

    lab_glpi(interface)
    page = requete(interface, "/creer", cookie=interface.session)[2]
    assert "10.4.10.0/24" in page and "data-projet='test-assistant'" in page and "Ranger dans le projet" in page
    liste = requete(interface, "/fragment/mes-vms", cookie=interface.session)[2]
    assert "id='projet-test-assistant'" in liste and "3 sur 3 en marche" in liste and "Sans projet" not in liste
    assert poster(interface, "/projet/creer", "nom=%C3%89preuve+<E6>")[0] == 200
    assert "Épreuve &lt;E6&gt;" in requete(interface, "/fragment/mes-vms", cookie=interface.session)[2]
    assert poster(interface, "/projet/creer", "nom=epreuve e6")[0] == 400
    assert poster(interface, "/ranger", "cle=lab:test-assistant&projet=epreuve-e6")[0] == 200
    assert poster(interface, "/projet/epreuve-e6/renommer", "nom=E6")[0] == 200
    assert "FW-01" in requete(interface, "/fragment/pare-feu?projet=epreuve-e6&hyperviseur=virtualbox", cookie=interface.session)[2]
    assert "data-installer" in requete(interface, "/fragment/pare-feu?projet=test-assistant&hyperviseur=virtualbox", cookie=interface.session)[2]
    gerer = requete(interface, "/fragment/projet/epreuve-e6", cookie=interface.session)[2]
    assert "Prendre le point de départ" in gerer and "Revenir au départ" not in gerer and "Schéma réseau" in gerer
    statut, entetes, svg = requete(interface, "/projet/epreuve-e6/schema.svg?telecharger=1", cookie=interface.session)
    assert statut == 200 and entetes["Content-Type"] == "image/svg+xml" and "schema-e6.svg" in entetes["Content-Disposition"] and "SRV-GLPI" in svg
    # Une action sur le projet occupe toutes ses VM.
    assert poster(interface, "/projet/epreuve-e6/revenir")[0] == 400   # sans confirmation
    assert poster(interface, "/projet/epreuve-e6/arreter")[0] == 200
    assert lancements[-1] == (["projet", "arreter", "epreuve-e6"], False)
    assert poster(interface, "/lab/virtualbox/test-assistant/vm/SRV-GLPI/demarrer")[0] == 400
    assert poster(interface, "/fin-de-seance")[0] == 400
    for t in interface.taches.values():
        t.fin = "réussie"
    assert poster(interface, "/projet/epreuve-e6/revenir", "confirmer=epreuve-e6")[0] == 200 and lancements[-1][0][-1] == "--oui"
    for t in interface.taches.values():
        t.fin = "réussie"
    assert poster(interface, "/fin-de-seance")[0] == 200 and lancements[-1][0] == ["fin-de-seance"]
    assert poster(interface, "/projet/epreuve-e6/supprimer")[0] == 400
    assert poster(interface, "/projet/epreuve-e6/supprimer", "confirmer=epreuve-e6")[0] == 200
    assert projets.place(interface.params, "lab:test-assistant") == projets.SANS
    assert "Sans projet" in requete(interface, "/fragment/mes-vms", cookie=interface.session)[2]
    assert poster(interface, "/projet/inconnu/arreter")[0] == 400


def test_installer_un_pare_feu_seul(interface, virtualbox, lancements):
    from forgewright import assistant, projets

    formulaire = "onglet=parefeu&hyperviseur=virtualbox&projet=nouveau&projet_nom=TP+R%C3%A9seau&pf_zone=serveurs&pf_zone=dmz&v_modele=debian13&ligne=m0"
    statut, _, corps = poster(interface, "/creer", formulaire)
    assert statut == 200 and json.loads(corps)["projet"] == "tp-reseau"
    donnees = assistant.lire(interface.params, "tp-reseau")
    assert donnees["machines"] == [] and set(donnees["zones"]) == {"serveurs", "dmz"} and projets.nom(interface.params, "tp-reseau") == "TP Réseau"
    assert "Pare-feu du projet TP Réseau" in requete(interface, "/fragment/suivi", cookie=interface.session)[2]
    assert "création..." in requete(interface, "/fragment/pare-feu?projet=tp-reseau&hyperviseur=virtualbox", cookie=interface.session)[2]


def test_connexion_et_plus(interface, virtualbox, lancements):
    lab_glpi(interface)
    Coffre(interface.params.coffre).definir(MAITRE, "labs/test-assistant/admin", "Secret-Du-Lab-42")
    base = "/fragment/vm/virtualbox/test-assistant"
    page = requete(interface, f"{base}/SRV-GLPI/connexion", cookie=interface.session)[2]
    assert "http://10.4.10.10" in page and "Secret-Du-Lab-42" not in page and "labs/test-assistant/admin" in page
    statut, entetes, corps = poster(interface, "/lab/virtualbox/test-assistant/secret", "cle=labs/test-assistant/admin")
    assert json.loads(corps) == {"valeur": "Secret-Du-Lab-42"} and entetes["Cache-Control"] == "no-store"
    assert json.loads(poster(interface, "/lab/virtualbox/test-assistant/secret", "cle=labs/autre/admin")[2]) == {"valeur": ""}
    assert "https://10.4.99.254" in requete(interface, f"{base}/FW-01/connexion", cookie=interface.session)[2]
    assert "Supprimer l&#x27;infra" in requete(interface, f"{base}/FW-01/plus", cookie=interface.session)[2]
    plus = requete(interface, f"{base}/SRV-GLPI/plus", cookie=interface.session)[2]
    assert "Prendre un instantané" in plus and "Déplacer" in plus and "/vm/SRV-GLPI/supprimer" in plus
    assert requete(interface, f"{base}/INCONNUE/plus", cookie=interface.session)[0] == 400


# Mes VMs -----------------------------------------------------------------------------------------------------

def test_action_sur_une_vm_sans_changer_de_page(interface, virtualbox, lancements):
    lab_glpi(interface)
    base = "/lab/virtualbox/test-assistant"
    statut, _, corps = poster(interface, f"{base}/vm/SRV-GLPI/arreter")
    tache = interface.taches[json.loads(corps)["tache"]]
    assert statut == 200 and lancements == [(["machine", "arreter", "test-assistant", "SRV-GLPI"], False)]
    assert "Arrêt en cours" in requete(interface, "/fragment/mes-vms", cookie=interface.session)[2]
    # Une infra et ses VM ne changent pas en même temps.
    assert poster(interface, f"{base}/vm/SRV-GLPI/demarrer")[0] == 400
    assert poster(interface, f"{base}/arreter")[0] == 400
    tache.afficher("VBoxManage controlvm : <erreur>")
    tache.fin = "échec (code 1)"
    page = requete(interface, "/fragment/mes-vms", cookie=interface.session)[2]
    assert "pas réussi" in page and "VBoxManage controlvm : &lt;erreur&gt;" in page
    assert poster(interface, f"/tache/{tache.id}/vu")[0] == 200
    assert "pas réussi" not in requete(interface, "/fragment/mes-vms", cookie=interface.session)[2]
    assert poster(interface, f"{base}/vm/SRV-GLPI/formater")[0] == 400
    # Suppression : seulement confirmée.
    assert poster(interface, f"{base}/vm/SRV-GLPI/supprimer")[0] == 400
    assert poster(interface, f"{base}/detruire", "confirmer=autre")[0] == 400
    assert poster(interface, f"{base}/detruire", "confirmer=test-assistant")[0] == 200
    assert lancements[-1] == (["virtualbox", "detruire", "test-assistant", "--oui"], True)


def test_vm_introuvable_reparable_et_vm_occupee(interface, virtualbox, lancements, monkeypatch):
    from forgewright import virtualbox_lab as vl
    lab_glpi(interface)
    vm = {"modele": "opnsense", "adresse": "dhcp", "vue": "", "pret": True}
    monkeypatch.setattr(vl, "etat_lab", lambda params, nom: [
        {**vm, "nom": "FW-01", "existe": False, "allumee": False, "occupee": False},
        {**vm, "nom": "SRV-GLPI", "modele": "debian13", "existe": True, "allumee": True, "occupee": True}])
    page = requete(interface, "/fragment/mes-vms", cookie=interface.session)[2]
    base = "/lab/virtualbox/test-assistant/vm"
    assert f"{base}/FW-01/reparer" in page and "occupée" in page and "éteinte" not in page
    assert f"{base}/SRV-GLPI/arreter" not in page
    assert poster(interface, f"{base}/FW-01/reparer")[0] == 200
    assert lancements == [(["machine", "reparer", "test-assistant", "FW-01"], False)]


def test_infra_pas_terminee_se_reprend(interface, virtualbox, lancements):
    lab_glpi(interface, complet=False)
    page = requete(interface, "/fragment/mes-vms", cookie=interface.session)[2]
    assert "création pas terminée" in page and "Reprendre la création" in page
    assert poster(interface, "/infra/test-assistant/reprendre")[0] == 200
    assert lancements[0][0][:2] == ["virtualbox", "deployer"]


def test_adoption_groupee_et_retour(interface, virtualbox, lancements):
    from forgewright import adoption

    page = requete(interface, "/fragment/autres", cookie=interface.session)[2]
    assert "TP Routage" in page and "Kali" in page
    assert poster(interface, "/adopter/virtualbox", "ref=C:\\pirate.vmx")[0] == 400   # seulement une VM de l'hyperviseur
    assert poster(interface, "/adopter/virtualbox", "ref=uuid-1&ref=uuid-2")[0] == 200
    assert "TP Routage" not in requete(interface, "/fragment/autres", cookie=interface.session)[2]
    page = requete(interface, "/fragment/mes-vms", cookie=interface.session)[2]
    assert "TP Routage" in page and "1 sur 2 en marche" in page
    assert poster(interface, "/lab/virtualbox/@virtualbox/vm/uuid-2/demarrer")[0] == 200
    assert lancements == [(["machine", "demarrer", "@virtualbox", "uuid-2"], False)]
    assert poster(interface, "/lab/virtualbox/@virtualbox/vm/uuid-3/demarrer")[0] == 400   # pas adoptée
    assert poster(interface, "/lab/virtualbox/@virtualbox/vm/uuid-1/relacher")[0] == 200
    assert [v["ref"] for v in adoption.adoptees(interface.params)] == ["uuid-2"]


def test_mots_de_passe_du_lab_a_la_demande(interface, virtualbox):
    lab_glpi(interface)
    Coffre(interface.params.coffre).definir(MAITRE, "labs/test-assistant/admin", "Secret-Du-Lab-42")
    page = requete(interface, "/lab/virtualbox/test-assistant", cookie=interface.session)[2]
    assert "Secret-Du-Lab-42" not in page and "Afficher les mots de passe" in page
    statut, entetes, page = poster(interface, "/lab/virtualbox/test-assistant/secrets", script=False)
    assert statut == 200 and "Secret-Du-Lab-42" in page and entetes["Cache-Control"] == "no-store"


# Tâches et version ----------------------------------------------------------------------------------------------

def test_vraie_commande_mot_de_passe_par_tube_et_erreur_lisible(interface):
    """Commandes réelles en sous-processus : le mot de passe passe par l'entrée standard, l'échec se lit en clair."""
    tache = interface.lancer("Coffre", "essai", ["coffre", "liste"], "/", avec_maitre=True)
    assert attendre(tache) == "réussie", tache.lignes
    assert MAITRE not in " ".join(tache.lignes) + tache.commande
    tache = interface.lancer("Arrêt", "essai", ["machine", "arreter", "inconnu", "SRV-X"], "/")
    assert attendre(tache).startswith("échec") and "absente du lab inconnu" in tache.erreur()
    corps = json.loads(requete(interface, "/activite", cookie=interface.session)[2])
    assert corps == {"taches": [], "en_cours": 0, "finies": 2}


def test_quitter_refuse_pendant_une_tache(interface):
    interface.taches["x"] = Tache("Essai", "essai", ["version"], "/")
    statut, _, page = poster(interface, "/quitter", script=False)
    assert statut == 409 and "Fermeture impossible" in page


def test_quitter_en_eteignant_les_vm(interface, virtualbox, lancements, monkeypatch):
    lab_glpi(interface)
    lire = lambda chemin: requete(interface, chemin, cookie=interface.session)  # noqa: E731
    assert json.loads(lire("/quitter/etat")[2]) == {"allumees": 3}
    ferme = threading.Event()
    monkeypatch.setattr(interface.serveur, "shutdown", ferme.set)
    monkeypatch.setattr("forgewright.fenetre.fermer_fenetre", lambda titre: True)
    assert lire("/quitter")[0] == 303 and not ferme.is_set()   # cette adresse seule ne ferme rien
    statut, entetes, _ = poster(interface, "/quitter", "eteindre=1", script=False)
    assert statut == 303 and entetes["Location"] == "/quitter" and lancements[-1][0] == ["fin-de-seance"]
    tache = interface.taches[interface.fermeture]
    assert f"data-tache='{tache.id}'" in lire("/quitter")[2] and not ferme.is_set()
    tache.fin = "échec (code 1)"
    tache.lignes.append("20:00:00 SRV-GLPI ne s'éteint pas")
    page = lire("/quitter")[2]
    assert "SRV-GLPI ne s&#x27;éteint pas" in page and "Quitter quand même" in page and not ferme.is_set()
    tache.fin = "réussie"
    assert "est fermé" in lire("/quitter")[2] and ferme.wait(5)


def test_nouvelle_version_signalee_et_ancienne_instance_fermee(interface, monkeypatch):
    from forgewright import fenetre

    assert fenetre.version_installee() == interface_version() and not interface.nouvelle_version()
    monkeypatch.setattr(fenetre, "version_installee", lambda: "9.9.9")
    page = requete(interface, "/infos", cookie=interface.session)[2]
    assert "Nouvelle version installée (9.9.9)" in page and "Relancer" in page
    fenetre.noter(interface.params.racine, interface.port, interface.jeton)
    adresse, version = fenetre.deja_lancee(interface.params.racine)
    assert version == interface_version()
    interface.taches["x"] = Tache("Essai", "essai", ["version"], "/")
    assert fenetre.fermer(adresse, attente=1) is False   # une tâche tourne : elle n'est pas coupée
    interface.taches.clear()
    ferme = []
    monkeypatch.setattr(interface.serveur, "shutdown", lambda: ferme.append(True))
    fenetre.fermer(adresse, attente=0.5)
    assert ferme


def interface_version():
    from forgewright import __version__
    return __version__


def test_en_tete_http_sur_une_seule_ligne():
    from forgewright.web import _une_ligne
    assert _une_ligne("/creer\r\nSet-Cookie: vole=1") == "/creerSet-Cookie: vole=1"
