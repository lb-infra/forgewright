import socket
import struct
import threading
import urllib.request

import pycdlib

from forgewright import constructeur, gabarits, vnc
from forgewright.constructeur import Materiel


def test_gabarit_bloc_conditionnel():
    texte = "a ${x}\n%{ if client ~}\nB\n%{ endif ~}\nc"
    assert gabarits.rendre(texte, {"x": 1, "client": True}) == "a 1\nB\nc"
    assert gabarits.rendre(texte, {"x": 1, "client": "false"}) == "a 1\nc"


def test_gabarits_reels_sans_variable_restante():
    windows = (constructeur.DOSSIER_GABARITS / "windows" / "autounattend.pkrtpl").read_text(encoding="utf-8")
    for client in (True, False):
        rendu = gabarits.rendre(windows, {"build_password": "Mdp1!", "image_index": "1",
                                          "admin_user": "Administrateur", "poste_client": client,
                                          "connexion_auto": not client, "pilotes_virtio": ""})
        assert "${" not in rendu and "%{" not in rendu and "forgewright-ssh.ps1" in rendu
        assert ("LabConfig" in rendu) is client
        assert ("<AutoLogon>" in rendu) is not client  # aucune session interactive sur le poste client
    debian = (constructeur.DOSSIER_GABARITS / "debian13" / "preseed.pkrtpl").read_text(encoding="utf-8")
    rendu = gabarits.rendre(debian, {"build_password": "Mdp1!", "disque": "/dev/sda"})
    assert "Mdp1!" in rendu and "partman-auto/disk string /dev/sda" in rendu and "${" not in rendu


def test_vmx_puis_nettoyage(tmp_path):
    materiel = Materiel("win11", "windows11-64", 2, 4096, 61440, "e1000e")
    vmx = tmp_path / "win11.vmx"
    vmx.write_text(constructeur.texte_vmx(materiel, [tmp_path / "a.iso", tmp_path / "b.iso"], 5951, "secret12"))
    texte = vmx.read_text()
    assert 'RemoteDisplay.vnc.ip = "127.0.0.1"' in texte and 'sata0:1.deviceType = "cdrom-image"' in texte
    constructeur.nettoyer_vmx(vmx)
    texte = vmx.read_text()
    assert "RemoteDisplay" not in texte and "sata0:" not in texte and 'nvme0:0.fileName = "disk.vmdk"' in texte


def test_iso_de_configuration(tmp_path):
    from forgewright.iso import creer_iso

    iso = creer_iso(tmp_path / "config.iso", {"autounattend.xml": b"<unattend/>", "forgewright.pub": b"ssh-ed25519 AAAA"})
    image = pycdlib.PyCdlib()
    image.open(str(iso))
    noms = {e.file_identifier().decode("utf-16-be") for e in image.list_children(joliet_path="/")}
    image.close()
    assert {"autounattend.xml", "forgewright.pub"} <= noms


def test_serveur_de_preconfiguration():
    serveur = constructeur.demarrer_serveur("127.0.0.1", {"/preseed.cfg": b"d-i test"})
    try:
        url = f"http://127.0.0.1:{serveur.server_port}/preseed.cfg"
        assert urllib.request.urlopen(url, timeout=5).read() == b"d-i test"
        assert 8100 <= serveur.server_port <= 8150
    finally:
        serveur.shutdown()


def test_client_vnc_tape_avec_majuscules():
    reception = []
    ecoute = socket.socket()
    ecoute.bind(("127.0.0.1", 0))
    ecoute.listen(1)
    port = ecoute.getsockname()[1]

    def serveur():
        prise, _ = ecoute.accept()
        prise.sendall(b"RFB 003.008\n")
        prise.recv(12)
        prise.sendall(b"\x01\x02")
        prise.recv(1)
        defi = bytes(range(16))
        prise.sendall(defi)
        reponse = prise.recv(16)
        reception.append(reponse == vnc.reponse_defi("secret12", defi))
        prise.sendall(struct.pack("!I", 0))
        prise.recv(1)
        prise.sendall(struct.pack("!HH16sI", 800, 600, bytes(16), 3) + b"VMW")
        donnees = b""
        while len(donnees) < 8 * 6:
            donnees += prise.recv(1024)
        reception.append(donnees)
        prise.close()

    fil = threading.Thread(target=serveur)
    fil.start()
    client = vnc.ClientVNC("127.0.0.1", port, "secret12", intervalle=0)
    client.taper("a:")
    client.fermer()
    fil.join(5)
    ecoute.close()
    assert reception[0] is True
    touches = [struct.unpack("!BBxxI", reception[1][i:i + 8]) for i in range(0, 48, 8)]
    assert touches == [(4, 1, ord("a")), (4, 0, ord("a")), (4, 1, vnc.MAJ), (4, 1, ord(":")),
                       (4, 0, ord(":")), (4, 0, vnc.MAJ)]


