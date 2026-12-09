"""Ligne de commande de VForge."""

from pathlib import Path
import time

import typer

from vforge import __version__
from vforge.coffre import Coffre, ErreurCoffre, generer_mot_de_passe
from vforge.config import Parametres
from vforge.journal import obtenir_journal
from vforge import depot, diagnostic, modeles
from vforge.topologie import charger

app = typer.Typer(help="VForge : déploiement automatisé de labs réseau.", no_args_is_help=True)
coffre_app = typer.Typer(help="Gérer le coffre de secrets chiffré.", no_args_is_help=True)
app.add_typer(coffre_app, name="coffre")
modele_app = typer.Typer(help="Construire, tester et nettoyer les modèles de VM.", no_args_is_help=True)
app.add_typer(modele_app, name="modele")
essais_app = typer.Typer(help="Gérer les clones d'essai des tests de modèles.", no_args_is_help=True)
app.add_typer(essais_app, name="essais")
depot_app = typer.Typer(help="Gérer le dépôt local d'ISO.", no_args_is_help=True)
app.add_typer(depot_app, name="depot")
lab_app = typer.Typer(help="Planifier, déployer et détruire des labs.", no_args_is_help=True)
app.add_typer(lab_app, name="lab")


def _contexte():
    params = Parametres.charger()
    return params, obtenir_journal(params)


@app.command()
def version() -> None:
    """Affiche la version de VForge."""
    typer.echo(f"VForge {__version__}")


@app.command()
def init() -> None:
    """Crée l'arborescence des données (dépôt, modèles, labs, coffre, journaux)."""
    params = Parametres.charger()
    crees = params.initialiser()
    journal = obtenir_journal(params)
    journal.info("Initialisation de %s : %d dossier(s) créé(s)", params.racine, len(crees))
    typer.secho(f"Racine des données : {params.racine}", bold=True)
    for chemin in crees:
        typer.echo(f"  créé : {chemin}")
    if not crees:
        typer.echo("  Tous les dossiers existaient déjà.")


@app.command()
def infos() -> None:
    """Affiche l'emplacement des données et le contenu du dépôt local."""
    params = Parametres.charger()
    typer.secho(f"Racine des données : {params.racine}", bold=True)
    for nom, chemin in params.dossiers().items():
        etat = "ok" if chemin.exists() else "absent (lancer « vforge init »)"
        typer.echo(f"  {nom:<14} {etat}")
    if params.iso.exists():
        typer.echo("")
        typer.secho("ISO disponibles :", bold=True)
        isos = sorted(params.iso.glob("*.iso"))
        for iso in isos:
            typer.echo(f"  {iso.name:<40} {iso.stat().st_size / 1024**3:.2f} Go")
        if not isos:
            typer.echo("  aucun")
    coffre = Coffre(params.coffre)
    typer.echo("")
    typer.echo(f"Coffre de secrets : {'présent' if coffre.existe() else 'absent'}")


@app.command()
def valider(fichier: Path = typer.Argument(..., exists=True, readable=True, help="Fichier de topologie YAML")) -> None:
    """Vérifie un fichier de topologie et affiche le plan d'adressage."""
    _, journal = _contexte()
    topo, erreurs = charger(fichier)
    if erreurs:
        journal.warning("Validation de %s : %d erreur(s)", fichier.name, len(erreurs))
        typer.secho(f"{len(erreurs)} erreur(s) dans {fichier.name} :", fg=typer.colors.RED, bold=True)
        for erreur in erreurs:
            typer.echo(f"  - {erreur}")
        raise typer.Exit(code=1)

    journal.info("Validation de %s : topologie « %s » valide", fichier.name, topo.lab)
    typer.secho(f"Topologie « {topo.lab} » valide.", fg=typer.colors.GREEN, bold=True)
    typer.echo(f"Domaine : {topo.site.domaine} ({topo.site.netbios}) - profil {topo.profil} - mode {topo.mode}")
    typer.echo("")
    typer.echo(f"{'Machine':<16}{'Zone':<10}{'VLAN':<6}{'Adresse':<16}Rôles et services")
    for m in topo.machines:
        details = ", ".join(m.roles + [s if isinstance(s, str) else next(iter(s)) for s in m.services])
        vlan = topo.zones[m.zone].vlan
        typer.echo(f"{m.nom:<16}{m.zone:<10}{vlan:<6}{topo.adresse(m):<16}{details}")


def _maitre(confirmer: bool = False) -> str:
    return typer.prompt("Mot de passe maître du coffre", hide_input=True, confirmation_prompt=confirmer)


def _erreur(exc: ErreurCoffre) -> None:
    typer.secho(str(exc), fg=typer.colors.RED, err=True)
    raise typer.Exit(code=1)


@coffre_app.command("creer")
def coffre_creer() -> None:
    """Crée le coffre et choisit son mot de passe maître (12 caractères minimum)."""
    params, journal = _contexte()
    try:
        Coffre(params.coffre).creer(_maitre(confirmer=True))
    except ErreurCoffre as exc:
        _erreur(exc)
    journal.info("Coffre créé dans %s", params.coffre)
    typer.secho("Coffre créé. Le mot de passe maître n'est enregistré nulle part : ne le perds pas.", fg=typer.colors.GREEN)


