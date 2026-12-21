import copy
from pathlib import Path

from forgewright import plan
from forgewright.modifications import comparer, resume_plan
from forgewright.topologie import Topologie, charger

EXEMPLE = Path(__file__).parent.parent / "src" / "forgewright" / "exemples" / "essai-web.yml"


def plans():
    topo, erreurs = charger(EXEMPLE)
    assert erreurs == []
    return topo, resume_plan(plan.planifier(topo))


def replanifier(topo, modifier):
    donnees = topo.model_dump(by_alias=True)
    modifier(donnees)
    return plan.planifier(Topologie.model_validate(donnees))


def test_aucun_changement():
    topo, deploye = plans()
    assert comparer(deploye, plan.planifier(topo)) == []


def test_deplacer_glpi_dans_une_nouvelle_zone():
    topo, deploye = plans()

    def deplacer(d):
        d["zones"]["applis"] = {"vlan": 30}
        glpi = next(m for m in d["machines"] if m["nom"] == "SRV-GLPI")
        glpi["zone"] = "applis"

    changements = {c.cible: c for c in comparer(deploye, replanifier(topo, deplacer))}
    assert changements["zone applis"].possible
    glpi = changements["SRV-GLPI"]
    assert glpi.possible and glpi.resume == "zone serveurs -> applis, adresse 10.5.10.10 -> 10.5.30.10"
    assert any("reverse proxy" in a for a in glpi.actions)
    assert any("MariaDB (SRV-BDD)" in a for a in glpi.actions)


def test_changements_refuses_avec_raison():
    topo, deploye = plans()

    def modifier(d):
        d["site"]["domaine"] = "autre.internal"
        dc = next(m for m in d["machines"] if m["nom"] == "SRV-DC01")
        dc["ip"] = 2
        bdd = next(m for m in d["machines"] if m["nom"] == "SRV-BDD")
        bdd["services"] = []

    changements = {c.cible + c.resume: c for c in comparer(deploye, replanifier(topo, modifier))}
    refuses = [c for c in changements.values() if not c.possible]
    assert {c.cible for c in refuses} == {"domaine", "SRV-DC01", "SRV-BDD"}
    assert all(c.raison for c in refuses)


def test_retrait_bloque_par_une_dependance():
    topo, deploye = plans()
    deploye_sans = copy.deepcopy(deploye)
    changements = comparer(deploye_sans, replanifier(topo, lambda d: d.update(
        machines=[m for m in d["machines"] if m["nom"] != "SRV-BDD"])))
    bdd = next(c for c in changements if c.cible == "SRV-BDD")
    assert not bdd.possible and "SRV-GLPI" in bdd.raison


def test_flux_de_service_du_deplacement():
    topo, deploye = plans()
    assert deploye["flux"] == []  # tout est dans la zone serveurs : la politique par zones suffit
    topo2, erreurs = charger(EXEMPLE.with_name("essai-web-modif.yml"))
    assert erreurs == []
    p = plan.planifier(topo2)
    assert ("10.5.30.10", "10.5.10.11", "tcp", "3306", "SRV-GLPI vers SRV-BDD : MariaDB (base de GLPI)") in p.flux
    assert not any(f[0] == "10.5.20.10" for f in p.flux)  # rien depuis la DMZ
    parefeu = next(c for c in comparer(deploye, p) if c.cible == "pare-feu")
    assert parefeu.possible and "11 ouvert(s), 0 fermé(s)" in parefeu.resume


def preparer_lab(tmp_path, monkeypatch):
    """Lab essai-web « déployé » (état et plan mémorisé), avec des rôles déjà appliqués."""
    from forgewright import lab
    from forgewright.coffre import Coffre
    from forgewright.config import Parametres
    monkeypatch.setenv("FORGEWRIGHT_RACINE", str(tmp_path / "ForgeWright"))
    params = Parametres.charger()
    params.initialiser()
    Coffre(params.coffre).creer("maitre-de-test-1")
    topo, deploye = plans()
    p = plan.planifier(topo)
    machines = {}
    for vm in p.vms:
        vmx = tmp_path / vm.nom / f"{vm.nom}.vmx"
        vmx.parent.mkdir(parents=True)
        vmx.write_text('memsize = "1024"\n', encoding="utf-8")
        machines[vm.nom] = {"vmx": str(vmx), "modele": vm.modele, "roles": []}
    machines["SRV-DC01"]["roles"] = ["ad-foret", "dns-lab", "ldaps", "annuaire"]
    machines["SRV-RP"]["roles"] = ["reverse-proxy"]
    machines["SRV-BDD"]["roles"] = ["domaine", "mariadb"]
    machines["SRV-GLPI"]["roles"] = ["domaine", "glpi"]
    lab.ecrire_etat(params, {"lab": p.lab, "machines": machines, "plan": deploye})
    lab.mot_de_passe_lab(params, "maitre-de-test-1", p.lab, True)
    return params, deploye


class VMwareEnregistreuse:
    def __init__(self):
        self.actions = []

    def executer_invite(self, vmx, *a, **k):
        self.actions.append(("executer", Path(vmx).stem, a[-1]))
        return True

    def arreter(self, vmx, force=False):
        self.actions.append(("arreter", Path(vmx).stem))

    def demarrer(self, vmx, interface=False):
        self.actions.append(("demarrer", Path(vmx).stem))

    @staticmethod
    def definir_guestinfo(vmx, valeurs):
        from forgewright.vmware import VMware
        VMware.definir_guestinfo(vmx, valeurs)

    def supprimer(self, vmx, racine_autorisee=None):
        self.actions.append(("supprimer", Path(vmx).stem))


