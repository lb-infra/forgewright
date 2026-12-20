import base64
import json
import xml.etree.ElementTree as ET

import pytest

from forgewright import proxmox as pxm
from forgewright import proxmox_windows as pw
from forgewright.constructeur import DOSSIER_GABARITS
from forgewright.gabarits import rendre

NS = {"u": "urn:schemas-microsoft-com:unattend"}
SERVEUR = {"image_index": "1", "poste_client": "false"}
POSTE = {"image_index": "1", "poste_client": "true"}


def _chemins_pilotes(xml: str) -> list[str]:
    racine = ET.fromstring(xml.encode("utf-8"))
    return [p.text for p in racine.iterfind(".//u:DriverPaths/u:PathAndCredentials/u:Path", NS)]


def test_reponses_proxmox_avec_pilotes_virtio_du_bon_systeme():
    serveur = _chemins_pilotes(pw.fichier_reponses(SERVEUR, "Construction1!"))
    poste = _chemins_pilotes(pw.fichier_reponses(POSTE, "Construction1!"))
    assert len(serveur) == len(pw.LECTEURS) * 3
    assert "E:\\vioscsi\\2k25\\amd64" in serveur and "E:\\NetKVM\\2k25\\amd64" in serveur
    assert "E:\\vioserial\\2k25\\amd64" in serveur   # canal de l'agent invité
    assert all("\\w11\\" in c for c in poste)
    cles = [p.get("{http://schemas.microsoft.com/WMIConfig/2002/State}keyValue")
            for p in ET.fromstring(pw.fichier_reponses(SERVEUR, "x").encode()).iterfind(".//u:PathAndCredentials", NS)]
    assert len(set(cles)) == len(cles)  # chaque chemin a sa propre clé


def test_reponses_vmware_inchangees_sans_pilotes():
    gabarit = (DOSSIER_GABARITS / "windows" / "autounattend.pkrtpl").read_text(encoding="utf-8")
    xml = rendre(gabarit, {"build_password": "x", "image_index": "2", "admin_user": "Administrateur",
                           "poste_client": False, "connexion_auto": True, "pilotes_virtio": ""})
    assert _chemins_pilotes(xml) == [] and "PnpCustomizationsWinPE" not in xml


def test_scripts_powershell_en_utf8_avec_bom():
    # PowerShell 5.1 lit un script sans BOM comme de l'ANSI : les accents seraient altérés.
    for nom in ("forgewright-agent.ps1", "forgewright-ssh.ps1", "preparation.ps1"):
        assert (pw.SCRIPTS / nom).read_bytes().startswith(b"\xef\xbb\xbf"), nom


def test_agent_seul_installe_sans_redemarrage():
    # l'installateur complet échoue en phase specialize (Windows 11, code 1603) : paquet MSI de l'agent seul
    # et Windows Installer refuse aussi le paquet de l'agent en specialize : installé par une tâche planifiée
    # une fois Windows installé (IMAGE_STATE_COMPLETE), tâche effacée ensuite (validé le 15/12 sur Windows 11)
    texte = (pw.SCRIPTS / "forgewright-agent.ps1").read_text(encoding="utf-8-sig")
    assert "qemu-ga-x86_64.msi" in texte and '"/qn", "/norestart"' in texte
    assert "virtio-win-guest-tools.exe" not in texte
    assert texte.index("IMAGE_STATE_COMPLETE") < texte.index("Start-Process msiexec.exe")
    assert "Register-ScheduledTask -TaskName ForgeWrightAgent" in texte
    assert "Unregister-ScheduledTask -TaskName ForgeWrightAgent" in texte


def test_sysprep_attendu_jusqu_a_la_fin():
    # sysprep.exe est graphique : lancé avec « & », il rend la main tout de suite (faux échec constaté sur Proxmox)
    texte = (pw.SCRIPTS / "preparation.ps1").read_text(encoding="utf-8-sig")
    assert "Start-Process -FilePath C:\\Windows\\System32\\Sysprep\\sysprep.exe -Wait" in texte
    assert "& C:\\Windows\\System32\\Sysprep\\sysprep.exe" not in texte


