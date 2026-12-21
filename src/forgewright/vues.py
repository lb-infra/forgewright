"""Pages de l'interface locale (HTML rendu côté serveur, sans dépendance).

Une page fait l'essentiel : « Créer mon lab », avec la création en haut et « Mes VMs » en bas. Les morceaux qui
changent (Mes VMs, suivi d'une création, résumé) sont des fragments HTML que app.js recharge sans changer de page.
Tout texte venant d'un fichier, d'un formulaire ou d'une commande est échappé.
"""

from __future__ import annotations

import html
import urllib.parse
from pathlib import Path

from forgewright import __version__, adoption, assistant, catalogue, creation, guide, reglages
from forgewright.creation import FONCTIONS, NOMS_MODELES, TAILLES, ZONES_COCHEES, famille
from forgewright.modeles import CATALOGUE
from forgewright.ressources_pc import go, resume as ressources
from forgewright.topologie import RESEAUX_SIMPLES

LIBELLES = catalogue.HYPERVISEURS
COURTS = {"vmware": "VMware", "virtualbox": "VirtualBox", "proxmox": "Proxmox"}
DUREES = {"debian13": "15 min", "opnsense": "10 à 15 min", "winserver2025-core": "25 à 40 min",
          "winserver2025-gui": "25 à 40 min", "win11": "30 à 45 min"}
EN_COURS = {"demarrer": "Démarrage en cours", "arreter": "Arrêt en cours", "console": "Ouverture en cours",
            "instantane": "Instantané en cours", "supprimer": "Suppression en cours", "detruire": "Suppression en cours",
            "deployer": "Création en cours", "appliquer": "Modification en cours", "verifier": "Contrôles en cours"}
EXEMPLES_MASQUES = ("essai-proxmox", "essai-web-nextcloud")   # cas particuliers, réservés à la ligne de commande


def e(texte) -> str:
    return html.escape(str(texte), quote=True)


def q(texte: str) -> str:
    return urllib.parse.quote(texte, safe="")


def badge(texte: str, classe: str = "") -> str:
    return f"<span class='badge {classe}'>{e(texte)}</span>"


def aide(cle: str) -> str:
    """« ? » d'un champ : ouvre la section du guide dans une autre fenêtre, la saisie n'est pas perdue."""
    titre = f"Aide : {guide.TITRES[cle]}"
    return f"<a class='aide' href='/guide#{cle}' target='_blank' title='{e(titre)}' aria-label='{e(titre)}'>?</a>"


def barre(partie: float, tout: float, classe: str = "") -> str:
    niveau = max(0, min(100, int(partie / tout * 100))) // 5 * 5 if tout else 0
    return f"<span class='barre {classe}'><span class='rempli l{niveau}'></span></span>"


def _coche(vrai) -> str:
    return " checked" if vrai else ""


def _choix(options, choisi: str) -> str:
    return "".join(f"<option value='{e(v)}'{' selected' if v == choisi else ''}>{e(t)}</option>" for v, t in options)


