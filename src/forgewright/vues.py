"""Pages de l'interface locale (HTML rendu côté serveur, sans dépendance).

Chaque page fonctionne sans JavaScript ; le script de l'interface ajoute seulement le suivi en direct
(panneau d'activité, journal d'une tâche). Tout texte venant d'un fichier ou d'une commande est échappé.
"""

from __future__ import annotations

import html
import urllib.parse
from pathlib import Path

from forgewright import __version__, assistant, catalogue, reglages
from forgewright.modeles import CATALOGUE
from forgewright.ressources_pc import go, resume as ressources

LIBELLES = catalogue.HYPERVISEURS
DUREES = {"debian13": "15 min", "opnsense": "10 à 15 min", "winserver2025-core": "25 à 40 min",
          "winserver2025-gui": "25 à 40 min", "win11": "30 à 45 min"}
AIDE = {
    "hyperviseur": "Le logiciel qui fait tourner les machines virtuelles sur ce PC. VMware Workstation Pro et "
                   "VirtualBox sont gratuits ; ForgeWright range chaque infrastructure dans son propre dossier.",
    "zone": "Une zone est un réseau séparé (un VLAN) : serveurs, postes, DMZ... Le pare-feu OPNsense relie les "
            "zones et ne laisse passer que les flux utiles (principe du moindre privilège).",
    "domaine": "Nom du domaine Active Directory. Utilisez .internal (réservé aux réseaux privés) ou un sous-domaine "
               "d'un domaine que vous possédez ; jamais .local, réservé à mDNS.",
    "netbios": "Nom court du domaine (15 caractères au plus), affiché à l'ouverture de session : NETBIOS\\utilisateur.",
    "site": "Numéro du plan d'adressage : les zones seront en 10.<site>.<VLAN>.0/24, passerelle en .254. "
            "Deux infrastructures différentes n'ont jamais le même numéro.",
    "profil": "Mémoire donnée aux machines : 16go pour un PC de 16 Go de mémoire, 32go si le PC en a 32.",
    "mode": "Mode examen : mots de passe simples et identiques (comme demandé à l'épreuve E6). Standard : mots de "
            "passe forts différents, gardés dans le coffre.",
    "dhcp": "Le contrôleur de domaine distribue les adresses de la zone ; le pare-feu relaie ses réponses.",
}


def e(texte) -> str:
    return html.escape(str(texte), quote=True)


def q(texte: str) -> str:
    return urllib.parse.quote(texte, safe="")


def badge(texte: str, classe: str = "") -> str:
    return f"<span class='badge {classe}'>{e(texte)}</span>"


def aide(cle: str) -> str:
    return f"<details class='aide'><summary aria-label='Aide'>?</summary><p>{e(AIDE[cle])}</p></details>"


def champ_maitre() -> str:
    return ("<label>Mot de passe maître du coffre<input type='password' name='maitre' required "
            "autocomplete='current-password'></label>")


