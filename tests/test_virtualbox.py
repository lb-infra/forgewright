"""Pilote VirtualBox : commandes VBoxManage produites et lecture de leurs réponses (VBoxManage simulé)."""
from pathlib import Path

import pytest

from forgewright.virtualbox import INSTANTANE_BASE, ErreurVirtualBox, VirtualBox, lire_machine


class Simulateur:
    def __init__(self, reponses=None):
        self.appels, self.reponses = [], reponses or {}

    def __call__(self, commande, delai):
        self.appels.append(commande[2:])  # sans le chemin de VBoxManage ni -q
        for debut, reponse in self.reponses.items():
            if " ".join(commande[2:]).startswith(debut):
                return reponse
        return 0, ""


def vbox(reponses=None):
    sim = Simulateur(reponses)
    return VirtualBox(Path("VBoxManage.exe"), executer=sim), sim


def test_vms_et_etat():
    v, _ = vbox({"list vms": (0, '"forgewright-debian13-20261220-1800" {1234}\n"autre" {5678}'),
                 "showvminfo essai": (0, 'name="essai"\nVMState="running"\nmemory=2048')})
    assert v.vms() == ["forgewright-debian13-20261220-1800", "autre"]
    assert v.etat("essai") == "running"


def test_proprietes_invitees():
    v, sim = vbox({"guestproperty get essai /ForgeWright/etat": (0, "Value: pret"),
                   "guestproperty get essai /ForgeWright/mdp": (1, "No value set!")})
    assert v.lire_propriete("essai", "etat") == "pret"
    assert v.lire_propriete("essai", "mdp") == ""
    v.definir_proprietes("essai", {"nom": "SRV-WEB", "ip": "10.5.10.10/24"})
    assert ["guestproperty", "set", "essai", "/ForgeWright/nom", "SRV-WEB"] in sim.appels


def test_clone_lie_depuis_l_instantane_de_base(tmp_path):
    v, sim = vbox({"list vms": (0, "")})
    v.cloner("forgewright-debian13-x", "essai-1", tmp_path)
    assert ["clonevm", "forgewright-debian13-x", "--snapshot", INSTANTANE_BASE, "--options", "link",
            "--name", "essai-1", "--basefolder", str(tmp_path), "--register"] in sim.appels


def test_clone_refuse_si_le_nom_existe(tmp_path):
    v, _ = vbox({"list vms": (0, '"essai-1" {1}')})
    with pytest.raises(ErreurVirtualBox):
        v.cloner("modele", "essai-1", tmp_path)


def test_clavier_et_commandes_dans_la_vm():
    v, sim = vbox()
    v.jouer("vm", [("texte", "linux /install.amd/vmlinuz"), ("touche", "entree")])
    tape = "".join(a[3] for a in sim.appels if a[2:3] == ["keyboardputstring"])
    assert tape == "linux /install.amd/vmlinuz"
    assert ["controlvm", "vm", "keyboardputscancode", "1c", "9c"] in sim.appels
    v.executer("vm", "forgewright", "secret", "/usr/bin/systemctl", "is-active", "vboxadd-service", delai=60)
    run = sim.appels[-1]
    assert run[:5] == ["guestcontrol", "vm", "run", "--exe", "/usr/bin/systemctl"]
    # VirtualBox 7.2 passe au programme ce qui suit « -- » comme arguments : ne pas y répéter le programme
    assert run[run.index("--") + 1:] == ["is-active", "vboxadd-service"]


def test_erreur_vboxmanage_remontee():
    v, _ = vbox({"startvm": (1, "VBoxManage: error: VT-x is being used by another hypervisor")})
    with pytest.raises(ErreurVirtualBox, match="VT-x"):
        v.demarrer("vm")


def test_instantane_de_base_cree_une_seule_fois():
    v, sim = vbox({"snapshot m list": (0, 'SnapshotName="forgewright-base"\nSnapshotUUID="1"')})
    v.assurer_instantane_base("m")
    assert not any(a[:3] == ["snapshot", "m", "take"] for a in sim.appels)
    assert lire_machine('SnapshotName-1="x"')["SnapshotName-1"] == "x"


def test_surveillance_installation_disque_fige(tmp_path, monkeypatch):
    import os
    import types

    import pytest

    from forgewright import constructeur_virtualbox as cv
    from forgewright.constructeur import ErreurConstruction

    (tmp_path / "Logs").mkdir()
    journal = tmp_path / "Logs" / "VBox.log"
    journal.write_text("00:26:24.904805 AHCI#0: Port 0 reset\n00:26:24.905961 VD#0: Cancelling all active requests\n")
    disque = tmp_path / "disk.vdi"
    disque.write_bytes(b"x" * 10)
    captures = []
    chantier = types.SimpleNamespace(dossier=tmp_path, disque=disque, capturer=captures.append)
    lignes = []
    afficher = cv.surveiller_installation(chantier, lignes.append)
    afficher("SSH pas encore prêt")  # journal récent : rien à signaler
    ancien = journal.stat().st_mtime - 600
    os.utime(journal, (ancien, ancien))
    with pytest.raises(ErreurConstruction, match="figé"):
        afficher("SSH pas encore prêt")
    assert captures == ["-disque"] and len(lignes) == 2


