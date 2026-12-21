import logging
import os
import time

import pytest

from forgewright import espace
from forgewright.config import Parametres


@pytest.fixture
def params(tmp_path, monkeypatch):
    monkeypatch.setenv("FORGEWRIGHT_RACINE", str(tmp_path / "ForgeWright"))
    p = Parametres.charger()
    p.initialiser()
    for version in ("20261201-1000", "20261209-1000"):  # deux versions du modèle debian13
        dossier = p.modeles / "debian13" / version
        dossier.mkdir(parents=True)
        (dossier / "modele.json").write_text("{}", encoding="utf-8")
        (dossier / "disk.vmdk").write_bytes(b"0" * 4096)
    return p


def _vieux(chemin, jours=30):
    ancien = time.time() - jours * 86400
    os.utime(chemin, (ancien, ancien))


def test_bilan_puis_menage_sur(params):
    (params.journaux / "forgewright-2026-12.log").write_text("journal général", encoding="utf-8")
    vieux = params.journaux / "construction-debian13-20261101-1000.log"
    vieux.write_text("x" * 100, encoding="utf-8")
    captures = params.journaux / "captures-opnsense-20261101-1000"
    captures.mkdir()
    (captures / "1.png").write_bytes(b"png")
    recent = params.journaux / "deploiement-essai-20261218-1000.log"
    recent.write_text("récent", encoding="utf-8")
    for chemin in (params.journaux / "forgewright-2026-12.log", vieux, captures):
        _vieux(chemin)
    # Lab suspendu : sa mémoire est sur le disque.
    from forgewright import lab as labs
    vmx = params.labs / "essai" / "A" / "A.vmx"
    vmx.parent.mkdir(parents=True)
    vmx.write_text("", encoding="utf-8")
    (vmx.parent / "A.vmem").write_bytes(b"m" * 2048)
    (vmx.parent / "A.vmss").write_bytes(b"s" * 100)
    labs.ecrire_etat(params, {"lab": "essai", "machines": {"A": {"vmx": str(vmx), "modele": "debian13"}}})

    resultat = espace.bilan(params, en_marche=set())
    lignes = {(l["categorie"], l["nom"]): l for l in resultat["lignes"]}
    assert lignes[("Modèles", "debian13")]["recuperable"] == 4096 + 2
    assert lignes[("Labs", "essai")]["recuperable"] == 2148
    assert lignes[("Labs", "essai")]["action"] == "forgewright lab arreter essai"
    assert lignes[("Journaux", "journaux et captures")]["recuperable"] == 100 + 3

    class FausseVMware:
        def __init__(self):
            self.allumees = []

        def en_marche(self):
            return list(self.allumees)

        def demarrer(self, vmx, interface=False):  # reprise : la suspension disparaît
            self.allumees.append(vmx)
            for f in vmx.parent.glob("*.vm[es]*"):
                f.unlink()

        def arreter(self, vmx, force=False):
            self.allumees.remove(vmx)

    vmware = FausseVMware()
    espace.liberer(params, logging.getLogger("t"), vmware=vmware, afficher=lambda _: None)
    assert [v.name for v in (params.modeles / "debian13").iterdir()] == ["20261209-1000"]
    assert not vieux.exists() and not captures.exists() and recent.exists()
    assert (params.journaux / "forgewright-2026-12.log").exists()
    assert not list(vmx.parent.glob("*.vmem")) and not vmware.allumees


def test_dossiers_sans_etat_bien_decrits(params):
    """_essais vide : pas listé ; reste d'un lab Proxmox : décrit comme tel, sans action proposée."""
    (params.labs / "_essais").mkdir()
    pve = params.labs / "pve-ad" / "SRV-DC01"
    pve.mkdir(parents=True)
    (pve / "role-dns.log").write_text("ok", encoding="utf-8")
    lignes = {l["nom"]: l for l in espace.bilan(params, en_marche=set())["lignes"] if l["categorie"] == "Labs"}
    assert "_essais" not in lignes
    assert "Proxmox" in lignes["pve-ad"]["detail"] and lignes["pve-ad"]["action"] == ""
