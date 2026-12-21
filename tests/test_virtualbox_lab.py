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

EXEMPLES = Path(__file__).resolve().parent.parent / "src" / "forgewright" / "exemples"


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


def preparer(tmp_path, monkeypatch, modeles=("debian13", "winserver2025-core")):
    params = Parametres(tmp_path)
    for modele in modeles:
        version = vl.dossier_modeles(params) / modele / f"forgewright-{modele}-20261220-1200"
        version.mkdir(parents=True)
        utilisateur = {"debian13": "forgewright", "opnsense": "root"}.get(modele, "Administrateur")
        (version / "modele.json").write_text(json.dumps({"utilisateur": utilisateur}), encoding="utf-8")
    monkeypatch.setattr(vl, "verifier_vmware_arrete", lambda: None)
    monkeypatch.setattr(vl, "mot_de_passe_lab", lambda *a, **k: "Lab1234!")
    topo, _ = charger(EXEMPLES / "essai-reseau.yml")
    plan = plans.planifier(topo, {"debian13", "winserver2025-core"})
    vbox = FausseVirtualBox({f"forgewright-{m}-20261220-1200" for m in modeles})
    return params, plan, vbox


def test_deploiement_clones_reseau_interne_et_proprietes(tmp_path, monkeypatch):
    params, plan, vbox = preparer(tmp_path, monkeypatch)
    lignes = []
    etat = vl.deployer(params, logging.getLogger("t"), plan, EXEMPLES / "essai-reseau.yml", "maitre", True,
                       vbox=vbox, afficher=lignes.append)
    assert set(etat["machines"]) == {"SRV-DEB01", "SRV-WIN01"}  # pare-feu laissé de côté
    assert any("pare-feu laissé de côté" in l for l in lignes)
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


def test_proxmox_imbrique_refuse_sous_virtualbox(tmp_path, monkeypatch):
    params, plan, vbox = preparer(tmp_path, monkeypatch)
    plan.vms[-1].services.append("proxmox")
    with pytest.raises(ErreurLab, match="Proxmox"):
        vl.deployer(params, logging.getLogger("t"), plan, EXEMPLES / "essai-reseau.yml", "maitre", True, vbox=vbox)
    assert not vbox.reglages


def test_pare_feu_deploye_quand_son_modele_existe(tmp_path, monkeypatch):
    params, plan, vbox = preparer(tmp_path, monkeypatch, ("debian13", "winserver2025-core", "opnsense"))
    lignes = []
    etat = vl.deployer(params, logging.getLogger("t"), plan, EXEMPLES / "essai-reseau.yml", "maitre", True,
                       vbox=vbox, afficher=lignes.append)
    assert set(etat["machines"]) == {"FW-01", "SRV-DEB01", "SRV-WIN01"}
    options = vbox.reglages["essai-reseau-FW-01"]
    assert options[options.index("--nic1") + 1] == "nat"
    assert options[options.index("--intnet2") + 1] == "forgewright-essai-reseau-serveurs"
    assert options[options.index("--nic-type2") + 1] == "virtio"
    cartes = vbox.proprietes["essai-reseau-FW-01"]["cartes"]
    mac_lan = vl.mac_virtualbox("essai-reseau", "FW-01", 1)
    assert ":".join(mac_lan[i:i + 2] for i in range(0, 12, 2)).lower() + "=serveurs=10.9.10.254/24" in cartes
    resultats = vl.verifier(params, "essai-reseau", "maitre", vbox=vbox, afficher=lambda _: None)
    assert len(resultats) == 6 and all(r["ok"] for r in resultats)  # passerelle, Internet, l'autre machine
    assert any(c == "1.1.1.1" for _, _, c in vbox.pings)


