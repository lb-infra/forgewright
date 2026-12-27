"""Mode entraînement E6 : rejouer l'épreuve pratique sur un lab déployé, sous VirtualBox ou VMware.

Déroulé (calqué sur l'épreuve E6 SISR, annexe VII session 2026) :
1. `demarrer` : instantané du lab, sujet tiré au sort parmi ceux que le lab permet, panne injectée
   discrètement pour un dépannage, puis affichage de l'expression des besoins et du minutage ;
2. `etat` : phase en cours et temps restant ; pendant l'entretien, les questions probables ;
3. `recette` : tests automatiques du sujet, cause de la panne révélée, rapport Markdown avec
   les questions d'explicitation et un modèle de rapport de test à compléter ;
4. `terminer` : retour à l'instantané pour recommencer (ou conservation du travail).

Un sujet est un fichier YAML de gabarits/sujets. Les variables %nom% y sont remplacées par les
valeurs du lab (contexte()) ; un sujet, une variante de panne ou un test qui « nécessite » une
variable absente du lab est écarté, ce qui adapte le catalogue à chaque topologie.

Un seul code pour les deux hyperviseurs : les modules lab (VMware) et virtualbox_lab ont les mêmes fonctions
d'instantané, et InviteVirtualBox donne à VirtualBox la même méthode que VMware pour agir dans une machine.
"""

from __future__ import annotations

import base64
import json
import random
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import yaml

from forgewright.config import Parametres
from forgewright.modeles import DOSSIER_GABARITS
from forgewright.modeles import CATALOGUE, systeme_de  # noqa: E402
from forgewright.plan import Plan, VMPlanifiee

DOSSIER_SUJETS = DOSSIER_GABARITS / "sujets"
DOSSIER_PROCEDURES = DOSSIER_GABARITS / "procedures"
INSTANTANE = "entrainement"
TYPES = {"evolution": "Évolution", "modification": "Modification", "depannage": "Dépannage"}
VARIABLE = re.compile(r"%([a-z_]{2,})%")  # 2 lettres au moins : le %m% de « date +%Y%m%d » n'est pas une variable
POWERSHELL = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"

# Phases de l'épreuve E6 SISR (minutes depuis le début)
PHASES = [
    ("Préparation : analyse de l'expression des besoins", 0, 30),
    ("Entretien sur la démarche envisagée", 30, 50),
    ("Réalisation seul (1 h, plus 10 min en cas d'aléa)", 50, 120),
    ("Recette et explicitation", 120, 140),
]


class ErreurEntrainement(Exception):
    pass


@dataclass
class Sujet:
    id: str
    type: str
    titre: str
    circonstances: str
    specifications: list[str]
    necessite: list[str] = field(default_factory=list)
    exclut: list[str] = field(default_factory=list)   # sans intérêt si le lab a déjà cette fonction
    documents: list[str] = field(default_factory=list)
    production: list[str] = field(default_factory=list)
    documentation: list[str] = field(default_factory=list)
    questions: list[str] = field(default_factory=list)
    pannes: list[dict] = field(default_factory=list)
    recette: list[dict] = field(default_factory=list)


def catalogue(dossier: Path = DOSSIER_SUJETS) -> list[Sujet]:
    sujets = []
    for fichier in sorted(dossier.glob("*.yml")):
        donnees = yaml.safe_load(fichier.read_text(encoding="utf-8"))
        sujet = Sujet(**donnees)
        if sujet.type not in TYPES:
            raise ErreurEntrainement(f"{fichier.name} : type « {sujet.type} » inconnu ({', '.join(TYPES)}).")
        if sujet.type == "depannage" and not sujet.pannes:
            raise ErreurEntrainement(f"{fichier.name} : un dépannage doit décrire au moins une panne.")
        sujets.append(sujet)
    return sujets


def _ip(vm: VMPlanifiee | None) -> str:
    return vm.cartes[0].adresse.split("/")[0] if vm and vm.cartes[0].adresse != "dhcp" else ""


