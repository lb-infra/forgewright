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


class FauxPx:
    def __init__(self):
        self.ecrits, self.commandes = {}, []


def test_executant_proxmox_petit_fichier_par_agent_gros_par_le_pc(tmp_path, monkeypatch):
    import hashlib

    from vforge import constructeur
    from vforge import proxmox as pxm

    petit, gros = tmp_path / "petit.env", tmp_path / "glpi.tgz"
    petit.write_bytes(b"MDP=x\n")
    gros.write_bytes(b"0" * (pl.TAILLE_PAR_AGENT + 1))
    ecrits, commandes = {}, []
    monkeypatch.setattr(pxm, "ecrire_fichier", lambda px, n, v, chemin, contenu: ecrits.__setitem__(chemin, contenu))

    def executer(px, n, v, commande, delai=600):
        commandes.append(commande)
        if commande[0] == "sha256sum":
            return 0, hashlib.sha256(gros.read_bytes()).hexdigest() + "  /tmp/glpi.tgz\n", ""
        return 0, "", ""

    monkeypatch.setattr(pxm, "executer", executer)

    class Serveur:
        server_port = 8100
        arrete = False

        def shutdown(self):
            Serveur.arrete = True

    servis = {}
    monkeypatch.setattr(constructeur, "demarrer_serveur", lambda ip, fichiers: servis.update(fichiers) or Serveur())
    ex = pl.ExecutantProxmox(None, "n", 10901, "SRV-GLPI", tmp_path / "j", "192.168.12.1", afficher=lambda _: None)
    ex.deposer(petit, "/tmp/role-glpi.env")
    assert ecrits == {"/tmp/role-glpi.env": b"MDP=x\n"} and not commandes      # petit : par l'agent
    ex.deposer(gros, "/tmp/glpi.tgz")
    assert servis["/fichier"] == gros.read_bytes() and Serveur.arrete            # gros : servi puis arrêté
    assert "http://192.168.12.1:8100/fichier" in commandes[0][2] and commandes[1][0] == "sha256sum"


def test_lab_de_services_proxmox_valide():
    topo, erreurs = charger(Path(__file__).parent.parent / "exemples" / "pve-web.yml")
    assert not erreurs
    plan = plans.planifier(topo, set(pl.MODELES))
    assert plan.proxy and plan.bdd and any("glpi" in vm.services for vm in plan.vms)
