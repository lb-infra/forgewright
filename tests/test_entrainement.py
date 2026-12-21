import base64
import random
import re
from pathlib import Path

import pytest

from forgewright import entrainement as ent
from forgewright.plan import planifier
from forgewright.topologie import charger

EXEMPLES = Path(__file__).parent.parent / "src" / "forgewright" / "exemples"


def _plan(nom="essai-web.yml"):
    return planifier(charger(EXEMPLES / nom)[0])


class Invite:
    """Fausse VMware : décode et garde les commandes reçues ; réussit sauf si la commande contient « echec »
    ou figure dans « en_panne » (contrôle d'une panne qui a bien pris)."""
    def __init__(self, en_panne=()):
        self.commandes, self.en_panne = [], set(en_panne)

    def executer_invite(self, vmx, utilisateur, mdp, programme, *arguments, delai=60):
        if programme == "/bin/bash":
            code = re.search(r"echo (\S+) \| base64 -d \| sudo -n bash", arguments[1]).group(1)
            commande = base64.b64decode(code).decode("utf-8")
        else:
            commande = base64.b64decode(arguments[-1]).decode("utf-16-le")
        self.commandes.append((Path(vmx).stem, utilisateur, commande))
        return "echec" not in commande and commande not in self.en_panne


def _etat(plan):
    return {"machines": {vm.nom: {"vmx": f"C:/labs/{vm.nom}.vmx"} for vm in plan.vms}}


def test_catalogue_valide_et_variables_connues():
    plan = _plan()
    valeurs = ent.contexte(plan)
    for sujet in ent.catalogue():
        assert sujet.recette, sujet.id
        textes = [sujet.titre, sujet.circonstances, *sujet.specifications, *sujet.questions]
        textes += [t["nom"] for t in sujet.recette] + [p["description"] for p in sujet.pannes]
        for texte in textes:
            inconnues = set(ent.VARIABLE.findall(texte)) - set(valeurs)
            assert not inconnues, (sujet.id, inconnues)


def test_sujets_adaptes_au_lab():
    complet = {s.id for s in ent.sujets_possibles(_plan())}
    assert {"glpi-inaccessible", "session-linux", "nouvel-arrivant", "politique-admins", "sauvegarde-glpi"} <= complet
    seul_dc = {s.id for s in ent.sujets_possibles(_plan("tp-ad-glpi.yml"), "depannage")}
    assert all(s in complet for s in seul_dc)


def test_variante_de_panne_compatible_seulement():
    plan = _plan()
    plan.bdd = None  # sans serveur de bases, la panne MariaDB ne peut pas être tirée
    for graine in range(30):
        sujet, variante = ent.choisir(plan, "glpi-inaccessible", hasard=random.Random(graine))
        assert "necessite" not in sujet.pannes[variante]


def test_remplacement_laisse_les_pourcents_du_shell():
    assert ent.remplacer("date +%s et %glpi%", {"glpi": "SRV-GLPI"}) == "date +%s et SRV-GLPI"


def test_injection_et_recette_dans_les_machines():
    plan = _plan()
    invite, etat = Invite(en_panne={"curl -fsS -o /dev/null http://localhost/"}), _etat(plan)
    valeurs = ent.contexte(plan)
    sujet = ent.sujet_par_id("glpi-inaccessible")
    ent.injecter(invite, plan, etat, "Lab1234!", sujet, 0, valeurs)
    assert invite.commandes[0] == ("SRV-GLPI", "forgewright", "systemctl disable --now apache2")
    invite.en_panne.clear()  # le candidat a réparé
    resultats = ent.recette(invite, plan, etat, "Lab1234!", sujet, valeurs, https=lambda s: "200 OK",
                            afficher=lambda _: None)
    assert all(r["ok"] for r in resultats) and len(resultats) == 5
    assert any("/dev/tcp/10.5.10.11/3306" in c for _, _, c in invite.commandes)


