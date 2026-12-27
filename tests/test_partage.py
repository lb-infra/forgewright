"""Dupliquer, partager et ouvrir un projet."""
import urllib.parse

import pytest
import yaml
from test_web import interface, lab_glpi, lancements, poster, requete, virtualbox  # noqa: F401

from forgewright import assistant, partage, projets


@pytest.fixture
def projet(interface, virtualbox):  # noqa: F811
    """Projet « TP GLPI » : pare-feu, SRV-GLPI et SRV-LNX01 déployés."""
    lab_glpi(interface)
    p = projets.creer(interface.params, "TP GLPI")
    projets.ranger(interface.params, projets.cle_lab("test-assistant"), p)
    return p


def envoi(**champs):
    return urllib.parse.urlencode(champs)


def test_dupliquer(interface, projet, lancements):  # noqa: F811
    page = requete(interface, f"/fragment/projet/{projet}", cookie=interface.session)[2]
    assert "TP GLPI (copie)" in page and "10.1.x.x" in page and "3 VM à créer" in page
    statut, _, corps = poster(interface, f"/projet/{projet}/dupliquer", envoi(nom="TP GLPI (copie)"))
    assert statut == 200, corps
    copie = assistant.lire(interface.params, "tp-glpi-copie")
    origine = assistant.lire(interface.params, "test-assistant")
    assert copie["machines"] == origine["machines"] and copie["zones"] == origine["zones"]
    assert copie["site"] == {**origine["site"], "id": 1}
    assert [a[:2] for a, _ in lancements] == [["virtualbox", "deployer"]]
    assert projets.place(interface.params, projets.cle_lab("tp-glpi-copie")) == projets.par_nom(interface.params, "TP GLPI (copie)")
    # Même nom une seconde fois : refusé, rien n'est écrit.
    assert poster(interface, f"/projet/{projet}/dupliquer", envoi(nom="TP GLPI (copie)"))[0] == 400
    assert not assistant.existe(interface.params, "tp-glpi-copie-2")
    assert partage.nom_propose(interface.params, "TP GLPI", "copie") == "TP GLPI (copie 2)"


def test_echec_au_lancement_ne_laisse_rien(interface, projet, monkeypatch):  # noqa: F811
    def rate(*_, **__):
        raise OSError("lancement impossible")
    monkeypatch.setattr(interface, "lancer", rate)
    assert poster(interface, f"/projet/{projet}/dupliquer", envoi(nom="Copie"))[0] == 400
    assert projets.par_nom(interface.params, "Copie") is None and not assistant.existe(interface.params, "copie")


def test_partager_puis_ouvrir(interface, projet, lancements):  # noqa: F811
    donnees = assistant.lire(interface.params, "test-assistant")
    donnees["machines"][1]["script"] = r"C:\Users\Prenom Nom\prive.sh"
    assistant.ecrire(interface.params, donnees)
    page = requete(interface, f"/fragment/projet/{projet}", cookie=interface.session)[2]
    assert "le script de SRV-LNX01" in page
    statut, entetes, texte = requete(interface, f"/projet/{projet}/partage", cookie=interface.session)
    assert statut == 200 and entetes["Content-Disposition"] == 'attachment; filename="tp-glpi.forgewright.yml"'
    assert "prive" not in texte and "Prenom" not in texte and "test-assistant" not in texte
    statut, _, corps = poster(interface, "/partage/lire", envoi(contenu=texte))
    assert statut == 200 and "SRV-GLPI" in corps and "TP GLPI (2)" in corps and "Créer les VM" in corps
    assert not lancements and len(projets.liste(interface.params)) == 1   # rien n'est créé par la lecture
    statut, _, corps = poster(interface, "/partage/ouvrir", envoi(contenu=texte, nom="Reçu", suite="creer"))
    assert statut == 200, corps
    recu = assistant.lire(interface.params, "recu")
    assert recu["site"]["id"] == 1 and "script" not in recu["machines"][1] and len(lancements) == 1


def test_modele_manquant_projet_seulement_enregistre(interface, projet, lancements, monkeypatch):  # noqa: F811
    from forgewright import catalogue
    texte = partage.exporter(interface.params, projet)
    monkeypatch.setattr(catalogue, "modeles_prets", lambda params, h: {"opnsense"})
    corps = poster(interface, "/partage/lire", envoi(contenu=texte))[2]
    assert "à préparer" in corps and "Enregistrer le projet" in corps and "Créer les VM" not in corps
    assert poster(interface, "/partage/ouvrir", envoi(contenu=texte, nom="Reçu", suite="creer"))[0] == 200
    assert assistant.existe(interface.params, "recu") and not lancements
    assert "/creer?infra=recu" in requete(interface, "/fragment/mes-vms", cookie=interface.session)[2]
    corps = poster(interface, "/partage/ouvrir", envoi(contenu=texte, nom="Autre", suite="modifier"))[2]
    assert "/creer?infra=autre" in corps


