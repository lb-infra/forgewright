"""Un exercice entier, du sujet au retour en arrière, avec le même code sous VirtualBox et sous VMware."""
import base64
import re
import urllib.parse
from pathlib import Path

import pytest
from test_web import MAITRE, interface, lancements, poster, requete, virtualbox  # noqa: F401

from forgewright import assistant, projets, texte_md
from forgewright import entrainement as ent
from forgewright import lab as labs
from forgewright import plan as plans
from forgewright import virtualbox_lab as vl
from forgewright.modifications import resume_plan
from forgewright.topologie import charger


class Systeme:
    """Ce qui se passe dans SRV-GLPI : un service arrêté fait vraiment échouer les commandes qui en dépendent."""

    def __init__(self):
        self.pannes: set[str] = set()
        self.photo: dict[str, set[str]] = {}
        self.commandes: list[str] = []
        self.sans_effet = False

    def lancer(self, arguments) -> bool:
        commande = base64.b64decode(re.search(r"echo (\S+) \| base64 -d \| sudo -n bash", arguments[1]).group(1)).decode()
        self.commandes.append(commande)
        for service in ("apache2", "mariadb"):
            if commande == f"systemctl disable --now {service}":
                if not self.sans_effet:
                    self.pannes.add(service)
                return True
        if "Listen 8081" in commande:
            self.pannes.add("apache2")
            return True
        if "curl" in commande:
            return "apache2" not in self.pannes
        return not any(p in commande for p in self.pannes)


class FauxVBox:
    vboxmanage = "VBoxManage"

    def __init__(self, systeme):
        self.s, self.marche, self.actions = systeme, set(), []

    def vms(self): return ["x"]
    def en_marche(self): return list(self.marche)
    def demarrer(self, nom, visible=False): self.marche.add(nom)
    def arreter(self, nom, force=False, afficher=None): self.marche.discard(nom)
    def attendre_arret(self, *_, **__): pass
    def systeme_demarre(self, nom): return True
    def attendre_disponible(self, nom, delai=120, afficher=None): self.actions.append(("attendre", nom))
    def machine(self, nom): return {}
    def etat(self, nom): return "running" if nom in self.marche else "poweroff"
    def instantanes(self, nom): return list(self.s.photo)

    def prendre_instantane_eteinte(self, nom, etiquette):
        assert nom not in self.marche
        self.s.photo[etiquette] = set(self.s.pannes)

    def vbox(self, commande, nom, action, etiquette, *_, **__):
        assert commande == "snapshot"
        self.actions.append((action, etiquette))
        if action == "restore":
            self.s.pannes = set(self.s.photo[etiquette])
        elif action == "delete" and nom.endswith("SRV-GLPI"):
            self.s.photo.pop(etiquette, None)
        return ""

    def executer(self, nom, utilisateur, mdp, programme, *arguments, delai=0):
        assert nom in self.marche and utilisateur == "forgewright" and mdp
        return (0 if self.s.lancer(arguments) else 1), ""


class FauxVMware:
    def __init__(self, systeme):
        self.s, self.marche, self.actions = systeme, set(), []

    def en_marche(self): return list(self.marche)
    def demarrer(self, vmx, interface=False): self.marche.add(vmx)
    def lire_variable_invite(self, vmx, nom): return ""
    def instantanes(self, vmx): return [n for n in self.s.photo]
    def prendre_instantane(self, vmx, nom): self.s.photo[nom] = set(self.s.pannes)

    def restaurer_instantane(self, vmx, nom):
        self.actions.append(("restore", nom))
        self.s.pannes = set(self.s.photo[nom])

    def supprimer_instantane(self, vmx, nom): self.actions.append(("delete", nom))

    def executer_invite(self, vmx, utilisateur, mdp, programme, *arguments, delai=0):
        assert vmx in self.marche and utilisateur == "forgewright" and mdp
        return self.s.lancer(arguments)


