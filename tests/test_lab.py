import logging
from pathlib import Path

import pytest

from forgewright import lab, plan
from forgewright.coffre import Coffre
from forgewright.config import Parametres
from forgewright.modeles import CATALOGUE
from forgewright.topologie import charger

EXEMPLE = Path(__file__).parent.parent / "src" / "forgewright" / "exemples" / "tp-ad-glpi.yml"
VERIFIER_PLACE = lab.verifier_place  # gardée avant que la fixture place_suffisante ne la remplace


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
        from forgewright.vmware import VMware
        VMware.definir_guestinfo(vmx, valeurs)

    def demarrer(self, vmx, interface=False):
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
def place_suffisante(monkeypatch):
    """Les tests ne dépendent pas de la place libre du PC qui les lance (voir test_place_verifiee_avant_clonage)."""
    monkeypatch.setattr(lab, "verifier_place", lambda params, nouvelles: None)


@pytest.fixture(autouse=True)
def archive_glpi(tmp_path, monkeypatch):
    archive = tmp_path / "glpi-11.0.10.tgz"
    archive.write_bytes(b"archive")
    monkeypatch.setattr(lab, "_paquet", lambda params, nom, afficher=print: archive)
    return archive


@pytest.fixture
def params(tmp_path, monkeypatch):
    monkeypatch.setenv("FORGEWRIGHT_RACINE", str(tmp_path / "ForgeWright"))
    p = Parametres.charger()
    p.initialiser()
    Coffre(p.coffre).creer("maitre-de-test-1")
    for nom in ("debian13", "winserver2025-core", "win11", "opnsense"):  # modèles « construits »
        dossier = p.modeles / nom / "20261207-1200"
        dossier.mkdir(parents=True)
        (dossier / f"{nom}.vmx").write_text("", encoding="utf-8")
        (dossier / "modele.json").write_text('{"identifiants": "forgewright"}', encoding="utf-8")
    return p


def test_identifiant_de_segment_stable_et_au_format_vmware():
    a = lab.identifiant_segment("forgewright-tp-ad-glpi-dmz")
    assert a == lab.identifiant_segment("forgewright-tp-ad-glpi-dmz") != lab.identifiant_segment("forgewright-tp-ad-glpi-clients")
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
    assert 'guestinfo.forgewright.lan = "admin"' in fw and 'guestinfo.forgewright.domaine = "vertex.internal"' in fw

    vmx = Path(etat["machines"]["SRV-RP"]["vmx"]).read_text(encoding="utf-8")
    assert 'ethernet0.connectionType = "pvn"' in vmx and 'connectionType = "nat"' not in vmx
    assert f'ethernet0.pvnID = "{lab.identifiant_segment("forgewright-tp-ad-glpi-dmz")}"' in vmx
    assert 'memsize = "1024"' in vmx and 'guestinfo.forgewright.ip = "10.1.30.10/24"' in vmx
    assert 'guestinfo.forgewright.dns = "10.1.30.254"' in vmx  # DMZ : résolveur du pare-feu
    client = Path(etat["machines"]["CLI-W11-01"]["vmx"]).read_text(encoding="utf-8")
    assert 'guestinfo.forgewright.ip = "dhcp"' in client and "forgewright.passerelle" not in client

    # Mode examen : mot de passe simple, le même pour tout le lab, gardé dans le coffre.
    mdp = Coffre(params.coffre).lire("maitre-de-test-1", lab.secret_admin("tp-ad-glpi"))
    assert mdp.startswith("Lab") and f'guestinfo.forgewright.mdp = "{mdp}"' in vmx

    # Deuxième déploiement, machines allumées : rien n'est recréé ni redémarré.
    vmware2 = FausseVMware()
    vmware2.demarrees = list(vmware.demarrees)
    lab.deployer(params, logging.getLogger("t"), p, EXEMPLE, "maitre-de-test-1", examen=True,
                 vmware=vmware2, afficher=lambda _: None)
    assert vmware2.demarrees == vmware.demarrees

    # Troisième déploiement après un redémarrage du PC (machines suspendues) : elles sont rallumées.
    vmware3 = FausseVMware()
    sortie3 = []
    lab.deployer(params, logging.getLogger("t"), p, EXEMPLE, "maitre-de-test-1", examen=True,
                 vmware=vmware3, afficher=sortie3.append)
    assert len(vmware3.demarrees) == 5 and any("rallumée" in l for l in sortie3)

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
    with pytest.raises(lab.ErreurLab, match="forgewright modele preparer winserver2025-gui"):
        lab.deployer(params, logging.getLogger("t"), p, EXEMPLE, "maitre-de-test-1", examen=False,
                     vmware=FausseVMware(), afficher=lambda _: None)


