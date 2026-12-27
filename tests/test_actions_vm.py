"""Actions sur une VM, suppression d'une machine d'un lab, adoption des VM de l'hyperviseur."""

import pytest

from forgewright import actions_vm, adoption, assistant
from forgewright import virtualbox, virtualbox_lab as vl
from forgewright.config import Parametres
from forgewright.modifications import resume_plan
from forgewright.plan import planifier
from forgewright.topologie import charger


class FauxVBox:
    """VirtualBox en mémoire : {nom: {uuid, allumee, groupe}}."""
    parc: dict = {}
    appels: list = []
    vboxmanage = "VBoxManage"

    def vms_uuid(self):
        return {m["uuid"]: n for n, m in self.parc.items()}

    def en_marche(self):
        return [n for n, m in self.parc.items() if m["allumee"]]

    def machine(self, ref):
        return {"groups": next(m["groupe"] for m in self.parc.values() if m["uuid"] == ref)}

    def arreter(self, nom, force=False, afficher=None):
        self.appels.append(("arreter", nom))

    def attendre_arret(self, nom, delai, eteindre_ensuite=False, afficher=None, insister=False):
        afficher(f"  ... {nom} s'éteint encore (15 s)")

    def supprimer(self, nom):
        del self.parc[nom]


@pytest.fixture
def lab_vbox(tmp_path, monkeypatch):
    monkeypatch.setenv("FORGEWRIGHT_RACINE", str(tmp_path / "ForgeWright"))
    params = Parametres.charger()
    params.initialiser()
    fichier = assistant.ecrire(params, {
        "lab": "tp", "hyperviseur": "virtualbox", "profil": "16go", "site": {"id": 3, "domaine": "tp.internal", "netbios": "TP"},
        "zones": {"serveurs": {"vlan": 10}},
        "machines": [{"nom": "SRV-DC01", "modele": "winserver2025-core", "zone": "serveurs", "ip": 1, "roles": ["ad-foret", "dns"]},
                     {"nom": "SRV-GLPI", "modele": "debian13", "zone": "serveurs", "ip": 10, "services": ["glpi"]}]})
    plan = planifier(charger(fichier)[0])
    vl.ecrire_etat(params, {"lab": "tp", "hyperviseur": "virtualbox", "fichier": str(fichier), "plan": resume_plan(plan),
                            "machines": {vm.nom: {"vm": f"tp-{vm.nom}", "modele": vm.modele, "adresse": "-"} for vm in plan.vms}})
    FauxVBox.appels = []
    FauxVBox.parc = {f"tp-{vm.nom}": {"uuid": f"u-{vm.nom}", "allumee": True, "groupe": "/ForgeWright-tp"} for vm in plan.vms}
    FauxVBox.parc |= {"R1": {"uuid": "u-r1", "allumee": False, "groupe": "/TP Routage"},
                      "forgewright-debian13-20261220": {"uuid": "u-modele", "allumee": False, "groupe": "/"}}
    monkeypatch.setattr(virtualbox, "VirtualBox", FauxVBox)
    return params


def test_arret_annonce_tout_de_suite(lab_vbox):
    """Le journal ne reste pas vide pendant l'arrêt : annonce, attente, puis fin."""
    lignes = []
    actions_vm.arreter(actions_vm.trouver(lab_vbox, "tp", "srv-glpi"), lignes.append)
    assert "demandé" in lignes[0] and "s'éteint encore" in lignes[1] and lignes[-1] == "SRV-GLPI arrêtée."


