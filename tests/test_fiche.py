from pathlib import Path

from forgewright import fiche
from forgewright.plan import planifier
from forgewright.topologie import charger

EXEMPLES = Path(__file__).parent.parent / "src" / "forgewright" / "exemples"


def _plan(nom="essai-web.yml"):
    return planifier(charger(EXEMPLES / nom)[0])


def _fiche(plan, nom):
    return next(f for f in fiche.fiches(plan) if f.nom == nom)


def test_une_fiche_par_machine_pare_feu_en_premier():
    plan = _plan()
    noms = [f.nom for f in fiche.fiches(plan)]
    assert noms == [vm.nom for vm in plan.vms] and noms[0] == "FW-01"


def test_glpi_comptes_et_flux():
    plan = _plan()
    glpi = _fiche(plan, "SRV-GLPI")
    cles = {a.identifiant: a.cle for a in glpi.acces}
    assert cles["glpi"] == "labs/essai-web/admin"
    assert cles["svc-glpi"] == "labs/essai-web/svc-glpi"
    assert any("glpi.essai.internal" in s for s in glpi.services)


def test_flux_vus_des_deux_cotes():
    plan = _plan("essai-web-modif.yml")
    glpi, bdd = _fiche(plan, "SRV-GLPI"), _fiche(plan, "SRV-BDD")
    assert any(l.startswith("vers SRV-BDD") and "3306" in l for l in glpi.flux_sortants)
    assert any(l.startswith("depuis SRV-RP") and "80/tcp" in l for l in glpi.flux_entrants)
    assert any(l.startswith("depuis SRV-GLPI") and "3306" in l for l in bdd.flux_entrants)
    assert any("VLAN 30" in l for l in glpi.reseau)


def test_mots_de_passe_masques_par_defaut_et_lus_a_la_demande():
    plan = _plan()
    glpi = _fiche(plan, "SRV-GLPI")
    masque = "\n".join(fiche.texte(glpi))
    assert fiche.MASQUE in masque
    secrets = {"labs/essai-web/admin": "Lab1234!", "labs/essai-web/svc-glpi": "s3cret"}
    affiche = "\n".join(fiche.texte(glpi, secrets))
    assert "Lab1234!" in affiche and "s3cret" in affiche and fiche.MASQUE not in affiche


def test_markdown_sans_aucun_secret():
    plan = _plan()
    texte = fiche.markdown(plan, fiche.fiches(plan))
    assert "## SRV-DC01" in texte and "coffre : `labs/essai-web/admin`" in texte
    assert "Lab" not in texte.replace("# Lab essai-web", "")
