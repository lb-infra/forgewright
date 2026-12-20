import io
import json

import pytest

from forgewright import proxmox as pxm


class Reponse:
    def __init__(self, statut, donnees):
        self.status, self.reason = statut, "OK" if statut < 400 else "Erreur"
        self._texte = json.dumps({"data": donnees}).encode()

    def read(self):
        return self._texte


class Connexion:
    def __init__(self, journal, statut=200, donnees=None):
        self.journal, self.statut, self.donnees = journal, statut, donnees

    def request(self, methode, chemin, body=None, headers=None):
        self.journal.append((methode, chemin, body, headers))

    def getresponse(self):
        return Reponse(self.statut, self.donnees)

    def close(self):
        pass


def test_jeton_dans_l_en_tete_et_parametres_get_dans_l_adresse(monkeypatch):
    journal = []
    px = pxm.Proxmox("10.0.0.1", "admin@pve!forgewright=secret", "ab" * 32)
    monkeypatch.setattr(px, "_connexion", lambda: Connexion(journal, donnees=[{"volid": "x"}]))
    assert px.requete("GET", "/nodes/n/storage/local/content", {"content": "import"}) == [{"volid": "x"}]
    methode, chemin, corps, entetes = journal[0]
    assert chemin == "/api2/json/nodes/n/storage/local/content?content=import" and corps is None
    assert entetes["Authorization"] == "PVEAPIToken=admin@pve!forgewright=secret"
    px.requete("POST", "/nodes/n/qemu", {"vmid": 9000, "name": "m"})
    assert journal[1][2] == "vmid=9000&name=m"


def test_erreur_http_remontee(monkeypatch):
    px = pxm.Proxmox("10.0.0.1", "t", "ab" * 32)
    monkeypatch.setattr(px, "_connexion", lambda: Connexion([], statut=401, donnees=None))
    with pytest.raises(pxm.ErreurProxmox, match="401"):
        px.version()


def test_somme_officielle_de_l_image_debian():
    contenu = (f"aaa  autre.qcow2\n{'f' * 128}  {pxm.IMAGE_DEBIAN}\n").encode()
    assert pxm.sommes_debian(lambda url: io.BytesIO(contenu)) == "f" * 128
    with pytest.raises(pxm.ErreurProxmox):
        pxm.sommes_debian(lambda url: io.BytesIO(b"aaa  autre.qcow2\n"))


class FauxProxmox(pxm.Proxmox):
    """Proxmox simulé : enregistre les appels, répond selon des fonctions par chemin."""

    def __init__(self, reponses):
        super().__init__("10.0.0.1", "t", "ab" * 32)
        self.reponses, self.appels = reponses, []

    def requete(self, methode, chemin, donnees=None):
        self.appels.append((methode, chemin, donnees))
        candidats = [(debut, r) for (m, debut), r in self.reponses.items() if m == methode and chemin.startswith(debut)]
        if not candidats:
            return None
        _, reponse = max(candidats, key=lambda c: len(c[0]))  # le chemin le plus précis l'emporte
        return reponse(donnees) if callable(reponse) else reponse


def test_pont_vlan_cree_puis_reconnu():
    reseau = [{"iface": "vmbr0", "type": "bridge", "active": 1}]

    def creer(donnees):
        reseau.append({"iface": "vmbr1", "bridge_vlan_aware": 1, "bridge_ports": "", "active": 1})

    px = FauxProxmox({("GET", "/nodes/n/network"): lambda _: list(reseau), ("POST", "/nodes/n/network"): creer,
                      ("PUT", "/nodes/n/network"): None})
    assert pxm.assurer_pont_vlan(px, "n", afficher=lambda _: None) is True
    creation = next(a for a in px.appels if a[0] == "POST")
    assert creation[2]["iface"] == "vmbr1" and creation[2]["bridge_vlan_aware"] == 1
    assert ("PUT", "/nodes/n/network", None) in px.appels          # configuration appliquée sans redémarrage
    assert pxm.assurer_pont_vlan(px, "n", afficher=lambda _: None) is False   # idempotent


def test_agent_invite_commande_et_fichier(monkeypatch):
    monkeypatch.setattr(pxm.time, "sleep", lambda _: None)
    etats = iter([{"exited": 0}, {"exited": 1, "exitcode": 0, "out-data": "Debian\n"}])
    px = FauxProxmox({("POST", "/nodes/n/qemu/100/agent/exec"): {"pid": 42},
                      ("GET", "/nodes/n/qemu/100/agent/exec-status"): lambda _: next(etats),
                      ("POST", "/nodes/n/qemu/100/agent/file-write"): None})
    assert pxm.executer(px, "n", 100, ["cat", "/etc/issue"]) == (0, "Debian\n", "")
    assert px.appels[0][2] == {"command": ["cat", "/etc/issue"]}
    pxm.ecrire_fichier(px, "n", 100, "/tmp/x", b"\x00\xffbin")
    ecriture = px.appels[-1][2]
    assert ecriture["encode"] == 0 and ecriture["content"] == "AP9iaW4="
    with pytest.raises(pxm.ErreurProxmox, match="trop gros"):
        pxm.ecrire_fichier(px, "n", 100, "/tmp/gros", b"0" * (61 * 1024))