def test_supprimer_une_machine_du_lab(lab_vbox):
    with pytest.raises(actions_vm.ErreurAction, match="utilisée par SRV-GLPI"):
        actions_vm.supprimer(lab_vbox, actions_vm.trouver(lab_vbox, "tp", "SRV-DC01"))
    with pytest.raises(actions_vm.ErreurAction, match="pare-feu"):
        actions_vm.supprimer(lab_vbox, actions_vm.trouver(lab_vbox, "tp", "FW-01"))
    actions_vm.supprimer(lab_vbox, actions_vm.trouver(lab_vbox, "tp", "SRV-GLPI"))
    etat = vl.lire_etat(lab_vbox, "tp")
    assert set(etat["machines"]) == {"FW-01", "SRV-DC01"} and "SRV-GLPI" not in etat["plan"]["vms"]
    assert [m["nom"] for m in assistant.lire(lab_vbox, "tp")["machines"]] == ["SRV-DC01"]
    assert "tp-SRV-GLPI" not in FauxVBox.parc
    actions_vm.supprimer(lab_vbox, actions_vm.trouver(lab_vbox, "tp", "SRV-DC01"))   # le pare-feu peut rester seul
    assert set(vl.lire_etat(lab_vbox, "tp")["machines"]) == {"FW-01"} and assistant.lire(lab_vbox, "tp")["machines"] == []


def test_suppression_echouee_laisse_la_description(lab_vbox, monkeypatch):
    def panne(self, nom):
        raise virtualbox.ErreurVirtualBox("disque verrouillé")
    monkeypatch.setattr(FauxVBox, "supprimer", panne)
    with pytest.raises(virtualbox.ErreurVirtualBox):
        actions_vm.supprimer(lab_vbox, actions_vm.trouver(lab_vbox, "tp", "SRV-GLPI"))
    assert len(assistant.lire(lab_vbox, "tp")["machines"]) == 2 and "SRV-GLPI" in vl.lire_etat(lab_vbox, "tp")["machines"]


def test_adoption_virtualbox(lab_vbox):
    autres = adoption.autres(lab_vbox, "virtualbox")
    assert [(v["nom"], v["groupe"]) for v in autres] == [("R1", "TP Routage")]   # ni les labs, ni les modèles
    with pytest.raises(actions_vm.ErreurAction):
        actions_vm.trouver(lab_vbox, "@virtualbox", "u-r1")                       # pas encore adoptée
    with pytest.raises(ValueError):
        adoption.adopter(lab_vbox, "virtualbox", ["u-SRV-GLPI"])
    adoption.adopter(lab_vbox, "virtualbox", ["u-r1"])
    FauxVBox.parc["Routeur"] = FauxVBox.parc.pop("R1")                             # renommée : toujours retrouvée
    cible = actions_vm.trouver(lab_vbox, "@virtualbox", "u-r1")
    assert cible.ref == "Routeur"
    actions_vm.supprimer(lab_vbox, cible)
    assert "Routeur" not in FauxVBox.parc and not adoption.adoptees(lab_vbox)


def test_adoption_vmware_par_dossier(tmp_path, monkeypatch):
    from forgewright import bibliotheque, vmware

    monkeypatch.setenv("FORGEWRIGHT_RACINE", str(tmp_path / "ForgeWright"))
    params = Parametres.charger()
    vmx = {n: tmp_path / d / f"{n}.vmx" for n, d in (("R1", "vms"), ("Seule", "vms"), ("SRV", "ForgeWright/labs/x"))}
    for chemin in vmx.values():
        chemin.parent.mkdir(parents=True, exist_ok=True)
        chemin.write_text("", encoding="utf-8")
    inventaire = tmp_path / "inventory.vmls"
    entrees = [("1", "folder1", "2", "TP Routage", "0"), ("2", vmx["R1"], "0", "R1", "1"), ("3", vmx["Seule"], "0", "Seule", "0"),
               ("4", vmx["SRV"], "0", "SRV", "0"), ("5", tmp_path / "effacee.vmx", "0", "Effacée", "0")]
    inventaire.write_text("".join(f'vmlist{n}.config = "{c}"\nvmlist{n}.Type = "{t}"\nvmlist{n}.DisplayName = "{d}"\n'
                                  f'vmlist{n}.ParentID = "{p}"\n' for n, c, t, d, p in entrees), encoding="utf-8")
    monkeypatch.setattr(bibliotheque, "chemin_par_defaut", lambda: inventaire)

    class FauxVMware:
        def en_marche(self):
            return [vmx["R1"]]
    monkeypatch.setattr(vmware, "VMware", FauxVMware)
    assert {(v["nom"], v["groupe"], v["allumee"]) for v in adoption.autres(params, "vmware")} == {
        ("R1", "TP Routage", True), ("Seule", "", False)}


