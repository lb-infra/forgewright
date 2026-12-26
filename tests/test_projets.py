"""Projets : rangement des infras et des VM, actions sur tout un projet, point de départ, schéma réseau."""

import xml.etree.ElementTree as ET

import pytest

from forgewright import adoption, assistant, projets, schema, seance
from forgewright import plan as plans
from forgewright import virtualbox_lab as vl
from forgewright.config import Parametres
from forgewright.modifications import resume_plan
from forgewright.topologie import charger


@pytest.fixture
def params(tmp_path, monkeypatch):
    monkeypatch.setenv("FORGEWRIGHT_RACINE", str(tmp_path / "ForgeWright"))
    p = Parametres.charger()
    p.initialiser()
    return p


def infra(params, nom, machines, zones=None, site=1):
    donnees = {"lab": nom, "hyperviseur": "virtualbox", "profil": "16go", "mode": "examen",
               "site": {"id": site, "domaine": f"{nom}.internal", "netbios": "LAB"}, "machines": machines}
    donnees.update({"zones": zones} if zones else {"pare-feu": {"type": "aucun"}})
    fichier = assistant.ecrire(params, donnees)
    plan = plans.planifier(charger(fichier)[0])
    vl.ecrire_etat(params, {"lab": nom, "hyperviseur": "virtualbox", "fichier": str(fichier), "segments": plan.segments, "plan": resume_plan(plan),
                            "machines": {v.nom: {"vm": vl.nom_vm(nom, v.nom), "modele": v.modele, "adresse": v.cartes[0].adresse,
                                                 "roles": ["glpi"] if "glpi" in v.services else []} for v in plan.vms}})


GLPI = {"nom": "SRV-GLPI", "modele": "debian13", "zone": "serveurs", "ip": 10, "services": ["glpi"]}
SEULE = {"nom": "SRV-A", "modele": "debian13", "zone": "nat", "ip": "dhcp"}
ZONES = {"serveurs": {"vlan": 10}, "admin": {"vlan": 99}}


def test_infras_deja_la_rangees_toutes_seules(params):
    infra(params, "test-assistant", [GLPI], ZONES)
    infra(params, "srv-a", [SEULE])
    adoption._ecrire(params, [{"hyperviseur": "vmware", "ref": "r1", "nom": "R1", "groupe": "TP Routage"},
                              {"hyperviseur": "vmware", "ref": "k", "nom": "Kali", "groupe": ""}])
    dedans = projets.contenu(params, "test-assistant")
    assert [l["nom"] for l in dedans["labs"]] == ["test-assistant"]
    assert [p["nom"] for p in projets.liste(params)] == ["test-assistant", "TP Routage"]
    sans = projets.contenu(params, projets.SANS)
    assert [l["nom"] for l in sans["labs"]] == ["srv-a"] and [v["nom"] for v in sans["adoptees"]] == ["Kali"]
    projets.supprimer(params, "test-assistant")   # les VM restent, et leur projet ne revient pas tout seul
    assert {l["nom"] for l in projets.contenu(params, projets.SANS)["labs"]} == {"srv-a", "test-assistant"}
    assert len(projets.liste(params)) == 1


def test_noms_et_deplacements(params):
    a = projets.creer(params, "Épreuve E6")
    b = projets.creer(params, "  TP   GLPI ")
    assert a == "epreuve-e6" and projets.nom(params, b) == "TP GLPI" and projets.par_nom(params, "epreuve e6") == a
    for mauvais in ("", "!!!", "épreuve e6", "Sans projet", "x" * 41):
        with pytest.raises(ValueError):
            projets.creer(params, mauvais)
    projets.renommer(params, a, "ÉPREUVE E6")
    infra(params, "un", [GLPI], ZONES, 1)
    infra(params, "deux", [GLPI], ZONES, 2)
    infra(params, "srv-glpi", [{**SEULE, "nom": "SRV-GLPI"}])
    projets.synchroniser(params, __import__("forgewright.catalogue", fromlist=["x"]).labs(params))
    projets.deplacer(params, "lab:un", a)
    with pytest.raises(ValueError, match="déjà son pare-feu"):
        projets.deplacer(params, "lab:deux", a)
    with pytest.raises(ValueError, match="SRV-GLPI"):
        projets.deplacer(params, "lab:srv-glpi", a)
    projets.deplacer(params, "lab:srv-glpi", b)
    with pytest.raises(ValueError):
        projets.deplacer(params, "lab:inconnue", a)
    projets.noter_volet(params, a, True)
    projets.noter_volet(params, a, True)
    assert projets.ouverts(params) >= {a}
    projets.noter_volet(params, a, False)
    assert a not in projets.ouverts(params)


def test_fichier_abime_sans_gravite(params):
    (params.racine / projets.FICHIER).write_text("{pas du json", encoding="utf-8")
    assert projets.liste(params) == [] and projets.creer(params, "TP") == "tp"


