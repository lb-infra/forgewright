"""Interface locale de ForgeWright : serveur, sécurité, tâches et actions. Les pages sont dans vues.py.

Parcours proposé à l'étudiant : choisir l'hyperviseur, vérifier les ressources du PC, nommer l'infrastructure
et son domaine, dessiner les zones du pare-feu, ajouter les machines (valeurs pré-remplies), déployer, puis
gérer l'infrastructure (état des VM, démarrage, arrêt, modifications, suppression).

Les actions longues lancent la commande ForgeWright correspondante dans un processus séparé, affichée sur la
page (« commande équivalente ») ; leur avancement s'affiche en permanence dans le panneau d'activité.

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
from datetime import datetime
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from forgewright import assistant, catalogue, reglages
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

    def __init__(self, titre: str, cible: str, arguments: list[str], retour: str):
        self.id = secrets.token_hex(6)
        self.titre, self.cible, self.arguments, self.retour = titre, cible, arguments, retour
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
            return self._envoyer(200, b"forgewright", type_contenu="text/plain; charset=utf-8")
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
            if not m:
                return self._envoyer(200, vues.accueil())
            if m[0] == "static":
                return self._statique(m[1:])
            if m == ["activite"]:
                corps = json.dumps({"taches": [t.resume() for t in list(self.app.taches.values())[-6:]][::-1],
                                    "en_cours": len(self.app.en_cours())}, ensure_ascii=False)
                return self._envoyer(200, corps, type_contenu="application/json; charset=utf-8")
            if m == ["creer"]:
                return self._envoyer(200, vues.creer(q("exemple")))
            if m == ["exemples"]:
                return self._envoyer(200, vues.exemples())
            if m[0] == "exemple" and len(m) == 2:
                return self._envoyer(200, vues.exemple(m[1]))
            if m[0] == "infra" and len(m) == 2:
                return self._envoyer(200, vues.assistant(m[1], q("etape"), q("profil"), q("machine")))
            if m[0] == "infra" and len(m) == 3 and m[2] == "documentation":
                return self._documentation(m[1])
            if m == ["gestion"]:
                return self._envoyer(200, vues.gestion())
            if m[0] == "lab" and len(m) == 3:
                return self._envoyer(200, vues.lab(m[1], m[2]))
            if m == ["modeles"]:
                return self._envoyer(200, vues.modeles())
            if m[0] == "modele" and len(m) == 3:
                return self._envoyer(200, vues.modele(m[1], m[2]))
            if m == ["taches"]:
                return self._envoyer(200, vues.taches())
            if m[0] == "tache" and len(m) >= 2 and m[1] in self.app.taches:
                tache = self.app.taches[m[1]]
                if len(m) == 3 and m[2] == "lignes":
                    depuis = int(q("depuis") or 0)
                    corps = json.dumps({"lignes": tache.lignes[depuis:], "fin": bool(tache.fin),
                                        "resume": tache.resume()}, ensure_ascii=False)
                    return self._envoyer(200, corps, type_contenu="application/json; charset=utf-8")
                return self._envoyer(200, vues.tache(tache))
            if m[0] == "journal" and len(m) == 2:
                return self._envoyer(200, vues.journal(m[1]))
        except (ValueError, KeyError) as exc:
            return self._erreur(400, "Erreur", str(exc))
        self._erreur(404, "Page introuvable", "Cette page n'existe pas.")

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
            annoncee = 16385
        corps = self.rfile.read(min(annoncee, 16384)) if annoncee <= 16384 else b""
        if annoncee > 16384:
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
        retour = "/"
        try:
            if m == ["quitter"]:
                return self._quitter()
            if m == ["reglages"]:
                reglages.ecrire(self.app.params, vm_visibles=champ("vm_visibles") == "1")
                return self._rediriger(champ("retour") or "/")
            if m == ["creer"]:
                retour = "/creer"
                return self._rediriger(self._creer(champ))
            if m and m[0] == "infra" and len(m) >= 3:
                retour = f"/infra/{_q(m[1])}"
                resultat = self._assistant(m[1], m[2:], champs, champ)
                if isinstance(resultat, Tache):
                    return self._rediriger(f"/tache/{resultat.id}")
                return self._rediriger(resultat)
            if m == ["coffre", "creer"]:
                if champ("maitre") != champ("confirmation"):
                    raise ValueError("les deux mots de passe sont différents")
                if len(champ("maitre")) < 12:
                    raise ValueError("12 caractères minimum pour le mot de passe maître")
                tache = self.app.lancer("Création du coffre", "coffre", ["coffre", "creer"], "/",
                                        champ("maitre"), verifier=False)
            elif m == ["depot", "enregistrer"]:
                retour = "/modeles"
                chemin = champ("chemin").strip('"')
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
            elif len(m) >= 4 and m[0] == "lab":
                retour = f"/lab/{m[1]}/{_q(m[2])}"
                if m[3] == "secrets":
                    return self._envoyer(200, self._vues().lab(m[1], m[2], self._secrets(m[1], m[2], champ("maitre"))))
                if m[3] == "vm" and len(m) == 6:
                    tache = self._action_vm(m[1], m[2], m[4], m[5])
                else:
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

    # Assistant -----------------------------------------------------------------------------------
    def _creer(self, champ) -> str:
        params = self.app.params
        nom = champ("nom").lower()
        hyperviseur = champ("hyperviseur")
        if hyperviseur not in LIBELLES:
            raise ValueError("choisissez un hyperviseur")
        if champ("exemple"):
            assistant.depuis_exemple(params, champ("exemple"), nom, hyperviseur)
        else:
            assistant.nouvelle(params, nom, hyperviseur, champ("description"))
        return f"/infra/{_q(nom)}?etape=ressources"

    def _assistant(self, nom: str, action: list[str], champs: dict, champ) -> str | Tache:
        params = self.app.params
        donnees = assistant.lire(params, nom)
        texte = assistant.description(params, nom)
        base = f"/infra/{_q(nom)}"
        if action == ["hyperviseur"]:
            if champ("hyperviseur") not in LIBELLES:
                raise ValueError("choisissez un hyperviseur")
            donnees["hyperviseur"] = champ("hyperviseur")
            assistant.ecrire(params, donnees, texte)
            return f"{base}?etape=ressources"
        if action == ["identite"]:
            assistant.regler_identite(donnees, champ("domaine"), champ("netbios"), int(champ("site") or 1),
                                      champ("profil") or "16go", champ("mode") or "examen")
            assistant.ecrire(params, donnees, champ("description"))
            return f"{base}?etape=recapitulatif"
        if len(action) == 2 and action[0] == "zones" and action[1] in assistant.PRESETS:
            assistant.appliquer_preset(donnees, action[1])
            assistant.ecrire(params, donnees, texte)
            return f"{base}?etape=zones"
        if action == ["zone", "ajouter"]:
            assistant.ajouter_zone(donnees, champ("zone"), int(champ("vlan") or 0), champ("dhcp") == "1")
            assistant.ecrire(params, donnees, texte)
            return f"{base}?etape=zones"
        if len(action) == 3 and action[0] == "zone" and action[2] in ("retirer", "dhcp"):
            if action[2] == "retirer":
                assistant.retirer_zone(donnees, action[1])
            else:
                assistant.regler_dhcp(donnees, action[1], champ("actif") == "1")
            assistant.ecrire(params, donnees, texte)
            return f"{base}?etape=zones"
        if action == ["machine", "enregistrer"]:
            machine = assistant.machine_depuis_formulaire(champs, donnees)
            if "ad-foret" in machine.get("roles", []) and champ("domaine_ad"):
                site = donnees.get("site", {})
                assistant.regler_identite(donnees, champ("domaine_ad"), champ("netbios"), site.get("id", 1),
                                          donnees.get("profil", "16go"), donnees.get("mode", "examen"))
            assistant.enregistrer_machine(donnees, machine, champ("ancien") or None)
            assistant.ecrire(params, donnees, texte)
            return f"{base}?etape=machines"
        if len(action) == 3 and action[0] == "machine" and action[2] == "retirer":
            assistant.retirer_machine(donnees, action[1])
            assistant.ecrire(params, donnees, texte)
            return f"{base}?etape=machines"
        if action == ["supprimer"]:
            if self.app.deploiement(nom):
                raise ValueError("cette infrastructure est déployée : détruisez d'abord le lab (page Mes infras)")
            if champ("confirmer") != nom:
                raise ValueError("confirmation incorrecte : tapez exactement le nom de l'infrastructure")
            assistant.chemin(params, nom).unlink()
            return "/gestion"
        if action in (["deployer"], ["appliquer"]):
            return self._deployer(nom, donnees, action[0], champ("maitre"))
        raise ValueError("action inconnue")

    def _deployer(self, nom: str, donnees: dict, action: str, maitre: str) -> Tache:
        params = self.app.params
        hyperviseur = donnees.get("hyperviseur") or "vmware"
        if hyperviseur not in catalogue.LOCAUX:
            raise ValueError("Proxmox VE : déploiement en ligne de commande (forgewright proxmox deployer)")
        if not catalogue.hyperviseurs()[hyperviseur]["present"]:
            raise ValueError(f"{LIBELLES[hyperviseur]} n'est pas installé sur ce PC")
        verdict = assistant.bilan(params, nom)
        if verdict.erreurs:
            raise ValueError("à corriger d'abord : " + " ; ".join(verdict.erreurs))
        fichier = str(assistant.chemin(params, nom))
        self.app.verifier_maitre(maitre)
        if action == "appliquer":
            arguments = ["lab" if hyperviseur == "vmware" else "virtualbox", "appliquer", fichier, "--oui"]
            titre = f"Modification du lab {nom} ({LIBELLES[hyperviseur]})"
        else:
            arguments = (["lab", "deployer", fichier] if hyperviseur == "vmware"
                         else ["virtualbox", "deployer", fichier])
            titre = f"Déploiement du lab {nom} ({LIBELLES[hyperviseur]})"
        return self.app.lancer(titre, f"lab-{nom}", arguments, f"/lab/{hyperviseur}/{_q(nom)}", maitre,
                               verifier=False)

    # Labs déployés -------------------------------------------------------------------------------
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
        elif action == "instantane" and vmware:
            arguments, titre, avec_maitre = ["lab", "instantane", nom], "Instantané", False
        else:
            raise ValueError(f"action inconnue : {action}")
        if vmware and action == "verifier" and not lab["fichier"]:
            raise ValueError("fichier de topologie du lab introuvable")
        retour = "/gestion" if action == "detruire" else f"/lab/{hyperviseur}/{_q(nom)}"
        return self.app.lancer(f"{titre} du lab {nom} ({LIBELLES[hyperviseur]})", f"lab-{nom}", arguments, retour,
                               maitre if avec_maitre else None)

    def _action_vm(self, hyperviseur: str, nom: str, machine: str, action: str) -> Tache:
        self.app.lab(hyperviseur, nom)
        if action not in ("demarrer", "arreter", "console"):
            raise ValueError(f"action inconnue : {action}")
        libelle = {"demarrer": "Démarrage", "arreter": "Arrêt", "console": "Ouverture"}[action]
        return self.app.lancer(f"{libelle} de {machine} ({nom})", f"vm-{nom}-{machine}",
                               ["machine", action, nom, machine], f"/lab/{hyperviseur}/{_q(nom)}")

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
        self._envoyer(200, self._vues().fermee())
        threading.Thread(target=self.app.serveur.shutdown, daemon=True).start()