def test_politique_base():
    assert lab.flux_autorise("base", "admin", "dmz")
    assert lab.flux_autorise("base", "clients", "serveurs")
    assert not lab.flux_autorise("base", "dmz", "serveurs")
    assert not lab.flux_autorise("base", "serveurs", "clients")


def test_roles_dans_le_bon_ordre(params, monkeypatch, tmp_path):
    from forgewright import roles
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
            if source.name in ("role-glpi.env", "role-reverse-proxy.env", "forgewright-web.crt"):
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
                       ("SRV-DC01", "role-dns.ps1"), ("SRV-DC01", "role-ldaps.ps1"),
                       ("SRV-DC01", "role-compte-service.ps1"),
                       ("SRV-GLPI", "role-glpi.sh"), ("SRV-RP", "role-reverse-proxy.sh")]
    assert appels[-1][2] == "forgewright"  # Linux : compte d'automatisation, sudo dans le script
    # Paramètres GLPI transmis par fichier (jamais en ligne de commande), puis supprimés de l'hôte.
    assert "BASEDN=DC=vertex,DC=internal" in deposes[0] and "NOM_WEB=glpi.vertex.internal" in deposes[0]
    assert "URL_PUBLIQUE=https://glpi.vertex.internal" in deposes[0]
    assert not (lab.dossier_lab(params, "tp-ad-glpi") / "SRV-GLPI" / "role-glpi.env").exists()
    # Reverse proxy : certificat émis par l'AC du lab, clé privée jamais laissée sur l'hôte.
    assert "BEGIN CERTIFICATE" in deposes[1] and "glpi.vertex.internal|10." in deposes[2]
    assert not list((lab.dossier_lab(params, "tp-ad-glpi") / "SRV-RP").glob("*.key"))
    assert lab.fichier_ac(params, "tp-ad-glpi").read_text().startswith("-----BEGIN CERTIFICATE")
    assert etat["machines"]["SRV-RP"]["roles"] == ["reverse-proxy"]
    assert appels[1][2] == "VERTEX" + chr(92) + "Administrateur"  # après la promotion : compte du domaine
    assert etat["machines"]["SRV-DC01"]["roles"] == ["ad-foret", "dhcp", "dns-lab", "ldaps"]
    # LDAPS : le .pfx (clé privée) ne reste pas sur l'hôte ; GLPI vise le contrôleur par son nom complet.
    assert not (lab.dossier_lab(params, "tp-ad-glpi") / "SRV-DC01" / "ldaps.pfx").exists()
    assert "DC=srv-dc01.vertex.internal" in deposes[0]
    assert etat["machines"]["SRV-GLPI"]["roles"] == ["glpi"]
    assert etat["machines"]["CLI-W11-01"]["roles"] == ["domaine"]



def test_acces_donne_adresse_wan_et_noms(params, tmp_path):
    topo, _ = charger(EXEMPLE)
    p = plan.planifier(topo)
    vmx = tmp_path / "FW-01.vmx"
    vmx.write_text("")
    lab.ecrire_etat(params, {"lab": p.lab, "machines": {"FW-01": {"vmx": str(vmx), "modele": "opnsense"}}})

    class VM(FausseVMware):
        def en_marche(self):
            return [vmx]

        def lire_variable_invite(self, v, nom):
            return "192.168.80.130" if nom == "ip" else ""

    infos = lab.acces(params, p, vmware=VM())
    assert infos["adresse"] == "192.168.80.130"
    assert infos["noms"] == ["glpi.vertex.internal"]
    assert infos["sujet"] == "AC ForgeWright tp-ad-glpi"


def test_attente_arretee_par_une_erreur_signalee(tmp_path):
    vmx = tmp_path / "FW-01.vmx"

    class VM(FausseVMware):
        def lire_variable_invite(self, v, nom):
            return "erreur KeyError: '00:50:56:00:00:09'" if nom == "forgewright.etat" else ""

    etat = {"lab": "essai", "machines": {"FW-01": {"vmx": str(vmx)}}}
    with pytest.raises(lab.ErreurLab, match="FW-01 signale une erreur.*KeyError.*lab diagnostic essai FW-01"):
        lab.attendre_prets(VM(), etat, ["FW-01"], afficher=lambda _: None)