class Vues:
    def __init__(self, app):
        self.app = app
        self.params = app.params

    # Gabarit ---------------------------------------------------------------------------------------
    def page(self, titre: str, contenu: str, actif: str = "", fil: str = "", script: bool = True) -> str:
        onglets = (("/", "accueil", "ACCUEIL"), ("/creer", "creer", "CRÉER UNE INFRA"),
                   ("/gestion", "gestion", "MES INFRAS"), ("/modeles", "modeles", "MODÈLES DE VM"))
        nav = "".join(f"<a href='{lien}' class='{'actif' if cle == actif else ''}'>{libelle}</a>"
                      for lien, cle, libelle in onglets)
        pc = ressources(self.params.racine)
        jauges = (f"<span class='jauge' title='Mémoire disponible sur ce PC'>RAM {go(pc['memoire_dispo'])} / "
                  f"{go(pc['memoire_totale'])}</span><span class='jauge' title='Espace libre du disque des données'>"
                  f"DISQUE {go(pc['disque_libre'])} libres</span>")
        braises = "<i></i>" * 46
        return (
            "<!DOCTYPE html><html lang='fr'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width, initial-scale=1'>"
            f"<title>{e(titre)} - ForgeWright</title><link rel='icon' href='/static/favicon.png'>"
            "<link rel='stylesheet' href='/static/style.css'></head><body>"
            "<div class='fond' aria-hidden='true'><div class='lueurs'></div><div class='grain'></div>"
            f"<div class='braises'>{braises}</div><div class='ombre'></div></div>"
            "<header><div class='ligne'><a class='marque' href='/'><img src='/static/favicon.png' alt=''>"
            "<span><b>FORGEWRIGHT</b><small>LABS SISR</small></span></a>"
            f"<nav aria-label='Navigation principale'>{nav}</nav></div>"
            f"<div class='entete-droite'>{jauges}<span>v{e(__version__)}</span>"
            "<form method='post' action='/quitter'><button class='secondaire petit'>Quitter</button></form></div>"
            f"</header>{self.activite()}<main>{fil}{contenu}</main>"
            "<footer><span>ForgeWright - licence MIT - interface accessible depuis ce PC seulement</span>"
            f"<span>Données : {e(self.params.racine)}</span></footer>"
            + ("<script src='/static/app.js'></script>" if script else "") + "</body></html>")

    def activite(self) -> str:
        """Panneau d'activité, visible sur toutes les pages : tâches en cours et récentes, avec avancement."""
        taches = list(self.app.taches.values())[-4:][::-1]
        lignes = "".join(self._ligne_activite(t.resume()) for t in taches)
        vide = "" if taches else "<p class='discret'>Aucune tâche en cours. Les téléchargements, constructions et déploiements s'affichent ici.</p>"
        return (f"<section id='activite' class='activite' aria-label='Activité' aria-live='polite'>"
                f"<div class='activite-titre'><b>ACTIVITÉ</b><a href='/taches'>tout voir</a></div>"
                f"<div id='activite-liste'>{lignes}{vide}</div></section>")

    @staticmethod
    def _ligne_activite(t: dict) -> str:
        avance = t["avancement"]
        classe = "ok" if t["fin"] == "réussie" else ("ko" if t["fin"] else "")
        barre = (f"<span class='barre {classe}'><span class='rempli l{(avance or 0) // 5 * 5}'>"
                 "</span></span>" if avance is not None else "<span class='barre indeterminee'><span></span></span>")
        etat = (t["fin"] if t["fin"] else (f"étape {t['etape']}/{t['etapes']} - " if t["etapes"] else "") + t["libelle"])
        return (f"<a class='tache-ligne' href='/tache/{t['id']}'><span class='tache-titre'>{e(t['titre'])}</span>"
                f"{barre}<span class='tache-etat'>{e(etat)}</span></a>")

    def erreur(self, titre: str, message: str, retour: str = "/") -> str:
        return self.page(titre, f"<h1>{e(titre)}</h1><p class='alerte'>{e(message)}</p>"
                                f"<p><a class='bouton secondaire' href='{e(retour)}'>Retour</a></p>")

    def fermee(self) -> str:
        return ("<!DOCTYPE html><html lang='fr'><meta charset='utf-8'><title>ForgeWright fermé</title>"
                "<link rel='stylesheet' href='/static/style.css'><main><h1>ForgeWright est fermé</h1>"
                "<p class='intro'>Vous pouvez fermer cette fenêtre. Pour revenir : icône ForgeWright.</p></main>")

    # Accueil ---------------------------------------------------------------------------------------
    def accueil(self) -> str:
        from forgewright.coffre import Coffre

        hyps = catalogue.hyperviseurs()
        modeles = catalogue.modeles(self.params)
        labs = self.app.labs()
        brouillons = self._brouillons()
        coffre = Coffre(self.params.coffre).existe()
        pc = ressources(self.params.racine)
        prets = {h: sum(1 for m in modeles if m[h]["pret"]) for h in catalogue.LOCAUX}
        installes = [LIBELLES[h] for h in catalogue.LOCAUX if hyps[h]["present"]]

        def etape(fait: bool, titre: str, texte: str, action: str = "") -> str:
            return (f"<li class='{'fait' if fait else ''}'><span class='puce'>{'✓' if fait else ''}</span><div><b>{e(titre)}</b>"
                    f"<p>{texte}</p>{action}</div></li>")

        coffre_form = "" if coffre else (
            "<form method='post' action='/coffre/creer' class='ligne'><input type='password' name='maitre' required "
            "minlength='12' autocomplete='new-password' placeholder='Mot de passe maître (12 caractères mini)'>"
            "<input type='password' name='confirmation' required minlength='12' autocomplete='new-password' "
            "placeholder='Confirmation'><button>Créer le coffre</button></form>")
        etapes = "".join([
            etape(bool(installes), "Un hyperviseur installé",
                  e(", ".join(installes) + " détecté(s).") if installes else
                  "Installez VMware Workstation Pro (gratuit, site de Broadcom) ou VirtualBox 7 (virtualbox.org)."),
            etape(coffre, "Le coffre de secrets",
                  "Il chiffre les mots de passe des labs. Le mot de passe maître n'est enregistré nulle part."
                  if not coffre else "Créé.", coffre_form),
            etape(any(prets.values()), "Les modèles de VM",
                  e(" ; ".join(f"{LIBELLES[h]} : {prets[h]} prêt(s)" for h in catalogue.LOCAUX if hyps[h]["present"]) or
                    "Installés une fois, sans intervention ; chaque infra en fait des clones en quelques secondes."),
                  "<a class='bouton secondaire petit' href='/modeles'>Voir les modèles</a>"),
            etape(bool(labs), "Une première infrastructure",
                  "Choisissez vos zones et vos machines, ForgeWright déploie et vérifie tout.",
                  "<a class='bouton petit' href='/creer'>Créer une infra</a>"),
        ])
        visible = reglages.lire(self.params)["vm_visibles"]
        reglage = (
            "<form method='post' action='/reglages' class='ligne'><input type='hidden' name='retour' value='/'>"
            f"<input type='hidden' name='vm_visibles' value='{'0' if visible else '1'}'>"
            f"<span>Fenêtres des VM : <b>{'affichées dans l\u2019hyperviseur' if visible else 'en arrière-plan'}</b></span>"
            f"<button class='secondaire petit'>{'Passer en arrière-plan' if visible else 'Afficher les fenêtres'}</button></form>")
        infras = "".join(
            f"<a class='carte' href='/lab/{l['hyperviseur']}/{e(q(l['nom']))}'><div class='entre'><h3>{e(l['nom'])}</h3>"
            f"{badge(LIBELLES[l['hyperviseur']].split()[0])}</div><p>{l['machines']} machine(s)</p></a>" for l in labs)
        infras += "".join(
            f"<a class='carte brouillon' href='/infra/{e(q(b.nom))}'><div class='entre'><h3>{e(b.nom)}</h3>"
            f"{badge('brouillon', 'attention')}</div><p>À terminer dans l'assistant</p></a>" for b in brouillons)
        contenu = (
            "<section class='heros'><div><h1>FORGE TON LAB. <em>ENTRAÎNE-TOI.</em></h1>"
            "<p class='intro'>Décrivez votre infrastructure étape par étape : ForgeWright crée les machines, configure "
            "le pare-feu, l'annuaire et les services, puis vérifie que tout fonctionne.</p>"
            "<div class='ligne'><a class='bouton grand' href='/creer'>Créer une infrastructure</a>"
            "<a class='bouton grand secondaire' href='/exemples'>Partir d'un exemple</a></div></div></section>"
            f"<div class='grille deux-colonnes'><div class='panneau'><h2>Premiers pas</h2><ol class='parcours'>{etapes}</ol></div>"
            f"<div class='panneau'><h2>Ce PC</h2><div class='grille petites'>"
            f"<div class='mesure'><span class='chiffre'>{go(pc['memoire_dispo'])}</span><p>mémoire disponible sur "
            f"{go(pc['memoire_totale'])}</p></div><div class='mesure'><span class='chiffre'>{go(pc['disque_libre'])}</span>"
            f"<p>libres sur le disque des données</p></div><div class='mesure'><span class='chiffre'>{pc['processeurs']}</span>"
            f"<p>processeurs logiques</p></div></div><h3 class='espace'>Réglages</h3>{reglage}</div></div>"
            + (f"<h2>Mes infrastructures</h2><div class='grille'>{infras}</div>" if infras else ""))
        return self.page("Accueil", contenu, "accueil")

    def _brouillons(self) -> list:
        deployees = {l["nom"] for l in self.app.labs()}
        return [i for i in catalogue.infras(self.params) if i.origine == "perso" and i.lab not in deployees]

    # Création ---------------------------------------------------------------------------------------
    def _choix_hyperviseur(self, choisi: str = "") -> str:
        hyps = catalogue.hyperviseurs()
        modeles = catalogue.modeles(self.params)
        cartes = ""
        premier = choisi or next((h for h in catalogue.LOCAUX if hyps[h]["present"]), "")
        for h in ("vmware", "virtualbox", "proxmox"):
            present = hyps[h]["present"]
            if h == "proxmox":
                texte, ok = "Serveur distant, déploiement en ligne de commande pour l'instant", False
            elif present:
                prets = sum(1 for m in modeles if m[h]["pret"])
                texte, ok = f"Détecté sur ce PC - {prets} modèle(s) de VM prêt(s)", True
            else:
                texte, ok = hyps[h]["detail"], False
            etat = badge("détecté", "ok") if present else badge("non installé" if h != "proxmox" else "à distance")
            cartes += (f"<label class='option{'' if ok else ' inactif'}'><input type='radio' name='hyperviseur' "
                       f"value='{h}'{' checked' if h == premier and ok else ''}{'' if ok else ' disabled'} required>"
                       f"<div><div class='entre'><b>{e(LIBELLES[h])}</b>{etat}</div><span>{e(texte)}</span></div></label>")
        return f"<div class='choix'>{cartes}</div>"

    def creer(self, exemple: str = "") -> str:
        exemples = [i for i in catalogue.infras(self.params)
                    if i.origine == "exemple" and not i.modification and not i.proxmox and not i.erreurs]
        options = "<option value=''>Infrastructure vide (je choisis tout)</option>" + "".join(
            f"<option value='{e(i.nom)}'{' selected' if i.nom == exemple else ''}>Exemple : {e(i.nom)}</option>" for i in exemples)
        suggestion = exemple if exemple else ""
        contenu = (
            "<h1>Créer une <em>infrastructure</em></h1><p class='intro'>Trois informations pour commencer ; "
            "tout le reste se règle ensuite, étape par étape, avec des valeurs proposées.</p>"
            "<form method='post' action='/creer' class='panneau formulaire large'>"
            "<label>Nom de l'infrastructure<input type='text' name='nom' required pattern='[a-z0-9]([a-z0-9-]{0,38}[a-z0-9])?' "
            f"value='{e(suggestion)}' placeholder='ex. tp-glpi, entreprise-durand' autocomplete='off'>"
            "<span class='discret'>Minuscules, chiffres et tirets : il nomme le dossier de l'infra et ses machines.</span></label>"
            "<label>Description (facultatif)<input type='text' name='description' maxlength='300' "
            "placeholder='ex. TP de BTS : GLPI relié à l’annuaire, publié en HTTPS'></label>"
            f"<div><span class='etiquette'>Hyperviseur {aide('hyperviseur')}</span>{self._choix_hyperviseur()}</div>"
            f"<label>Partir d'un exemple (facultatif)<select name='exemple'>{options}</select>"
            "<span class='discret'>Laissez « Infrastructure vide » pour tout choisir vous-même ; un exemple remplit "
            "l'assistant avec une infrastructure toute prête, que vous pouvez ensuite modifier.</span></label>"
            "<div><button class='grand'>Commencer</button></div></form>")
        return self.page("Créer une infrastructure", contenu, "creer")

    def exemples(self) -> str:
        params = self.params
        hyps = catalogue.hyperviseurs()
        prets = {h: catalogue.modeles_prets(params, h) for h in catalogue.LOCAUX}
        cartes = ""
        for infra in catalogue.infras(params):
            if infra.origine != "exemple" or infra.modification or infra.proxmox or infra.erreurs:
                continue
            r = catalogue.resume(infra)
            badges = ""
            for h in catalogue.LOCAUX:
                if not hyps[h]["present"]:
                    continue
                ok, raisons = catalogue.compatibilite(params, infra, h, prets[h])
                nom_h = LIBELLES[h].split()[0]
                badges += (badge(f"{nom_h} prêt", "ok") if ok else
                           badge(f"{nom_h} : modèles à construire", "attention") if all("construire" in x for x in raisons)
                           else badge(f"{nom_h} non pris en charge", "ko"))
            cartes += (f"<a class='carte' href='/exemple/{e(q(infra.nom))}'><h3>{e(infra.nom)}</h3>"
                       f"<p>{e(infra.description[:220])}</p><p class='discret'>{len(r['machines'])} machine(s) + pare-feu, "
                       f"{len(r['zones'])} zone(s)</p><div class='ligne'>{badges}</div></a>")
        contenu = ("<h1>Partir d'un <em>exemple</em></h1><p class='intro'>Infrastructures prêtes à l'emploi : ouvrez-en "
                   "une pour voir son plan, puis utilisez-la comme point de départ (vous pourrez tout modifier).</p>"
                   f"<div class='grille'>{cartes}</div>")
        return self.page("Exemples", contenu, "creer")

    def exemple(self, nom: str) -> str:
        infra = catalogue.trouver(self.params, nom)
        topo, plan = self.app.plan(infra.fichier)
        contenu = (f"<div class='entre'><h1>{e(nom)}</h1><a class='bouton' href='/creer?exemple={e(q(nom))}'>"
                   f"Utiliser cet exemple</a></div><p class='intro'>{e(infra.description)}</p>"
                   f"{self._chiffres(topo, plan)}<h2>Plan réseau</h2>{self._zones(topo, plan)}"
                   f"<h2>Fiche de chaque machine</h2>{self._fiches(plan)}")
        return self.page(nom, contenu, "creer", "<div class='fil'><a href='/exemples'>Exemples</a> / " + e(nom) + "</div>")

    # Assistant ------------------------------------------------------------------------------------
    def assistant(self, nom: str, etape: str = "", profil: str = "", machine: str = "") -> str:
        donnees = assistant.lire(self.params, nom)
        texte = assistant.description(self.params, nom)
        deploye = self.app.deploiement(nom)
        etape = etape if etape in assistant.ETAPES else ("recapitulatif" if deploye else "hyperviseur")
        hyperviseur = donnees.get("hyperviseur") or "vmware"
        resumes = self._resumes(donnees, hyperviseur)
        sections = ""
        for numero, cle in enumerate(assistant.ETAPES, start=1):
            ouverte = cle == etape
            corps = getattr(self, f"_etape_{cle}")(nom, donnees, texte, profil, machine, deploye) if ouverte else ""
            sections += (f"<section class='etape{' ouverte' if ouverte else ''}' id='{cle}'>"
                         f"<a class='etape-tete' href='/infra/{e(q(nom))}?etape={cle}#{cle}'><span class='numero'>{numero}</span>"
                         f"<b>{e(assistant.TITRES[cle])}</b><span class='resume'>{e(resumes.get(cle, ''))}</span></a>"
                         f"{f'<div class=etape-corps>{corps}</div>' if ouverte else ''}</section>")
        etat = (badge(f"déployé sous {LIBELLES[deploye['hyperviseur']]}", "ok") if deploye else badge("brouillon", "attention"))
        liens = (f"<a class='bouton secondaire petit' href='/lab/{deploye['hyperviseur']}/{e(q(nom))}'>Gérer le lab</a>"
                 if deploye else "") + f"<a class='bouton secondaire petit' href='/infra/{e(q(nom))}/documentation'>Documentation (.md)</a>"
        contenu = (f"<div class='entre'><div><h1>{e(nom)}</h1><p class='intro'>{e(texte) or 'Infrastructure en cours de description.'}</p></div>"
                   f"<div class='ligne'>{etat}{liens}</div></div><div class='cascade'>{sections}</div>")
        return self.page(nom, contenu, "creer", "<div class='fil'><a href='/gestion'>Mes infras</a> / " + e(nom) + "</div>")

    def _resumes(self, donnees: dict, hyperviseur: str) -> dict:
        site = donnees.get("site", {})
        zones = donnees.get("zones", {})
        machines = donnees.get("machines", [])
        return {"hyperviseur": LIBELLES.get(hyperviseur, hyperviseur),
                "recapitulatif": f"plan 10.{site.get('id', '?')}.x.x - mode {donnees.get('mode', '')}",
                "zones": ", ".join(f"{z} (VLAN {v.get('vlan')})" for z, v in zones.items()) or "aucune zone",
                "machines": f"{len(machines)} machine(s) + pare-feu" if machines else "aucune machine pour l'instant"}

    def _suite(self, nom: str, suivante: str, texte: str = "Continuer") -> str:
        return f"<a class='bouton' href='/infra/{e(q(nom))}?etape={suivante}#{suivante}'>{e(texte)}</a>"

    def _etape_hyperviseur(self, nom, donnees, texte, profil, machine, deploye) -> str:
        if deploye:
            return (f"<p>Infrastructure déployée sous {e(LIBELLES[deploye['hyperviseur']])}. Pour changer d'hyperviseur, "
                    "détruisez le lab puis redéployez.</p>" + self._suite(nom, "ressources"))
        return (f"<form method='post' action='/infra/{e(q(nom))}/hyperviseur' class='formulaire'>"
                f"<p class='discret'>{e(AIDE['hyperviseur'])}</p>{self._choix_hyperviseur(donnees.get('hyperviseur', ''))}"
                "<div><button>Enregistrer et continuer</button></div></form>")

    def _etape_ressources(self, nom, donnees, texte, profil, machine, deploye) -> str:
        hyperviseur = donnees.get("hyperviseur") or "vmware"
        pc = ressources(self.params.racine)
        verdict = assistant.bilan(self.params, nom)
        besoin = verdict.memoire * 1024**2
        lignes = ""
        if hyperviseur in catalogue.LOCAUX:
            for m in catalogue.modeles(self.params):
                if hyperviseur == "virtualbox" and not m["virtualbox"]["pris_en_charge"]:
                    etat = badge("pas encore pris en charge", "ko")
                else:
                    etat = badge("prêt", "ok") if m[hyperviseur]["pret"] else badge("à construire", "attention")
                iso = (badge("ISO présent", "ok") if m["iso"] else badge("téléchargé au besoin") if m["iso_auto"]
                       else badge("ISO à fournir", "attention"))
                action = ("" if m[hyperviseur]["pret"] or (hyperviseur == "virtualbox" and not m["virtualbox"]["pris_en_charge"])
                          else f"<a href='/modele/{hyperviseur}/{e(m['nom'])}'>construire</a>")
                lignes += f"<tr><td><b>{e(m['nom'])}</b><br><span class='discret'>{e(m['description'])}</span></td><td>{iso}</td><td>{etat}</td><td>{action}</td></tr>"
        jauge = lambda partie, tout: max(2, min(100, int(partie / tout * 100))) if tout else 0  # noqa: E731
        return (
            f"<div class='grille petites'><div class='mesure'><span class='chiffre'>{go(pc['memoire_dispo'])}</span>"
            f"<p>mémoire disponible sur {go(pc['memoire_totale'])}</p></div>"
            f"<div class='mesure'><span class='chiffre'>{go(pc['disque_libre'])}</span><p>libres sur le disque des données</p></div>"
            f"<div class='mesure'><span class='chiffre'>{pc['processeurs']}</span><p>processeurs logiques</p></div>"
            f"<div class='mesure'><span class='chiffre'>{go(besoin) if besoin else '-'}</span><p>de mémoire pour les VM de "
            f"cette infra</p><span class='barre'><span class='rempli l{jauge(besoin, pc['memoire_totale']) // 5 * 5}'></span></span></div></div>"
            + "".join(f"<p class='note'>{e(a)}</p>" for a in verdict.alertes)
            + (f"<h3 class='espace'>Images et modèles pour {e(LIBELLES.get(hyperviseur, hyperviseur))}</h3><table><tr><th>Modèle</th>"
               f"<th>Image</th><th>État</th><th></th></tr>{lignes}</table>" if lignes else "")
            + "<p class='discret'>Un modèle se construit une seule fois (15 à 40 min, sans intervention) ; Debian et "
              "OPNsense se téléchargent tout seuls, les ISO Windows d'évaluation viennent du site de Microsoft.</p>"
            + self._suite(nom, "zones"))

    def _options(self, nom, donnees, texte, deploye) -> str:
        site = donnees.get("site", {})
        verrou = " readonly" if deploye else ""
        profils = "".join(f"<option value='{p}'{' selected' if donnees.get('profil') == p else ''}>{p}</option>" for p in ("16go", "32go"))
        modes = "".join(f"<option value='{m}'{' selected' if donnees.get('mode') == m else ''}>{m}</option>" for m in ("examen", "standard"))
        return (
            f"<form method='post' action='/infra/{e(q(nom))}/identite' class='formulaire'>"
            f"<label>Description<input type='text' name='description' value='{e(texte)}' maxlength='300'></label>"
            "<div class='grille petites'>"
            + (f"<label>Domaine Active Directory {aide('domaine')}<input type='text' name='domaine' required value='{e(site.get('domaine', ''))}'{verrou}></label>"
               f"<label>Nom NetBIOS {aide('netbios')}<input type='text' name='netbios' maxlength='15' value='{e(site.get('netbios', ''))}'{verrou}></label>"
               if assistant.controleur(donnees) else
               f"<input type='hidden' name='domaine' value='{e(site.get('domaine', ''))}'><input type='hidden' name='netbios' value='{e(site.get('netbios', ''))}'>")
            +
            f"<label>Numéro de site {aide('site')}<input type='number' name='site' min='1' max='254' value='{e(site.get('id', 1))}'{verrou}></label>"
            f"<label>Profil de mémoire {aide('profil')}<select name='profil'>{profils}</select></label>"
            f"<label>Mode {aide('mode')}<select name='mode'>{modes}</select></label></div>"
            + ("<p class='discret'>Infrastructure déployée : le domaine et l'adressage ne se changent plus (il faudrait "
               "reconstruire l'annuaire).</p>" if deploye else "")
            + "<div><button class='secondaire'>Enregistrer les options</button></div></form>")

    def _etape_zones(self, nom, donnees, texte, profil, machine, deploye) -> str:
        site = donnees.get("site", {}).get("id", 1)
        zones = donnees.get("zones", {})
        base = f"/infra/{e(q(nom))}/zone"
        presets = "".join(
            f"<form method='post' action='/infra/{e(q(nom))}/zones/{cle}' class='carte profil'><h3>{e(titre)}</h3>"
            f"<p>{e(texte_preset)}</p><div><button class='secondaire petit'>Choisir</button></div></form>"
            for cle, (titre, texte_preset, _) in assistant.PRESETS.items())
        lignes = ""
        for z, v in zones.items():
            dhcp = v.get("dhcp")
            texte_dhcp = f".{dhcp['plage'][0]} à .{dhcp['plage'][1]} par {dhcp['serveur']}" if dhcp else "-"
            lignes += (f"<tr><td><b>{e(z)}</b><br><span class='discret'>{e(assistant.ZONES.get(z, (0, ''))[1])}</span></td>"
                       f"<td>{v.get('vlan')}</td><td class='mono'>10.{site}.{v.get('vlan')}.0/24</td>"
                       f"<td class='mono'>10.{site}.{v.get('vlan')}.254</td><td>{e(texte_dhcp)}</td>"
                       f"<td><form method='post' action='{base}/{e(q(z))}/retirer'><button class='danger petit'>Retirer</button></form></td></tr>")
        rapides = "".join(
            f"<form method='post' action='{base}/ajouter'><input type='hidden' name='zone' value='{z}'>"
            f"<input type='hidden' name='vlan' value='{vlan}'><button class='secondaire petit'>+ {z} (VLAN {vlan})</button></form>"
            for z, (vlan, _) in assistant.ZONES.items() if z not in zones)
        return (
            "<p class='note'>Pas sûr ? Gardez la proposition et cliquez sur Continuer : quand vous ajouterez une machine "
            "qui a besoin d'une autre zone (un poste client, un reverse proxy en DMZ), elle sera créée toute seule.</p>"
            f"<p class='discret'>{e(AIDE['zone'])} Le pare-feu <b>FW-01</b> (OPNsense) est ajouté d'office : il relie les "
            "zones entre elles et à Internet, et sert de passerelle (.254) à chacune.</p>"
            f"<h3>Organisations toutes prêtes</h3><div class='grille petites'>{presets}</div>"
            "<h3 class='espace'>Zones de cette infrastructure</h3>"
            "<table><tr><th>Zone</th><th>VLAN</th><th>Réseau</th><th>Passerelle</th><th>DHCP " + aide("dhcp") + "</th><th></th></tr>"
            f"{lignes}</table>"
            f"<details class='espace'><summary>Ajouter une zone à la main</summary><div class='ligne espace'>{rapides}</div>"
            f"<form method='post' action='{base}/ajouter' class='ligne espace'><label>Nom<input type='text' name='zone' "
            "required pattern='[a-z][a-z0-9-]{0,19}' placeholder='ex. compta'></label><label>VLAN<input type='number' "
            "name='vlan' min='1' max='254' required placeholder='ex. 60'></label><button class='secondaire'>Ajouter</button></form></details>"
            + self._suite(nom, "machines"))

    def _etape_machines(self, nom, donnees, texte, profil, machine, deploye) -> str:
        machines = donnees.get("machines", [])
        site = donnees.get("site", {}).get("id", 1)
        zones = donnees.get("zones", {})
        if profil or machine:
            return self._formulaire_machine(nom, donnees, profil, machine)
        erreurs = [x for x in assistant.bilan(self.params, nom).erreurs if not x.startswith("aucune machine")]
        alerte = (f"<div class='alerte'><b>À corriger :</b><ul>{''.join(f'<li>{e(x)}</li>' for x in erreurs)}</ul></div>"
                  if erreurs and machines else "")
        cartes = ""
        for m in machines:
            services = [s if isinstance(s, str) else next(iter(s)) for s in m.get("services", [])]
            adresse = "DHCP" if m.get("ip") == "dhcp" else f"10.{site}.{zones.get(m.get('zone'), {}).get('vlan', '?')}.{m.get('ip')}"
            details = ", ".join(m.get("roles", []) + services) or ("membre du domaine" if m.get("domaine") else "sans service")
            ressources_vm = " - ".join(x for x in (f"{m['memoire']} Mo" if m.get("memoire") else "",
                                                   f"{m['processeurs']} vCPU" if m.get("processeurs") else "") if x)
            cartes += (f"<div class='carte'><div class='entre'><h3>{e(m['nom'])}</h3>{badge(m['modele'])}</div>"
                       f"<p>zone {e(m.get('zone'))} - {e(adresse)}{' - domaine' if m.get('domaine') else ''}</p>"
                       f"<p class='discret'>{e(details)}{' - ' + e(ressources_vm) if ressources_vm else ''}</p>"
                       f"<div class='ligne'><a class='bouton secondaire petit' href='/infra/{e(q(nom))}?etape=machines&machine={e(q(m['nom']))}#machines'>Modifier</a>"
                       f"<form method='post' action='/infra/{e(q(nom))}/machine/{e(q(m['nom']))}/retirer'><button class='danger petit'>Retirer</button></form></div></div>")
        profils = "".join(
            f"<a class='carte profil' href='/infra/{e(q(nom))}?etape=machines&profil={p.cle}#machines'><h3>+ {e(p.titre)}</h3>"
            f"<p>{e(p.description)}</p></a>" for p in assistant.PROFILS)
        return (alerte + (f"<div class='grille'>{cartes}</div>" if cartes else
                          "<p class='note'>Choisissez ci-dessous le type de machine à ajouter : le formulaire s'ouvre "
                          "pré-rempli (nom, zone, adresse, services), vous n'avez qu'à valider.</p>")
                + f"<h3 class='espace'>Ajouter une machine</h3><div class='grille petites'>{profils}</div>"
                + "<p class='espace'>" + self._suite(nom, "recapitulatif", "Voir le récapitulatif") + "</p>")

    def _formulaire_machine(self, nom: str, donnees: dict, profil: str, ancien: str) -> str:
        if ancien:
            m = next((x for x in donnees.get("machines", []) if x["nom"] == ancien), None)
            if m is None:
                raise ValueError(f"machine inconnue : {ancien}")
        else:
            if profil not in assistant.PAR_CLE:
                raise ValueError("type de machine inconnu")
            m = assistant.machine_proposee(donnees, profil)
        systeme = assistant.systeme(m["modele"])
        services = {s if isinstance(s, str) else next(iter(s)) for s in m.get("services", [])}
        publies = {next(iter(s)) for s in m.get("services", []) if isinstance(s, dict)}
        modeles = "".join(f"<option value='{k}'{' selected' if k == m['modele'] else ''}>{e(k)} - {e(v.description)}</option>"
                          for k, v in CATALOGUE.items() if k != "opnsense")
        modeles += f"<option value='libre'{' selected' if m['modele'] == 'libre' else ''}>libre - système de votre choix (ISO)</option>"
        zones_infra = donnees.get("zones", {})
        zones = "".join(f"<option value='{z}'{' selected' if z == m.get('zone') else ''}>{e(z)} (VLAN {v.get('vlan')})</option>"
                        for z, v in zones_infra.items())
        zones += "".join(f"<option value='{z}'{' selected' if z == m.get('zone') else ''}>{e(z)} (VLAN {vlan}, sera créée)</option>"
                         for z, (vlan, _) in assistant.ZONES.items() if z not in zones_infra)
        dhcp = m.get("ip") == "dhcp"
        from forgewright.plan import RESSOURCES
        defaut = RESSOURCES.get(donnees.get("profil", "16go"), {}).get(m["modele"], (2048, 2))
        cases = ""
        if systeme == "windows":
            cases += "<fieldset><legend>Rôles Windows</legend>" + "".join(
                f"<label class='case'><input type='checkbox' name='roles' value='{r}'{' checked' if r in m.get('roles', []) else ''}>{e(t)}</label>"
                for r, t in assistant.ROLES_WINDOWS.items()) + "</fieldset>"
        if systeme == "linux":
            cases += "<fieldset><legend>Services</legend>" + "".join(
                f"<label class='case'><input type='checkbox' name='services' value='{s}'{' checked' if s in services else ''}>{e(t)}</label>"
                for s, t in assistant.SERVICES_LINUX.items()) + "".join(
                f"<label class='case'><input type='checkbox' name='publier' value='{s}'{' checked' if s in publies else ''}>"
                f"Publier {s.upper() if s == 'glpi' else s.capitalize()} en HTTPS (reverse proxy)</label>" for s in assistant.PUBLIABLES) + "</fieldset>"
            cases += (f"<label>Paquets Debian en plus (facultatif)<input type='text' name='paquets' value='{e(' '.join(m.get('paquets', [])))}' "
                      "placeholder='ex. htop curl vim'><span class='discret'>Installés avec apt au déploiement.</span></label>")
            cases += (f"<label>Script à exécuter (facultatif)<input type='text' name='script' value='{e(m.get('script', ''))}' "
                      "placeholder='C:\\Scripts\\configuration.sh'><span class='discret'>Script shell lancé en root sur la "
                      "machine après ses services (installer un logiciel, régler un service...).</span></label>")
        if systeme == "libre":
            cases += (f"<label>Fichier ISO<input type='text' name='iso' value='{e(m.get('iso', ''))}' placeholder='C:\\ISO\\systeme.iso'></label>"
                      f"<label>Disque (Go)<input type='number' name='disque' min='8' max='2048' value='{e(m.get('disque', 40))}'></label>"
                      "<p class='discret'>ForgeWright crée la machine dans sa zone, avec l'ISO monté, et règle le pare-feu ; "
                      "l'installation du système se fait à la main dans la fenêtre de la VM.</p>")
        dc = assistant.controleur(donnees)
        est_dc = "ad-foret" in m.get("roles", [])
        if systeme in ("libre", "") or est_dc:
            joint = ""
        elif dc:
            joint = (f"<label class='case'><input type='checkbox' name='domaine' value='1'{' checked' if m.get('domaine') else ''}>"
                     f"Joindre la machine au domaine {e(donnees.get('site', {}).get('domaine', ''))} (contrôleur {e(dc['nom'])})</label>")
        else:
            joint = ("<p class='discret'>Jonction au domaine : ajoutez d'abord un contrôleur de domaine à l'infrastructure "
                     "(type « Contrôleur de domaine »), puis revenez cocher cette option.</p>")
        if est_dc or (profil == "dc" and not ancien):
            site = donnees.get("site", {})
            cases = (f"<div class='grille petites'><label>Domaine Active Directory à créer {aide('domaine')}<input type='text' "
                     f"name='domaine_ad' required value='{e(site.get('domaine', ''))}'></label>"
                     f"<label>Nom NetBIOS {aide('netbios')}<input type='text' name='netbios' maxlength='15' "
                     f"value='{e(site.get('netbios', ''))}'></label></div>") + cases
        titre = f"Modifier {ancien}" if ancien else f"Nouvelle machine : {assistant.PAR_CLE[profil].titre}"
        return (
            f"<form method='post' action='/infra/{e(q(nom))}/machine/enregistrer' class='formulaire'><h3>{e(titre)}</h3>"
            f"<input type='hidden' name='ancien' value='{e(ancien)}'>"
            "<div class='grille petites'>"
            f"<label>Nom<input type='text' name='nom' required maxlength='15' pattern='[A-Za-z0-9-]{{1,15}}' value='{e(m['nom'])}'></label>"
            f"<label>Modèle<select name='modele'>{modeles}</select></label>"
            f"<label>Zone<select name='zone'>{zones}</select></label>"
            f"<label>Adressage<select name='adressage'><option value='fixe'{'' if dhcp else ' selected'}>adresse fixe</option>"
            + (f"<option value='dhcp'{' selected' if dhcp else ''}>DHCP (postes)</option>" if assistant.controleur(donnees) else "")
            + "</select></label>"
            f"<label>Hôte (dernier nombre de l'IP)<input type='number' name='ip' min='1' max='253' value='{'' if dhcp else e(m.get('ip', 10))}'></label>"
            f"<label>Mémoire (Mo)<input type='number' name='memoire' min='512' max='65536' step='256' value='{e(m.get('memoire', ''))}' placeholder='{defaut[0]} (profil)'></label>"
            f"<label>Processeurs<input type='number' name='processeurs' min='1' max='16' value='{e(m.get('processeurs', ''))}' placeholder='{defaut[1]} (profil)'></label>"
            f"</div>{joint}{cases}"
            "<p class='discret'>Changer le modèle ? Enregistrez : les rôles et services proposés s'adaptent au système.</p>"
            f"<div class='ligne'><button>Enregistrer la machine</button><a class='bouton secondaire' href='/infra/{e(q(nom))}?etape=machines#machines'>Annuler</a></div></form>")

    def _etape_recapitulatif(self, nom, donnees, texte, profil, machine, deploye) -> str:
        verdict = assistant.bilan(self.params, nom)
        hyperviseur = donnees.get("hyperviseur") or "vmware"
        options = (f"<details class='espace'><summary>Options : description, numéro de site, profil de mémoire, mode"
                   f"</summary>{self._options(nom, donnees, texte, deploye)}</details>")
        if verdict.erreurs or verdict.topo is None:
            erreurs = "".join(f"<li>{e(x)}</li>" for x in verdict.erreurs)
            return (f"<div class='alerte'><b>Il reste à corriger avant de déployer :</b><ul>{erreurs}</ul>"
                    f"{self._suite(nom, 'machines', 'Retour aux machines')}</div>{options}")
        topo, plan = verdict.topo, verdict.plan
        pc = ressources(self.params.racine)
        prets = catalogue.modeles_prets(self.params, hyperviseur) if hyperviseur in catalogue.LOCAUX else set()
        manquants = sorted({vm.modele for vm in plan.vms if vm.modele in CATALOGUE and vm.modele not in prets})
        controles = [
            (True, f"Infrastructure valide : {len(plan.vms)} machine(s), pare-feu compris, {len(topo.zones)} zone(s)"),
            (not manquants, "Modèles de VM prêts" if not manquants else
             f"Modèle(s) à construire d'abord : {', '.join(manquants)} (page Modèles de VM)"),
            (plan.memoire_totale * 1024**2 <= pc["memoire_dispo"],
             f"Mémoire : {plan.memoire_totale / 1024:.1f} Go pour les VM, {go(pc['memoire_dispo'])} disponibles sur le PC"),
        ]
        liste = "".join(f"<li class='{'fait' if ok else 'attention'}'><span class='puce'>{'✓' if ok else '!'}</span>"
                        f"<div><p>{e(texte_c)}</p></div></li>" for ok, texte_c in controles)
        if deploye:
            action = (f"<div class='panneau formulaire'><h3>Appliquer les modifications</h3>{self._changements(deploye, plan)}"
                      "<ol class='consigne'><li>Tapez le mot de passe maître du coffre (celui choisi à la création du coffre).</li>"
                      "<li>Cliquez sur Appliquer : un instantané est pris avant, et si un contrôle échoue, le lab revient tout seul "
                      "à son état d'avant.</li></ol>"
                      f"<form method='post' action='/infra/{e(q(nom))}/appliquer' class='ligne'>{champ_maitre()}"
                      "<button>Appliquer</button></form></div>")
        else:
            commande = "lab deployer" if hyperviseur == "vmware" else "virtualbox deployer"
            action = (f"<div class='panneau formulaire'><h3>Déployer sur {e(LIBELLES.get(hyperviseur, hyperviseur))}</h3>"
                      "<ol class='consigne'><li>Tapez le mot de passe maître du coffre (celui choisi à la création du coffre).</li>"
                      "<li>Cliquez sur « Déployer l'infrastructure ».</li>"
                      "<li>Suivez l'avancement dans le panneau Activité, en haut : les machines apparaissent dans "
                      f"{e(LIBELLES.get(hyperviseur, hyperviseur))}, dans le dossier ForgeWright-{e(nom)}. Comptez quelques minutes "
                      "pour des serveurs Debian, 15 à 20 min avec Active Directory.</li>"
                      "<li>À la fin, la page « Mes infras » permet d'allumer, d'éteindre, d'ouvrir l'écran ou de vérifier chaque machine.</li></ol>"
                      f"<form method='post' action='/infra/{e(q(nom))}/deployer' class='ligne'>{champ_maitre()}"
                      "<button class='grand'>Déployer l'infrastructure</button></form>"
                      f"<details class='espace'><summary>Commande équivalente</summary><pre class='commande'>forgewright {commande} "
                      f"{e(assistant.chemin(self.params, nom))}</pre></details>"
                      f"<details><summary>Supprimer ce brouillon</summary><form method='post' "
                      f"action='/infra/{e(q(nom))}/supprimer' class='ligne'><input type='text' name='confirmer' required "
                      f"placeholder='{e(nom)}'><button class='danger petit'>Supprimer</button></form></details></div>")
        return (f"<h3>Vérifications avant déploiement</h3><ol class='parcours'>{liste}</ol>{action}{options}"
                f"<h3 class='espace'>Plan réseau</h3>{self._zones(topo, plan)}"
                f"<h3 class='espace'>Fiche de chaque machine</h3>{self._fiches(plan)}")

    def _changements(self, deploye: dict, plan) -> str:
        from forgewright import lab as labs_vmware
        from forgewright import virtualbox_lab as vl
        from forgewright.modifications import comparer

        etat = (labs_vmware if deploye["hyperviseur"] == "vmware" else vl).lire_etat(self.params, deploye["nom"])
        if "plan" not in etat:
            return "<p class='discret'>Plan déployé inconnu (lab déployé avant la 2.0) : redéployez une fois.</p>"
        changements = comparer(etat["plan"], plan)
        if not changements:
            return "<p class='discret'>Aucune différence avec le lab déployé.</p>"
        lignes = "".join(
            f"<li class='{'ok' if c.possible else 'ko'}'><b>{e(c.cible)}</b> : {e(c.resume)}"
            + (f"<ul>{''.join(f'<li>{e(a)}</li>' for a in c.actions)}</ul>" if c.possible and c.actions else "")
            + (f"<br><span class='discret'>{e(c.raison)}</span>" if not c.possible else "") + "</li>" for c in changements)
        return f"<ul class='changements'>{lignes}</ul>"

    # Morceaux communs -----------------------------------------------------------------------------
    def _chiffres(self, topo, plan) -> str:
        return (f"<div class='grille petites'><div class='mesure'><span class='chiffre'>{len(plan.vms)}</span><p>machines, "
                f"pare-feu compris</p></div><div class='mesure'><span class='chiffre'>{len(topo.zones)}</span><p>zones (VLAN), "
                f"plan 10.{topo.site.id}.x.x</p></div><div class='mesure'><span class='chiffre'>{plan.memoire_totale / 1024:.1f} Go</span>"
                f"<p>de mémoire pour les VM</p></div><div class='mesure'><span class='chiffre'>{e(topo.site.domaine)}</span>"
                f"<p>domaine (NetBIOS {e(topo.site.netbios)}), mode {e(topo.mode)}</p></div></div>")

    def _zones(self, topo, plan) -> str:
        lignes = ""
        for nom, zone in topo.zones.items():
            reseau = f"10.{topo.site.id}.{zone.vlan}"
            machines = ", ".join(m.nom for m in topo.machines if m.zone == nom) or "-"
            dhcp = f"DHCP .{zone.dhcp.plage[0]} à .{zone.dhcp.plage[1]}" if zone.dhcp else "-"
            lignes += (f"<tr><td><b>{e(nom)}</b></td><td>{zone.vlan}</td><td class='mono'>{reseau}.0/24</td>"
                       f"<td class='mono'>{reseau}.254</td><td>{e(machines)}</td><td>{e(dhcp)}</td></tr>")
        flux = "".join(f"<tr><td class='mono'>{e(s)}</td><td class='mono'>{e(d)}</td><td>{e(p)} {e(port)}</td>"
                       f"<td>{e(motif)}</td></tr>" for s, d, p, port, motif in plan.flux)
        sortie = ("<table><tr><th>Zone</th><th>VLAN</th><th>Réseau</th><th>Passerelle</th><th>Machines</th>"
                  f"<th>Adressage</th></tr>{lignes}</table>")
        if flux:
            sortie += (f"<details class='espace'><summary>Flux de service ouverts sur le pare-feu ({len(plan.flux)})</summary>"
                       "<table><tr><th>Source</th><th>Destination</th><th>Port</th><th>Pour</th></tr>"
                       f"{flux}</table></details>")
        return sortie

    def _fiches(self, plan, secrets_lab: dict | None = None, etats: dict | None = None) -> str:
        from forgewright import fiche as fiches_vm

        cartes = []
        for f in fiches_vm.fiches(plan):
            etat = (etats or {}).get(f.nom)
            marque = ""
            if etat is not None:
                marque = (badge("absente", "ko") if not etat.get("existe") else
                          badge("allumée", "ok") if etat.get("allumee") else badge("éteinte"))
            comptes = ""
            for a in f.acces:
                if a.cle and secrets_lab is not None:
                    mot = f"<span class='mono secret'>{e(secrets_lab.get(a.cle, '(absent du coffre)'))}</span>"
                elif a.cle:
                    mot = "<span class='discret'>••••••••</span>"
                else:
                    mot = ""
                comptes += (f"<div class='compte'><span class='usage'>{e(a.usage)}{' - ' + e(a.note) if a.note else ''}</span>"
                            f"<span class='mono'>{e(a.identifiant)}</span>{mot}</div>")
            liste = lambda lignes: "<ul>" + "".join(f"<li>{e(x)}</li>" for x in lignes) + "</ul>"  # noqa: E731
            corps = f"<dt>Rôle</dt><dd>{e(', '.join(f.fonctions))}</dd><dt>Réseau</dt><dd>{liste(f.reseau)}</dd>"
            if f.services:
                corps += f"<dt>Services</dt><dd>{liste(f.services)}</dd>"
            if comptes:
                corps += f"<dt>Comptes</dt><dd>{comptes}</dd>"
            plus = ""
            flux = f.flux_sortants + f.flux_entrants
            if flux:
                plus += f"<details><summary>Flux ouverts sur le pare-feu ({len(flux)})</summary>{liste(flux)}</details>"
            if f.notes:
                plus += f"<details><summary>À savoir</summary>{liste(f.notes)}</details>"
            cartes.append(f"<article class='fiche'><div class='titre'><div><b>{e(f.nom)}</b><span>{e(f.systeme)}</span>"
                          f"</div>{marque}</div><dl>{corps}</dl>{plus}</article>")
        return f"<div class='grille'>{''.join(cartes)}</div>"

    # Gestion --------------------------------------------------------------------------------------
    def gestion(self) -> str:
        blocs = ""
        for l in self.app.labs():
            etats, erreur = self._etats(l["hyperviseur"], l["nom"])
            allumees = sum(1 for m in etats if m.get("allumee"))
            lignes = "".join(
                f"<tr><td><b>{e(m['nom'])}</b></td><td>{e(m['modele'])}</td><td class='mono'>{e(m['adresse'])}</td>"
                f"<td>{self._etat_vm(m)}</td></tr>" for m in etats)
            blocs += (f"<div class='panneau'><div class='entre'><div><h2 class='sans-marge'>{e(l['nom'])}</h2>"
                      f"<span class='discret'>{e(LIBELLES[l['hyperviseur']])} - {allumees}/{len(etats)} machine(s) allumée(s)</span></div>"
                      f"<div class='ligne'><a class='bouton petit' href='/lab/{l['hyperviseur']}/{e(q(l['nom']))}'>Gérer</a>"
                      + (f"<a class='bouton secondaire petit' href='/infra/{e(q(l['nom']))}?etape=machines#machines'>Modifier l'infra</a>"
                         if assistant.existe(self.params, l['nom']) else "")
                      + f"</div></div>{erreur}<table class='espace'><tr><th>Machine</th><th>Modèle</th><th>Adresse</th>"
                      f"<th>État</th></tr>{lignes}</table></div>")
        brouillons = "".join(
            f"<a class='carte brouillon' href='/infra/{e(q(b.nom))}'><div class='entre'><h3>{e(b.nom)}</h3>"
            f"{badge('brouillon', 'attention')}</div><p>{e(b.description[:160] or 'À terminer dans l’assistant')}</p></a>"
            for b in self._brouillons())
        contenu = ("<div class='entre'><h1>Mes <em>infras</em></h1><a class='bouton' href='/creer'>Créer une infra</a></div>"
                   + (f"<div class='pile'>{blocs}</div>" if blocs else "<p class='discret'>Aucun lab déployé.</p>")
                   + (f"<h2>Brouillons</h2><div class='grille'>{brouillons}</div>" if brouillons else ""))
        return self.page("Mes infras", contenu, "gestion")

    def _etats(self, hyperviseur: str, nom: str) -> tuple[list, str]:
        try:
            if hyperviseur == "vmware":
                from forgewright import lab as labs_vmware
                return labs_vmware.etat_lab(self.params, nom), ""
            from forgewright import virtualbox_lab as vl
            return vl.etat_lab(self.params, nom), ""
        except Exception as exc:  # noqa: BLE001 - hyperviseur absent ou qui ne répond pas : la page reste lisible
            return [], f"<p class='alerte'>État des machines indisponible : {e(exc)}</p>"

    @staticmethod
    def _etat_vm(m: dict) -> str:
        if not m["existe"]:
            return badge("absente", "ko")
        if m["allumee"]:
            return badge("en marche" if m.get("pret", True) else "premier démarrage", "ok")
        return badge("éteinte")

    def lab(self, hyperviseur: str, nom: str, secrets_lab: dict | None = None) -> str:
        lab = self.app.lab(hyperviseur, nom)
        etats, avertissement = self._etats(hyperviseur, nom)
        base = f"/lab/{hyperviseur}/{e(q(nom))}"
        try:
            topo, plan = self.app.plan(lab["fichier"], hyperviseur)
        except Exception as exc:  # noqa: BLE001
            topo, plan, erreur_plan = None, None, str(exc)
        else:
            erreur_plan = ""
        par_nom = {vm.nom: vm for vm in plan.vms} if plan else {}
        lignes = ""
        for m in etats:
            vm = par_nom.get(m["nom"])
            materiel = f"{vm.memoire} Mo, {vm.processeurs} vCPU" if vm else "-"
            actions = "".join(
                f"<form method='post' action='{base}/vm/{e(q(m['nom']))}/{a}'><button class='secondaire petit'>{t}</button></form>"
                for a, t in (("demarrer", "Démarrer"), ("arreter", "Arrêter"), ("console", "Console"))
                if (a != "demarrer" or not m.get("allumee")) and (a != "arreter" or m.get("allumee")))
            lignes += (f"<tr><td><b>{e(m['nom'])}</b></td><td>{e(m['modele'])}</td><td class='mono'>{e(m['adresse'])}"
                       f"{'<br><span class=discret>vue : ' + e(m['vue']) + '</span>' if m.get('vue') else ''}</td>"
                       f"<td>{e(materiel)}</td><td>{self._etat_vm(m)}</td><td><div class='ligne'>{actions}</div></td></tr>")
        modifiable = assistant.existe(self.params, nom)
        verifier = "lab verifier <topologie>" if hyperviseur == "vmware" else f"virtualbox controler {nom}"
        actions = (
            "<div class='grille'>"
            f"<div class='panneau formulaire'><h3>Vérifier</h3><p class='discret'>Réseau, flux autorisés et bloqués, services "
            f"et publication HTTPS, depuis chaque machine.</p><form method='post' action='{base}/verifier' class='formulaire'>"
            f"{champ_maitre()}<div><button>Lancer les contrôles</button></div></form><pre class='commande'>forgewright {e(verifier)}</pre></div>"
            "<div class='panneau formulaire'><h3>Tout le lab</h3><p class='discret'>Aucune VM ne doit tourner sans servir : "
            "éteignez le lab à la fin du TP, il se rallume dans le même état.</p><div class='ligne'>"
            f"<form method='post' action='{base}/demarrer'><button class='secondaire'>Tout démarrer</button></form>"
            f"<form method='post' action='{base}/arreter'><button class='secondaire'>Tout arrêter</button></form>"
            + (f"<form method='post' action='{base}/instantane'><button class='secondaire'>Instantané</button></form>" if hyperviseur == "vmware" else "")
            + "</div><div class='ligne'>"
            + (f"<a class='bouton secondaire' href='/infra/{e(q(nom))}?etape=machines#machines'>Modifier l'infra</a>" if modifiable else "")
            + f"<a class='bouton secondaire' href='/infra/{e(q(nom))}/documentation'>Documentation (.md)</a></div></div>"
            "<div class='panneau formulaire'><h3>Détruire</h3><p class='discret'>Supprime les machines du lab et ses secrets. "
            "Les modèles et le fichier de l'infrastructure restent.</p>"
            f"<form method='post' action='{base}/detruire' class='formulaire'>{champ_maitre()}"
            f"<label>Tapez le nom du lab pour confirmer<input type='text' name='confirmer' required autocomplete='off' "
            f"placeholder='{e(nom)}'></label><div><button class='danger'>Détruire le lab</button></div></form></div></div>")
        contenu = (f"<div class='entre'><h1>Lab <em>{e(nom)}</em></h1>{badge(LIBELLES[hyperviseur])}</div>"
                   "<h2>Machines</h2><table><tr><th>Machine</th><th>Modèle</th><th>Adresse</th><th>Matériel</th><th>État</th>"
                   f"<th>Actions</th></tr>{lignes}</table>{avertissement}<h2>Actions</h2>{actions}")
        if plan:
            contenu += self._acces(hyperviseur, plan)
            demande = (f"<form method='post' action='{base}/secrets' class='ligne'>{champ_maitre()}"
                       "<button class='secondaire'>Afficher les mots de passe</button></form>" if secrets_lab is None else
                       "<p class='note'>Mots de passe affichés sur cette page seulement (elle n'est pas gardée en cache). "
                       f"<a href='{base}'>Les masquer</a>.</p>")
            contenu += (f"<h2>Fiche de chaque machine</h2>{demande}{self._fiches(plan, secrets_lab, {x['nom']: x for x in etats})}"
                        f"<h2>Plan réseau</h2>{self._zones(topo, plan)}")
        else:
            contenu += f"<h2>Fiche du lab</h2><p class='discret'>Indisponible : {e(erreur_plan)}</p>"
        journaux = self.app.journaux(nom)
        if journaux:
            contenu += "<h2>Derniers journaux</h2><ul>" + "".join(
                f"<li><a href='/journal/{e(q(j.name))}'>{e(j.name)}</a></li>" for j in journaux) + "</ul>"
        return self.page(f"Lab {nom}", contenu, "gestion", "<div class='fil'><a href='/gestion'>Mes infras</a> / " + e(nom) + "</div>")

    def _acces(self, hyperviseur: str, plan) -> str:
        if not plan.publies:
            return ""
        try:
            if hyperviseur == "virtualbox":
                from forgewright import virtualbox_lab as vl
                infos = vl.acces(self.params, plan)
                port = infos["ports"].get("https") if infos["ports"] else None
                cible, suffixe = "127.0.0.1", ("" if port in (None, 443) else f":{port}")
            else:
                from forgewright import lab as labs_vmware
                infos = labs_vmware.acces(self.params, plan)
                cible, suffixe = infos["adresse"] or "<adresse WAN du pare-feu>", ""
        except Exception as exc:  # noqa: BLE001
            return f"<h2>Accès depuis ce PC</h2><p class='discret'>Indisponible : {e(exc)}</p>"
        liens = "".join(f"<li><a href='https://{e(n)}{e(suffixe)}' target='_blank' rel='noopener'>https://{e(n)}{e(suffixe)}</a></li>"
                        for n in infos["noms"])
        noms = " ".join(infos["noms"])
        etapes = (f"<p class='discret'>1. Résolution des noms vers {e(cible)} (PowerShell en administrateur, une fois par lab) :</p>"
                  "<pre class='commande'>Add-Content -Path $env:SystemRoot\\System32\\drivers\\etc\\hosts "
                  f"-Value \"{e(cible)} {e(noms)}  # forgewright {e(plan.lab)}\"</pre>")
        if infos["ac"].exists():
            etapes += ("<p class='discret'>2. Confiance dans l'autorité de certification du lab (PowerShell normal, Windows "
                       "demande confirmation) :</p><pre class='commande'>Import-Certificate -FilePath "
                       f"\"{e(infos['ac'])}\" -CertStoreLocation Cert:\\CurrentUser\\Root</pre>")
        return (f"<h2>Accès depuis ce PC</h2><div class='panneau'><h3>Services publiés en HTTPS</h3><ul>{liens}</ul>"
                f"{etapes}</div>")

    # Modèles --------------------------------------------------------------------------------------
    def modeles(self) -> str:
        hyps = catalogue.hyperviseurs()
        lignes = ""
        for m in catalogue.modeles(self.params):
            iso = (badge("ISO présent", "ok") if m["iso"] else badge("téléchargé au besoin") if m["iso_auto"]
                   else badge("ISO à fournir", "attention"))
            vmware = badge(m["vmware"]["etat"], "ok") if m["vmware"]["pret"] else badge("à construire")
            if not m["virtualbox"]["pris_en_charge"]:
                vbox = badge("pas encore pris en charge", "ko")
            else:
                vbox = (badge(f"prêt ({m['virtualbox']['version']})", "ok") if m["virtualbox"]["pret"] else badge("à construire"))
            liens = "".join(
                f"<a class='bouton secondaire petit' href='/modele/{h}/{e(m['nom'])}'>{'Reconstruire' if m[h]['pret'] else 'Construire'} "
                f"({e(LIBELLES[h].split()[0])})</a>" for h in catalogue.LOCAUX
                if hyps[h]["present"] and (h == "vmware" or m["virtualbox"]["pris_en_charge"]))
            reglages_txt = ("<details><summary>Réglages imposés</summary><ul>" + "".join(f"<li>{e(r)}</li>" for r in m["reglages"])
                            + "</ul></details>") if m["reglages"] else ""
            lignes += (f"<tr><td><b>{e(m['nom'])}</b><br><span class='discret'>{e(m['description'])}</span>{reglages_txt}</td>"
                       f"<td>{iso}</td><td>{vmware}</td><td>{vbox}</td><td><div class='ligne'>{liens or '-'}</div></td></tr>")
        windows = (
            "<div class='panneau formulaire'><h3>Ajouter un ISO Windows</h3><p class='discret'>Les ISO Debian et OPNsense "
            "sont téléchargés et vérifiés automatiquement. Ceux de Windows Server 2025 et Windows 11 (évaluations gratuites) "
            "se téléchargent sur le site de Microsoft (Evaluation Center), puis s'enregistrent ici.</p>"
            "<form method='post' action='/depot/enregistrer' class='ligne'><label>Chemin du fichier ISO"
            "<input type='text' name='chemin' required placeholder='C:\\Users\\...\\Downloads\\...iso' size='60'></label>"
            "<button>Enregistrer l'ISO</button></form></div>")
        contenu = ("<h1>Modèles <em>de VM</em></h1><p class='intro'>Chaque modèle s'installe une seule fois, sans intervention ; "
                   "les infrastructures en font des clones liés en quelques secondes. Un modèle est propre à son hyperviseur.</p>"
                   "<table><tr><th>Modèle</th><th>Image</th><th>VMware</th><th>VirtualBox</th><th>Action</th></tr>"
                   f"{lignes}</table><h2>Installation de Windows</h2>{windows}")
        return self.page("Modèles de VM", contenu, "modeles")

    def modele(self, hyperviseur: str, nom: str) -> str:
        if hyperviseur not in catalogue.LOCAUX:
            raise ValueError(f"hyperviseur inconnu : {hyperviseur}")
        modele = next((m for m in catalogue.modeles(self.params) if m["nom"] == nom), None)
        if not modele:
            raise ValueError(f"modèle inconnu : {nom}")
        arguments = ["modele", "construire", nom] if hyperviseur == "vmware" else ["virtualbox", "modele", nom]
        absent = "" if modele["iso"] or modele["iso_auto"] else (
            "<p class='alerte'>ISO absent : enregistrez d'abord l'ISO d'évaluation (page Modèles de VM).</p>")
        reglages_txt = "".join(f"<li>{e(r)}</li>" for r in modele["reglages"])
        contenu = (
            f"<h1>{e(nom)} <em>{e(LIBELLES[hyperviseur])}</em></h1><p class='intro'>{e(modele['description'])}</p>"
            "<div class='grille'><div class='panneau formulaire'>"
            f"<h3>Construire le modèle</h3><p class='discret'>Durée indicative : {e(DUREES.get(nom, '15 à 40 min'))}, sans "
            "intervention ; le PC ne se met pas en veille pendant la construction. L'avancement s'affiche dans le panneau "
            "d'activité.</p>" + absent +
            f"<form method='post' action='/modele/{hyperviseur}/{e(nom)}/construire' class='formulaire'>"
            f"{champ_maitre()}<div><button>Lancer la construction</button></div></form>"
            f"<p class='discret'>Commande équivalente :</p><pre class='commande'>forgewright {e(' '.join(arguments))}</pre></div>"
            + (f"<div class='panneau'><h3>Réglages imposés au modèle</h3><ul>{reglages_txt}</ul></div>" if reglages_txt else "")
            + "</div>")
        return self.page(f"Modèle {nom}", contenu, "modeles", "<div class='fil'><a href='/modeles'>Modèles de VM</a> / " + e(nom) + "</div>")

    # Tâches ---------------------------------------------------------------------------------------
    def taches(self) -> str:
        if not self.app.taches:
            return self.page("Tâches", "<h1>Tâches</h1><p class='discret'>Aucune tâche lancée depuis l'ouverture de "
                                       "ForgeWright.</p>")
        lignes = "".join(self._ligne_activite(t.resume()) for t in reversed(list(self.app.taches.values())))
        return self.page("Tâches", f"<h1>Tâches</h1><div class='pile'>{lignes}</div>")

    def tache(self, tache) -> str:
        if tache.fin == "réussie":
            etat = "<p class='note ok'>Terminée avec succès.</p>"
        elif tache.fin:
            etat = f"<p class='alerte'>{e(tache.fin)}</p>"
        else:
            etat = (f"<div class='entre'><p class='discret'>En cours depuis {tache.debut:%H:%M}... vous pouvez quitter cette "
                    "page : la tâche continue et son avancement reste visible dans le panneau d'activité.</p>"
                    f"<form method='post' action='/tache/{tache.id}/interrompre'><button class='danger petit'>Interrompre</button>"
                    "</form></div><noscript><meta http-equiv='refresh' content='4'></noscript>")
        journal = e("\n".join(tache.lignes))
        contenu = (f"<h1>{e(tache.titre)}</h1>{etat}<pre class='commande'>{e(tache.commande)}</pre><h2>Journal</h2>"
                   f"<pre class='journal' id='journal' data-source='/tache/{tache.id}/lignes' data-fin='{'1' if tache.fin else '0'}' "
                   f"data-lignes='{len(tache.lignes)}'>{journal}</pre>"
                   f"<p><a class='bouton secondaire' href='{e(tache.retour)}'>Continuer</a></p>")
        return self.page(tache.titre, contenu)

    def journal(self, nom: str) -> str:
        chemin = self.params.journaux / Path(nom).name  # jamais de chemin hors du dossier des journaux
        if Path(nom).name != nom or chemin.suffix != ".log" or not chemin.is_file():
            raise ValueError("journal introuvable")
        texte = chemin.read_text(encoding="utf-8", errors="replace")
        return self.page(nom, f"<h1>Journal</h1><p class='discret'>{e(nom)}</p><pre class='journal'>{e(texte)}</pre>")
