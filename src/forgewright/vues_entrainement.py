"""Pages « S'entraîner » d'un projet : choisir un sujet, le sujet en cours, le résultat.

Une seule adresse, /projet/<projet>/entrainement : la page montrée dépend de la session (entrainement.py).
"""

from __future__ import annotations

import time
from datetime import datetime

from forgewright import entrainement as ent
from forgewright import projets, texte_md
from forgewright.vues import badge, barre, e, q, url_projet

ACTIONS = {"entrainer": "Préparation de l'entraînement", "verifier-travail": "Vérification de ton travail",
           "finir-entrainement": "Fin de l'entraînement"}
CONSIGNES = {"evolution": "Ajouter quelque chose.", "modification": "Changer ce qui existe.", "depannage": "Trouver la panne et la réparer."}
COURT = ("Préparation", "Entretien", "Réalisation", "Recette et explications")


def _duree(minutes: float) -> str:
    n = max(0, int(minutes))
    return f"{n} min" if n < 60 else f"{n // 60} h {n % 60:02d}"


def resume_session(params, lab: str, hyperviseur: str) -> str:
    """Libellé du lien dans « Mes VMs » : « S'entraîner », ou où en est l'exercice."""
    session = ent.lire_session(params, lab, hyperviseur)
    if not session:
        return "S'entraîner"
    if session.get("preparation"):
        return "Entraînement à reprendre"
    ecoule = (time.time() - session["debut"]) / 60
    if session.get("examen"):
        reste = ent.PHASES[-1][2] - ecoule
        return f"Entraînement : {_duree(reste)} restantes" if reste > 0 else "Entraînement : temps écoulé"
    return "Entraînement en cours"