@coffre_app.command("ajouter")
def coffre_ajouter(
    nom: str = typer.Argument(..., help="Nom du secret, par exemple lab1/admin"),
    generer: bool = typer.Option(False, "--generer", help="Générer un mot de passe aléatoire"),
    simple: bool = typer.Option(False, "--simple", help="Avec --generer : mot de passe court pour le mode examen"),
) -> None:
    """Ajoute ou remplace un secret."""
    params, journal = _contexte()
    maitre = _maitre()
    if generer:
        valeur = generer_mot_de_passe(simple=simple)
    else:
        valeur = typer.prompt(f"Valeur de « {nom} »", hide_input=True, confirmation_prompt=True)
    try:
        Coffre(params.coffre).definir(maitre, nom, valeur)
    except ErreurCoffre as exc:
        _erreur(exc)
    journal.info("Coffre : secret « %s » enregistré", nom)
    typer.secho(f"Secret « {nom} » enregistré.", fg=typer.colors.GREEN)
    if generer:
        typer.echo(f"Valeur générée : {valeur}")


@coffre_app.command("lire")
def coffre_lire(nom: str = typer.Argument(..., help="Nom du secret")) -> None:
    """Affiche la valeur d'un secret."""
    params, journal = _contexte()
    try:
        valeur = Coffre(params.coffre).lire(_maitre(), nom)
    except ErreurCoffre as exc:
        _erreur(exc)
    journal.info("Coffre : secret « %s » consulté", nom)
    typer.echo(valeur)


@coffre_app.command("liste")
def coffre_liste() -> None:
    """Liste les noms des secrets, sans leurs valeurs."""
    params, _ = _contexte()
    try:
        noms = sorted(Coffre(params.coffre).ouvrir(_maitre()))
    except ErreurCoffre as exc:
        _erreur(exc)
    typer.echo("\n".join(noms) if noms else "Le coffre est vide.")


@coffre_app.command("supprimer")
def coffre_supprimer(nom: str = typer.Argument(..., help="Nom du secret")) -> None:
    """Supprime un secret."""
    params, journal = _contexte()
    try:
        Coffre(params.coffre).supprimer(_maitre(), nom)
    except ErreurCoffre as exc:
        _erreur(exc)
    journal.info("Coffre : secret « %s » supprimé", nom)
    typer.secho(f"Secret « {nom} » supprimé.", fg=typer.colors.GREEN)


@app.command("diagnostic")
def diagnostic_cmd(
    corriger: bool = typer.Option(False, "--corriger", help="Appliquer les corrections automatiques sûres"),
) -> None:
    """Vérifie que tout est prêt : Python, dossiers, coffre, VMware, ISO, pare-feu."""
    params, journal = _contexte()
    if corriger:
        try:
            diagnostic.corriger(params, afficher=typer.echo)
        except RuntimeError as exc:
            typer.secho(f"Correction impossible : {exc}", fg=typer.colors.RED)
        journal.info("Diagnostic : corrections appliquées")
    couleurs = {diagnostic.OK: typer.colors.GREEN, diagnostic.ATTENTION: typer.colors.YELLOW,
                diagnostic.ERREUR: typer.colors.RED}
    controles = diagnostic.controler(params)
    for c in controles:
        typer.secho(f"[{c.etat:^9}] ", fg=couleurs[c.etat], nl=False)
        typer.echo(f"{c.nom:<22}{c.message}")
        if c.solution:
            typer.echo(f"{'':12}{'':<22}-> {c.solution}")
    erreurs = sum(c.etat == diagnostic.ERREUR for c in controles)
    journal.info("Diagnostic : %d erreur(s)", erreurs)
    if erreurs:
        raise typer.Exit(code=1)
    typer.secho("Tout est prêt.", fg=typer.colors.GREEN, bold=True)


@depot_app.command("telecharger")
def depot_telecharger(nom: str = typer.Argument(..., help="Nom du modèle, par exemple debian13")) -> None:
    """Télécharge l'ISO officiel le plus récent et vérifie son empreinte."""
    params, journal = _contexte()
    try:
        iso = depot.recuperer(params, nom, afficher=typer.echo)
    except depot.ErreurDepot as exc:
        journal.error("Dépôt : échec pour %s : %s", nom, exc)
        _erreur(exc)
    journal.info("Dépôt : %s disponible et vérifié", iso.name)


@depot_app.command("enregistrer")
def depot_enregistrer(fichier: str = typer.Argument(..., help="Nom de l'ISO dans le dépôt, par exemple winserver2025-eval-fr.iso")) -> None:
    """Vérifie la signature Microsoft d'un ISO Windows et enregistre son empreinte de référence."""
    params, journal = _contexte()
    iso = params.iso / Path(fichier).name
    try:
        empreinte = depot.enregistrer(params, iso, afficher=typer.echo)
    except depot.ErreurDepot as exc:
        journal.error("Dépôt : enregistrement de %s refusé : %s", iso.name, exc)
        _erreur(exc)
    journal.info("Dépôt : %s enregistré (SHA-256 %s)", iso.name, empreinte)
    typer.secho(f"{iso.name} enregistré. SHA-256 : {empreinte}", fg=typer.colors.GREEN)


