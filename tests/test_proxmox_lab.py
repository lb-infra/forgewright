from pathlib import Path

from forgewright import plan as plans
from forgewright import proxmox_lab as pl
from forgewright.lab import guestinfo_vm
from forgewright.topologie import charger

EXEMPLE = Path(__file__).parent.parent / "src" / "forgewright" / "exemples" / "pve-essai.yml"


def _plan():
    topo, erreurs = charger(EXEMPLE)
    assert not erreurs
    return topo, plans.planifier(topo, set(pl.MODELES))


def test_identifiants_hors_plage_des_modeles():
    topo, plan = _plan()
    ids = pl.identifiants(plan, topo.site.id)
    assert ids == {"FW-01": 10801, "SRV-WEB": 10802, "SRV-DMZ": 10803}
    assert not any(9000 <= vmid <= 9999 for vmid in pl.identifiants(plan, 90).values())


def test_une_etiquette_vlan_par_zone_et_wan_sans_etiquette():
    topo, plan = _plan()
    vlans = {zone: cfg.vlan for zone, cfg in topo.zones.items()}
    fw = next(vm for vm in plan.vms if vm.modele == "opnsense")
    cartes = pl.cartes_proxmox(fw, plan.lab, vlans)
    assert cartes["net0"].endswith("bridge=vmbr0")
    assert sorted(c.split("tag=")[1] for n, c in cartes.items() if n != "net0") == ["10", "30", "99"]
    web = next(vm for vm in plan.vms if vm.nom == "SRV-WEB")
    assert pl.cartes_proxmox(web, plan.lab, vlans)["net0"].endswith("bridge=vmbr1,tag=10")


def test_pare_feu_recoit_les_memes_valeurs_que_sous_vmware():
    _, plan = _plan()
    fw = next(vm for vm in plan.vms if vm.modele == "opnsense")
    config = pl.config_pare_feu(fw, "Lab!", plan)
    vmware = guestinfo_vm(fw, "Lab!", plan.lab, plan.domaine, plan.relais, plan)
    assert {f"forgewright.{k}": v for k, v in config.items() if k != "generation"} == vmware
    assert config["generation"] == "1"


class FauxPx:
    def __init__(self):
        self.ecrits, self.commandes = {}, []


def test_executant_proxmox_petit_fichier_par_agent_gros_par_le_pc(tmp_path, monkeypatch):
    import hashlib

    from forgewright import constructeur
    from forgewright import proxmox as pxm

    petit, gros = tmp_path / "petit.env", tmp_path / "glpi.tgz"
    petit.write_bytes(b"MDP=x\n")
    gros.write_bytes(b"0" * (pl.TAILLE_PAR_AGENT + 1))
    ecrits, commandes = {}, []
    monkeypatch.setattr(pxm, "ecrire_fichier", lambda px, n, v, chemin, contenu: ecrits.__setitem__(chemin, contenu))

    def executer(px, n, v, commande, delai=600):
        commandes.append(commande)
        return 0, hashlib.sha256(gros.read_bytes()).hexdigest() + "  /tmp/glpi.tgz\n", ""

    monkeypatch.setattr(pxm, "executer", executer)

    class Serveur:
        server_port = 8100
        arrete = False

        def shutdown(self):
            Serveur.arrete = True

    servis = {}
    monkeypatch.setattr(constructeur, "demarrer_serveur", lambda ip, fichiers: servis.update(fichiers) or Serveur())
    ex = pl.ExecutantProxmox(None, "n", 10901, "SRV-GLPI", tmp_path / "j", "192.168.12.1", afficher=lambda _: None)
    ex.deposer(petit, "/tmp/role-glpi.env")
    assert ecrits == {"/tmp/role-glpi.env": b"MDP=x\n"} and not commandes      # petit : par l'agent
    ex.deposer(gros, "/tmp/glpi.tgz")
    assert servis["/fichier"] == gros.read_bytes() and Serveur.arrete            # gros : servi puis arrêté
    assert "http://192.168.12.1:8100/fichier" in commandes[0][2] and "sha256sum" in commandes[0][2]


def test_lab_de_services_proxmox_valide():
    topo, erreurs = charger(Path(__file__).parent.parent / "src" / "forgewright" / "exemples" / "pve-web.yml")
    assert not erreurs
    plan = plans.planifier(topo, set(pl.MODELES))
    assert plan.proxy and plan.bdd and any("glpi" in vm.services for vm in plan.vms)


EXEMPLE_AD = Path(__file__).parent.parent / "src" / "forgewright" / "exemples" / "pve-ad.yml"


def _plan_ad():
    topo, erreurs = charger(EXEMPLE_AD)
    assert not erreurs
    return topo, plans.planifier(topo, set(pl.MODELES))


def test_lab_ad_proxmox_modeles_windows_disponibles():
    topo, plan = _plan_ad()
    assert not plan.avertissements
    dc = next(vm for vm in plan.vms if vm.nom == "SRV-DC01")
    assert pl.est_windows(dc) and pl.MODELES[dc.modele] == 9020
    assert {"ad-foret", "dns", "dhcp"} <= set(dc.roles)
    # même configuration que guestinfo sous VMware, sans le préfixe
    assert {f"forgewright.{k}": v for k, v in pl.config_windows(dc, "Lab!").items()} == guestinfo_vm(dc, "Lab!")
    assert sum(vm.memoire for vm in plan.vms) <= 4352   # tient dans l'hôte Proxmox imbriqué


