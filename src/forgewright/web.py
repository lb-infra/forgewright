"""Interface web minimale de ForgeWright (bibliothèque standard uniquement).

Sécurité :
- écoute sur 127.0.0.1 seulement : rien n'est joignable depuis le réseau ;
- jeton aléatoire dans l'adresse ouverte au lancement, échangé contre un cookie HttpOnly, SameSite=Strict ;
- en-tête Host contrôlé (protection contre le DNS rebinding), Origin contrôlé sur chaque envoi de formulaire ;
- mot de passe maître tapé dans la page, gardé en mémoire le temps de la tâche, jamais écrit ni journalisé ;
- aucune valeur du coffre n'est affichée : la fiche est celle de « forgewright lab fiche » sans --secrets.
"""

from __future__ import annotations

import html
import secrets
import threading
import urllib.parse
from datetime import datetime
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from forgewright.config import Parametres
from forgewright import horloge

COOKIE = "forgewright_session"
STYLE = """
body{font:15px/1.5 system-ui,sans-serif;margin:0;color:#1d1d1f;background:#f6f6f4}
header{background:#22303c;color:#fff;padding:12px 24px}header a{color:#fff;text-decoration:none;font-weight:600}
main{max-width:1100px;margin:0 auto;padding:16px 24px}h1{font-size:22px}h2{font-size:17px;margin-top:28px}
table{border-collapse:collapse;width:100%;background:#fff}th,td{border:1px solid #ddd;padding:6px 10px;text-align:left}
th{background:#eceae4}.ok{color:#1b7a3a;font-weight:600}.ko{color:#b3261e;font-weight:600}.gris{color:#666}
pre{background:#fff;border:1px solid #ddd;padding:12px;overflow:auto;white-space:pre-wrap}
form{display:inline-block;margin:0 12px 12px 0;padding:12px;background:#fff;border:1px solid #ddd}
input,button{font:inherit;padding:4px 8px}button{cursor:pointer}
"""


class Tache:
    """Commande longue lancée depuis la page (déploiement, vérification), suivie ligne par ligne."""

    def __init__(self, titre: str, lab: str):
        self.id = secrets.token_hex(6)
        self.titre, self.lab = titre, lab
        self.lignes: list[str] = []
        self.fin: str = ""   # vide tant qu'elle tourne, sinon « réussie » ou le message d'erreur
        self.debut = datetime.now()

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
        from forgewright import lab

        liste = []
        if self.params.labs.exists():
            for dossier in sorted(self.params.labs.iterdir()):
                if (dossier / "etat.json").exists():
                    etat = lab.lire_etat(self.params, dossier.name)
                    liste.append({"nom": dossier.name, "profil": etat.get("profil", ""),
                                  "machines": len(etat.get("machines", {})), "fichier": etat.get("fichier", ""),
                                  "instantanes": len(etat.get("instantanes", {}))})
        return liste

    def plan(self, nom: str):
        from forgewright import lab, modeles
        from forgewright import plan as plans
        from forgewright.topologie import charger

        fichier = Path(lab.lire_etat(self.params, nom).get("fichier", ""))
        if not fichier.is_file():
            raise ValueError(f"fichier de topologie introuvable ({fichier})")
        topo, erreurs = charger(fichier)
        if erreurs:
            raise ValueError("; ".join(erreurs))
        construits = {m.nom for m in modeles.CATALOGUE.values() if modeles.disponible(self.params, m)}
        return topo, plans.planifier(topo, construits), fichier

    def journaux(self, nom: str) -> list[Path]:
        if not self.params.journaux.exists():
            return []
        fichiers = [f for f in self.params.journaux.glob(f"*-{nom}-*.log")]
        return sorted(fichiers, key=lambda f: f.stat().st_mtime, reverse=True)[:8]

    def lancer(self, action: str, nom: str, maitre: str) -> Tache:
        from forgewright import lab
        from forgewright.coffre import Coffre
        from forgewright.journal import obtenir_journal

        verrou = self.verrous.setdefault(nom, threading.Lock())
        if not verrou.acquire(blocking=False):
            raise ValueError(f"une tâche tourne déjà sur le lab {nom}")
        try:
            Coffre(self.params.coffre).lire(maitre, lab.secret_admin(nom))  # mot de passe maître vérifié d'abord
            topo, plan, fichier = self.plan(nom)
        except Exception:
            verrou.release()
            raise
        tache = Tache({"verifier": "Vérification", "deployer": "Déploiement"}[action], nom)
        self.taches[tache.id] = tache
        journal = obtenir_journal(self.params)
        chemin = self.params.journaux / f"{'verification' if action == 'verifier' else 'deploiement'}-{nom}-" \
                                        f"{datetime.now():%Y%m%d-%H%M}.log"

        def afficher(ligne: str) -> None:
            tache.afficher(ligne)
            with chemin.open("a", encoding="utf-8") as sortie:
                sortie.write(f"{datetime.now():%H:%M:%S} {ligne}\n")

        def executer() -> None:
            debut = horloge.secondes()
            try:
                if action == "verifier":
                    resultats = lab.verifier(self.params, plan, maitre, afficher=afficher)
                    ecarts = [r for r in resultats if r["attendu"] != r["obtenu"]]
                    tache.fin = "réussie" if not ecarts else f"{len(ecarts)} écart(s)"
                else:
                    lab.deployer(self.params, journal, plan, fichier, maitre, examen=topo.mode == "examen",
                                 afficher=afficher)
                    tache.fin = "réussie"
                afficher(f"Terminé en {(horloge.secondes() - debut) / 60:.0f} min ({tache.fin}).")
                journal.info("Interface web : %s du lab %s : %s", tache.titre.lower(), nom, tache.fin)
            except Exception as exc:  # noqa: BLE001 - toute erreur est montrée dans la page
                tache.fin = f"échec : {exc}"
                afficher(f"ÉCHEC : {exc}")
                journal.error("Interface web : %s du lab %s en échec : %s", tache.titre.lower(), nom, exc)
            finally:
                verrou.release()

        threading.Thread(target=executer, daemon=True).start()
        return tache


