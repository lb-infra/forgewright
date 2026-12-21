"""Formulaire « Créer mon lab » : valeurs par défaut, erreurs, aller-retour avec les exemples, VM sans pare-feu."""

import pytest

from forgewright import assistant, creation, lab
from forgewright import plan as plans
from forgewright.config import Parametres
from forgewright.topologie import EXEMPLES, charger_donnees


@pytest.fixture
def params(tmp_path, monkeypatch):
    monkeypatch.setenv("FORGEWRIGHT_RACINE", str(tmp_path / "ForgeWright"))
    monkeypatch.setattr(assistant, "profil_conseille", lambda: "16go")
    p = Parametres.charger()
    p.initialiser()
    return p


def champs(**valeurs):
    return {c: v if isinstance(v, list) else [v] for c, v in {"onglet": "infra", "hyperviseur": "vmware", "pare_feu": "1", **valeurs}.items()}


def test_valeurs_par_defaut_d_une_infra(params):
    compo = creation.composer(params, champs(
        zone=["serveurs", "clients", "admin"], ligne=["m0", "m1", "m2", "m3"], m0_modele="debian13", m0_ip="1", m1_modele="winserver2025-core",
        m1_f=["ad", "dhcp"], m2_modele="win11", m2_f=["domaine"], m3_modele="debian13", m3_f=["glpi"], m3_memoire="1,5"))
    assert not compo.erreurs and compo.lab == "mon-lab"
    machines = {m["nom"]: m for m in compo.donnees["machines"]}
    assert set(machines) == {"SRV-LNX01", "SRV-DC01", "CLI-W11-01", "SRV-GLPI"}
    assert machines["SRV-DC01"]["ip"] == 2                       # .1 est tapé pour une autre machine
    assert machines["CLI-W11-01"]["ip"] == "dhcp" and machines["CLI-W11-01"]["zone"] == "clients"
    assert compo.donnees["zones"]["clients"]["dhcp"] == {"plage": [100, 200], "serveur": "SRV-DC01"}
    assert machines["SRV-GLPI"]["memoire"] == 1536
    assert compo.donnees["site"]["domaine"] == "mon-lab.internal"
    assert compo.lignes[1].pris["ip"] == "10.1.10.2" and compo.lignes[2].pris["ip"] == "DHCP"
    assert "opnsense" in compo.manquants and compo.plan.pare_feu


def test_publication_ajoute_le_reverse_proxy(params):
    compo = creation.composer(params, champs(zone=["serveurs"], ligne=["m0"], m0_modele="debian13", m0_f=["glpi", "publier"]))
    assert not compo.erreurs and "dmz" in compo.donnees["zones"] and any("SRV-RP" in a for a in compo.alertes)
    assert compo.plan.proxy and compo.plan.publies


@pytest.mark.parametrize("valeurs, attendu", [
    ({"zone": []}, "au moins une zone"),
    ({"zone": ["serveurs", "clients"], "vlan_clients": "10"}, "même adresse"),
    ({"zone": ["serveurs"], "m0_ip": "10.9.9.9"}, "dans la zone serveurs"),
    ({"zone": ["serveurs"], "m0_ip": "300"}, "entre 1 et 253"),
    ({"zone": ["serveurs"], "m0_memoire": "beaucoup"}, "n'est pas un nombre"),
    ({"zone": ["serveurs"], "m0_modele": "libre"}, "fichier ISO"),
    ({"zone": ["serveurs"], "m0_modele": "winserver2025-core", "m0_f": ["dhcp"]}, "avec Active Directory"),
    ({"zone": ["serveurs"], "m0_f": ["domaine"]}, "aucun contrôleur"),
    ({"pare_feu": "", "m0_modele": "winserver2025-core", "m0_f": ["ad"]}, "adresses fixes"),
])
def test_erreurs_en_clair(params, valeurs, attendu):
    compo = creation.composer(params, champs(ligne=["m0"], **valeurs))
    assert any(attendu in x for x in compo.erreurs), compo.erreurs


