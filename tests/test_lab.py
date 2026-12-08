import logging
from pathlib import Path

import pytest

from vforge import lab, plan
from vforge.coffre import Coffre
from vforge.config import Parametres
from vforge.modeles import CATALOGUE
from vforge.topologie import charger

EXEMPLE = Path(__file__).parent.parent / "exemples" / "tp-ad-glpi.yml"


class FausseVMware:
    """Simule vmrun : un clone est un dossier avec un .vmx, « prêt » dès le démarrage."""
    def __init__(self):
        self.demarrees, self.supprimees = [], []

    def assurer_instantane_base(self, vmx):
        pass

    def cloner(self, modele_vmx, clone_vmx, nom):
        clone_vmx.parent.mkdir(parents=True, exist_ok=True)
        clone_vmx.write_text('ethernet0.connectionType = "nat"\nmemsize = "4096"\n', encoding="utf-8")

    @staticmethod
    def definir_guestinfo(vmx, valeurs):
        from vforge.vmware import VMware
        VMware.definir_guestinfo(vmx, valeurs)

    def demarrer(self, vmx):
        self.demarrees.append(vmx)

    def lire_variable_invite(self, vmx, nom):
        return "pret" if vmx in self.demarrees else ""

    def en_marche(self):
        return list(self.demarrees)

    def supprimer(self, vmx, racine_autorisee=None):
        self.supprimees.append(vmx)

    def executer_invite(self, *a, **k):
        return True

    def copier_vers_invite(self, *a):
        pass

    def copier_depuis_invite(self, *a):
        return False


@pytest.fixture(autouse=True)
def archive_glpi(tmp_path, monkeypatch):
    archive = tmp_path / "glpi-11.0.10.tgz"
    archive.write_bytes(b"archive")
    monkeypatch.setattr(lab, "_paquet", lambda params, nom, afficher=print: archive)
    return archive


@pytest.fixture
def params(tmp_path, monkeypatch):
    monkeypatch.setenv("VFORGE_RACINE", str(tmp_path / "VForge"))
    p = Parametres.charger()
    p.initialiser()
    Coffre(p.coffre).creer("maitre-de-test-1")
    for nom in ("debian13", "winserver2025-core", "win11", "opnsense"):  # modèles « construits »
        dossier = p.modeles / nom / "20261207-1200"
        dossier.mkdir(parents=True)
        (dossier / f"{nom}.vmx").write_text("", encoding="utf-8")
        (dossier / "modele.json").write_text("{}", encoding="utf-8")
    return p


def test_identifiant_de_segment_stable_et_au_format_vmware():
    a = lab.identifiant_segment("vforge-tp-ad-glpi-dmz")
    assert a == lab.identifiant_segment("vforge-tp-ad-glpi-dmz") != lab.identifiant_segment("vforge-tp-ad-glpi-clients")
    assert a.startswith("52 ") and len(a.replace(" ", "").replace("-", "")) == 32 and a[23] == "-"


def test_deployer_puis_redeployer_puis_detruire(params, monkeypatch):
    monkeypatch.setattr(lab.time, "sleep", lambda _: None)
    topo, _ = charger(EXEMPLE)
    p = plan.planifier(topo)
    vmware = FausseVMware()
    sortie = []
    etat = lab.deployer(params, logging.getLogger("t"), p, EXEMPLE, "maitre-de-test-1", examen=True,
                        vmware=vmware, afficher=sortie.append)
    assert set(etat["machines"]) == {"FW-01", "SRV-DC01", "SRV-GLPI", "SRV-RP", "CLI-W11-01"}
    assert all(m["pret"] for m in etat["machines"].values())

    # Pare-feu : WAN sur le NAT puis une carte par zone, MAC fixes transmises avec la zone et l'adresse.
    fw = Path(etat["machines"]["FW-01"]["vmx"]).read_text(encoding="utf-8")
    assert 'ethernet0.connectionType = "nat"' in fw and 'ethernet4.connectionType = "pvn"' in fw
    assert 'ethernet4.virtualDev = "vmxnet3"' in fw and "generatedAddress" not in fw
    mac_dmz = lab.adresse_mac("tp-ad-glpi", "FW-01", 3)
    assert f'ethernet3.address = "{mac_dmz}"' in fw and f"{mac_dmz}=dmz=10.1.30.254/24" in fw
    assert 'guestinfo.vforge.lan = "admin"' in fw and 'guestinfo.vforge.domaine = "vertex.internal"' in fw

    vmx = Path(etat["machines"]["SRV-RP"]["vmx"]).read_text(encoding="utf-8")
    assert 'ethernet0.connectionType = "pvn"' in vmx and 'connectionType = "nat"' not in vmx
    assert f'ethernet0.pvnID = "{lab.identifiant_segment("vforge-tp-ad-glpi-dmz")}"' in vmx
    assert 'memsize = "1024"' in vmx and 'guestinfo.vforge.ip = "10.1.30.10/24"' in vmx
    assert 'guestinfo.vforge.dns = "10.1.10.1"' in vmx
    client = Path(etat["machines"]["CLI-W11-01"]["vmx"]).read_text(encoding="utf-8")
    assert 'guestinfo.vforge.ip = "dhcp"' in client and "vforge.passerelle" not in client

    # Mode examen : mot de passe simple, le même pour tout le lab, gardé dans le coffre.
    mdp = Coffre(params.coffre).lire("maitre-de-test-1", lab.secret_admin("tp-ad-glpi"))
    assert mdp.startswith("Lab") and f'guestinfo.vforge.mdp = "{mdp}"' in vmx

    # Deuxième déploiement : rien n'est recréé.
    vmware2 = FausseVMware()
    lab.deployer(params, logging.getLogger("t"), p, EXEMPLE, "maitre-de-test-1", examen=True,
                 vmware=vmware2, afficher=lambda _: None)
    assert vmware2.demarrees == []

    assert lab.detruire(params, logging.getLogger("t"), "tp-ad-glpi", "maitre-de-test-1",
                        vmware=vmware, afficher=lambda _: None) == 5
    assert not lab.dossier_lab(params, "tp-ad-glpi").exists()
    assert lab.secret_admin("tp-ad-glpi") not in Coffre(params.coffre).ouvrir("maitre-de-test-1")