class FauxVBox:
    """VirtualBox simulé : VM en marche et instantanés par VM."""
    parc: dict = {}
    panne = ""

    def vms(self):
        return dict.fromkeys(self.parc, "u")

    def en_marche(self):
        return [n for n, v in self.parc.items() if v["on"]]

    def machine(self, nom):
        return {"memory": "1024"}

    def instantanes(self, nom):
        return list(self.parc[nom]["photos"])

    def prendre_instantane_eteinte(self, nom, etiquette):
        assert not self.parc[nom]["on"]   # jamais à chaud
        self.vbox("snapshot", nom, "take", etiquette)

    def arreter(self, nom, force=False, afficher=None):
        self.parc[nom]["on"] = False

    def attendre_arret(self, *_, **__):
        pass

    def demarrer(self, nom, visible=False):
        self.parc[nom]["on"] = True

    def vbox(self, commande, nom, action, etiquette, *options, **_):
        assert commande == "snapshot"
        photos = self.parc[nom]["photos"]
        if action == "take":
            if nom == self.panne:
                raise RuntimeError("disque plein")
            photos.append(etiquette)
        elif action == "restore":
            assert etiquette in photos and not self.parc[nom]["on"]
            self.parc[nom]["retour"] = etiquette
        elif action == "delete":
            photos.remove(etiquette)


@pytest.fixture
def vbox(params, monkeypatch):
    infra(params, "tp", [GLPI], ZONES)
    monkeypatch.setattr(FauxVBox, "parc", {n: {"on": True, "photos": []} for n in ("tp-FW-01", "tp-SRV-GLPI")})
    monkeypatch.setattr(FauxVBox, "panne", "")
    monkeypatch.setattr(vl, "VirtualBox", FauxVBox)
    monkeypatch.setattr(vl, "verifier_vmware_arrete", lambda: None)
    return FauxVBox


def test_point_de_depart(params, vbox):
    dedans = projets.contenu(params, "tp")
    with pytest.raises(seance.ErreurSeance, match="aucun point de départ"):
        seance.revenir(params, dedans, lambda _: None)
    seance.poser_depart(params, "virtualbox", "tp", lambda _: None)
    premier = vl.lire_etat(params, "tp")["depart"]
    assert all(v["photos"] == [premier] for v in vbox.parc.values()) and seance.depart(params, "virtualbox", "tp")
    etat = vl.lire_etat(params, "tp")
    etat["machines"]["SRV-GLPI"]["roles"] = ["glpi", "nextcloud"]
    vl.ecrire_etat(params, etat)
    assert seance.revenir(params, dedans, lambda _: None) == 1
    assert all(v["retour"] == premier and v["on"] for v in vbox.parc.values())
    assert vl.lire_etat(params, "tp")["machines"]["SRV-GLPI"]["roles"] == ["glpi"]


def test_depart_pris_avant_un_ajout_ne_compte_plus(params, vbox):
    seance.poser_depart(params, "virtualbox", "tp", lambda _: None)
    assert all(v["on"] for v in vbox.parc.values())   # rallumées après la photo
    vbox.parc["tp-FW-01"]["photos"].append("depart-interrompu")
    etat = vl.lire_etat(params, "tp")
    etat["machines"]["SRV-B"] = {"vm": "tp-SRV-B", "modele": "debian13", "adresse": "dhcp"}
    vl.ecrire_etat(params, etat)
    vbox.parc["tp-SRV-B"] = {"on": False, "photos": []}
    assert not seance.depart(params, "virtualbox", "tp")
    seance.poser_depart(params, "virtualbox", "tp", lambda _: None)
    nouveau = vl.lire_etat(params, "tp")["depart"]
    assert seance.depart(params, "virtualbox", "tp") and all(v["photos"] == [nouveau] for v in vbox.parc.values())   # restes effacés
    assert not vbox.parc["tp-SRV-B"]["on"]   # éteinte avant, éteinte après


def test_nouveau_depart_rate_garde_l_ancien(params, vbox, monkeypatch):
    seance.poser_depart(params, "virtualbox", "tp", lambda _: None)
    premier = vl.lire_etat(params, "tp")["depart"]
    vbox.panne = "tp-SRV-GLPI"
    suivant = iter(("0101-000001", "0101-000002"))

    class Horloge(seance.datetime):
        @classmethod
        def now(cls, tz=None):
            class D(str):
                def __format__(self, _):
                    return str(self)
            return D(next(suivant))
    monkeypatch.setattr(seance, "datetime", Horloge)
    with pytest.raises(RuntimeError):
        seance.poser_depart(params, "virtualbox", "tp", lambda _: None)
    assert vl.lire_etat(params, "tp")["depart"] == premier and all(v["photos"] == [premier] for v in vbox.parc.values())
    vbox.panne = ""
    seance.poser_depart(params, "virtualbox", "tp", lambda _: None)
    assert all(v["photos"] == ["depart-0101-000002"] for v in vbox.parc.values())   # l'ancien n'est effacé qu'après