@depot_app.command("nettoyer")
def depot_nettoyer(
    windows: bool = typer.Option(False, "--windows", help="Proposer aussi les ISO Windows (à refournir pour reconstruire)"),
    appliquer: bool = typer.Option(False, "--appliquer", help="Supprimer vraiment (sinon simple aperçu)"),
) -> None:
    """Libère la place prise par le dépôt : restes de Packer, ISO déjà transformés en modèles, archives décompressées."""
    params, journal = _contexte()
    elements = depot.a_nettoyer(params, windows=windows)
    if not elements:
        typer.secho("Rien dans le dépôt.", fg=typer.colors.GREEN)
        return
    for e in elements:
        marque = "supprimé" if e["supprimable"] and appliquer else ("à supprimer" if e["supprimable"] else "gardé")
        typer.echo(f"  [{marque:^11}] {e['chemin'].name:<46}{e['taille'] / 1024**3:6.1f} Go  {e['raison']}")
    recuperable = sum(e["taille"] for e in elements if e["supprimable"])
    if appliquer:
        libere = depot.nettoyer(params, elements)
        journal.info("Dépôt nettoyé : %.1f Go libérés", libere / 1024**3)
        typer.secho(f"Nettoyage terminé : {libere / 1024**3:.1f} Go libérés.", fg=typer.colors.GREEN)
    else:
        typer.echo(f"Total récupérable : {recuperable / 1024**3:.1f} Go. "
                   "Aperçu seulement : relancer avec --appliquer pour supprimer.")


@essais_app.command("nettoyer")
def essais_nettoyer() -> None:
    """Éteint et supprime tous les clones d'essai restants."""
    from vforge import sante
    from vforge.vmware import ErreurVMware

    params, journal = _contexte()
    try:
        nombre = sante.nettoyer_essais(params, journal, afficher=typer.echo)
    except ErreurVMware as exc:
        _erreur(exc)
    typer.secho(f"{nombre} clone(s) d'essai supprimé(s)." if nombre else "Aucun clone d'essai.",
                fg=typer.colors.GREEN)


@app.command("ssh")
def ssh_executer(
    ip: str = typer.Argument(..., help="Adresse IP de la VM"),
    commande: str = typer.Argument(..., help="Commande à exécuter (PowerShell sur Windows)"),
    utilisateur: str = typer.Option("vforge", "--utilisateur", "-u", help="Compte (Administrateur sur Windows)"),
) -> None:
    """Exécute une commande sur une VM avec la clé SSH du coffre (diagnostic)."""
    from vforge import sante
    from vforge.modeles import SECRET_CLE_SSH

    params, journal = _contexte()
    try:
        cle = Coffre(params.coffre).lire(_maitre(), SECRET_CLE_SSH)
        client = sante.connecter(ip, cle, delai=20, utilisateur=utilisateur)
    except (ErreurCoffre, OSError, Exception) as exc:
        _erreur(exc)
    try:
        journal.info("SSH %s@%s : commande de diagnostic", utilisateur, ip)
        code, sortie = sante.executer(client, commande)
    finally:
        client.close()
    typer.echo(sortie)
    raise typer.Exit(code=code)


@modele_app.command("liste")
def modele_liste() -> None:
    """Liste les modèles disponibles et leurs versions construites."""
    params = Parametres.charger()
    for modele in modeles.CATALOGUE.values():
        typer.secho(f"{modele.nom} - {modele.description}", bold=True)
        for reglage in modele.reglages:
            typer.echo(f"  réglage : {reglage}")
        construites = modeles.versions(params, modele)
        for dossier in construites:
            typer.echo(f"  version {dossier.name}")
        if not construites:
            typer.echo("  aucune version construite")


@modele_app.command("construire")
def modele_construire(
    nom: str = typer.Argument(..., help="Nom du modèle, par exemple debian13"),
) -> None:
    """Construit une nouvelle version d'un modèle (installation automatique, préparation, scellement)."""
    params, journal = _contexte()
    try:
        modele = modeles.obtenir(nom)
        dossier = modeles.construire(params, journal, modele, _maitre(), afficher=typer.echo)
    except (modeles.ErreurModele, ErreurCoffre, depot.ErreurDepot) as exc:
        _erreur(exc)
    except KeyboardInterrupt:
        typer.secho("Construction interrompue : la VM a été arrêtée et la version inachevée supprimée.",
                    fg=typer.colors.YELLOW, err=True)
        raise typer.Exit(code=130)
    typer.secho(f"Modèle {nom} construit : {dossier}", fg=typer.colors.GREEN, bold=True)