class PageEntrainement:
    def __init__(self, vues, projet: str):
        self.vues, self.app, self.params, self.projet = vues, vues.app, vues.params, projet
        self.nom, self.base = projets.nom(self.params, projet), f"{url_projet(projet)}/entrainement"
        self.lab = projets.infra(self.params, projet)

    def _page(self, titre: str, contenu: str, etape: str) -> str:
        fil = f"<div class='fil'><a href='/creer#mes-vms'>Mes VMs</a> / {e(self.nom)} / {e(etape)}</div>"
        return self.vues.page(titre, contenu, "vms", fil)

    def rendre(self, vue: str = "", cause: bool = False) -> str:
        if self.lab is None or not self.lab["complet"]:
            raise ValueError("l'entraînement demande un projet avec un pare-feu, complètement créé")
        nom, hyperviseur = self.lab["nom"], self.lab["hyperviseur"]
        _, self.plan = self.app.plan(self.lab["fichier"], hyperviseur)
        tache = self.app.derniere(f"lab-{nom}")
        if tache is not None and not tache.fin and tache.action in ACTIONS:
            return self._attente(tache)
        self.echec = self.vues._echec(tache) if tache is not None and tache.action in ACTIONS else ""
        session = ent.lire_session(self.params, nom, hyperviseur)
        if not session:
            return self._choisir()
        if session.get("preparation"):
            return self._interrompue()
        sujet = ent.sujet_par_id(session["sujet"])
        module = ent._module(hyperviseur)
        valeurs = ent.contexte(self.plan, session["debut"], ent.port_https(module.lire_etat(self.params, nom)))
        if session.get("resultats") and vue != "sujet":
            return self._resultat(session, sujet, valeurs, cause)
        return self._sujet(session, sujet, valeurs)

    # Attente ---------------------------------------------------------------------------------------------
    def _attente(self, tache) -> str:
        t = tache.resume()
        niveau = f"<div data-niveau>{barre(t['avancement'] or 2, 100)}</div>"
        phrase = {"entrainer": "Compte 1 à 3 min. Le sujet s'affichera tout seul.", "verifier-travail": "Les tests tournent dans tes VM : moins d'une minute en général.",
                  "finir-entrainement": "Compte 1 à 2 min."}[tache.action]
        return self._page("Entraînement", (
            f"<h1>{e(ACTIONS[tache.action].split(' ', 1)[0])} <em>{e(ACTIONS[tache.action].split(' ', 1)[1])}</em></h1><p class='intro'>{phrase}</p>"
            f"<section class='panneau pile' data-tache='{tache.id}'><b data-libelle role='status'>{e(t['libelle'] or 'Démarrage...')}</b>{niveau}"
            f"<div class='ligne'><a class='suite' href='/tache/{tache.id}'>Voir le journal</a></div></section>"), "En cours")

    def _interrompue(self) -> str:
        return self._page("Entraînement", (
            f"<h1>Entraînement <em>à reprendre</em></h1><p class='intro'>La préparation a été coupée avant la fin (PC éteint, ForgeWright fermé...).</p>{self.echec}"
            f"<section class='panneau pile'><p>Remets tes VM comme avant, puis choisis un nouveau sujet.</p>{self._finir()}</section>"), "À reprendre")

    def _finir(self) -> str:
        return (f"<div class='ligne'><button type='button' data-action='{self.base}/terminer' data-puis='recharger'>Terminer et remettre en place</button>"
                f"<button type='button' class='lien' data-action='{self.base}/garder' data-puis='recharger'>Terminer en gardant mon travail</button></div>")

    # 1. Choisir ------------------------------------------------------------------------------------------------
    def _choisir(self) -> str:
        valeurs, tous = ent.contexte(self.plan), ent.catalogue()
        possibles = ent.sujets_possibles(self.plan)
        faits = ent.essais(self.params, self.lab["nom"], self.lab["hyperviseur"])
        r = lambda t: ent.remplacer(t, valeurs)  # noqa: E731
        entete = lambda *c: "<thead><tr>" + "".join(f"<th scope='col'>{x}</th>" for x in c) + "</tr></thead>"  # noqa: E731

        def choix(nom: str, valeur: str, titre: str, texte: str, pris: bool = False, actif: bool = True) -> str:
            return (f"<label class='option carte-choix{'' if actif else ' inactif'}'><input type='radio' name='{nom}' value='{valeur}'"
                    f"{' checked' if pris else ''}{'' if actif else ' disabled'}><span><b>{titre}</b><small>{texte}</small></span></label>")
        types = choix("type", "", "Surprends-moi", "ForgeWright tire au sort, comme le jour J.", True)
        for cle, libelle in ent.TYPES.items():
            n = sum(1 for s in possibles if s.type == cle)
            types += choix("type", cle, libelle, f"{CONSIGNES[cle]} {n or 'Aucun'} sujet{'s' if n > 1 else ''} possible{'s' if n > 1 else ''}.", actif=n > 0)
        modes = (choix("examen", "0", "À mon rythme", "Pas de limite de temps, et une aide pas à pas si tu bloques.", True)
                 + choix("examen", "1", "Comme à l'examen", "2 h 20 découpées comme l'épreuve, sans aide."))
        lignes = ""
        for s in possibles:
            essai = faits.get(s.id)
            dernier = "jamais fait"
            if essai:
                texte = f"{datetime.fromisoformat(essai['date']):%d/%m} : {essai['reussis']} test{'s' if essai['reussis'] > 1 else ''} sur {essai['total']}"
                dernier = f"<span class='ok'>{texte}</span>" if essai["reussis"] == essai["total"] else texte
            pannes = sum(1 for p in s.pannes if ent.compatible(p, valeurs))
            genre = ent.TYPES[s.type] + (f", {pannes} pannes possibles" if pannes > 1 else "")
            lignes += (f"<tr><th scope='row'>{e(r(s.titre))}</th><td>{e(genre)}</td><td>{dernier}</td><td><button form='entrainer' name='sujet' value='{e(s.id)}' "
                       "class='lien' data-puis='recharger'>Commencer ce sujet</button></td></tr>")
        absents = [s for s in tous if s not in possibles]
        non = "".join(f"<tr><th scope='row'>{e(_sans_variable(r(s.titre)))}</th><td>{e(ent.TYPES[s.type])}</td><td>{e(ent.manque(s, valeurs))}</td></tr>" for s in absents)
        pas_encore = (f"<details class='volet'><summary><span class='volet-titre'>Pas encore possibles ici ({len(absents)})</span></summary><div class='volet-corps'>"
                      f"<div class='defile'><table class='vms'>{entete('Sujet', 'Type', 'Ce qu’il manque à ce projet')}<tbody>{non}</tbody></table></div>"
                      "<p class='discret'>Ajoute ce qui manque avec « Modifier l'infra », dans Gérer.</p></div></details>" if absents else "")
        eteint = ("Tes VM s'éteignent le temps d'un instantané, puis se rallument : compte 1 à 3 min." if self.lab["hyperviseur"] == "virtualbox" else
                  "ForgeWright prend d'abord un instantané de tes VM, mémoire comprise : compte 1 à 3 min et quelques Go de disque.")
        return self._page("S'entraîner", (
            f"<h1>S'entraîner sur <em>{e(self.nom)}</em></h1><p class='intro'>Un sujet comme à l'épreuve E6, sur tes propres VM. Casse ce que tu veux : tout revient en "
            f"place à la fin.</p>{self.echec}<form id='entrainer' method='post' action='{self.base}/commencer' data-formulaire class='panneau pile'>"
            f"<h2>Quel type de sujet ?</h2><div class='cartes-choix quatre'>{types}</div><h2>Comment ?</h2><div class='cartes-choix'>{modes}</div>"
            f"<div class='ligne'><button class='grand' data-puis='recharger'>Commencer</button><span class='discret'>{eteint}</span></div></form>"
            f"<section class='panneau pile espace'><h2>Sujets possibles sur ce projet</h2><div class='defile'><table class='vms'>{entete('Sujet', 'Type', 'Dernier essai', '')}"
            f"<tbody>{lignes}</tbody></table></div>{pas_encore}</section>"), "S'entraîner")

    # 2. Pendant ---------------------------------------------------------------------------------------------------
    def _temps(self, session: dict) -> str:
        ecoule = (time.time() - session["debut"]) / 60
        verifier = (f"<div class='ligne'><button type='button' class='grand' data-action='{self.base}/verifier' data-puis='recharger'>Vérifier mon travail</button>"
                    + self.vues._suppression(f"{self.base}/terminer", self.projet, "L'exercice s'arrête et tes VM reviennent comme avant : ce que tu y as fait depuis le début est perdu.",
                                             "Abandonner", oui="Oui, abandonner").replace("class='danger petit'", "class='danger petit' data-puis='recharger'") + "</div>")
        if not session.get("examen"):
            return (f"<section class='panneau entre'><div class='chrono'><span>Tu y travailles depuis</span><b data-depuis='{int(session['debut'] * 1000)}'>{_duree(ecoule)}</b></div>"
                    f"{verifier}</section>")
        actuelle = next((i for i, (_, _, fin) in enumerate(ent.PHASES) if ecoule < fin), None)
        frise = ""
        for i, (_, de, a) in enumerate(ent.PHASES):
            etat = "fait" if actuelle is None or i < actuelle else "ici" if i == actuelle else "apres"
            frise += f"<li class='{etat}'><b>{COURT[i]}</b><span>{'fait' if etat == 'fait' else 'en cours' if etat == 'ici' else _duree(a - de)}</span></li>"
        if actuelle is None:
            chrono = "<div class='chrono'><span>Temps de l'épreuve écoulé</span><b>Terminé</b></div>"
        else:
            fin = session["debut"] + ent.PHASES[actuelle][2] * 60
            chrono = f"<div class='chrono'><span>{COURT[actuelle]}, il te reste</span><b data-reste='{int(fin * 1000)}'>{_duree((fin - time.time()) / 60 + 1)}</b></div>"
        return f"<section class='panneau pile'><div class='entre'>{chrono}{verifier}</div><ol class='frise'>{frise}</ol></section>"

    def _vms(self) -> str:
        h, lab = self.lab["hyperviseur"], self.lab["nom"]
        etats, erreur = self.vues._etats(h, lab)
        cartes = ""
        for m in sorted(etats, key=lambda m: m["modele"] == "opnsense"):
            base = f"/lab/{h}/{e(q(lab))}/vm/{e(q(m['nom']))}"
            vm = next((v for v in self.plan.vms if v.nom == m["nom"]), None)
            adresse = next((c.adresse.split("/")[0] for c in vm.cartes[1:]), "") if vm and m["modele"] == "opnsense" else m["adresse"].split("/")[0]
            demarrer = "" if m.get("allumee") else f"<button type='button' class='lien' data-action='{base}/demarrer' data-puis='recharger'>Démarrer</button>"
            cartes += (f"<li class='bloc'><div class='entre'><b>{e(m['nom'])}</b>{self.vues._etat_vm(m)}</div><span class='mono'>{e(adresse)}</span><div class='ligne'>{demarrer}"
                       f"<button type='button' class='lien' data-action='{base}/console'>Écran</button>"
                       f"<button type='button' class='lien' data-panneau='/fragment/vm/{h}/{e(q(lab))}/{e(q(m['nom']))}/connexion'>Connexion</button></div></li>")
        return (f"<section class='panneau pile'><h2>Tes VM</h2>{erreur}<ul class='vm-cartes'>{cartes}</ul>"
                f"<div class='ligne'><a class='suite' href='{url_projet(self.projet)}/schema' target='_blank' rel='noopener'>Schéma réseau</a></div></section>")

    def _sujet(self, session: dict, sujet, valeurs: dict) -> str:
        r = lambda t: e(ent.remplacer(t, valeurs))  # noqa: E731
        bloc = lambda titre, liste: f"<div><h6>{titre}</h6><ul>{''.join(f'<li>{r(x)}</li>' for x in liste)}</ul></div>" if liste else ""  # noqa: E731
        texte = (f"<section class='panneau pile sujet'><div class='ligne serre'>{badge(ent.TYPES[sujet.type])}{badge('Comme à l’examen' if session.get('examen') else 'À mon rythme')}</div>"
                 f"<h2 class='blanc'>{r(sujet.titre)}</h2><p>{r(sujet.circonstances)}</p>{bloc('Ce qu’on te demande', sujet.specifications)}"
                 f"{bloc('Documents à ta disposition', sujet.documents)}{bloc('Ce que tu dois rendre', sujet.documentation)}</section>")
        if session.get("examen"):
            aide = "<section class='panneau pile'><h2>Aide</h2><p class='discret'>Pas d'aide en mode examen, seulement tes notes.</p></section>"
        else:
            aide = ("<details class='panneau depliant procedure'><summary>Aide pas à pas</summary>"
                    f"{texte_md.rendre(ent.procedure(sujet.id, valeurs))}</details>")
        retour = f"<p class='note'><a href='{self.base}'>Revoir mon dernier résultat</a></p>" if session.get("resultats") else ""
        return self._page("Entraînement", (
            f"<h1>Entraînement <em>en cours</em></h1><p class='intro'>Tu peux fermer cette page : ton exercice t'attend dans Mes VMs.</p>{self.echec}{retour}{self._temps(session)}"
            f"<div class='deux-tiers espace'><div class='pile'>{texte}<div class='volet-hote' data-hote><div data-detail></div></div>"
            f"{aide if not session.get('examen') else ''}</div><div class='pile'>{self._vms()}{aide if session.get('examen') else ''}</div></div>"), "Entraînement en cours")

    # 3. Résultat ---------------------------------------------------------------------------------------------------
    def _resultat(self, session: dict, sujet, valeurs: dict, cause: bool) -> str:
        resultats = session["resultats"]
        reussis = sum(1 for x in resultats if x["ok"])
        tout = reussis == len(resultats)
        r = lambda t: e(ent.remplacer(t, valeurs))  # noqa: E731
        tests = "".join(f"<li class='bloc entre'><span>{e(x['test'])}</span><b class='{'ok' if x['ok'] else 'ko'}'>{'réussi' if x['ok'] else 'pas encore'}</b></li>" for x in resultats)
        panne = ""
        if session.get("variante") is not None:
            panne = (f"<div class='bloc doux'><h5>La panne</h5><p><b>{r(sujet.pannes[session['variante']]['description'])}.</b></p></div>" if cause or tout else
                     f"<div class='ligne'><a class='bouton secondaire petit' href='{self.base}?cause=1'>Voir la cause de la panne</a>"
                     "<span class='discret'>Cherche encore un peu avant : elle ne s'affiche que si tu la demandes.</span></div>")
        encore = "" if tout else f"<a class='bouton secondaire petit' href='{self.base}?vue=sujet'>Continuer à chercher</a>"
        rapport = f"{self.base}/rapport{'?cause=1' if cause or tout else ''}"
        return self._page("Résultat", (
            f"<h1>{r(sujet.titre)} : <em>résultat</em></h1><p class='intro'>Vérifié le {datetime.fromtimestamp(session['verifie']):%d/%m à %H:%M}, directement dans tes VM.</p>{self.echec}"
            f"<section class='panneau pile'><div class='entre'><div class='score'><b>{reussis} sur {len(resultats)}</b><span>test{'s' if reussis > 1 else ''} réussi{'s' if reussis > 1 else ''}, "
            f"en {_duree(session.get('duree', 0))}</span></div><div class='ligne'>{encore}<button type='button' class='lien' data-action='{self.base}/verifier' data-puis='recharger'>"
            f"Vérifier à nouveau</button></div></div><ul class='tests'>{tests}</ul>{panne}</section>"
            f"<div class='deux-tiers espace'><section class='panneau pile'><h2>Ce que le jury peut te demander</h2><ul>{''.join(f'<li>{r(x)}</li>' for x in sujet.questions)}</ul></section>"
            "<section class='panneau pile'><h2>Et maintenant ?</h2><p>Le compte rendu contient le sujet, tes résultats et un rapport à compléter. Aucun mot de passe.</p>"
            f"<div class='ligne'><a class='bouton secondaire petit' href='{rapport}' download>Télécharger le compte rendu</a></div>"
            f"<p>Tes VM reviennent comme avant l'entraînement : ce que tu y as fait depuis est effacé.</p>{self._finir()}</section></div>"), "Résultat")

    def rapport(self, cause: bool) -> tuple[str, str]:
        """(nom du fichier, compte rendu Markdown) ; la cause de la panne n'y est que si elle a déjà été montrée."""
        session = ent.lire_session(self.params, self.lab["nom"], self.lab["hyperviseur"]) if self.lab else None
        if not session or not session.get("resultats"):
            raise ValueError("pas de résultat à télécharger : vérifie d'abord ton travail")
        _, plan = self.app.plan(self.lab["fichier"], self.lab["hyperviseur"])
        sujet, valeurs = ent.sujet_par_id(session["sujet"]), ent.contexte(plan, session["debut"])
        montrer = cause or all(x["ok"] for x in session["resultats"])
        return (f"entrainement-{sujet.id}-{datetime.now():%Y%m%d}.md",
                ent.rapport(plan, sujet, session, session["resultats"], valeurs, cause=montrer))


def _sans_variable(titre: str) -> str:
    """Titre d'un sujet impossible ici : ses variables n'ont pas de valeur."""
    return ent.VARIABLE.sub("un serveur Linux", titre)