def contexte(plan: Plan, debut: float | None = None, port_https: int = 443) -> dict[str, str]:
    """Valeurs du lab utilisables dans les sujets. Une variable absente = fonction absente du lab."""
    machines = [vm for vm in plan.vms if vm.modele != "opnsense" and vm.cartes[0].adresse != "dhcp"]
    systeme = lambda vm: systeme_de(vm.modele) if vm.modele in CATALOGUE else ""  # noqa: E731
    dc = next((vm for vm in machines if "ad-foret" in vm.roles), None)
    glpi = next((vm for vm in machines if "glpi" in vm.services), None)
    proxy = next((vm for vm in machines if "reverse-proxy" in vm.services), None)
    bdd = next((vm for vm in machines if plan.bdd and vm.nom == plan.bdd[0]), None)
    membres = [vm for vm in machines if vm.domaine and systeme(vm) == "linux"]
    membre = next((vm for vm in membres if "glpi" in vm.services), membres[0] if membres else None)
    valeurs = {"lab": plan.lab, "debut": str(int(debut or time.time())), "heure_hote": str(int(time.time())),
               "port_https": "" if port_https == 443 else f":{port_https}"}   # VirtualBox : redirigé, parfois sur 8443
    if plan.domaine:
        valeurs.update(domaine=plan.domaine, netbios=plan.netbios,
                       base_dn=",".join(f"DC={p}" for p in plan.domaine.split(".")))
    for cle, vm in (("dc", dc), ("glpi", glpi), ("proxy", proxy), ("bdd", bdd), ("membre_linux", membre)):
        if vm:
            valeurs[cle], valeurs[f"ip_{cle}"] = vm.nom, _ip(vm)
    serveur_bdd = bdd or glpi
    if serveur_bdd:
        valeurs["serveur_bdd"] = serveur_bdd.nom
    if glpi and not bdd:
        valeurs["bdd_locale"] = glpi.nom
    linux = glpi or next((vm for vm in machines if systeme(vm) == "linux" and vm.passerelle), None)
    if linux and linux.passerelle:
        valeurs.update(linux=linux.nom, ip_linux=_ip(linux), passerelle_linux=linux.passerelle.split("/")[0],
                       ip_libre=".".join(_ip(linux).split(".")[:3] + ["253"]))   # adresse qui ne répondra jamais
    if dc and plan.domaine:
        valeurs["dc_fqdn"] = f"{dc.nom.lower()}.{plan.domaine}"
    if membre:
        # Adresse libre du réseau de la machine : un DNS qui ne répondra jamais
        valeurs["ip_dns_fausse"] = ".".join(_ip(membre).split(".")[:3] + ["253"])
    if plan.comptes:
        services = [c.service for c in plan.comptes]
        valeurs["annuaire"] = "oui"
        valeurs["service"] = "Informatique" if "Informatique" in services else max(set(services), key=services.count)
        valeurs["utilisateur"] = plan.comptes[0].identifiant
    return valeurs


def remplacer(texte: str, valeurs: dict[str, str]) -> str:
    """Remplace les %variables% connues ; le reste (%s de date, %u de sssd...) est laissé tel quel."""
    return VARIABLE.sub(lambda m: valeurs.get(m.group(1), m.group(0)), texte)


def compatible(element: dict | Sujet, valeurs: dict[str, str]) -> bool:
    necessite = element.necessite if isinstance(element, Sujet) else element.get("necessite", [])
    machines = [] if isinstance(element, Sujet) else [a["machine"] for a in element.get("actions", [])]
    if not isinstance(element, Sujet) and element.get("controle"):
        machines.append(element["controle"]["machine"])
    if not isinstance(element, Sujet) and element.get("machine"):
        machines.append(element["machine"])
    if isinstance(element, Sujet) and any(cle in valeurs for cle in element.exclut):
        return False
    return all(cle in valeurs for cle in list(necessite) + machines)


MANQUES = {"glpi": "GLPI", "proxy": "un reverse proxy", "bdd": "une MariaDB à part", "dc": "un Active Directory",
           "membre_linux": "une Debian jointe au domaine", "annuaire": "des utilisateurs dans l'annuaire (fichier CSV)",
           "linux": "une Debian dans une zone du pare-feu", "passerelle_linux": "un pare-feu", "serveur_bdd": "une base MariaDB"}


def manque(sujet: Sujet, valeurs: dict[str, str]) -> str:
    """Pourquoi ce sujet n'est pas possible sur ce lab, en clair."""
    if any(cle in valeurs for cle in sujet.exclut):
        return "déjà fait par le reverse proxy de ce projet"
    absents = [MANQUES.get(cle, cle) for cle in sujet.necessite if cle not in valeurs]
    return ", ".join(absents) or "une fonction absente de ce projet"