def _e(texte) -> str:
    return html.escape(str(texte), quote=True)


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

    def _envoyer(self, code: int, corps: str, entetes: dict | None = None) -> None:
        donnees = corps.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(donnees)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'")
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

    def _page(self, titre: str, contenu: str, rafraichir: int = 0) -> str:
        meta = f"<meta http-equiv='refresh' content='{rafraichir}'>" if rafraichir else ""
        return (f"<!DOCTYPE html><html lang='fr'><head><meta charset='utf-8'>{meta}<title>{_e(titre)} - ForgeWright"
                f"</title><style>{STYLE}</style></head><body><header><a href='/'>ForgeWright</a></header>"
                f"<main><h1>{_e(titre)}</h1>{contenu}</main></body></html>")

    def _refuser(self, message: str = "Accès refusé : ouvrez l'adresse affichée par « forgewright web ».") -> None:
        self._envoyer(403, self._page("Accès refusé", f"<p>{_e(message)}</p>"))

    # GET -----------------------------------------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802
        if not self._hote_valide():
            return self._refuser("Hôte non autorisé.")
        url = urllib.parse.urlsplit(self.path)
        jeton = urllib.parse.parse_qs(url.query).get("jeton", [""])[0]
        if url.path == "/" and jeton:
            if not secrets.compare_digest(jeton, self.app.jeton):
                return self._refuser()
            return self._rediriger("/", {"Set-Cookie": f"{COOKIE}={self.app.session}; HttpOnly; SameSite=Strict; Path=/"})
        if not self._session_valide():
            return self._refuser()
        morceaux = [urllib.parse.unquote(m) for m in url.path.strip("/").split("/") if m]
        try:
            if not morceaux:
                return self._envoyer(200, self._accueil())
            if morceaux[0] == "lab" and len(morceaux) == 2:
                return self._envoyer(200, self._lab(morceaux[1]))
            if morceaux[0] == "journal" and len(morceaux) == 2:
                return self._envoyer(200, self._journal(morceaux[1]))
            if morceaux[0] == "tache" and len(morceaux) == 2 and morceaux[1] in self.app.taches:
                return self._envoyer(200, self._tache(self.app.taches[morceaux[1]]))
        except ValueError as exc:
            return self._envoyer(400, self._page("Erreur", f"<p class='ko'>{_e(exc)}</p>"))
        self._envoyer(404, self._page("Page introuvable", "<p><a href='/'>Retour à la liste des labs</a></p>"))

    def _accueil(self) -> str:
        labs = self.app.labs()
        if not labs:
            return self._page("Labs", "<p>Aucun lab déployé. Lancez <code>forgewright lab deployer &lt;fichier&gt;</code>.</p>")
        lignes = "".join(
            f"<tr><td><a href='/lab/{_e(urllib.parse.quote(l['nom']))}'>{_e(l['nom'])}</a></td><td>{_e(l['profil'])}</td>"
            f"<td>{l['machines']}</td><td>{l['instantanes']}</td><td class='gris'>{_e(l['fichier'])}</td></tr>" for l in labs)
        return self._page("Labs", "<table><tr><th>Lab</th><th>Profil</th><th>Machines</th><th>Instantanés</th>"
                                  f"<th>Fichier de topologie</th></tr>{lignes}</table>")

    def _lab(self, nom: str) -> str:
        from forgewright import fiche, lab

        if nom not in {l["nom"] for l in self.app.labs()}:
            raise ValueError(f"lab inconnu : {nom}")
        try:
            etat = lab.etat_lab(self.app.params, nom)
        except Exception as exc:  # noqa: BLE001 - VMware absent ou qui ne répond pas : la page reste lisible
            etat = []
            avertissement = f"<p class='ko'>État des machines indisponible : {_e(exc)}</p>"
        else:
            avertissement = ""
        lignes = ""
        for m in etat:
            if not m["existe"]:
                texte, classe = "absente", "ko"
            elif m["allumee"]:
                texte, classe = ("allumée" if m["pret"] else "allumée, premier démarrage en cours"), "ok"
            else:
                texte, classe = "éteinte ou suspendue", "gris"
            lignes += (f"<tr><td>{_e(m['nom'])}</td><td>{_e(m['modele'])}</td><td>{_e(m['adresse'])}</td>"
                       f"<td>{_e(m['vue'] or '-')}</td><td class='{classe}'>{texte}</td></tr>")
        actions = "".join(
            f"<form method='post' action='/lab/{_e(urllib.parse.quote(nom))}/{action}'><strong>{libelle}</strong><br>"
            f"<input type='password' name='maitre' placeholder='Mot de passe maître' required autocomplete='off'> "
            f"<button>Lancer</button></form>"
            for action, libelle in (("verifier", "Vérifier le lab"), ("deployer", "Déployer ou rallumer")))
        contenu = (f"<h2>Machines</h2><table><tr><th>Machine</th><th>Modèle</th><th>Adresse prévue</th>"
                   f"<th>Adresse vue</th><th>État</th></tr>{lignes}</table>{avertissement}<h2>Actions</h2>{actions}")
        try:
            _, plan, _ = self.app.plan(nom)
            texte = "\n".join(ligne for f in fiche.fiches(plan) for ligne in fiche.texte(f))
            contenu += f"<h2>Fiche du lab (sans mot de passe)</h2><pre>{_e(texte)}</pre>"
        except Exception as exc:  # noqa: BLE001 - la fiche est un plus : son absence n'empêche pas la page
            contenu += f"<h2>Fiche du lab</h2><p class='gris'>Indisponible : {_e(exc)}</p>"
        journaux = self.app.journaux(nom)
        if journaux:
            contenu += "<h2>Derniers journaux</h2><ul>" + "".join(
                f"<li><a href='/journal/{_e(urllib.parse.quote(j.name))}'>{_e(j.name)}</a></li>" for j in journaux) + "</ul>"
        return self._page(f"Lab {nom}", contenu)

    def _journal(self, nom: str) -> str:
        chemin = self.app.params.journaux / Path(nom).name  # jamais de chemin hors du dossier des journaux
        if Path(nom).name != nom or chemin.suffix != ".log" or not chemin.is_file():
            raise ValueError("journal introuvable")
        return self._page(nom, f"<pre>{_e(chemin.read_text(encoding='utf-8', errors='replace'))}</pre>")

    def _tache(self, tache: Tache) -> str:
        etat = (f"<p class='{'ok' if tache.fin == 'réussie' else 'ko'}'>Terminée : {_e(tache.fin)}</p>" if tache.fin
                else "<p class='gris'>En cours... la page se met à jour toute seule.</p>")
        retour = f"<p><a href='/lab/{_e(urllib.parse.quote(tache.lab))}'>Retour au lab {_e(tache.lab)}</a></p>"
        return self._page(f"{tache.titre} du lab {tache.lab}",
                          etat + f"<pre>{_e(chr(10).join(tache.lignes) or '...')}</pre>" + retour,
                          rafraichir=0 if tache.fin else 3)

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
        morceaux = [urllib.parse.unquote(m) for m in urllib.parse.urlsplit(self.path).path.strip("/").split("/")]
        if len(morceaux) != 3 or morceaux[0] != "lab" or morceaux[2] not in ("verifier", "deployer"):
            return self._envoyer(404, self._page("Page introuvable", ""))
        champs = urllib.parse.parse_qs(corps.decode("utf-8", errors="replace"))
        maitre = champs.get("maitre", [""])[0]
        try:
            if morceaux[1] not in {l["nom"] for l in self.app.labs()}:
                raise ValueError(f"lab inconnu : {morceaux[1]}")
            tache = self.app.lancer(morceaux[2], morceaux[1], maitre)
        except Exception as exc:  # noqa: BLE001 - mot de passe faux, tâche déjà en cours, fichier absent
            message = str(exc) or exc.__class__.__name__
            return self._envoyer(400, self._page("Action impossible", f"<p class='ko'>{_e(message)}</p>"
                                                 f"<p><a href='/lab/{_e(urllib.parse.quote(morceaux[1]))}'>Retour</a></p>"))
        finally:
            maitre = ""  # noqa: F841 - le mot de passe ne reste que dans la tâche en cours
        self._rediriger(f"/tache/{tache.id}")