def test_exemples_a_l_identique(params):
    """Un exemple chargé dans le formulaire puis relu redonne les mêmes machines et les mêmes zones."""
    for fichier in sorted(EXEMPLES.glob("*.yml")):
        if fichier.stem.startswith("pve-") or fichier.stem.endswith("-modif") or fichier.stem == "essai-proxmox":
            continue
        donnees = creation.lire_exemple(params, fichier.stem)
        lignes = creation.lignes_de(donnees)
        valeurs = {"exemple": fichier.stem, "zone": list(donnees["zones"]), "ligne": [l.cle for l in lignes]}
        valeurs.update({f"vlan_{z}": str(v["vlan"]) for z, v in donnees["zones"].items()})
        for l in lignes:
            valeurs.update({f"{l.cle}_{c}": getattr(l, c) for c in ("modele", "nom", "zone", "ip", "memoire", "processeurs", "ancien")})
            valeurs[f"{l.cle}_f"] = sorted(l.fonctions)
        compo = creation.composer(params, champs(**valeurs))
        assert not compo.erreurs, (fichier.stem, compo.erreurs)
        assert compo.donnees["machines"] == donnees["machines"] and compo.donnees["zones"] == donnees["zones"], fichier.stem


def test_exemple_enregistre_avec_ses_utilisateurs(params):
    donnees = creation.lire_exemple(params, "essai-web")
    lignes = creation.lignes_de(donnees)
    valeurs = {"exemple": "essai-web", "nom": "ma-glpi", "zone": list(donnees["zones"]), "vlan_dmz": "20", "ligne": [l.cle for l in lignes]}
    for l in lignes:
        valeurs.update({f"{l.cle}_{c}": getattr(l, c) for c in ("modele", "nom", "zone", "ip", "ancien")})
        valeurs[f"{l.cle}_f"] = sorted(l.fonctions)
    compo = creation.composer(params, champs(**valeurs))
    fichier = creation.enregistrer(params, compo, "essai-web")
    assert (fichier.parent / "utilisateurs-essai.csv").is_file()
    from forgewright.topologie import charger
    topo, erreurs = charger(fichier)
    assert not erreurs and topo.lab == "ma-glpi" and topo.utilisateurs


def test_vm_seule_en_nat_et_en_bridge(params):
    from forgewright import virtualbox_lab as vl

    for reseau, vmware, vbox in (("nat", "nat", "nat"), ("pont", "bridged", "bridged")):
        compo = creation.composer(params, champs(onglet="vm", v_modele="debian13", v_zone=reseau))
        assert not compo.erreurs and not compo.plan.pare_feu and [vm.nom for vm in compo.plan.vms] == ["SRV-LNX01"]
        vm = compo.plan.vms[0]
        assert vm.cartes[0].adresse == "dhcp" and not vm.passerelle
        assert lab.reglages_vm(vm, {}, "x")["ethernet0.connectionType"] == vmware
        options = vl.options_vm(vm, "x", "Realtek")
        assert options[options.index("--nic1") + 1] == vbox and ("Realtek" in options) == (reseau == "pont")
    assert vl.nom_vm("srv-lnx01", "SRV-LNX01") == "SRV-LNX01" and vl.nom_vm("tp", "SRV-LNX01") == "tp-SRV-LNX01"


def test_carte_du_bridge():
    from forgewright import virtualbox_lab as vl

    class Faux:
        texte = ("Name:            Wi-Fi\nIPAddress:       0.0.0.0\nStatus:          Down\n\n"
                 "Name:            Realtek PCIe\nIPAddress:       192.168.250.20\nStatus:          Up\n")

        def vbox(self, *_):
            return self.texte
    faux = Faux()
    assert vl.interface_pont(faux) == "Realtek PCIe"
    faux.texte = "Name:            Wi-Fi\nIPAddress:       0.0.0.0\nStatus:          Down\n"
    with pytest.raises(lab.ErreurLab, match="Bridge impossible"):
        vl.interface_pont(faux)


def test_sans_pare_feu_dans_le_fichier():
    donnees = {"lab": "x", "site": {"id": 1, "domaine": "x.internal", "netbios": "X"}, "pare-feu": {"type": "aucun"},
               "machines": [{"nom": "A", "modele": "debian13", "zone": "nat", "ip": "dhcp"}]}
    topo, erreurs = charger_donnees(donnees, EXEMPLES)
    assert not erreurs and [vm.nom for vm in plans.planifier(topo).vms] == ["A"]
    donnees["machines"][0].update(zone="serveurs", ip=4)
    assert charger_donnees(donnees, EXEMPLES)[1]
    del donnees["pare-feu"]
    assert any("au moins une zone" in x for x in charger_donnees(donnees, EXEMPLES)[1])