def sujets_possibles(plan: Plan, type_sujet: str = "", dossier: Path = DOSSIER_SUJETS) -> list[Sujet]:
    valeurs = contexte(plan)
    return [s for s in catalogue(dossier) if compatible(s, valeurs) and (not type_sujet or s.type == type_sujet)
            and (s.type != "depannage" or any(compatible(p, valeurs) for p in s.pannes))]


def choisir(plan: Plan, identifiant: str = "", type_sujet: str = "", hasard: random.Random | None = None,
            dossier: Path = DOSSIER_SUJETS) -> tuple[Sujet, int | None]:
    """Sujet (imposé ou tiré au sort) et numéro de la variante de panne pour un dépannage."""
    hasard = hasard or random.Random()
    possibles = sujets_possibles(plan, type_sujet, dossier)
    if identifiant:
        sujet = next((s for s in catalogue(dossier) if s.id == identifiant), None)
        if not sujet:
            raise ErreurEntrainement(f"Sujet « {identifiant} » inconnu : forgewright entrainement sujets")
        if sujet not in possibles:
            raise ErreurEntrainement(f"Le sujet « {identifiant} » demande des fonctions absentes du lab "
                                     f"{plan.lab} ({', '.join(sujet.necessite)}).")
    elif not possibles:
        raise ErreurEntrainement(f"Aucun sujet{' de ce type' if type_sujet else ''} réalisable sur le lab {plan.lab}.")
    else:
        sujet = hasard.choice(possibles)
    variante = None
    if sujet.type == "depannage":
        valeurs = contexte(plan)
        variante = hasard.choice([i for i, p in enumerate(sujet.pannes) if compatible(p, valeurs)])
    return sujet, variante


def enonce(sujet: Sujet, valeurs: dict[str, str]) -> list[str]:
    """Expression des besoins, présentée comme la fiche remise au candidat."""
    r = lambda t: remplacer(t, valeurs)  # noqa: E731
    lignes = [f"{TYPES[sujet.type]} - {r(sujet.titre)}", "", "Circonstances :", f"  {r(sujet.circonstances).strip()}", "",
              "Spécifications fonctionnelles :"] + [f"  - {r(s)}" for s in sujet.specifications]
    for titre, liste in (("Documents fournis", sujet.documents), ("Production attendue", sujet.production),
                         ("Documentation à rendre", sujet.documentation)):
        if liste:
            lignes += ["", f"{titre} :"] + [f"  - {r(e)}" for e in liste]
    return lignes


# Exécution dans les machines (VMware Tools). La commande voyage encodée en base64 : aucun souci
# de guillemets entre vmrun, le shell et PowerShell, quel que soit le contenu.
def executer(vmware, vmx: Path, vm: VMPlanifiee, plan: Plan, mot_de_passe: str, commande: str,
             delai: int = 120) -> bool:
    systeme = systeme_de(vm.modele)
    if systeme == "linux":
        code = base64.b64encode(commande.encode("utf-8")).decode("ascii")
        return vmware.executer_invite(vmx, "forgewright", mot_de_passe, "/bin/bash", "-c",
                                      f"echo {code} | base64 -d | sudo -n bash", delai=delai)
    if systeme == "windows":
        utilisateur = f"{plan.netbios}\\Administrateur" if (vm.domaine or "ad-foret" in vm.roles) else "Administrateur"
        code = base64.b64encode(commande.encode("utf-16-le")).decode("ascii")
        return vmware.executer_invite(vmx, utilisateur, mot_de_passe, POWERSHELL, "-NoProfile", "-NonInteractive",
                                      "-EncodedCommand", code, delai=delai)
    raise ErreurEntrainement(f"{vm.nom} : exécution non prise en charge sur {systeme}.")


class InviteVirtualBox:
    """La méthode de VMware dont l'entraînement a besoin, par VBoxManage guestcontrol."""

    def __init__(self, vbox):
        self.vbox = vbox

    def executer_invite(self, vm, utilisateur: str, mot_de_passe: str, programme: str, *arguments: str, delai: int = 60) -> bool:
        from forgewright.virtualbox import ErreurVirtualBox
        try:
            return self.vbox.executer(vm, utilisateur, mot_de_passe, programme, *arguments, delai=delai)[0] == 0
        except ErreurVirtualBox:
            return False


