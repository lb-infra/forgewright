from pathlib import Path

import pytest

from forgewright.topologie import Topologie, charger, valider

EXEMPLE = Path(__file__).parent.parent / "src" / "forgewright" / "exemples" / "tp-ad-glpi.yml"


def base() -> dict:
    return {
        "lab": "test",
        "site": {"id": 1, "domaine": "vertex.internal", "netbios": "VERTEX"},
        "zones": {"serveurs": {"vlan": 10}, "clients": {"vlan": 20}},
        "machines": [
            {"nom": "SRV-DC01", "modele": "winserver2025-core", "zone": "serveurs", "ip": 1, "roles": ["ad-foret"]},
        ],
    }


def test_exemple_valide():
    topo, erreurs = charger(EXEMPLE)
    assert erreurs == []
    dc = topo.machines[0]
    assert topo.adresse(dc) == "10.1.10.1"


def test_domaine_local_refuse():
    donnees = base()
    donnees["site"]["domaine"] = "vertex.local"
    assert any(".local" in e for e in valider(Topologie.model_validate(donnees)))


def test_ip_en_double():
    donnees = base()
    donnees["machines"].append({"nom": "SRV-GLPI", "modele": "debian13", "zone": "serveurs", "ip": 1})
    assert any("déjà attribuée" in e for e in valider(Topologie.model_validate(donnees)))


def test_passerelle_reservee():
    donnees = base()
    donnees["machines"][0]["ip"] = 254
    assert any("hors plage" in e for e in valider(Topologie.model_validate(donnees)))


def test_nom_trop_long():
    donnees = base()
    donnees["machines"][0]["nom"] = "SERVEUR-BEAUCOUP-TROP-LONG"
    assert any("nom invalide" in e for e in valider(Topologie.model_validate(donnees)))


def test_jonction_sans_dc():
    donnees = base()
    donnees["machines"] = [{"nom": "CLI-01", "modele": "win11", "zone": "clients", "ip": 10, "domaine": True}]
    assert any("aucun contrôleur" in e for e in valider(Topologie.model_validate(donnees)))


def test_serveur_dhcp_sans_role():
    donnees = base()
    donnees["zones"]["clients"]["dhcp"] = {"plage": [100, 200], "serveur": "SRV-DC01"}
    assert any("rôle dhcp" in e for e in valider(Topologie.model_validate(donnees)))


@pytest.mark.parametrize("cle", ["inconnue", "profil"])
def test_structure_invalide(cle, tmp_path):
    donnees = base()
    donnees[cle] = "n'importe quoi"
    fichier = tmp_path / "t.yml"
    import yaml
    fichier.write_text(yaml.safe_dump(donnees), encoding="utf-8")
    topo, erreurs = charger(fichier)
    assert topo is None and erreurs


def test_serveur_de_bases_joignable_par_glpi():
    donnees = base()
    donnees["zones"]["dmz"] = {"vlan": 30}
    donnees["machines"] += [
        {"nom": "SRV-GLPI", "modele": "debian13", "zone": "serveurs", "ip": 10, "services": ["glpi"]},
        {"nom": "SRV-BDD", "modele": "debian13", "zone": "serveurs", "ip": 11, "services": ["mariadb"]},
    ]
    assert valider(Topologie.model_validate(donnees)) == []
    # Base en DMZ : aucun flux de base de données vers la zone exposée, la topologie est refusée.
    donnees["machines"][2]["zone"] = "dmz"
    assert any("pas de flux de base de données" in e for e in valider(Topologie.model_validate(donnees)))
    donnees["machines"][2].update(zone="serveurs", ip="dhcp")
    assert any("IP fixe" in e for e in valider(Topologie.model_validate(donnees)))


def test_exemple_essai_web_valide():
    _, erreurs = charger(Path(__file__).parent.parent / "src" / "forgewright" / "exemples" / "essai-web.yml")
    assert erreurs == []


def test_jonction_refusee_depuis_la_dmz():
    donnees = base()
    donnees["zones"]["dmz"] = {"vlan": 30}
    donnees["machines"].append({"nom": "SRV-RP", "modele": "debian13", "zone": "dmz", "ip": 10, "domaine": True})
    assert any("ne rejoint pas le domaine" in e for e in valider(Topologie.model_validate(donnees)))


@pytest.mark.parametrize("nom", ["essai<web>", "Essai", "tp ad", "-tp", "tp-", "tp/ad", "a" * 41])
def test_nom_de_lab_non_portable_refuse(nom):
    donnees = base()
    donnees["lab"] = nom
    assert any("nom invalide" in e and "lab" in e for e in valider(Topologie.model_validate(donnees)))


def test_tous_les_exemples_ont_un_nom_de_lab_portable():
    for fichier in sorted(EXEMPLE.parent.glob("*.yml")):
        topo, erreurs = charger(fichier)
        assert topo is not None and not [e for e in erreurs if e.startswith("lab ")], fichier.name
