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