def _machine(plan: Plan, etat: dict, valeurs: dict[str, str], cle: str) -> tuple[VMPlanifiee, Path | str]:
    """La machine et ce qui la désigne : son .vmx sous VMware, le nom de sa VM sous VirtualBox."""
    nom = valeurs[cle]
    vm = next(v for v in plan.vms if v.nom == nom)
    if nom not in etat["machines"]:
        raise ErreurEntrainement(f"{nom} n'est pas déployée.")
    m = etat["machines"][nom]
    return vm, Path(m["vmx"]) if m.get("vmx") else m["vm"]


def injecter(vmware, plan: Plan, etat: dict, mot_de_passe: str, sujet: Sujet, variante: int,
             valeurs: dict[str, str]) -> None:
    panne = sujet.pannes[variante]
    for action in panne["actions"]:
        vm, vmx = _machine(plan, etat, valeurs, action["machine"])
        if not executer(vmware, vmx, vm, plan, mot_de_passe, remplacer(action["commande"], valeurs)):
            raise ErreurEntrainement(f"Injection de la panne impossible sur {vm.nom}.")
    # Une panne doit produire un symptôme : sa commande de contrôle doit maintenant échouer.
    # (Exemple vécu : une horloge décalée de 20 min ne bloque pas Kerberos sous Linux, qui compense l'écart.)
    controle = panne.get("controle")
    if controle:
        vm, vmx = _machine(plan, etat, valeurs, controle["machine"])
        if executer(vmware, vmx, vm, plan, mot_de_passe, remplacer(controle["commande"], valeurs)):
            raise ErreurEntrainement(f"La panne n° {variante + 1} du sujet {sujet.id} n'a pas produit d'effet "
                                     f"sur {vm.nom} : exercice annulé, à signaler pour corriger le sujet.")


def recette(vmware, plan: Plan, etat: dict, mot_de_passe: str, sujet: Sujet, valeurs: dict[str, str],
            https=None, afficher=print) -> list[dict]:
    """Tests du sujet. https(service) -> statut HTTP vu depuis le PC (« 200 OK »...)."""
    resultats = []
    for test in sujet.recette:
        nom = remplacer(test["nom"], valeurs)
        if not compatible(test, valeurs):
            continue
        if test.get("type") == "https":
            statut = https(test["service"]) if https else ""
            obtenu, detail = statut[:1] in ("2", "3"), statut or "pas de réponse"
        else:
            vm, vmx = _machine(plan, etat, valeurs, test["machine"])
            obtenu = executer(vmware, vmx, vm, plan, mot_de_passe, remplacer(test["commande"], valeurs))
            detail = vm.nom
        resultats.append({"test": nom, "ok": obtenu, "detail": detail})
        afficher(f"  [{'ok' if obtenu else 'MANQUE':^6}] {nom}")
    return resultats


# Session : fichier entrainement.json du dossier du lab ; ses essais passés à côté, dans entrainement/essais.json
def _module(hyperviseur: str):
    from forgewright import lab as labs
    from forgewright import virtualbox_lab as vl
    return vl if hyperviseur == "virtualbox" else labs


def hyperviseur_de(params: Parametres, lab: str) -> str:
    """Où tourne ce lab : là où un exercice est en cours, sinon là où il est déployé."""
    for h in ("virtualbox", "vmware"):
        if (_module(h).dossier_lab(params, lab) / "entrainement.json").exists():
            return h
    return next((h for h in ("virtualbox", "vmware") if _module(h).lire_etat(params, lab).get("machines")), "vmware")


def fichier_session(params: Parametres, lab: str, hyperviseur: str = "") -> Path:
    h = hyperviseur or hyperviseur_de(params, lab)
    return _module(h).dossier_lab(params, lab) / "entrainement.json"