def test_premier_demarrage_proxmox_par_fichier_efface():
    texte = (pw.SCRIPTS / "preparation.ps1").read_text(encoding="utf-8-sig")
    assert "$configuration = \"C:\\ForgeWright\\config.json\"" in texte
    assert "PSObject.Properties.Remove($nom)" in texte           # chaque valeur effacée après lecture
    assert "Remove-Item $configuration" in texte                  # et le fichier à la fin
    assert "Set-Content -Path C:\\ForgeWright\\scellement.etat" in texte
    assert "icacls C:\\ForgeWright /inheritance:r" in texte            # dossier réservé à SYSTEM et aux administrateurs


class FauxProxmox(pxm.Proxmox):
    def __init__(self, reponses):
        super().__init__("10.0.0.1", "t", "ab" * 32)
        self.reponses, self.appels = reponses, []

    def requete(self, methode, chemin, donnees=None):
        self.appels.append((methode, chemin, donnees))
        candidats = [(d, r) for (m, d), r in self.reponses.items() if m == methode and chemin.startswith(d)]
        if not candidats:
            return None
        _, reponse = max(candidats, key=lambda c: len(c[0]))
        return reponse(donnees) if callable(reponse) else reponse


class Hote:
    def __init__(self):
        self.isos = []

    def deposer_iso(self, local, nom, sha256="", afficher=print):
        self.isos.append((nom, sha256))


def test_iso_windows_fait_de_la_place_sans_toucher_aux_autres(tmp_path):
    iso = tmp_path / "26100.1742.240906-0331.ge_release_svc_refresh_SERVER_EVAL_x64FRE_fr-fr.iso"
    iso.write_bytes(b"0" * 1000)
    supprimes = []
    contenu = [{"volid": "local:iso/OPNsense-26.7-dvd-amd64.iso", "size": 5 * 1024**3},
               {"volid": "local:iso/22631.2428_CLIENTENTERPRISEEVAL_fr-fr.iso", "size": 6 * 1024**3}]
    px = FauxProxmox({
        ("GET", "/nodes/pve/storage/local/content"): contenu,
        ("GET", "/nodes/pve/storage/local/status"): {"avail": 512 * 1024**2},
        ("DELETE", "/nodes/pve/storage/local/content/"): lambda d: supprimes.append(px.appels[-1][1]),
    })
    hote = Hote()
    volume = pw.assurer_iso_windows(px, "pve", hote, iso, "c" * 64, afficher=lambda _: None)
    assert volume == f"local:iso/{iso.name}"
    assert supprimes == ["/nodes/pve/storage/local/content/local:iso/22631.2428_CLIENTENTERPRISEEVAL_fr-fr.iso"]
    assert hote.isos == [(iso.name, "c" * 64)]


def test_installateur_opnsense_retire_en_dernier_recours(tmp_path):
    iso = tmp_path / "winserver2025-eval-fr.iso"
    iso.write_bytes(b"0" * 1000)
    supprimes = []
    px = FauxProxmox({
        ("GET", "/nodes/pve/storage/local/content"): [
            {"volid": "local:iso/OPNsense-26.7-dvd-amd64.iso", "size": 2 * 1024**3},
            {"volid": f"local:iso/{pw.ISO_VIRTIO}", "size": 700 * 1024**2}],
        ("GET", "/nodes/pve/storage/local/status"): {"avail": 512 * 1024**2},
        ("DELETE", "/nodes/pve/storage/local/content/"): lambda d: supprimes.append(px.appels[-1][1].rsplit("/", 1)[1]),
    })
    pw.assurer_iso_windows(px, "pve", Hote(), iso, "", afficher=lambda _: None)
    assert supprimes == ["OPNsense-26.7-dvd-amd64.iso"]   # la version fixée de virtio-win reste


