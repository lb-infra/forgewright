"""Interface locale de ForgeWright : serveur, sécurité, tâches et actions. Les pages sont dans vues.py.

Parcours : accueil, puis une seule page « Créer mon lab » (création en haut, « Mes VMs » en bas). Les actions
longues lancent la commande ForgeWright correspondante dans un processus séparé ; app.js suit leur avancement
et recharge les morceaux de page concernés, sans changer de page.

Sécurité :
- écoute sur 127.0.0.1 seulement : rien n'est joignable depuis le réseau ;
- jeton aléatoire dans l'adresse ouverte au lancement, échangé contre un cookie HttpOnly, SameSite=Strict ;
- en-tête Host contrôlé (protection contre le DNS rebinding), Origin contrôlé sur chaque envoi de formulaire ;
- politique de sécurité du contenu stricte : styles, scripts et polices servis par l'interface elle-même ;
- mot de passe maître demandé une fois à l'ouverture, vérifié, puis gardé en mémoire de ce seul processus jusqu'à
  sa fermeture (ou « Verrouiller ») ; transmis aux commandes par un tube (entrée standard) : jamais en argument,
  en variable d'environnement, dans un fichier ou un journal ;
- aucune page ni action (sauf les fichiers de style) n'est servie tant que ForgeWright est verrouillé ;
- les mots de passe d'un lab ne s'affichent qu'à la demande, sur une page non mise en cache.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import signal
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
from datetime import datetime
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from forgewright import __version__, adoption, assistant, catalogue, creation, fenetre, partage, projets, reglages
from forgewright.config import Parametres

COOKIE = "forgewright_session"
RESSOURCES = Path(__file__).parent / "ressources" / "web"
TYPES = {".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".woff2": "font/woff2",
         ".png": "image/png", ".svg": "image/svg+xml", ".txt": "text/plain; charset=utf-8"}
CSP = ("default-src 'none'; style-src 'self'; font-src 'self'; img-src 'self'; script-src 'self'; "
       "connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
LIBELLES = catalogue.HYPERVISEURS
ETAPE = re.compile(r"\[étape (\d+)/(\d+)\]\s*(.*)")
POURCENT = re.compile(r"(\d{1,3}) % \((\d+) / (\d+) Mo\)")
INACTIVITE = 300   # secondes sans page ouverte (ni tâche) avant l'arrêt automatique de l'interface


def _q(texte: str) -> str:
    return urllib.parse.quote(texte, safe="")


def _python() -> str:
    """Interpréteur des commandes lancées : python.exe plutôt que pythonw.exe (raccourci sans console)."""
    executable = Path(sys.executable)
    if executable.name.lower() == "pythonw.exe" and (executable.parent / "python.exe").exists():
        return str(executable.parent / "python.exe")
    return sys.executable


class Tache:
    """Commande ForgeWright lancée depuis la page, suivie ligne par ligne, avec son avancement."""

    def __init__(self, titre: str, cible: str, arguments: list[str], retour: str, action: str = "", lab: str = "",
                 hyperviseur: str = "", concerne: tuple[str, ...] = ()):
        self.id = secrets.token_hex(6)
        self.titre, self.cible, self.arguments, self.retour = titre, cible, arguments, retour
        self.action, self.lab, self.hyperviseur = action, lab, hyperviseur
        self.concerne = concerne   # action sur plusieurs infras ou VM : cibles occupées en plus de la sienne
        self.vue = False   # erreur refermée par l'utilisateur
        self.lignes: list[str] = []
        self.fin: str = ""   # vide tant qu'elle tourne, sinon « réussie » ou le message d'échec
        self.debut = datetime.now()
        self.processus: subprocess.Popen | None = None
        self.etape, self.etapes, self.libelle, self.pourcentage = 0, 0, "", None

    @property
    def commande(self) -> str:
        return "forgewright " + " ".join(f'"{a}"' if " " in a else a for a in self.arguments)

    def afficher(self, ligne: str) -> None:
        self.lignes.append(f"{datetime.now():%H:%M:%S} {ligne}")
        trouve = ETAPE.search(ligne)
        if trouve:
            self.etape, self.etapes, self.libelle = int(trouve[1]), int(trouve[2]), trouve[3]
            self.pourcentage = None
            return
        trouve = POURCENT.search(ligne)
        if trouve:
            self.pourcentage = int(trouve[1])
            self.libelle = f"téléchargement : {trouve[2]} Mo sur {trouve[3]}"
        elif ligne.strip() and not self.etapes:
            self.libelle = ligne.strip()[:120]

    def avancement(self) -> int | None:
        """Pourcentage affiché par la barre, ou None (barre animée, durée inconnue)."""
        if self.fin:
            return 100
        if self.pourcentage is not None:
            return self.pourcentage
        if self.etapes:
            return int((self.etape - 1) / self.etapes * 100) + 2
        return None

    def erreur(self) -> str:
        """Dernière ligne utile de la commande : la raison de l'échec, en clair."""
        for ligne in reversed(self.lignes):
            texte = re.sub(r"^\d\d:\d\d:\d\d ", "", ligne).strip(" │╭╰─╮╯\t")
            if texte and not texte.startswith(("Terminée en", "Aborted")):
                return re.sub(r"^(ÉCHEC|Échec) : ", "", texte)[:600]
        return self.fin or "raison inconnue"

    def resume(self) -> dict:
        return {"id": self.id, "titre": self.titre, "fin": self.fin, "libelle": self.libelle,
                "etape": self.etape, "etapes": self.etapes, "avancement": self.avancement(),
                "depuis": self.debut.strftime("%H:%M")}