def lire_session(params: Parametres, lab: str, hyperviseur: str = "") -> dict | None:
    chemin = fichier_session(params, lab, hyperviseur)
    try:
        return json.loads(chemin.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def dossier_exercices(params: Parametres, lab: str, hyperviseur: str) -> Path:
    return _module(hyperviseur).dossier_lab(params, lab) / "entrainement"


def essais(params: Parametres, lab: str, hyperviseur: str) -> dict[str, dict]:
    """Dernier résultat de chaque sujet : {sujet: {date, reussis, total}}."""
    try:
        return json.loads((dossier_exercices(params, lab, hyperviseur) / "essais.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _noter_essai(params: Parametres, lab: str, hyperviseur: str, sujet: str, resultats: list[dict]) -> None:
    connus = essais(params, lab, hyperviseur)
    connus[sujet] = {"date": datetime.now().isoformat(timespec="seconds"), "reussis": sum(1 for x in resultats if x["ok"]),
                     "total": len(resultats)}
    dossier = dossier_exercices(params, lab, hyperviseur)
    dossier.mkdir(parents=True, exist_ok=True)
    (dossier / "essais.json").write_text(json.dumps(connus, indent=2, ensure_ascii=False), encoding="utf-8")


def ecrire_session(params: Parametres, lab: str, session: dict) -> None:
    chemin = fichier_session(params, lab, session.get("hyperviseur", ""))
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_text(json.dumps(session, indent=2, ensure_ascii=False), encoding="utf-8")


def sujet_par_id(identifiant: str, dossier: Path = DOSSIER_SUJETS) -> Sujet:
    sujet = next((s for s in catalogue(dossier) if s.id == identifiant), None)
    if not sujet:
        raise ErreurEntrainement(f"Sujet « {identifiant} » introuvable dans le catalogue.")
    return sujet


def phase(ecoule_min: float) -> tuple[str, float]:
    """Phase en cours et minutes restantes dans cette phase."""
    for nom, debut, fin in PHASES:
        if ecoule_min < fin:
            return nom, fin - ecoule_min
    return "Temps de l'épreuve écoulé", 0.0


def minutage(debut: float) -> list[str]:
    lignes = []
    for nom, de, a in PHASES:
        lignes.append(f"  {datetime.fromtimestamp(debut + de * 60):%H:%M} - "
                      f"{datetime.fromtimestamp(debut + a * 60):%H:%M}  {nom}")
    return lignes


def rapport(plan: Plan, sujet: Sujet, session: dict, resultats: list[dict], valeurs: dict[str, str], cause: bool = True) -> str:
    """Compte rendu Markdown de l'exercice (sans aucun mot de passe). cause : révéler la panne injectée."""
    r = lambda t: remplacer(t, valeurs)  # noqa: E731
    debut = session["debut"]
    duree = session.get("duree") or (time.time() - debut) / 60
    reussis = sum(1 for x in resultats if x["ok"])
    lignes = [f"# Entraînement E6 - {TYPES[sujet.type]} : {r(sujet.titre)}", "",
              f"- **Lab** : {plan.lab}", f"- **Début** : {datetime.fromtimestamp(debut):%d/%m/%Y %H:%M}",
              f"- **Durée jusqu'à la recette** : {duree:.0f} min (épreuve : 1 h 50 avant la recette, aléa compris)",
              f"- **Recette automatique** : {reussis}/{len(resultats)} test(s) réussi(s)", ""]
    if cause and session.get("variante") is not None:
        lignes += ["## Panne injectée", "", f"{r(sujet.pannes[session['variante']]['description'])}.", ""]
    lignes += ["## Expression des besoins", ""] + [l if l else "" for l in enonce(sujet, valeurs)] + [""]
    lignes += ["## Recette automatique", "", "| Test | Résultat |", "| --- | --- |"]
    lignes += [f"| {x['test']} | {'réussi' if x['ok'] else '**manquant**'} |" for x in resultats]
    lignes += ["", "## Questions du jury à préparer", ""] + [f"- {r(q)}" for q in sujet.questions]
    lignes += ["- Expliquez chaque commande que vous avez tapée et le résultat obtenu.",
               "- Qu'auriez-vous fait avec plus de temps ? Quels risques subsistent ?", "",
               "## Rapport de test à compléter", "",
               "| Test | Procédure | Résultat attendu | Résultat obtenu | Conforme |",
               "| --- | --- | --- | --- | --- |"]
    lignes += [f"| {x['test']} |  |  |  |  |" for x in resultats]
    lignes += ["", "La documentation demandée fait partie de la production : un rapport manquant compte "
                   "comme une réponse partielle. Noter aussi les erreurs rencontrées et leur résolution.", ""]
    return "\n".join(lignes)


def procedure(sujet_id: str, valeurs: dict[str, str], dossier: Path = DOSSIER_PROCEDURES) -> str:
    """Mode opératoire du sujet, avec les valeurs du lab (noms, adresses, domaine) déjà remplacées.

    Pour un dépannage, la fiche donne une méthode de diagnostic, jamais la panne injectée.
    """
    chemin = dossier / f"{sujet_id}.md"
    if not chemin.exists():
        raise ErreurEntrainement(f"Pas encore de procédure pour le sujet « {sujet_id} ».")
    return remplacer(chemin.read_text(encoding="utf-8"), valeurs)


# Déroulé complet, commun à la ligne de commande et à l'interface ------------------------------------------
#
# Session écrite dès le début de la préparation (« preparation »: true) : si le PC s'arrête au mauvais moment,
# l'interface sait qu'un instantané attend et propose de revenir en arrière.

DELAI_REPONSE = 300


def _outils(hyperviseur: str, outil=None):
    """(module du lab, option qui lui passe l'hyperviseur, accès aux machines)."""
    if hyperviseur == "virtualbox":
        from forgewright.virtualbox import VirtualBox
        vbox = outil or VirtualBox()
        return _module(hyperviseur), {"vbox": vbox}, InviteVirtualBox(vbox)
    from forgewright.vmware import VMware
    vmware = outil or VMware()
    return _module(hyperviseur), {"vmware": vmware}, vmware


def _pilotables(plan: Plan, etat: dict) -> list[VMPlanifiee]:
    return [vm for vm in plan.vms if vm.nom in etat["machines"] and vm.modele in CATALOGUE and systeme_de(vm.modele) in ("linux", "windows")]


def _attendre(invite, plan: Plan, etat: dict, mot_de_passe: str, afficher) -> None:
    """Chaque système répond : une panne ne s'installe pas dans une machine qui démarre encore."""
    from forgewright import horloge

    for vm in _pilotables(plan, etat):
        limite = horloge.secondes() + DELAI_REPONSE
        m = etat["machines"][vm.nom]
        cible = Path(m["vmx"]) if m.get("vmx") else m["vm"]
        while not executer(invite, cible, vm, plan, mot_de_passe, "exit 0", delai=60):
            if horloge.secondes() > limite:
                raise ErreurEntrainement(f"{vm.nom} ne répond pas après {DELAI_REPONSE // 60} min : ouvre son écran pour voir.")
            time.sleep(5)
        afficher(f"  {vm.nom} : répond")


def commencer(params: Parametres, hyperviseur: str, plan: Plan, fichier: Path, maitre: str, identifiant: str = "",
              type_sujet: str = "", examen: bool = False, afficher=print, outil=None) -> tuple[Sujet, dict]:
    """Instantané, sujet (imposé ou tiré au sort), panne installée si c'est un dépannage. Renvoie (sujet, session)."""
    from forgewright.lab import mot_de_passe_lab

    if type_sujet and type_sujet not in TYPES:
        raise ErreurEntrainement(f"Type inconnu « {type_sujet} » : {', '.join(TYPES)}")
    if lire_session(params, plan.lab, hyperviseur):
        raise ErreurEntrainement(f"Un entraînement est déjà en cours sur {plan.lab} : termine-le d'abord.")
    module, option, invite = _outils(hyperviseur, outil)
    etat = module.lire_etat(params, plan.lab)
    absentes = [vm.nom for vm in plan.vms if vm.nom not in etat["machines"]]
    if absentes:
        raise ErreurEntrainement(f"Lab {plan.lab} pas complètement créé (il manque {', '.join(absentes)}).")
    sujet, variante = choisir(plan, identifiant, type_sujet)
    mot_de_passe = mot_de_passe_lab(params, maitre, plan.lab, False)
    session = {"sujet": sujet.id, "variante": variante, "debut": time.time(), "topologie": str(Path(fichier).resolve()),
               "examen": examen, "hyperviseur": hyperviseur, "preparation": True}
    # Un nom par exercice : si l'effacement du précédent a raté, un retour ne peut pas viser le mauvais instantané.
    session["instantane"] = f"{INSTANTANE}-{datetime.now():%m%d-%H%M%S}"
    for ancien in [n for n in etat.get("instantanes", {}) if n.startswith(INSTANTANE)]:   # reste d'un exercice interrompu
        module.supprimer_instantane(params, plan.lab, ancien, afficher=lambda _: None, **option)
    ecrire_session(params, plan.lab, session)
    try:
        afficher("[étape 1/3] Instantané des VM, pour tout remettre en place à la fin")
        module.instantane(params, plan.lab, session["instantane"], afficher=afficher, **option)
    except Exception:
        fichier_session(params, plan.lab, hyperviseur).unlink(missing_ok=True)
        raise
    try:
        afficher("[étape 2/3] Démarrage des VM")
        module.demarrer(params, plan.lab, afficher=afficher, **option)
        etat = module.lire_etat(params, plan.lab)
        _attendre(invite, plan, etat, mot_de_passe, afficher)
        afficher("[étape 3/3] Mise en place du sujet")
        if variante is not None:
            injecter(invite, plan, etat, mot_de_passe, sujet, variante, contexte(plan))
    except Exception:
        afficher("Préparation impossible : retour à l'instantané...")
        terminer(params, hyperviseur, plan.lab, afficher=lambda _: None, outil=outil)
        raise
    del session["preparation"]
    session["debut"] = time.time()
    ecrire_session(params, plan.lab, session)
    return sujet, session


def port_https(etat: dict) -> int:
    """Port HTTPS du lab sur ce PC : redirigé par VirtualBox, 443 sur l'adresse du pare-feu sous VMware."""
    return (etat.get("acces") or {}).get("https", 443)


def verifier(params: Parametres, plan: Plan, session: dict, maitre: str, afficher=print, outil=None) -> list[dict]:
    """Lance les tests du sujet dans les machines ; résultat gardé dans la session et dans les essais."""
    from forgewright import lab as labs

    hyperviseur = session.get("hyperviseur", "vmware")
    module, option, invite = _outils(hyperviseur, outil)
    sujet, etat = sujet_par_id(session["sujet"]), module.lire_etat(params, plan.lab)
    port = port_https(etat)
    valeurs = contexte(plan, session["debut"], port)
    utiles = {valeurs[t["machine"]] for t in sujet.recette if t.get("machine") and compatible(t, valeurs)}
    eteintes = sorted(m["nom"] for m in module.etat_lab(params, plan.lab, **option) if m["nom"] in utiles and not m["allumee"])
    if eteintes:   # sinon tous les tests échoueraient sans dire pourquoi
        raise ErreurEntrainement(f"{', '.join(eteintes)} : VM éteinte. Démarre-la, attends une minute, puis vérifie à nouveau.")
    mot_de_passe = labs.mot_de_passe_lab(params, maitre, plan.lab, False)

    def https(service: str) -> str:
        nom = f"{service}.{plan.domaine}"
        if hyperviseur == "virtualbox":
            return labs.requete_https("127.0.0.1", nom, labs.fichier_ac(params, plan.lab), port=port)
        acces = labs.acces(params, plan, option["vmware"])
        return labs.requete_https(acces["adresse"], nom, acces["ac"]) if acces["adresse"] else ""

    resultats = recette(invite, plan, etat, mot_de_passe, sujet, valeurs, https=https, afficher=afficher)
    session.update(resultats=resultats, verifie=time.time(), duree=(time.time() - session["debut"]) / 60)
    ecrire_session(params, plan.lab, session)
    _noter_essai(params, plan.lab, hyperviseur, sujet.id, resultats)
    return resultats


def terminer(params: Parametres, hyperviseur: str, lab: str, garder: bool = False, afficher=print, outil=None) -> None:
    """Remet les VM comme avant l'exercice (sauf « garder »), efface l'instantané et la session."""
    module, option, _ = _outils(hyperviseur, outil)
    nom = (lire_session(params, lab, hyperviseur) or {}).get("instantane", INSTANTANE)
    etat = module.lire_etat(params, lab)
    if nom in etat.get("instantanes", {}):
        if not garder:
            afficher("[étape 1/2] Retour des VM à leur état d'avant l'entraînement")
            module.restaurer(params, lab, nom, afficher=afficher, **option)
        afficher("[étape 2/2] Suppression de l'instantané")
        if hyperviseur == "virtualbox":   # VirtualBox refuse tout sur une VM qu'il vient de démarrer
            for m in etat["machines"].values():
                option["vbox"].attendre_disponible(m["vm"])
        module.supprimer_instantane(params, lab, nom, afficher=afficher, **option)
        if hyperviseur == "virtualbox":
            module.effacer_departs_perdus(params, lab, **option)
    fichier_session(params, lab, hyperviseur).unlink(missing_ok=True)
