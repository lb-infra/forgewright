from pathlib import Path

from forgewright import fiche, lab
from forgewright.plan import planifier
from forgewright.topologie import charger

EXEMPLE = Path(__file__).parent.parent / "src" / "forgewright" / "exemples" / "essai-proxmox.yml"


def test_hote_proxmox_sur_le_nat_avec_virtualisation_imbriquee():
    plan = planifier(charger(EXEMPLE)[0])
    pve = next(v for v in plan.vms if v.nom == "SRV-PVE")
    assert (pve.memoire, pve.processeurs) == (16384, 4)   # de quoi tenir la recette complète (tâche K)
    assert pve.cartes[0].reseau == "nat" and pve.cartes[0].adresse == "dhcp"
    reglages = lab.reglages_vm(pve, {n: "x" for n in plan.segments.values()}, plan.lab)
    assert reglages["vhv.enable"] == "TRUE" and reglages["ethernet0.connectionType"] == "nat"
    autres = [v for v in plan.vms if v.nom != "SRV-PVE"]
    assert all("vhv.enable" not in lab.reglages_vm(v, {n: "x" for n in plan.segments.values()}, plan.lab)
               for v in autres)


def test_zone_nat_reservee_a_proxmox(tmp_path):
    texte = EXEMPLE.read_text(encoding="utf-8").replace("services: [proxmox]", "services: [mariadb]")
    fichier = tmp_path / "t.yml"
    fichier.write_text(texte, encoding="utf-8")
    assert any("réservée à un hôte Proxmox" in e for e in charger(fichier)[1])
    assert charger(EXEMPLE)[1] == []


def test_fiche_proxmox():
    plan = planifier(charger(EXEMPLE)[0])
    f = next(x for x in fiche.fiches(plan) if x.nom == "SRV-PVE")
    assert any("8006" in s for s in f.services)
    assert any(a.identifiant == "admin@pve" for a in f.acces)


def test_un_service_seul_declenche_les_roles():
    import inspect
    source = inspect.getsource(lab.deployer)
    assert "vm.roles or vm.domaine or vm.services" in source


def test_disque_de_stockage_ajoute_une_seule_fois(tmp_path, monkeypatch):
    from forgewright import constructeur, roles

    vmx = tmp_path / "SRV-PVE.vmx"
    vmx.write_text('nvme0:0.present = "TRUE"\n', encoding="utf-8")
    actions = []

    class Fausse:
        def arreter(self, v, force=False):
            actions.append("arret")

        def demarrer(self, v, interface=False):
            actions.append("demarrage")

    monkeypatch.setattr(constructeur, "creer_disque", lambda vm, chemin, taille: actions.append(("disque", taille)))
    assert roles.ajouter_disque_proxmox(Fausse(), vmx, afficher=lambda _: None) is True
    assert actions == ["arret", ("disque", 80 * 1024), "demarrage"]
    assert 'nvme0:1.fileName = "stockage-vm.vmdk"' in vmx.read_text(encoding="utf-8")
    assert roles.ajouter_disque_proxmox(Fausse(), vmx, afficher=lambda _: None) is False