class Vues:
    def __init__(self, app):
        self.app = app
        self.params = app.params

    # Gabarit ---------------------------------------------------------------------------------------
    @staticmethod
    def _document(titre: str, corps: str, script: bool = True) -> str:
        return ("<!DOCTYPE html><html lang='fr'><head><meta charset='utf-8'>"
                "<meta name='viewport' content='width=device-width, initial-scale=1'>"
                f"<title>{e(titre)} - ForgeWright</title><link rel='icon' href='/static/favicon.png'>"
                "<link rel='stylesheet' href='/static/style.css'></head><body>"
                "<div class='fond' aria-hidden='true'><div class='lueurs'></div><div class='grain'></div>"
                f"<div class='braises'>{'<i></i>' * 46}</div><div class='ombre'></div></div>{corps}"
                + ("<script src='/static/app.js'></script>" if script else "") + "</body></html>")

    def page(self, titre: str, contenu: str, actif: str = "", fil: str = "") -> str:
        onglets = (("/", "accueil", "ACCUEIL"), ("/creer", "creer", "CRÉER MON LAB"), ("/creer#mes-vms", "vms", "MES VMS"),
                   ("/modeles", "modeles", "MODÈLES"), ("/guide", "guide", "GUIDE"))
        nav = "".join(f"<a href='{lien}'{' class=actif aria-current=page' if cle == actif else ''}>{libelle}</a>"
                      for lien, cle, libelle in onglets)
        verrou = ("<form method='post' action='/verrouiller'><button class='secondaire petit' title='Oublie le mot de passe "
                  "maître jusqu’au prochain déverrouillage'>Verrouiller</button></form>" if self.app.deverrouille else "")
        return self._document(titre, (
            "<a class='saut' href='#contenu'>Aller au contenu</a>"
            "<header><div class='ligne'><a class='marque' href='/'><img src='/static/favicon.png' alt=''>"
            "<span><b>FORGEWRIGHT</b><small>LABS SISR</small></span></a>"
            f"<nav aria-label='Navigation principale'>{nav}</nav></div>"
            f"<div class='entete-droite'><span>v{e(__version__)}</span>{verrou}"
            "<form method='post' action='/quitter'><button class='secondaire petit'>Quitter</button></form></div>"
            f"</header><main id='contenu'>{self._bandeau_version()}{fil}{contenu}</main>{self._pastille()}"
            "<footer><span>ForgeWright - licence MIT - accessible depuis ce PC seulement</span>"
            f"<span>Données : {e(self.params.racine)}</span></footer>"))

    def _bandeau_version(self) -> str:
        nouvelle = self.app.nouvelle_version()
        if not nouvelle:
            return ""
        return (f"<div class='note entre bandeau'><span><b>Nouvelle version installée ({e(nouvelle)}).</b> Cette fenêtre utilise "
                f"encore la {e(__version__)} : relance ForgeWright pour en profiter.</span>"
                "<form method='post' action='/relancer'><button class='petit'>Relancer</button></form></div>")

    @staticmethod
    def _pastille() -> str:
        """Activité : pastille en bas à droite, remplie par app.js, absente quand rien ne tourne."""
        return ("<section id='activite' class='pastille' hidden aria-label='Activité'>"
                "<div id='activite-liste' hidden></div><div class='pastille-barre'>"
                "<button type='button' id='activite-titre' class='pastille-titre' aria-expanded='false' "
                "aria-controls='activite-liste'><span class='roue' aria-hidden='true'></span><span id='activite-texte' "
                "role='status'></span></button><button type='button' id='activite-fermer' class='pastille-fermer' "
                "aria-label='Masquer l’activité'>&#215;</button></div></section>")

    def erreur(self, titre: str, message: str, retour: str = "/") -> str:
        return self.page(titre, f"<h1>{e(titre)}</h1><p class='alerte'>{e(message)}</p>"
                                f"<p><a class='bouton secondaire' href='{e(retour)}'>Retour</a></p>")

    def fermee(self, relance: bool = False) -> str:
        texte = ("La nouvelle version s'ouvre dans une autre fenêtre. Tu peux fermer celle-ci." if relance else
                 "Tu peux fermer cette fenêtre. Pour revenir : icône ForgeWright.")
        return self._document("ForgeWright fermé", f"<main><h1>ForgeWright est fermé</h1><p class='intro'>{texte}</p></main>",
                              script=False)

    # Déverrouillage ---------------------------------------------------------------------------------
    def deverrouiller(self, retour: str = "/", message: str = "") -> str:
        alerte = f"<p class='alerte' role='alert'>{e(message)}</p>" if message else ""
        if self.app.coffre_existe():
            corps = (
                "<h1>Déverrouiller <em>ForgeWright</em></h1><p>Tape ton mot de passe maître. Il est demandé une seule fois : "
                f"ForgeWright le garde en mémoire jusqu'à sa fermeture, sans jamais l'écrire.</p>{alerte}"
                "<form method='post' action='/deverrouiller' class='formulaire'>"
                f"<input type='hidden' name='retour' value='{e(retour)}'><label>Mot de passe maître<input type='password' "
                "name='maitre' required autofocus autocomplete='current-password'></label>"
                "<button class='grand'>Déverrouiller</button></form>")
        else:
            corps = (
                "<h1>Bienvenue dans <em>ForgeWright</em></h1><p>Choisis ton <b>mot de passe maître</b> : il protège les mots de "
                "passe de toutes tes machines. Il t'appartient et n'est écrit nulle part, alors retiens-le bien : personne ne "
                f"pourra le retrouver.</p>{alerte}<form method='post' action='/coffre/creer' class='formulaire'>"
                "<label>Mot de passe maître<input type='password' name='maitre' required minlength='12' autofocus "
                "autocomplete='new-password'><span class='discret'>12 caractères au moins : une petite phrase marche "
                "très bien.</span></label><label>Encore une fois<input type='password' name='confirmation' required "
                "minlength='12' autocomplete='new-password'></label><button class='grand'>C'est parti</button></form>")
        return self._document("Déverrouiller", f"<main class='verrou'><div class='panneau'><img src='/static/forgewright.png' "
                                               f"alt='' width='96' height='96'>{corps}</div></main>", script=False)

    # Accueil ---------------------------------------------------------------------------------------
    def accueil(self) -> str:
        hyps = catalogue.hyperviseurs()
        modeles = catalogue.modeles(self.params)
        labs = self.app.labs()
        pc = ressources(self.params.racine)
        installes = [h for h in catalogue.LOCAUX if hyps[h]["present"]]
        prets = {h: sum(1 for m in modeles if m[h]["pret"]) for h in installes}

        def etape(fait: bool, titre: str, texte: str, action: str = "") -> str:
            return (f"<li class='{'fait' if fait else ''}'><span class='puce'>{'✓' if fait else ''}</span><div><b>{e(titre)}</b>"
                    f"<p>{texte}</p>{action}</div></li>")

        etapes = "".join([
            etape(bool(installes), "Un hyperviseur",
                  e(" et ".join(LIBELLES[h] for h in installes) + (" détectés." if len(installes) > 1 else " détecté."))
                  if installes else "Installe VirtualBox (virtualbox.org) ou VMware Workstation Pro : ils sont gratuits. "
                                    "Relance ensuite ForgeWright."),
            etape(True, "Ton mot de passe maître", "Choisi. Le coffre est déverrouillé."),
            etape(any(prets.values()), "Des modèles prêts",
                  e(" ; ".join(f"{COURTS[h]} : {n} sur {len(modeles)}" for h, n in prets.items())) or
                  "Un modèle est un système déjà installé, copié en quelques secondes.",
                  "<a class='bouton secondaire petit' href='/modeles'>Voir les modèles</a>"),
            etape(bool(labs), "Ton premier lab", f"{len(labs)} en place. <a href='/creer#mes-vms'>Voir mes VMs</a>" if labs else
                  "Une VM seule ou toute une infra : c'est le bouton à droite."),
        ])
        visible = reglages.lire(self.params)["vm_visibles"]
        reglage = (
            "<form method='post' action='/reglages' class='entre reglage'><input type='hidden' name='retour' value='/'>"
            f"<input type='hidden' name='vm_visibles' value='{'0' if visible else '1'}'>"
            f"<span>Au démarrage d'une VM, sa fenêtre {'<b>s’ouvre</b>' if visible else '<b>reste cachée</b>'}.</span>"
            f"<button class='secondaire petit'>{'La cacher' if visible else 'L’ouvrir'}</button></form>")
        occupee = pc["memoire_totale"] - pc["memoire_dispo"]
        disque_pris = pc["disque_total"] - pc["disque_libre"]
        contenu = (
            "<div class='accueil'><div class='pile'><h1>Forge ton lab. <em>Entraîne-toi.</em></h1>"
            "<p class='intro'>Tu décris les machines, ForgeWright les crée, les configure et vérifie que tout marche.</p>"
            "<div class='grille deux-colonnes'>"
            f"<section class='panneau'><h2>Premiers pas</h2><ol class='parcours'>{etapes}</ol></section>"
            "<section class='panneau'><h2>Ce PC</h2>"
            f"<div class='jauge-ligne'><span>Mémoire</span><b>{go(pc['memoire_dispo'])} libres</b>"
            f"{barre(occupee, pc['memoire_totale'])}<span class='discret'>sur {go(pc['memoire_totale'])}</span></div>"
            f"<div class='jauge-ligne'><span>Disque</span><b>{go(pc['disque_libre'])} libres</b>"
            f"{barre(disque_pris, pc['disque_total'])}<span class='discret'>sur {go(pc['disque_total'])}</span></div>"
            f"<div class='jauge-ligne'><span>Processeur</span><b>{pc['processeurs']} cœurs logiques</b></div>{reglage}</section></div>"
            "<details class='panneau depliant'><summary>Comment ça marche</summary><ol class='quatre'>"
            "<li><b>Tu choisis</b><span>une VM seule, ou une infra avec pare-feu et zones.</span></li>"
            "<li><b>Tu coches</b><span>ce que chaque machine doit faire : Active Directory, GLPI, Nextcloud...</span></li>"
            "<li><b>ForgeWright crée</b><span>les machines, les configure et teste le réseau et les services.</span></li>"
            "<li><b>Tu t'entraînes</b><span>démarrer, arrêter, instantané, suppression : tout est dans Mes VMs.</span></li></ol>"
            "<p><a href='/guide'>Ouvrir le guide complet</a></p></details></div>"
            "<a class='fleche' href='/creer'><span>Créer mon lab</span><svg viewBox='0 0 64 40' aria-hidden='true'>"
            "<path d='M4 20h52M40 5l16 15-16 15' fill='none' stroke='currentColor' stroke-width='6' stroke-linecap='round' "
            "stroke-linejoin='round'/></svg></a></div>")
        return self.page("Accueil", contenu, "accueil")

    def guide(self) -> str:
        sommaire = "".join(f"<li><a href='#{cle}'>{e(titre)}</a></li>" for cle, titre, _ in guide.SECTIONS)
        corps = "".join(f"<section id='{cle}' class='panneau'><h2>{e(titre)}</h2>{texte}</section>"
                        for cle, titre, texte in guide.SECTIONS)
        return self.page("Guide", "<h1>Guide <em>complet</em></h1><div class='guide'><nav class='panneau sommaire' "
                                  f"aria-label='Sommaire du guide'><ol>{sommaire}</ol></nav><div class='pile'>{corps}</div></div>", "guide")

    # Créer mon lab ------------------------------------------------------------------------------------
    def creer(self, exemple: str = "", infra: str = "", suivi: str = "", onglet: str = "") -> str:
        """exemple : point de départ ; infra : infra à modifier ou à terminer ; suivi : création en cours à afficher."""
        donnees: dict = {}
        if infra:
            donnees = assistant.lire(self.params, infra)
        elif exemple:
            donnees = creation.lire_exemple(self.params, exemple)
        deploye = self.app.deploiement(infra) if infra else None
        seule = bool(infra) and donnees.get("pare-feu", {}).get("type") == "aucun" and len(donnees.get("machines", [])) == 1
        onglet = "infra" if donnees else (onglet if onglet in ("vm", "infra") else "vm")
        site = donnees.get("site", {}).get("id") or assistant.site_libre(self.params)
        titre = (f"Modifier <em>{e(infra)}</em>" if deploye else f"Terminer <em>{e(infra)}</em>" if infra else "Créer <em>mon lab</em>")
        tache = self.app.taches.get(suivi)
        formulaire = (
            f"<form id='creation' method='post' action='/creer' class='atelier' autocomplete='off'>"
            f"<input type='hidden' name='infra' value='{e(infra)}'><input type='hidden' name='exemple' value='{e(exemple)}'>"
            f"{self._environnement(donnees.get('hyperviseur', ''), deploye)}"
            "<div class='pile'>"
            + ("" if infra else
               "<div class='onglets' role='radiogroup' aria-label='Que créer ?'>"
               f"<label><input type='radio' name='onglet' value='vm'{_coche(onglet == 'vm')}><span><b>Une VM</b>"
               "<small>une machine pour essayer</small></span></label>"
               f"<label><input type='radio' name='onglet' value='infra'{_coche(onglet == 'infra')}><span><b>Une infra</b>"
               "<small>plusieurs machines reliées</small></span></label></div>")
            + ("<input type='hidden' name='onglet' value='infra'>" if infra else "")
            + ("" if infra else f"<section class='panneau' data-onglet='vm'>{self._onglet_vm()}</section>")
            + f"<section class='panneau' data-onglet='infra'>{self._onglet_infra(donnees, exemple, infra, deploye, site, seule)}</section>"
            + self._avance(donnees, site, deploye)
            + f"<section class='panneau resume' id='resume' aria-live='polite'>{self._resume_vide(bool(deploye))}</section>"
            "</div></form>")
        contenu = (f"<h1>{titre}</h1><p class='intro'>Un champ vide prend la valeur écrite en gris. "
                   "Perdu ? Clique sur un <b>?</b> ou ouvre le <a href='/guide' target='_blank'>guide</a>.</p>"
                   "<noscript><p class='alerte'>Cette page a besoin de JavaScript : active-le pour 127.0.0.1.</p></noscript>"
                   f"<div id='suivi' data-suivi='{e(tache.id if tache else '')}'>{self.suivi(tache) if tache else ''}</div>"
                   f"{formulaire}<section id='mes-vms'>{self.mes_vms()}</section>"
                   "<details class='panneau depliant' id='autres'><summary>Autres VM de l'hyperviseur</summary>"
                   "<div id='autres-contenu'><p class='discret'>Recherche des VM...</p></div></details>")
        return self.page("Modifier une infra" if deploye else "Créer mon lab", contenu, "creer")

    def _environnement(self, choisi: str, deploye) -> str:
        hyps = catalogue.hyperviseurs()
        premier = choisi or next((h for h in ("virtualbox", "vmware") if hyps[h]["present"]
                                  and "opnsense" in catalogue.modeles_prets(self.params, h)),
                                 next((h for h in ("virtualbox", "vmware") if hyps[h]["present"]), ""))
        cartes = ""
        for h in ("virtualbox", "vmware"):
            present = hyps[h]["present"]
            bloque = not present or (deploye and h != deploye["hyperviseur"])
            pare_feu = "opnsense" in catalogue.modeles_prets(self.params, h) if present else False
            cartes += (f"<label class='option{' inactif' if bloque else ''}'><input type='radio' name='hyperviseur' value='{h}'"
                       f"{_coche(h == premier and present)}{' disabled' if bloque else ''} data-parefeu='{'1' if pare_feu else '0'}'>"
                       f"<div><b>{e(LIBELLES[h])}</b><span>{'détecté' if present else 'pas installé'}</span></div></label>")
        pc = ressources(self.params.racine)
        en_marche = sum(1 for l in self.app.labs() if l["pare_feu"])
        opnsense = "".join(
            f"<p data-hyperviseur='{h}'>" + (badge("modèle prêt", "ok") if "opnsense" in catalogue.modeles_prets(self.params, h) else
                                             badge("à préparer", "attention") + self._bouton_modele(h, "opnsense")) + "</p>"
            for h in ("virtualbox", "vmware") if hyps[h]["present"]) or "<p class='discret'>Installe d'abord un hyperviseur.</p>"
        return (
            "<aside class='panneau environnement'><h2>Mon environnement</h2>"
            f"<h3>Hyperviseur {aide('hyperviseur')}</h3><div class='choix'>{cartes}</div>"
            f"<h3>Mémoire</h3><p><b>{go(pc['memoire_dispo'])}</b> libres sur {go(pc['memoire_totale'])}</p>"
            f"{barre(pc['memoire_totale'] - pc['memoire_dispo'], pc['memoire_totale'])}"
            f"<h3>Disque</h3><p><b>{go(pc['disque_libre'])}</b> libres sur {go(pc['disque_total'])}</p>"
            f"{barre(pc['disque_total'] - pc['disque_libre'], pc['disque_total'])}"
            f"<h3>Pare-feu OPNsense {aide('parefeu')}</h3>{opnsense}"
            + (f"<p class='discret'>{en_marche} infra(s) avec pare-feu en place.</p>" if en_marche else "")
            + f"<h3>Coffre {aide('coffre')}</h3><p>{badge('déverrouillé', 'ok')}</p></aside>")

    @staticmethod
    def _bouton_modele(hyperviseur: str, nom: str, libelle: str = "Préparer") -> str:
        """Lance la préparation d'un modèle sans quitter la page (bouton d'action, hors du formulaire de création)."""
        return (f"<button type='button' class='secondaire petit' data-action='/modele/{hyperviseur}/{e(nom)}/construire' "
                f"title='Durée : {e(DUREES.get(nom, ''))}, sans rien faire'>{e(libelle)}</button>")

    def _options_modeles(self, choisi: str) -> str:
        return _choix([(m, NOMS_MODELES[m]) for m in ("debian13", "winserver2025-core", "winserver2025-gui", "win11", "libre")], choisi)

    def _fonctions(self, cle: str, ligne, seule: bool = False) -> str:
        cases = ""
        for fonction, (libelle, systemes) in FONCTIONS.items():
            if seule and fonction in ("ad", "dns", "dhcp", "mariadb", "reverse-proxy", "publier"):
                continue   # demandent des adresses fixes : onglet « Une infra »
            attributs = " disabled data-dns" if fonction == "dns" else " data-ad" if fonction == "ad" else ""
            zone_seule = " data-zone-infra" if seule and fonction == "domaine" else ""
            cases += (f"<label class='case' data-systemes='{systemes}'{zone_seule}><input type='checkbox' name='{cle}_f' "
                      f"value='{fonction}'{_coche(fonction in ligne.fonctions)}{attributs}>{e(libelle)}</label>")
        return cases

    def _plus(self, cle: str, ligne) -> str:
        """Champs propres à un système : paquets et script (Debian), ISO (autre système)."""
        return (f"<label data-systemes='linux'>Paquets en plus<input type='text' name='{cle}_paquets' value='{e(ligne.paquets)}' "
                "placeholder='ex. htop curl vim'></label>"
                f"<label data-systemes='linux'>Script à exécuter<input type='text' name='{cle}_script' value='{e(ligne.script)}' "
                "placeholder='facultatif, ex. C:\\Scripts\\config.sh'></label>")

    def _champs_ressources(self, cle: str, ligne) -> str:
        return (f"<label>CPU<input type='text' inputmode='numeric' name='{cle}_processeurs' value='{e(ligne.processeurs)}' data-defaut='processeurs'></label>"
                f"<label>RAM (Go)<input type='text' inputmode='decimal' name='{cle}_memoire' value='{e(ligne.memoire)}' data-defaut='memoire'></label>"
                f"<label>Disque (Go)<input type='text' inputmode='numeric' name='{cle}_disque' value='{e(ligne.disque)}' data-defaut='disque' "
                "data-disque></label>")

    def _onglet_vm(self) -> str:
        ligne = creation.Ligne("v")
        reseaux = "<option value='nat'>NAT (Internet à travers ce PC)</option><option value='pont'>Bridge (même réseau que ce PC)</option>"
        for lab in self.app.labs():
            if not lab["pare_feu"] or not assistant.existe(self.params, lab["nom"]) or not lab["complet"]:
                continue
            zones = "".join(f"<option value='infra:{e(lab['nom'])}:{e(z)}' data-hyperviseur-infra='{lab['hyperviseur']}'>"
                            f"{e(lab['nom'])} : zone {e(z)}</option>" for z in assistant.lire(self.params, lab["nom"]).get("zones", {}))
            reseaux += f"<optgroup label='Dans mon infra {e(lab['nom'])}'>{zones}</optgroup>"
        return (
            f"<h2>Une VM {aide('vm')}</h2><div class='machine' data-machine='v'><div class='champs trois'>"
            f"<label>Système<select name='v_modele' data-modele>{self._options_modeles('debian13')}</select></label>"
            "<label>Nom<input type='text' name='v_nom' maxlength='15' data-defaut='nom'></label>"
            f"<label><span>Réseau {aide('reseau')}</span><select name='v_zone' data-reseau>{reseaux}</select></label></div>"
            f"<label data-systemes='libre' class='large'>Fichier ISO du système<input type='text' name='v_iso' placeholder='C:\\ISO\\systeme.iso'></label>"
            f"<div class='ligne ressources'><span class='discret' data-ressources></span><button type='button' class='secondaire petit' "
            f"data-ouvrir='v-res' aria-expanded='false'>Modifier CPU / RAM / disque</button>{aide('ressources')}</div>"
            f"<div class='champs trois' id='v-res' hidden>{self._champs_ressources('v', ligne)}</div>"
            f"<details class='fonctions'><summary>Fonctionnalités</summary><div class='cases'>{self._fonctions('v', ligne, seule=True)}</div>"
            f"<div class='champs deux'>{self._plus('v', ligne)}</div><p class='discret'>Active Directory, DHCP et HTTPS ont besoin "
            "d'adresses fixes : passe par l'onglet « Une infra ».</p></details></div>")

    def _onglet_infra(self, donnees: dict, exemple: str, infra: str, deploye, site: int, seule: bool) -> str:
        sans = donnees.get("pare-feu", {}).get("type") == "aucun"
        fixe = " readonly" if deploye else ""
        lignes = creation.lignes_de(donnees) if donnees else [creation.Ligne("m0")]
        zones = donnees.get("zones") or {z: {"vlan": assistant.ZONES[z][0]} for z in ZONES_COCHEES}
        cases = ""
        for nom, (vlan, role) in assistant.ZONES.items():
            prise = not sans and nom in zones
            cases += (f"<div class='zone'><label class='case' title='{e(role)}'><input type='checkbox' name='zone' value='{nom}'{_coche(prise)}>"
                      f"<b>{nom}</b></label><span class='adresse mono'>10.<span data-site>{site}</span>.<input type='text' inputmode='numeric' "
                      f"name='vlan_{nom}' value='{e(zones.get(nom, {}).get('vlan', vlan))}' aria-label='Numéro de la zone {nom}' maxlength='3'"
                      f"{fixe if prise else ''}>.0/24</span><span class='discret'>{e(role)}</span></div>")
        cases += "".join(self._zone_perso(nom, z.get("vlan", ""), site) for nom, z in zones.items() if nom not in assistant.ZONES)
        exemples = [("", "vide")] + [(i.nom, i.nom) for i in catalogue.infras(self.params) if i.origine == "exemple" and not i.modification
                                     and not i.proxmox and not i.erreurs and i.nom not in EXEMPLES_MASQUES]
        reseau = next((m.get("zone") for m in donnees.get("machines", [])), "nat") if sans else "nat"
        lignes_html = "".join(self._ligne_machine(l, list(zones), sans) for l in lignes)
        modele = self._ligne_machine(creation.Ligne("__cle__"), list(zones), sans)
        depart = "" if infra else ("<label class='depart'>Partir de<select id='depart' data-lien='/creer?onglet=infra&exemple='>"
                                   f"{_choix(exemples, exemple)}</select></label>")
        description = ""
        if exemple:
            description = f"<p class='note'>{e(catalogue.trouver(self.params, exemple).description[:320])}</p>"
        return (
            f"<div class='entre'><h2>{'Les machines' if infra else 'Une infra'} {aide('infra')}</h2>{depart}</div>{description}"
            + (f"<input type='hidden' name='nom' value='{e(infra)}'>" if infra else
               "<label class='large'>Nom de l'infra<input type='text' name='nom' maxlength='40' data-defaut-lab></label>")
            + f"<fieldset><legend>Réseau</legend><label class='case'><input type='checkbox' name='pare_feu' value='1'{_coche(not sans)}"
            f"{' data-fige' if deploye else ''}><b>Pare-feu OPNsense</b> {aide('parefeu')}</label>"
            f"<div data-avec-parefeu><p class='etiquette'>Zones {aide('zones')}</p><div class='zones' id='zones'>{cases}</div>"
            f"<button type='button' class='secondaire petit' id='ajouter-zone'>+ Autre zone</button></div>"
            f"<div data-sans-parefeu hidden><label class='large'><span>Toutes les machines en {aide('reseau')}</span><select name='reseau'>"
            f"{_choix([('nat', 'NAT (Internet à travers ce PC)'), ('pont', 'Bridge (même réseau que ce PC)')], reseau)}</select></label></div></fieldset>"
            f"<div class='machines' id='machines'><div class='machine-tete' aria-hidden='true'><span>Système</span><span>Nom</span>"
            f"<span data-avec-parefeu>Zone</span><span data-avec-parefeu>Adresse IP</span><span>Ressources</span><span></span></div>{lignes_html}</div>"
            "<div class='ligne'><button type='button' class='secondaire' id='ajouter-ligne'>+ Ajouter une ligne</button>"
            f"<span class='discret'>Le pare-feu FW-01 s'ajoute tout seul.</span></div><template id='modele-ligne'>{modele}</template>"
            f"<template id='modele-zone'>{self._zone_perso('', '', site)}</template>"
            f"<label class='large' data-domaine hidden><span>Nom de domaine (Active Directory) {aide('domaine')}</span><input type='text' "
            f"name='domaine' value='{e(donnees.get('site', {}).get('domaine', '') if infra or exemple else '')}' data-defaut-domaine{fixe}></label>")

    @staticmethod
    def _zone_perso(nom: str, vlan, site: int) -> str:
        return (f"<div class='zone perso'><input type='text' name='zperso_nom' value='{e(nom)}' placeholder='nom, ex. compta' maxlength='20' "
                f"aria-label='Nom de la zone'><span class='adresse mono'>10.<span data-site>{site}</span>.<input type='text' inputmode='numeric' "
                f"name='zperso_vlan' value='{e(vlan)}' placeholder='60' maxlength='3' aria-label='Numéro de la zone'>.0/24</span>"
                "<button type='button' class='discret-bouton' data-retirer='.zone'>Retirer</button></div>")

    def _ligne_machine(self, l, zones: list[str], sans: bool) -> str:
        noms = list(dict.fromkeys([*assistant.ZONES, *zones]))
        if l.zone in RESEAUX_SIMPLES and not sans:
            noms.append(l.zone)
        options = _choix([("", "auto"), *((z, z) for z in noms)], "" if sans else l.zone)
        return (
            f"<div class='machine' data-machine='{l.cle}'><input type='hidden' name='ligne' value='{l.cle}'>"
            f"<input type='hidden' name='{l.cle}_ancien' value='{e(l.ancien)}'><div class='machine-ligne'>"
            f"<label><span class='mobile'>Système</span><select name='{l.cle}_modele' data-modele aria-label='Système'>{self._options_modeles(l.modele)}</select></label>"
            f"<label><span class='mobile'>Nom</span><input type='text' name='{l.cle}_nom' value='{e(l.nom)}' maxlength='15' data-defaut='nom' aria-label='Nom'></label>"
            f"<label data-avec-parefeu><span class='mobile'>Zone</span><select name='{l.cle}_zone' data-zone aria-label='Zone'>{options}</select></label>"
            f"<label data-avec-parefeu><span class='mobile'>Adresse IP</span><input type='text' name='{l.cle}_ip' value='{e('' if sans else l.ip)}' "
            "data-defaut='ip' aria-label='Adresse IP'></label>"
            f"<div class='res'><span class='discret' data-ressources></span><button type='button' class='discret-bouton' data-ouvrir='{l.cle}-res' "
            "aria-expanded='false'>Modifier CPU / RAM / disque</button></div>"
            "<button type='button' class='discret-bouton ko' data-retirer='.machine' aria-label='Retirer cette machine'>Retirer</button></div>"
            f"<label data-systemes='libre' class='large'>Fichier ISO du système<input type='text' name='{l.cle}_iso' value='{e(l.iso)}' "
            "placeholder='C:\\ISO\\systeme.iso'></label>"
            f"<div class='champs trois' id='{l.cle}-res' hidden>{self._champs_ressources(l.cle, l)}</div>"
            f"<details class='fonctions'><summary>Fonctionnalités<span class='choisies' data-choisies></span></summary>"
            f"<div class='cases'>{self._fonctions(l.cle, l)}</div><div class='champs deux'>{self._plus(l.cle, l)}</div>"
            "<p class='discret' data-systemes='libre'>Système installé par toi : rien n'est configuré à l'intérieur.</p></details></div>")

    def _avance(self, donnees: dict, site: int, deploye) -> str:
        taille = donnees.get("profil") or assistant.profil_conseille()
        conseil = assistant.profil_conseille()
        tailles = "".join(
            f"<label class='case'><input type='radio' name='taille' value='{cle}'{_coche(cle == taille)}>{e(titre)}"
            f"{' (conseillé ici)' if cle == conseil else ''}</label>" for cle, titre in TAILLES.items())
        fixe = " readonly" if deploye else ""
        nb = donnees.get("site", {}).get("netbios", "") if donnees else ""
        return (
            f"<section class='panneau'><div class='ligne'><b>Taille des VM {aide('ressources')}</b>{tailles}</div>"
            f"<details class='depliant'><summary>Avancé</summary><div class='champs trois'>"
            f"<label><span>Mots de passe {aide('avance')}</span><select name='mode'>"
            f"{_choix([('examen', 'simples (mode examen)'), ('standard', 'longs et aléatoires')], donnees.get('mode', 'examen'))}</select></label>"
            f"<label data-onglet='infra'>Numéro de site<input type='text' inputmode='numeric' name='site' "
            f"value='{e(site) if donnees else ''}' placeholder='{e(site)}' data-numero-site{fixe}></label>"
            f"<label data-domaine hidden>Nom NetBIOS<input type='text' name='netbios' maxlength='15' value='{e(nb if deploye else '')}' "
            f"data-defaut-netbios{fixe}></label></div></details></section>")

    @staticmethod
    def _resume_vide(modification: bool) -> str:
        return ("<h2>Résumé</h2><p class='discret'>Calcul du résumé...</p>"
                f"<button class='grand' disabled>{'Appliquer' if modification else 'Créer'}</button>")

    def resume(self, compo, message: str = "") -> str:
        """Résumé en direct : machines, CPU, mémoire demandée face à la mémoire libre, ce qui bloque, bouton Créer."""
        modification = compo is not None and not compo.nouvelle
        libelle = "Appliquer les modifications" if modification else "Créer"
        if compo is None or compo.plan is None:
            erreurs = [message] if message else (compo.erreurs if compo else [])
            return (f"<h2>Résumé</h2>{self._liste('alerte', 'À corriger', erreurs)}<button class='grand' disabled>{libelle}</button>")
        plan, pc = compo.plan, ressources(self.params.racine)
        noms = ", ".join(f"{vm.nom}" for vm in plan.vms)
        depasse = compo.memoire * 1024**2 > pc["memoire_dispo"]
        hyperviseur = compo.donnees.get("hyperviseur", "")
        manque = ""
        if compo.manquants:
            en_cours = {t.cible for t in self.app.en_cours()}
            boutons = "".join(
                f"<li>{e(NOMS_MODELES[m])} " + (badge("en préparation", "attention") if f"modele-{hyperviseur}-{m}" in en_cours
                                                else self._bouton_modele(hyperviseur, m)) + "</li>" for m in compo.manquants)
            manque = (f"<div class='note'><b>À préparer d'abord</b> (une seule fois, sans rien faire) {aide('modeles')}<ul>{boutons}</ul></div>")
        changements = self._changements(compo) if modification else ""
        bloque = bool(compo.erreurs or compo.manquants)
        duree = ("Compte 15 à 20 min : Active Directory est long à installer." if any("ad-foret" in v.roles for v in plan.vms)
                 else "Compte quelques minutes.")
        temps = ("" if modification else f"<p class='discret'>{duree} Tu peux "
                                         "continuer à utiliser ton PC.</p>")
        return (
            f"<h2>Résumé</h2><div class='chiffres'><div><b>{len(plan.vms)}</b><span>VM</span></div><div><b>{sum(v.processeurs for v in plan.vms)}</b>"
            f"<span>CPU</span></div><div><b class='{'ko' if depasse else ''}'>{compo.memoire / 1024:.1f} Go</b><span>de RAM "
            f"{'en plus ' if modification else ''}(libre : {go(pc['memoire_dispo'])})</span></div></div>"
            f"{barre(compo.memoire * 1024**2, pc['memoire_dispo'], 'ko' if depasse else '')}<p class='discret'>{e(noms)}</p>"
            f"{self._liste('alerte', 'À corriger', compo.erreurs)}{self._liste('note', 'À savoir', compo.alertes)}{manque}{changements}"
            f"<button class='grand'{' disabled' if bloque else ''}>{libelle}</button>{temps}")

    @staticmethod
    def _liste(classe: str, titre: str, lignes: list[str]) -> str:
        if not lignes:
            return ""
        return f"<div class='{classe}'><b>{e(titre)}</b><ul>{''.join(f'<li>{e(x)}</li>' for x in dict.fromkeys(lignes))}</ul></div>"

    def _changements(self, compo) -> str:
        from forgewright.modifications import comparer

        deploye = creation._etat_deploye(self.params, compo.lab).get("plan")
        if not deploye:
            return "<p class='discret'>La création de cette infra n'est pas terminée : elle reprendra là où elle s'est arrêtée.</p>"
        changements = comparer(deploye, compo.plan)
        if not changements:
            return "<p class='discret'>Aucun changement pour l'instant.</p>"
        lignes = "".join(f"<li class='{'ok' if c.possible else 'ko'}'><b>{e(c.cible)}</b> : {e(c.resume)}"
                         + (f"<br><span class='discret'>{e(c.raison)}</span>" if not c.possible else "") + "</li>" for c in changements)
        return (f"<ul class='changements'>{lignes}</ul><p class='discret'>Un instantané est pris avant ; si un contrôle échoue, "
                "l'infra revient toute seule à son état d'avant.</p>")

    # Suivi d'une création --------------------------------------------------------------------------------
    def suivi(self, tache) -> str:
        """Avancement d'une création, puis « Ton lab est prêt » ou l'erreur, sans changer de page."""
        if not tache.fin:
            t = tache.resume()
            avance = t["avancement"]
            niveau = barre(avance, 100) if avance is not None else "<span class='barre indeterminee'><span></span></span>"
            etat = (f"Étape {t['etape']} sur {t['etapes']} : " if t["etapes"] else "") + (t["libelle"] or "démarrage...")
            return (f"<section class='panneau encadre'><h2>{e(tache.titre)}</h2>{niveau}<p>{e(etat)}</p><p class='discret'>Commencé à "
                    f"{t['depuis']}. Tu peux changer de page, la création continue. <a href='/tache/{tache.id}'>Voir le journal</a></p></section>")
        if tache.fin != "réussie":
            nom = tache.lab
            reprise = (f"<button type='button' data-action='/infra/{e(q(nom))}/reprendre'>Réessayer</button>"
                       f"<a class='bouton secondaire' href='/creer?infra={e(q(nom))}'>Corriger la description</a>" if nom else "")
            return (f"<section class='panneau encadre echec'><h2>{e(tache.titre)} : pas terminé</h2><p class='alerte'>{e(tache.erreur())}</p>"
                    f"<div class='ligne'>{reprise}<a class='bouton secondaire' href='/tache/{tache.id}'>Voir le journal</a></div></section>")
        return self._pret(tache)

    def _pret(self, tache) -> str:
        if tache.action == "appliquer":
            return (f"<section class='panneau encadre pret'><h2>Modification terminée</h2><p>L'infra {e(tache.lab)} est à jour et "
                    "vérifiée.</p><a class='bouton' href='#mes-vms'>Voir mes VMs</a></section>")
        try:
            lab = self.app.lab(tache.hyperviseur, tache.lab)
            _, plan = self.app.plan(lab["fichier"], tache.hyperviseur)
            secrets_lab = self.app.secrets(tache.hyperviseur, tache.lab)
            etats, _ = self._etats(tache.hyperviseur, tache.lab)
        except Exception as exc:  # noqa: BLE001 - le lab est créé : seule sa présentation manque
            return (f"<section class='panneau encadre pret'><h2>Ton lab est prêt</h2><p class='discret'>Détails indisponibles : {e(exc)}</p>"
                    "<a class='bouton' href='#mes-vms'>Voir mes VMs</a></section>")
        return ("<section class='panneau encadre pret'><h2>Ton lab est prêt</h2>"
                f"{self._liens(tache.hyperviseur, plan, etats)}<h3>Identifiants</h3>{self._identifiants(plan, secrets_lab)}"
                f"<div class='ligne'><a class='bouton' href='#mes-vms'>Voir mes VMs</a><a class='bouton secondaire' "
                f"href='/lab/{tache.hyperviseur}/{e(q(tache.lab))}'>Tous les détails</a></div></section>")

    @staticmethod
    def adresses_web(plan, etats: list) -> list[tuple[str, str]]:
        """Sites ouvrables directement depuis ce PC (machines en NAT ou en bridge) : [(service, adresse)]."""
        sites = []
        par_nom = {x["nom"]: x for x in etats}
        for vm in plan.vms:
            web = [s for s in vm.services if s in ("glpi", "nextcloud")]
            etat = par_nom.get(vm.nom, {})
            if not web or vm.cartes[0].reseau not in RESEAUX_SIMPLES:
                continue
            adresse = f"127.0.0.1:{etat['port_web']}" if etat.get("port_web") else etat.get("vue")
            if adresse:
                sites += [("GLPI" if s == "glpi" else "Nextcloud", f"http://{adresse}") for s in web]
        return sites

    def _liens(self, hyperviseur: str, plan, etats: list) -> str:
        sites = "".join(f"<li><a href='{e(u)}' target='_blank' rel='noopener'>Ouvrir {e(s)}</a> <span class='mono discret'>{e(u)}</span></li>"
                        for s, u in self.adresses_web(plan, etats))
        return (f"<ul class='liens'>{sites}</ul>" if sites else "") + self._acces(hyperviseur, plan)

    def _identifiants(self, plan, secrets_lab: dict) -> str:
        from forgewright import fiche as fiches_vm

        lignes = ""
        for f in fiches_vm.fiches(plan):
            for a in f.acces:
                if not a.cle or a.identifiant.startswith("svc-") or "DSRM" in a.usage or a.usage.startswith("base "):
                    continue
                lignes += (f"<tr><td><b>{e(f.nom)}</b></td><td>{e(a.usage)}</td><td class='mono'>{e(a.identifiant)}</td>"
                           f"<td>{self._secret(secrets_lab.get(a.cle, ''))}</td></tr>")
        return (f"<div class='defile'><table><tr><th>Machine</th><th>Pour</th><th>Identifiant</th><th>Mot de passe</th></tr>{lignes}</table></div>"
                if lignes else "<p class='discret'>Aucun compte créé par ForgeWright.</p>")

    @staticmethod
    def _secret(valeur: str) -> str:
        if not valeur:
            return "<span class='discret'>absent du coffre</span>"
        return (f"<span class='secret-champ'><span class='mono secret' hidden>{e(valeur)}</span><span class='points'>••••••••</span>"
                "<button type='button' class='discret-bouton' data-voir>Voir</button></span>")

    # Mes VMs ----------------------------------------------------------------------------------------------
    def mes_vms(self) -> str:
        """Toutes les VM gérées, rangées par infra ; rechargé par app.js à la fin de chaque action."""
        self._parc = {}
        groupes, seules = "", ""
        for lab in self.app.labs():
            etats, erreur = self._etats(lab["hyperviseur"], lab["nom"])
            if lab["seule"] and lab["complet"]:
                seules += "".join(self._vm(lab["hyperviseur"], lab["nom"], m, lab) for m in etats) + erreur
            else:
                groupes += self._groupe_lab(lab, etats, erreur)
        for (hyperviseur, groupe), vms in self._adoptees().items():
            if not groupe:
                seules += "".join(self._vm(hyperviseur, f"@{hyperviseur}", m) for m in vms)
                continue
            groupes += self._groupe(f"g-{hyperviseur}-@{groupe}", groupe, badge(COURTS[hyperviseur]) + badge("créée hors ForgeWright"),
                                    vms, "".join(self._vm(hyperviseur, f"@{hyperviseur}", m) for m in vms), "")
        if seules:
            groupes += self._groupe("g-seules", "VM seules", "", None, seules, "")
        for b in self._brouillons():
            nom = e(q(b.lab))
            tache = next((t for t in self.app.en_cours() if t.cible == f"lab-{b.lab}"), None)
            action = (f"<button type='button' class='petit occupe' disabled>{EN_COURS['deployer']}</button>" if tache else
                      f"<a class='bouton petit' href='/creer?infra={nom}'>Terminer</a>"
                      + self._suppression(f"/infra/{nom}/supprimer", b.lab, "Supprime seulement cette description : aucune VM n'a été créée."))
            groupes += (f"<div class='groupe brouillon'><div class='vm'><div class='vm-nom'><b>{e(b.lab)}</b><span class='discret'>pas encore "
                        f"créée</span></div><div class='vm-actions'>{action}</div></div></div>")
        vide = "<p class='discret'>Aucune VM pour l'instant : crée la première juste au-dessus.</p>"
        return f"<h2>Mes VMs {aide('mesvms')}</h2><div class='pile'>{groupes or vide}</div>"

    @staticmethod
    def _groupe(identifiant: str, titre: str, badges: str, vms: list | None, lignes: str, actions: str) -> str:
        compte = f"{sum(1 for m in vms if m.get('allumee'))} sur {len(vms)} en marche" if vms is not None else ""
        return (f"<details class='groupe' open id='{e(identifiant)}'><summary><span class='groupe-titre'>{e(titre)}</span>{badges}"
                f"<span class='discret'>{compte}</span></summary>{actions}{lignes}</details>")

    def _groupe_lab(self, lab: dict, etats: list, erreur: str) -> str:
        nom, h = lab["nom"], lab["hyperviseur"]
        base = f"/lab/{h}/{e(q(nom))}"
        tache = self.app.derniere(f"lab-{nom}")
        occupee = tache is not None and not tache.fin
        if occupee:
            actions = f"<button type='button' class='petit occupe' disabled>{e(EN_COURS.get(tache.action, 'Action en cours'))}...</button>"
        else:
            bouton = lambda a, t: f"<button type='button' class='secondaire petit' data-action='{base}/{a}'>{t}</button>"  # noqa: E731
            actions = ""
            if not lab["complet"] and assistant.existe(self.params, nom):
                actions += f"<button type='button' class='petit' data-action='/infra/{e(q(nom))}/reprendre'>Reprendre la création</button>"
            if any(not m.get("allumee") for m in etats):
                actions += bouton("demarrer", "Tout démarrer")
            if any(m.get("allumee") for m in etats):
                actions += bouton("arreter", "Tout arrêter")
            if assistant.existe(self.params, nom):
                actions += f"<a class='bouton secondaire petit' href='/creer?infra={e(q(nom))}'>Modifier</a>"
            actions += f"<a class='bouton secondaire petit' href='{base}'>Détails et mots de passe</a>"
            actions += self._suppression(f"{base}/detruire", nom, "Supprime toutes les VM de cette infra et leurs mots de passe. "
                                                                  "Les modèles restent.", "Supprimer l'infra", taper=True)
        echec = self._echec(tache)
        etat = "" if lab["complet"] or occupee else badge("création pas terminée", "attention")
        return self._groupe(f"g-{h}-{nom}", nom, badge(COURTS[h]) + etat, etats,
                            erreur + "".join(self._vm(h, nom, m, lab, occupee) for m in etats),
                            f"<div class='groupe-actions'>{actions}</div>{echec}")

    def _echec(self, tache) -> str:
        if tache is None or not tache.fin or tache.fin == "réussie" or tache.vue:
            return ""
        return (f"<div class='alerte vm-erreur' role='alert'><span><b>{e(tache.titre)} : pas réussi.</b> {e(tache.erreur())}</span>"
                f"<span class='ligne'><a href='/tache/{tache.id}'>Voir le journal</a><button type='button' class='discret-bouton' "
                f"data-action='/tache/{tache.id}/vu'>Fermer</button></span></div>")

    @staticmethod
    def _suppression(action: str, nom: str, texte: str, libelle: str = "Supprimer", taper: bool = False) -> str:
        champ = (f"<label>Tape <b>{e(nom)}</b> pour confirmer<input type='text' name='confirmer' required></label>" if taper else
                 f"<input type='hidden' name='confirmer' value='{e(nom)}'>")
        return (f"<details class='suppression'><summary class='bouton danger petit'>{e(libelle)}</summary><form method='post' action='{action}' "
                f"data-formulaire class='bulle'><p>{e(texte)}</p>{champ}<button class='danger petit'>Oui, supprimer</button></form></details>")

    def _vm(self, h: str, lab: str, m: dict, infos: dict | None = None, occupee: bool = False) -> str:
        """Une VM : état, actions, et sous elle l'erreur de la dernière action."""
        adoptee = lab.startswith("@")
        cle = m.get("ref") or m["nom"]
        base = f"/lab/{h}/{e(q(lab))}/vm/{e(q(cle))}"
        tache = self.app.derniere(f"vm-{lab}-{cle}")
        if infos and infos["seule"] and (tache is None or tache.fin):
            tache = next((t for t in (self.app.derniere(f"lab-{lab}"),) if t is not None and (tache is None or t.debut > tache.debut)), tache)
        en_cours = tache is not None and not tache.fin
        bouton = lambda a, t, c="secondaire": f"<button type='button' class='{c} petit' data-action='{base}/{a}'>{t}</button>"  # noqa: E731
        if en_cours:
            actions = f"<button type='button' class='petit occupe' disabled>{e(EN_COURS.get(tache.action, 'Action en cours'))}...</button>"
        elif not m["existe"]:
            actions = bouton("relacher", "Retirer de la liste") if adoptee else ""
        else:
            actions = (bouton("arreter", "Arrêter") if m.get("allumee") else bouton("demarrer", "Démarrer", "")) + \
                bouton("console", "Écran") + bouton("instantane", "Instantané")
            if infos and infos["seule"]:
                actions += f"<a class='bouton secondaire petit' href='/lab/{h}/{e(q(lab))}'>Mots de passe</a>"
                actions += self._suppression(f"/lab/{h}/{e(q(lab))}/detruire", lab, f"Supprime définitivement {m['nom']} et ses disques.")
            elif m["modele"] != "opnsense":
                texte = f"Supprime définitivement {m['nom']} et ses disques." + (
                    " Cette VM n'a pas été créée par ForgeWright : vérifie qu'aucune autre VM n'en est une copie liée." if adoptee else "")
                actions += self._suppression(f"{base}/supprimer", cle, texte)
            if adoptee:
                actions += bouton("relacher", "Ne plus gérer")
            if occupee:
                actions = ""
        systeme = NOMS_MODELES.get(m["modele"], COURTS[h] if adoptee else m["modele"])
        adresse = m.get("vue") or ("adresse automatique" if m["adresse"] == "dhcp" else m["adresse"].split("/")[0])
        site = f"<a href='http://127.0.0.1:{int(m['port_web'])}' target='_blank' rel='noopener'>ouvrir le site</a>" if m.get("port_web") and m.get("allumee") else ""
        if m["modele"] == "opnsense":
            adresse = "relie les zones"
        return (f"<div class='vm' id='vm-{e(h)}-{e(lab)}-{e(cle)}'><div class='vm-nom'><b>{e(m['nom'])}</b><span class='discret'>{e(systeme)}</span></div>"
                f"<div class='vm-reseau mono'>{'' if adoptee else e(adresse)} {site}</div><div>{self._etat_vm(m)}</div>"
                f"<div class='vm-actions'>{actions}</div>{self._echec(tache)}</div>")

    @staticmethod
    def _etat_vm(m: dict) -> str:
        if not m["existe"]:
            return badge("introuvable", "ko")
        if m.get("allumee"):
            return badge("en marche" if m.get("pret", True) else "premier démarrage", "ok")
        return badge("éteinte")

    def _inventaire(self, hyperviseur: str) -> dict:
        """VM vues par l'hyperviseur, lues une seule fois par affichage : {identifiant en minuscules : VM}."""
        if hyperviseur not in self._parc:
            try:
                self._parc[hyperviseur] = {v["ref"].lower(): v for v in adoption.inventaire(self.params, hyperviseur)}
            except Exception:  # noqa: BLE001 - hyperviseur désinstallé ou muet : VM affichées « introuvable »
                self._parc[hyperviseur] = {}
        return self._parc[hyperviseur]

    def _adoptees(self) -> dict:
        groupes: dict = {}
        for vm in adoption.adoptees(self.params):
            vue = self._inventaire(vm["hyperviseur"]).get(vm["ref"].lower())
            groupes.setdefault((vm["hyperviseur"], vm["groupe"]), []).append(
                {"nom": vue["nom"] if vue else vm["nom"], "ref": vm["ref"], "modele": "", "adresse": "-",
                 "existe": vue is not None, "allumee": bool(vue and vue["allumee"])})
        return dict(sorted(groupes.items()))

    def _brouillons(self) -> list:
        deployees = {l["nom"] for l in self.app.labs()}
        return [i for i in catalogue.infras(self.params) if i.origine == "perso" and i.lab not in deployees and i.nom == i.lab]

    def autres(self) -> str:
        """VM de l'hyperviseur créées sans ForgeWright ; celles d'un même dossier s'ajoutent ensemble."""
        hyps = catalogue.hyperviseurs()
        blocs = ""
        for h in ("virtualbox", "vmware"):
            if not hyps[h]["present"]:
                continue
            try:
                vms = adoption.autres(self.params, h)
            except Exception as exc:  # noqa: BLE001
                blocs += f"<p class='alerte'>{e(COURTS[h])} : liste indisponible ({e(exc)})</p>"
                continue
            groupes: dict[str, list] = {}
            for vm in vms:
                groupes.setdefault(vm["groupe"] or "", []).append(vm)
            for groupe, membres in sorted(groupes.items()):
                refs = lambda liste: "".join(f"<input type='hidden' name='ref' value='{e(v['ref'])}'>" for v in liste)  # noqa: E731
                bouton = lambda liste, texte: (f"<form method='post' action='/adopter/{h}' data-formulaire>{refs(liste)}"  # noqa: E731
                                               f"<button class='secondaire petit'>{texte}</button></form>")
                lignes = "".join(f"<div class='vm autre'><div class='vm-nom'><b>{e(v['nom'])}</b></div><div>"
                                 f"{badge('en marche', 'ok') if v['allumee'] else badge('éteinte')}</div><div class='vm-actions'>"
                                 f"{'' if groupe else bouton([v], 'Gérer avec ForgeWright')}</div></div>" for v in membres)
                tete = (f"<div class='entre groupe-tete'><span><b>{e(groupe)}</b> {badge(COURTS[h])}</span>"
                        f"{bouton(membres, 'Gérer avec ForgeWright')}</div>" if groupe else
                        f"<div class='groupe-tete'>{badge(COURTS[h])}</div>")
                blocs += f"<div class='groupe'>{tete}{lignes}</div>"
        return (f"<p class='discret'>VM que tu as créées sans ForgeWright. Les gérer ici ne change rien à leur contenu. {aide('adoption')}</p>"
                f"<div class='pile'>{blocs or '<p class=discret>Aucune autre VM.</p>'}</div>")

    # Détails d'une infra --------------------------------------------------------------------------------------
    def lab(self, hyperviseur: str, nom: str, secrets_lab: dict | None = None) -> str:
        lab = self.app.lab(hyperviseur, nom)
        etats, avertissement = self._etats(hyperviseur, nom)
        base = f"/lab/{hyperviseur}/{e(q(nom))}"
        try:
            topo, plan = self.app.plan(lab["fichier"], hyperviseur)
        except Exception as exc:  # noqa: BLE001 - fichier déplacé ou modifié à la main : la page reste lisible
            topo, plan, erreur_plan = None, None, str(exc)
        else:
            erreur_plan = ""
        controle = self.app.derniere(f"lab-{nom}")
        resultat = ""
        if controle is not None and controle.action == "verifier":
            resultat = (f"<p class='{'note ok' if controle.fin == 'réussie' else 'alerte' if controle.fin else 'discret'}'>"
                        + ("Tous les contrôles sont réussis." if controle.fin == "réussie" else e(controle.erreur()) if controle.fin
                           else "Contrôles en cours...") + f" <a href='/tache/{controle.id}'>Voir le journal</a></p>")
        documentation = (f"<a class='bouton secondaire' href='/infra/{e(q(nom))}/documentation'>Télécharger la documentation (.md)</a>"
                         if plan else "")
        contenu = (f"<div class='entre'><h1><em>{e(nom)}</em></h1>{badge(LIBELLES[hyperviseur])}</div>{avertissement}"
                   f"<div class='ligne espace'><a class='bouton' href='/creer#mes-vms'>Mes VMs</a><button type='button' class='secondaire' "
                   f"data-action='{base}/verifier' data-recharger>Vérifier que tout marche</button>{documentation}</div>{resultat}")
        if plan:
            contenu += self._liens(hyperviseur, plan, etats)
            demande = (f"<form method='post' action='{base}/secrets'><button class='secondaire'>Afficher les mots de passe</button></form>"
                       if secrets_lab is None else f"<p class='note'>Mots de passe affichés sur cette page seulement. <a href='{base}'>Les masquer</a></p>")
            contenu += (f"<h2>Fiche de chaque machine</h2>{demande}<div class='espace'>"
                        f"{self._fiches(plan, secrets_lab, {x['nom']: x for x in etats})}</div>")
            if topo.zones:
                contenu += f"<h2>Plan réseau</h2>{self._zones(topo, plan)}"
        else:
            contenu += f"<h2>Fiche du lab</h2><p class='discret'>Indisponible : {e(erreur_plan)}</p>"
        journaux = self.app.journaux(nom)
        if journaux:
            contenu += "<details class='panneau depliant espace'><summary>Derniers journaux</summary><ul>" + "".join(
                f"<li><a href='/journal/{e(q(j.name))}'>{e(j.name)}</a></li>" for j in journaux) + "</ul></details>"
        return self.page(nom, contenu, "vms", "<div class='fil'><a href='/creer#mes-vms'>Mes VMs</a> / " + e(nom) + "</div>")

    # Morceaux communs -----------------------------------------------------------------------------
    def _etats(self, hyperviseur: str, nom: str) -> tuple[list, str]:
        try:
            if hyperviseur == "vmware":
                from forgewright import lab as labs_vmware
                return labs_vmware.etat_lab(self.params, nom), ""
            from forgewright import virtualbox_lab as vl
            return vl.etat_lab(self.params, nom), ""
        except Exception as exc:  # noqa: BLE001 - hyperviseur absent ou qui ne répond pas : la page reste lisible
            return [], f"<p class='alerte'>État des machines indisponible : {e(exc)}</p>"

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
            return f"<p class='discret'>Adresses des services indisponibles : {e(exc)}</p>"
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
        return (f"<h3 class='espace'>Services publiés en HTTPS</h3><ul class='liens'>{liens}</ul>"
                f"<details class='depliant'><summary>À faire une fois pour que ces liens s'ouvrent</summary>{etapes}</details>")

    # Modèles --------------------------------------------------------------------------------------------------
    def modeles(self) -> str:
        hyps = catalogue.hyperviseurs()
        presents = [h for h in ("virtualbox", "vmware") if hyps[h]["present"]]
        cartes = ""
        for m in catalogue.modeles(self.params):
            etats = ""
            for h in presents:
                pris_en_charge = h == "vmware" or m["virtualbox"]["pris_en_charge"]
                tache = self.app.derniere(f"modele-{h}-{m['nom']}")
                detail, action = "", ""
                if not pris_en_charge:
                    etat = badge("non disponible")
                    detail = "pas encore possible sous VirtualBox"
                elif tache is not None and not tache.fin:
                    etat = f"<button type='button' class='petit occupe' disabled>Préparation en cours...</button>"
                elif m[h]["pret"]:
                    etat = badge("prêt", "ok")
                    detail = m["vmware"]["etat"].partition("(")[2].rstrip(")") if h == "vmware" else m["virtualbox"]["version"].removeprefix(f"forgewright-{m['nom']}-")
                    detail = f"version {detail}" if h == "virtualbox" and detail else detail
                    action = self._bouton_modele(h, m["nom"], "Refaire")
                else:
                    etat = badge("à préparer", "attention")
                    action = self._bouton_modele(h, m["nom"]) if m["iso"] or m["iso_auto"] else "<a href='#iso'>ajouter l'ISO d'abord</a>"
                etats += (f"<div class='modele-etat'><b>{e(COURTS[h])}</b>{etat}<span class='discret'>{e(detail)}</span>{action}</div>{self._echec(tache)}")
            image = ("image présente" if m["iso"] else "image téléchargée toute seule" if m["iso_auto"] else "ISO à fournir (gratuit, voir plus bas)")
            reglages_txt = ("<details><summary>Réglages imposés</summary><ul>" + "".join(f"<li>{e(r)}</li>" for r in m["reglages"])
                            + "</ul></details>") if m["reglages"] else ""
            cartes += (f"<article class='carte'><h3>{e(NOMS_MODELES[m['nom']])}</h3><p>{e(m['description'])}</p><p class='discret'>{image} - "
                       f"environ {e(DUREES.get(m['nom'], ''))}</p>{etats}{reglages_txt}</article>")
        depot = self._echec(self.app.derniere("depot"))
        contenu = (f"<h1>Modèles <em>de VM</em></h1><p class='intro'>Un modèle est un système déjà installé. Il se prépare une seule fois, "
                   f"sans rien faire ; chaque VM en est ensuite une copie créée en quelques secondes. {aide('modeles')}</p>"
                   f"<div class='grille espace'>{cartes}</div><section class='panneau formulaire espace' id='iso'><h2>Ajouter un ISO Windows</h2>"
                   "<p class='discret'>Télécharge l'évaluation gratuite de Windows Server 2025 ou de Windows 11 Entreprise sur le site de Microsoft "
                   f"(Evaluation Center), puis colle ici le chemin du fichier.</p>{depot}<form method='post' action='/depot/enregistrer' class='ligne' "
                   "data-formulaire><input type='text' name='chemin' required aria-label='Chemin du fichier ISO' "
                   "placeholder='C:\\Users\\...\\Downloads\\...iso' size='56'><button>Ajouter</button></form></section>")
        return self.page("Modèles", contenu, "modeles")

    # Tâches ---------------------------------------------------------------------------------------------------
    def tache(self, tache) -> str:
        if tache.fin == "réussie":
            etat = "<p class='note ok'>Terminé.</p>"
        elif tache.fin:
            etat = f"<p class='alerte'>{e(tache.erreur())}</p>"
        else:
            etat = (f"<div class='entre'><p class='discret'>En cours depuis {tache.debut:%H:%M}. Tu peux quitter cette page, ça continue.</p>"
                    f"<form method='post' action='/tache/{tache.id}/interrompre'><button class='danger petit'>Interrompre</button></form></div>")
        journal = e("\n".join(tache.lignes))
        contenu = (f"<h1>{e(tache.titre)}</h1>{etat}<h2>Journal</h2>"
                   f"<pre class='journal' id='journal' data-source='/tache/{tache.id}/lignes' data-fin='{'1' if tache.fin else '0'}' "
                   f"data-lignes='{len(tache.lignes)}'>{journal}</pre>"
                   f"<details class='espace'><summary>Commande équivalente</summary><pre class='commande'>{e(tache.commande)}</pre></details>"
                   f"<p><a class='bouton secondaire' href='{e(tache.retour)}'>Retour</a></p>")
        return self.page(tache.titre, contenu)

    def journal(self, nom: str) -> str:
        chemin = self.params.journaux / Path(nom).name  # jamais de chemin hors du dossier des journaux
        if Path(nom).name != nom or chemin.suffix != ".log" or not chemin.is_file():
            raise ValueError("journal introuvable")
        texte = chemin.read_text(encoding="utf-8", errors="replace")
        return self.page(nom, f"<h1>Journal</h1><p class='discret'>{e(nom)}</p><pre class='journal'>{e(texte)}</pre>")