@modele_app.command("nettoyer")
def modele_nettoyer(
    nom: str = typer.Argument(None, help="Nom du modèle (tous les modèles si rien n'est indiqué)"),
    appliquer: bool = typer.Option(False, "--appliquer", help="Supprimer vraiment (sinon simple aperçu)"),
) -> None:
    """Supprime les anciennes versions des modèles qu'aucun clone n'utilise (la plus récente est gardée)."""
    params, journal = _contexte()
    try:
        choisis = [modeles.obtenir(nom)] if nom else list(modeles.CATALOGUE.values())
    except modeles.ErreurModele as exc:
        _erreur(exc)
    total, nombre = 0, 0
    for modele in choisis:
        typer.secho(modele.nom, bold=True)
        versions_a_voir = modeles.nettoyer(params, journal, modele, appliquer=False, afficher=lambda _: None)
        taille_modele = sum(f.stat().st_size for v in versions_a_voir for f in v.rglob("*") if f.is_file())
        modeles.nettoyer(params, journal, modele, appliquer=appliquer, afficher=typer.echo)
        total += taille_modele
        nombre += len(versions_a_voir)
        if versions_a_voir:
            typer.echo(f"  place {'libérée' if appliquer else 'récupérable'} : {taille_modele / 1024**3:.1f} Go")
    if not nombre:
        typer.secho("Rien à nettoyer.", fg=typer.colors.GREEN)
    elif appliquer:
        typer.secho(f"Nettoyage terminé : {total / 1024**3:.1f} Go libérés.", fg=typer.colors.GREEN)
    else:
        typer.echo(f"Total récupérable : {total / 1024**3:.1f} Go. "
                   "Aperçu seulement : relancer avec --appliquer pour supprimer.")


@modele_app.command("tester")
def modele_tester(
    nom: str = typer.Argument(..., help="Nom du modèle, par exemple debian13"),
    garder: bool = typer.Option(False, "--garder", help="Garder le clone d'essai après le test"),
) -> None:
    """Teste la dernière version d'un modèle sur un clone lié jetable."""
    from paramiko import SSHException

    from vforge import sante
    from vforge.vmware import ErreurVMware

    params, journal = _contexte()
    try:
        modele = modeles.obtenir(nom)
        resultats = sante.tester_modele(params, journal, modele, _maitre(), garder=garder, afficher=typer.echo)
    except (modeles.ErreurModele, ErreurCoffre, ErreurVMware, RuntimeError, OSError, SSHException) as exc:
        journal.error("Test du modèle %s : %s", nom, exc)
        _erreur(exc)
    typer.echo("")
    for r in resultats:
        typer.secho("[  ok  ] " if r.reussi else "[ ÉCHEC ] ", fg=typer.colors.GREEN if r.reussi else typer.colors.RED, nl=False)
        typer.echo(f"{r.nom:<44}{r.detail}")
    if not all(r.reussi for r in resultats):
        raise typer.Exit(code=1)
    typer.secho("Modèle conforme.", fg=typer.colors.GREEN, bold=True)


@modele_app.command("preparer")
def modele_preparer(
    noms: list[str] = typer.Argument(None, help="Modèles à préparer (tous si rien n'est indiqué)"),
    tester_seulement: bool = typer.Option(False, "--tester-seulement", help="Ne pas reconstruire, tester les versions existantes"),
) -> None:
    """Construit puis teste un ou plusieurs modèles d'affilée : on lance, on peut partir.

    Le mot de passe maître est demandé une seule fois, le PC ne se met pas en veille
    pendant le travail, et un bilan est écrit dans C:\\VForge\\journaux à la fin.
    Compter environ 1 h pour les quatre modèles.
    """
    from vforge import enchainement, sante

    params, journal = _contexte()
    try:
        choisis = enchainement.choisir(noms or [])
    except ValueError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)
    maitre = _maitre()
    try:
        enchainement.verifier_maitre(params, maitre)
    except ErreurCoffre as exc:
        _erreur(exc)
    typer.echo(f"C'est parti pour : {', '.join(m.nom for m in choisis)}. Tu peux faire autre chose, "
               "le PC restera éveillé (garde-le branché).")
    etapes, bilan = enchainement.enchainer(
        params, journal, choisis, maitre,
        construire=lambda m: modeles.construire(params, journal, m, maitre, afficher=typer.echo),
        tester=lambda m: sante.tester_modele(params, journal, m, maitre, afficher=typer.echo),
        tester_seulement=tester_seulement, afficher=typer.echo)
    typer.echo("")
    typer.secho("===== Bilan =====", bold=True)
    for e in etapes:
        typer.secho("[  ok  ] " if e.reussie else "[ À REVOIR ] ",
                    fg=typer.colors.GREEN if e.reussie else typer.colors.RED, nl=False)
        typer.echo(f"{e.modele:<22}construction : {e.construction:<26}test : {e.test} ({e.minutes:.0f} min)")
    typer.echo(f"Bilan enregistré : {bilan}")
    if not all(e.reussie for e in etapes):
        raise typer.Exit(code=1)


@app.command("ecran")
def ecran() -> None:
    """Capture l'écran des VM en cours de construction (sans interface) dans les journaux."""
    from datetime import datetime

    from vforge.vnc import ClientVNC, ErreurVNC

    params = Parametres.charger()
    trouvees = 0
    for vmx in sorted(params.modeles.glob("*/*/*.vmx")):
        reglages = dict(l.split(" = ", 1) for l in vmx.read_text(encoding="utf-8", errors="replace").splitlines() if " = " in l)
        reglages = {k.strip().lower(): v.strip().strip('"') for k, v in reglages.items()}
        if reglages.get("remotedisplay.vnc.enabled", "").upper() != "TRUE":
            continue
        trouvees += 1
        destination = params.journaux / f"ecran-{vmx.parent.parent.name}-{datetime.now():%Y%m%d-%H%M%S}.png"
        try:
            console = ClientVNC("127.0.0.1", int(reglages["remotedisplay.vnc.port"]),
                                reglages.get("remotedisplay.vnc.password", ""), delai=5)
            console.capturer(destination)
            console.fermer()
            typer.secho(f"Capture enregistrée : {destination}", fg=typer.colors.GREEN)
        except (ErreurVNC, OSError) as exc:
            typer.secho(f"{vmx.parent.parent.name} : capture impossible ({exc})", fg=typer.colors.RED)
    if not trouvees:
        typer.echo("Aucune VM en cours de construction.")


