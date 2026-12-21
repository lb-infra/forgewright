from pathlib import Path

from forgewright import plan
from forgewright.topologie import charger

EXEMPLE = Path(__file__).parent.parent / "src" / "forgewright" / "exemples" / "tp-ad-glpi.yml"


def test_plan_du_lab_de_reference():
    topo, erreurs = charger(EXEMPLE)
    assert not erreurs
    p = plan.planifier(topo, modeles_construits={"debian13", "winserver2025-core", "win11"})
    noms = [vm.nom for vm in p.vms]
    assert noms[0] == "FW-01" and set(noms[1:]) == {"SRV-DC01", "SRV-GLPI", "SRV-RP", "CLI-W11-01"}
    pare_feu = p.vms[0]
    assert pare_feu.cartes[0].reseau == "nat"
    assert {c.adresse for c in pare_feu.cartes[1:]} == {"10.1.10.254/24", "10.1.20.254/24", "10.1.30.254/24", "10.1.99.254/24"}
    dc = next(vm for vm in p.vms if vm.nom == "SRV-DC01")
    assert dc.cartes[0].adresse == "10.1.10.1/24" and dc.passerelle == "10.1.10.254" and dc.dns == "10.1.10.1"
    rp = next(vm for vm in p.vms if vm.nom == "SRV-RP")
    assert rp.cartes[0].reseau == "forgewright-tp-ad-glpi-dmz" and rp.dns == "10.1.30.254"
    client = next(vm for vm in p.vms if vm.nom == "CLI-W11-01")
    assert client.cartes[0].adresse == "dhcp" and client.domaine
    # Profil 16 Go : 8 Go de VM, sous le budget ; seul le pare-feu manque.
    assert p.memoire_totale == 8 * 1024
    assert p.avertissements == ["Modèle opnsense pas encore construit : forgewright modele preparer opnsense"]


def test_plan_signale_la_memoire_excessive():
    topo, _ = charger(EXEMPLE)
    for i in range(3):
        topo.machines.append(topo.machines[3].model_copy(update={"nom": f"CLI-{i}"}))
    p = plan.planifier(topo)
    assert any("Mémoire" in a for a in p.avertissements)


def test_description_lisible():
    topo, _ = charger(EXEMPLE)
    texte = "\n".join(plan.decrire(plan.planifier(topo)))
    assert "+ forgewright-tp-ad-glpi-serveurs" in texte and "passerelle 10.1.10.254, DNS 10.1.10.1" in texte


def test_dmz_utilise_le_resolveur_du_pare_feu():
    from pathlib import Path
    from forgewright.topologie import charger
    topo, _ = charger(Path(__file__).parent.parent / "src" / "forgewright" / "exemples" / "essai-web.yml")
    vms = {vm.nom: vm for vm in plan.planifier(topo).vms}
    assert vms["SRV-RP"].dns == "10.5.20.254"   # la DMZ ne joint pas le contrôleur de domaine
    assert vms["SRV-GLPI"].dns == "10.5.10.1"