def _executant_windows(tmp_path, monkeypatch, utilisateur, code=0):
    import json

    from forgewright import proxmox as pxm

    ecrits, commandes = {}, []
    monkeypatch.setattr(pxm, "ecrire_fichier", lambda px, n, v, chemin, contenu: ecrits.__setitem__(chemin, contenu))
    monkeypatch.setattr(pxm, "executer", lambda px, n, v, commande, delai=600: commandes.append(commande) or (code, "", ""))
    journal = "\ufeff==> Installation du rôle DHCP\nERREUR : refus\n"
    monkeypatch.setattr(pxm, "lire_fichier", lambda px, n, v, chemin: journal)
    ex = pl.ExecutantProxmox(None, "n", 11102, "SRV-DC01", tmp_path / "j", "192.168.12.1", afficher=lambda _: None,
                             windows=True, utilisateur=utilisateur, mot_de_passe="Essai-1234!")
    return ex, ecrits, commandes, json


def test_role_windows_compte_du_domaine_par_le_lanceur(tmp_path, monkeypatch):
    ex, ecrits, commandes, json = _executant_windows(tmp_path, monkeypatch, "PVEAD\\Administrateur")
    ex.script("dhcp", "-Domaine", "pve-ad.internal", "-Etendues", "clients|10.11.20.0|a|b|c")
    donnees = json.loads(ecrits["C:\\ForgeWright\\role-dhcp.json"])
    assert donnees == {"parametres": {"Domaine": "pve-ad.internal", "Etendues": "clients|10.11.20.0|a|b|c"},
                       "compte": "PVEAD\\Administrateur", "mdp_compte": "Essai-1234!"}
    assert "C:\\ForgeWright\\role-dhcp.ps1" in ecrits and "C:\\ForgeWright\\executer-role.ps1" in ecrits
    assert commandes[0][-3:] == ["C:\\ForgeWright\\executer-role.ps1", "-Nom", "dhcp"]
    assert not any("Essai-1234!" in partie for partie in commandes[0])   # aucun mot de passe sur la ligne de commande
    assert (tmp_path / "j" / "role-dhcp.log").read_text(encoding="utf-8").startswith("==> Installation")


def test_role_windows_compte_local_et_echec_remonte(tmp_path, monkeypatch):
    import pytest

    from forgewright.roles import ErreurRole
    ex, ecrits, _, json = _executant_windows(tmp_path, monkeypatch, "Administrateur", code=1)
    with pytest.raises(ErreurRole, match="ERREUR : refus"):
        ex.script("ad-foret", "-Domaine", "pve-ad.internal", "-Mdp", "Essai-1234!")
    # compte local : SYSTEM (sur Windows 11, une tâche sous l'administrateur local reste en file d'attente)
    assert json.loads(ecrits["C:\\ForgeWright\\role-ad-foret.json"])["compte"] == ""


def test_premier_demarrage_windows_configuration_puis_pret(monkeypatch):
    import json

    from forgewright import proxmox as pxm

    _, plan = _plan_ad()
    dc = next(vm for vm in plan.vms if vm.nom == "SRV-DC01")
    ecrits, etats = {}, iter([pxm.ErreurProxmox("absent"), "", "\ufeffpret\r\n"])

    def lire(px, n, v, chemin):
        etat = next(etats)
        if isinstance(etat, Exception):
            raise etat
        return etat

    monkeypatch.setattr(pxm, "attendre_agent", lambda *a, **k: None)
    monkeypatch.setattr(pxm, "ecrire_fichier", lambda px, n, v, chemin, contenu: ecrits.__setitem__(chemin, contenu))
    monkeypatch.setattr(pxm, "lire_fichier", lire)
    monkeypatch.setattr(pl.time, "sleep", lambda _: None)
    pl.configurer_windows(None, "n", 11102, dc, "Lab!", afficher=lambda _: None)
    config = json.loads(ecrits["C:\\ForgeWright\\config.json"])
    assert config["nom"] == "SRV-DC01" and config["mdp"] == "Lab!" and config["ip"].endswith("/24")


def test_lanceur_de_roles_sans_mot_de_passe_en_clair_qui_reste():
    texte = pl.LANCEUR_ROLES.read_text(encoding="utf-8-sig")
    assert pl.LANCEUR_ROLES.read_bytes().startswith(b"\xef\xbb\xbf")
    assert 'Properties.Remove("mdp_compte")' in texte and "Unregister-ScheduledTask" in texte
    assert texte.count("Remove-Item $fichier") >= 2   # paramètres effacés après lecture, et en cas d'échec