def test_iso_windows_deja_present_non_recopie(tmp_path):
    iso = tmp_path / "win.iso"
    iso.write_bytes(b"0" * 10)
    px = FauxProxmox({("GET", "/nodes/pve/storage/local/content"): [{"volid": "local:iso/win.iso", "size": 10}]})
    hote = Hote()
    pw.assurer_iso_windows(px, "pve", hote, iso, "", afficher=lambda _: None)
    assert hote.isos == []


def test_iso_windows_place_insuffisante(tmp_path):
    iso = tmp_path / "win.iso"
    iso.write_bytes(b"0" * 10)
    px = FauxProxmox({("GET", "/nodes/pve/storage/local/content"): [],
                      ("GET", "/nodes/pve/storage/local/status"): {"avail": 100}})
    with pytest.raises(pxm.ErreurProxmox, match="trop petit"):
        pw.assurer_iso_windows(px, "pve", Hote(), iso, "", afficher=lambda _: None)


def test_adresse_lue_par_l_agent_hors_boucle_locale(monkeypatch):
    monkeypatch.setattr(pw.time, "sleep", lambda _: None)
    px = FauxProxmox({("GET", "/nodes/pve/qemu/9020/agent/network-get-interfaces"): {"result": [
        {"name": "Loopback", "ip-addresses": [{"ip-address-type": "ipv4", "ip-address": "127.0.0.1"}]},
        {"name": "Ethernet", "ip-addresses": [{"ip-address-type": "ipv6", "ip-address": "fe80::1"},
                                              {"ip-address-type": "ipv4", "ip-address": "169.254.3.4"},
                                              {"ip-address-type": "ipv4", "ip-address": "192.168.12.150"}]}]}})
    assert pw.adresse_ipv4(px, "pve", 9020) == "192.168.12.150"


def test_essai_du_clone_configuration_lue_puis_effacee(monkeypatch):
    monkeypatch.setattr(pw.time, "sleep", lambda _: None)
    monkeypatch.setattr(pxm.time, "sleep", lambda _: None)
    fichiers = {}

    def ecrire(donnees):
        fichiers[donnees["file"]] = base64.b64decode(donnees["content"]).decode()
        # ce que fait le premier démarrage : lit la configuration, renomme, l'efface et signale « pret »
        fichiers["nom"] = json.loads(fichiers.pop(r"C:\ForgeWright\config.json"))["nom"]
        fichiers[r"C:\ForgeWright\etat"] = "\ufeffpret\r\n"

    def lire(donnees):
        if donnees["file"] not in fichiers:
            raise pxm.ErreurProxmox("500 Failed to open file")
        return {"content": fichiers[donnees["file"]]}

    supprimes = []
    px = FauxProxmox({
        ("GET", "/nodes"): [{"node": "pve"}],
        ("GET", "/nodes/pve/qemu"): [{"vmid": 9021, "template": 1}],
        ("POST", "/nodes/pve/qemu/9021/clone"): "UPID:clone",
        ("GET", "/nodes/pve/tasks/"): {"status": "stopped", "exitstatus": "OK"},
        ("POST", "/nodes/pve/qemu/9121/status/start"): "UPID:start",
        ("POST", "/nodes/pve/qemu/9121/agent/file-write"): ecrire,
        ("GET", "/nodes/pve/qemu/9121/agent/file-read"): lire,
        ("POST", "/nodes/pve/qemu/9121/agent/exec"): {"pid": 4},
        ("GET", "/nodes/pve/qemu/9121/agent/exec-status"): lambda d: {"exited": 1, "exitcode": 0,
                                                                      "out-data": fichiers["nom"] + "\r\n"},
        ("GET", "/nodes/pve/qemu/9121/status/current"): {"status": "running"},
        ("POST", "/nodes/pve/qemu/9121/status/stop"): "UPID:stop",
        ("DELETE", "/nodes/pve/qemu/9121"): lambda d: supprimes.append(9121) or "UPID:del",
    })
    resultat = pw.essayer(px, "winserver2025-gui", afficher=lambda _: None)
    assert "ESSAI-9121" in resultat and "effacée" in resultat
    assert supprimes == [9121]  # le clone d'essai ne reste pas