def test_modele_manquant_explique(params):
    topo, _ = charger(EXEMPLE)
    p = plan.planifier(topo)
    for vm in p.vms:
        if vm.nom == "SRV-DC01":
            vm.modele = "winserver2025-gui"  # pas construit dans ce test
    with pytest.raises(lab.ErreurLab, match="vforge modele preparer winserver2025-gui"):
        lab.deployer(params, logging.getLogger("t"), p, EXEMPLE, "maitre-de-test-1", examen=False,
                     vmware=FausseVMware(), afficher=lambda _: None)


def test_politique_base():
    assert lab.flux_autorise("base", "admin", "dmz")
    assert lab.flux_autorise("base", "clients", "serveurs")
    assert not lab.flux_autorise("base", "dmz", "serveurs")
    assert not lab.flux_autorise("base", "serveurs", "clients")


def test_roles_dans_le_bon_ordre(params, monkeypatch, tmp_path):
    from vforge import roles
    monkeypatch.setattr(roles.time, "sleep", lambda _: None)
    appels, deposes = [], []

    class VMwareRoles(FausseVMware):
        def executer_invite(self, vmx, utilisateur, mdp, programme, *arguments, delai=60):
            if programme.endswith("powershell.exe") and "-File" in arguments:
                script = arguments[arguments.index("-File") + 1].split(chr(92))[-1]
                appels.append((vmx.parent.name, script, utilisateur))
            if programme == "/bin/sh":
                appels.append((vmx.parent.name, arguments[1].split()[2].split("/")[-1], utilisateur))
            return True

        def copier_vers_invite(self, vmx, u, m, source, cible):
            if source.name == "role-glpi.env":
                deposes.append(source.read_text(encoding="utf-8"))

        def copier_depuis_invite(self, vmx, u, m, source, cible):
            cible.parent.mkdir(parents=True, exist_ok=True)
            cible.write_text("==> fait", encoding="utf-8")
            return True

    monkeypatch.setattr(lab.time, "sleep", lambda _: None)
    topo, _ = charger(EXEMPLE)
    p = plan.planifier(topo)
    etat = lab.deployer(params, logging.getLogger("t"), p, EXEMPLE, "maitre-de-test-1", examen=True,
                        vmware=VMwareRoles(), afficher=lambda _: None)
    scripts = [(machine, script) for machine, script, _ in appels]
    assert scripts == [("SRV-DC01", "role-ad-foret.ps1"), ("SRV-DC01", "role-ad-apres.ps1"),
                       ("SRV-DC01", "role-dhcp.ps1"), ("CLI-W11-01", "role-jonction.ps1"),
                       ("SRV-DC01", "role-dns.ps1"), ("SRV-DC01", "role-compte-service.ps1"),
                       ("SRV-GLPI", "role-glpi.sh")]
    assert appels[-1][2] == "vforge"  # Linux : compte d'automatisation, sudo dans le script
    # Paramètres GLPI transmis par fichier (jamais en ligne de commande), puis supprimés de l'hôte.
    assert "BASEDN=DC=vertex,DC=internal" in deposes[0] and "NOM_WEB=glpi.vertex.internal" in deposes[0]
    assert not (lab.dossier_lab(params, "tp-ad-glpi") / "SRV-GLPI" / "role-glpi.env").exists()
    assert appels[1][2] == "VERTEX" + chr(92) + "Administrateur"  # après la promotion : compte du domaine
    assert etat["machines"]["SRV-DC01"]["roles"] == ["ad-foret", "dhcp", "dns-lab"]
    assert etat["machines"]["SRV-GLPI"]["roles"] == ["glpi"]
    assert etat["machines"]["CLI-W11-01"]["roles"] == ["domaine"]
