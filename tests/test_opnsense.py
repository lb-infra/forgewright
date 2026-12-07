import importlib.util
import xml.etree.ElementTree as ET
from pathlib import Path

SCRIPT = Path(__file__).parent.parent / "src" / "vforge" / "gabarits" / "opnsense" / "scripts" / "vforge-premier-demarrage.py"
USINE = """<?xml version="1.0"?>
<opnsense><system><hostname>OPNsense</hostname><domain>localdomain</domain>
<user><name>root</name><password>ancien</password></user></system>
<interfaces><lan><if>vmx0</if><ipaddr>192.168.1.1</ipaddr><subnet>24</subnet></lan></interfaces>
<filter><rule><descr>usine</descr></rule></filter></opnsense>"""


def charger(tmp_path, valeurs, monkeypatch):
    spec = importlib.util.spec_from_file_location("premier", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    config = tmp_path / "config.xml"
    config.write_text(USINE, encoding="utf-8")
    monkeypatch.setattr(module, "CONFIG", config)
    monkeypatch.setattr(module, "FAIT", tmp_path / "fait")
    monkeypatch.setattr(module, "lire", lambda nom: valeurs.get(nom, ""))
    signaux = []
    monkeypatch.setattr(module, "signaler", signaux.append)
    monkeypatch.setattr(module, "cartes_par_mac", lambda: {
        "00:50:56:00:00:01": "vmx0", "00:50:56:00:00:02": "vmx1", "00:50:56:00:00:03": "vmx2", "00:50:56:00:00:04": "vmx3"})
    return module, config, signaux


def test_configuration_du_pare_feu(tmp_path, monkeypatch):
    valeurs = {"cartes": "00:50:56:00:00:01=wan=dhcp;00:50:56:00:00:02=serveurs=10.1.10.254/24;"
                         "00:50:56:00:00:03=clients=10.1.20.254/24;00:50:56:00:00:04=admin=10.1.99.254/24",
               "lan": "admin", "nom": "FW-01", "domaine": "vertex.internal", "relais": "clients=10.1.10.1"}
    module, config, signaux = charger(tmp_path, valeurs, monkeypatch)
    module.main()
    racine = ET.parse(config).getroot()
    interfaces = racine.find("interfaces")
    assert interfaces.find("wan/if").text == "vmx0" and interfaces.find("wan/ipaddr").text == "dhcp"
    assert interfaces.find("lan/if").text == "vmx3" and interfaces.find("lan/ipaddr").text == "10.1.99.254"
    assert interfaces.find("opt1/descr").text == "SERVEURS" and interfaces.find("opt2/subnet").text == "24"
    regles = {r.findtext("descr"): r for r in racine.find("filter").findall("rule")}
    assert "usine" not in regles and "VForge : clients vers serveurs" in regles
    # Internet sans les autres zones : destination « tout sauf 10.0.0.0/8 ».
    internet = regles["VForge : serveurs vers Internet"]
    assert internet.findtext("destination/address") == "10.0.0.0/8" and internet.findtext("destination/not") == "1"
    assert internet.find("destination/any") is None
    assert regles["VForge : serveurs, ping de la passerelle"].findtext("destination/network") == "opt1ip"
    assert regles["VForge : admin, DNS de la passerelle"].findtext("destination/port") == "53"
    assert regles["VForge : administration vers toutes les zones"].find("destination/any") is not None
    assert racine.findtext("system/hostname") == "fw-01" and signaux == ["pret"]
    # Relais DHCP de la zone clients vers le contrôleur, et réponse autorisée côté serveurs.
    relais = racine.find("OPNsense/DHCRelay")
    destination = relais.find("destinations")
    assert destination.findtext("server") == "10.1.10.1"
    assert relais.findtext("relays/interface") == "opt2" and relais.findtext("relays/destination") == destination.get("uuid")
    reponse = next(r for r in racine.find("filter").findall("rule") if "DHCP" in (r.findtext("descr") or ""))
    assert reponse.findtext("interface") == "opt1" and reponse.findtext("destination/port") == "67"


def test_modele_sans_configuration_garde_l_usine(tmp_path, monkeypatch):
    module, config, signaux = charger(tmp_path, {}, monkeypatch)
    module.main()
    assert config.read_text(encoding="utf-8") == USINE and signaux == ["pret"]