def test_guestinfo_encode_le_caractere_d_echappement_vmware(tmp_path):
    from forgewright.vmware import VMware
    vmx = tmp_path / "FW-01.vmx"
    vmx.write_text('displayName = "FW-01"\n', encoding="utf-8")
    VMware.definir_guestinfo(vmx, {"forgewright.publication": "10.5.20.10|10.5.10.10:80"})
    # « |10 » non encodé serait lu par VMware comme le caractère de contrôle 0x10.
    assert 'guestinfo.forgewright.publication = "10.5.20.10|7C10.5.10.10:80"' in vmx.read_text(encoding="utf-8")


def test_base_glpi_sur_serveur_dedie(params, archive_glpi):
    """essai-web : MariaDB avant GLPI, compte de base limité à l'adresse de GLPI, mot de passe hors de l'hôte."""
    from forgewright import pki, roles
    topo, _ = charger(Path(__file__).parent.parent / "src" / "forgewright" / "exemples" / "essai-web.yml")
    p = plan.planifier(topo)
    assert p.bdd == ("SRV-BDD", "10.5.10.11")
    vmx = {vm.nom: params.racine / f"{vm.nom}.vmx" for vm in p.vms}
    etat = {"lab": p.lab, "machines": {vm.nom: {"vmx": str(vmx[vm.nom]), "modele": vm.modele} for vm in p.vms}}
    ordre, deposes = [], {}

    class VM(FausseVMware):
        def copier_vers_invite(self, v, u, m, source, cible):
            if source.name.endswith(".env"):
                deposes[source.name] = source.read_text(encoding="utf-8")
            if "role-" in cible and (cible.endswith(".sh") or cible.endswith(".ps1")):
                ordre.append(cible.rsplit("role-", 1)[1])

    secrets = {}
    roles.appliquer(p, etat, "Lab1234!", params.racine / "labs" / p.lab, logging.getLogger("t"), vmware=VM(),
                    afficher=lambda _: None, secret=lambda n: secrets.setdefault(n, f"S3cret#{n}"),
                    paquet=lambda n: archive_glpi, ac=lambda: pki.creer_ac(p.lab, p.domaine))
    assert ordre.index("mariadb.sh") < ordre.index("glpi.sh")
    assert ordre.count("jonction-linux.sh") == 2 and ordre.index("annuaire.ps1") < ordre.index("glpi.sh")
    assert "MDP='Lab1234!'" in deposes["role-jonction-linux.env"]
    assert "glpi|10.5.10.10|S3cret#bdd-glpi" in deposes["role-mariadb.env"]
    assert "BDD_HOTE=10.5.10.11" in deposes["role-glpi.env"]
    assert not list((params.racine / "labs" / p.lab).rglob("*.env"))