def test_arret_pendant_un_instantane(monkeypatch):
    """Cas réel : VM prise dans un instantané sans fin. L'arrêt attend, puis dit pourquoi il échoue au lieu d'annoncer « arrêtée »."""
    from forgewright import horloge
    from forgewright import virtualbox as module

    temps = [0.0]
    monkeypatch.setattr(horloge, "secondes", lambda: temps[0])
    monkeypatch.setattr(module.time, "sleep", lambda s: temps.__setitem__(0, temps[0] + s))
    etats = {"valeur": "livesnapshotting"}
    v, sim = vbox()
    monkeypatch.setattr(v, "etat", lambda nom: etats["valeur"] if temps[0] < etats.get("fin", 1e9) else "running")
    lignes = []
    with pytest.raises(ErreurVirtualBox, match="occupé par un instantané"):
        v.arreter("SRV-GLPI", afficher=lignes.append)
    assert "termine un instantané" in lignes[0] and not sim.appels
    etats["fin"] = temps[0] + 20
    v.arreter("SRV-GLPI")
    assert sim.appels == [["controlvm", "SRV-GLPI", "acpipowerbutton"]]
    with pytest.raises(ErreurVirtualBox, match="même l'arrêt forcé"):   # toujours « running »
        v.attendre_arret("SRV-GLPI", 30, eteindre_ensuite=True)


def test_toute_commande_se_lance_sans_fenetre():
    """Sous Windows, chaque appel sans cette option ferait surgir une console quand l'interface vient du raccourci."""
    import ast

    import forgewright
    racine, fautifs = Path(forgewright.__file__).parent, []
    for fichier in racine.glob("*.py"):
        for n in ast.walk(ast.parse(fichier.read_text(encoding="utf-8"))):
            if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name)
                    and n.func.value.id == "subprocess" and n.func.attr in ("run", "Popen", "call", "check_output", "check_call")
                    and not any(isinstance(k.value, ast.Name) and k.value.id in ("SANS_FENETRE", "options")
                                for k in n.keywords if k.arg is None)):
                fautifs.append(f"{fichier.name}:{n.lineno}")
    assert fautifs == []


class ParcCasse:
    """VirtualBox dont une VM est bloquée par un disque d'instantané effacé, ou sortie de la liste."""

    def __init__(self, dossier, inscrite=True, fantome=True):
        self.dossier, self.inscrite, self.fantome, self.appels = dossier, inscrite, fantome, []
        self.fichier = dossier / "tp-FW-01" / "tp-FW-01.vbox"
        (dossier / "tp-FW-01" / "Snapshots").mkdir(parents=True)
        self.fichier.write_text("<VirtualBox/>")
        (dossier / "tp-FW-01" / "Snapshots" / "a.vdi").write_text("disque")

    def __call__(self, commande, delai):
        c = commande[2:]
        self.appels.append(c)
        if c[:2] == ["list", "vms"]:
            nom = "<inaccessible>" if self.fantome else "tp-FW-01"
            return 0, f'"modele" {{u0}}\n"{nom}" {{u1}}' if self.inscrite else '"modele" {u0}'
        if c[:2] == ["list", "hdds"]:
            s = self.dossier / "tp-FW-01" / "Snapshots"
            blocs = ["UUID: d0\nParent UUID: base\nLocation: /ailleurs/disque-absent.vdi", f"UUID: d1\nParent UUID: d0\nLocation: {s / 'a.vdi'}"]
            blocs += [f"UUID: d2\nParent UUID: d1\nState: inaccessible\nLocation: {s / 'b.vdi'}"] if self.fantome else []
            return 0, "\n\n".join(blocs)
        if c[0] == "showvminfo":
            return 0, f"Name: <inaccessible!>\nConfig file:     {self.fichier}\nAccess error details:\nhas 1 differencing child"
        if c[0] == "closemedium":
            self.fantome = False
        if c[0] == "registervm":
            self.inscrite = True
        return 0, ""


@pytest.fixture(autouse=True)
def sans_attente(monkeypatch):
    monkeypatch.setattr("forgewright.virtualbox.time.sleep", lambda s: None)


def test_reparer_retire_seulement_le_disque_fantome(tmp_path):
    parc = ParcCasse(tmp_path)
    VirtualBox(Path("VBoxManage.exe"), executer=parc).reparer("tp-FW-01", tmp_path, afficher=lambda t: None)
    assert [a for a in parc.appels if a[0] in ("closemedium", "registervm")] == [["closemedium", "disk", "d2"]]   # ni --delete, ni d1
    assert (tmp_path / "tp-FW-01" / "Snapshots" / "a.vdi").exists()


