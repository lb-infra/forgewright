import subprocess
from pathlib import Path

import pytest

from forgewright import vmware
from forgewright.vmware import ErreurVMware, VMware


class FauxVmrun:
    def __init__(self, reponses):
        self.reponses = reponses
        self.appels = []

    def __call__(self, commande, **kwargs):
        self.appels.append(commande[3:])
        code, sortie = self.reponses.get(commande[3], (0, ""))
        kwargs["stdout"].write(sortie)
        return subprocess.CompletedProcess(commande, code)


@pytest.fixture
def pilote(monkeypatch):
    def installer(reponses):
        faux = FauxVmrun(reponses)
        monkeypatch.setattr(vmware.subprocess, "run", faux)
        return VMware(Path("vmrun.exe")), faux
    return installer


def test_liste_des_vm_en_marche(pilote):
    v, _ = pilote({"list": (0, "Total running VMs: 1\nC:\\ForgeWright\\labs\\a\\a.vmx\n")})
    assert v.en_marche() == [Path("C:\\ForgeWright\\labs\\a\\a.vmx")]


def test_instantane_cree_seulement_s_il_manque(pilote):
    v, faux = pilote({"listSnapshots": (0, "Total snapshots: 0\n")})
    v.assurer_instantane_base(Path("m.vmx"))
    assert ["snapshot", "m.vmx", "forgewright-base"] in faux.appels
    v, faux = pilote({"listSnapshots": (0, "Total snapshots: 1\nforgewright-base\n")})
    v.assurer_instantane_base(Path("m.vmx"))
    assert not any(a[0] == "snapshot" for a in faux.appels)


def test_clone_lie_depuis_l_instantane(pilote, tmp_path):
    v, faux = pilote({})
    v.cloner(Path("m.vmx"), tmp_path / "c" / "c.vmx", "c")
    assert faux.appels[0] == ["clone", "m.vmx", str(tmp_path / "c" / "c.vmx"), "linked",
                              "-snapshot=forgewright-base", "-cloneName=c"]


def test_erreur_vmrun(pilote):
    v, _ = pilote({"start": (255, "Error: The file is already in use")})
    with pytest.raises(ErreurVMware, match="already in use"):
        v.demarrer(Path("a.vmx"))


def test_adresse_ip(pilote, monkeypatch):
    v, _ = pilote({"getGuestIPAddress": (0, "192.168.50.130\n")})
    assert v.adresse_ip(Path("a.vmx")) == "192.168.50.130"


BAUX = """lease 192.168.12.159 {
	starts 6 2026/12/05 22:04:20;
	hardware ethernet 00:0c:29:91:c0:55;
}
lease 192.168.12.163 {
	starts 6 2026/12/05 22:33:13;
	hardware ethernet 00:0c:29:c4:f9:ae;
}
lease 192.168.12.170 {
	starts 6 2026/12/05 23:10:00;
	hardware ethernet 00:0c:29:c4:f9:ae;
}
"""


def test_ip_par_bail_prend_le_plus_recent(tmp_path):
    fichier = tmp_path / "vmnetdhcp.leases"
    fichier.write_text(BAUX)
    assert vmware.ip_par_bail("00:0c:29:c4:f9:ae", [fichier]) == "192.168.12.170"
    assert vmware.ip_par_bail("00:0c:29:00:00:00", [fichier]) is None


def test_mac_lue_dans_le_vmx(tmp_path):
    vmx = tmp_path / "a.vmx"
    vmx.write_text('ethernet0.present = "TRUE"\nethernet0.generatedAddress = "00:0C:29:C4:F9:AE"\n')
    assert vmware.mac_de_la_vm(vmx) == "00:0c:29:c4:f9:ae"


def test_ip_par_dhcp_si_outils_muets(pilote, tmp_path, monkeypatch):
    v, _ = pilote({"getGuestIPAddress": (255, "Error: The VMware Tools are not running")})
    vmx = tmp_path / "a.vmx"
    vmx.write_text('ethernet0.generatedAddress = "00:0c:29:c4:f9:ae"\n')
    baux = tmp_path / "baux"
    baux.write_text(BAUX)
    monkeypatch.setattr(vmware, "fichiers_baux_dhcp", lambda: [baux])
    assert v.adresse_ip(vmx) == "192.168.12.170"


def test_suppression_de_secours_limitee_aux_labs(pilote, tmp_path):
    v, _ = pilote({"deleteVM": (255, "Error: Insufficient permissions"), "list": (0, "Total running VMs: 0\n")})
    labs = tmp_path / "labs"
    vmx = labs / "_essais" / "c" / "c.vmx"
    vmx.parent.mkdir(parents=True)
    vmx.write_text("x")
    with pytest.raises(ErreurVMware):
        v.supprimer(vmx)
    v.supprimer(vmx, racine_autorisee=labs)
    assert not vmx.parent.exists()


def test_guestinfo_ajoute_au_vmx(tmp_path):
    vmx = tmp_path / "a.vmx"
    vmx.write_text('displayname = "a"\nguestinfo.forgewright.mdp = "ancien"\n')
    VMware.definir_guestinfo(vmx, {"forgewright.mdp": "Nouveau1!"})
    texte = vmx.read_text()
    assert 'guestinfo.forgewright.mdp = "Nouveau1!"' in texte and "ancien" not in texte


def test_nettoyer_essais(pilote, tmp_path, monkeypatch):
    from forgewright import sante
    from forgewright.config import Parametres

    monkeypatch.setenv("FORGEWRIGHT_RACINE", str(tmp_path / "ForgeWright"))
    params = Parametres.charger()
    for nom in ("essai-a", "essai-b"):
        dossier = params.labs / "_essais" / nom
        dossier.mkdir(parents=True)
        (dossier / f"{nom}.vmx").write_text("x")
        (dossier / f"{nom}.vmxf").write_text("x")
    (params.labs / "_essais" / "vide").mkdir()
    v, faux = pilote({"deleteVM": (255, "Error: Insufficient permissions"), "list": (0, "Total running VMs: 0\n")})

    class Journal:
        def info(self, *a): pass
    assert sante.nettoyer_essais(params, Journal(), afficher=lambda _: None, vmware=v) == 2
    assert not (params.labs / "_essais").exists()
