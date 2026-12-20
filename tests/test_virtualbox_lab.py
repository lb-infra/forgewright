"""Labs sous VirtualBox : clones, réseaux internes, propriétés invitées, attente du premier démarrage."""
import json
import logging
from pathlib import Path

import pytest

from forgewright import plan as plans
from forgewright import virtualbox_lab as vl
from forgewright.config import Parametres
from forgewright.lab import ErreurLab
from forgewright.topologie import charger

EXEMPLES = Path(__file__).resolve().parent.parent / "exemples"


class FausseVirtualBox:
    def __init__(self, modeles):
        self.machines = set(modeles)
        self.allumees = set()
        self.reglages, self.proprietes, self.pings = {}, {}, []

    def vms(self):
        return sorted(self.machines)

    def en_marche(self):
        return sorted(self.allumees)

    def assurer_instantane_base(self, nom):
        assert nom in self.machines

    def cloner(self, modele, nom, dossier):
        self.machines.add(nom)

    def regler(self, nom, *options):
        self.reglages[nom] = list(options)

    def definir_proprietes(self, nom, valeurs):
        self.proprietes[nom] = dict(valeurs)

    def demarrer(self, nom):
        self.allumees.add(nom)
        self.proprietes[nom]["etat"] = "pret"  # premier démarrage immédiat

    def lire_propriete(self, nom, cle):
        return self.proprietes.get(nom, {}).get(cle, "")

    def executer(self, nom, utilisateur, mdp, programme, *arguments, delai=300):
        self.pings.append((nom, utilisateur, arguments[-1]))
        return 0, ""


def preparer(tmp_path, monkeypatch):
    params = Parametres(tmp_path)
    for modele in ("debian13", "winserver2025-core"):
        version = vl.dossier_modeles(params) / modele / f"forgewright-{modele}-20261220-1200"
        version.mkdir(parents=True)
        utilisateur = "forgewright" if modele == "debian13" else "Administrateur"
        (version / "modele.json").write_text(json.dumps({"utilisateur": utilisateur}), encoding="utf-8")
    monkeypatch.setattr(vl, "verifier_vmware_arrete", lambda: None)
    monkeypatch.setattr(vl, "mot_de_passe_lab", lambda *a, **k: "Lab1234!")
    topo, _ = charger(EXEMPLES / "essai-reseau.yml")
    plan = plans.planifier(topo, {"debian13", "winserver2025-core"})
    vbox = FausseVirtualBox({"forgewright-debian13-20261220-1200", "forgewright-winserver2025-core-20261220-1200"})
    return params, plan, vbox


def test_deploiement_clones_reseau_interne_et_proprietes(tmp_path, monkeypatch):
    params, plan, vbox = preparer(tmp_path, monkeypatch)
    lignes = []
    etat = vl.deployer(params, logging.getLogger("t"), plan, EXEMPLES / "essai-reseau.yml", "maitre", True,
                       vbox=vbox, afficher=lignes.append)
    assert set(etat["machines"]) == {"SRV-DEB01", "SRV-WIN01"}  # pare-feu laissé de côté
    assert any("pare-feu pas encore disponible" in l for l in lignes)
    options = vbox.reglages["essai-reseau-SRV-DEB01"]
    assert options[options.index("--intnet1") + 1] == "forgewright-essai-reseau-serveurs"
    assert options[options.index("--nic-type1") + 1] == "virtio"
    assert vbox.reglages["essai-reseau-SRV-WIN01"][vbox.reglages["essai-reseau-SRV-WIN01"].index("--nic-type1") + 1] == "82540EM"
    assert vbox.proprietes["essai-reseau-SRV-WIN01"]["ip"] == "10.9.10.2/24"
    assert vbox.proprietes["essai-reseau-SRV-WIN01"]["mdp"] == "Lab1234!"
    assert all(m["pret"] for m in vl.lire_etat(params, "essai-reseau")["machines"].values())

    resultats = vl.verifier(params, "essai-reseau", "maitre", vbox=vbox, afficher=lambda _: None)
    assert len(resultats) == 2 and all(r["ok"] for r in resultats)
    assert ("essai-reseau-SRV-WIN01", "Administrateur", "10.9.10.1") in vbox.pings  # ping vers la Debian
    assert any(n == "essai-reseau-SRV-DEB01" and "/dev/tcp/10.9.10.2/22" in c for n, _, c in vbox.pings)  # SSH

    # Deuxième passage : rien n'est recréé.
    vbox.reglages.clear()
    vl.deployer(params, logging.getLogger("t"), plan, EXEMPLES / "essai-reseau.yml", "maitre", True,
                vbox=vbox, afficher=lambda _: None)
    assert not vbox.reglages


def test_roles_refuses_sous_virtualbox(tmp_path, monkeypatch):
    params, plan, vbox = preparer(tmp_path, monkeypatch)
    plan.vms[-1].roles.append("ad")
    with pytest.raises(ErreurLab, match="rôles et services"):
        vl.deployer(params, logging.getLogger("t"), plan, EXEMPLES / "essai-reseau.yml", "maitre", True, vbox=vbox)
    assert not vbox.reglages