def test_commandes_windows_avec_le_compte_du_domaine():
    plan = _plan()
    invite = Invite()
    sujet = ent.sujet_par_id("politique-admins")
    resultats = ent.recette(invite, plan, _etat(plan), "Lab1234!", sujet, ent.contexte(plan), afficher=lambda _: None)
    assert len(resultats) == 3
    assert {u for _, u, _ in invite.commandes} == {"ESSAI\\Administrateur"}
    assert any("Get-ADFineGrainedPasswordPolicy" in c for _, _, c in invite.commandes)


def test_echec_https_compte_comme_manquant():
    plan = _plan()
    sujet = ent.sujet_par_id("glpi-inaccessible")
    resultats = ent.recette(Invite(), plan, _etat(plan), "x", sujet, ent.contexte(plan),
                            https=lambda s: "échec : délai dépassé", afficher=lambda _: None)
    assert resultats[0] == {"test": "GLPI accessible en HTTPS depuis le PC", "ok": False,
                            "detail": "échec : délai dépassé"}


def test_phases_et_rapport():
    assert ent.phase(10)[0].startswith("Préparation") and ent.phase(10)[1] == 20
    assert ent.phase(60)[0].startswith("Réalisation")
    assert ent.phase(200) == ("Temps de l'épreuve écoulé", 0.0)
    plan = _plan()
    sujet = ent.sujet_par_id("session-linux")
    valeurs = ent.contexte(plan)
    texte = ent.rapport(plan, sujet, {"debut": 0, "variante": 1},
                        [{"test": "Lien avec le domaine valide", "ok": False, "detail": "SRV-GLPI"}], valeurs)
    assert "service SSSD arrêté et désactivé au démarrage sur SRV-GLPI" in texte
    assert "**manquant**" in texte and "Rapport de test à compléter" in texte
    assert "Lab1234" not in texte


def test_sujet_inconnu_ou_impossible():
    with pytest.raises(ent.ErreurEntrainement):
        ent.choisir(_plan(), "inconnu")
    plan = _plan()
    plan.bdd = None
    plan.vms = [vm for vm in plan.vms if "glpi" not in vm.services]
    with pytest.raises(ent.ErreurEntrainement):
        ent.choisir(plan, "sauvegarde-glpi")


def test_panne_sans_effet_annule_l_exercice():
    plan = _plan()
    sujet = ent.sujet_par_id("session-linux")
    with pytest.raises(ent.ErreurEntrainement, match="n'a pas produit d'effet"):
        ent.injecter(Invite(), plan, _etat(plan), "x", sujet, 1, ent.contexte(plan))


def test_chaque_panne_a_un_controle():
    for sujet in ent.catalogue():
        for panne in sujet.pannes:
            assert panne.get("controle"), (sujet.id, panne["description"])


def test_chaque_sujet_a_sa_procedure_sans_variable_inconnue():
    plan = _plan()
    valeurs = ent.contexte(plan)
    for sujet in ent.catalogue():
        texte = ent.procedure(sujet.id, valeurs)
        inconnues = set(ent.VARIABLE.findall(texte)) - set(valeurs)
        assert not inconnues, (sujet.id, inconnues)
        assert "–" not in texte and "—" not in texte


def test_procedure_de_depannage_ne_revele_pas_la_panne():
    plan = _plan()
    valeurs = ent.contexte(plan)
    for sujet in ent.catalogue():
        if sujet.type != "depannage":
            continue
        texte = ent.procedure(sujet.id, valeurs)
        for panne in sujet.pannes:
            assert ent.remplacer(panne["description"], valeurs) not in texte
            for action in panne["actions"]:
                assert ent.remplacer(action["commande"], valeurs) not in texte


def test_procedure_remplace_les_valeurs_du_lab():
    texte = ent.procedure("nouvel-arrivant", ent.contexte(_plan()))
    assert "OU=Informatique,OU=Utilisateurs,OU=ESSAI,DC=essai,DC=internal" in texte