def test_modele_inconnu():
    with pytest.raises(pxm.ErreurProxmox, match="inconnu"):
        pw.id_modele("win10")


def test_memoire_insuffisante_annoncee_avec_les_vm_allumees():
    px = FauxProxmox({
        ("GET", "/nodes/pve/status"): {"memory": {"total": 12 * 1024**3, "available": 2 * 1024**3}},
        ("GET", "/nodes/pve/qemu"): [{"vmid": 10901, "name": "pve-web-fw-01", "status": "running"},
                                     {"vmid": 9010, "name": "modele-opnsense", "status": "stopped"}],
    })
    with pytest.raises(pxm.ErreurProxmox, match="10901 pve-web-fw-01"):
        pw.verifier_memoire(px, "pve")
    px.reponses[("GET", "/nodes/pve/status")] = {"memory": {"available": 6 * 1024**3}}
    pw.verifier_memoire(px, "pve")


def test_touche_vm_arretee_erreur_claire():
    def refus(_):
        raise pxm.ErreurProxmox("500 client closed connection")
    px = FauxProxmox({("PUT", "/nodes/pve/qemu/9020/sendkey"): refus,
                      ("GET", "/nodes/pve/qemu/9020/status/current"): {"status": "stopped"}})
    with pytest.raises(pxm.ErreurProxmox, match="arrêtée juste après"):
        pw.appuyer(px, "pve", 9020, "spc")
    px.reponses[("GET", "/nodes/pve/qemu/9020/status/current")] = {"status": "running"}
    pw.appuyer(px, "pve", 9020, "spc")   # erreur passagère : ignorée


def test_virtio_version_fixee_et_empreinte_verifiee_par_proxmox():
    assert "stable-virtio" not in pw.URL_VIRTIO and pw.VERSION_VIRTIO in pw.URL_VIRTIO
    assert len(pw.EMPREINTE_VIRTIO) == 64
    demandes = []
    px = FauxProxmox({("GET", "/nodes/pve/storage/local/content"): [],
                      ("POST", "/nodes/pve/storage/local/download-url"): lambda d: demandes.append(d) or "UPID:dl",
                      ("GET", "/nodes/pve/tasks/"): {"status": "stopped", "exitstatus": "OK"}})
    pw.assurer_virtio(px, "pve", afficher=lambda _: None)
    assert demandes[0]["checksum"] == pw.EMPREINTE_VIRTIO and demandes[0]["checksum-algorithm"] == "sha256"
    assert demandes[0]["filename"] == pw.ISO_VIRTIO


class FauxSSH:
    """Client SSH simulé : heure de démarrage de Windows, et commande de fin d'installation."""

    def __init__(self, demarrage):
        self.demarrage, self.commandes, self.ferme = demarrage, [], False

    def exec_command(self, commande, timeout=None):
        import io
        self.commandes.append(commande)
        return None, io.BytesIO(self.demarrage.encode() if "LastBootUpTime" in commande else b""), None

    def close(self):
        self.ferme = True


def test_redemarrage_attend_un_vrai_nouveau_demarrage(monkeypatch):
    from forgewright import constructeur
    monkeypatch.setattr(pw.time, "sleep", lambda _: None)
    monkeypatch.setattr(constructeur, "executer", lambda *a, **k: 0)
    # 1re reconnexion : Windows pas encore arrêté (même heure de démarrage) ; 2e : redémarré
    suivants = [FauxSSH("2026-12-15T16:30:00"), FauxSSH("2026-12-15T16:41:00")]
    monkeypatch.setattr(constructeur, "connecter", lambda *a, **k: suivants.pop(0))
    initial = FauxSSH("2026-12-15T16:30:00")
    client = pw.redemarrer(initial, "192.168.12.252", "Administrateur", "cle", afficher=lambda _: None)
    assert client.demarrage == "2026-12-15T16:41:00" and initial.ferme
    assert any(c.startswith("shutdown /r") for c in initial.commandes)