def test_controles_des_roles_windows_et_de_la_jonction(monkeypatch):
    # accolades de PowerShell conservées (str.format les prenait pour des champs : KeyError constatée)
    from forgewright import proxmox as pxm

    _, plan = _plan_ad()
    ids = {vm.nom: 11100 + i for i, vm in enumerate(plan.vms, start=1)}
    lances = []
    monkeypatch.setattr(pxm, "executer", lambda px, n, v, commande, delai=600: lances.append((v, commande)) or (0, "", ""))

    class Px:
        def noeud(self):
            return "n"

    resultats = pl.verifier_services(Px(), plan, ids, afficher=lambda _: None)
    tests = {(r["source"], r["test"]) for r in resultats}
    assert ("SRV-DC01", "domaine AD pve-ad.internal répond") in tests
    assert ("SRV-DC01", "DHCP : étendue(s) active(s)") in tests
    assert ("SRV-LIN", "membre du domaine pve-ad.internal") in tests
    dhcp = next(c for v, c in lances if "Get-DhcpServerv4Scope" in c[-1])
    assert dhcp[0].endswith("powershell.exe") and "{ exit 1 }" in dhcp[-1]
    assert any(c[0] == "bash" and "realm list" in c[-1] and "pve-ad.internal" in c[-1] for _, c in lances)


def test_recette_proxmox_tient_dans_l_hote_agrandi():
    from forgewright.plan import RESSOURCES_PROXMOX
    topo, erreurs = charger(Path(__file__).parent.parent / "src" / "forgewright" / "exemples" / "pve-recette.yml")
    assert not erreurs
    plan = plans.planifier(topo, set(pl.MODELES))
    assert not plan.avertissements
    modeles = {vm.modele for vm in plan.vms}
    assert {"opnsense", "debian13", "winserver2025-core", "win11"} <= modeles
    # mémoire de l'hôte Proxmox : Proxmox lui-même (1,5 Go) et le surcoût de QEMU (environ 300 Mo par VM)
    # en plus des VM ; à 12 Go, la plus grosse VM était tuée faute de mémoire (constaté)
    besoin = sum(vm.memoire + 300 for vm in plan.vms) + 1536
    assert besoin <= RESSOURCES_PROXMOX["32go"][0] - 2048   # 2 Go de marge


def test_materiel_ajuste_sur_une_machine_deja_deployee(tmp_path):
    from forgewright import lab
    from forgewright.plan import Carte, VMPlanifiee

    vmx = tmp_path / "SRV-PVE.vmx"
    vmx.write_text('displayName = "SRV-PVE"\nmemsize = "6144"\nnumvcpus = "4"\n', encoding="utf-8")
    vm = VMPlanifiee(nom="SRV-PVE", modele="debian13", memoire=12288, processeurs=4,
                     cartes=[Carte("nat", "dhcp", "nat")], services=["proxmox"])
    actions = []

    class FauxVMware:
        def arreter(self, chemin, force=False):
            actions.append(("arret", force))

        def demarrer(self, chemin, interface=False):
            actions.append(("demarrage",))

    assert lab.ajuster_materiel(FauxVMware(), vmx, vm, True, afficher=lambda _: None)
    assert actions == [("arret", False), ("demarrage",)]          # arrêt propre, pas forcé
    assert 'memsize = "12288"' in vmx.read_text(encoding="utf-8")
    actions.clear()
    assert not lab.ajuster_materiel(FauxVMware(), vmx, vm, True, afficher=lambda _: None) and not actions


class PxCycle:
    """Simule l'API : liste des VM avec leur statut, arrêts et démarrages notés dans l'ordre."""
    def __init__(self, statuts):
        self.statuts, self.ordre = dict(statuts), []

    def noeud(self):
        return "pve"

    def machines(self, noeud):
        return {vmid: {"vmid": vmid, "status": s} for vmid, s in self.statuts.items()}

    def requete(self, methode, chemin, donnees=None):
        vmid = int(chemin.split("/qemu/")[1].split("/")[0])
        if chemin.endswith("status/current"):
            return {"status": self.statuts[vmid]}
        action = chemin.rsplit("/", 1)[1]
        self.ordre.append((action, vmid, donnees))
        self.statuts[vmid] = "stopped" if action == "shutdown" else "running"
        return "UPID"

    def attendre_tache(self, noeud, upid, delai=1800, afficher=None):
        pass


def test_arret_puis_demarrage_dans_proxmox(monkeypatch):
    topo, plan = _plan()
    monkeypatch.setattr(pl.pw, "verifier_memoire", lambda px, noeud, memoire: None)
    px = PxCycle({10801: "running", 10802: "running", 10803: "stopped", 9001: "stopped"})
    assert pl.arreter(px, plan, topo.site.id, afficher=lambda _: None) == 2
    assert [vmid for _, vmid, _ in px.ordre] == [10802, 10801]  # pare-feu en dernier
    assert px.ordre[0][2] == {"timeout": 180, "forceStop": 1}
    px.ordre.clear()
    assert pl.demarrer(px, plan, topo.site.id, afficher=lambda _: None) == 3
    assert [vmid for _, vmid, _ in px.ordre][0] == 10801  # pare-feu en premier
    assert 9001 not in [vmid for _, vmid, _ in px.ordre]  # jamais les modèles