@lab_app.command("plan")
def lab_plan(fichier: Path = typer.Argument(..., exists=True, readable=True, help="Fichier de topologie YAML")) -> None:
    """Montre ce que le déploiement du lab va créer, sans rien toucher."""
    from vforge import plan as plans

    params, journal = _contexte()
    topo, resultat = _plan_valide(fichier, params)
    journal.info("Plan du lab %s : %d VM, %.1f Go", topo.lab, len(resultat.vms), resultat.memoire_totale / 1024)
    for ligne in plans.decrire(resultat):
        couleur = typer.colors.YELLOW if ligne.startswith("  !") else None
        typer.secho(ligne, fg=couleur, bold=ligne.startswith("Lab "))


def _suivi(params, nom: str):
    """Affichage à l'écran doublé d'un journal horodaté dans C:\\VForge\\journaux (lisible à distance)."""
    from datetime import datetime

    params.journaux.mkdir(parents=True, exist_ok=True)
    chemin = params.journaux / f"{nom}-{datetime.now():%Y%m%d-%H%M}.log"

    def afficher(ligne: str) -> None:
        typer.echo(ligne)
        with chemin.open("a", encoding="utf-8") as fichier:
            fichier.write(f"{datetime.now():%H:%M:%S} {ligne}\n")
    return afficher


def _plan_valide(fichier: Path, params):
    from vforge import plan as plans

    topo, erreurs = charger(fichier)
    if erreurs:
        typer.secho(f"{len(erreurs)} erreur(s) dans {fichier.name} :", fg=typer.colors.RED, bold=True)
        for erreur in erreurs:
            typer.echo(f"  - {erreur}")
        raise typer.Exit(code=1)
    construits = {m.nom for m in modeles.CATALOGUE.values() if modeles.versions(params, m)}
    return topo, plans.planifier(topo, construits)


@lab_app.command("deployer")
def lab_deployer(fichier: Path = typer.Argument(..., exists=True, readable=True, help="Fichier de topologie YAML")) -> None:
    """Crée les machines du lab (seulement celles qui manquent) et attend qu'elles soient prêtes."""
    from vforge import lab as labs
    from vforge.vmware import ErreurVMware

    params, journal = _contexte()
    topo, plan = _plan_valide(fichier, params)
    maitre = _maitre()
    typer.secho(f"Déploiement du lab {plan.lab}", bold=True)
    suivre = _suivi(params, f"deploiement-{plan.lab}")
    debut = time.monotonic()
    try:
        labs.deployer(params, journal, plan, fichier, maitre, examen=topo.mode == "examen", afficher=suivre)
        mot_de_passe = labs.mot_de_passe_lab(params, maitre, plan.lab, topo.mode == "examen")
    except (labs.ErreurLab, ErreurVMware, ErreurCoffre) as exc:
        suivre(f"ÉCHEC : {exc}")
        _erreur(exc)
    suivre(f"Lab {plan.lab} prêt en {(time.monotonic() - debut) / 60:.0f} min.")
    if topo.mode == "examen":
        typer.echo(f"Mot de passe des comptes administrateur (console) : {mot_de_passe}")
    else:
        typer.echo(f"Mot de passe des comptes administrateur : vforge coffre lire {labs.secret_admin(plan.lab)}")


@lab_app.command("etat")
def lab_etat(lab: str = typer.Argument(..., help="Nom du lab, par exemple tp-ad-glpi")) -> None:
    """Affiche les machines d'un lab déployé et leur état."""
    from vforge import lab as labs

    params, _ = _contexte()
    lignes = labs.etat_lab(params, lab)
    if not lignes:
        typer.echo(f"Aucune machine déployée pour le lab {lab}.")
        return
    typer.echo(f"{'Machine':<14}{'Modèle':<22}{'Adresse prévue':<18}{'Adresse vue':<16}État")
    for l in lignes:
        etat = "absente (fichiers supprimés)" if not l["existe"] else ("allumée" if l["allumee"] else "éteinte")
        if l["existe"] and l["allumee"] and not l["pret"]:
            etat += ", premier démarrage non terminé"
        typer.echo(f"{l['nom']:<14}{l['modele']:<22}{l['adresse']:<18}{l['vue'] or '-':<16}{etat}")