def test_liste_envoyee_en_parametres_repetes(monkeypatch):
    journal = []
    px = pxm.Proxmox("10.0.0.1", "t", "ab" * 32)
    monkeypatch.setattr(px, "_connexion", lambda: Connexion(journal, donnees={"pid": 1}))
    px.requete("POST", "/nodes/n/qemu/1/agent/exec", {"command": ["ls", "-l"]})
    assert journal[0][2] == "command=ls&command=-l"


class FauxHote:
    def __init__(self):
        self.snippets = {}

    def deposer_snippet(self, nom, contenu):
        self.snippets[nom] = contenu

    def supprimer_snippet(self, nom):
        self.snippets.pop(nom, None)


def test_modele_debian_avec_agent_prepare_puis_fige(monkeypatch):
    monkeypatch.setattr(pxm.time, "sleep", lambda _: None)
    monkeypatch.setattr(pxm, "sommes_debian", lambda ouvrir: "f" * 128)
    hote = FauxHote()
    vus = {}

    def creer(donnees):
        if donnees and "vmid" in donnees:  # création de la VM (le passage en modèle n'a pas de paramètres)
            vus["creation"] = donnees
            assert pxm.SNIPPET_MODELE in hote.snippets  # snippet en place avant la création
        return "UPID:creer"

    modeles = []

    def lister(_):
        return [{"vmid": 9001, "template": 1}] if modeles else []

    def creer_ou_figer(donnees):
        if donnees is None:
            modeles.append(9001)  # appel « template »
        return creer(donnees)

    px = FauxProxmox({("GET", "/nodes/n/qemu/9001/status/current"): {"status": "stopped"},
                      ("GET", "/nodes/n/qemu"): lister, ("GET", "/nodes/n/tasks"): {"status": "stopped", "exitstatus": "OK"},
                      ("GET", "/nodes"): [{"node": "n"}], ("GET", "/storage/local"): {"content": "iso,vztmpl"},
                      ("GET", "/nodes/n/storage/local/content"): [], ("POST", "/nodes/n/qemu/9001/status/start"): "UPID:s",
                      ("POST", "/nodes/n/storage/local/download-url"): "UPID:dl", ("POST", "/nodes/n/qemu"): creer_ou_figer})
    pxm.creer_modele_debian(px, None, hote, afficher=lambda _: None)
    assert "snippets" in next(a[2]["content"] for a in px.appels if a[:2] == ("PUT", "/storage/local"))
    assert vus["creation"]["cicustom"] == f"user=local:snippets/{pxm.SNIPPET_MODELE}"
    assert "qemu-guest-agent" in pxm.CLOUD_INIT_MODELE and "power_state" in pxm.CLOUD_INIT_MODELE
    chemins = [a[:2] for a in px.appels]
    assert chemins.index(("PUT", "/nodes/n/qemu/9001/config")) < chemins.index(("POST", "/nodes/n/qemu/9001/template"))
    assert hote.snippets == {}  # snippet retiré de l'hôte


def test_essai_dans_une_zone_vlan(monkeypatch):
    monkeypatch.setattr(pxm.time, "sleep", lambda _: None)
    sorties = {"os-release": "Debian GNU/Linux 13 (trixie)\n", "addr": "eth0 UP 10.99.10.2/24\n", "ping": ""}

    def lancer(donnees):
        texte = " ".join(donnees["command"])
        lancer.dernier = next(c for c in sorties if c in texte)
        return {"pid": 1}

    px = FauxProxmox({("GET", "/nodes"): [{"node": "n"}], ("GET", "/nodes/n/qemu/"): {"status": "running"},
                      ("GET", "/nodes/n/qemu"): [], ("GET", "/nodes/n/tasks"): {"status": "stopped", "exitstatus": "OK"},
                      ("POST", "/nodes/n/qemu/9101/agent/exec"): lancer, ("POST", "/nodes/n/qemu/9102/agent/exec"): lancer,
                      ("GET", "/nodes/n/qemu/9101/agent/exec-status"): lambda _: {"exited": 1, "exitcode": 0,
                                                                                  "out-data": sorties[lancer.dernier]},
                      ("GET", "/nodes/n/qemu/9102/agent/exec-status"): lambda _: {"exited": 1, "exitcode": 0,
                                                                                  "out-data": sorties[lancer.dernier]},
                      ("POST", "/nodes/n/qemu/"): "UPID:x", ("DELETE", "/nodes/n/qemu/"): "UPID:x"})
    resultat = pxm.essai_vm(px, "Essai-1234!", afficher=lambda _: None)
    assert "Debian GNU/Linux 13" in resultat and "10.99.10.1 joint 10.99.10.2 dans le VLAN 10" in resultat
    reglages = [a[2] for a in px.appels if a[:2] == ("PUT", "/nodes/n/qemu/9101/config")][0]
    assert reglages["net0"] == "virtio,bridge=vmbr1,tag=10" and reglages["ipconfig0"] == "ip=10.99.10.1/24"


def test_lecture_de_fichier_accents_retablis():
    px = FauxProxmox({("GET", "/nodes/n/qemu/1/agent/file-read"): {"content": "==> GLPI prÃªt"}})
    assert pxm.lire_fichier(px, "n", 1, "/tmp/x") == "==> GLPI prêt"