def test_reparer_reinscrit_une_vm_sortie_de_la_liste(tmp_path):
    parc = ParcCasse(tmp_path, inscrite=False, fantome=False)
    VirtualBox(Path("VBoxManage.exe"), executer=parc).reparer("tp-FW-01", tmp_path, afficher=lambda t: None)
    assert ["registervm", str(parc.fichier)] in parc.appels


def test_reparer_explique_ce_qu_il_ne_sait_pas_faire(tmp_path):
    parc = ParcCasse(tmp_path)
    (tmp_path / "tp-FW-01" / "Snapshots" / "b.vdi").write_text("présent")   # pas un fantôme : on n'y touche pas
    v = VirtualBox(Path("VBoxManage.exe"), executer=parc)
    with pytest.raises(ErreurVirtualBox, match="differencing child"):
        v.reparer("tp-FW-01", tmp_path, afficher=lambda t: None)
    with pytest.raises(ErreurVirtualBox, match="n'existent plus"):
        v.reparer("tp-SRV", tmp_path, afficher=lambda t: None)
    assert not any(a[0] == "closemedium" for a in parc.appels)


def test_copie_et_commande_attendent_le_service_de_la_vm(tmp_path):
    """La VM se dit prête une seconde avant que son service accepte les commandes."""
    fichier = tmp_path / "glpi.tgz"
    fichier.write_text("x")
    refus = [2]

    def executer(commande, delai):
        if refus[0]:
            refus[0] -= 1
            return 1, "Waiting for guest process failed: The guest execution service is not ready (yet)"
        return 0, "ok"
    v = VirtualBox(Path("VBoxManage.exe"), executer=executer)
    v.copier_vers("srv", "u", "m", fichier, "/tmp/glpi.tgz")
    refus[0] = 2
    assert v.executer("srv", "u", "m", "/bin/true") == (0, "ok")
    # Une autre erreur n'est pas rejouée.
    appels = []
    v = VirtualBox(Path("VBoxManage.exe"), executer=lambda c, d: appels.append(c) or (1, "mot de passe refusé"))
    with pytest.raises(ErreurVirtualBox, match="refusé"):
        v.copier_vers("srv", "u", "m", fichier, "/tmp/glpi.tgz")
    assert len(appels) == 1


def test_signe_de_vie_du_systeme():
    assert not vbox({"showvminfo": (0, "GuestAdditionsRunLevel=0")})[0].systeme_demarre("srv")
    assert vbox({"showvminfo": (0, "GuestAdditionsRunLevel=1")})[0].systeme_demarre("srv")
    assert vbox({"guestproperty get srv /VirtualBox/GuestInfo/OS/Product": (0, "Value: Linux")})[0].systeme_demarre("srv")


def test_vm_reservee_pendant_son_ouverture():
    """Juste après startvm, showvminfo est refusé quelques secondes : redemandé, et sans effet sur la surveillance."""
    refus = [3]
    message = "error: process (PID=0x00002750) has tried to lock the machine 'srv', while only the process started by LaunchVMProcess " + "x" * 300

    def executer(commande, delai):
        if refus[0] and commande[2] == "showvminfo":
            refus[0] -= 1
            return 1, message
        return 0, 'VMState="running"\nGuestAdditionsRunLevel=1'
    v = VirtualBox(Path("VBoxManage.exe"), executer=executer)
    assert v.etat("srv") == "running"
    refus[0] = 99
    assert v.systeme_demarre("srv") is False   # pas d'exception
    with pytest.raises(ErreurVirtualBox):
        v.etat("srv")


def test_bouton_d_alimentation_repete_si_le_systeme_demarre_encore(monkeypatch):
    # Constaté : Debian rallumée 19 s plus tôt n'écoutait pas encore le bouton, l'arrêt n'arrivait jamais.
    from forgewright import horloge
    heure, appuis = [0.0], []
    monkeypatch.setattr(horloge, "secondes", lambda: heure[0])
    monkeypatch.setattr("time.sleep", lambda s: heure.__setitem__(0, heure[0] + s))

    def executer(commande, delai):
        c = commande[2:]
        if c[0] == "controlvm":
            appuis.append(heure[0])
            return 0, ""
        eteinte = any(a >= 15 for a in appuis)
        return 0, f'VMState="{"poweroff" if eteinte else "running"}"'
    v = VirtualBox(Path("VBoxManage.exe"), executer=executer)
    v.arreter("vm")
    v.attendre_arret("vm", 180, insister=True)
    assert appuis == [0, 20]
    appuis.clear()
    with pytest.raises(ErreurVirtualBox, match="ne s'est pas éteinte"):   # sans « insister » (construction d'un modèle) : aucun appui
        v.attendre_arret("vm", 60)
    assert not appuis