@pytest.fixture(params=["virtualbox", "vmware"])
def poste(request, interface, virtualbox, monkeypatch):  # noqa: F811
    """(hyperviseur, faux hyperviseur, système simulé, plan, projet) : pare-feu + GLPI, les deux VM allumées."""
    h, params, systeme = request.param, interface.params, Systeme()
    monkeypatch.setattr("time.sleep", lambda _: None)
    monkeypatch.setattr(vl, "verifier_vmware_arrete", lambda: None)
    monkeypatch.setattr(vl.Veille, "passer", lambda self: set())
    fichier = assistant.ecrire(params, {
        "lab": "tp-glpi", "hyperviseur": h, "profil": "16go", "mode": "examen", "site": {"id": 2, "domaine": "tp.internal", "netbios": "TP"},
        "zones": {"serveurs": {"vlan": 10}}, "machines": [{"nom": "SRV-GLPI", "modele": "debian13", "zone": "serveurs", "ip": 10, "services": ["glpi"]}]})
    plan = plans.planifier(charger(fichier)[0])
    module = vl if h == "virtualbox" else labs
    outil = FauxVBox(systeme) if h == "virtualbox" else FauxVMware(systeme)
    machines = {}
    for vm in plan.vms:
        machines[vm.nom] = {"modele": vm.modele, "adresse": vm.cartes[0].adresse, "systeme": vl.systeme(vm.modele), "roles": []}
        if h == "virtualbox":
            machines[vm.nom]["vm"] = f"tp-glpi-{vm.nom}"
            outil.marche.add(f"tp-glpi-{vm.nom}")
        else:
            vmx = params.labs / "tp-glpi" / vm.nom / f"{vm.nom}.vmx"
            vmx.parent.mkdir(parents=True)
            vmx.write_text('memsize = "1024"\n')
            machines[vm.nom]["vmx"] = str(vmx)
            outil.marche.add(vmx)
    module.ecrire_etat(params, {"lab": "tp-glpi", "hyperviseur": h, "fichier": str(fichier), "segments": plan.segments, "machines": machines, "plan": resume_plan(plan)})
    ref = lambda m: m["vm"] if h == "virtualbox" else Path(m["vmx"])  # noqa: E731
    monkeypatch.setattr(module, "etat_lab", lambda params, nom, vbox=None, vmware=None: [
        {"nom": n, "modele": m["modele"], "adresse": m["adresse"], "vue": "", "existe": True, "allumee": ref(m) in outil.marche, "pret": True}
        for n, m in machines.items()])
    projet = projets.creer(params, "TP GLPI")
    projets.ranger(params, projets.cle_lab("tp-glpi"), projet)
    return h, outil, systeme, plan, projet, fichier


def commencer(interface, poste, **options):  # noqa: F811
    h, outil, _, plan, _, fichier = poste
    lignes = []
    sujet, session = ent.commencer(interface.params, h, plan, fichier, MAITRE, afficher=lignes.append, outil=outil, **options)
    return sujet, session, "\n".join(lignes)


def test_exercice_entier(interface, poste):  # noqa: F811
    h, outil, systeme, plan, projet, _ = poste
    params, page = interface.params, lambda suite="": requete(interface, f"/projet/{projet}/entrainement{suite}", cookie=interface.session)
    voir = page()[2]
    assert "Surprends-moi" in voir and "GLPI ne répond plus" in voir and "Passer GLPI en HTTPS" in voir and "un reverse proxy" in voir and "%" not in re.sub(r"<style.*?</style>", "", voir)
    assert ">S&#x27;entraîner</a>" in requete(interface, "/fragment/mes-vms", cookie=interface.session)[2]

    sujet, session, journal = commencer(interface, poste, identifiant="glpi-en-panne")
    description = ent.remplacer(sujet.pannes[session["variante"]]["description"], ent.contexte(plan))
    assert systeme.pannes and description not in journal   # la panne est là, et le journal ne la dit pas
    voir = page()[2]
    assert "en cours" in voir and "http://10.2.10.10" in voir and description not in voir and "Aide pas à pas" in voir
    assert "Entraînement en cours" in requete(interface, "/fragment/mes-vms", cookie=interface.session)[2]
    with pytest.raises(ent.ErreurEntrainement, match="déjà en cours"):
        commencer(interface, poste)

    resultats = ent.verifier(params, plan, session, MAITRE, lambda _: None, outil)
    assert not all(x["ok"] for x in resultats) and len(resultats) == 4
    voir = page()[2]
    assert "pas encore" in voir and "Voir la cause" in voir and description not in voir
    assert description not in page("/rapport")[2] and description in page("/rapport?cause=1")[2]
    assert description.split(" (")[0] in page("?cause=1")[2] and "Continuer à chercher" in voir and "en cours" in page("?vue=sujet")[2]

    systeme.pannes.clear()   # réparé
    assert all(x["ok"] for x in ent.verifier(params, plan, ent.lire_session(params, "tp-glpi", h), MAITRE, lambda _: None, outil))
    assert "4 sur 4" in page()[2] and description in page()[2].replace("&#x27;", "'")
    systeme.pannes.add("travail")
    ent.terminer(params, h, "tp-glpi", afficher=lambda _: None, outil=outil)
    assert not systeme.pannes and ent.lire_session(params, "tp-glpi", h) is None
    assert not ent._module(h).lire_etat(params, "tp-glpi")["instantanes"]
    faites = [a for a, _ in outil.actions]
    assert faites[:2] == ["restore"] * 2 and faites.count("delete") >= 2
    if h == "virtualbox":   # rien n'est effacé sur une VM qui vient de démarrer
        assert faites[2:4] == ["attendre"] * 2
    assert "4 tests sur 4" in page()[2]


def test_garder_son_travail(interface, poste):  # noqa: F811
    h, outil, systeme, *_ = poste
    commencer(interface, poste, identifiant="glpi-https")
    systeme.pannes.add("travail")
    ent.terminer(interface.params, h, "tp-glpi", garder=True, afficher=lambda _: None, outil=outil)
    assert "travail" in systeme.pannes and "restore" not in {a for a, _ in outil.actions} and not ent._module(h).lire_etat(interface.params, "tp-glpi")["instantanes"]