class Interface:
    def __init__(self, params: Parametres, port: int = 0):
        self.params = params
        self.jeton = secrets.token_urlsafe(24)
        self.session = secrets.token_urlsafe(24)
        self.taches: dict[str, Tache] = {}
        self.verrous: dict[str, threading.Lock] = {}
        self.derniere_visite = time.monotonic()
        self._maitre: str | None = None   # mot de passe maître, en mémoire seulement
        self.fermeture = ""   # tâche d'extinction des VM à la fin de laquelle ForgeWright se ferme
        interface = self

        class Gestionnaire(_Gestionnaire):
            app = interface

        self.serveur = ThreadingHTTPServer(("127.0.0.1", port), Gestionnaire)
        self.port = self.serveur.server_address[1]

    @property
    def adresse(self) -> str:
        return f"http://127.0.0.1:{self.port}/?jeton={self.jeton}"

    def surveiller_inactivite(self, delai: int = INACTIVITE) -> None:
        """Arrête l'interface quand plus aucune page n'est ouverte et qu'aucune tâche ne tourne."""
        def boucle() -> None:
            while True:
                time.sleep(30)
                if not self.en_cours() and time.monotonic() - self.derniere_visite > delai:
                    self.serveur.shutdown()
                    return
        threading.Thread(target=boucle, daemon=True).start()

    # Déverrouillage ----------------------------------------------------------------------------
    @property
    def deverrouille(self) -> bool:
        return self._maitre is not None

    def coffre_existe(self) -> bool:
        from forgewright.coffre import Coffre
        return Coffre(self.params.coffre).existe()

    def deverrouiller(self, maitre: str) -> None:
        from forgewright.coffre import Coffre
        Coffre(self.params.coffre).ouvrir(maitre)   # mot de passe faux : ErreurCoffre
        self._maitre = maitre

    def creer_coffre(self, maitre: str, confirmation: str) -> None:
        from forgewright.coffre import Coffre
        from forgewright.journal import obtenir_journal
        if maitre != confirmation:
            raise ValueError("les deux mots de passe sont différents")
        Coffre(self.params.coffre).creer(maitre)
        obtenir_journal(self.params).info("Interface web : coffre créé")
        self._maitre = maitre

    def verrouiller(self) -> None:
        self._maitre = None

    # Version -----------------------------------------------------------------------------------
    def nouvelle_version(self) -> str:
        """Version installée sur le disque si elle n'est plus celle de cette instance (mise à jour faite pendant
        qu'elle tournait), sinon une chaîne vide."""
        installee = fenetre.version_installee()
        return installee if installee and installee != __version__ else ""

    # Données -----------------------------------------------------------------------------------
    def labs(self) -> list[dict]:
        return catalogue.labs(self.params)

    def lab(self, hyperviseur: str, nom: str) -> dict:
        for lab in self.labs():
            if lab["hyperviseur"] == hyperviseur and lab["nom"] == nom:
                return lab
        raise ValueError(f"lab inconnu : {nom}")

    def deploiement(self, nom: str) -> dict | None:
        """Lab déployé qui porte ce nom (infrastructure de l'assistant), ou None."""
        return next((l for l in self.labs() if l["nom"] == nom), None)

    def plan(self, fichier: str | Path, hyperviseur: str | None = None):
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

    def derniere(self, cible: str) -> Tache | None:
        """Dernière tâche lancée sur cette cible (VM, infra, modèle), finie ou non."""
        return next((t for t in reversed(list(self.taches.values())) if t.cible == cible), None)

    def secrets(self, hyperviseur: str, nom: str) -> dict:
        """Mots de passe des machines d'un lab, lus dans le coffre déverrouillé."""
        from forgewright import fiche as fiches_vm
        from forgewright.coffre import Coffre

        lab = self.lab(hyperviseur, nom)
        _, plan = self.plan(lab["fichier"], hyperviseur)
        presentes = Coffre(self.params.coffre).ouvrir(self._maitre or "")
        return {a.cle: presentes[a.cle] for f in fiches_vm.fiches(plan) for a in f.acces if a.cle and a.cle in presentes}

    # Tâches ------------------------------------------------------------------------------------
    def occupe(self, cible: str) -> bool:
        """Une infra et ses VM ne changent pas en même temps, ni pendant une action sur tout leur projet."""
        def se_genent(a: str, b: str) -> bool:
            for x, y in ((a, b), (b, a)):
                if x == y or (x.startswith("lab-") and y.startswith(f"vm-{x[4:]}-")):
                    return True
            return False
        return any(se_genent(cible, prise) for t in self.en_cours() for prise in (t.cible, *t.concerne))

    def lancer(self, titre: str, cible: str, arguments: list[str], retour: str, avec_maitre: bool = False,
               action: str = "", lab: str = "", hyperviseur: str = "", apres=None, concerne: tuple[str, ...] = ()) -> Tache:
        """apres() : appelée si la commande réussit, juste avant d'annoncer la fin. concerne : autres cibles que l'action
        occupe (toutes les infras d'un projet). Lance « forgewright <arguments> » ; le mot de passe maître, si la commande en a besoin, passe par un tube."""
        if any(self.occupe(c) for c in (cible, *concerne)):
            raise ValueError("une action est déjà en cours dessus : attends qu'elle se termine")
        verrou = self.verrous.setdefault(cible, threading.Lock())
        if not verrou.acquire(blocking=False):
            raise ValueError("une action est déjà en cours dessus : attends qu'elle se termine")
        try:
            tache = Tache(titre, cible, arguments, retour, action, lab, hyperviseur, concerne)
            from forgewright.cli import ENTREE_MAITRE
            environnement = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1", NO_COLOR="1",
                                 COLUMNS="160", FORGEWRIGHT_RACINE=str(self.params.racine))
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
            tache.processus.stdin.write(((self._maitre or "") if avec_maitre else "") + "\n")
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
                    fin = "réussie" if code == 0 else f"échec (code {code})"
                    if code == 0 and apres:
                        apres()
                except Exception as exc:  # noqa: BLE001 - toute erreur est montrée dans la page
                    fin = f"échec : {exc}"
                duree = (datetime.now() - tache.debut).total_seconds() / 60
                sortie.write(f"{datetime.now():%H:%M:%S} Terminée en {duree:.0f} min : {fin}\n")
            verrou.release()   # avant d'annoncer la fin : l'action suivante peut partir aussitôt
            tache.fin = fin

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