def test_tout_arreter_continue_malgre_un_echec(params, vbox, monkeypatch):
    from forgewright import actions_vm

    adoption._ecrire(params, [{"hyperviseur": "virtualbox", "ref": r, "nom": r.upper(), "groupe": ""} for r in ("r1", "r2", "r3")])
    monkeypatch.setattr(adoption, "inventaire", lambda p, h: [{"ref": "r1", "allumee": True}, {"ref": "r2", "allumee": False}, {"ref": "r3", "allumee": True}])
    monkeypatch.setattr(actions_vm, "trouver", lambda p, lab, ref: ref)
    vus = []

    def arreter(ref, afficher):
        vus.append(ref)
        if ref == "r1":
            raise RuntimeError("muette")
    monkeypatch.setattr(actions_vm, "arreter", arreter)
    with pytest.raises(seance.ErreurSeance, match="R1 : muette"):
        seance.arreter(params, seance.tout(params), lambda _: None)
    assert vus == ["r1", "r3"] and not any(v["on"] for v in vbox.parc.values())   # r2 est déjà éteinte : pas touchée


def test_schema(params):
    infra(params, "tp", [GLPI, {"nom": "SRV-DC01", "modele": "winserver2025-core", "zone": "serveurs", "ip": 1, "roles": ["ad-foret", "dns"]}], ZONES)
    infra(params, "srv-a", [SEULE])
    projets.synchroniser(params, __import__("forgewright.catalogue", fromlist=["x"]).labs(params))
    projets.deplacer(params, "lab:srv-a", "tp")
    adoption._ecrire(params, [{"hyperviseur": "vmware", "ref": "r", "nom": "<R&1>", "groupe": ""}])
    projets.ranger(params, "vm:vmware:r", "tp")
    reseaux, illisibles = schema.reseaux(params, projets.contenu(params, "tp"))
    dessin = schema.dessiner("TP <1>", reseaux)
    ET.fromstring(dessin)   # XML valide, texte échappé
    assert not illisibles and "<R&1>" not in dessin
    for attendu in ("FW-01", "Zone serveurs", "10.1.10.0/24, passerelle 10.1.10.254", "SRV-GLPI", "10.1.10.10", "Active Directory", "SRV-A", "NAT"):
        assert attendu in dessin, attendu
    ET.fromstring(schema.dessiner("Vide", []))


def test_point_de_depart_sous_vmware(params, monkeypatch):
    from forgewright import lab

    dossier = lab.dossier_lab(params, "tp")
    vmx = {n: dossier / n / f"{n}.vmx" for n in ("SRV-A", "LIBRE")}
    for v in vmx.values():
        v.parent.mkdir(parents=True)
        v.write_text('memsize = "1024"\n', encoding="utf-8")
    lab.ecrire_etat(params, {"lab": "tp", "machines": {n: {"vmx": str(v), "modele": "libre" if n == "LIBRE" else "debian13", "adresse": "dhcp"}
                                                       for n, v in vmx.items()}})
    photos, retours = {v: [] for v in vmx.values()}, []

    class FauxVMware:
        en_marche = lambda self: list(vmx.values())  # noqa: E731
        demarrer = lambda self, v, interface=False: None  # noqa: E731
        instantanes = lambda self, v: photos[v]  # noqa: E731
        prendre_instantane = lambda self, v, n: photos[v].append(n)  # noqa: E731
        supprimer_instantane = lambda self, v, n: photos[v].remove(n)  # noqa: E731
        restaurer_instantane = lambda self, v, n: retours.append((v.stem, n))  # noqa: E731
    monkeypatch.setattr(lab, "VMware", FauxVMware)
    seance.poser_depart(params, "vmware", "tp", lambda _: None, automatique=True)
    nom = "forgewright-" + lab.lire_etat(params, "tp")["depart"]
    assert photos[vmx["SRV-A"]] == [nom] and photos[vmx["LIBRE"]] == []   # système pas encore installé : pas de photo vide
    seance.revenir(params, projets.contenu(params, "tp"), lambda _: None)
    assert retours == [("SRV-A", nom)]


def test_notes_de_release_avec_les_versions_non_publiees():
    import subprocess
    import sys
    from pathlib import Path
    racine = Path(__file__).resolve().parent.parent
    notes = subprocess.run([sys.executable, "-X", "utf8", str(racine / "outils" / "notes_version.py"), "2.6.8"],
                           capture_output=True, encoding="utf-8", check=True).stdout
    assert "### 2.6.7" in notes and "### 2.4.0" in notes and "2.3.0 - 21/12" not in notes and "non publiée" not in notes