@lab_app.command("fiche")
def lab_fiche(
    fichier: Path = typer.Argument(..., exists=True, readable=True, help="Fichier de topologie YAML"),
    machine: str = typer.Argument("", help="Nom d'une machine (toutes si absent)"),
    secrets: bool = typer.Option(False, "--secrets", help="Afficher les mots de passe (demande le mot de passe maître)"),
    sortie: Path | None = typer.Option(None, "--sortie", help="Écrire les fiches en Markdown, sans aucun mot de passe"),
) -> None:
    """Fiche de chaque machine : adresses, services, comptes d'accès et flux ouverts sur le pare-feu."""
    from vforge import fiche as fiches_vm
    from vforge import lab as labs

    params, journal = _contexte()
    _, plan = _plan_valide(fichier, params)
    liste = fiches_vm.fiches(plan)
    if machine:
        liste = [f for f in liste if f.nom.upper() == machine.upper()]
        if not liste:
            _erreur(f"Aucune machine {machine} dans le lab {plan.lab} : {', '.join(v.nom for v in plan.vms)}")
    if sortie:
        if secrets:
            _erreur("--secrets et --sortie ne vont pas ensemble : un fichier de fiches ne contient jamais de mot de passe.")
        sortie.write_text(fiches_vm.markdown(plan, liste), encoding="utf-8")
        typer.secho(f"Fiches écrites dans {sortie} (sans mot de passe).", fg=typer.colors.GREEN)
        return
    valeurs = None
    if secrets:
        coffre = Coffre(params.coffre)
        maitre = _maitre()
        try:
            presentes = coffre.ouvrir(maitre)
            cles = {a.cle for f in liste for a in f.acces if a.cle and a.cle in presentes}
            valeurs = {cle: coffre.lire(maitre, cle) for cle in cles}
        except ErreurCoffre as exc:
            _erreur(exc)
        journal.info("Lab %s : mots de passe affichés dans la fiche (%s)", plan.lab, machine or "toutes les machines")
    try:
        etats = {l["nom"]: l for l in labs.etat_lab(params, plan.lab) if l["existe"]}
    except Exception:  # VMware absent ou lab non déployé : la fiche reste utile sans l'état
        etats = {}
    for f in liste:
        etat = etats.get(f.nom)
        for ligne in fiches_vm.texte(f, valeurs, etat):
            typer.echo(ligne)
        typer.echo("")
    if not etats:
        typer.echo(f"Lab {plan.lab} non déployé : fiches calculées depuis la topologie.")


@lab_app.command("acces")
def lab_acces(fichier: Path = typer.Argument(..., exists=True, readable=True, help="Fichier de topologie YAML")) -> None:
    """Indique comment ouvrir depuis ce PC les services publiés en HTTPS (rien n'est modifié sur le PC)."""
    from vforge import lab as labs

    params, _ = _contexte()
    _, plan = _plan_valide(fichier, params)
    infos = labs.acces(params, plan)
    if not infos["noms"]:
        typer.echo(f"Le lab {plan.lab} ne publie aucun service web (pas de machine avec le service reverse-proxy).")
        return
    if not infos["adresse"]:
        _erreur(f"Le pare-feu du lab {plan.lab} est éteint ou n'a pas encore d'adresse WAN : déployez le lab d'abord.")
    noms = " ".join(infos["noms"])
    typer.secho(f"Services publiés par le lab {plan.lab}", bold=True)
    for nom in infos["noms"]:
        typer.echo(f"  https://{nom}")
    typer.echo("")
    typer.secho("1. Résolution des noms (PowerShell administrateur, une seule fois par lab) :", bold=True)
    typer.echo(f"   Add-Content -Path $env:SystemRoot\\System32\\drivers\\etc\\hosts -Value \"{infos['adresse']} {noms}  # vforge {plan.lab}\"")
    typer.echo("   Retrait :")
    # Réécriture en une opération .NET : Set-Content échoue parfois (« Le flux ne peut pas être lu »)
    # quand Windows garde le fichier hosts ouvert un instant.
    typer.echo(f"   $h = \"$env:SystemRoot\\System32\\drivers\\etc\\hosts\"; "
               f"[System.IO.File]::WriteAllLines($h, [string[]]@(Get-Content $h | "
               f"Where-Object {{ $_ -notmatch '# vforge {plan.lab}$' }}))")
    typer.echo("")
    if infos["ac"].exists():
        typer.secho("2. Confiance dans l'AC du lab (PowerShell normal, magasin de l'utilisateur ; Windows demande confirmation) :", bold=True)
        typer.echo(f"   Import-Certificate -FilePath \"{infos['ac']}\" -CertStoreLocation Cert:\\CurrentUser\\Root")
        typer.echo("   Retrait (à faire en détruisant le lab) :")
        typer.echo(f"   Get-ChildItem Cert:\\CurrentUser\\Root | Where-Object Subject -like '*CN={infos['sujet']}*' | Remove-Item")
        typer.echo("   Cette AC ne peut signer que des noms en " + plan.domaine + " (contrainte de nom) : elle ne permet pas")
        typer.echo("   d'intercepter d'autres sites. Sans elle, le navigateur affiche un avertissement mais le site reste joignable.")
    else:
        typer.echo("2. Le certificat de l'AC n'existe pas encore : le reverse proxy n'a pas été déployé.")


