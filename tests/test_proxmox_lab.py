from pathlib import Path

from vforge import plan as plans
from vforge import proxmox_lab as pl
from vforge.lab import guestinfo_vm
from vforge.topologie import charger

EXEMPLE = Path(__file__).parent.parent / "exemples" / "pve-essai.yml"


def _plan():
    topo, erreurs = charger(EXEMPLE)
    assert not erreurs
    return topo, plans.planifier(topo, set(pl.MODELES))


def test_identifiants_hors_plage_des_modeles():
    topo, plan = _plan()
    ids = pl.identifiants(plan, topo.site.id)
    assert ids == {"FW-01": 10801, "SRV-WEB": 10802, "SRV-DMZ": 10803}
    assert not any(9000 <= vmid <= 9999 for vmid in pl.identifiants(plan, 90).values())


def test_une_etiquette_vlan_par_zone_et_wan_sans_etiquette():
    topo, plan = _plan()
    vlans = {zone: cfg.vlan for zone, cfg in topo.zones.items()}
    fw = next(vm for vm in plan.vms if vm.modele == "opnsense")
    cartes = pl.cartes_proxmox(fw, plan.lab, vlans)
    assert cartes["net0"].endswith("bridge=vmbr0")
    assert sorted(c.split("tag=")[1] for n, c in cartes.items() if n != "net0") == ["10", "30", "99"]
    web = next(vm for vm in plan.vms if vm.nom == "SRV-WEB")
    assert pl.cartes_proxmox(web, plan.lab, vlans)["net0"].endswith("bridge=vmbr1,tag=10")


def test_pare_feu_recoit_les_memes_valeurs_que_sous_vmware():
    _, plan = _plan()
    fw = next(vm for vm in plan.vms if vm.modele == "opnsense")
    config = pl.config_pare_feu(fw, "Lab!", plan)
    vmware = guestinfo_vm(fw, "Lab!", plan.lab, plan.domaine, plan.relais, plan)
    assert {f"vforge.{k}": v for k, v in config.items() if k != "generation"} == vmware
    assert config["generation"] == "1"