def test_png_valide():
    import zlib, struct
    from forgewright.vnc import png
    donnees = png(2, 1, bytes([255, 0, 0, 0, 255, 0]))
    assert donnees.startswith(b"\x89PNG")
    idat = donnees[donnees.index(b"IDAT") + 4:]
    assert zlib.decompress(idat[:struct.unpack("!I", donnees[donnees.index(b"IDAT") - 4:donnees.index(b"IDAT")])[0]]) == b"\0\xff\0\0\0\xff\0"


def test_connecter_vm_suit_le_changement_d_adresse(monkeypatch):
    from pathlib import Path
    from unittest import mock
    from forgewright import constructeur
    vmware = mock.Mock()
    vmware.adresse_ip.side_effect = ["10.0.0.1", "10.0.0.1", "10.0.0.2"]

    def faux_connecter(ip, *args, **kwargs):
        if ip == "10.0.0.1":  # bail de l'installateur, abandonné après le redémarrage
            raise constructeur.ErreurConstruction("SSH sans réponse")
        return "client"

    monkeypatch.setattr(constructeur, "connecter", faux_connecter)
    assert constructeur.connecter_vm(vmware, Path("x.vmx"), "forgewright", 600, mot_de_passe="p",
                                     afficher=lambda _: None) == ("10.0.0.2", "client")


def test_decoder_sortie_windows_et_linux():
    from forgewright.constructeur import decoder
    assert decoder("installés".encode("utf-8")) == "installés"
    assert decoder("installés".encode("cp850")) == "installés"


def test_vm_suspendue_detectee(tmp_path):
    from forgewright.constructeur import suspendue
    vmx = tmp_path / "a.vmx"
    vmx.write_text('cleanShutdown = "TRUE"\n', encoding="utf-8")
    assert not suspendue(vmx)
    vmx.write_text('checkpoint.vmState = "a-Snapshot1.vmsn"\n', encoding="utf-8")
    assert suspendue(vmx)
    vmx.write_text('checkpoint.vmState = ""\n', encoding="utf-8")
    assert not suspendue(vmx)


def test_refus_de_cle_temporaire_tolere(monkeypatch):
    import paramiko
    from forgewright import constructeur
    essais = []

    class FauxClient:
        def set_missing_host_key_policy(self, _): pass
        def close(self): pass
        def connect(self, *a, **k):
            essais.append(1)
            if len(essais) < 3:  # clé pas encore en place au premier démarrage
                raise paramiko.AuthenticationException("refusé")

    monkeypatch.setattr(constructeur.paramiko, "SSHClient", FauxClient)
    monkeypatch.setattr(constructeur.time, "sleep", lambda _: None)
    assert isinstance(constructeur.connecter("10.0.0.1", "Administrateur", 20, mot_de_passe="x"), FauxClient)
    assert len(essais) == 3


def test_refus_de_cle_persistant_arrete(monkeypatch):
    import paramiko
    import pytest
    from forgewright import constructeur

    class FauxClient:
        def set_missing_host_key_policy(self, _): pass
        def close(self): pass
        def connect(self, *a, **k):
            raise paramiko.AuthenticationException("refusé")

    horloge = iter(range(0, 10_000, 30))
    monkeypatch.setattr(constructeur.paramiko, "SSHClient", FauxClient)
    monkeypatch.setattr(constructeur.time, "sleep", lambda _: None)
    monkeypatch.setattr(constructeur.time, "monotonic", lambda: next(horloge))
    with pytest.raises(constructeur.ErreurConstruction, match="identifiants refusés"):
        constructeur.connecter("10.0.0.1", "Administrateur", 3600, mot_de_passe="x")


def test_echec_du_scellement_signale_par_la_vm(tmp_path, monkeypatch):
    from unittest import mock
    import pytest
    from forgewright import constructeur
    vmx = tmp_path / "w.vmx"
    vmx.write_text("", encoding="utf-8")
    vmware = mock.Mock()
    vmware.en_marche.return_value = [vmx]
    vmware.lire_variable_invite.return_value = "echec: sysprep a refuse de sceller (Package X)"
    monkeypatch.setattr(constructeur.time, "sleep", lambda _: None)
    with pytest.raises(constructeur.ErreurConstruction, match="sysprep a refuse"):
        constructeur.attendre_arret(vmware, vmx, 3600, surveiller_scellement=True)


def test_attendre_windows_pret_survit_a_une_coupure(monkeypatch):
    from pathlib import Path
    from unittest import mock
    import paramiko
    from forgewright import constructeur
    clients = [mock.Mock(), mock.Mock(), mock.Mock()]
    monkeypatch.setattr(constructeur, "connecter_vm",
                        mock.Mock(side_effect=[("10.0.0.5", c) for c in clients]))
    # 1er essai : coupure (redémarrage de fin d'OOBE) ; 2e : installation pas finie ; 3e : prêt.
    monkeypatch.setattr(constructeur, "executer",
                        mock.Mock(side_effect=[paramiko.SSHException("coupé"), 1, 0]))
    monkeypatch.setattr(constructeur.time, "sleep", lambda _: None)
    ip, client = constructeur.attendre_windows_pret(mock.Mock(), Path("w.vmx"), "Administrateur", "cle",
                                                     3600, afficher=lambda _: None)
    assert (ip, client) == ("10.0.0.5", clients[2])
    clients[0].close.assert_called_once()