@lab_app.command("diagnostic")
def lab_diagnostic(
    lab: str = typer.Argument(..., help="Nom du lab, par exemple essai-web"),
    machine: str = typer.Argument(..., help="Machine à examiner, par exemple FW-01"),
) -> None:
    """Récupère dans le dossier du lab les messages de démarrage, le réseau et le filtrage d'une machine."""
    from vforge import lab as labs

    params, _ = _contexte()
    typer.secho(f"Diagnostic de {machine} (lab {lab})", bold=True)
    try:
        fichiers = labs.diagnostic(params, lab, machine, _maitre(), afficher=_suivi(params, f"diagnostic-{lab}"))
    except (labs.ErreurLab, ErreurCoffre) as exc:
        _erreur(exc)
    if fichiers:
        typer.secho(f"{len(fichiers)} fichier(s) récupéré(s).", fg=typer.colors.GREEN)


@lab_app.command("plan-modif")
def lab_plan_modif(fichier: Path = typer.Argument(..., exists=True, readable=True, help="Fichier de topologie modifié")) -> None:
    """Montre ce qui changerait dans le lab déployé si on appliquait le fichier modifié (rien n'est touché)."""
    from vforge import lab as labs
    from vforge.modifications import comparer

    params, _ = _contexte()
    _, plan = _plan_valide(fichier, params)
    etat = labs.lire_etat(params, plan.lab)
    if not etat["machines"]:
        _erreur(f"Le lab {plan.lab} n'est pas déployé : vforge lab deployer {fichier}")
    if "plan" not in etat:
        _erreur(f"Le lab {plan.lab} a été déployé par une version de VForge qui ne gardait pas son plan : "
                "le redéployer une fois (vforge lab detruire, puis vforge lab deployer).")
    changements = comparer(etat["plan"], plan)
    if not changements:
        typer.secho(f"Aucun changement : le lab {plan.lab} correspond déjà au fichier.", fg=typer.colors.GREEN)
        return
    typer.secho(f"Changements prévus pour le lab {plan.lab}", bold=True)
    for c in changements:
        couleur = typer.colors.GREEN if c.possible else typer.colors.RED
        typer.secho(f"  {'~' if c.possible else 'x'} {c.cible} : {c.resume}", fg=couleur)
        for action in c.actions:
            typer.echo(f"      - {action}")
        if not c.possible:
            typer.echo(f"      non pris en charge : {c.raison}")
    bloquants = [c for c in changements if not c.possible]
    typer.echo("")
    if bloquants:
        typer.secho(f"{len(bloquants)} changement(s) non pris en charge : à retirer du fichier avant d'appliquer.",
                    fg=typer.colors.RED)
    else:
        typer.echo(f"{len(changements)} changement(s) applicable(s). Rien n'a été modifié.")


@lab_app.command("appliquer")
def lab_appliquer(
    fichier: Path = typer.Argument(..., exists=True, readable=True, help="Fichier de topologie modifié"),
    oui: bool = typer.Option(False, "--oui", help="Ne pas demander de confirmation"),
) -> None:
    """Applique le fichier modifié au lab déployé : instantané, changements, vérification, retour arrière si échec."""
    from vforge import lab as labs
    from vforge import modifications
    from vforge.vmware import ErreurVMware

    params, journal = _contexte()
    topo, plan = _plan_valide(fichier, params)
    etat = labs.lire_etat(params, plan.lab)
    if "plan" not in etat:
        _erreur(f"Le lab {plan.lab} n'a pas de plan mémorisé : le redéployer une fois (detruire, puis deployer).")
    changements = modifications.comparer(etat["plan"], plan)
    if not changements:
        typer.secho(f"Aucun changement : le lab {plan.lab} correspond déjà au fichier.", fg=typer.colors.GREEN)
        return
    for c in changements:
        typer.secho(f"  {'~' if c.possible else 'x'} {c.cible} : {c.resume}",
                    fg=typer.colors.GREEN if c.possible else typer.colors.RED)
    if any(not c.possible for c in changements):
        _erreur("Des changements ne sont pas pris en charge : voir « vforge lab plan-modif » pour le détail.")
    if not oui:
        typer.confirm(f"Appliquer ces {len(changements)} changement(s) au lab {plan.lab} ?", abort=True)
    suivre = _suivi(params, f"modification-{plan.lab}")
    debut = time.monotonic()
    try:
        nombre = modifications.appliquer(params, journal, plan, fichier, _maitre(), topo.mode == "examen",
                                         afficher=suivre)
    except (labs.ErreurLab, ErreurVMware, ErreurCoffre) as exc:
        journal.error("Lab %s : modification annulée : %s", plan.lab, exc)
        _erreur(exc)
    journal.info("Lab %s : %d changement(s) appliqué(s)", plan.lab, nombre)
    typer.secho(f"{nombre} changement(s) appliqué(s) et vérifié(s) en {(time.monotonic() - debut) / 60:.0f} min.",
                fg=typer.colors.GREEN)


@lab_app.command("instantane")
def lab_instantane(
    lab: str = typer.Argument(..., help="Nom du lab, par exemple essai-web"),
    nom: str = typer.Argument("initial", help="Nom de l'instantané (minuscules, chiffres, tirets)"),
) -> None:
    """Prend un instantané de tout le lab (mémoire des VM allumées comprise) pour y revenir en une minute."""
    from vforge import lab as labs
    from vforge.vmware import ErreurVMware

    params, journal = _contexte()
    typer.secho(f"Instantané « {nom} » du lab {lab}", bold=True)
    try:
        duree = labs.instantane(params, lab, nom, afficher=typer.echo)
    except (labs.ErreurLab, ErreurVMware) as exc:
        _erreur(exc)
    journal.info("Lab %s : instantané %s pris en %.0f s", lab, nom, duree)
    typer.secho(f"Instantané « {nom} » pris en {duree:.0f} s. Retour : vforge lab restaurer {lab} {nom}",
                fg=typer.colors.GREEN)


