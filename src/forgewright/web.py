"""Interface web locale de ForgeWright : l'assistant qui accompagne tout le cycle d'un lab.

Accueil (hyperviseurs, coffre, labs), modèles de VM à construire, catalogue d'infrastructures avec leur plan
et la fiche de chaque machine, déploiement suivi en direct, puis page du lab (état, contrôles, accès, mots
de passe à la demande). Bibliothèque standard uniquement.

Les actions longues lancent la commande ForgeWright correspondante dans un processus séparé, affichée sur la
page (« commande équivalente ») : l'interface fait exactement ce que fait la ligne de commande, et l'étudiant
voit ce qu'il taperait lui-même.

Sécurité :
- écoute sur 127.0.0.1 seulement : rien n'est joignable depuis le réseau ;
- jeton aléatoire dans l'adresse ouverte au lancement, échangé contre un cookie HttpOnly, SameSite=Strict ;
- en-tête Host contrôlé (protection contre le DNS rebinding), Origin contrôlé sur chaque envoi de formulaire ;
- politique de sécurité du contenu stricte : styles, scripts et polices servis par l'interface elle-même ;
- mot de passe maître tapé dans la page, vérifié, puis transmis à la commande par un tube (entrée standard) :
  jamais en argument, en variable d'environnement, dans un fichier ou un journal ;
- les mots de passe d'un lab ne s'affichent qu'à la demande, après le mot de passe maître, sur une page non
  mise en cache.
"""

from __future__ import annotations

import html
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import threading
import urllib.parse
from datetime import datetime
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from forgewright import __version__, catalogue
from forgewright.config import Parametres

COOKIE = "forgewright_session"
RESSOURCES = Path(__file__).parent / "ressources" / "web"
TYPES = {".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".woff2": "font/woff2",
         ".png": "image/png", ".txt": "text/plain; charset=utf-8"}
CSP = ("default-src 'none'; style-src 'self'; font-src 'self'; img-src 'self'; script-src 'self'; "
       "connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
NOM_SUR = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._&' -]{0,80}$")
LIBELLES = catalogue.HYPERVISEURS
DUREES = {"debian13": "15 min", "opnsense": "10 à 15 min", "winserver2025-core": "25 à 40 min",
          "winserver2025-gui": "25 à 40 min", "win11": "30 à 45 min"}


def _e(texte) -> str:
    return html.escape(str(texte), quote=True)


def _q(texte: str) -> str:
    return urllib.parse.quote(texte, safe="")


def _python() -> str:
    """Interpréteur des commandes lancées : python.exe plutôt que pythonw.exe (raccourci sans console)."""
    executable = Path(sys.executable)
    if executable.name.lower() == "pythonw.exe" and (executable.parent / "python.exe").exists():
        return str(executable.parent / "python.exe")
    return sys.executable


class Tache:
    """Commande ForgeWright lancée depuis la page, suivie ligne par ligne."""

    def __init__(self, titre: str, cible: str, arguments: list[str], retour: str):
        self.id = secrets.token_hex(6)
        self.titre, self.cible, self.arguments, self.retour = titre, cible, arguments, retour
        self.lignes: list[str] = []
        self.fin: str = ""   # vide tant qu'elle tourne, sinon « réussie » ou le message d'échec
        self.debut = datetime.now()
        self.processus: subprocess.Popen | None = None

    @property
    def commande(self) -> str:
        return "forgewright " + " ".join(f'"{a}"' if " " in a else a for a in self.arguments)

    def afficher(self, ligne: str) -> None:
        self.lignes.append(f"{datetime.now():%H:%M:%S} {ligne}")


class Interface:
    def __init__(self, params: Parametres, port: int = 0):
        self.params = params
        self.jeton = secrets.token_urlsafe(24)
        self.session = secrets.token_urlsafe(24)
        self.taches: dict[str, Tache] = {}
        self.verrous: dict[str, threading.Lock] = {}
        interface = self

        class Gestionnaire(_Gestionnaire):
            app = interface

        self.serveur = ThreadingHTTPServer(("127.0.0.1", port), Gestionnaire)
        self.port = self.serveur.server_address[1]

    @property
    def adresse(self) -> str:
        return f"http://127.0.0.1:{self.port}/?jeton={self.jeton}"

    # Données -----------------------------------------------------------------------------------
    def labs(self) -> list[dict]:
        return catalogue.labs(self.params)

    def lab(self, hyperviseur: str, nom: str) -> dict:
        for lab in self.labs():
            if lab["hyperviseur"] == hyperviseur and lab["nom"] == nom:
                return lab
        raise ValueError(f"lab inconnu : {nom}")

    def plan(self, fichier: str | Path, hyperviseur: str | None = None):
        """Plan d'une topologie ; avec un hyperviseur, les modèles qui y sont construits (avertissements)."""
        from forgewright import plan as plans
        from forgewright.topologie import charger

        fichier = Path(fichier)
        if not fichier.is_file():
            raise ValueError(f"fichier de topologie introuvable ({fichier})")
        topo, erreurs = charger(fichier)
        if erreurs:
            raise ValueError("; ".join(erreurs))
        return topo, plans.planifier(topo, catalogue.modeles_prets(self.params, hyperviseur) if hyperviseur else None)

    def journaux(self, nom: str) -> list[Path]:
        if not self.params.journaux.exists():
            return []
        fichiers = [f for f in self.params.journaux.glob(f"*{nom}*.log")]
        return sorted(fichiers, key=lambda f: f.stat().st_mtime, reverse=True)[:8]

    def en_cours(self) -> list[Tache]:
        return [t for t in self.taches.values() if not t.fin]

    # Tâches ------------------------------------------------------------------------------------
    def verifier_maitre(self, maitre: str) -> None:
        from forgewright.coffre import Coffre, ErreurCoffre

        coffre = Coffre(self.params.coffre)
        if not coffre.existe():
            raise ErreurCoffre("le coffre n'existe pas encore : créez-le depuis l'accueil")
        coffre.ouvrir(maitre)

    def lancer(self, titre: str, cible: str, arguments: list[str], retour: str, maitre: str | None = None,
               verifier: bool = True) -> Tache:
        """Lance « forgewright <arguments> » ; le mot de passe maître (vérifié d'abord) passe par un tube."""
        verrou = self.verrous.setdefault(cible, threading.Lock())
        if not verrou.acquire(blocking=False):
            raise ValueError(f"une tâche tourne déjà sur {cible}")
        try:
            if maitre is not None and verifier:
                self.verifier_maitre(maitre)
            tache = Tache(titre, cible, arguments, retour)
            environnement = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1", NO_COLOR="1",
                                 COLUMNS="160", FORGEWRIGHT_RACINE=str(self.params.racine))
            from forgewright.cli import ENTREE_MAITRE
            environnement[ENTREE_MAITRE] = "1"
            options = {}
            if os.name == "nt":   # pas de fenêtre de console ; groupe à part pour pouvoir l'interrompre
                options["creationflags"] = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
            tache.processus = subprocess.Popen(
                [_python(), "-m", "forgewright", *arguments], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, env=environnement, encoding="utf-8", errors="replace", **options)
        except Exception:
            verrou.release()
            raise
        try:
            tache.processus.stdin.write((maitre or "") + "\n")
            tache.processus.stdin.close()
        except OSError:
            pass   # commande déjà terminée (erreur immédiate) : sa sortie le dira
        self.taches[tache.id] = tache
        self.params.journaux.mkdir(parents=True, exist_ok=True)
        sain = re.sub(r"[^A-Za-z0-9-]+", "-", cible).strip("-")
        chemin = self.params.journaux / f"interface-{sain}-{datetime.now():%Y%m%d-%H%M%S}.log"

        def suivre() -> None:
            with chemin.open("a", encoding="utf-8") as sortie:
                sortie.write(f"{datetime.now():%H:%M:%S} {tache.commande}\n")
                try:
                    for ligne in tache.processus.stdout:
                        ligne = ligne.rstrip("\r\n")
                        tache.afficher(ligne)
                        sortie.write(f"{datetime.now():%H:%M:%S} {ligne}\n")
                        sortie.flush()
                    code = tache.processus.wait()
                    tache.fin = "réussie" if code == 0 else f"échec (code {code}) : voir les dernières lignes"
                except Exception as exc:  # noqa: BLE001 - toute erreur est montrée dans la page
                    tache.fin = f"échec : {exc}"
                finally:
                    duree = (datetime.now() - tache.debut).total_seconds() / 60
                    sortie.write(f"{datetime.now():%H:%M:%S} Terminée en {duree:.0f} min : {tache.fin}\n")
                    verrou.release()

        threading.Thread(target=suivre, daemon=True).start()
        return tache

    def interrompre(self, tache: Tache) -> None:
        if tache.fin or not tache.processus:
            return
        if os.name == "nt":
            tache.processus.send_signal(signal.CTRL_BREAK_EVENT)
        else:
            tache.processus.send_signal(signal.SIGINT)   # Ctrl+C : la commande range ce qu'elle a commencé
        tache.afficher("Interruption demandée.")