def test_executant_virtualbox_roles(tmp_path, monkeypatch):
    from forgewright.roles import ErreurRole

    class Hote:
        def __init__(self):
            self.copies, self.commandes, self.journal = [], [], "==> Rôle en cours\nERREUR : panne\n"

        def copier_vers(self, vm, utilisateur, mdp, source, cible):
            self.copies.append((utilisateur, source.name, cible))

        def copier_depuis(self, vm, utilisateur, mdp, source, cible):
            cible.parent.mkdir(parents=True, exist_ok=True)
            cible.write_text(self.journal, encoding="utf-8")
            return True

        def executer(self, vm, utilisateur, mdp, programme, *arguments, delai=300):
            self.commandes.append((utilisateur, programme, arguments))
            return 1, ""

    hote, lignes = Hote(), []
    executant = vl.ExecutantVirtualBox(hote, "lab-DC01", "CORP\\Administrateur", "Mdp", tmp_path, lignes.append)
    with pytest.raises(ErreurRole, match="panne"):
        executant.script("dhcp", "-Domaine", "corp.lan")
    assert hote.copies == [("CORP\\Administrateur", "dhcp.ps1", r"C:\ForgeWright\role-dhcp.ps1")]
    assert hote.commandes[0][2][-2:] == ("-Domaine", "corp.lan")
    assert "      ==> Rôle en cours" in lignes
    with pytest.raises(ErreurRole, match="panne"):  # redémarrage annoncé mais erreur déjà écrite : arrêt immédiat
        executant.script("ad-foret", redemarre=True)
    hote.journal = "==> Promotion\n"
    executant.script("ad-foret", redemarre=True)  # pas d'erreur écrite : on laisse attendre() juger


def test_publication_web_par_le_nat_du_pare_feu(tmp_path, monkeypatch):
    params, _, vbox = preparer(tmp_path, monkeypatch, ("debian13", "winserver2025-core", "opnsense"))
    topo, _ = charger(EXEMPLES / "essai-https-modif.yml")
    plan = plans.planifier(topo, {"debian13", "winserver2025-core", "opnsense"})
    assert plan.proxy
    monkeypatch.setattr(vl, "port_libre", lambda candidats, pris: candidats[1])  # 443 et 80 pris sur ce PC
    from forgewright import roles
    monkeypatch.setattr(roles, "appliquer", lambda *a, **k: None)  # rôles testés ailleurs
    vl.deployer(params, logging.getLogger("t"), plan, EXEMPLES / "essai-https-modif.yml", "maitre", True,
                vbox=vbox, afficher=lambda _: None)
    options = vbox.reglages["essai-https-FW-01"]
    assert "https,tcp,127.0.0.1,8443,,443" in options and "http,tcp,127.0.0.1,8080,,80" in options
    infos = vl.acces(params, plan)
    assert infos["ports"] == {"https": 8443, "http": 8080} and infos["noms"]


def test_verification_des_services(tmp_path, monkeypatch):
    params, _, vbox = preparer(tmp_path, monkeypatch, ("debian13", "winserver2025-core", "opnsense"))
    topo, _ = charger(EXEMPLES / "essai-https-modif.yml")
    plan = plans.planifier(topo, {"debian13", "winserver2025-core", "opnsense"})
    monkeypatch.setattr(vl, "port_libre", lambda candidats, pris: candidats[0])
    from forgewright import lab as labs_vmware
    from forgewright import roles
    monkeypatch.setattr(roles, "appliquer", lambda *a, **k: None)
    vl.deployer(params, logging.getLogger("t"), plan, EXEMPLES / "essai-https-modif.yml", "maitre", True,
                vbox=vbox, afficher=lambda _: None)
    ouverts = {f"{ip}:{port}" for _, ip, _, port, _ in plan.flux if "-" not in port}
    temoins = []

    def executer(vm, utilisateur, mdp, programme, *arguments, delai=300):
        commande = " ".join(arguments)
        if "/dev/tcp/" in commande:
            cible = commande.split("/dev/tcp/")[1].split("'")[0].replace("/", ":")
            if cible not in ouverts:
                temoins.append(cible)
                return 1, ""  # port témoin : bloqué par le pare-feu
        return 0, ""

    vbox.executer = executer
    monkeypatch.setattr(labs_vmware, "requete_https", lambda adresse, nom, ac, port=443: "302 Found")
    lignes = []
    resultats = vl.verifier_services(params, plan, vl.lire_etat(params, plan.lab), "Mdp", vbox, lignes.append)
    assert all(r["ok"] for r in resultats), lignes
    assert any(r["cible"] == "GLPI répond (HTTP)" for r in resultats)  # (pas de flux de service dans ce lab)
    assert any(r["source"] == "PC" and r["cible"].startswith("https://glpi.") for r in resultats)
