"""Pages de l'interface locale (HTML rendu côté serveur, sans dépendance).

Une page fait l'essentiel : « Créer mon lab », avec la création en haut et « Mes VMs » en bas. Les morceaux qui
changent (Mes VMs, suivi d'une création, pare-feu du projet, résumé) sont des fragments HTML que app.js recharge sans changer de page.
Tout texte venant d'un fichier, d'un formulaire ou d'une commande est échappé.
"""

from __future__ import annotations

import html
import urllib.parse
from pathlib import Path

from forgewright import __version__, adoption, assistant, catalogue, creation, guide, partage, projets, reglages, seance
from forgewright.creation import EXPLICATIONS, FONCTIONS, NOMS_MODELES, TAILLES, ZONES_COCHEES
from forgewright.modeles import CATALOGUE
from forgewright.ressources_pc import go, resume as ressources
from forgewright.topologie import RESEAUX_SIMPLES

LIBELLES = catalogue.HYPERVISEURS
ZONES_PF = ("serveurs", "clients", "dmz", "admin")   # proposées pour un pare-feu installé seul
ROMAINS = ("I", "II", "III", "IV")
COURTS = {"vmware": "VMware", "virtualbox": "VirtualBox", "proxmox": "Proxmox"}
DUREES = {"debian13": "15 min", "opnsense": "10 à 15 min", "winserver2025-core": "25 à 40 min",
          "winserver2025-gui": "25 à 40 min", "win11": "30 à 45 min"}
EN_COURS = {"demarrer": "Démarrage en cours", "arreter": "Arrêt en cours", "console": "Ouverture en cours",
            "instantane": "Instantané en cours", "supprimer": "Suppression en cours", "detruire": "Suppression en cours",
            "deployer": "Création en cours", "appliquer": "Modification en cours", "verifier": "Contrôles en cours",
            "revenir": "Retour au départ en cours", "poser-depart": "Point de départ en cours", "reparer": "Réparation en cours",
            "ouvrir": "Ouverture depuis ce PC", "fermer": "Fermeture de l'accès",
            "entrainer": "Préparation de l'entraînement", "verifier-travail": "Vérification du travail", "finir-entrainement": "Fin de l'entraînement"}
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


def icone(chiffre: str) -> str:
    return f"<span class='icone' aria-hidden='true'>{chiffre}</span>"


