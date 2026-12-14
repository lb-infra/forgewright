import io
import json

import pytest

from vforge import proxmox as pxm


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
    px = pxm.Proxmox("10.0.0.1", "admin@pve!vforge=secret", "ab" * 32)
    monkeypatch.setattr(px, "_connexion", lambda: Connexion(journal, donnees=[{"volid": "x"}]))
    assert px.requete("GET", "/nodes/n/storage/local/content", {"content": "import"}) == [{"volid": "x"}]
    methode, chemin, corps, entetes = journal[0]
    assert chemin == "/api2/json/nodes/n/storage/local/content?content=import" and corps is None
    assert entetes["Authorization"] == "PVEAPIToken=admin@pve!vforge=secret"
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
        for (m, debut), reponse in self.reponses.items():
            if m == methode and chemin.startswith(debut):
                return reponse(donnees) if callable(reponse) else reponse
        return None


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