def test_instantane_puis_restauration(params, tmp_path, monkeypatch):
    """Instantané : nom contrôlé, espace disque vérifié, état des rôles sauvegardé puis restauré."""
    import shutil as sh
    vmx = tmp_path / "SRV-DC01.vmx"
    vmx.write_text('memsize = "2048"\n', encoding="utf-8")
    lab.ecrire_etat(params, {"lab": "essai", "machines": {"SRV-DC01": {"vmx": str(vmx), "roles": ["ad-foret"]}}})
    actions = []

    class VM(FausseVMware):
        def en_marche(self):
            return [vmx]

        def prendre_instantane(self, v, nom):
            actions.append(("prendre", nom))

        def restaurer_instantane(self, v, nom):
            actions.append(("restaurer", nom))

        def demarrer(self, v, interface=False):
            actions.append(("demarrer", v.name))

    with pytest.raises(lab.ErreurLab, match="invalide"):
        lab.instantane(params, "essai", "Avant Examen", vmware=VM(), afficher=lambda _: None)
    # Pas assez de place : refus avant toute action.
    monkeypatch.setattr(sh, "disk_usage", lambda p: type("U", (), {"free": 1024**3})())
    with pytest.raises(lab.ErreurLab, match="Espace disque insuffisant : 4.0 Go"):
        lab.instantane(params, "essai", "initial", vmware=VM(), afficher=lambda _: None)
    assert actions == []
    monkeypatch.setattr(sh, "disk_usage", lambda p: type("U", (), {"free": 100 * 1024**3})())
    lab.instantane(params, "essai", "initial", vmware=VM(), afficher=lambda _: None)
    # Après l'instantané, un rôle est ajouté (ex. pendant un exercice) puis le lab est restauré.
    etat = lab.lire_etat(params, "essai")
    etat["machines"]["SRV-DC01"]["roles"].append("dhcp")
    lab.ecrire_etat(params, etat)
    lab.restaurer(params, "essai", "initial", vmware=VM(), afficher=lambda _: None)
    assert actions == [("prendre", "forgewright-initial"), ("restaurer", "forgewright-initial"), ("demarrer", "SRV-DC01.vmx")]
    assert lab.lire_etat(params, "essai")["machines"]["SRV-DC01"]["roles"] == ["ad-foret"]
    with pytest.raises(lab.ErreurLab, match="existe déjà"):
        lab.instantane(params, "essai", "initial", vmware=VM(), afficher=lambda _: None)
    # Machine ajoutée après l'instantané (ex. SRV-RP par lab appliquer) : ni restaurée ni nettoyée.
    etat = lab.lire_etat(params, "essai")
    etat["machines"]["SRV-RP"] = {"vmx": str(tmp_path / "SRV-RP.vmx"), "roles": []}
    lab.ecrire_etat(params, etat)
    actions.clear()
    lab.restaurer(params, "essai", "initial", vmware=VM(), afficher=lambda _: None)
    supprimes = []
    VM.supprimer_instantane = lambda self, v, nom: supprimes.append(v.name)
    VM.instantanes = lambda self, v: ["forgewright-initial"]
    lab.supprimer_instantane(params, "essai", "initial", vmware=VM(), afficher=lambda _: None)
    assert ("demarrer", "SRV-RP.vmx") not in actions and supprimes == ["SRV-DC01.vmx"]
    # Instantané déjà supprimé dans VMware (reprise après un échec) : seul l'état est nettoyé.
    lab.instantane(params, "essai", "reprise", vmware=VM(), afficher=lambda _: None)
    VM.instantanes = lambda self, v: []
    lab.supprimer_instantane(params, "essai", "reprise", vmware=VM(), afficher=lambda _: None)
    assert "reprise" not in lab.lire_etat(params, "essai")["instantanes"]


def test_verification_des_flux_de_service(params, tmp_path):
    """Chaque port de service testé doit passer, le port témoin 3389 doit rester bloqué."""
    topo, _ = charger(Path(__file__).parent.parent / "src" / "forgewright" / "exemples" / "essai-web-modif.yml")
    p = plan.planifier(topo)
    etat = {"lab": p.lab, "machines": {vm.nom: {"vmx": str(tmp_path / f"{vm.nom}.vmx"), "modele": vm.modele}
                                       for vm in p.vms}}
    lab.ecrire_etat(params, etat)
    lab.mot_de_passe_lab(params, "maitre-de-test-1", p.lab, True)
    essais = []

    class VM(FausseVMware):
        def executer_invite(self, vmx, utilisateur, mdp, programme, *arguments, **k):
            if programme == "/bin/bash":
                port = arguments[-1].split("/dev/tcp/")[1].split("'")[0].split("/")[1]
                essais.append(port)
                return port not in ("9389", "22")  # le pare-feu ne laisse passer que les ports ouverts
            return True

        def en_marche(self):
            return []

    resultats = lab.verifier(params, p, "maitre-de-test-1", vmware=VM(), afficher=lambda _: None)
    flux = [r for r in resultats if " port " in r["test"]]
    assert all(r["attendu"] == r["obtenu"] for r in flux)
    assert "3306" in essais and "636" in essais and "49152-65535" not in essais
    assert essais.count("9389") == 1 and essais.count("22") == 1  # un témoin par couple : DC (ADWS), base (SSH)


class VMwareArret(FausseVMware):
    """Ajoute l'arrêt : l'ordre des arrêts est noté, une machine peut ignorer l'arrêt propre."""
    def __init__(self, sourde=()):
        super().__init__()
        self.arrets, self.sourdes = [], set(sourde)

    def arreter(self, vmx, force=False):
        from forgewright.vmware import ErreurVMware
        if vmx.parent.name in self.sourdes and not force:
            raise ErreurVMware("vmrun stop : délai dépassé")
        self.arrets.append((vmx.parent.name, force))
        self.demarrees.remove(vmx)