@lab_app.command("restaurer")
def lab_restaurer(
    lab: str = typer.Argument(..., help="Nom du lab, par exemple essai-web"),
    nom: str = typer.Argument("initial", help="Nom de l'instantané"),
) -> None:
    """Remet tout le lab dans l'état d'un instantané (machines et rôles déployés)."""
    from vforge import lab as labs
    from vforge.vmware import ErreurVMware

    params, journal = _contexte()
    typer.secho(f"Retour du lab {lab} à l'instantané « {nom} »", bold=True)
    try:
        duree = labs.restaurer(params, lab, nom, afficher=typer.echo)
    except (labs.ErreurLab, ErreurVMware) as exc:
        _erreur(exc)
    journal.info("Lab %s : instantané %s restauré en %.0f s", lab, nom, duree)
    typer.secho(f"Lab {lab} revenu à « {nom} » en {duree:.0f} s.", fg=typer.colors.GREEN)


@lab_app.command("instantanes")
def lab_instantanes(lab: str = typer.Argument(..., help="Nom du lab, par exemple essai-web")) -> None:
    """Liste les instantanés d'un lab."""
    from vforge import lab as labs

    params, _ = _contexte()
    instantanes = labs.lire_etat(params, lab).get("instantanes", {})
    if not instantanes:
        typer.echo(f"Aucun instantané pour le lab {lab}. Créer : vforge lab instantane {lab} [nom]")
        return
    for nom, donnees in instantanes.items():
        typer.echo(f"  {nom:<30} pris le {donnees['date'].replace('T', ' à ')}")


@lab_app.command("supprimer-instantane")
def lab_supprimer_instantane(
    lab: str = typer.Argument(..., help="Nom du lab"),
    nom: str = typer.Argument(..., help="Nom de l'instantané à supprimer"),
) -> None:
    """Supprime un instantané (libère la place qu'il occupe ; les machines ne changent pas)."""
    from vforge import lab as labs
    from vforge.vmware import ErreurVMware

    params, journal = _contexte()
    try:
        labs.supprimer_instantane(params, lab, nom, afficher=typer.echo)
    except (labs.ErreurLab, ErreurVMware) as exc:
        _erreur(exc)
    journal.info("Lab %s : instantané %s supprimé", lab, nom)
    typer.secho(f"Instantané « {nom} » supprimé.", fg=typer.colors.GREEN)


@lab_app.command("detruire")
def lab_detruire(
    lab: str = typer.Argument(..., help="Nom du lab, par exemple tp-ad-glpi"),
    oui: bool = typer.Option(False, "--oui", help="Ne pas demander de confirmation"),
) -> None:
    """Éteint et supprime toutes les machines d'un lab (les modèles ne sont pas touchés)."""
    from vforge import lab as labs
    from vforge.vmware import ErreurVMware

    params, journal = _contexte()
    machines = labs.lire_etat(params, lab)["machines"]
    if not machines and not labs.dossier_lab(params, lab).exists():
        typer.echo(f"Aucun lab {lab} à détruire.")
        return
    if not oui:
        typer.echo(f"Machines supprimées définitivement : {', '.join(machines) or 'aucune'}")
        typer.confirm(f"Détruire le lab {lab} ?", abort=True)
    try:
        nombre = labs.detruire(params, journal, lab, maitre=_maitre(), afficher=typer.echo)
    except (ErreurVMware, ErreurCoffre) as exc:
        _erreur(exc)
    typer.secho(f"Lab {lab} détruit ({nombre} machine(s)).", fg=typer.colors.GREEN)


@lab_app.command("verifier")
def lab_verifier(fichier: Path = typer.Argument(..., exists=True, readable=True, help="Fichier de topologie YAML")) -> None:
    """Vérifie le cloisonnement : pings depuis chaque machine, comparés à la politique attendue."""
    from vforge import lab as labs

    params, journal = _contexte()
    _, plan = _plan_valide(fichier, params)
    maitre = _maitre()
    typer.secho(f"Vérification du lab {plan.lab} (politique « base »)", bold=True)
    try:
        resultats = labs.verifier(params, plan, maitre, afficher=_suivi(params, f"verification-{plan.lab}"))
    except ErreurCoffre as exc:
        _erreur(exc)
    ecarts = [r for r in resultats if r["obtenu"] != r["attendu"]]
    journal.info("Vérification du lab %s : %d test(s), %d écart(s)", plan.lab, len(resultats), len(ecarts))
    if ecarts:
        typer.secho(f"{len(ecarts)} écart(s) sur {len(resultats)} test(s).", fg=typer.colors.RED, bold=True)
        raise typer.Exit(code=1)
    typer.secho(f"Cloisonnement conforme : {len(resultats)} test(s) sur {len(resultats)}.", fg=typer.colors.GREEN, bold=True)


if __name__ == "__main__":
    app()