def url_projet(identifiant: str) -> str:
    return f"/projet/{q(identifiant or 'sans')}"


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
        onglets = (("/creer", "creer", "CRÉER MON LAB"), ("/creer#mes-vms", "vms", "MES VMS"), ("/modeles", "modeles", "MODÈLES"),
                   ("/guide", "guide", "GUIDE"), ("/infos", "accueil", "INFOS"))
        nav = "".join(f"<a href='{lien}'{' class=actif aria-current=page' if cle == actif else ''}>{libelle}</a>"
                      for lien, cle, libelle in onglets)
        verrou = ("<form method='post' action='/verrouiller'><button class='lien' title='Oublie le mot de passe "
                  "maître jusqu’au prochain déverrouillage'>Verrouiller</button></form>" if self.app.deverrouille else "")
        return self._document(titre, (
            "<a class='saut' href='#contenu'>Aller au contenu</a>"
            "<header><div class='entete-gauche'><a class='marque' href='/'><b>FORGEWRIGHT</b><small>LABS SISR</small></a>"
            f"<nav aria-label='Navigation principale'>{nav}</nav></div>"
            f"<div class='entete-droite'>{verrou}"
            f"<div class='quitter'><form method='post' action='/quitter' id='quitter'><button class='lien'>Quitter</button></form>{self._bulle_quitter()}</div></div>"
            f"</header><main id='contenu'>{self._bandeau_version()}{fil}{contenu}</main>{self._pastille()}"
            f"<footer><span>ForgeWright {e(__version__)} - licence MIT - accessible depuis ce PC seulement</span>"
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

    @staticmethod
    def _bulle_quitter() -> str:
        """Montrée par app.js au clic sur Quitter, seulement si des VM tournent encore."""
        return ("<form method='post' action='/quitter' id='bulle-quitter' class='bulle' role='dialog' aria-labelledby='quitter-texte' hidden>"
                "<p id='quitter-texte'></p><button name='eteindre' value='1' class='petit'>Les éteindre et quitter</button>"
                "<button name='eteindre' value='0' class='secondaire petit'>Quitter sans les éteindre</button>"
                "<button type='button' class='lien' data-rester>Annuler</button></form>")

    def allumees(self) -> int:
        """VM gérées par ForgeWright en marche en ce moment, tous projets confondus."""
        self.mes_vms()
        return self._allumees

    def extinction(self, tache) -> str:
        """« Les éteindre et quitter » : attente, ou ce qui a empêché une VM de s'éteindre."""
        if not tache.fin:
            return self.page("Extinction", (
                "<h1>Extinction <em>des VM</em></h1><p class='intro'>ForgeWright se fermera tout seul ensuite. Compte moins d'une minute en général.</p>"
                f"<section class='panneau pile' data-tache='{tache.id}'><b data-libelle role='status'>{e(tache.resume()['libelle'] or 'Démarrage...')}</b>"
                "<div data-niveau><span class='barre indeterminee'><span></span></span></div></section>"))
        return self.page("Extinction", (
            f"<h1>Extinction <em>pas terminée</em></h1><p class='alerte'>{e(tache.erreur())}</p><form method='post' action='/quitter' class='ligne espace'>"
            "<a class='bouton' href='/creer#mes-vms'>Revenir à Mes VMs</a><button name='eteindre' value='0' class='secondaire'>Quitter quand même</button></form>"))

    def fermee(self, relance: bool = False) -> str:
        texte = ("La nouvelle version s'ouvre dans une autre fenêtre. Celle-ci se ferme toute seule ; si elle reste là, ferme-la avec sa croix." if relance else
                 "Cette fenêtre se ferme toute seule ; si elle reste là, ferme-la avec sa croix. Pour revenir : icône ForgeWright.")
        return self._document("ForgeWright fermé", "<main class='verrou'><div class='panneau'><img src='/static/forgewright.png' alt='' width='96' height='96'>"
                              f"<h1>ForgeWright <em>est fermé</em></h1><p>{texte}</p></div></main>",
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
        pc = ressources(self.params.racine)
        installes = [h for h in catalogue.LOCAUX if hyps[h]["present"]]
        prets = {h: sum(1 for m in modeles if m[h]["pret"]) for h in installes}
        possibles = {h: sum(1 for m in modeles if h == "vmware" or m["virtualbox"]["pris_en_charge"]) for h in installes}
        meilleur = max(installes, key=lambda h: prets[h], default="")

        def pas(texte: str, etat: str, classe: str) -> str:
            return f"<li><span>{texte}</span><span class='mono {classe}'>{e(etat)}</span></li>"

        etapes = (
            pas("Hyperviseur : " + e(" et ".join(COURTS[h] for h in installes)), "détectés" if len(installes) > 1 else "détecté", "ok")
            if installes else pas("Installe VirtualBox (virtualbox.org) ou VMware Workstation Pro, gratuits, puis relance ForgeWright.",
                                  "à installer", "attention"))
        etapes += pas("Mot de passe maître", "choisi", "ok")
        if meilleur:
            n, tout = prets[meilleur], possibles[meilleur]
            etapes += pas(f"<a href='/modeles'>Modèles de VM</a> ({COURTS[meilleur]})", f"{n} sur {tout} prêt{'s' if n > 1 else ''}",
                          "ok" if n == tout else "attention")
        pret = any(prets.values())
        etat = badge("tu peux commencer", "ok") if pret else badge("il manque un modèle" if installes else "il manque un hyperviseur", "attention")
        visible = reglages.lire(self.params)["vm_visibles"]
        reglage = (
            "<form method='post' action='/reglages' class='entre reglage'><input type='hidden' name='retour' value='/infos'>"
            f"<input type='hidden' name='vm_visibles' value='{'0' if visible else '1'}'>"
            f"<span>Au démarrage d'une VM, sa fenêtre {'<b>s’ouvre</b>' if visible else '<b>reste cachée</b>'}.</span>"
            f"<button class='lien'>{'La cacher' if visible else 'L’ouvrir'}</button></form>")

        def jauge(nom: str, libre: int, total: int) -> str:
            return (f"<div class='jauge'><div class='entre'><span>{nom}</span><b>{go(libre)} libres sur {go(total)}</b></div>"
                    f"{barre(total - libre, total)}</div>")

        cartes = "".join(
            f"<li class='panneau carte-etape'><div class='tete'>{icone(chiffre)}<h3>{titre}</h3></div><p>{texte}</p></li>"
            for chiffre, titre, texte in zip(ROMAINS, ("Choisir", "Cocher", "Forger", "S'entraîner"), (
                "Une VM seule pour essayer, ou une infra avec son pare-feu et ses zones.",
                "Ce que chaque machine doit faire : Active Directory, GLPI, Nextcloud...",
                "ForgeWright crée les machines, les configure et teste le réseau.",
                "Fais ton TP, puis reviens au départ en un clic pour le refaire.")))
        contenu = (
            "<section class='accueil'><div class='accroche'><h1>Forge ton lab.<br><em>Entraîne-toi.</em></h1>"
            "<p>Choisis une VM ou toute une infra : ForgeWright la crée, la configure et vérifie que tout marche.</p>"
            "<div class='ligne'><a class='bouton geant' href='/creer'>Créer mon lab</a><a class='suite' href='/guide'>Ouvrir le guide</a></div></div>"
            f"<div class='panneau ombre-portee'><div class='entre'><h2 class='blanc'>Premiers pas</h2>{etat}</div><ul class='pas'>{etapes}</ul>"
            f"<h2 class='blanc'>Ce PC</h2>{jauge('Mémoire', pc['memoire_dispo'], pc['memoire_totale'])}"
            f"{jauge('Disque', pc['disque_libre'], pc['disque_total'])}{reglage}</div></section>"
            f"<h2 class='grand-titre'>Comment ça marche</h2><ol class='etapes'>{cartes}</ol>")
        return self.page("Infos", contenu, "accueil")

    def guide(self) -> str:
        sommaire = "".join(f"<li><a href='#{cle}'>{e(titre)}</a></li>" for cle, titre, _ in guide.SECTIONS)
        corps = "".join(f"<section id='{cle}' class='panneau'><h2>{e(titre)}</h2>{texte}</section>"
                        for cle, titre, texte in guide.SECTIONS)
        return self.page("Guide", "<h1>Guide <em>complet</em></h1><div class='guide'><nav class='panneau sommaire' "
                                  f"aria-label='Sommaire du guide'><ol>{sommaire}</ol></nav><div class='pile'>{corps}</div></div>", "guide")

    # Créer mon lab ------------------------------------------------------------------------------------
    def creer(self, exemple: str = "", infra: str = "", onglet: str = "", projet: str = "") -> str:
        """exemple : point de départ ; infra : infra à modifier ou à terminer ; projet : projet choisi d'avance."""
        donnees: dict = {}
        if infra:
            donnees = assistant.lire(self.params, infra)
        elif exemple:
            donnees = creation.lire_exemple(self.params, exemple)
        projets.synchroniser(self.params, self.app.labs())
        deploye = self.app.deploiement(infra) if infra else None
        onglet = "infra" if donnees else (onglet if onglet in ("vm", "infra") else "vm")
        site = donnees.get("site", {}).get("id") or assistant.site_libre(self.params)
        choisi = projet if projets.existe(self.params, projet) else projets.SANS if projet == "sans" else projets.dernier(self.params)
        nom_projet = projets.nom(self.params, projets.place(self.params, projets.cle_lab(infra))) if infra else ""
        nom_affiche = nom_projet if nom_projet not in ("", "Sans projet") else infra
        titre = (f"Modifier <em>{e(nom_affiche)}</em>" if deploye else f"Terminer <em>{e(nom_affiche)}</em>" if infra else "Créer <em>mon lab</em>")
        bouton_onglet = lambda v, t: (f"<label><input type='radio' name='onglet' value='{v}'{_coche(onglet == v)}><span>{t}</span></label>")  # noqa: E731
        tete = (f"<div class='entre'><div class='tete'>{icone('II')}<h2>{'Machines' if infra else 'Créer'}</h2></div>"
                + ("<a class='suite' href='/creer'>Annuler</a><input type='hidden' name='onglet' value='infra'>" if infra else
                   f"<div class='onglets' role='radiogroup' aria-label='Que créer ?'>{bouton_onglet('vm', 'Une VM')}{bouton_onglet('infra', 'Une infra')}</div>")
                + "</div>")
        formulaire = (
            "<form id='creation' method='post' action='/creer' class='atelier' autocomplete='off'>"
            f"<input type='hidden' name='infra' value='{e(infra)}'><input type='hidden' name='exemple' value='{e(exemple)}'>"
            f"{self._mon_pc(donnees.get('hyperviseur', ''), deploye, choisi, bool(infra))}"
            f"<section class='panneau creation'>{tete}"
            + ("" if infra else f"<div data-onglet='vm' class='colonne'>{self._onglet_vm(choisi)}</div>")
            + f"<div data-onglet='infra' class='colonne'>{self._onglet_infra(donnees, exemple, infra, deploye, site)}</div>"
            + self._avance(donnees, site, deploye)
            + f"<div id='resume' class='colonne' aria-live='polite'><div class='ligne'><button class='grand' disabled>{'Appliquer' if deploye else 'Créer'}</button></div></div>"
            f"<div id='suivi'>{self.suivi()}</div></section></form>")
        nouveau = ("<form method='post' action='/projet/creer' data-formulaire id='nouveau-projet' class='bloc doux ligne' hidden>"
                   "<label class='large'>Nom du nouveau projet<input type='text' name='nom' maxlength='40' required "
                   "placeholder='ex. TP GLPI, Épreuve E6'></label><button class='petit'>Créer le projet</button></form>")
        contenu = (f"<h1>{titre}</h1><p class='intro'>Un champ vide prend la valeur écrite en gris. "
                   "Perdu ? Clique sur un <b>?</b>.</p>"
                   "<noscript><p class='alerte'>Cette page a besoin de JavaScript : active-le pour 127.0.0.1.</p></noscript>"
                   f"{formulaire}<section id='mes-vms' class='panneau'><div class='entre'><div class='tete'>{icone('III')}<h2>Mes VMs</h2>{aide('mesvms')}</div>"
                   "<div class='ligne'><button type='button' class='lien' data-action='/fin-de-seance' data-fin-seance hidden "
                   "title='Arrête proprement toutes les VM, tous projets confondus'>Fin de séance : tout éteindre</button>"
                   "<button type='button' class='lien' data-replier>Tout replier</button>"
                   "<button type='button' class='lien' data-ouvrir='ouvrir-projet' aria-expanded='false'>Ouvrir un projet partagé</button>"
                   "<button type='button' class='secondaire petit' data-ouvrir='nouveau-projet' aria-expanded='false'>+ Nouveau projet</button></div></div>"
                   "<section id='ouvrir-projet' class='detail' hidden><div class='entre'><h4>Ouvrir <em>un projet partagé</em></h4>"
                   "<button type='button' class='lien' data-ouvrir='ouvrir-projet'>Fermer</button></div><div class='fichier'><span id='fichier-nom'>Choisis le fichier "
                   "reçu : il se termine par <b>.forgewright.yml</b></span><label class='bouton secondaire petit'>Choisir le fichier"
                   "<input type='file' id='fichier-projet' accept='.yml,.yaml'></label></div><div id='projet-recu' aria-live='polite'></div></section>"
                   f"{nouveau}<div id='mes-vms-liste'>{self.mes_vms()}</div>"
                   "<details class='volet autres' id='autres'><summary><span class='volet-titre'>Mes autres VM, créées sans ForgeWright</span></summary>"
                   "<div id='autres-contenu' class='volet-corps'><p class='discret'>Recherche des VM...</p></div></details></section>")
        return self.page("Modifier" if deploye else "Créer mon lab", contenu, "creer")

    def _mon_pc(self, choisi: str, deploye, projet: str, modification: bool) -> str:
        hyps = catalogue.hyperviseurs()
        premier = choisi or next((h for h in ("virtualbox", "vmware") if hyps[h]["present"]
                                  and "opnsense" in catalogue.modeles_prets(self.params, h)),
                                 next((h for h in ("virtualbox", "vmware") if hyps[h]["present"]), ""))
        cartes = ""
        for h in ("virtualbox", "vmware"):
            present = hyps[h]["present"]
            bloque = not present or (deploye and h != deploye["hyperviseur"])
            cartes += (f"<label class='option{' inactif' if bloque else ''}'><input type='radio' name='hyperviseur' value='{h}'"
                       f"{_coche(h == premier and present)}{' disabled' if bloque else ''}><b>{e(LIBELLES[h])}</b>"
                       f"<span class='{'ok' if present else 'discret'}'>{'détecté' if present else 'pas installé'}</span></label>")
        pc = ressources(self.params.racine)
        pare_feu = "" if modification else (f"<div data-onglet='vm'><h3>Pare-feu du projet {aide('parefeu')}</h3><div id='pare-feu'>"
                                            f"{self.pare_feu(projet, premier)}</div></div>")
        return (
            f"<aside class='panneau mon-pc'><div class='tete'>{icone('I')}<h2>Mon PC</h2></div>"
            f"<div><h3>Hyperviseur {aide('hyperviseur')}</h3><div class='choix'>{cartes}</div></div>{pare_feu}"
            f"<div><h3>Mémoire</h3><p><b>{go(pc['memoire_dispo'])} libres</b> sur {go(pc['memoire_totale'])}</p>"
            f"{barre(pc['memoire_totale'] - pc['memoire_dispo'], pc['memoire_totale'])}</div>"
            f"<div><h3>Disque</h3><p><b>{go(pc['disque_libre'])} libres</b> sur {go(pc['disque_total'])}</p>"
            f"{barre(pc['disque_total'] - pc['disque_libre'], pc['disque_total'])}</div></aside>")

    def pare_feu(self, projet: str, hyperviseur: str) -> str:
        """Pare-feu du projet choisi : ses zones s'il est là, sinon de quoi l'installer seul."""
        if projet in ("sans", projets.SANS):
            return "<p class='discret'>Choisis ou crée un projet pour avoir un pare-feu et des zones.</p>"
        nom = "" if projet == "nouveau" else projets.nom(self.params, projet)
        lab = None if projet == "nouveau" else projets.infra(self.params, projet)
        if lab is None and nom:   # en cours d'installation : pas encore dans l'hyperviseur
            enfants = [b.lab for b in self._brouillons() if projets.place(self.params, projets.cle_lab(b.lab)) == projet and not b.topo.sans_pare_feu]
            lab = {"nom": enfants[0], "hyperviseur": "", "complet": False} if enfants else None
        if lab is not None and assistant.existe(self.params, lab["nom"]):
            donnees = assistant.lire(self.params, lab["nom"])
            etats = self._etats(lab["hyperviseur"], lab["nom"])[0] if lab["hyperviseur"] else []
            fw = next((m for m in etats if m["modele"] == "opnsense"), None)
            occupe = self.app.occupe(f"lab-{lab['nom']}") if fw is None or not lab["complet"] else False
            etat = badge("création...", "attention") if occupe else self._etat_vm(fw) if fw else badge("pas terminé", "attention")
            site = donnees["site"]["id"]
            lignes = "".join(f"<tr><th scope='row'>{e(z)}</th><td class='mono'>10.{site}.{v['vlan']}.0/24</td></tr>"
                             for z, v in donnees.get("zones", {}).items())
            return (f"<div class='entre'><b>FW-01</b>{etat}</div><table class='zones-pf'><thead><tr><th scope='col'>Zone</th>"
                    f"<th scope='col'>Adresses</th></tr></thead><tbody>{lignes}</tbody></table>"
                    f"<a class='suite' href='/creer?infra={e(q(lab['nom']))}'>Modifier les zones</a>")
        site = assistant.site_libre(self.params)
        cases = "".join(f"<label class='case'><input type='checkbox' name='pf_zone' value='{z}'{_coche(z != 'admin')}><span>{z}</span>"
                        f"<span class='mono discret'>10.{site}.{assistant.ZONES[z][0]}.0/24</span></label>" for z in ZONES_PF)
        pret = "opnsense" in catalogue.modeles_prets(self.params, hyperviseur) if hyperviseur else True
        action = ("<button type='button' class='secondaire petit' data-installer>Installer le pare-feu</button>" if pret else
                  f"<p class='discret'>Son modèle est à préparer une fois.</p>{self._bouton_modele(hyperviseur, 'opnsense')}")
        return (f"<p>{'Ce projet n’en a pas encore.' if nom else 'Un nouveau projet n’en a pas.'} Coche les zones à créer :</p>"
                f"<div class='cases-pf'>{cases}</div>{action}")

    def _bouton_modele(self, hyperviseur: str, nom: str, libelle: str = "Préparer") -> str:
        """Lance la préparation d'un modèle sans quitter la page (bouton d'action, hors du formulaire de création)."""
        tache = self.app.derniere(f"modele-{hyperviseur}-{nom}")
        if tache is not None and not tache.fin:
            return badge("en préparation", "attention")
        return (f"<button type='button' class='secondaire petit' data-action='/modele/{hyperviseur}/{e(nom)}/construire' "
                f"title='Durée : {e(DUREES.get(nom, ''))}, sans rien faire'>{e(libelle)}</button>")

    def _options_modeles(self, choisi: str) -> str:
        return _choix([(m, NOMS_MODELES[m]) for m in ("debian13", "winserver2025-core", "winserver2025-gui", "win11", "libre")], choisi)

    def _fonctions(self, cle: str, ligne) -> str:
        """Fonctionnalités d'une machine, chacune avec une phrase d'explication ; app.js montre celles du système choisi."""
        cases = ""
        for fonction, (libelle, systemes) in FONCTIONS.items():
            if fonction == "dns":
                cases += (f"<input type='checkbox' name='{cle}_f' value='dns'{_coche('dns' in ligne.fonctions)} data-dns hidden disabled>")
                continue
            libelle = {"ad": "Active Directory et DNS", "dhcp": "Serveur DHCP", "domaine": "Joindre le domaine"}.get(fonction, libelle.split(" (")[0])
            attributs = {"ad": " data-ad", "domaine": " data-joindre"}.get(fonction, "")
            simple = "" if fonction in ("glpi", "nextcloud") else " data-zone-requise"
            cases += (f"<label class='fonction' data-systemes='{systemes}'{simple}><input type='checkbox' name='{cle}_f' value='{fonction}'"
                      f"{_coche(fonction in ligne.fonctions)}{attributs}><span><b>{e(libelle)}</b><small>{e(EXPLICATIONS[fonction])}</small></span></label>")
        return cases

    def _plus(self, cle: str, ligne) -> str:
        """Champs propres à Debian : paquets et script."""
        return (f"<label data-systemes='linux'>Paquets en plus<input type='text' name='{cle}_paquets' value='{e(ligne.paquets)}' "
                "placeholder='ex. htop curl vim'></label>"
                f"<label data-systemes='linux'>Script à exécuter<input type='text' name='{cle}_script' value='{e(ligne.script)}' "
                "placeholder='facultatif, ex. C:\\Scripts\\config.sh'></label>")

    def _champs_ressources(self, cle: str, ligne) -> str:
        return (f"<label>CPU<input type='text' inputmode='numeric' name='{cle}_processeurs' value='{e(ligne.processeurs)}' data-defaut='processeurs'></label>"
                f"<label>RAM (Go)<input type='text' inputmode='decimal' name='{cle}_memoire' value='{e(ligne.memoire)}' data-defaut='memoire'></label>"
                f"<label>Disque (Go)<input type='text' inputmode='numeric' name='{cle}_disque' value='{e(ligne.disque)}' data-defaut='disque' "
                "data-disque></label>")

    def options_projets(self, choisi: str) -> str:
        return _choix([*((p["id"], p["nom"]) for p in projets.liste(self.params)), ("sans", "Sans projet"), ("nouveau", "+ Nouveau projet...")],
                      choisi or "sans")

    def options_reseaux(self) -> str:
        """Toutes les zones, chacune marquée de son projet : app.js ne montre que celles du projet choisi."""
        sortie = ""
        for lab in self.app.labs():
            if not lab["pare_feu"] or not lab["complet"] or not assistant.existe(self.params, lab["nom"]):
                continue
            donnees = creation.en_place(self.params, lab["nom"])
            projet = projets.place(self.params, projets.cle_lab(lab["nom"]))
            annuaire = donnees["site"]["domaine"] if any("ad-foret" in m.get("roles", []) for m in donnees.get("machines", [])) else ""
            prefixe = "" if projet else f"{lab['nom']} : "
            sortie += "".join(
                f"<option value='infra:{e(lab['nom'])}:{e(z)}' data-projet='{e(projet or 'sans')}' data-annuaire='{e(annuaire)}' "
                f"data-hyperviseur-infra='{lab['hyperviseur']}'>{e(prefixe)}{'z' if prefixe else 'Z'}one {e(z)} (10.{donnees['site']['id']}.{v['vlan']}.0/24)</option>"
                for z, v in donnees.get("zones", {}).items())
        return sortie + ("<option value='nat'>NAT (Internet à travers ce PC)</option><option value='pont'>Bridge (même réseau que ce PC)</option>")

    def _onglet_vm(self, projet: str) -> str:
        ligne = creation.Ligne("v")
        return (
            f"<div class='bloc doux'><label><span>Ranger dans le projet {aide('projets')}</span><select name='projet' id='projet' data-projet-choix>{self.options_projets(projet)}</select></label>"
            f"<label data-nouveau hidden>Nom du nouveau projet<input type='text' name='projet_nom' maxlength='40' placeholder='{e(projets.nom_libre(self.params))}'></label></div>"
            "<div class='machine-vm colonne' data-machine='v'><div class='champs deux'>"
            f"<label>Système<select name='v_modele' data-modele>{self._options_modeles('debian13')}</select></label>"
            "<label>Nom<input type='text' name='v_nom' maxlength='15' data-defaut='nom'><small>Unique dans le projet</small></label>"
            f"<label><span>Réseau {aide('reseau')}</span><select name='v_zone' data-reseau>{self.options_reseaux()}</select></label>"
            f"<label data-ip-zone hidden><span>Adresse IP {aide('ip')}</span><input type='text' name='v_ip' data-defaut='ip'><small>Vide : première adresse libre de la zone</small></label></div>"
            "<label data-systemes='libre'>Fichier ISO du système<input type='text' name='v_iso' placeholder='C:\\ISO\\systeme.iso'></label>"
            f"<div class='bloc entre'><span>Ressources : <b data-ressources></b> {aide('ressources')}</span><button type='button' class='lien' "
            "data-ouvrir='v-res' aria-expanded='false'>Modifier CPU / RAM / disque</button></div>"
            f"<div class='champs trois' id='v-res' hidden>{self._champs_ressources('v', ligne)}</div>"
            f"<div class='fonctions' data-fonctions><h3>Fonctionnalités {aide('fonctions')}</h3>{self._fonctions('v', ligne)}"
            "<p class='discret' data-sans-zone hidden></p></div>"
            f"<div class='champs deux'>{self._plus('v', ligne)}</div></div>")

    def _onglet_infra(self, donnees: dict, exemple: str, infra: str, deploye, site: int) -> str:
        sans = donnees.get("pare-feu", {}).get("type") == "aucun"
        fixe = " readonly" if deploye else ""
        lignes = creation.lignes_de(donnees) if donnees else [creation.Ligne("m0")]
        zones = donnees.get("zones") or {z: {"vlan": assistant.ZONES[z][0]} for z in ZONES_COCHEES}
        cases = ""
        for nom, (vlan, role) in assistant.ZONES.items():
            prise = not sans and nom in zones
            cases += self._zone(nom, zones.get(nom, {}).get("vlan", vlan), site, role, prise, fixe if prise else "")
        cases += "".join(self._zone_perso(nom, z.get("vlan", ""), site) for nom, z in zones.items() if nom not in assistant.ZONES)
        exemples = [("", "Rien : je choisis tout")] + [
            (i.nom, f"Exemple : {i.nom}") for i in catalogue.infras(self.params) if i.origine == "exemple" and not i.modification
            and not i.proxmox and not i.erreurs and i.nom not in EXEMPLES_MASQUES]
        reseau = next((m.get("zone") for m in donnees.get("machines", [])), "nat") if sans else "nat"
        lignes_html = "".join(self._ligne_machine(l, list(zones), sans) for l in lignes)
        modele = self._ligne_machine(creation.Ligne("__cle__"), list(zones), sans)
        entete = (f"<input type='hidden' name='nom' value='{e(infra)}'>" if infra else
                  f"<div class='champs deux'><label><span>Nom du projet {aide('projets')}</span><input type='text' name='nom' maxlength='40' data-defaut-projet>"
                  "<small data-avec-parefeu>Le pare-feu FW-01 y est ajouté tout seul</small></label>"
                  f"<label>Partir de<select id='depart' data-lien='/creer?onglet=infra&exemple='>{_choix(exemples, exemple)}</select></label></div>")
        if exemple:
            entete += f"<p class='note'>{e(catalogue.trouver(self.params, exemple).description[:320])}</p>"
        return (
            f"{entete}<label class='case'><input type='checkbox' name='pare_feu' value='1'{_coche(not sans)}"
            f"{' data-fige' if infra and deploye else ''}><b>Pare-feu OPNsense</b> {aide('parefeu')}</label>"
            f"<div data-avec-parefeu><h3>Zones {aide('zones')}</h3><div class='zones' id='zones'>{cases}</div><div class='ligne'>"
            "<button type='button' class='lien' data-editer-zones aria-expanded='false'>Changer les adresses</button>"
            "<button type='button' class='lien' id='ajouter-zone'>+ Autre zone</button></div></div>"
            f"<label data-sans-parefeu hidden><span>Toutes les machines en {aide('reseau')}</span><select name='reseau'>"
            f"{_choix([('nat', 'NAT (Internet à travers ce PC)'), ('pont', 'Bridge (même réseau que ce PC)')], reseau)}</select></label>"
            f"<div><h3>Machines {aide('infra')}</h3><div class='machines' id='machines'>{lignes_html}</div></div>"
            f"<div><button type='button' class='secondaire petit' id='ajouter-ligne'>+ Ajouter une machine</button></div>"
            f"<template id='modele-ligne'>{modele}</template><template id='modele-zone'>{self._zone_perso('', '', site)}</template>"
            f"<label data-domaine hidden><span>Nom de domaine (Active Directory) {aide('domaine')}</span><input type='text' "
            f"name='domaine' value='{e(donnees.get('site', {}).get('domaine', '') if infra or exemple else '')}' data-defaut-domaine{fixe}></label>")

    @staticmethod
    def _zone(nom: str, vlan, site: int, role: str, prise: bool, fixe: str) -> str:
        return (f"<label class='zone'><input type='checkbox' name='zone' value='{nom}'{_coche(prise)}><span><b>{nom}</b><small>{e(role)}</small></span>"
                f"<span class='mono adresse'>10.<span data-site>{site}</span>.<input type='text' inputmode='numeric' name='vlan_{nom}' "
                f"value='{e(vlan)}' aria-label='Numéro de la zone {nom}' maxlength='3'{fixe}>.0/24</span></label>")

    @staticmethod
    def _zone_perso(nom: str, vlan, site: int) -> str:
        return (f"<div class='zone perso'><input type='text' name='zperso_nom' value='{e(nom)}' placeholder='nom, ex. compta' maxlength='20' "
                f"aria-label='Nom de la zone'><span class='mono adresse'>10.<span data-site>{site}</span>.<input type='text' inputmode='numeric' "
                f"name='zperso_vlan' value='{e(vlan)}' placeholder='60' maxlength='3' aria-label='Numéro de la zone'>.0/24</span>"
                "<button type='button' class='lien ko' data-retirer='.zone'>Retirer</button></div>")

    def _ligne_machine(self, l, zones: list[str], sans: bool) -> str:
        noms = list(dict.fromkeys([*assistant.ZONES, *zones]))
        if l.zone in RESEAUX_SIMPLES and not sans:
            noms.append(l.zone)
        options = _choix([("", "auto"), *((z, z) for z in noms)], "" if sans else l.zone)
        return (
            f"<div class='bloc machine' data-machine='{l.cle}'><input type='hidden' name='ligne' value='{l.cle}'>"
            f"<input type='hidden' name='{l.cle}_ancien' value='{e(l.ancien)}'><div class='champs machine-ligne'>"
            f"<label>Système<select name='{l.cle}_modele' data-modele>{self._options_modeles(l.modele)}</select></label>"
            f"<label>Nom<input type='text' name='{l.cle}_nom' value='{e(l.nom)}' maxlength='15' data-defaut='nom'></label>"
            f"<label data-avec-parefeu>Zone<select name='{l.cle}_zone' data-zone>{options}</select></label>"
            f"<label data-avec-parefeu>Adresse IP<input type='text' name='{l.cle}_ip' value='{e('' if sans else l.ip)}' data-defaut='ip'></label></div>"
            f"<label data-systemes='libre'>Fichier ISO du système<input type='text' name='{l.cle}_iso' value='{e(l.iso)}' "
            "placeholder='C:\\ISO\\systeme.iso'></label>"
            "<div class='entre'><span class='discret'><span data-choisies></span><span data-ressources></span></span><div class='ligne'>"
            f"<button type='button' class='lien' data-ouvrir='{l.cle}-fon' aria-expanded='false'>Fonctionnalités</button>"
            f"<button type='button' class='lien' data-ouvrir='{l.cle}-res' aria-expanded='false'>Ressources</button>"
            "<button type='button' class='lien ko' data-retirer='.machine'>Retirer</button></div></div>"
            f"<div class='fonctions' id='{l.cle}-fon' data-fonctions hidden>{self._fonctions(l.cle, l)}<div class='champs deux'>{self._plus(l.cle, l)}</div>"
            "<p class='discret' data-systemes='libre'>Système installé par toi : rien n'est configuré à l'intérieur.</p></div>"
            f"<div class='champs trois' id='{l.cle}-res' hidden>{self._champs_ressources(l.cle, l)}</div></div>")

    def _avance(self, donnees: dict, site: int, deploye) -> str:
        taille = donnees.get("profil") or assistant.profil_conseille()
        conseil = assistant.profil_conseille()
        tailles = "".join(
            f"<label class='case'><input type='radio' name='taille' value='{cle}'{_coche(cle == taille)}>{e(titre)}"
            f"{' (conseillé ici)' if cle == conseil else ''}</label>" for cle, titre in TAILLES.items())
        fixe = " readonly" if deploye else ""
        nb = donnees.get("site", {}).get("netbios", "") if donnees else ""
        return (
            f"<details class='avance'><summary>Options avancées</summary><div class='colonne'><div class='ligne'><b>Taille des VM {aide('ressources')}</b>{tailles}</div>"
            f"<div class='champs trois'><label><span>Mots de passe {aide('avance')}</span><select name='mode'>"
            f"{_choix([('examen', 'simples (mode examen)'), ('standard', 'longs et aléatoires')], donnees.get('mode', 'examen'))}</select></label>"
            f"<label data-onglet='infra'>Numéro de site<input type='text' inputmode='numeric' name='site' "
            f"value='{e(site) if donnees else ''}' placeholder='{e(site)}' data-numero-site{fixe}></label>"
            f"<label data-domaine hidden>Nom NetBIOS<input type='text' name='netbios' maxlength='15' value='{e(nb if deploye else '')}' "
            f"data-defaut-netbios{fixe}></label></div></div></details>")

    def resume(self, compo, message: str = "") -> str:
        """Ce qui bloque, puis le bouton Créer et la mémoire qu'il restera."""
        seule = compo is not None and any(l.cle == "v" for l in compo.lignes)   # onglet « Une VM »
        modification = compo is not None and not compo.nouvelle and not seule
        libelle = "Appliquer les modifications" if modification else "Créer la VM" if seule else "Créer l'infra" if compo else "Créer"
        if compo is None or compo.plan is None:
            erreurs = [message] if message else (compo.erreurs if compo else [])
            return f"{self._liste('alerte', 'À corriger', erreurs)}<div class='ligne'><button class='grand' disabled>{libelle}</button></div>"
        plan, pc = compo.plan, ressources(self.params.racine)
        reste = pc["memoire_dispo"] - compo.memoire * 1024**2
        hyperviseur = compo.donnees.get("hyperviseur", "")
        manque = ""
        if compo.manquants:
            boutons = "".join(f"<li>{e(NOMS_MODELES[m])} {self._bouton_modele(hyperviseur, m)}</li>" for m in compo.manquants)
            manque = f"<div class='note'><b>À préparer d'abord</b> (une seule fois, sans rien faire) {aide('modeles')}<ul>{boutons}</ul></div>"
        changements = self._changements(compo) if modification else ""
        bloque = bool(compo.erreurs or compo.manquants)
        nombre = len(plan.vms)
        phrase = "" if seule or modification else (f"{nombre} VM{' avec le pare-feu' if plan.pare_feu else ''}, <b>{compo.memoire / 1024:g} Go</b> de RAM. ")
        phrase += (f"Il restera environ <b>{go(reste)}</b> de mémoire libre." if reste > 0 else
                   f"<b class='ko'>Pas assez de mémoire libre</b> ({go(pc['memoire_dispo'])} en ce moment).")
        if any("ad-foret" in v.roles for v in plan.vms) and not modification:
            phrase += " Active Directory : compte 15 à 20 min."
        return (f"{self._liste('alerte', 'À corriger', compo.erreurs)}{self._liste('note', 'À savoir', compo.alertes)}{manque}{changements}"
                f"<div class='ligne'><button class='grand'{' disabled' if bloque else ''}>{libelle}</button><span>{phrase}</span></div>")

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

    # Suivi des créations ---------------------------------------------------------------------------------
    def suivi(self) -> str:
        """Une ligne fine sous le bouton Créer : créations en cours, puis la dernière finie tant qu'elle n'est pas refermée."""
        creations = [t for t in self.app.taches.values() if t.action in ("deployer", "appliquer")]
        montrees = [t for t in creations if not t.fin] + [t for t in creations[-1:] if t.fin and not t.vue]
        return "".join(self._suivi_tache(t) for t in montrees)

    def _suivi_tache(self, tache) -> str:
        journal = f"<a class='suite' href='/tache/{tache.id}'>Voir le journal</a>"
        fermer = f"<button type='button' class='lien' data-action='/tache/{tache.id}/vu'>Fermer</button>"
        if not tache.fin:
            t = tache.resume()
            niveau = (barre(t["avancement"], 100) if t["avancement"] is not None else "<span class='barre indeterminee'><span></span></span>")
            etat = (f"étape {t['etape']} sur {t['etapes']} : " if t["etapes"] else "") + (t["libelle"] or "démarrage...")
            return f"<div class='suivi'><div class='entre'><span><b>{e(tache.titre)}</b> - {e(etat)}</span>{journal}</div>{niveau}</div>"
        if tache.fin == "réussie":
            return (f"<div class='suivi'><div class='entre'><span><b class='ok'>{e(tache.titre)} : terminé.</b> Clique sur Connexion dans Mes VMs.</span>"
                    f"<span class='ligne'>{journal}{fermer}</span></div></div>")
        nom = tache.lab
        reprise = (f"<button type='button' class='petit' data-action='/infra/{e(q(nom))}/reprendre'>Réessayer</button>"
                   f"<a class='suite' href='/creer?infra={e(q(nom))}'>Corriger la description</a>" if nom and assistant.existe(self.params, nom) else "")
        return (f"<div class='suivi'><p class='alerte'><b>{e(tache.titre)} : pas terminé.</b> {e(tache.erreur())}</p>"
                f"<div class='ligne'>{reprise}{journal}{fermer}</div></div>")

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

    @staticmethod
    def _secret(adresse: str, cle: str) -> str:
        """Mot de passe demandé au serveur seulement quand on clique sur Voir ou Copier."""
        return (f"<span class='secret-champ' data-secret='{adresse}' data-cle='{e(cle)}'><span class='mono secret'>••••••••</span>"
                "<button type='button' class='lien' data-voir>Voir</button><button type='button' class='lien' data-copier>Copier</button></span>")

    # Mes VMs ----------------------------------------------------------------------------------------------
    def mes_vms(self) -> str:
        """Tous les projets, puis « Sans projet » ; rechargé par app.js à la fin de chaque action."""
        self._parc = {}
        labs = self.app.labs()
        projets.synchroniser(self.params, labs)
        connus = projets.liste(self.params)
        dedans = {p["id"]: {"labs": [], "adoptees": [], "brouillons": []} for p in [*connus, {"id": projets.SANS}]}
        place = lambda cle: dedans[projets.place(self.params, cle)]  # noqa: E731
        for lab in labs:
            if not lab["machines"] and not assistant.existe(self.params, lab["nom"]):
                continue   # reste d'un lab vide, sans description : rien à montrer
            place(projets.cle_lab(lab["nom"]))["labs"].append(lab)
        for vm in adoption.adoptees(self.params):
            place(projets.cle_adoptee(vm["hyperviseur"], vm["ref"]))["adoptees"].append(vm)
        for b in self._brouillons():
            place(projets.cle_lab(b.lab))["brouillons"].append(b)
        ouverts, self._allumees = projets.ouverts(self.params), 0
        corps = "".join(self._projet(p["id"], p["nom"], dedans[p["id"]], p["id"] in ouverts or len(connus) == 1) for p in connus)
        if any(dedans[projets.SANS].values()):
            corps += self._projet(projets.SANS, "Sans projet", dedans[projets.SANS], projets.SANS in ouverts or not connus)
        vide = "<p class='discret'>Aucune VM pour l'instant : crée la première juste au-dessus.</p>"
        echec = self._echec(self.app.derniere("fin-de-seance"))
        return f"<div class='pile' data-allumees='{self._allumees}'>{echec}{corps or vide}</div>"

    def _projet(self, identifiant: str, nom: str, dedans: dict, ouvert: bool) -> str:
        lignes, avis, total, allumees = "", "", 0, 0
        for lab in dedans["labs"]:
            etats, erreur = self._etats(lab["hyperviseur"], lab["nom"])
            tache = self.app.derniere(f"lab-{lab['nom']}")
            occupee = tache is not None and not tache.fin
            avis += erreur + (self._echec(tache) if tache is not None and tache.action not in ("deployer", "appliquer") else "")
            if not lab["complet"] and not occupee and assistant.existe(self.params, lab["nom"]):
                avis += (f"<div class='note entre'><span>{badge('création pas terminée', 'attention')} {e(lab['nom'])}</span>"
                         f"<button type='button' class='petit' data-action='/infra/{e(q(lab['nom']))}/reprendre'>Reprendre la création</button></div>")
            lignes += "".join(self._vm(lab["hyperviseur"], lab["nom"], m, lab, tache if occupee else None) for m in etats)
            prevues = self._prevues(lab["nom"], {m["nom"] for m in etats}) if occupee and tache.action in ("deployer", "appliquer") else []
            lignes += "".join(self._vm_prevue(m) for m in prevues)
            total += len(etats) + len(prevues)
            allumees += sum(1 for m in etats if m.get("allumee"))
        for vm in dedans["adoptees"]:
            vue = self._inventaire(vm["hyperviseur"]).get(vm["ref"].lower())
            m = {"nom": vue["nom"] if vue else vm["nom"], "ref": vm["ref"], "modele": "", "adresse": "-", "existe": vue is not None,
                 "allumee": bool(vue and vue["allumee"])}
            lignes += self._vm(vm["hyperviseur"], f"@{vm['hyperviseur']}", m)
            total, allumees = total + 1, allumees + m["allumee"]
        for b in dedans["brouillons"]:
            tache = next((t for t in self.app.en_cours() if t.cible == f"lab-{b.lab}"), None)
            if tache:
                prevues = self._prevues(b.lab, set())
                lignes += "".join(self._vm_prevue(m) for m in prevues)
                total += len(prevues)
                continue
            chemin = e(q(b.lab))
            avis += (f"<div class='note entre'><span><b>{e(b.lab)}</b> : décrite, pas encore créée</span><span class='ligne'>"
                     f"<a class='bouton petit' href='/creer?infra={chemin}'>Terminer</a>"
                     + self._suppression(f"/infra/{chemin}/supprimer", b.lab, "Supprime seulement cette description : aucune VM n'a été créée.")
                     + "</span></div>")
        self._allumees += allumees
        base = url_projet(identifiant)
        tache = self.app.derniere(f"projet-{identifiant or 'sans'}")
        if tache is not None and not tache.fin:
            actions = f"<span class='occupe-texte'>{e(EN_COURS.get(tache.action, 'Action en cours'))}...</span>"
        else:
            avis = self._echec(tache) + avis
            actions = (f"<button type='button' class='lien' data-action='{base}/arreter'>Tout arrêter</button>" if allumees else
                       f"<button type='button' class='lien' data-action='{base}/demarrer'>Tout démarrer</button>" if total else "")
            infra = next((l for l in dedans["labs"] if l["pare_feu"] and l["complet"]), None)
            if identifiant and infra:
                from forgewright.vues_entrainement import resume_session
                actions = (f"<a class='lien' href='{base}/entrainement'>{e(resume_session(self.params, infra['nom'], infra['hyperviseur']))}</a>") + actions
            if identifiant:
                actions += f"<button type='button' class='lien' data-panneau='/fragment/projet/{e(q(identifiant))}'>Gérer</button>"
        tableau = (f"<div class='defile'><table class='vms'><thead><tr>{''.join(f'<th scope=col>{t}</th>' for t in ('Nom', 'Système', 'Réseau', 'Adresse IP', 'État', 'Actions'))}"
                   f"</tr></thead><tbody>{lignes}</tbody></table></div>" if lignes else
                   "" if avis else "<p class='discret'>Projet vide. Choisis-le dans « Ranger dans le projet » pour y créer une VM.</p>")
        compte = f"{allumees} sur {total} en marche" if total else "vide"
        return (f"<details class='volet{'' if identifiant else ' sans'}' id='projet-{e(identifiant or 'sans')}' data-volet='{base}/volet' data-etat='{int(ouvert)}'{' open' if ouvert else ''}>"
                f"<summary><h3 class='volet-titre'>{e(nom)}</h3><span class='volet-compte'>{compte}</span><span class='ligne'>{actions}</span></summary>"
                f"<div class='volet-corps'>{avis}{tableau}<div data-detail></div></div></details>")

    def _prevues(self, lab: str, presentes: set[str]) -> list[dict]:
        """Machines décrites mais pas encore dans l'hyperviseur : affichées tout de suite, « création... »."""
        if not assistant.existe(self.params, lab):
            return []
        donnees = assistant.lire(self.params, lab)
        site, zones = donnees["site"]["id"], donnees.get("zones") or {}
        prevues = [] if donnees.get("pare-feu", {}).get("type") == "aucun" else [
            {"nom": "FW-01", "modele": "opnsense", "zone": "", "adresse": "dhcp"}]
        for m in donnees.get("machines", []):
            zone = zones.get(m["zone"])
            prevues.append({"nom": m["nom"], "modele": m["modele"], "zone": m["zone"],
                            "adresse": f"10.{site}.{zone['vlan']}.{m['ip']}" if zone and m["ip"] != "dhcp" else "dhcp"})
        return [m for m in prevues if m["nom"] not in presentes]

    @staticmethod
    def _reseau(modele: str, zone: str) -> str:
        return "toutes les zones" if modele == "opnsense" else RESEAUX_SIMPLES.get(zone, zone) or "-"

    def _vm_prevue(self, m: dict) -> str:
        adresse = "WAN : auto" if m["modele"] == "opnsense" else "automatique" if m["adresse"] == "dhcp" else m["adresse"]
        return (f"<tr><th scope='row'>{e(m['nom'])}</th><td>{e(NOMS_MODELES.get(m['modele'], m['modele']))}</td><td>{e(self._reseau(m['modele'], m['zone']))}</td>"
                f"<td class='mono'>{e(adresse)}</td><td>{badge('création...', 'attention')}</td><td class='discret'>avancement juste au-dessus</td></tr>")

    def _echec(self, tache) -> str:
        if tache is None or not tache.fin or tache.fin == "réussie" or tache.vue:
            return ""
        return (f"<div class='alerte entre' role='alert'><span><b>{e(tache.titre)} : pas réussi.</b> {e(tache.erreur())}</span>"
                f"<span class='ligne'><a href='/tache/{tache.id}'>Voir le journal</a><button type='button' class='lien' "
                f"data-action='/tache/{tache.id}/vu'>Fermer</button></span></div>")

    @staticmethod
    def _suppression(action: str, nom: str, texte: str, libelle: str = "Supprimer", taper: bool = False, oui: str = "Oui, supprimer") -> str:
        champ = (f"<label>Tape <b>{e(nom)}</b> pour confirmer<input type='text' name='confirmer' required></label>" if taper else
                 f"<input type='hidden' name='confirmer' value='{e(nom)}'>")
        return (f"<details class='suppression'><summary class='lien ko'>{e(libelle)}</summary><form method='post' action='{action}' "
                f"data-formulaire class='bulle'><p>{e(texte)}</p>{champ}<button class='danger petit'>{e(oui)}</button></form></details>")

    def _vm(self, h: str, lab: str, m: dict, infos: dict | None = None, tache_lab=None) -> str:
        """Une VM : une ligne du tableau, et sous elle l'erreur de la dernière action."""
        adoptee = lab.startswith("@")
        cle = m.get("ref") or m["nom"]
        base = f"/lab/{h}/{e(q(lab))}/vm/{e(q(cle))}"
        tache = self.app.derniere(f"vm-{lab}-{cle}")
        en_cours = tache if tache is not None and not tache.fin else tache_lab
        if en_cours is not None:
            actions = f"<span class='occupe-texte'>{e(EN_COURS.get(en_cours.action, 'Action en cours'))}...</span>"
        elif not m["existe"]:
            actions = (f"<button type='button' class='lien' data-action='{base}/relacher'>Retirer de la liste</button>" if adoptee else
                       f"<button type='button' class='lien' data-action='{base}/reparer'>Réparer</button>" if h == "virtualbox" else "")
        elif m.get("occupee"):
            actions = "<span class='occupe-texte'>VirtualBox travaille dessus...</span>"
        else:
            bouton = lambda a, t: f"<button type='button' class='lien' data-action='{base}/{a}'>{t}</button>"  # noqa: E731
            panneau = lambda a, t: f"<button type='button' class='lien' data-panneau='/fragment/vm/{h}/{e(q(lab))}/{e(q(cle))}/{a}'>{t}</button>"  # noqa: E731
            actions = ((bouton("arreter", "Arrêter") if m.get("allumee") else bouton("demarrer", "Démarrer")) + bouton("console", "Écran")
                       + ("" if adoptee else panneau("connexion", "Connexion")) + panneau("plus", "Plus..."))
        systeme = NOMS_MODELES.get(m["modele"], f"créée dans {COURTS[h]}" if adoptee else m["modele"])
        adresse = m.get("vue") or ("automatique" if m["adresse"] == "dhcp" else m["adresse"].split("/")[0])
        if m["modele"] == "opnsense":
            adresse = f"WAN : {m['vue']}" if m.get("vue") else "WAN : auto"
        zone = "" if adoptee else self._zone_vm(h, lab, m["nom"])
        echec = self._echec(tache)
        return (f"<tr id='vm-{e(h)}-{e(lab)}-{e(cle)}'><th scope='row'>{e(m['nom'])}</th><td>{e(systeme)}</td><td>{e(self._reseau(m['modele'], zone))}</td>"
                f"<td class='mono'>{e(adresse)}</td><td>{self._etat_vm(m)}</td><td><div class='actions'>{actions}</div></td></tr>"
                + (f"<tr class='erreur-vm'><td colspan='6'>{echec}</td></tr>" if echec else ""))

    def _zone_vm(self, hyperviseur: str, lab: str, machine: str) -> str:
        """Zone de la machine : son segment est « nat », « pont » ou forgewright-<lab>-<zone>."""
        cache = self.__dict__.setdefault("_segments", {})
        if (hyperviseur, lab) not in cache:
            etat = seance._module(hyperviseur).lire_etat(self.params, lab)
            cache[hyperviseur, lab] = {n: m.get("zone") or m.get("segment", "").removeprefix(f"forgewright-{lab}-")
                                       for n, m in etat.get("machines", {}).items()}
        return cache[hyperviseur, lab].get(machine, "")

    @staticmethod
    def _etat_vm(m: dict) -> str:
        if not m["existe"]:
            return badge("introuvable", "ko")
        if m.get("occupee"):
            return badge("occupée", "attention")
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

    def _brouillons(self) -> list:
        deployees = {l["nom"] for l in self.app.labs()}
        return [i for i in catalogue.infras(self.params) if i.origine == "perso" and i.topo and i.lab not in deployees and i.nom == i.lab]

    # Panneaux sous le tableau d'un projet --------------------------------------------------------------------
    @staticmethod
    def _panneau(titre: str, nom: str, corps: str) -> str:
        return (f"<section class='detail'><div class='entre'><h4>{titre} <em>{e(nom)}</em></h4><button type='button' class='lien' data-fermer>Fermer</button></div>"
                f"{corps}</section>")

    def _deplacement(self, cle: str, libelle: str) -> str:
        actuel = projets.place(self.params, cle)
        options = [(p["id"], p["nom"]) for p in projets.liste(self.params)] + [("sans", "Sans projet")]
        return (f"<form method='post' action='/ranger' data-formulaire class='ligne'><input type='hidden' name='cle' value='{e(cle)}'><label class='en-ligne'>{e(libelle)}"
                f"<select name='projet'>{_choix(options, actuel or 'sans')}</select></label><button class='secondaire petit'>Déplacer</button></form>")

    def connexion(self, hyperviseur: str, nom: str, machine: str) -> str:
        """Ce qu'il faut pour se connecter à une VM : liens, adresse, identifiants ; mots de passe à la demande."""
        from forgewright import fiche as fiches_vm

        lab = self.app.lab(hyperviseur, nom)
        etats = {m["nom"]: m for m in self._etats(hyperviseur, nom)[0]}
        m = etats.get(machine)
        if m is None:
            raise ValueError("VM inconnue")
        _, plan = self.app.plan(lab["fichier"], hyperviseur)
        f = next(f for f in fiches_vm.fiches(plan) if f.nom == machine)
        vm = next(v for v in plan.vms if v.nom == machine)
        case = lambda t, v: f"<div><dt>{t}</dt><dd>{v}</dd></div>"  # noqa: E731
        adresse = m.get("vue") or ("automatique" if m["adresse"] == "dhcp" else m["adresse"].split("/")[0])
        cases = "".join(case(e(s), f"<a href='{e(u)}' target='_blank' rel='noopener'>{e(u)}</a>")
                        for s, u in self.adresses_web(type(plan)(plan.lab, plan.profil, {}, [vm], []), [m]))
        depuis_zone = not cases and vm.cartes[0].reseau not in RESEAUX_SIMPLES
        for service, libelle in (("glpi", "GLPI"), ("nextcloud", "Nextcloud")):
            if depuis_zone and service in vm.services and m["adresse"] != "dhcp":
                cases += case(f"{libelle}, depuis une VM du projet", f"<span class='mono'>http://{e(adresse)}</span>")
        if vm.modele == "opnsense":
            lan = next((c for c in vm.cartes if c.zone == "admin"), vm.cartes[1])
            cases += case(f"Interface web, depuis la zone {e(lan.zone)}", f"<span class='mono'>https://{e(lan.adresse.split('/')[0])}</span>")
        if "ad-foret" in vm.roles:
            cases += case("Domaine", f"<span class='mono'>{e(plan.domaine)}</span>")
        cases += case("Adresse IP", f"<span class='mono'>{e(adresse)}</span>")
        comptes = ""
        for a in f.acces:
            if not a.cle or a.identifiant.startswith("svc-") or "DSRM" in a.usage or a.usage.startswith("base "):
                continue
            comptes += (f"<tr><td>{e(a.usage)}</td><td class='mono'>{e(a.identifiant)}</td><td>"
                        f"{self._secret(f'/lab/{hyperviseur}/{e(q(nom))}/secret', a.cle)}</td></tr>")
        tableau = (f"<div class='defile'><table><thead><tr><th scope='col'>Pour</th><th scope='col'>Identifiant</th><th scope='col'>Mot de passe</th></tr></thead>"
                   f"<tbody>{comptes}</tbody></table></div>" if comptes else "<p class='discret'>Aucun compte créé par ForgeWright : système installé par toi.</p>")
        publies = self._acces(hyperviseur, plan) if set(vm.services) & {"glpi", "nextcloud", "reverse-proxy"} else ""
        porte = self._ouvrir_depuis_ce_pc(nom, machine) if hyperviseur == "virtualbox" else ""
        return self._panneau("Connexion à", machine, f"{porte}<dl class='cases'>{cases}</dl>{tableau}{publies}")

    def _ouvrir_depuis_ce_pc(self, lab: str, machine: str) -> str:
        """GLPI ou Nextcloud dans le navigateur de ce PC, à travers le pare-feu (voir passage.py)."""
        from forgewright import passage
        from forgewright import virtualbox_lab as vl

        etat = vl.lire_etat(self.params, lab)
        service = passage.site(etat, machine)
        if not service:
            return ""
        titre, base, pf = passage.SITES[service], f"/lab/virtualbox/{e(q(lab))}/vm/{e(q(machine))}", passage.pare_feu(etat)
        tache = self.app.derniere(f"vm-{lab}-{machine}")
        if tache is not None and not tache.fin and tache.action == "ouvrir":
            t = tache.resume()
            niveau = barre(t["avancement"], 100) if t["avancement"] is not None else "<span class='barre indeterminee'><span></span></span>"
            return (f"<div class='bloc doux porte' data-suivre><div><b>Ouverture de {titre} en cours...</b><span class='discret'>"
                    f"{e((f'Étape {t["etape"]} sur {t["etapes"]} : ' if t['etapes'] else '') + (t['libelle'] or 'démarrage'))}</span>{niveau}"
                    f"<span class='discret'>1 à 2 min la première fois. {titre} s'ouvrira tout seul dans ton navigateur.</span></div></div>")
        lien = passage.adresse(etat, machine)
        if lien:
            return (f"<div class='bloc doux porte'><div><span class='discret'>{titre}, depuis ce PC</span><b class='mono'>{e(lien)}</b>"
                    "<span class='discret'>Accessible depuis ce PC seulement. "
                    f"<button type='button' class='lien' data-action='{base}/fermer'>Fermer l’accès</button></span></div>"
                    f"<a class='bouton petit' href='{e(lien)}' target='_blank' rel='noopener'>Ouvrir {titre}</a></div>")
        if passage.pret(etat, machine):
            note = "Accès immédiat : le passage est déjà prêt."
        else:
            autre = etat.get("passage") or {}
            note = (f"{e(pf)} redémarre pour ouvrir le passage : 1 à 2 min, la première fois seulement. Il reprend les règles de ForgeWright : "
                    "<b>celles que tu as ajoutées toi-même dans OPNsense seront effacées</b>."
                    + (f" L'accès à {e(autre['machine'])} se fermera." if autre.get("ouvert") else ""))
        return (f"<div class='bloc doux porte'><div><b>{titre} dans ton navigateur</b><span class='discret'>{note}</span></div>"
                f"<button type='button' class='petit' data-action='{base}/ouvrir'>Ouvrir depuis ce PC</button></div>")

    def plus(self, hyperviseur: str, nom: str, machine: str) -> str:
        """Actions moins courantes d'une VM."""
        base = f"/lab/{hyperviseur}/{e(q(nom))}/vm/{e(q(machine))}"
        photo = f"<button type='button' class='lien' data-action='{base}/instantane'>Prendre un instantané</button>"
        if nom.startswith("@"):
            vm = next((v for v in adoption.adoptees(self.params, hyperviseur) if v["ref"] == machine), None)
            if vm is None or nom != f"@{hyperviseur}":
                raise ValueError("VM inconnue")
            return self._panneau("Plus d'actions pour", vm["nom"], (
                f"<div class='ligne'>{photo}<button type='button' class='lien' data-action='{base}/relacher'>Retirer de la liste</button>"
                + self._suppression(f"{base}/supprimer", machine, f"Supprime définitivement {vm['nom']} et ses disques. Cette VM n'a pas été créée "
                                    "par ForgeWright : vérifie qu'aucune autre VM n'en est une copie liée.")
                + "</div><p class='discret'>" + ("Pour un instantané, la VM s'éteint proprement puis se rallume. " if hyperviseur == "virtualbox" else "")
                + "Retirer de la liste : la VM n'est pas supprimée, elle reste dans l'hyperviseur.</p>"
                + self._deplacement(projets.cle_adoptee(hyperviseur, machine), "Projet")))
        lab = self.app.lab(hyperviseur, nom)
        page = f"/lab/{hyperviseur}/{e(q(nom))}"
        modele = seance._module(hyperviseur).lire_etat(self.params, nom)["machines"].get(machine, {}).get("modele")
        if modele is None:
            raise ValueError("VM inconnue")
        actions = photo
        if assistant.existe(self.params, nom):
            actions += f"<a class='suite' href='/creer?infra={e(q(nom))}'>Modifier</a>"
        actions += (f"<button type='button' class='lien' data-action='{page}/verifier'>Vérifier que tout marche</button>"
                    f"<a class='suite' href='{page}'>Fiche et journaux</a>")
        if modele == "opnsense":
            actions += self._suppression(f"{page}/detruire", nom, f"Le pare-feu relie toutes les zones : avec lui partent toutes les VM de l'infra {nom} "
                                         "et leurs mots de passe. Les modèles restent.", "Supprimer l'infra", taper=True)
        elif lab["machines"] == 1:
            actions += self._suppression(f"{page}/detruire", nom, f"Supprime définitivement {machine} et ses disques.")
        else:
            actions += self._suppression(f"{base}/supprimer", machine, f"Supprime définitivement {machine} et ses disques.")
        note = "<p class='discret'>Pour un instantané, la VM s'éteint proprement puis se rallume.</p>" if hyperviseur == "virtualbox" else ""
        bloc = note + ("" if lab["machines"] == 1 else "<p class='discret'>Le pare-feu et les VM de ses zones changent de projet ensemble.</p>" if lab["pare_feu"] else "")
        return self._panneau("Plus d'actions pour", machine, f"<div class='ligne'>{actions}</div>{self._deplacement(projets.cle_lab(nom), 'Projet')}{bloc}")

    def gerer(self, identifiant: str) -> str:
        if not projets.existe(self.params, identifiant):
            raise ValueError("projet inconnu")
        nom, base = projets.nom(self.params, identifiant), url_projet(identifiant)
        dedans = projets.contenu(self.params, identifiant)
        dates = [(l["nom"], seance.depart(self.params, l["hyperviseur"], l["nom"])) for l in dedans["labs"] if l["machines"]]
        poses = [f"{d}" if len(dates) == 1 else f"{n} : {d}" for n, d in dates if d]
        refaire = f"<button type='button' class='lien' data-action='{base}/poser-depart'>{'Refaire le point de départ' if poses else 'Prendre le point de départ'}</button>"
        depart = ""
        if dates:
            texte = (f"Pris le {e(', '.join(poses))}." if poses else "Aucun pour l'instant : prends-le quand tes VM sont comme tu veux les retrouver.")
            manquent = [n for n, d in dates if not d]
            texte += f" Pas encore pour {e(', '.join(manquent))}." if poses and manquent else ""
            sans = " Les VM créées sans ForgeWright ne bougent pas." if dedans["adoptees"] else ""
            revenir = self._suppression(f"{base}/revenir", identifiant, "Toutes les VM de ce projet reviennent à leur point de départ. Ce que tu y as fait "
                                        f"depuis est perdu.{sans}", "Revenir au départ", oui="Oui, revenir au départ") if poses else ""
            depart = f"<div><h5>Point de départ</h5><p>{texte}</p><div class='ligne'>{revenir}{refaire}</div></div>"
        liens = f"<a class='suite' href='{base}/schema'>Schéma réseau</a>"
        for l in dedans["labs"]:
            if l["pare_feu"]:
                liens += (f"<a class='suite' href='/creer?infra={e(q(l['nom']))}'>Modifier l'infra</a>" if assistant.existe(self.params, l["nom"]) else "")
                liens += f"<a class='suite' href='/lab/{l['hyperviseur']}/{e(q(l['nom']))}'>Fiches et documentation</a>"
        return self._panneau("Gérer", nom, (
            f"<form method='post' action='{base}/renommer' data-formulaire class='ligne'><label class='en-ligne'>Nom<input type='text' name='nom' "
            f"value='{e(nom)}' maxlength='40' required></label><button class='secondaire petit'>Renommer</button></form>{depart}"
            f"{self._reutiliser(identifiant, nom)}<div><h5>Documents et réglages</h5><div class='ligne'>{liens}</div></div>"
            + self._suppression(f"{base}/supprimer", identifiant, "Le projet disparaît, pas ses VM : elles passent dans « Sans projet ».", "Supprimer le projet")))

    def _reutiliser(self, identifiant: str, nom: str) -> str:
        """Dupliquer et Partager : ce qui est repris, ce qui ne l'est pas, dit avant de cliquer."""
        base = url_projet(identifiant)
        sources, sans = partage.descriptions(self.params, identifiant)
        if not sources:
            return ""
        copie = partage.nom_propose(self.params, nom, "copie")
        compos = partage.preparer(self.params, copie, sources, ici=True)
        liste = lambda titre, lignes: f"<div><h6>{titre}</h6><ul>{''.join(f'<li>{x}</li>' for x in lignes)}</ul></div>"  # noqa: E731
        pare_feu = next((c for c in compos if c.donnees.get("zones")), None)
        nombre = sum(len(c.plan.vms) for c in compos if c.plan)
        neuf = ([f"le réseau, qui devient <b>10.{pare_feu.donnees['site']['id']}.x.x</b> : les deux projets peuvent tourner ensemble"]
                if pare_feu else [])
        neuf += ["les mots de passe", "le contenu des VM : ce que tu y as fait à la main n'est pas copié"]
        a_part = [f"{e(', '.join(sans))} : VM créée{'s' if len(sans) > 1 else ''} sans ForgeWright, à recopier toi-même"] if sans else []
        manquants = sorted({m for c in compos for m in c.manquants})
        avis = self._liste("alerte", "À corriger", [x for c in compos for x in c.erreurs])
        avis += self._liste("note", "À savoir", [*dict.fromkeys(x for c in compos for x in c.alertes)])
        if manquants:
            avis += (f"<p class='note'>Modèle à préparer d'abord : {e(', '.join(NOMS_MODELES[m] for m in manquants))}. "
                     "La copie sera enregistrée, tu la créeras ensuite.</p>")
        dupliquer = (f"<form method='post' action='{base}/dupliquer' data-formulaire id='dupliquer-{e(identifiant)}' class='bloc reutiliser' hidden>"
                     f"<label class='large'>Nom de la copie<input type='text' name='nom' value='{e(copie)}' maxlength='40' required></label>"
                     "<div class='deux'>" + liste("Repris à l'identique", ["les machines, leurs noms et leurs rôles"]
                                                  + (["les zones et les règles de base du pare-feu"] if pare_feu else [])
                                                  + ["la mémoire, les processeurs et les disques"])
                     + liste("Refait à neuf", neuf + a_part) + f"</div>{avis}"
                     f"<div class='ligne'><button>{'Enregistrer la copie' if manquants else 'Dupliquer'}</button><span class='discret'>{nombre} VM à créer, "
                     f"{sum(c.memoire for c in compos) / 1024:g} Go de mémoire en plus quand les deux projets sont allumés.</span></div></form>")
        legeres, retires = partage.exportables(self.params, identifiant)
        absents = ["les mots de passe et le contenu des VM", "les images Windows et les disques", "tes scripts et tes listes d'utilisateurs"]
        bouton = (f"<a class='bouton' href='{base}/partage' download>Télécharger le fichier</a><span class='mono'>{e(partage.nom_fichier(self.params, identifiant))}</span>"
                  if legeres else "<p class='alerte'>Rien à partager : ces VM viennent de tes propres ISO.</p>")
        partager = (f"<div id='partager-{e(identifiant)}' class='bloc reutiliser' hidden><p>Un camarade l'ouvre dans son ForgeWright avec "
                    "« Ouvrir un projet partagé » et obtient la même infra, construite avec ses propres modèles.</p><div class='deux'>"
                    + liste("Dans le fichier", ["les machines, leurs rôles et leurs ressources", "les zones et les adresses", "le nom de domaine du lab"])
                    + liste("Jamais dedans", absents) + "</div>"
                    + (f"<p class='note'>Dans ce projet, ne sera pas partagé : {e(', '.join(retires))}.</p>" if retires else "")
                    + f"<div class='ligne'>{bouton}</div></div>")
        return ("<div class='pile'><h5>Réutiliser ce projet</h5><div class='ligne' data-un-seul>"
                f"<button type='button' class='secondaire petit' data-ouvrir='dupliquer-{e(identifiant)}' aria-expanded='false'>Dupliquer</button>"
                f"<button type='button' class='secondaire petit' data-ouvrir='partager-{e(identifiant)}' aria-expanded='false'>Partager</button></div>"
                f"{dupliquer}{partager}</div>")

    def projet_partage(self, nom: str, sources: list[dict], contenu: str) -> str:
        """Ce que contient un fichier reçu, avant de créer quoi que ce soit."""
        nom = partage.nom_propose(self.params, nom)
        compos = partage.preparer(self.params, nom, sources, ici=False)
        lignes = ""
        for compo in compos:
            fonctions = {l.nom: ", ".join(FONCTIONS[f][0].split(" (")[0] for f in FONCTIONS if f in l.fonctions) for l in compo.lignes}
            site, zones = compo.donnees["site"]["id"], compo.donnees.get("zones") or {}
            for vm in compo.plan.vms if compo.plan else []:
                pare_feu = vm.modele == "opnsense"
                zone = next((m["zone"] for m in compo.donnees["machines"] if m["nom"] == vm.nom), "")
                etat = "<a href='/modeles'>à préparer</a>" if vm.modele in compo.manquants else "<span class='ok'>prêt</span>"
                lignes += (f"<tr><th scope='row'>{e(vm.nom)}</th><td>{e(NOMS_MODELES.get(vm.modele, vm.modele))}</td>"
                           f"<td>{e('zones ' + ', '.join(zones) if pare_feu else fonctions.get(vm.nom) or '-')}</td>"
                           f"<td>{f'10.{site}.x.x' if pare_feu else e(RESEAUX_SIMPLES.get(zone, zone))}</td><td>{etat}</td></tr>")
        manquants = sorted({m for c in compos for m in c.manquants})
        erreurs = [x for c in compos for x in c.erreurs]
        pc = ressources(self.params.racine)
        memoire = sum(c.memoire for c in compos)
        reste = pc["memoire_dispo"] - memoire * 1024**2
        avis = self._liste("alerte", "À corriger", erreurs) + self._liste("note", "À savoir", [*dict.fromkeys(x for c in compos for x in c.alertes)])
        if manquants:
            avis += (f"<p class='note'><b>À préparer : {e(', '.join(NOMS_MODELES[m] for m in manquants))}.</b> Enregistre le projet, prépare "
                     "ce qui manque dans l'onglet Modèles, puis clique sur « Terminer » : le projet t'attendra dans Mes VMs.</p>")
        principal = ("<button name='suite' value='enregistrer'>Enregistrer le projet</button>" if manquants else
                     f"<button name='suite' value='creer'{' disabled' if erreurs else ''}>Créer les VM</button>")
        voir = "<button name='suite' value='modifier' class='lien'>Voir ou modifier avant</button>" if len(compos) == 1 and not erreurs else ""
        libre = f"Il restera environ <b>{go(reste)}</b>." if reste > 0 else f"<b class='ko'>Pas assez de mémoire libre</b> ({go(pc['memoire_dispo'])} en ce moment)."
        return (f"<form method='post' action='/partage/ouvrir' data-formulaire class='pile'><input type='hidden' name='contenu' value='{e(contenu)}'>"
                f"<label class='large'>Nom du projet<input type='text' name='nom' value='{e(nom)}' maxlength='40' required></label>"
                f"<h5>Ce qui sera créé sous {e(LIBELLES[compos[0].donnees['hyperviseur']])}</h5><div class='defile'><table class='vms'><thead><tr>"
                f"{''.join(f'<th scope=col>{t}</th>' for t in ('Nom', 'Système', 'Rôle', 'Réseau', 'Modèle sur ce PC'))}</tr></thead><tbody>{lignes}</tbody></table></div>{avis}"
                "<p class='discret'>Les mots de passe seront créés sur ce PC. Le fichier ne peut lancer aucun script : ForgeWright n'y lit que la "
                f"description de l'infra.</p><div class='ligne'>{principal}{voir}<span class='discret'>{sum(len(c.plan.vms) for c in compos if c.plan)} VM, "
                f"environ <b>{memoire / 1024:g} Go</b> de mémoire. {libre}</span></div></form>")

    def schema(self, identifiant: str) -> str:
        nom, base = projets.nom(self.params, identifiant), url_projet(identifiant)
        contenu = (f"<h1>Schéma <em>{e(nom)}</em></h1><p class='intro'>Dessiné à partir de tes VM, à jour à chaque ouverture. Aucun mot de passe n'y figure.</p>"
                   f"<div class='ligne espace'><button type='button' data-png='{base}/schema.svg' data-nom='schema-{e(projets.slug(nom))}.png'>Télécharger en image (PNG)</button>"
                   f"<a class='bouton secondaire' href='{base}/schema.svg?telecharger=1'>Télécharger en SVG</a></div>"
                   f"<div class='schema'><img src='{base}/schema.svg' alt='Schéma réseau du projet {e(nom)}'></div>")
        return self.page("Schéma réseau", contenu, "creer", f"<div class='fil'><a href='/creer#mes-vms'>Mes VMs</a> / {e(nom)}</div>")

    def schema_svg(self, identifiant: str) -> str:
        from forgewright import schema
        reseaux, illisibles = schema.reseaux(self.params, projets.contenu(self.params, identifiant))
        manque = f" (description introuvable : {', '.join(illisibles)})" if illisibles else ""
        return schema.dessiner(projets.nom(self.params, identifiant) + manque, reseaux)

    def autres(self) -> str:
        """VM de l'hyperviseur créées sans ForgeWright ; celles d'un même dossier s'ajoutent ensemble."""
        hyps = catalogue.hyperviseurs()
        lignes, erreurs = "", ""
        for h in ("virtualbox", "vmware"):
            if not hyps[h]["present"]:
                continue
            try:
                vms = adoption.autres(self.params, h)
            except Exception as exc:  # noqa: BLE001
                erreurs += f"<p class='alerte'>{e(COURTS[h])} : liste indisponible ({e(exc)})</p>"
                continue
            groupes: dict[str, list] = {}
            for vm in vms:
                groupes.setdefault(vm["groupe"] or "", []).append(vm)
            for groupe, membres in sorted(groupes.items()):
                for i, v in enumerate(membres):
                    liste = membres if groupe else [v]
                    refs = "".join(f"<input type='hidden' name='ref' value='{e(x['ref'])}'>" for x in liste)
                    bouton = (f"<form method='post' action='/adopter/{h}' data-formulaire>{refs}<button class='lien'>"
                              f"{f'Gérer les {len(liste)} VM du dossier' if groupe and len(liste) > 1 else 'Gérer avec ForgeWright'}</button></form>") if i == 0 or not groupe else ""
                    lignes += (f"<tr><th scope='row'>{e(v['nom'])}</th><td>{e(COURTS[h])}</td><td>{e(groupe or '-')}</td>"
                               f"<td>{badge('en marche', 'ok') if v['allumee'] else badge('éteinte')}</td><td>{bouton}</td></tr>")
        tableau = (f"<div class='defile'><table class='vms'><thead><tr>{''.join(f'<th scope=col>{t}</th>' for t in ('Nom', 'Hyperviseur', 'Dossier', 'État', 'Actions'))}</tr></thead>"
                   f"<tbody>{lignes}</tbody></table></div>" if lignes else "<p class='discret'>Aucune autre VM.</p>")
        return (f"<p class='discret'>VM que tu as créées toi-même. Les gérer ici ne change rien à leur contenu. {aide('adoption')}</p>{erreurs}{tableau}")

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
        return self.page(nom, contenu, "creer", "<div class='fil'><a href='/creer#mes-vms'>Mes VMs</a> / " + e(nom) + "</div>")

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