def _une_ligne(valeur: str) -> str:
    """En-tête HTTP sur une seule ligne : un saut de ligne venu d'une adresse ou d'un nom ajouterait un faux en-tête."""
    return valeur.replace("\r", "").replace("\n", "")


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
            self.send_header(cle, _une_ligne(valeur))
        self.end_headers()
        self.wfile.write(donnees)

    def _rediriger(self, cible: str, entetes: dict | None = None) -> None:
        self.send_response(303)
        self.send_header("Location", _une_ligne(cible))
        for cle, valeur in (entetes or {}).items():
            self.send_header(cle, _une_ligne(valeur))
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _vues(self):
        from forgewright.vues import Vues
        return Vues(self.app)

    def _erreur(self, code: int, titre: str, message: str, retour: str = "/") -> None:
        self._envoyer(code, self._vues().erreur(titre, message, retour))

    def _refuser(self, message: str = "Accès refusé : ouvrez ForgeWright par son raccourci ou par « forgewright web ».") -> None:
        self._envoyer(403, "<!DOCTYPE html><html lang='fr'><meta charset='utf-8'><title>Accès refusé</title>"
                           f"<p>{message.replace('<', '&lt;')}</p>")

    # GET -----------------------------------------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802
        if not self._hote_valide():
            return self._refuser("Hôte non autorisé.")
        url = urllib.parse.urlsplit(self.path)
        requete = urllib.parse.parse_qs(url.query)
        if url.path == "/sante":   # « l'interface tourne-t-elle ? » (second lancement du raccourci)
            return self._envoyer(200, f"forgewright {__version__}", type_contenu="text/plain; charset=utf-8")
        jeton = requete.get("jeton", [""])[0]
        if url.path == "/" and jeton:
            if not secrets.compare_digest(jeton, self.app.jeton):
                return self._refuser()
            return self._rediriger("/", {"Set-Cookie": f"{COOKIE}={self.app.session}; HttpOnly; SameSite=Strict; Path=/"})
        if not self._session_valide():
            return self._refuser()
        self.app.derniere_visite = time.monotonic()
        m = [urllib.parse.unquote(x) for x in url.path.strip("/").split("/") if x]
        q = lambda cle: requete.get(cle, [""])[0]  # noqa: E731
        vues = self._vues()
        try:
            if m and m[0] == "static":
                return self._statique(m[1:])
            if not self.app.deverrouille:
                if m and m[0] in ("fragment", "activite", "tache"):   # appelés par app.js : la page se recharge
                    return self._json(423, {"erreur": "ForgeWright est verrouillé"})
                return self._envoyer(200, vues.deverrouiller(self._local(self.path)))
            if not m:   # comme un hyperviseur : droit sur ses VM ; la présentation au tout premier lancement seulement
                if self.app.labs() or adoption.adoptees(self.app.params):
                    return self._rediriger("/creer#mes-vms")
                return self._envoyer(200, vues.accueil())
            if m == ["quitter", "etat"]:
                return self._json(200, {"allumees": vues.allumees()})
            if m == ["quitter"]:
                return self._fin_extinction()
            if m == ["infos"]:
                return self._envoyer(200, vues.accueil())
            if m == ["activite"]:
                taches = list(self.app.taches.values())
                return self._json(200, {"taches": [t.resume() for t in taches if not t.fin][::-1],
                                        "en_cours": len(self.app.en_cours()), "finies": sum(1 for t in taches if t.fin)})
            if m == ["creer"]:
                return self._envoyer(200, vues.creer(q("exemple"), q("infra"), q("onglet"), q("projet")))
            if m == ["guide"]:
                return self._envoyer(200, vues.guide())
            if m == ["fragment", "mes-vms"]:
                return self._envoyer(200, vues.mes_vms())
            if m == ["fragment", "autres"]:
                return self._envoyer(200, vues.autres())
            if m == ["fragment", "suivi"]:
                return self._envoyer(200, vues.suivi())
            if m == ["fragment", "pare-feu"]:
                projet = q("projet")
                return self._envoyer(200, vues.pare_feu(projet if projet in ("sans", "nouveau") or projets.existe(self.app.params, projet) else "sans",
                                                        q("hyperviseur") if q("hyperviseur") in catalogue.LOCAUX else ""))
            if m == ["fragment", "listes"]:   # projets et zones à jour, sans perdre ce qui est tapé dans le formulaire
                return self._json(200, {"projets": vues.options_projets(q("projet")), "reseaux": vues.options_reseaux()})
            if len(m) == 3 and m[:2] == ["fragment", "projet"]:
                return self._envoyer(200, vues.gerer(m[2]))
            if len(m) == 6 and m[:2] == ["fragment", "vm"] and m[5] in ("connexion", "plus") and m[2] in catalogue.LOCAUX:
                return self._envoyer(200, (vues.connexion if m[5] == "connexion" else vues.plus)(m[2], m[3], m[4]))
            if len(m) == 3 and m[0] == "projet" and m[2] in ("schema", "schema.svg"):
                projet = self._projet(m[1])
                if m[2] == "schema":
                    return self._envoyer(200, vues.schema(projet))
                fichier = f"schema-{projets.slug(projets.nom(self.app.params, projet))}.svg"
                return self._envoyer(200, vues.schema_svg(projet), {"Content-Disposition": f'attachment; filename="{fichier}"'}
                                     if q("telecharger") else None, type_contenu="image/svg+xml")
            if len(m) in (3, 4) and m[0] == "projet" and m[2] == "entrainement":
                from forgewright.vues_entrainement import PageEntrainement
                page = PageEntrainement(vues, self._projet(m[1]))
                if len(m) == 3:
                    return self._envoyer(200, page.rendre(q("vue"), q("cause") == "1"))
                if m[3] == "rapport":
                    nom, texte = page.rapport(q("cause") == "1")
                    return self._envoyer(200, texte, {"Content-Disposition": f'attachment; filename="{nom}"'}, type_contenu="text/markdown; charset=utf-8")
            if len(m) == 3 and m[0] == "projet" and m[2] == "partage":
                projet = self._projet(m[1])
                return self._envoyer(200, partage.exporter(self.app.params, projet),
                                     {"Content-Disposition": f'attachment; filename="{partage.nom_fichier(self.app.params, projet)}"'},
                                     type_contenu="application/yaml; charset=utf-8")
            if m in (["gestion"], ["taches"]):   # anciennes adresses
                return self._rediriger("/creer#mes-vms")
            if m[0] == "infra" and len(m) == 2:
                return self._rediriger(f"/creer?infra={_q(m[1])}")
            if m[0] == "infra" and len(m) == 3 and m[2] == "documentation":
                return self._documentation(m[1])
            if m[0] == "lab" and len(m) == 3:
                return self._envoyer(200, vues.lab(m[1], m[2]))
            if m == ["modeles"]:
                return self._envoyer(200, vues.modeles())
            if m[0] == "tache" and len(m) >= 2 and m[1] in self.app.taches:
                tache = self.app.taches[m[1]]
                if len(m) == 3 and m[2] == "lignes":
                    depuis = int(q("depuis") or 0)
                    return self._json(200, {"lignes": tache.lignes[depuis:], "fin": bool(tache.fin), "resume": tache.resume()})
                return self._envoyer(200, vues.tache(tache))
            if m[0] == "journal" and len(m) == 2:
                return self._envoyer(200, vues.journal(m[1]))
        except (ValueError, KeyError) as exc:
            return self._erreur(400, "Erreur", str(exc))
        self._erreur(404, "Page introuvable", "Cette page n'existe pas.")

    def _projet(self, identifiant: str) -> str:
        """Identifiant d'un projet pris dans une adresse ; « sans » : les VM qui ne sont dans aucun projet."""
        if identifiant != "sans" and not projets.existe(self.app.params, identifiant):
            raise ValueError("projet inconnu : recharge la page")
        return projets.SANS if identifiant == "sans" else identifiant

    def _json(self, code: int, donnees: dict) -> None:
        self._envoyer(code, json.dumps(donnees, ensure_ascii=False), type_contenu="application/json; charset=utf-8")

    @staticmethod
    def _local(chemin: str) -> str:
        """Adresse de retour : une page de cette interface, jamais un autre site."""
        return chemin if re.fullmatch(r"/(?![/\\])[^\r\n]*", chemin) else "/"

    def _statique(self, morceaux: list[str]) -> None:
        chemin = RESSOURCES.joinpath(*morceaux) if morceaux else RESSOURCES
        if (not morceaux or any(not re.fullmatch(r"[A-Za-z0-9._-]+", x) or x.startswith(".") for x in morceaux)
                or chemin.suffix not in TYPES or not chemin.is_file()):
            return self._erreur(404, "Page introuvable", "Fichier inconnu.")
        self._envoyer(200, chemin.read_bytes(), type_contenu=TYPES[chemin.suffix])

    def _documentation(self, nom: str) -> None:
        """Fiches des machines en Markdown, sans aucun mot de passe : documentation du lab à garder."""
        from forgewright import fiche

        _, plan = self.app.plan(assistant.chemin(self.app.params, nom) if assistant.existe(self.app.params, nom)
                                else catalogue.trouver(self.app.params, nom).fichier)
        texte = fiche.markdown(plan, fiche.fiches(plan))
        self._envoyer(200, texte, {"Content-Disposition": f'attachment; filename="{nom}-fiches.md"'},
                      type_contenu="text/markdown; charset=utf-8")

    # POST ----------------------------------------------------------------------------------------
    def do_POST(self) -> None:  # noqa: N802
        # Le formulaire est lu avant toute décision : sous Windows, fermer la connexion avec des données reçues
        # mais non lues la coupe brutalement (réinitialisation TCP), et le navigateur perd la réponse « refusé ».
        # Taille plafonnée : au-delà, la connexion n'est pas réutilisée.
        try:
            annoncee = max(0, int(self.headers.get("Content-Length", "0") or 0))
        except ValueError:  # longueur illisible : rien n'est lu, la connexion ne sera pas réutilisée
            annoncee = 65537
        corps = self.rfile.read(min(annoncee, 65536)) if annoncee <= 65536 else b""
        if annoncee > 65536:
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
        self.app.derniere_visite = time.monotonic()
        m = [urllib.parse.unquote(x) for x in urllib.parse.urlsplit(self.path).path.strip("/").split("/") if x]
        champs = urllib.parse.parse_qs(corps.decode("utf-8", errors="replace"), keep_blank_values=True)
        champ = lambda nom: champs.get(nom, [""])[0].strip()  # noqa: E731
        # app.js demande une réponse JSON et reste sur la page ; un envoi classique revient à la page d'origine.
        self._script = self.headers.get("X-ForgeWright", "") == "1"
        try:
            if m == ["quitter"]:
                return self._quitter(eteindre=champ("eteindre") == "1")
            if m == ["deverrouiller"] or m == ["coffre", "creer"]:
                return self._ouvrir(m, champs, champ)
            if not self.app.deverrouille:
                return self._json(423, {"erreur": "ForgeWright est verrouillé"}) if self._script else self._rediriger("/")
            if m == ["verrouiller"]:
                self.app.verrouiller()
                return self._rediriger("/")
            if m == ["relancer"]:
                return self._quitter(relance=True)
            if m == ["reglages"]:
                reglages.ecrire(self.app.params, vm_visibles=champ("vm_visibles") == "1")
                return self._rediriger(self._local(champ("retour") or "/"))
            if m == ["creer", "apercu"]:
                return self._apercu(champs)
            if m == ["creer"]:
                return self._creer(champs, champ)
            if m == ["partage", "lire"]:
                nom, sources = partage.lire(champs.get("contenu", [""])[0])
                return self._json(200, {"html": self._vues().projet_partage(nom, sources, champs["contenu"][0])})
            if m == ["partage", "ouvrir"]:
                return self._reutiliser(champ("nom"), partage.lire(champs.get("contenu", [""])[0])[1], champ("suite"), ici=False)
            if len(m) == 3 and m[0] == "projet" and m[2] == "dupliquer":
                return self._reutiliser(champ("nom"), partage.descriptions(self.app.params, self._projet(m[1]))[0], "creer", ici=True)
            if len(m) == 4 and m[0] == "lab" and m[3] == "secrets":
                return self._envoyer(200, self._vues().lab(m[1], m[2], self._secrets(m[1], m[2])))
            if len(m) == 4 and m[0] == "lab" and m[3] == "secret":
                return self._json(200, {"valeur": self._secrets(m[1], m[2]).get(champ("cle"), "")})
            resultat = self._action(m, champs, champ)
        except Exception as exc:  # noqa: BLE001 - action refusée : la raison est montrée là où l'on a cliqué
            message = str(exc) or exc.__class__.__name__
            if self._script:
                return self._json(400, {"erreur": message})
            return self._erreur(400, "Action impossible", message, "/creer")
        finally:
            champs.clear()
        if resultat is None:
            return self._json(404, {"erreur": "action inconnue"}) if self._script else \
                self._erreur(404, "Page introuvable", "Action inconnue.")
        if self._script:
            return self._json(200, {"tache": resultat.id} if isinstance(resultat, Tache) else {"ok": True})
        self._rediriger(resultat.retour if isinstance(resultat, Tache) else resultat)

    def _action(self, m: list[str], champs: dict, champ) -> Tache | str | None:
        """Tâche lancée, ou page à afficher quand l'action est immédiate ; None si elle n'existe pas."""
        app, params = self.app, self.app.params
        if m == ["depot", "enregistrer"]:
            chemin = champ("chemin").strip('"')
            if not chemin.lower().endswith(".iso") or not Path(chemin).is_file():
                raise ValueError(f"fichier ISO introuvable : {chemin}")
            return app.lancer(f"Ajout de {Path(chemin).name}", "depot", ["depot", "enregistrer", chemin], "/modeles")
        if len(m) == 4 and m[0] == "modele" and m[3] == "construire":
            hyperviseur, nom = m[1], m[2]
            if hyperviseur not in catalogue.LOCAUX or not any(x["nom"] == nom for x in catalogue.modeles(params)):
                raise ValueError("modèle ou hyperviseur inconnu")
            arguments = ["modele", "construire", nom] if hyperviseur == "vmware" else ["virtualbox", "modele", nom]
            return app.lancer(f"Préparation du modèle {creation.NOMS_MODELES[nom]}", f"modele-{hyperviseur}-{nom}", arguments,
                              "/modeles", avec_maitre=True, action="modele", hyperviseur=hyperviseur)
        if len(m) == 3 and m[0] == "infra" and m[2] == "reprendre":
            return self._deployer(m[1])
        if len(m) == 3 and m[0] == "infra" and m[2] == "supprimer":
            if app.deploiement(m[1]):
                raise ValueError("cette infra a des VM : supprime-la depuis Mes VMs")
            if champ("confirmer") != m[1]:
                raise ValueError("confirmation incorrecte : tape exactement le nom de l'infra")
            assistant.chemin(params, m[1]).unlink()
            projets.oublier(params, projets.cle_lab(m[1]))
            return "/creer#mes-vms"
        if m == ["ranger"]:
            projets.deplacer(params, champ("cle"), self._projet(champ("projet")))
            return "/creer#mes-vms"
        if m == ["projet", "creer"]:
            projets.noter_volet(params, projets.creer(params, champ("nom")), True)
            return "/creer#mes-vms"
        if len(m) == 4 and m[0] == "projet" and m[2] == "entrainement":
            return self._entrainement(self._projet(m[1]), m[3], champ)
        if len(m) == 3 and m[0] == "projet":
            return self._action_projet(self._projet(m[1]), m[2], champ)
        if m == ["fin-de-seance"]:
            return self._sur_plusieurs("Fin de séance", "fin-de-seance", ["fin-de-seance"], "arreter",
                                       {"labs": app.labs(), "adoptees": adoption.adoptees(params)})
        if len(m) == 2 and m[0] == "adopter" and m[1] in catalogue.LOCAUX:
            nouvelles = adoption.adopter(params, m[1], champs.get("ref", []))
            if any(not v["groupe"] for v in nouvelles):
                projets.noter_volet(params, projets.SANS, True)   # c'est là qu'elles arrivent
            return "/creer#mes-vms"
        if len(m) == 6 and m[0] == "lab" and m[3] == "vm":
            return self._action_vm(m[1], m[2], m[4], m[5], champ("confirmer"))
        if len(m) == 4 and m[0] == "lab":
            return self._action_lab(m[1], m[2], m[3], champ("confirmer"))
        if len(m) == 3 and m[0] == "tache" and m[1] in app.taches:
            tache = app.taches[m[1]]
            if m[2] == "interrompre":
                app.interrompre(tache)
                return f"/tache/{tache.id}"
            if m[2] == "vu":
                tache.vue = True
                return tache.retour
        return None

    # Déverrouillage ------------------------------------------------------------------------------
    def _ouvrir(self, m: list[str], champs: dict, champ) -> None:
        from forgewright.coffre import ErreurCoffre

        retour = self._local(champ("retour") or "/")
        brut = lambda nom: champs.get(nom, [""])[0]  # noqa: E731 - un mot de passe peut finir par une espace
        try:
            if m == ["coffre", "creer"]:
                self.app.creer_coffre(brut("maitre"), brut("confirmation"))
            else:
                self.app.deverrouiller(brut("maitre"))
        except (ValueError, ErreurCoffre) as exc:
            return self._envoyer(400, self._vues().deverrouiller(retour, str(exc)))
        self._rediriger(retour)

    # Création --------------------------------------------------------------------------------------
    def _apercu(self, champs: dict) -> None:
        """Valeurs par défaut de chaque champ et résumé, recalculés à chaque changement du formulaire."""
        vues = self._vues()
        try:
            compo = creation.composer(self.app.params, champs)
        except ValueError as exc:
            return self._json(200, {"lignes": {}, "resume": vues.resume(None, str(exc))})
        site = compo.donnees.get("site", {})
        self._json(200, {"lignes": {l.cle: l.pris for l in compo.lignes}, "projet": compo.projet_nom, "site": site.get("id"),
                         "domaine": site.get("domaine", ""), "netbios": site.get("netbios", ""), "resume": vues.resume(compo)})

    def _creer(self, champs: dict, champ) -> None:
        params = self.app.params
        compo = creation.composer(params, champs)
        installation = champ("onglet") == "parefeu"
        if compo.erreurs:
            raise ValueError("à corriger d'abord : " + " ; ".join(compo.erreurs))
        if compo.manquants:
            raise ValueError("modèle(s) à préparer d'abord : " + ", ".join(creation.NOMS_MODELES[m] for m in compo.manquants))
        if self.app.occupe(f"lab-{compo.lab}"):
            raise ValueError("une action est déjà en cours sur cette infra : attends qu'elle se termine")
        creation.verifier_hyperviseur(compo)
        fichier = assistant.chemin(params, compo.lab)
        avant = fichier.read_text(encoding="utf-8") if fichier.is_file() else None
        creation.enregistrer(params, compo, champ("exemple"))
        nouveau_projet = compo.projet is None
        try:
            if nouveau_projet:
                compo.projet = projets.creer(params, compo.projet_nom)
            projets.ranger(params, projets.cle_lab(compo.lab), compo.projet, derniere=True)
            seule = next((l.pris["nom"] for l in compo.lignes if l.cle == "v"), "")
            titre = f"Pare-feu du projet {compo.projet_nom}" if installation else f"Création de {seule}" if seule else ""
            tache = self._deployer(compo.lab, titre)
        except Exception:   # rien n'a démarré : la description et le rangement d'avant sont remis en place
            fichier.write_text(avant, encoding="utf-8") if avant is not None else fichier.unlink(missing_ok=True)
            if avant is None:
                projets.oublier(params, projets.cle_lab(compo.lab))
            if nouveau_projet and compo.projet:
                projets.supprimer(params, compo.projet)
            raise
        self._json(200, {"tache": tache.id, "projet": compo.projet or "sans"}) if self._script else self._rediriger("/creer")

    def _reutiliser(self, nom: str, sources: list[dict], suite: str, ici: bool) -> None:
        """Projet dupliqué, ou ouvert depuis un fichier : enregistré, puis créé si ses modèles sont prêts."""
        params = self.app.params
        nom = projets.valider_nom(params, nom)
        compos = partage.preparer(params, nom, sources, ici)
        creer = suite == "creer" and not any(c.manquants for c in compos)
        if creer:
            for compo in compos:
                creation.verifier_hyperviseur(compo)
        projet = partage.enregistrer(params, nom, compos)
        reponse = {"projet": projet}
        if creer:
            try:
                reponse["tache"] = self._a_la_suite([c.lab for c in compos], nom).id
            except Exception:   # rien n'a démarré
                partage.annuler(params, projet, compos)
                raise
        elif suite == "modifier":
            reponse["aller"] = f"/creer?infra={_q(compos[0].lab)}"
        self._json(200, reponse)

    def _a_la_suite(self, labs: list[str], projet: str) -> Tache:
        """Crée ces infras l'une après l'autre : chacune part quand la précédente a réussi."""
        def suivante() -> None:
            try:
                self._a_la_suite(labs[1:], projet)
            except Exception:  # noqa: BLE001 - la VM finie n'y est pour rien : la suivante attend dans Mes VMs, à terminer
                pass
        return self._deployer(labs[0], f"Création de {projet}", suivante if labs[1:] else None)

    def _deployer(self, nom: str, titre: str = "", apres=None) -> Tache:
        """Crée une infra décrite, reprend sa création, ou applique ses modifications si elle est déjà en place."""
        params = self.app.params
        donnees = assistant.lire(params, nom)
        hyperviseur = donnees.get("hyperviseur") or "vmware"
        if hyperviseur not in catalogue.LOCAUX:
            raise ValueError("Proxmox VE : création en ligne de commande (forgewright proxmox deployer)")
        if not catalogue.hyperviseurs()[hyperviseur]["present"]:
            raise ValueError(f"{LIBELLES[hyperviseur]} n'est pas installé sur ce PC")
        deploye = self.app.deploiement(nom)
        action = "appliquer" if deploye and deploye["complet"] else "deployer"
        if deploye:
            self._sans_exercice(nom, hyperviseur)
        arguments = ["lab" if hyperviseur == "vmware" else "virtualbox", action, str(assistant.chemin(params, nom)), "--depart"]
        if action == "appliquer":
            arguments.append("--oui")
        range_dans = projets.nom(params, projets.place(params, projets.cle_lab(nom)))
        titre = titre or f"{'Modification' if action == 'appliquer' else 'Création'} de {nom if range_dans == 'Sans projet' else range_dans}"
        return self.app.lancer(titre, f"lab-{nom}", arguments, "/creer#mes-vms", avec_maitre=True, action=action, lab=nom,
                               hyperviseur=hyperviseur, apres=apres)

    # Entraînement ------------------------------------------------------------------------------------
    def _sans_exercice(self, lab: str, hyperviseur: str = "") -> None:
        """Un exercice repose sur son instantané : rien ne change dans l'infra avant qu'il soit terminé."""
        from forgewright import entrainement as ent
        if ent.lire_session(self.app.params, lab, hyperviseur):
            raise ValueError("un entraînement est en cours sur ce projet : termine-le d'abord")

    def _entrainement(self, projet: str, action: str, champ) -> Tache:
        from forgewright import entrainement as ent

        params = self.app.params
        lab = projets.infra(params, projet)
        if lab is None or not lab["complet"]:
            raise ValueError("l'entraînement demande un projet avec un pare-feu, complètement créé")
        nom, titre = lab["nom"], projets.nom(params, projet)
        if action == "commencer":
            self._sans_exercice(nom, lab["hyperviseur"])
            arguments = ["entrainement", "demarrer", lab["fichier"], "--hyperviseur", lab["hyperviseur"]]
            sujet, genre = champ("sujet"), champ("type")
            if sujet:
                arguments += ["--sujet", ent.sujet_par_id(sujet).id]
            elif genre:
                if genre not in ent.TYPES:
                    raise ValueError("type de sujet inconnu")
                arguments += ["--type", genre]
            arguments += ["--examen"] if champ("examen") == "1" else []
            quoi, libelle = "entrainer", "Préparation de l'entraînement"
        elif action in ("verifier", "terminer", "garder"):
            if not ent.lire_session(params, nom, lab["hyperviseur"]):
                raise ValueError("aucun entraînement en cours sur ce projet")
            arguments = ["entrainement", "recette", nom, "--discret"] if action == "verifier" else ["entrainement", "terminer", nom]
            arguments += ["--garder"] if action == "garder" else []
            quoi, libelle = ("verifier-travail", "Vérification de ton travail") if action == "verifier" else ("finir-entrainement", "Fin de l'entraînement")
        else:
            raise ValueError(f"action inconnue : {action}")
        return self.app.lancer(f"{libelle} : {titre}", f"lab-{nom}", arguments, f"/projet/{_q(projet)}/entrainement",
                               avec_maitre=action in ("commencer", "verifier"), action=quoi, lab=nom, hyperviseur=lab["hyperviseur"])

    # Projets ---------------------------------------------------------------------------------------
    def _action_projet(self, projet: str, action: str, champ) -> Tache | str:
        params, nom = self.app.params, projets.nom(self.app.params, projet)
        if action == "volet":
            projets.noter_volet(params, projet, champ("ouvert") == "1")
            return "/creer#mes-vms"
        if action in ("arreter", "demarrer"):
            titre = f"{'Arrêt' if action == 'arreter' else 'Démarrage'} de {nom}"
        elif not projet:
            raise ValueError("« Sans projet » n'est pas un projet : range d'abord ces VM")
        elif action == "renommer":
            projets.renommer(params, projet, champ("nom"))
            return "/creer#mes-vms"
        elif action == "supprimer":
            if champ("confirmer") != projet:
                raise ValueError("suppression non confirmée")
            projets.supprimer(params, projet)
            return "/creer#mes-vms"
        elif action == "poser-depart":
            titre = f"Point de départ de {nom}"
        elif action == "revenir":
            if champ("confirmer") != projet:
                raise ValueError("retour au départ non confirmé")
            titre = f"Retour au départ de {nom}"
        else:
            raise ValueError(f"action inconnue : {action}")
        if action in ("poser-depart", "revenir"):
            for l in projets.contenu(params, projet)["labs"]:
                self._sans_exercice(l["nom"], l["hyperviseur"])
        arguments = ["projet", action, projet or "sans-projet"] + (["--oui"] if action == "revenir" else [])
        return self._sur_plusieurs(titre, f"projet-{projet or 'sans'}", arguments, action, projets.contenu(params, projet))

    def _sur_plusieurs(self, titre: str, cible: str, arguments: list[str], action: str, dedans: dict) -> Tache:
        concerne = tuple([f"lab-{l['nom']}" for l in dedans["labs"]]
                         + [f"vm-@{v['hyperviseur']}-{v['ref']}" for v in dedans["adoptees"]])
        if not concerne:
            raise ValueError("aucune VM ici")
        return self.app.lancer(titre, cible, arguments, "/creer#mes-vms", action=action, concerne=concerne)

    # Labs et VM ------------------------------------------------------------------------------------
    def _action_lab(self, hyperviseur: str, nom: str, action: str, confirmer: str) -> Tache:
        lab = self.app.lab(hyperviseur, nom)
        vmware = hyperviseur == "vmware"
        if action == "verifier":
            if not lab["fichier"]:
                raise ValueError("description de l'infra introuvable")
            arguments = ["lab", "verifier", lab["fichier"]] if vmware else ["virtualbox", "controler", nom]
        elif action in ("arreter", "demarrer"):
            arguments = ["lab" if vmware else "virtualbox", action, nom]
        elif action == "detruire":
            if confirmer != nom:
                raise ValueError("confirmation incorrecte : tape exactement le nom de l'infra")
            arguments = ["lab" if vmware else "virtualbox", "detruire", nom, "--oui"]
        else:
            raise ValueError(f"action inconnue : {action}")
        titre = {"verifier": "Contrôle", "arreter": "Arrêt", "demarrer": "Démarrage", "detruire": "Suppression"}[action]
        range_dans = projets.nom(self.app.params, projets.place(self.app.params, projets.cle_lab(nom)))
        affiche = nom if range_dans == "Sans projet" else range_dans if lab["pare_feu"] else nom
        return self.app.lancer(f"{titre} de {affiche}", f"lab-{nom}", arguments, "/creer#mes-vms",
                               avec_maitre=action in ("verifier", "detruire"), action=action, lab=nom, hyperviseur=hyperviseur,
                               apres=(lambda: self._oublier(self.app, nom)) if action == "detruire" else None)

    @staticmethod
    def _oublier(app: Interface, nom: str) -> None:
        """Infra supprimée : sa description part avec elle (sinon elle resterait dans la liste, « pas encore créée »)."""
        if not app.deploiement(nom) and assistant.existe(app.params, nom):
            assistant.chemin(app.params, nom).unlink()
        if not app.deploiement(nom):
            projets.oublier(app.params, projets.cle_lab(nom))

    def _action_vm(self, hyperviseur: str, nom: str, machine: str, action: str, confirmer: str) -> Tache | str:
        from forgewright.actions_vm import ACTIONS

        params = self.app.params
        adoptee = nom.startswith("@")
        if adoptee:
            vm = next((v for v in adoption.adoptees(params, hyperviseur) if v["ref"] == machine), None)
            if nom != f"@{hyperviseur}" or vm is None:
                raise ValueError("cette VM n'est pas gérée avec ForgeWright")
            affiche = vm["nom"]
            if action == "relacher":
                if self.app.occupe(f"vm-{nom}-{machine}"):
                    raise ValueError("une action est en cours sur cette VM : attends qu'elle se termine")
                adoption.relacher(params, hyperviseur, [machine])
                projets.oublier(params, projets.cle_adoptee(hyperviseur, machine))
                return "/creer#mes-vms"
        else:
            self.app.lab(hyperviseur, nom)
            affiche = machine
        if action not in ACTIONS:
            raise ValueError(f"action inconnue : {action}")
        arguments = ["machine", action, nom, machine]
        if action == "supprimer" and not adoptee:
            self._sans_exercice(nom, hyperviseur)
        if action == "supprimer":
            if confirmer != machine:
                raise ValueError("suppression non confirmée")
            arguments.append("--oui")
        libelle = {"demarrer": "Démarrage", "arreter": "Arrêt", "console": "Écran", "instantane": "Instantané",
                   "supprimer": "Suppression", "reparer": "Réparation", "ouvrir": "Ouverture depuis ce PC",
                   "fermer": "Fermeture de l'accès"}[action]
        if action in ("ouvrir", "fermer") and adoptee:
            raise ValueError("cette VM n'est pas derrière un pare-feu de ForgeWright")
        return self.app.lancer(f"{libelle} : {affiche}" if action in ("ouvrir", "fermer") else f"{libelle} de {affiche}",
                               f"vm-{nom}-{machine}", arguments, "/creer#mes-vms", avec_maitre=action == "ouvrir", action=action,
                               lab="" if adoptee else nom, hyperviseur=hyperviseur,
                               concerne=(f"lab-{nom}",) if action in ("ouvrir", "fermer") else (),   # le pare-feu peut redémarrer
                               apres=(lambda: projets.oublier(params, projets.cle_adoptee(hyperviseur, machine)))
                               if adoptee and action == "supprimer" else
                               (lambda: self._montrer(params, nom, machine)) if action == "ouvrir" else None)

    @staticmethod
    def _montrer(params, lab: str, machine: str) -> None:
        """Site prêt : il s'ouvre dans le navigateur. Une page ne peut pas ouvrir d'onglet une minute après le clic, ForgeWright si."""
        from forgewright import passage
        from forgewright import virtualbox_lab as vl

        adresse = passage.adresse(vl.lire_etat(params, lab), machine)
        try:
            if adresse:
                webbrowser.open(adresse)
        except (OSError, webbrowser.Error):
            pass   # l'adresse reste affichée dans « Connexion »

    def _secrets(self, hyperviseur: str, nom: str) -> dict:
        from forgewright.journal import obtenir_journal

        valeurs = self.app.secrets(hyperviseur, nom)
        obtenir_journal(self.app.params).info("Interface web : mots de passe du lab %s affichés", nom)
        return valeurs

    def _fin_extinction(self) -> None:
        """Page qui suit l'extinction des VM ; une fois toutes éteintes, ForgeWright se ferme."""
        tache = self.app.taches.get(self.app.fermeture)
        if tache is None:
            return self._rediriger("/")
        if tache.fin != "réussie":
            return self._envoyer(200, self._vues().extinction(tache))
        self.app.fermeture = ""
        self._quitter()

    def _quitter(self, relance: bool = False, eteindre: bool = False) -> None:
        if self.app.en_cours():
            message = "Une tâche est en cours : attends sa fin (ou interromps-la) avant de fermer ForgeWright."
            return self._json(409, {"erreur": message}) if self._script else \
                self._erreur(409, "Fermeture impossible", message, "/creer#mes-vms")
        if eteindre and self.app.deverrouille:
            dedans = {"labs": self.app.labs(), "adoptees": adoption.adoptees(self.app.params)}
            self.app.fermeture = self._sur_plusieurs("Extinction des VM", "fin-de-seance", ["fin-de-seance"], "arreter", dedans).id
            return self._rediriger("/quitter")
        self.app.verrouiller()
        self._envoyer(200, self._vues().fermee(relance))

        depuis_une_page = bool(self.headers.get("Sec-Fetch-Mode"))   # et non la mise à jour, qui n'a pas de fenêtre

        def fermer() -> None:
            # Le serveur attend un peu : la dernière page charge encore ses styles, puis sa fenêtre se ferme.
            if depuis_une_page and not fenetre.fermer_fenetre("ForgeWright fermé - ForgeWright"):
                time.sleep(3)
            self.app.serveur.shutdown()
            if relance:
                fenetre.relancer(_python())
        threading.Thread(target=fermer).start()
