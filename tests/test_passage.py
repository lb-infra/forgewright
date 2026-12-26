"""« Ouvrir depuis ce PC » : redirection à travers le pare-feu, réouverture immédiate, une seule cible, fermeture."""
import pytest

from forgewright import passage
from forgewright import virtualbox_lab as vl
from forgewright.config import Parametres
from forgewright.lab import ErreurLab

COMMANDES: list = []


class FauxVBox:
    def __init__(self):
        self.allumees, self.nat, self.proprietes, self.demarrages = {"tp-FW", "tp-GLPI", "tp-NC"}, {}, {}, []

    def en_marche(self):
        return list(self.allumees)

    def machine(self, vm):
        return {f"Forwarding({i})": r for i, r in enumerate(self.nat.values())} if vm == "tp-FW" else {}

    def vbox(self, *a, **k):
        assert a[:3] == ("controlvm", "tp-FW", "natpf1") and "tp-FW" in self.allumees
        self._nat(*a[3:])

    def regler(self, vm, *a):
        assert a[0] == "--natpf1" and vm not in self.allumees
        self._nat(*a[1:])

    def _nat(self, *regle):
        if regle[0] == "delete":
            del self.nat[regle[1]]   # VirtualBox refuse aussi une règle absente
        else:
            nom = regle[0].split(",")[0]
            assert nom not in self.nat
            self.nat[nom] = regle[0]

    def arreter(self, vm, **k):
        self.allumees.discard(vm)

    def attendre_arret(self, *a, **k):
        pass

    def definir_proprietes(self, vm, valeurs):
        self.proprietes.update(valeurs)

    def demarrer(self, vm, visible=False):
        self.allumees.add(vm)
        self.demarrages.append(vm)


@pytest.fixture
def lab(tmp_path, monkeypatch):
    monkeypatch.setenv("FORGEWRIGHT_RACINE", str(tmp_path / "ForgeWright"))
    params = Parametres.charger()
    params.initialiser()
    m = lambda vm, modele, ip: {"vm": vm, "modele": modele, "adresse": ip, "systeme": "linux", "segment": "serveurs"}  # noqa: E731
    vl.ecrire_etat(params, {"lab": "tp", "generation_pare_feu": 4, "machines": {
        "FW-01": m("tp-FW", "opnsense", "dhcp"), "GLPI": m("tp-GLPI", "debian13", "10.1.10.10/24"), "NC": m("tp-NC", "debian13", "10.1.10.11/24"),
        "AUTRE": m("tp-X", "debian13", "10.1.10.12/24")},
        "plan": {"proxy": "", "vms": {"GLPI": {"services": ["glpi"]}, "NC": {"services": ["nextcloud"]}, "AUTRE": {"services": []}}}})
    COMMANDES.clear()
    monkeypatch.setattr(vl, "verifier_vmware_arrete", lambda: None)
    monkeypatch.setattr(vl, "attendre_prets", lambda *a, **k: None)
    monkeypatch.setattr(vl, "attendre_reponse", lambda *a, **k: None)
    monkeypatch.setattr(vl, "mot_de_passe_lab", lambda *a, **k: "Mdp")
    monkeypatch.setattr(vl, "lancer", lambda vbox, m, mdp, *c, **k: COMMANDES.append(c) or True)
    monkeypatch.setattr(passage, "_repond", lambda port: True)
    return params


def test_ouvrir_fermer_rouvrir(lab):
    v = FauxVBox()
    lien = passage.ouvrir(lab, "m", "tp", "GLPI", v, lambda t: None)
    etat = vl.lire_etat(lab, "tp")
    port = etat["passage"]["port"]
    assert lien == f"http://127.0.0.1:{port}" == passage.adresse(etat, "GLPI")
    assert v.nat == {passage.REGLE: f"{passage.REGLE},tcp,127.0.0.1,{port},,80"}   # 127.0.0.1 : jamais le réseau du PC
    assert v.proprietes == {"publication": "10.1.10.10|", "generation": "5"} and v.demarrages == ["tp-FW"]
    passage.fermer(lab, "tp", "GLPI", v, lambda t: None)
    assert v.nat == {} and passage.adresse(vl.lire_etat(lab, "tp"), "GLPI") == ""
    passage.ouvrir(lab, "m", "tp", "GLPI", v, lambda t: None)
    assert v.demarrages == ["tp-FW"] and vl.lire_etat(lab, "tp")["passage"]["port"] == port   # ni redémarrage, ni nouvelle adresse


def test_une_seule_cible_et_nextcloud_prevenu(lab):
    v = FauxVBox()
    passage.ouvrir(lab, "m", "tp", "GLPI", v, lambda t: None)
    passage.ouvrir(lab, "m", "tp", "NC", v, lambda t: None)
    etat = vl.lire_etat(lab, "tp")
    assert passage.adresse(etat, "NC") and not passage.adresse(etat, "GLPI") and len(v.nat) == 1
    assert v.proprietes == {"publication": "10.1.10.11|", "generation": "6"}
    assert COMMANDES[-1][-1] == "--value=127.0.0.1"


def test_refus_et_site_muet(lab, monkeypatch):
    v, temps = FauxVBox(), [0.0]
    with pytest.raises(ErreurLab, match="pas de site"):
        passage.ouvrir(lab, "m", "tp", "AUTRE", v)
    monkeypatch.setattr(passage, "_repond", lambda port: False)
    monkeypatch.setattr(passage.horloge, "secondes", lambda: temps[0])
    monkeypatch.setattr(passage.time, "sleep", lambda s: temps.__setitem__(0, temps[0] + s))
    with pytest.raises(ErreurLab, match="refermé"):
        passage.ouvrir(lab, "m", "tp", "GLPI", v, lambda t: None)
    assert v.nat == {} and not vl.lire_etat(lab, "tp")["passage"]["ouvert"]


def test_reverse_proxy_garde_la_main_et_suppression(lab):
    v, etat = FauxVBox(), vl.lire_etat(lab, "tp")
    etat["plan"]["proxy"] = "10.1.30.5"
    assert passage.site(etat, "GLPI") == ""   # déjà publié en HTTPS : même port du pare-feu
    passage.ouvrir(lab, "m", "tp", "GLPI", v, lambda t: None)
    etat = vl.lire_etat(lab, "tp")
    passage.oublier(v, etat, "NC")
    assert v.nat
    passage.oublier(v, etat, "GLPI")
    assert v.nat == {} and etat["passage"] == {}