def test_vm_seules_creees_l_une_apres_l_autre(interface, virtualbox, monkeypatch):  # noqa: F811
    params, lancees = interface.params, []
    seule = lambda nom: {"mode": "examen", "site": {"id": 1, "domaine": "lab.internal", "netbios": "LAB"}, "pare-feu": {"type": "aucun"},  # noqa: E731
                         "machines": [{"nom": nom, "modele": "debian13", "zone": "nat", "ip": "dhcp"}]}

    class Fausse:
        id = "t1"

    def lancer(titre, cible, arguments, retour, apres=None, **_):
        lancees.append((cible, apres))
        return Fausse()
    monkeypatch.setattr(interface, "lancer", lancer)
    texte = yaml.safe_dump({partage.MARQUE: 1, "projet": "Deux VM", "infras": [seule("SRV-A"), seule("SRV-B")]})
    statut, _, corps = poster(interface, "/partage/ouvrir", envoi(contenu=texte, nom="Deux VM", suite="creer"))
    assert statut == 200, corps
    assert [c for c, _ in lancees] == ["lab-deux-vm-srv-a"]
    lancees[0][1]()   # la première a réussi
    assert [c for c, _ in lancees] == ["lab-deux-vm-srv-a", "lab-deux-vm-srv-b"] and lancees[1][1] is None
    assert {assistant.lire(params, n)["site"]["id"] for n in ("deux-vm-srv-a", "deux-vm-srv-b")} == {1, 2}


@pytest.mark.parametrize("piege", [
    lambda d: d["infras"][0]["machines"][0].update(script="/etc/passwd"),
    lambda d: d["infras"][0]["machines"][0].update(iso="C:\\x.iso"),
    lambda d: d["infras"][0].update(utilisateurs="../secret.csv"),
    lambda d: d["infras"][0]["machines"][0].update(paquets=["curl; rm -rf /"]),
    lambda d: d["infras"][0]["machines"][0].update(paquets=["-oAPT::x"]),
    lambda d: d["infras"][0]["machines"][0].update(services=[{"glpi": {"ldap": "$(id)"}}]),
    lambda d: d["infras"][0]["machines"][0].update(services=["inconnu"]),
    lambda d: d["infras"][0]["machines"][0].update(roles=["inconnu"]),
    lambda d: d["infras"][0]["machines"][0].update(modele="libre"),
    lambda d: d["infras"][0]["machines"][0].update(nom="A\nB"),
    lambda d: d["infras"][0].update(zones={"a'; x": {"vlan": 10}}),
    lambda d: d["infras"][0].update(site={"id": 1, "domaine": "a b", "netbios": "X"}),
    lambda d: d["infras"][0].update(lab="../../x"),
    lambda d: d["infras"].append(d["infras"][0]),
    lambda d: d.update({partage.MARQUE: 2}),
    lambda d: d.update(infras=[]),
    lambda d: d.update(infras="x"),
    lambda d: d["infras"][0].update(machines=["x"]),
])
def test_fichier_piege_refuse(interface, projet, piege):  # noqa: F811
    donnees = yaml.safe_load(partage.exporter(interface.params, projet))
    partage.lire(yaml.safe_dump(donnees))   # intact : accepté
    piege(donnees)
    with pytest.raises(ValueError):
        partage.lire(yaml.safe_dump(donnees))


@pytest.mark.parametrize("texte", ["", "bonjour", "- 1", "a: &x [1]\nb: *x", "!!python/object/apply:os.system [id]", "[" * 5000, "x" * 30000, "\x00"])
def test_fichier_quelconque_refuse(texte):
    with pytest.raises(ValueError):
        partage.lire(texte)


def test_nom_de_projet_piege_echappe(interface, projet):  # noqa: F811
    donnees = yaml.safe_load(partage.exporter(interface.params, projet))
    donnees["projet"] = "<script>alert(1)</script>"
    corps = poster(interface, "/partage/lire", envoi(contenu=yaml.safe_dump(donnees)))[2]
    assert "&lt;script&gt;" in corps and "<script>" not in corps