def _lab_deploye(params, monkeypatch, vmware):
    monkeypatch.setattr(lab.time, "sleep", lambda _: None)
    topo, _ = charger(EXEMPLE)
    p = plan.planifier(topo)
    monkeypatch.setattr("forgewright.roles.appliquer", lambda *a, **k: None)
    etat = lab.deployer(params, logging.getLogger("t"), p, EXEMPLE, "maitre-de-test-1", examen=True,
                        vmware=vmware, afficher=lambda _: None)
    etat["machines"]["SRV-DC01"]["roles"] = ["ad-foret", "dns", "dhcp"]
    lab.ecrire_etat(params, etat)
    return etat


def test_clones_sans_fichier_memoire(params, monkeypatch):
    etat = _lab_deploye(params, monkeypatch, FausseVMware())
    for machine in etat["machines"].values():
        texte = Path(machine["vmx"]).read_text(encoding="utf-8")
        assert 'mainMem.useNamedFile = "FALSE"' in texte and "guestinfo.forgewright.mdp" in texte


def test_arret_propre_dans_l_ordre_puis_redemarrage_inverse(params, monkeypatch):
    vmware = VMwareArret(sourde={"SRV-GLPI"})
    etat = _lab_deploye(params, monkeypatch, vmware)
    # Une machine d'avant le réglage (sans mainMem.useNamedFile) et une machine suspendue (.vmss).
    ancienne = Path(etat["machines"]["SRV-RP"]["vmx"])
    ancienne.write_text(ancienne.read_text(encoding="utf-8").replace('mainMem.useNamedFile = "FALSE"\n', ""),
                        encoding="utf-8")
    vmware.demarrees.remove(ancienne)
    (ancienne.parent / "SRV-RP.vmss").write_bytes(b"suspension")
    sortie = []
    assert lab.arreter(params, "tp-ad-glpi", vmware=vmware, afficher=sortie.append) == 5
    ordre = [nom for nom, _ in vmware.arrets]
    assert ordre[0] == "CLI-W11-01" and ordre[-2:] == ["SRV-DC01", "FW-01"]
    assert ("SRV-GLPI", True) in vmware.arrets and any("arrêt forcé" in l for l in sortie)
    assert any("SRV-RP : suspendue" in l for l in sortie)
    assert 'mainMem.useNamedFile = "FALSE"' in ancienne.read_text(encoding="utf-8")
    assert not vmware.demarrees
    for machine in etat["machines"].values():  # mot de passe du premier démarrage retiré des .vmx
        assert "guestinfo.forgewright.mdp" not in Path(machine["vmx"]).read_text(encoding="utf-8")

    vmware.demarrees.clear()
    (ancienne.parent / "SRV-RP.vmss").unlink()
    assert lab.demarrer(params, "tp-ad-glpi", vmware=vmware, afficher=lambda _: None) == 5
    noms = [v.parent.name for v in vmware.demarrees]
    assert noms[0] == "FW-01" and noms[1] == "SRV-DC01" and noms[-1] == "CLI-W11-01"
    assert lab.demarrer(params, "tp-ad-glpi", vmware=vmware, afficher=lambda _: None) == 0


def test_arret_d_un_lab_proxmox_renvoie_vers_la_bonne_commande(params):
    lab.ecrire_etat(params, {"lab": "pve-x", "machines": {"A": {"vmid": 1}}, "hyperviseur": "proxmox",
                             "hote": "essai-proxmox", "fichier": "pve-x.yml"})
    with pytest.raises(lab.ErreurLab, match="forgewright proxmox arreter essai-proxmox pve-x.yml"):
        lab.arreter(params, "pve-x", vmware=FausseVMware())


def test_place_verifiee_avant_clonage(params, monkeypatch):
    from collections import namedtuple

    Usage = namedtuple("Usage", "total used free")
    monkeypatch.setattr(lab.shutil, "disk_usage", lambda _: Usage(100 * 1024**3, 90 * 1024**3, 10 * 1024**3))
    VERIFIER_PLACE(params, 0)
    VERIFIER_PLACE(params, 1)  # 3 + 5 Go conseillés, 10 libres
    with pytest.raises(lab.ErreurLab, match="forgewright espace"):
        VERIFIER_PLACE(params, 2)  # 6 + 5 Go conseillés