@pytest.mark.parametrize("fin, etat, attendu", [("OnlineSnapshotting", "onlinesnapshotting", True), ("OnlineSnapshotting", "aborted", False),
                                               ("PoweredOff", None, False)])
def test_vm_occupee_par_un_instantane_pas_annoncee_eteinte(lab_vbox, fin, etat, attendu):
    """Pendant un instantané, « list runningvms » ne montre plus la VM. État demandé seulement si le journal laisse un doute."""
    dossier = vl.dossier_lab(lab_vbox, "tp") / "tp-SRV-GLPI"
    (dossier / "Logs").mkdir(parents=True)
    (dossier / "tp-SRV-GLPI.vbox").write_text("")
    (dossier / "Logs" / "VBox.log").write_text(f"00:01 Console: Machine state changed to 'Running'\n00:02 Console: Machine state changed to '{fin}'\n")
    vbox = FauxVBox()
    vbox.vms = lambda: list(FauxVBox.parc)
    FauxVBox.parc["tp-SRV-GLPI"]["allumee"] = False
    demandes = []
    vbox.etat = lambda nom: demandes.append(nom) or etat
    ligne = next(l for l in vl.etat_lab(lab_vbox, "tp", vbox) if l["nom"] == "SRV-GLPI")
    assert (ligne["occupee"], ligne["allumee"]) == (attendu, attendu)
    assert demandes == ([] if etat is None else ["tp-SRV-GLPI"])


def test_ecran_deja_ouvert_revient_devant(lab_vbox, monkeypatch):
    from forgewright import fenetre
    titres = ["Oracle VirtualBox - Gestionnaire de machines", "tp-SRV-GLPI (depart-1222) [En fonction] - Oracle VirtualBox"]
    lances, lignes = [], []
    monkeypatch.setattr(fenetre, "montrer", lambda reconnaitre, attente=0: any(map(reconnaitre, titres)))
    monkeypatch.setattr(actions_vm.subprocess, "Popen", lambda *a, **k: lances.append(a))
    actions_vm.console(actions_vm.trouver(lab_vbox, "tp", "SRV-GLPI"), lignes.append)
    assert "premier plan" in lignes[-1] and not lances   # pas de seconde fenêtre
    assert not fenetre.ecran_virtualbox(titres[1], "SRV-GLPI") and not fenetre.ecran_virtualbox(titres[0], "tp-SRV-GLPI")


def test_premier_plan_sous_windows(monkeypatch):
    """Appels faits à Windows, avec une fausse bibliothèque user32 : fenêtre réduite, puis refus du premier plan."""
    import ctypes

    from forgewright import fenetre

    class Fonction:
        def __init__(self, nom):
            self.nom = nom

        def __call__(self, *a):
            faits.append((self.nom, *a[:2]))
            if self.nom == "EnumWindows":
                for f in (7, 42):
                    a[0](f, 0)
            elif self.nom == "GetWindowTextW":
                a[1].value = {7: "Autre", 42: "tp-SRV-GLPI [En fonction] - Oracle VirtualBox"}[a[0]]
            elif self.nom == "GetForegroundWindow":
                return 7
            return 1

    class User32:
        def __getattr__(self, nom):
            self.__dict__[nom] = Fonction(nom)
            return self.__dict__[nom]
    faits = []
    monkeypatch.setattr(fenetre.os, "name", "nt")
    monkeypatch.setattr(ctypes, "WinDLL", lambda *a, **k: User32(), raising=False)
    monkeypatch.setattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE, raising=False)
    monkeypatch.setattr("time.sleep", lambda s: None)
    assert fenetre.montrer(lambda t: fenetre.ecran_virtualbox(t, "tp-SRV-GLPI"))
    assert ("ShowWindow", 42, 9) in faits and ("ShowWindow", 42, 6) in faits and ("SetForegroundWindow", 42) in faits
    assert not fenetre.montrer(lambda t: "absente" in t)