class _Gestionnaire(BaseHTTPRequestHandler):
    app: Interface

    def log_message(self, *args) -> None:  # pas de journal HTTP (l'adresse contient le jeton)
        pass

    # Contrôles ---------------------------------------------------------------------------------
    def _hote_valide(self) -> bool:
        return self.headers.get("Host", "") in (f"127.0.0.1:{self.app.port}", f"localhost:{self.app.port}")

    def _session_valide(self) -> bool:
        lu = cookies.SimpleCookie(self.headers.get("Cookie", ""))
        return COOKIE in lu and secrets.compare_digest(lu[COOKIE].value, self.app.session)

    def _envoyer(self, code: int, corps: str | bytes, entetes: dict | None = None,
                 type_contenu: str = "text/html; charset=utf-8") -> None:
        donnees = corps.encode("utf-8") if isinstance(corps, str) else corps
        self.send_response(code)
        self.send_header("Content-Type", type_contenu)
        self.send_header("Content-Length", str(len(donnees)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Content-Security-Policy", CSP)
        for cle, valeur in (entetes or {}).items():
            self.send_header(cle, valeur)
        self.end_headers()
        self.wfile.write(donnees)

    def _rediriger(self, cible: str, entetes: dict | None = None) -> None:
        self.send_response(303)
        self.send_header("Location", cible)
        for cle, valeur in (entetes or {}).items():
            self.send_header(cle, valeur)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _page(self, titre: str, contenu: str, actif: str = "", fil: str = "", script: bool = False) -> str:
        onglets = (("/", "accueil", "ACCUEIL"), ("/modeles", "modeles", "MODÈLES DE VM"),
                   ("/infras", "infras", "INFRASTRUCTURES"), ("/taches", "taches", "TÂCHES"))
        nav = "".join(f"<a href='{lien}' class='{'actif' if cle == actif else ''}'>{libelle}</a>"
                      for lien, cle, libelle in onglets)
        en_cours = len(self.app.en_cours())
        indicateur = (f"<a class='badge attention' href='/taches'>{en_cours} tâche(s) en cours</a>" if en_cours
                      else "<span class='badge ok'>prêt</span>")
        return (
            "<!DOCTYPE html><html lang='fr'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width, initial-scale=1'>"
            f"<title>{_e(titre)} - ForgeWright</title><link rel='icon' href='/static/favicon.png'>"
            "<link rel='stylesheet' href='/static/style.css'></head><body>"
            "<header><div class='ligne'><a class='marque' href='/'><img src='/static/favicon.png' alt=''>"
            "<span><b>FORGEWRIGHT</b><small>LABS SISR</small></span></a>"
            f"<nav aria-label='Navigation principale'>{nav}</nav></div>"
            f"<div class='entete-droite'>{indicateur}<span>version {_e(__version__)}</span>"
            "<form method='post' action='/quitter'><button class='secondaire petit'>Quitter</button></form></div>"
            f"</header><main>{fil}{contenu}</main>"
            "<footer><span>ForgeWright - licence MIT - accessible depuis ce PC seulement (127.0.0.1)</span>"
            f"<span>Données : {_e(self.app.params.racine)}</span></footer>"
            + ("<script src='/static/tache.js'></script>" if script else "") + "</body></html>")

    def _erreur(self, code: int, titre: str, message: str, retour: str = "/") -> None:
        self._envoyer(code, self._page(titre, f"<h1>{_e(titre)}</h1><p class='alerte'>{_e(message)}</p>"
                                              f"<p><a href='{_e(retour)}'>Retour</a></p>"))

    def _refuser(self, message: str = "Accès refusé : ouvrez ForgeWright par son raccourci ou par « forgewright web ».") -> None:
        self._envoyer(403, "<!DOCTYPE html><html lang='fr'><meta charset='utf-8'><title>Accès refusé</title>"
                           f"<p>{_e(message)}</p>")

    # GET -----------------------------------------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802
        if not self._hote_valide():
            return self._refuser("Hôte non autorisé.")
        url = urllib.parse.urlsplit(self.path)
        requete = urllib.parse.parse_qs(url.query)
        jeton = requete.get("jeton", [""])[0]
        if url.path == "/" and jeton:
            if not secrets.compare_digest(jeton, self.app.jeton):
                return self._refuser()
            return self._rediriger("/", {"Set-Cookie": f"{COOKIE}={self.app.session}; HttpOnly; SameSite=Strict; Path=/"})
        if not self._session_valide():
            return self._refuser()
        m = [urllib.parse.unquote(x) for x in url.path.strip("/").split("/") if x]
        try:
            if not m:
                return self._envoyer(200, self._accueil())
            if m[0] == "static":
                return self._statique(m[1:])
            if m == ["modeles"]:
                return self._envoyer(200, self._modeles())
            if m[0] == "modele" and len(m) == 3:
                return self._envoyer(200, self._modele(m[1], m[2]))
            if m == ["infras"]:
                return self._envoyer(200, self._infras())
            if m[0] == "infra" and len(m) == 2:
                return self._envoyer(200, self._infra(m[1]))
            if m[0] == "lab" and len(m) == 3:
                return self._envoyer(200, self._lab(m[1], m[2]))
            if m == ["taches"]:
                return self._envoyer(200, self._taches())
            if m[0] == "tache" and len(m) >= 2 and m[1] in self.app.taches:
                tache = self.app.taches[m[1]]
                if len(m) == 3 and m[2] == "lignes":
                    depuis = int(requete.get("depuis", ["0"])[0] or 0)
                    corps = json.dumps({"lignes": tache.lignes[depuis:], "fin": bool(tache.fin)}, ensure_ascii=False)
                    return self._envoyer(200, corps, type_contenu="application/json; charset=utf-8")
                return self._envoyer(200, self._tache(tache))
            if m[0] == "journal" and len(m) == 2:
                return self._envoyer(200, self._journal(m[1]))
        except (ValueError, KeyError) as exc:
            return self._erreur(400, "Erreur", str(exc))
        self._erreur(404, "Page introuvable", "Cette page n'existe pas.")

    def _statique(self, morceaux: list[str]) -> None:
        chemin = RESSOURCES.joinpath(*morceaux) if morceaux else RESSOURCES
        if (not morceaux or any(not re.fullmatch(r"[A-Za-z0-9._-]+", x) or x.startswith(".") for x in morceaux)
                or chemin.suffix not in TYPES or not chemin.is_file()):
            return self._erreur(404, "Page introuvable", "Fichier inconnu.")
        self._envoyer(200, chemin.read_bytes(), type_contenu=TYPES[chemin.suffix])

    # Morceaux de page ----------------------------------------------------------------------------
    @staticmethod
    def _badge(texte: str, classe: str = "") -> str:
        return f"<span class='badge {classe}'>{_e(texte)}</span>"

    @staticmethod
    def _champ_maitre() -> str:
        return ("<label>Mot de passe maître du coffre<br><input type='password' name='maitre' required "
                "autocomplete='current-password'></label>")

    def _fiches(self, plan, secrets_lab: dict | None = None, etats: dict | None = None) -> str:
        from forgewright import fiche as fiches_vm

        cartes = []
        for f in fiches_vm.fiches(plan):
            etat = (etats or {}).get(f.nom)
            badge = ""
            if etat is not None:
                badge = (self._badge("absente", "ko") if not etat.get("existe") else
                         self._badge("allumée", "ok") if etat.get("allumee") else self._badge("éteinte"))
            comptes = ""
            for a in f.acces:
                if a.cle and secrets_lab is not None:
                    mot = f"<span class='mono secret'>{_e(secrets_lab.get(a.cle, '(absent du coffre)'))}</span>"
                elif a.cle:
                    mot = "<span class='discret'>••••••••</span>"
                else:
                    mot = ""
                comptes += (f"<div class='compte'><span class='usage'>{_e(a.usage)}"
                            f"{' - ' + _e(a.note) if a.note else ''}</span>"
                            f"<span class='mono'>{_e(a.identifiant)}</span>{mot}</div>")
            liste = lambda lignes: "<ul>" + "".join(f"<li>{_e(x)}</li>" for x in lignes) + "</ul>"  # noqa: E731
            corps = f"<dt>Rôle</dt><dd>{_e(', '.join(f.fonctions))}</dd><dt>Réseau</dt><dd>{liste(f.reseau)}</dd>"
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
            cartes.append(f"<article class='fiche'><div class='titre'><div><b>{_e(f.nom)}</b><span>{_e(f.systeme)}</span>"
                          f"</div>{badge}</div><dl>{corps}</dl>{plus}</article>")
        return f"<div class='grille'>{''.join(cartes)}</div>"

    def _zones(self, topo, plan) -> str:
        lignes = ""
        for nom, zone in topo.zones.items():
            reseau = f"10.{topo.site.id}.{zone.vlan}"
            machines = ", ".join(m.nom for m in topo.machines if m.zone == nom) or "-"
            dhcp = ""
            if zone.dhcp:
                dhcp = f"DHCP .{zone.dhcp.plage[0]} à .{zone.dhcp.plage[1]}"
            lignes += (f"<tr><td><b>{_e(nom)}</b></td><td>{zone.vlan}</td><td class='mono'>{reseau}.0/24</td>"
                       f"<td class='mono'>{reseau}.254</td><td>{_e(machines)}</td><td>{_e(dhcp or '-')}</td></tr>")
        flux = "".join(f"<tr><td class='mono'>{_e(s)}</td><td class='mono'>{_e(d)}</td><td>{_e(p)} {_e(port)}</td>"
                       f"<td>{_e(motif)}</td></tr>" for s, d, p, port, motif in plan.flux)
        sortie = ("<table><tr><th>Zone</th><th>VLAN</th><th>Réseau</th><th>Passerelle</th><th>Machines</th>"
                  f"<th>Adressage</th></tr>{lignes}</table>")
        politique = topo.pare_feu.regles
        sortie += (f"<p class='discret'>Pare-feu OPNsense : politique « {_e(politique)} », refus par défaut"
                   + (" ; les flux de service ci-dessous sont ouverts en plus entre les zones.</p>" if flux else ".</p>"))
        if flux:
            sortie += ("<details><summary>Flux de service ouverts (" + str(len(plan.flux)) + ")</summary>"
                       "<table><tr><th>Source</th><th>Destination</th><th>Port</th><th>Pour</th></tr>"
                       f"{flux}</table></details>")
        return sortie

    # Pages ---------------------------------------------------------------------------------------
    def _accueil(self) -> str:
        from forgewright.coffre import Coffre

        params = self.app.params
        hyps = catalogue.hyperviseurs()
        modeles = catalogue.modeles(params)
        labs = self.app.labs()
        coffre = Coffre(params.coffre).existe()
        cartes = ""
        for cle, info in hyps.items():
            if cle == "proxmox":
                etat, classe = "ligne de commande", ""
            else:
                etat, classe = ("installé", "ok") if info["present"] else ("absent", "ko")
            prets = sum(1 for m in modeles if (m[cle]["pret"] if cle in catalogue.LOCAUX else False))
            detail = (f"{prets} modèle(s) de VM prêt(s)" if cle in catalogue.LOCAUX and info["present"]
                      else info["detail"])
            cartes += (f"<div class='carte'><div class='entre'><h3>{_e(LIBELLES[cle])}</h3>{self._badge(etat, classe)}</div>"
                       f"<p>{_e(detail)}</p></div>")
        etapes = []
        if not coffre:
            etapes.append("<div class='panneau formulaire'><h3>1. Créer le coffre de secrets</h3>"
                          "<p class='discret'>Il chiffre les mots de passe des labs et la clé SSH des modèles. "
                          "Le mot de passe maître (12 caractères minimum) n'est enregistré nulle part : ne le perdez pas.</p>"
                          "<form method='post' action='/coffre/creer' class='formulaire'>"
                          "<div class='ligne'><label>Mot de passe maître<br><input type='password' name='maitre' required "
                          "minlength='12' autocomplete='new-password'></label><label>Confirmation<br><input type='password' "
                          "name='confirmation' required minlength='12' autocomplete='new-password'></label></div>"
                          "<div><button>Créer le coffre</button></div></form></div>")
        if not any(m[h]["pret"] for m in modeles for h in catalogue.LOCAUX):
            etapes.append("<div class='panneau'><h3>Construire les modèles de VM</h3><p class='discret'>Un modèle est "
                          "une machine installée une fois pour toutes ; chaque lab en fait des clones en quelques "
                          "secondes.</p><p><a class='bouton' href='/modeles'>Voir les modèles</a></p></div>")
        etapes.append("<div class='panneau'><h3>Choisir une infrastructure</h3><p class='discret'>Zones réseau, "
                      "machines, services : le plan et la fiche de chaque machine avant de déployer.</p>"
                      "<p><a class='bouton' href='/infras'>Ouvrir le catalogue</a></p></div>")
        if labs:
            lignes = "".join(
                f"<tr><td><a href='/lab/{l['hyperviseur']}/{_e(_q(l['nom']))}'>{_e(l['nom'])}</a></td>"
                f"<td>{_e(LIBELLES[l['hyperviseur']])}</td><td>{l['machines']}</td>"
                f"<td class='discret'>{_e(Path(l['fichier']).name if l['fichier'] else '-')}</td></tr>" for l in labs)
            tableau = ("<table><tr><th>Lab</th><th>Hyperviseur</th><th>Machines</th><th>Topologie</th></tr>"
                       f"{lignes}</table>")
        else:
            tableau = "<p class='discret'>Aucun lab déployé pour l'instant.</p>"
        contenu = (
            "<h1>Forge ton lab. <em>Entraîne-toi.</em></h1>"
            "<p class='intro'>Choisissez une infrastructure, un hyperviseur, et ForgeWright déploie puis vérifie "
            "les machines, le pare-feu et les services. Tout reste sur ce PC.</p>"
            f"<h2>Hyperviseurs</h2><div class='grille'>{cartes}</div>"
            f"<h2>Pour commencer</h2><div class='grille'>{''.join(etapes)}</div>"
            f"<h2>Labs déployés</h2>{tableau}")
        return self._page("Accueil", contenu, "accueil")

    def _modeles(self) -> str:
        params = self.app.params
        hyps = catalogue.hyperviseurs()
        lignes = ""
        for m in catalogue.modeles(params):
            iso = (self._badge("ISO présent", "ok") if m["iso"] else
                   self._badge("téléchargé au besoin", "") if m["iso_auto"] else self._badge("ISO à fournir", "attention"))
            vmware = (self._badge(m["vmware"]["etat"], "ok") if m["vmware"]["pret"] else self._badge("à construire"))
            if not m["virtualbox"]["pris_en_charge"]:
                vbox = self._badge("pas encore pris en charge", "ko")
            else:
                vbox = self._badge(f"prêt ({m['virtualbox']['version']})", "ok") if m["virtualbox"]["pret"] else \
                    self._badge("à construire")
            liens = []
            for h in catalogue.LOCAUX:
                if hyps[h]["present"] and (h == "vmware" or m["virtualbox"]["pris_en_charge"]):
                    action = "Reconstruire" if m[h]["pret"] else "Construire"
                    liens.append(f"<a class='bouton secondaire' href='/modele/{h}/{_e(m['nom'])}'>{action} "
                                 f"({_e(LIBELLES[h].split()[0])})</a>")
            reglages = ("<details><summary>Réglages imposés</summary><ul>" +
                        "".join(f"<li>{_e(r)}</li>" for r in m["reglages"]) + "</ul></details>") if m["reglages"] else ""
            lignes += (f"<tr><td><b>{_e(m['nom'])}</b><br><span class='discret'>{_e(m['description'])}</span>{reglages}</td>"
                       f"<td>{iso}</td><td>{vmware}</td><td>{vbox}</td><td><div class='ligne'>{''.join(liens) or '-'}</div></td></tr>")
        windows = (
            "<div class='panneau formulaire'><h3>Ajouter un ISO Windows</h3><p class='discret'>Les ISO Debian et "
            "OPNsense sont téléchargés et vérifiés automatiquement. Ceux de Windows Server 2025 et Windows 11 "
            "(versions d'évaluation gratuites) se téléchargent sur le site de Microsoft (Evaluation Center), "
            "puis s'enregistrent ici : ForgeWright les copie dans son dépôt.</p>"
            "<form method='post' action='/depot/enregistrer' class='ligne'><label>Chemin du fichier ISO<br>"
            "<input type='text' name='chemin' required placeholder='C:\\Users\\...\\Downloads\\...iso' size='60'></label>"
            "<button>Enregistrer l'ISO</button></form></div>")
        contenu = ("<h1>Modèles <em>de VM</em></h1><p class='intro'>Chaque modèle s'installe une seule fois, sans "
                   "intervention ; les labs en font ensuite des clones liés en quelques secondes. Un modèle est "
                   "propre à son hyperviseur.</p><h2>Catalogue</h2>"
                   "<table><tr><th>Modèle</th><th>ISO</th><th>VMware</th><th>VirtualBox</th><th>Action</th></tr>"
                   f"{lignes}</table><h2>Installation de Windows</h2>{windows}")
        return self._page("Modèles de VM", contenu, "modeles")

    def _modele(self, hyperviseur: str, nom: str) -> str:
        if hyperviseur not in catalogue.LOCAUX:
            raise ValueError(f"hyperviseur inconnu : {hyperviseur}")
        modele = next((m for m in catalogue.modeles(self.app.params) if m["nom"] == nom), None)
        if not modele:
            raise ValueError(f"modèle inconnu : {nom}")
        arguments = ["modele", "construire", nom] if hyperviseur == "vmware" else ["virtualbox", "modele", nom]
        avertissement = ""
        if not modele["iso"] and not modele["iso_auto"]:
            avertissement = ("<p class='alerte'>ISO absent : enregistrez d'abord l'ISO d'évaluation depuis la page "
                             "des modèles.</p>")
        reglages = "".join(f"<li>{_e(r)}</li>" for r in modele["reglages"])
        contenu = (
            f"<div class='fil'><a href='/modeles'>Modèles de VM</a> / {_e(nom)}</div>"
            f"<h1>{_e(nom)} <em>{_e(LIBELLES[hyperviseur])}</em></h1><p class='intro'>{_e(modele['description'])}</p>"
            "<div class='grille'><div class='panneau formulaire'>"
            f"<h3>Construire le modèle</h3><p class='discret'>Durée indicative : {_e(DUREES.get(nom, '15 à 40 min'))}, "
            "sans intervention. Le PC ne se met pas en veille pendant la construction. La version précédente est "
            "remplacée une fois la nouvelle prête et testée.</p>" + avertissement +
            f"<form method='post' action='/modele/{hyperviseur}/{_e(nom)}/construire' class='formulaire'>"
            f"{self._champ_maitre()}<div><button>Lancer la construction</button></div></form>"
            f"<p class='discret'>Commande équivalente :</p><pre class='commande'>forgewright {_e(' '.join(arguments))}</pre></div>"
            + (f"<div class='panneau'><h3>Réglages imposés au modèle</h3><ul>{reglages}</ul></div>" if reglages else "")
            + "</div>")
        return self._page(f"Modèle {nom}", contenu, "modeles")

    def _infras(self) -> str:
        params = self.app.params
        hyps = catalogue.hyperviseurs()
        prets = {h: catalogue.modeles_prets(params, h) for h in catalogue.LOCAUX}
        sections = {"deployables": [], "modifs": [], "proxmox": [], "invalides": []}
        for infra in catalogue.infras(params):
            if infra.erreurs:
                sections["invalides"].append(infra)
            elif infra.modification:
                sections["modifs"].append(infra)
            elif infra.proxmox:
                sections["proxmox"].append(infra)
            else:
                sections["deployables"].append(infra)

        def carte(infra, deployable: bool) -> str:
            r = catalogue.resume(infra)
            badges = ""
            if deployable:
                for h in catalogue.LOCAUX:
                    ok, raisons = catalogue.compatibilite(params, infra, h, prets[h])
                    if not hyps[h]["present"]:
                        badges += self._badge(f"{LIBELLES[h].split()[0]} absent")
                    elif ok:
                        badges += self._badge(f"{LIBELLES[h].split()[0]} prêt", "ok")
                    elif all("à construire" in x for x in raisons):
                        badges += self._badge(f"{LIBELLES[h].split()[0]} : modèles à construire", "attention")
                    else:
                        badges += self._badge(f"{LIBELLES[h].split()[0]} non pris en charge", "ko")
            origine = self._badge("mon infra", "attention") if infra.origine == "perso" else ""
            description = infra.description if len(infra.description) < 230 else infra.description[:227] + "..."
            services = ", ".join(r["services"]) or "réseau seul"
            return (f"<a class='carte' href='/infra/{_e(_q(infra.nom))}'><div class='entre'><h3>{_e(infra.nom)}</h3>"
                    f"{origine}</div><p>{_e(description or 'Sans description.')}</p>"
                    f"<p class='discret'>{len(r['machines'])} machine(s) + pare-feu, {len(r['zones'])} zone(s) : "
                    f"{_e(services)}</p><div class='ligne'>{badges}</div></a>")

        contenu = ("<h1>Infra<em>structures</em></h1><p class='intro'>Chaque infrastructure est un fichier de "
                   "topologie : zones réseau, machines, rôles et services. Ouvrez-en une pour voir son plan "
                   "d'adressage, la fiche de chaque machine et la déployer. Vos propres fichiers vont dans "
                   f"<code>{_e(catalogue.dossier_infras(params))}</code>.</p>")
        titres = {"deployables": "Prêtes à déployer", "modifs": "Sujets de modification (état cible d'un lab déployé)",
                  "proxmox": "Pour Proxmox VE (ligne de commande)", "invalides": "Fichiers à corriger"}
        for cle, titre in titres.items():
            if sections[cle]:
                contenu += f"<h2>{_e(titre)}</h2><div class='grille'>{''.join(carte(i, cle == 'deployables') for i in sections[cle])}</div>"
        return self._page("Infrastructures", contenu, "infras")

    def _infra(self, nom: str) -> str:
        params = self.app.params
        infra = catalogue.trouver(params, nom)
        fil = f"<div class='fil'><a href='/infras'>Infrastructures</a> / {_e(infra.nom)}</div>"
        if infra.erreurs or not infra.topo:
            return self._page(nom, f"<h1>{_e(nom)}</h1><div class='alerte'><ul>" +
                              "".join(f"<li>{_e(x)}</li>" for x in infra.erreurs) + "</ul></div>", "infras", fil)
        topo, plan = self.app.plan(infra.fichier)
        hyps = catalogue.hyperviseurs()
        deployes = {(l["hyperviseur"], l["nom"]) for l in self.app.labs()}
        options = ""
        premier = True
        for h in catalogue.LOCAUX:
            ok, raisons = catalogue.compatibilite(params, infra, h)
            if not hyps[h]["present"]:
                ok, raisons = False, [f"{LIBELLES[h]} n'est pas installé sur ce PC"]
            deja = (h, topo.lab) in deployes
            texte = ("déployable" + (" - déjà déployé : relancer complète les machines manquantes" if deja else "")
                     if ok else "; ".join(raisons))
            coche = " checked" if ok and premier else ""
            premier = premier and not ok
            options += (f"<label class='option{'' if ok else ' inactif'}'><input type='radio' name='hyperviseur' "
                        f"value='{h}'{coche}{'' if ok else ' disabled'}><div><b>{_e(LIBELLES[h])}</b>"
                        f"<span>{_e(texte)}</span></div></label>")
        possible = "checked" in options
        if infra.modification:
            deploiement = ("<div class='panneau'><h3>Sujet de modification</h3><p class='discret'>Ce fichier décrit "
                           f"l'état cible du lab {_e(topo.lab)} après une demande type jury. Sur un lab VMware déployé :</p>"
                           f"<pre class='commande'>forgewright lab plan-modif {_e(infra.fichier.name)}\n"
                           f"forgewright lab appliquer {_e(infra.fichier.name)}</pre></div>")
        elif infra.proxmox:
            deploiement = ("<div class='panneau'><h3>Proxmox VE</h3><p class='discret'>Ce lab se déploie sur un "
                           "serveur Proxmox VE, en ligne de commande :</p><pre class='commande'>" +
                           _e("\n".join(infra.commandes) or f"forgewright proxmox deployer <lab hôte> {infra.fichier.name}")
                           + "</pre></div>")
        else:
            copie = ("" if infra.origine == "perso" else
                     f"<p class='discret'>L'exemple est d'abord recopié dans <code>{_e(catalogue.dossier_infras(params))}</code> : "
                     "vous pourrez le modifier, et le lab garde son fichier même après une mise à jour.</p>")
            deploiement = (
                "<div class='panneau formulaire'><h3>Déployer</h3>"
                f"<form method='post' action='/infra/{_e(_q(infra.nom))}/deployer' class='formulaire'>"
                f"<div class='choix'>{options}</div>{self._champ_maitre()}"
                f"<div><button{'' if possible else ' disabled'}>Déployer le lab {_e(topo.lab)}</button></div></form>"
                f"{copie}<p class='discret'>Commande équivalente :</p><pre class='commande'>"
                f"forgewright lab deployer {_e(infra.fichier.name)}          (VMware)\n"
                f"forgewright virtualbox deployer {_e(infra.fichier.name)}   (VirtualBox)</pre></div>")
        chiffres = (
            f"<div class='grille'><div class='carte'><span class='chiffre'>{len(plan.vms)}</span><p>machines, pare-feu "
            f"compris</p></div><div class='carte'><span class='chiffre'>{len(topo.zones)}</span><p>zones réseau "
            f"(VLAN), plan 10.{topo.site.id}.x.x</p></div><div class='carte'><span class='chiffre'>"
            f"{plan.memoire_totale / 1024:.0f} Go</span><p>de mémoire pour les VM (profil {_e(topo.profil)})</p></div>"
            f"<div class='carte'><span class='chiffre'>{_e(topo.mode.capitalize())}</span><p>"
            + ("mots de passe simples, comme demandé à l'épreuve" if topo.mode == "examen" else
               "mots de passe forts, gardés dans le coffre") +
            f"</p></div></div>")
        domaine = (f"<p class='discret'>Domaine {_e(plan.domaine)} (NetBIOS {_e(plan.netbios)}).</p>"
                   if plan.domaine else "")
        avertissements = "".join(f"<p class='note'>{_e(a)}</p>" for a in plan.avertissements)
        contenu = (f"<h1>{_e(infra.nom)}</h1><p class='intro'>{_e(infra.description)}</p>"
                   f"<h2>En bref</h2>{chiffres}{domaine}{avertissements}"
                   f"<h2>Déploiement</h2>{deploiement}"
                   f"<h2>Plan réseau</h2>{self._zones(topo, plan)}"
                   "<h2>Fiche de chaque machine</h2><p class='discret'>Les mots de passe sont générés au déploiement "
                   "et gardés dans le coffre ; la page du lab les affiche à la demande.</p>"
                   f"{self._fiches(plan)}")
        return self._page(infra.nom, contenu, "infras", fil)

    def _lab(self, hyperviseur: str, nom: str, secrets_lab: dict | None = None) -> str:
        params = self.app.params
        lab = self.app.lab(hyperviseur, nom)
        fil = "<div class='fil'><a href='/'>Accueil</a> / Labs / " + _e(nom) + "</div>"
        try:
            if hyperviseur == "vmware":
                from forgewright import lab as labs_vmware
                etats = labs_vmware.etat_lab(params, nom)
            else:
                from forgewright import virtualbox_lab as vl
                etats = vl.etat_lab(params, nom)
            avertissement = ""
        except Exception as exc:  # noqa: BLE001 - hyperviseur absent ou qui ne répond pas : la page reste lisible
            etats = []
            avertissement = f"<p class='alerte'>État des machines indisponible : {_e(exc)}</p>"
        lignes = ""
        for m in etats:
            if not m["existe"]:
                texte, classe = "absente", "ko"
            elif m["allumee"]:
                texte, classe = ("allumée" if m["pret"] else "allumée, premier démarrage en cours"), "ok"
            else:
                texte, classe = "éteinte", ""
            lignes += (f"<tr><td><b>{_e(m['nom'])}</b></td><td>{_e(m['modele'])}</td><td class='mono'>{_e(m['adresse'])}</td>"
                       f"<td class='mono'>{_e(m.get('vue') or '-')}</td><td>{self._badge(texte, classe)}</td></tr>")
        q = _q(nom)
        base = f"/lab/{hyperviseur}/{_e(q)}"
        verifier = "lab verifier <topologie>" if hyperviseur == "vmware" else f"virtualbox controler {nom}"
        actions = (
            "<div class='grille'>"
            f"<div class='panneau formulaire'><h3>Vérifier</h3><p class='discret'>Réseau, flux autorisés et bloqués, "
            f"services et publication HTTPS, depuis chaque machine.</p><form method='post' action='{base}/verifier' "
            f"class='formulaire'>{self._champ_maitre()}<div><button>Lancer les contrôles</button></div></form>"
            f"<pre class='commande'>forgewright {_e(verifier)}</pre></div>"
            "<div class='panneau formulaire'><h3>Allumer ou éteindre</h3><p class='discret'>Aucune VM ne doit tourner "
            "sans servir : éteignez le lab à la fin du TP, il se rallume dans le même état.</p><div class='ligne'>"
            f"<form method='post' action='{base}/demarrer'><button class='secondaire'>Démarrer</button></form>"
            f"<form method='post' action='{base}/arreter'><button class='secondaire'>Arrêter</button></form></div></div>"
            "<div class='panneau formulaire'><h3>Détruire</h3><p class='discret'>Supprime les machines du lab et ses "
            "secrets. Les modèles restent.</p>"
            f"<form method='post' action='{base}/detruire' class='formulaire'>{self._champ_maitre()}"
            f"<label>Tapez le nom du lab pour confirmer<br><input type='text' name='confirmer' required "
            f"autocomplete='off' placeholder='{_e(nom)}'></label><div><button class='danger'>Détruire le lab</button>"
            "</div></form></div></div>")
        contenu = (f"<div class='entre'><h1>Lab <em>{_e(nom)}</em></h1>{self._badge(LIBELLES[hyperviseur])}</div>"
                   "<h2>Machines</h2><table><tr><th>Machine</th><th>Modèle</th><th>Adresse prévue</th><th>Adresse vue</th>"
                   f"<th>État</th></tr>{lignes}</table>{avertissement}<h2>Actions</h2>{actions}")
        try:
            topo, plan = self.app.plan(lab["fichier"], hyperviseur)
            contenu += self._acces(hyperviseur, plan)
            if secrets_lab is None:
                demande = (f"<form method='post' action='{base}/secrets' class='ligne'>{self._champ_maitre()}"
                           "<button class='secondaire'>Afficher les mots de passe</button></form>")
            else:
                demande = ("<p class='note'>Mots de passe affichés sur cette page seulement (elle n'est pas gardée en "
                           f"cache). <a href='{base}'>Les masquer</a>.</p>")
            contenu += (f"<h2>Fiche de chaque machine</h2>{demande}"
                        f"{self._fiches(plan, secrets_lab, {e['nom']: e for e in etats})}")
            contenu += f"<h2>Plan réseau</h2>{self._zones(topo, plan)}"
        except Exception as exc:  # noqa: BLE001 - la fiche est un plus : son absence n'empêche pas la page
            contenu += f"<h2>Fiche du lab</h2><p class='discret'>Indisponible : {_e(exc)}</p>"
        journaux = self.app.journaux(nom)
        if journaux:
            contenu += "<h2>Derniers journaux</h2><ul>" + "".join(
                f"<li><a href='/journal/{_e(_q(j.name))}'>{_e(j.name)}</a></li>" for j in journaux) + "</ul>"
        return self._page(f"Lab {nom}", contenu, "accueil", fil)

    def _acces(self, hyperviseur: str, plan) -> str:
        """Services publiés par le lab et ce qu'il faut sur le PC pour les ouvrir."""
        if not plan.publies:
            return ""
        params = self.app.params
        try:
            if hyperviseur == "virtualbox":
                from forgewright import virtualbox_lab as vl
                infos = vl.acces(params, plan)
                port = infos["ports"].get("https") if infos["ports"] else None
                cible = "127.0.0.1"
                suffixe = "" if port in (None, 443) else f":{port}"
            else:
                from forgewright import lab as labs_vmware
                infos = labs_vmware.acces(params, plan)
                cible, suffixe = infos["adresse"] or "<adresse WAN du pare-feu>", ""
        except Exception as exc:  # noqa: BLE001
            return f"<h2>Accès depuis ce PC</h2><p class='discret'>Indisponible : {_e(exc)}</p>"
        liens = "".join(f"<li><a href='https://{_e(n)}{_e(suffixe)}' target='_blank' rel='noopener'>https://{_e(n)}{_e(suffixe)}"
                        "</a></li>" for n in infos["noms"])
        noms = " ".join(infos["noms"])
        etapes = (f"<p class='discret'>1. Résolution des noms vers {_e(cible)} (PowerShell en administrateur, une fois "
                  "par lab) :</p><pre class='commande'>Add-Content -Path $env:SystemRoot\\System32\\drivers\\etc\\hosts "
                  f"-Value \"{_e(cible)} {_e(noms)}  # forgewright {_e(plan.lab)}\"</pre>")
        if infos["ac"].exists():
            etapes += ("<p class='discret'>2. Confiance dans l'autorité de certification du lab (PowerShell normal, "
                       "Windows demande confirmation) :</p><pre class='commande'>Import-Certificate -FilePath "
                       f"\"{_e(infos['ac'])}\" -CertStoreLocation Cert:\\CurrentUser\\Root</pre>")
        return (f"<h2>Accès depuis ce PC</h2><div class='panneau'><h3>Services publiés en HTTPS</h3><ul>{liens}</ul>"
                f"{etapes}</div>")

    def _taches(self) -> str:
        if not self.app.taches:
            return self._page("Tâches", "<h1>Tâches</h1><p class='discret'>Aucune tâche lancée depuis l'ouverture "
                                        "de l'interface.</p>", "taches")
        lignes = ""
        for t in reversed(list(self.app.taches.values())):
            etat = (self._badge("en cours", "attention") if not t.fin else
                    self._badge("réussie", "ok") if t.fin == "réussie" else self._badge("échec", "ko"))
            lignes += (f"<tr><td><a href='/tache/{t.id}'>{_e(t.titre)}</a></td><td>{_e(t.cible)}</td>"
                       f"<td>{t.debut:%H:%M}</td><td>{etat}</td></tr>")
        return self._page("Tâches", "<h1>Tâches</h1><table><tr><th>Tâche</th><th>Cible</th><th>Début</th>"
                                    f"<th>État</th></tr>{lignes}</table>", "taches")

    def _tache(self, tache: Tache) -> str:
        if tache.fin == "réussie":
            etat = "<p class='note ok'>Terminée avec succès.</p>"
        elif tache.fin:
            etat = f"<p class='alerte'>{_e(tache.fin)}</p>"
        else:
            etat = (f"<div class='entre'><p class='discret'>En cours depuis {tache.debut:%H:%M}... les lignes "
                    "arrivent toutes seules ; vous pouvez quitter cette page, la tâche continue.</p>"
                    f"<form method='post' action='/tache/{tache.id}/interrompre'><button class='danger petit'>"
                    "Interrompre</button></form></div><noscript><meta http-equiv='refresh' content='4'></noscript>")
        journal = _e("\n".join(tache.lignes))
        contenu = (f"<h1>{_e(tache.titre)}</h1>{etat}<pre class='commande'>{_e(tache.commande)}</pre><h2>Journal</h2>"
                   f"<pre class='journal' id='journal' data-source='/tache/{tache.id}/lignes' "
                   f"data-lignes='{len(tache.lignes)}'>{journal}</pre>"
                   f"<p><a class='bouton secondaire' href='{_e(tache.retour)}'>Retour</a></p>")
        return self._page(tache.titre, contenu, "taches", script=not tache.fin)

    def _journal(self, nom: str) -> str:
        chemin = self.app.params.journaux / Path(nom).name  # jamais de chemin hors du dossier des journaux
        if Path(nom).name != nom or chemin.suffix != ".log" or not chemin.is_file():
            raise ValueError("journal introuvable")
        texte = chemin.read_text(encoding="utf-8", errors="replace")
        return self._page(nom, f"<h1>Journal</h1><p class='discret'>{_e(nom)}</p><pre class='journal'>{_e(texte)}</pre>")

    # POST ----------------------------------------------------------------------------------------
    def do_POST(self) -> None:  # noqa: N802
        # Le formulaire est lu avant toute décision : sous Windows, fermer la connexion avec des données reçues
        # mais non lues la coupe brutalement (réinitialisation TCP), et le navigateur perd la réponse « refusé ».
        # Taille plafonnée : au-delà, la connexion n'est pas réutilisée.
        try:
            annoncee = max(0, int(self.headers.get("Content-Length", "0") or 0))
        except ValueError:  # longueur illisible : rien n'est lu, la connexion ne sera pas réutilisée
            annoncee = 4097
        corps = self.rfile.read(min(annoncee, 4096)) if annoncee <= 4096 else b""
        if annoncee > 4096:
            self.close_connection = True
        if not self._hote_valide() or not self._session_valide():
            return self._refuser()
        # Formulaire de cette page uniquement : Origin du site, ou à défaut Sec-Fetch-Site posé par le navigateur
        # lui-même (Edge et Chrome envoient « Origin: null » selon la politique de référent).
        origine = self.headers.get("Origin", "")
        site = self.headers.get("Sec-Fetch-Site", "")
        locales = (f"http://127.0.0.1:{self.app.port}", f"http://localhost:{self.app.port}")
        if origine not in locales and not (origine in ("", "null") and site == "same-origin"):
            return self._refuser("Origine du formulaire non autorisée.")
        m = [urllib.parse.unquote(x) for x in urllib.parse.urlsplit(self.path).path.strip("/").split("/") if x]
        champs = urllib.parse.parse_qs(corps.decode("utf-8", errors="replace"))
        champ = lambda nom: champs.get(nom, [""])[0]  # noqa: E731
        retour = "/"
        try:
            if m == ["quitter"]:
                return self._quitter()
            if m == ["coffre", "creer"]:
                if champ("maitre") != champ("confirmation"):
                    raise ValueError("les deux mots de passe sont différents")
                if len(champ("maitre")) < 12:
                    raise ValueError("12 caractères minimum pour le mot de passe maître")
                tache = self.app.lancer("Création du coffre", "coffre", ["coffre", "creer"], "/",
                                        champ("maitre"), verifier=False)
            elif m == ["depot", "enregistrer"]:
                retour = "/modeles"
                chemin = champ("chemin").strip().strip('"')
                if not chemin.lower().endswith(".iso") or not Path(chemin).is_file():
                    raise ValueError(f"fichier ISO introuvable : {chemin}")
                tache = self.app.lancer(f"Enregistrement de {Path(chemin).name}", "depot",
                                        ["depot", "enregistrer", chemin], "/modeles")
            elif len(m) == 4 and m[0] == "modele" and m[3] == "construire":
                hyperviseur, nom = m[1], m[2]
                retour = f"/modele/{hyperviseur}/{nom}"
                if hyperviseur not in catalogue.LOCAUX or not any(x["nom"] == nom for x in catalogue.modeles(self.app.params)):
                    raise ValueError("modèle ou hyperviseur inconnu")
                arguments = ["modele", "construire", nom] if hyperviseur == "vmware" else ["virtualbox", "modele", nom]
                tache = self.app.lancer(f"Construction du modèle {nom} ({LIBELLES[hyperviseur]})",
                                        f"modele-{hyperviseur}-{nom}", arguments, "/modeles", champ("maitre"))
            elif len(m) == 3 and m[0] == "infra" and m[2] == "deployer":
                retour = f"/infra/{_q(m[1])}"
                tache = self._deployer(m[1], champ("hyperviseur"), champ("maitre"))
            elif len(m) == 4 and m[0] == "lab":
                retour = f"/lab/{m[1]}/{_q(m[2])}"
                if m[3] == "secrets":
                    return self._envoyer(200, self._lab(m[1], m[2], self._secrets(m[1], m[2], champ("maitre"))))
                tache = self._action_lab(m[1], m[2], m[3], champ("maitre"), champ("confirmer"))
            elif len(m) == 3 and m[0] == "tache" and m[2] == "interrompre" and m[1] in self.app.taches:
                self.app.interrompre(self.app.taches[m[1]])
                return self._rediriger(f"/tache/{m[1]}")
            else:
                return self._erreur(404, "Page introuvable", "Action inconnue.")
        except Exception as exc:  # noqa: BLE001 - mot de passe faux, tâche déjà en cours, fichier absent
            return self._erreur(400, "Action impossible", str(exc) or exc.__class__.__name__, retour)
        finally:
            champs.clear()   # le mot de passe ne reste que dans la tâche lancée
        self._rediriger(f"/tache/{tache.id}")

    def _deployer(self, nom: str, hyperviseur: str, maitre: str) -> Tache:
        params = self.app.params
        infra = catalogue.trouver(params, nom)
        if hyperviseur not in catalogue.LOCAUX:
            raise ValueError("choisissez un hyperviseur")
        if not catalogue.hyperviseurs()[hyperviseur]["present"]:
            raise ValueError(f"{LIBELLES[hyperviseur]} n'est pas installé sur ce PC")
        ok, raisons = catalogue.compatibilite(params, infra, hyperviseur)
        if not ok:
            raise ValueError("; ".join(raisons))
        self.app.verifier_maitre(maitre)
        fichier = catalogue.copier_infra(params, infra)
        arguments = (["lab", "deployer", str(fichier)] if hyperviseur == "vmware"
                     else ["virtualbox", "deployer", str(fichier)])
        lab = infra.lab
        return self.app.lancer(f"Déploiement du lab {lab} ({LIBELLES[hyperviseur]})", f"lab-{lab}", arguments,
                               f"/lab/{hyperviseur}/{_q(lab)}", maitre, verifier=False)

    def _action_lab(self, hyperviseur: str, nom: str, action: str, maitre: str, confirmer: str) -> Tache:
        lab = self.app.lab(hyperviseur, nom)
        vmware = hyperviseur == "vmware"
        if action == "verifier":
            arguments = ["lab", "verifier", lab["fichier"]] if vmware else ["virtualbox", "controler", nom]
            titre, avec_maitre = "Vérification", True
        elif action in ("arreter", "demarrer"):
            arguments = ["lab" if vmware else "virtualbox", action, nom]
            titre, avec_maitre = ("Arrêt" if action == "arreter" else "Démarrage"), False
        elif action == "detruire":
            if confirmer != nom:
                raise ValueError("confirmation incorrecte : tapez exactement le nom du lab")
            arguments = ["lab" if vmware else "virtualbox", "detruire", nom, "--oui"]
            titre, avec_maitre = "Destruction", True
        else:
            raise ValueError(f"action inconnue : {action}")
        if vmware and action == "verifier" and not lab["fichier"]:
            raise ValueError("fichier de topologie du lab introuvable")
        retour = "/" if action == "detruire" else f"/lab/{hyperviseur}/{_q(nom)}"
        return self.app.lancer(f"{titre} du lab {nom} ({LIBELLES[hyperviseur]})", f"lab-{nom}", arguments, retour,
                               maitre if avec_maitre else None)

    def _secrets(self, hyperviseur: str, nom: str, maitre: str) -> dict:
        from forgewright import fiche as fiches_vm
        from forgewright.coffre import Coffre
        from forgewright.journal import obtenir_journal

        lab = self.app.lab(hyperviseur, nom)
        _, plan = self.app.plan(lab["fichier"], hyperviseur)
        self.app.verifier_maitre(maitre)
        coffre = Coffre(self.app.params.coffre)
        presentes = coffre.ouvrir(maitre)
        cles = {a.cle for f in fiches_vm.fiches(plan) for a in f.acces if a.cle and a.cle in presentes}
        valeurs = {cle: coffre.lire(maitre, cle) for cle in cles}
        obtenir_journal(self.app.params).info("Interface web : mots de passe du lab %s affichés", nom)
        return valeurs

    def _quitter(self) -> None:
        if self.app.en_cours():
            return self._erreur(400, "Fermeture impossible", "Une tâche est en cours : attendez sa fin ou "
                                                             "interrompez-la avant de quitter.", "/taches")
        self._envoyer(200, "<!DOCTYPE html><html lang='fr'><meta charset='utf-8'><title>ForgeWright fermé</title>"
                           "<link rel='stylesheet' href='/static/style.css'><main><h1>ForgeWright est fermé</h1>"
                           "<p class='intro'>Vous pouvez fermer cet onglet. Pour revenir : raccourci ForgeWright, "
                           "ou commande « forgewright web ».</p></main>")
        threading.Thread(target=self.app.serveur.shutdown, daemon=True).start()