def test_preparation_ratee_remet_tout_en_place(interface, poste):  # noqa: F811
    h, outil, systeme, *_ = poste
    systeme.sans_effet = True
    with pytest.raises(ent.ErreurEntrainement, match="n'a pas produit d'effet"):
        for _ in range(40):   # jusqu'à tomber sur une panne de service
            commencer(interface, poste, identifiant="glpi-en-panne")
            ent.terminer(interface.params, h, "tp-glpi", afficher=lambda _: None, outil=outil)
    assert ent.lire_session(interface.params, "tp-glpi", h) is None
    assert not ent._module(h).lire_etat(interface.params, "tp-glpi")["instantanes"]


def test_vm_eteinte_dite_clairement(interface, poste):  # noqa: F811
    h, outil, _, plan, *_ = poste
    _, session, _ = commencer(interface, poste, identifiant="glpi-https")
    outil.marche.clear()
    with pytest.raises(ent.ErreurEntrainement, match="SRV-GLPI : VM éteinte"):
        ent.verifier(interface.params, plan, session, MAITRE, lambda _: None, outil)


def test_vm_eteintes_au_depart_sont_demarrees(interface, poste):  # noqa: F811
    _, outil, *_ = poste
    outil.marche.clear()
    commencer(interface, poste, identifiant="glpi-https")
    assert len(outil.marche) == 2


def test_mode_examen_et_temps(interface, poste):  # noqa: F811
    h, _, _, _, projet, _ = poste
    _, session, _ = commencer(interface, poste, identifiant="glpi-https", examen=True)
    chemin = f"/projet/{projet}/entrainement"
    voir = requete(interface, chemin, cookie=interface.session)[2]
    assert "Préparation, il te reste" in voir and "30 min" in voir and "Aide pas à pas" not in voir and "Pas d&#x27;aide" in voir.replace("Pas d'aide", "Pas d&#x27;aide")
    for minutes, attendu in ((60, "Réalisation, il te reste"), (150, "Temps de l'épreuve écoulé")):
        ent.ecrire_session(interface.params, "tp-glpi", {**session, "debut": session["debut"] - minutes * 60})
        assert attendu in requete(interface, chemin, cookie=interface.session)[2]


def test_preparation_coupee_se_rattrape(interface, poste):  # noqa: F811
    *_, projet, _ = poste
    _, session, _ = commencer(interface, poste, identifiant="glpi-https")
    ent.ecrire_session(interface.params, "tp-glpi", {**session, "preparation": True})
    voir = requete(interface, f"/projet/{projet}/entrainement", cookie=interface.session)[2]
    assert "à reprendre" in voir and "Terminer et remettre en place" in voir


def test_actions_de_l_interface(interface, poste, lancements):  # noqa: F811
    h, _, _, _, projet, fichier = poste
    base = f"/projet/{projet}/entrainement"
    assert poster(interface, f"{base}/verifier")[0] == 400   # rien en cours
    assert poster(interface, f"{base}/commencer", urllib.parse.urlencode({"sujet": "../x"}))[0] == 400
    assert poster(interface, f"{base}/commencer", urllib.parse.urlencode({"type": "depannage", "examen": "1"}))[0] == 200
    assert lancements[-1] == (["entrainement", "demarrer", str(fichier), "--hyperviseur", h, "--type", "depannage", "--examen"], True)
    page = requete(interface, base, cookie=interface.session)[2]
    assert "data-tache=" in page and "s'affichera tout seul" in page
    interface.taches.clear()
    ent.ecrire_session(interface.params, "tp-glpi", {"sujet": "glpi-https", "variante": None, "debut": 0, "topologie": str(fichier), "examen": False, "hyperviseur": h})
    for chemin in (f"/projet/{projet}/revenir", f"/projet/{projet}/poser-depart", f"/lab/{h}/tp-glpi/vm/SRV-GLPI/supprimer"):
        statut, _, corps = poster(interface, chemin, f"confirmer={projet}")
        assert statut == 400 and "entraînement est en cours" in corps, chemin
    assert poster(interface, f"{base}/verifier")[0] == 200
    assert lancements[-1] == (["entrainement", "recette", "tp-glpi", "--discret"], True)


def test_rendu_des_procedures(interface, poste):  # noqa: F811
    plan = poste[3]
    for sujet in ent.sujets_possibles(plan):
        page = texte_md.rendre(ent.procedure(sujet.id, ent.contexte(plan)))
        assert "```" not in page and "**" not in page and "<table>" in page and page.count("<pre") == page.count("</pre>")
    assert "&lt;script&gt;" in texte_md.rendre("<script> `<b>`") and "<script>" not in texte_md.rendre("| <script> |\n| --- |\n| x |")