def test_appliquer_deplacement_de_glpi(tmp_path, monkeypatch):
    import logging
    from forgewright import lab, modifications
    params, deploye = preparer_lab(tmp_path, monkeypatch)
    vm = VMwareEnregistreuse()
    roles_au_deploiement = {}
    monkeypatch.setattr(lab, "instantane", lambda *a, **k: 1.0)
    monkeypatch.setattr(lab, "supprimer_instantane", lambda *a, **k: None)
    monkeypatch.setattr(lab, "attendre_prets", lambda *a, **k: None)
    monkeypatch.setattr(lab, "verifier", lambda *a, **k: [{"attendu": True, "obtenu": True}])

    def deployer(params, journal, p, *a, **k):
        etat = lab.lire_etat(params, p.lab)
        roles_au_deploiement.update({n: list(m["roles"]) for n, m in etat["machines"].items()})
        etat["plan"] = modifications.resume_plan(p)
        lab.ecrire_etat(params, etat)

    monkeypatch.setattr(lab, "deployer", deployer)
    topo2, _ = charger(EXEMPLE.with_name("essai-web-modif.yml"))
    nombre = modifications.appliquer(params, logging.getLogger("t"), plan.planifier(topo2), EXEMPLE,
                                     "maitre-de-test-1", True, vmware=vm, afficher=lambda _: None)
    assert nombre == 3  # zone applis, déplacement de SRV-GLPI, flux du pare-feu
    assert vm.actions[:3] == [("executer", "SRV-GLPI", "/var/lib/forgewright/premier-demarrage.fait"),
                              ("arreter", "SRV-GLPI"), ("demarrer", "SRV-GLPI")]
    assert ("arreter", "FW-01") in vm.actions and ("demarrer", "FW-01") in vm.actions
    # Ce qui dépend de GLPI est rejoué : DNS, reverse proxy, droits MariaDB ; le reste est conservé.
    assert roles_au_deploiement["SRV-DC01"] == ["ad-foret", "ldaps", "annuaire"]
    assert roles_au_deploiement["SRV-RP"] == [] and roles_au_deploiement["SRV-BDD"] == ["domaine"]
    assert roles_au_deploiement["SRV-GLPI"] == ["domaine", "glpi"]
    etat = lab.lire_etat(params, "essai-web")
    assert etat["generation_pare_feu"] == 2 and etat["plan"]["vms"]["SRV-GLPI"]["zone"] == "applis"
    fw = Path(etat["machines"]["FW-01"]["vmx"]).read_text(encoding="utf-8")
    assert 'guestinfo.forgewright.generation = "2"' in fw and "10.5.30.10|7C10.5.10.1|7Ctcp|7C636" in fw
    # Ordre stable des cartes : admin garde la carte 3, la nouvelle zone applis prend la carte 4.
    assert etat["cartes_pare_feu"] == ["wan", "serveurs", "dmz", "admin", "applis"]
    assert 'ethernet4.pvnID' in fw and lab.adresse_mac("essai-web", "FW-01", 4) in fw.split("=applis=")[0].split(";")[-1]
    glpi = Path(etat["machines"]["SRV-GLPI"]["vmx"]).read_text(encoding="utf-8")
    assert 'guestinfo.forgewright.ip = "10.5.30.10/24"' in glpi


def test_appliquer_annule_si_la_verification_echoue(tmp_path, monkeypatch):
    import logging
    import pytest
    from forgewright import lab, modifications
    params, deploye = preparer_lab(tmp_path, monkeypatch)
    restaurations = []
    monkeypatch.setattr(lab, "instantane", lambda *a, **k: 1.0)
    monkeypatch.setattr(lab, "attendre_prets", lambda *a, **k: None)
    monkeypatch.setattr(lab, "deployer", lambda *a, **k: None)
    monkeypatch.setattr(lab, "verifier", lambda *a, **k: [{"attendu": True, "obtenu": False}])
    monkeypatch.setattr(lab, "restaurer", lambda params, l, nom, **k: restaurations.append(nom))
    monkeypatch.setattr(lab, "supprimer_instantane", lambda params, l, nom, **k: restaurations.append("suppression"))
    topo2, _ = charger(EXEMPLE.with_name("essai-web-modif.yml"))
    with pytest.raises(lab.ErreurLab, match="revenu à son état d'avant"):
        modifications.appliquer(params, logging.getLogger("t"), plan.planifier(topo2), EXEMPLE,
                                "maitre-de-test-1", True, vmware=VMwareEnregistreuse(), afficher=lambda _: None)
    assert restaurations[0].startswith("avant-") and restaurations[1] == "suppression"  # pas d'instantané orphelin
    assert lab.lire_etat(params, "essai-web")["plan"] == deploye  # le plan d'avant reste la référence


def test_passage_en_https_detaille_et_applicable():
    avant, erreurs = charger(EXEMPLE.with_name("essai-https.yml"))
    assert not erreurs
    apres, erreurs = charger(EXEMPLE.with_name("essai-https-modif.yml"))
    assert not erreurs
    changements = {c.cible: c for c in comparer(resume_plan(plan.planifier(avant)), plan.planifier(apres))}
    assert {"zone dmz", "SRV-RP", "publication glpi"} <= set(changements)
    assert all(c.possible for c in changements.values())
    publication = changements["publication glpi"]
    assert "glpi.https.internal" in publication.resume
    assert any("adresse publique" in a for a in publication.actions)
    # Une fois publié, rien de nouveau à publier.
    assert "publication glpi" not in {c.cible for c in comparer(resume_plan(plan.planifier(apres)),
                                                                plan.planifier(apres))}
