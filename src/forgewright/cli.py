"""Ligne de commande de ForgeWright."""

import os
from pathlib import Path
import sys
import time

import typer

from forgewright import __version__
from forgewright.coffre import Coffre, ErreurCoffre, generer_mot_de_passe
from forgewright.config import Parametres
from forgewright.journal import obtenir_journal
from forgewright import depot, diagnostic, modeles
from forgewright.topologie import charger, resoudre
from forgewright import horloge

ENTREE_MAITRE = "FORGEWRIGHT_MAITRE_ENTREE"   # mot de passe maître lu sur l'entrée standard (interface web)


def _topologie(valeur: Path | None) -> Path | None:
    """Fichier de topologie existant, ou exemple livré du même nom (voir topologie.resoudre)."""
    if valeur is None:
        return None
    chemin = resoudre(valeur)
    if not chemin.is_file():
        raise typer.BadParameter(f"fichier introuvable : {valeur} (ni fichier, ni exemple livré de ce nom ; "
                                 f"liste des exemples : forgewright exemples)")
    return chemin

app = typer.Typer(help="ForgeWright : déploiement automatisé de labs réseau.", no_args_is_help=True)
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
entrainement_app = typer.Typer(help="S'entraîner à l'épreuve E6 sur un lab déployé (sujets, pannes, recette).",
                               no_args_is_help=True)
app.add_typer(entrainement_app, name="entrainement")
proxmox_app = typer.Typer(help="Piloter l'hôte Proxmox VE d'un lab par son API (jeton du coffre).",
                          no_args_is_help=True)
app.add_typer(proxmox_app, name="proxmox")
virtualbox_app = typer.Typer(help="Oracle VirtualBox : vérifier l'installation, construire et tester les modèles.",
                             no_args_is_help=True)
app.add_typer(virtualbox_app, name="virtualbox")


def _contexte():
    params = Parametres.charger()
    return params, obtenir_journal(params)


@app.command()
def version() -> None:
    """Affiche la version de ForgeWright."""
    typer.echo(f"ForgeWright {__version__}")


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
        etat = "ok" if chemin.exists() else "absent (lancer « forgewright init »)"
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
def valider(fichier: Path = typer.Argument(..., callback=_topologie, help="Fichier de topologie YAML")) -> None:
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
        vlan = topo.zones[m.zone].vlan if m.zone in topo.zones else "-"
        typer.echo(f"{m.nom:<16}{m.zone:<10}{vlan:<6}{topo.adresse(m):<16}{details}")


def _maitre(confirmer: bool = False) -> str:
    if os.environ.get(ENTREE_MAITRE) == "1":
        # Commande lancée par l'interface web : le mot de passe arrive par l'entrée standard (un tube entre les deux
        # processus), jamais par la ligne de commande, une variable d'environnement ou un fichier.
        return sys.stdin.readline().rstrip("\r\n")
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
    from forgewright import sante
    from forgewright.vmware import ErreurVMware

    params, journal = _contexte()
    try:
        nombre = sante.nettoyer_essais(params, journal, afficher=typer.echo)
    except ErreurVMware as exc:
        _erreur(exc)
    typer.secho(f"{nombre} clone(s) d'essai supprimé(s)." if nombre else "Aucun clone d'essai.",
                fg=typer.colors.GREEN)


@app.command("espace")
def espace_commande(
    liberer: bool = typer.Option(False, "--liberer", help="Faire le ménage sûr (sinon simple bilan)"),
    oui: bool = typer.Option(False, "--oui", help="Ne pas demander de confirmation"),
) -> None:
    """Montre ce qui occupe le disque (modèles, labs, dépôt, journaux) et libère ce qui ne sert plus."""
    from forgewright import espace
    from forgewright.vmware import ErreurVMware, VMware

    params, journal = _contexte()
    try:
        en_marche = {str(v).lower() for v in VMware().en_marche()}
    except ErreurVMware:
        en_marche = set()
    resultat = espace.bilan(params, en_marche)
    go = lambda octets: f"{octets / 1024**3:6.1f} Go"
    categorie = ""
    for l in resultat["lignes"]:
        if l["categorie"] != categorie:
            categorie = l["categorie"]
            typer.secho(categorie, bold=True)
        recup = f"  dont {l['recuperable'] / 1024**3:.1f} Go récupérables" if l["recuperable"] else ""
        typer.echo(f"  {l['nom']:<24}{go(l['taille'])}  {l['detail']}{recup}")
        if l["action"]:
            typer.echo(f"  {'':<24}          -> {l['action']}")
    typer.secho(f"Total ForgeWright : {go(resultat['total']).strip()}, dont {go(resultat['recuperable']).strip()} "
                f"récupérables sans rien casser. Disque : {go(resultat['disque_libre']).strip()} libres sur "
                f"{go(resultat['disque_total']).strip()}.", bold=True)
    detruisables = [l for l in resultat["lignes"] if l.get("detruire")]
    if detruisables:
        typer.echo("Un lab terminé peut être supprimé entièrement (les modèles restent) : "
                   + ", ".join(l["detruire"] for l in detruisables[:3]) + (" ..." if len(detruisables) > 3 else ""))
    if not liberer:
        if resultat["recuperable"]:
            typer.echo("Pour récupérer cette place : forgewright espace --liberer")
        return
    if not oui:
        typer.confirm("Supprimer les anciennes versions de modèles, les ISO retéléchargeables, les vieux journaux, "
                      "et éteindre proprement les labs suspendus ?", abort=True)
    try:
        libere = espace.liberer(params, journal, afficher=typer.echo)
    except ErreurVMware as exc:
        _erreur(exc)
    typer.secho(f"Ménage terminé : {libere / 1024**3:.1f} Go libérés.", fg=typer.colors.GREEN)


@app.command("ssh")
def ssh_executer(
    ip: str = typer.Argument(..., help="Adresse IP de la VM"),
    commande: str = typer.Argument(..., help="Commande à exécuter (PowerShell sur Windows)"),
    utilisateur: str = typer.Option("forgewright", "--utilisateur", "-u", help="Compte (Administrateur sur Windows)"),
) -> None:
    """Exécute une commande sur une VM avec la clé SSH du coffre (diagnostic)."""
    from forgewright import sante
    from forgewright.modeles import SECRET_CLE_SSH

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
        from forgewright import paquets
        etat = paquets.etat(params, modele)
        typer.echo(f"  état : {etat['etat']}")
        for dossier in etat["pretes"]:
            typer.echo(f"  version {dossier.name} prête ({paquets.taille(dossier) / 1024**3:.1f} Go)")
        for dossier in etat["paquets"]:
            typer.echo(f"  version {dossier.name} compressée ({paquets.taille(dossier) / 1024**3:.1f} Go)")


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


@modele_app.command("empaqueter")
def modele_empaqueter(
    nom: str = typer.Argument(None, help="Nom du modèle (tous les modèles prêts si rien n'est indiqué)"),
) -> None:
    """Crée le paquet compressé d'un modèle en gardant sa forme prête (partage, essai ; sinon : compresser)."""
    from forgewright import paquets

    params, journal = _contexte()
    try:
        choisis = [modeles.obtenir(nom)] if nom else [m for m in modeles.CATALOGUE.values()
                                                     if modeles.versions(params, m)]
        for modele in choisis:
            paquets.empaqueter(params, journal, modele, afficher=typer.echo)
            paquets.nettoyer_anciens(params, journal, modele, afficher=typer.echo)
    except (modeles.ErreurModele, paquets.ErreurPaquet) as exc:
        _erreur(exc)
    typer.secho("Paquets à jour.", fg=typer.colors.GREEN)


@modele_app.command("fiche")
def modele_fiche(nom: str = typer.Argument(..., help="Nom du modèle, par exemple win11")) -> None:
    """Fiche du modèle compressé : système, construction, réglages imposés, logiciels, disque, licence."""
    from forgewright import paquets

    params, _ = _contexte()
    try:
        modele = modeles.obtenir(nom)
    except modeles.ErreurModele as exc:
        _erreur(exc)
    disponibles = paquets.paquets(params, modele)
    if not disponibles:
        _erreur(f"Pas de paquet pour {nom} : forgewright modele empaqueter {nom}")
    f = paquets.lire_fiche(disponibles[-1])
    disque = f["disque"]
    typer.secho(f"{f['modele']} - {f['description']}", bold=True)
    lignes = [
        ("Version", f"{f['version']} (construite le {f['construit_le'].replace('T', ' à ')}, "
                    f"en {f['duree_construction_minutes']} min)"),
        ("ISO d'origine", f"{f['iso']}"),
        ("Compte", f["compte"]),
        ("Matériel", f"{f['materiel']['memoire_mo']} Mo, {f['materiel']['processeurs']} vCPU, "
                     f"micrologiciel {f['materiel']['micrologiciel']}"),
        ("Disque", f"{disque['taille_paquet'] / 1024**3:.1f} Go compressé, {disque['taille_decompresse'] / 1024**3:.1f} "
                   f"Go décompressé ({1 - disque['taille_paquet'] / max(1, disque['taille_decompresse']):.0%} en moins)"),
        ("Empreinte SHA-256", disque["sha256"]),
        ("Licence", f["licence"]),
        ("Compressé le", f["empaquete_le"].replace("T", " à ")),
    ]
    for libelle, valeur in lignes:
        typer.echo(f"  {libelle:<18}: {valeur}")
    typer.echo("  Réglages imposés :")
    for reglage in f["reglages_imposes"]:
        typer.echo(f"    - {reglage}")
    typer.echo("  Logiciels inclus :")
    for logiciel in f["logiciels_inclus"]:
        typer.echo(f"    - {logiciel}")


@modele_app.command("compresser")
def modele_compresser(
    nom: str = typer.Argument(None, help="Nom du modèle (tous les modèles si rien n'est indiqué)"),
    jours: int = typer.Option(0, "--jours", help="Seulement les modèles inutilisés depuis ce nombre de jours"),
    appliquer: bool = typer.Option(False, "--appliquer", help="Compresser vraiment (sinon simple aperçu)"),
) -> None:
    """Un seul exemplaire par modèle : compresse ceux qu'aucun lab n'utilise, supprime les paquets en double."""
    from forgewright import paquets

    params, journal = _contexte()
    if nom:
        try:
            modeles.obtenir(nom)
        except modeles.ErreurModele as exc:
            _erreur(exc)
    try:
        total = paquets.compresser(params, journal, jours=jours, appliquer=appliquer, nom=nom or "",
                                   afficher=typer.echo)
    except paquets.ErreurPaquet as exc:
        _erreur(exc)
    if not total:
        typer.secho("Rien à compresser (modèles utilisés par des labs).", fg=typer.colors.GREEN)
    elif appliquer:
        typer.secho(f"{total / 1024**3:.1f} Go libérés. Les modèles compressés seront décompressés au prochain "
                    "déploiement.", fg=typer.colors.GREEN)
    else:
        typer.echo(f"Total récupérable : environ {total / 1024**3:.1f} Go. Aperçu seulement : relancer avec --appliquer.")


@modele_app.command("decompresser")
def modele_decompresser(nom: str = typer.Argument(..., help="Nom du modèle, par exemple win11")) -> None:
    """Remet un modèle compressé à l'état prêt (fait automatiquement au déploiement d'un lab)."""
    from forgewright import paquets

    params, journal = _contexte()
    try:
        version = paquets.version_prete(params, journal, modeles.obtenir(nom), afficher=typer.echo)
    except (modeles.ErreurModele, paquets.ErreurPaquet) as exc:
        _erreur(exc)
    if version is None:
        _erreur(f"Ni version prête ni paquet pour {nom} : forgewright modele preparer {nom}")
    typer.secho(f"Modèle {nom} prêt : {version}", fg=typer.colors.GREEN)


@modele_app.command("tester")
def modele_tester(
    nom: str = typer.Argument(..., help="Nom du modèle, par exemple debian13"),
    garder: bool = typer.Option(False, "--garder", help="Garder le clone d'essai après le test"),
) -> None:
    """Teste la dernière version d'un modèle sur un clone lié jetable."""
    from paramiko import SSHException

    from forgewright import sante
    from forgewright.vmware import ErreurVMware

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

    Le mot de passe maître est demandé une seule fois, le PC et son écran restent allumés
    pendant le travail (couvercle ouvert), et un bilan est écrit dans C:\\ForgeWright\\journaux à la fin.
    Compter environ 1 h pour les quatre modèles.
    """
    from forgewright import enchainement, sante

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


@app.command("web")
def web(
    port: int = typer.Option(0, "--port", help="Port local (0 : un port libre est choisi)"),
    ouvrir: bool = typer.Option(True, "--ouvrir/--sans-ouvrir", help="Ouvrir la fenêtre de l'interface"),
    navigateur: bool = typer.Option(False, "--navigateur", help="Onglet du navigateur plutôt qu'une fenêtre d'application"),
) -> None:
    """Interface de ForgeWright : création guidée d'infrastructures, déploiement, gestion des VM, modèles."""
    import webbrowser

    from forgewright import fenetre
    from forgewright.web import Interface

    params, journal = _contexte()
    params.initialiser()   # premier lancement depuis le raccourci : dossiers de données créés sans commande
    deja = fenetre.deja_lancee(params.racine)
    if deja and deja[1] != __version__:   # mise à jour faite pendant que l'ancienne version tournait encore
        if fenetre.fermer(deja[0]):
            typer.echo(f"Ancienne version ({deja[1]}) fermée.")
            deja = None
        else:
            typer.secho(f"Nouvelle version installée ({__version__}), mais l'ancienne ({deja[1]}) termine une tâche : "
                        "ferme-la avec « Quitter » quand elle a fini, puis relance ForgeWright.", fg=typer.colors.YELLOW)
    if deja:   # double-clic alors que l'interface tourne déjà : sa fenêtre est rouverte
        deja = deja[0]
        if ouvrir:
            webbrowser.open(deja) if navigateur else fenetre.ouvrir(deja)
        typer.echo("ForgeWright est déjà ouvert : fenêtre rouverte.")
        return
    interface = Interface(params, port)
    fenetre.noter(params.racine, interface.port, interface.jeton)
    interface.surveiller_inactivite()
    journal.info("Interface web ouverte sur le port %s (127.0.0.1 seulement)", interface.port)
    typer.secho("Interface de ForgeWright (accessible depuis ce PC seulement)", bold=True)
    typer.echo(f"  {interface.adresse}")
    typer.echo("  Bouton « Quitter » de la page ou Ctrl+C pour arrêter ; arrêt automatique 5 min après la "
               "fermeture de la fenêtre si aucune tâche ne tourne.")
    if ouvrir:
        webbrowser.open(interface.adresse) if navigateur else fenetre.ouvrir(interface.adresse)
    try:
        interface.serveur.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        interface.serveur.server_close()
        fenetre.oublier(params.racine)
        journal.info("Interface web arrêtée")
        typer.echo("Interface arrêtée.")


@app.command("raccourci")
def raccourci(
    bureau: bool = typer.Option(False, "--bureau", help="Ajouter aussi un raccourci sur le Bureau (Windows)"),
    retirer: bool = typer.Option(False, "--retirer", help="Retirer les raccourcis"),
) -> None:
    """Ajoute ForgeWright au menu Démarrer (Windows) ou aux applications (Linux) : un clic ouvre l'interface."""
    from forgewright import raccourcis

    try:
        chemins = raccourcis.retirer() if retirer else raccourcis.creer(bureau=bureau)
    except raccourcis.ErreurRaccourci as exc:
        _erreur(exc)
    for chemin in chemins:
        typer.echo(f"  {'retiré' if retirer else 'créé'} : {chemin}")
    if not retirer:
        typer.secho("ForgeWright est dans vos applications : cherchez « ForgeWright » dans le menu.",
                    fg=typer.colors.GREEN)


@app.command("exemples")
def exemples(copier: str = typer.Option("", "--copier", help="Recopie cet exemple dans le dossier infras pour le modifier")) -> None:
    """Liste les infrastructures d'exemple livrées, ou en recopie une pour l'adapter."""
    from forgewright import catalogue

    params = Parametres.charger()
    if copier:
        try:
            infra = catalogue.trouver(params, Path(copier).stem)
        except ValueError as exc:
            _erreur(exc)
        if infra.origine == "perso":
            typer.echo(f"Déjà dans vos infrastructures : {infra.fichier}")
            return
        typer.secho(f"Copié : {catalogue.copier_infra(params, infra)}", fg=typer.colors.GREEN)
        return
    for infra in catalogue.infras(params):
        marque = "  (mon infra)" if infra.origine == "perso" else ""
        typer.secho(f"{infra.nom}{marque}", bold=True)
        if infra.description:
            typer.echo(f"  {infra.description[:150]}")
    typer.echo(f"\nVos fichiers : {catalogue.dossier_infras(params)} ; déploiement : forgewright lab deployer <nom>")


@app.command("ecran")
def ecran() -> None:
    """Capture l'écran des VM en cours de construction (sans interface) dans les journaux."""
    from datetime import datetime

    from forgewright.vnc import ClientVNC, ErreurVNC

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
def lab_plan(fichier: Path = typer.Argument(..., callback=_topologie, help="Fichier de topologie YAML")) -> None:
    """Montre ce que le déploiement du lab va créer, sans rien toucher."""
    from forgewright import plan as plans

    params, journal = _contexte()
    topo, resultat = _plan_valide(fichier, params)
    journal.info("Plan du lab %s : %d VM, %.1f Go", topo.lab, len(resultat.vms), resultat.memoire_totale / 1024)
    for ligne in plans.decrire(resultat):
        couleur = typer.colors.YELLOW if ligne.startswith("  !") else None
        typer.secho(ligne, fg=couleur, bold=ligne.startswith("Lab "))


def _suivi(params, nom: str):
    """Affichage à l'écran doublé d'un journal horodaté dans C:\\ForgeWright\\journaux (lisible à distance)."""
    from datetime import datetime

    params.journaux.mkdir(parents=True, exist_ok=True)
    chemin = params.journaux / f"{nom}-{datetime.now():%Y%m%d-%H%M}.log"

    def afficher(ligne: str) -> None:
        typer.echo(ligne)
        with chemin.open("a", encoding="utf-8") as fichier:
            fichier.write(f"{datetime.now():%H:%M:%S} {ligne}\n")
    return afficher


def _ranger_bibliotheque(params) -> dict | None:
    """Range les VM des labs dans la bibliothèque de Workstation (dossier ForgeWright, un sous-dossier par lab).
    Ne fait jamais échouer la commande : c'est un confort d'affichage."""
    from forgewright import bibliotheque

    try:
        bilan = bibliotheque.synchroniser(bibliotheque.labs_existants(params), params.labs)
    except OSError as exc:
        typer.secho(f"Bibliothèque de Workstation non mise à jour : {exc}", fg=typer.colors.YELLOW)
        return None
    if bilan["reporte"]:
        typer.echo("Bibliothèque de Workstation : à mettre à jour Workstation fermé "
                   "(fermer Workstation puis : forgewright lab bibliotheque).")
        return bilan
    changements = [f"+ {n}" for n in bilan["ajoutees"]] + [f"> {n}" for n in bilan["deplacees"]] \
        + [f"- {n}" for n in bilan["retirees"]]
    if changements:
        typer.echo("Bibliothèque de Workstation (dossier ForgeWright) : " + ", ".join(changements))
    return bilan


def _plan_valide(fichier: Path, params):
    from forgewright import plan as plans

    topo, erreurs = charger(fichier)
    if erreurs:
        typer.secho(f"{len(erreurs)} erreur(s) dans {fichier.name} :", fg=typer.colors.RED, bold=True)
        for erreur in erreurs:
            typer.echo(f"  - {erreur}")
        raise typer.Exit(code=1)
    construits = {m.nom for m in modeles.CATALOGUE.values() if modeles.disponible(params, m)}
    return topo, plans.planifier(topo, construits)


@lab_app.command("deployer")
def lab_deployer(fichier: Path = typer.Argument(..., callback=_topologie, help="Fichier de topologie YAML"), depart: bool = typer.Option(False, "--depart", help="Prendre ensuite un point de départ (projet revenir)")) -> None:
    """Crée les machines du lab (seulement celles qui manquent) et attend qu'elles soient prêtes."""
    from forgewright import lab as labs
    from forgewright.vmware import ErreurVMware

    params, journal = _contexte()
    topo, plan = _plan_valide(fichier, params)
    maitre = _maitre()
    typer.secho(f"Déploiement du lab {plan.lab}", bold=True)
    suivre = _suivi(params, f"deploiement-{plan.lab}")
    debut = horloge.secondes()
    try:
        labs.deployer(params, journal, plan, fichier, maitre, examen=topo.mode == "examen", afficher=suivre)
        mot_de_passe = labs.mot_de_passe_lab(params, maitre, plan.lab, topo.mode == "examen")
    except (labs.ErreurLab, ErreurVMware, ErreurCoffre) as exc:
        suivre(f"ÉCHEC : {exc}")
        _erreur(exc)
    suivre(f"Lab {plan.lab} prêt en {(horloge.secondes() - debut) / 60:.0f} min.")
    _ranger_bibliotheque(params)
    _apres_creation(params, "vmware", plan.lab, depart, suivre)
    if topo.mode == "examen":
        typer.echo(f"Mot de passe des comptes administrateur (console) : {mot_de_passe}")
    else:
        typer.echo(f"Mot de passe des comptes administrateur : forgewright coffre lire {labs.secret_admin(plan.lab)}")


@lab_app.command("etat")
def lab_etat(lab: str = typer.Argument(..., help="Nom du lab, par exemple tp-ad-glpi")) -> None:
    """Affiche les machines d'un lab déployé et leur état."""
    from forgewright import lab as labs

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
    fichier: Path = typer.Argument(..., callback=_topologie, help="Fichier de topologie YAML"),
    machine: str = typer.Argument("", help="Nom d'une machine (toutes si absent)"),
    secrets: bool = typer.Option(False, "--secrets", help="Afficher les mots de passe (demande le mot de passe maître)"),
    sortie: Path | None = typer.Option(None, "--sortie", help="Écrire les fiches en Markdown, sans aucun mot de passe"),
) -> None:
    """Fiche de chaque machine : adresses, services, comptes d'accès et flux ouverts sur le pare-feu."""
    from forgewright import fiche as fiches_vm
    from forgewright import lab as labs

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


@entrainement_app.command("procedure")
def entrainement_procedure(
    lab: str = typer.Argument(..., help="Nom du lab"),
    sujet: str = typer.Option("", "--sujet", help="Sujet à étudier sans exercice en cours (avec --topologie)"),
    topologie: Path | None = typer.Option(None, "--topologie", help="Topologie YAML, si aucun exercice n'est en cours"),
    ouvrir: bool = typer.Option(True, "--ouvrir/--sans-ouvrir", help="Ouvrir la procédure dans l'éditeur par défaut"),
) -> None:
    """Mode opératoire de l'exercice en cours (notions, schéma, commandes expliquées), avec les valeurs du lab."""
    import os

    from forgewright import entrainement as ent
    from forgewright import lab as labs

    params, journal = _contexte()
    session = ent.lire_session(params, lab)
    if session:
        if session.get("examen"):
            _erreur("Exercice en mode examen : pas de procédure ForgeWright, seulement tes notes personnelles.")
        _, plan = _plan_valide(Path(session["topologie"]), params)
        identifiant = session["sujet"]
    else:
        if not (sujet and topologie):
            _erreur(f"Aucun exercice en cours sur {lab}. Pour étudier un sujet : "
                    f"forgewright entrainement procedure {lab} --sujet <id> --topologie <fichier.yml>")
        _, plan = _plan_valide(topologie, params)
        identifiant = sujet
    try:
        texte = ent.procedure(identifiant, ent.contexte(plan))
    except ent.ErreurEntrainement as exc:
        _erreur(exc)
    dossier = labs.dossier_lab(params, lab) / "entrainement"
    dossier.mkdir(parents=True, exist_ok=True)
    chemin = dossier / f"procedure-{identifiant}.md"
    chemin.write_text(texte, encoding="utf-8")
    journal.info("Procédure du sujet %s affichée pour %s", identifiant, lab)
    typer.echo(f"Procédure : {chemin}")
    if ouvrir and hasattr(os, "startfile"):
        os.startfile(chemin)  # noqa: S606 (fichier écrit par ForgeWright)


@lab_app.command("console")
def lab_console(
    lab: str = typer.Argument(..., help="Nom du lab"),
    machine: str = typer.Argument(..., help="Nom de la machine (ex. SRV-GLPI)"),
) -> None:
    """Ouvre la console de la machine dans VMware Workstation (sans chercher son fichier .vmx)."""
    import os
    import subprocess

    from forgewright.processus import SANS_FENETRE

    from forgewright import lab as labs

    params, _ = _contexte()
    machines = labs.lire_etat(params, lab).get("machines", {})
    nom = next((n for n in machines if n.upper() == machine.upper()), None)
    if not nom:
        _erreur(f"Machine {machine} absente du lab {lab} : {', '.join(machines) or 'lab non déployé'}")
    vmx = Path(machines[nom]["vmx"])
    if hasattr(os, "startfile"):
        os.startfile(vmx)  # noqa: S606 (.vmx associé à VMware Workstation)
    else:
        subprocess.Popen(["vmware", str(vmx)], **SANS_FENETRE)  # noqa: S603,S607
    from forgewright.modeles import CATALOGUE

    modele = CATALOGUE.get(machines[nom].get("modele", ""))
    windows = modele is not None and modele.systeme == "windows"
    typer.echo(f"Console de {nom} ouverte dans VMware Workstation. Clique dans l'écran, puis appuie sur Entrée.")
    typer.echo("Compte : " + ("<NETBIOS>\\Administrateur" if windows else "forgewright") +
               ", mot de passe du lab (forgewright lab fiche <topologie> " + nom + " --secrets).")


@lab_app.command("acces")
def lab_acces(fichier: Path = typer.Argument(..., callback=_topologie, help="Fichier de topologie YAML")) -> None:
    """Indique comment ouvrir depuis ce PC les services publiés en HTTPS (rien n'est modifié sur le PC)."""
    from forgewright import lab as labs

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
    typer.echo(f"   Add-Content -Path $env:SystemRoot\\System32\\drivers\\etc\\hosts -Value \"{infos['adresse']} {noms}  # forgewright {plan.lab}\"")
    typer.echo("   Retrait :")
    # Réécriture en une opération .NET : Set-Content échoue parfois (« Le flux ne peut pas être lu »)
    # quand Windows garde le fichier hosts ouvert un instant.
    typer.echo(f"   $h = \"$env:SystemRoot\\System32\\drivers\\etc\\hosts\"; "
               f"[System.IO.File]::WriteAllLines($h, [string[]]@(Get-Content $h | "
               f"Where-Object {{ $_ -notmatch '# forgewright {plan.lab}$' }}))")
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
    from forgewright import lab as labs

    params, _ = _contexte()
    typer.secho(f"Diagnostic de {machine} (lab {lab})", bold=True)
    try:
        fichiers = labs.diagnostic(params, lab, machine, _maitre(), afficher=_suivi(params, f"diagnostic-{lab}"))
    except (labs.ErreurLab, ErreurCoffre) as exc:
        _erreur(exc)
    if fichiers:
        typer.secho(f"{len(fichiers)} fichier(s) récupéré(s).", fg=typer.colors.GREEN)


@lab_app.command("plan-modif")
def lab_plan_modif(fichier: Path = typer.Argument(..., callback=_topologie, help="Fichier de topologie modifié")) -> None:
    """Montre ce qui changerait dans le lab déployé si on appliquait le fichier modifié (rien n'est touché)."""
    from forgewright import lab as labs
    from forgewright.modifications import comparer

    params, _ = _contexte()
    _, plan = _plan_valide(fichier, params)
    etat = labs.lire_etat(params, plan.lab)
    if not etat["machines"]:
        _erreur(f"Le lab {plan.lab} n'est pas déployé : forgewright lab deployer {fichier}")
    if "plan" not in etat:
        _erreur(f"Le lab {plan.lab} a été déployé par une version de ForgeWright qui ne gardait pas son plan : "
                "le redéployer une fois (forgewright lab detruire, puis forgewright lab deployer).")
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
    fichier: Path = typer.Argument(..., callback=_topologie, help="Fichier de topologie modifié"),
    oui: bool = typer.Option(False, "--oui", help="Ne pas demander de confirmation"),
    depart: bool = typer.Option(False, "--depart", help="Refaire ensuite le point de départ (projet revenir)"),
) -> None:
    """Applique le fichier modifié au lab déployé : instantané, changements, vérification, retour arrière si échec."""
    from forgewright import lab as labs
    from forgewright import modifications
    from forgewright.vmware import ErreurVMware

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
        _erreur("Des changements ne sont pas pris en charge : voir « forgewright lab plan-modif » pour le détail.")
    if not oui:
        typer.confirm(f"Appliquer ces {len(changements)} changement(s) au lab {plan.lab} ?", abort=True)
    suivre = _suivi(params, f"modification-{plan.lab}")
    debut = horloge.secondes()
    try:
        nombre = modifications.appliquer(params, journal, plan, fichier, _maitre(), topo.mode == "examen",
                                         afficher=suivre)
    except (labs.ErreurLab, ErreurVMware, ErreurCoffre) as exc:
        journal.error("Lab %s : modification annulée : %s", plan.lab, exc)
        _erreur(exc)
    journal.info("Lab %s : %d changement(s) appliqué(s)", plan.lab, nombre)
    _apres_creation(params, "vmware", plan.lab, depart, suivre)
    typer.secho(f"{nombre} changement(s) appliqué(s) et vérifié(s) en {(horloge.secondes() - debut) / 60:.0f} min.",
                fg=typer.colors.GREEN)


@lab_app.command("instantane")
def lab_instantane(
    lab: str = typer.Argument(..., help="Nom du lab, par exemple essai-web"),
    nom: str = typer.Argument("initial", help="Nom de l'instantané (minuscules, chiffres, tirets)"),
) -> None:
    """Prend un instantané de tout le lab (mémoire des VM allumées comprise) pour y revenir en une minute."""
    from forgewright import lab as labs
    from forgewright.vmware import ErreurVMware

    params, journal = _contexte()
    typer.secho(f"Instantané « {nom} » du lab {lab}", bold=True)
    try:
        duree = labs.instantane(params, lab, nom, afficher=typer.echo)
    except (labs.ErreurLab, ErreurVMware) as exc:
        _erreur(exc)
    journal.info("Lab %s : instantané %s pris en %.0f s", lab, nom, duree)
    typer.secho(f"Instantané « {nom} » pris en {duree:.0f} s. Retour : forgewright lab restaurer {lab} {nom}",
                fg=typer.colors.GREEN)


@lab_app.command("restaurer")
def lab_restaurer(
    lab: str = typer.Argument(..., help="Nom du lab, par exemple essai-web"),
    nom: str = typer.Argument("initial", help="Nom de l'instantané"),
) -> None:
    """Remet tout le lab dans l'état d'un instantané (machines et rôles déployés)."""
    from forgewright import lab as labs
    from forgewright.vmware import ErreurVMware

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
    from forgewright import lab as labs

    params, _ = _contexte()
    instantanes = labs.lire_etat(params, lab).get("instantanes", {})
    if not instantanes:
        typer.echo(f"Aucun instantané pour le lab {lab}. Créer : forgewright lab instantane {lab} [nom]")
        return
    for nom, donnees in instantanes.items():
        typer.echo(f"  {nom:<30} pris le {donnees['date'].replace('T', ' à ')}")


@lab_app.command("supprimer-instantane")
def lab_supprimer_instantane(
    lab: str = typer.Argument(..., help="Nom du lab"),
    nom: str = typer.Argument(..., help="Nom de l'instantané à supprimer"),
) -> None:
    """Supprime un instantané (libère la place qu'il occupe ; les machines ne changent pas)."""
    from forgewright import lab as labs
    from forgewright.vmware import ErreurVMware

    params, journal = _contexte()
    try:
        labs.supprimer_instantane(params, lab, nom, afficher=typer.echo)
    except (labs.ErreurLab, ErreurVMware) as exc:
        _erreur(exc)
    journal.info("Lab %s : instantané %s supprimé", lab, nom)
    typer.secho(f"Instantané « {nom} » supprimé.", fg=typer.colors.GREEN)


@lab_app.command("arreter")
def lab_arreter(
    lab: str = typer.Argument(None, help="Nom du lab (rien avec --tous)"),
    tous: bool = typer.Option(False, "--tous", help="Arrêter tous les labs déployés dans VMware"),
) -> None:
    """Éteint proprement les machines d'un lab (fin de TP) : plus rien ne tourne, aucune mémoire sur le disque."""
    from forgewright import lab as labs
    from forgewright.vmware import ErreurVMware

    params, journal = _contexte()
    if not lab and not tous:
        _erreur("Indiquer le lab à arrêter, ou --tous.")
    choisis = [lab] if lab else [l for l in labs.labs_deployes(params)
                                 if labs.lire_etat(params, l).get("hyperviseur") != "proxmox"]
    total = 0
    for nom in choisis:
        typer.secho(f"Arrêt du lab {nom}", bold=True)
        try:
            nombre = labs.arreter(params, nom, afficher=typer.echo)
        except (labs.ErreurLab, ErreurVMware) as exc:
            if tous:
                typer.secho(f"  {exc}", fg=typer.colors.YELLOW)
                continue
            _erreur(exc)
        journal.info("Lab %s arrêté (%d machine(s))", nom, nombre)
        if not nombre:
            typer.echo("  déjà éteint")
        total += nombre
    typer.secho(f"{total} machine(s) arrêtée(s). Rallumer : forgewright lab demarrer <lab>", fg=typer.colors.GREEN)


@lab_app.command("demarrer")
def lab_demarrer(lab: str = typer.Argument(..., help="Nom du lab, par exemple tp-ad-glpi")) -> None:
    """Rallume les machines d'un lab déjà déployé (pare-feu d'abord, postes en dernier)."""
    from forgewright import lab as labs
    from forgewright.vmware import ErreurVMware

    params, journal = _contexte()
    typer.secho(f"Démarrage du lab {lab}", bold=True)
    try:
        nombre = labs.demarrer(params, lab, afficher=typer.echo)
    except (labs.ErreurLab, ErreurVMware) as exc:
        _erreur(exc)
    journal.info("Lab %s démarré (%d machine(s))", lab, nombre)
    typer.secho(f"{nombre} machine(s) démarrée(s)." if nombre else "Toutes les machines étaient déjà allumées.",
                fg=typer.colors.GREEN)
    typer.echo(f"Penser à l'éteindre en fin de TP : forgewright lab arreter {lab}")


@lab_app.command("bibliotheque")
def lab_bibliotheque() -> None:
    """Range les VM des labs dans la bibliothèque de VMware Workstation (à lancer Workstation fermé)."""
    params, _ = _contexte()
    bilan = _ranger_bibliotheque(params)
    if bilan is None:
        raise typer.Exit(code=1)
    if bilan["reporte"]:
        _erreur("VMware Workstation est encore ouvert (processus vmware.exe) : le fermer, vérifier dans le "
                "Gestionnaire des tâches qu'il n'y reste plus, puis relancer. Les VM allumées peuvent continuer "
                "à tourner en arrière-plan.")
    typer.secho("Bibliothèque à jour : dossier ForgeWright, un sous-dossier par lab, visible au prochain lancement de "
                "Workstation.", fg=typer.colors.GREEN)


@lab_app.command("detruire")
def lab_detruire(
    lab: str = typer.Argument(..., help="Nom du lab, par exemple tp-ad-glpi"),
    oui: bool = typer.Option(False, "--oui", help="Ne pas demander de confirmation"),
) -> None:
    """Éteint et supprime toutes les machines d'un lab (les modèles ne sont pas touchés)."""
    from forgewright import lab as labs
    from forgewright.vmware import ErreurVMware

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
    _ranger_bibliotheque(params)
    typer.secho(f"Lab {lab} détruit ({nombre} machine(s)).", fg=typer.colors.GREEN)


@lab_app.command("verifier")
def lab_verifier(fichier: Path = typer.Argument(..., callback=_topologie, help="Fichier de topologie YAML")) -> None:
    """Vérifie le cloisonnement : pings depuis chaque machine, comparés à la politique attendue."""
    from forgewright import lab as labs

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


def _proxmox(lab: str):
    """Client de l'hôte Proxmox du lab : adresse vue par VMware, jeton du coffre, empreinte épinglée."""
    from forgewright import lab as labs
    from forgewright import proxmox as pxm
    from forgewright.vmware import ErreurVMware, VMware

    params, journal = _contexte()
    etat = labs.lire_etat(params, lab)
    hote = next((n for n, m in etat.get("machines", {}).items() if "proxmox-forgewright" in m.get("roles", [])), None)
    if not hote:
        _erreur(f"Aucun hôte Proxmox prêt dans le lab {lab} : forgewright lab deployer <topologie> (service proxmox).")
    maitre = _maitre()
    try:
        jeton = Coffre(params.coffre).lire(maitre, f"labs/{lab}/proxmox-jeton")
        mot_de_passe = Coffre(params.coffre).lire(maitre, labs.secret_admin(lab))
    except ErreurCoffre as exc:
        _erreur(exc)
    try:
        adresse = VMware().adresse_ip(Path(etat["machines"][hote]["vmx"]), delai=60)
    except ErreurVMware as exc:
        _erreur(f"Adresse de {hote} introuvable ({exc}) : la machine est-elle allumée ?")
    empreinte = etat.get("proxmox", {}).get("empreinte", "")
    px = pxm.Proxmox(adresse, jeton, empreinte)
    # Hôte tout juste rallumé (forgewright lab demarrer) : l'API répond 1 à 3 minutes après le démarrage de la VM.
    limite = horloge.secondes() + 180
    while True:
        try:
            version = px.version()
            break
        except pxm.ErreurProxmox as exc:
            _erreur(exc)
        except OSError as exc:  # connexion refusée ou sans réponse : Proxmox démarre encore
            if horloge.secondes() > limite:
                _erreur(f"L'API de Proxmox ne répond pas sur {adresse}:8006 ({exc}). Vérifier que {hote} a fini de "
                        f"démarrer (console de la VM dans Workstation), puis relancer.")
            typer.echo(f"  Proxmox ne répond pas encore sur {adresse} (démarrage en cours ?), nouvel essai dans 15 s")
            time.sleep(15)
    if not empreinte:
        etat["proxmox"] = {"hote": hote, "empreinte": px.empreinte}
        labs.ecrire_etat(params, etat)
        typer.echo(f"Empreinte du certificat de {hote} enregistrée (épinglée) : {px.empreinte[:16]}...")
    typer.echo(f"Proxmox VE {version} sur {hote} ({adresse}), accès par jeton d'API")

    def connecter_ssh():
        from forgewright import sante
        from forgewright.modeles import SECRET_CLE_SSH
        return sante.connecter(adresse, Coffre(params.coffre).lire(maitre, SECRET_CLE_SSH), delai=60,
                               utilisateur="forgewright")

    px.hote_ssh = pxm.HoteSSH(connecter_ssh)  # seulement pour les snippets cloud-init (absents de l'API)
    px.maitre = maitre  # en mémoire, le temps de la commande (secrets des rôles)
    return px, mot_de_passe, journal


@proxmox_app.command("verifier")
def proxmox_verifier(lab: str = typer.Argument(..., help="Nom du lab qui contient l'hôte Proxmox")) -> None:
    """Connexion à l'API, nœud, stockages et machines de l'hôte Proxmox."""
    px, _, _ = _proxmox(lab)
    noeud = px.noeud()
    for nom, st in px.stockages(noeud).items():
        libre = st.get("avail", 0) / 1024**3
        typer.echo(f"  stockage {nom:<8} {st.get('type', ''):<8} {libre:6.1f} Go libres  ({st.get('content', '')})")
    machines = px.machines(noeud)
    typer.echo(f"  {len(machines)} machine(s) : " + ", ".join(f"{i} {m.get('name', '')}" for i, m in sorted(machines.items())))


@proxmox_app.command("reseau")
def proxmox_reseau(
    lab: str = typer.Argument(..., help="Nom du lab qui contient l'hôte Proxmox"),
    ports: str = typer.Option("", "--ports", help="Carte physique reliée au switch (mini-PC), ex. enp2s0"),
) -> None:
    """Crée le pont vmbr1 compatible VLAN qui portera les zones des labs (une étiquette VLAN par zone)."""
    from forgewright import proxmox as pxm

    px, _, journal = _proxmox(lab)
    try:
        cree = pxm.assurer_pont_vlan(px, px.noeud(), ports, afficher=typer.echo)
    except pxm.ErreurProxmox as exc:
        _erreur(exc)
    journal.info("Lab %s : pont %s %s", lab, pxm.PONT_LAB, "créé" if cree else "déjà prêt")
    typer.secho(f"Pont {pxm.PONT_LAB} prêt pour les zones des labs.", fg=typer.colors.GREEN)


@proxmox_app.command("modele-debian")
def proxmox_modele_debian(lab: str = typer.Argument(..., help="Nom du lab qui contient l'hôte Proxmox")) -> None:
    """Crée dans Proxmox le modèle Debian 13 (image cloud officielle, cloud-init)."""
    import urllib.request

    from forgewright import proxmox as pxm

    px, _, journal = _proxmox(lab)
    try:
        pxm.creer_modele_debian(px, lambda url: urllib.request.urlopen(urllib.request.Request(  # noqa: S310
            url, headers={"User-Agent": "ForgeWright"}), timeout=60), px.hote_ssh, afficher=typer.echo)
    except pxm.ErreurProxmox as exc:
        _erreur(exc)
    journal.info("Lab %s : modèle Debian 13 créé dans Proxmox", lab)
    typer.secho(f"Modèle Debian 13 avec agent invité prêt dans Proxmox ({pxm.ID_MODELE_DEBIAN} "
                f"{pxm.NOM_MODELE_DEBIAN}).", fg=typer.colors.GREEN)


@proxmox_app.command("modele-opnsense")
def proxmox_modele_opnsense(lab: str = typer.Argument(..., help="Nom du lab qui contient l'hôte Proxmox")) -> None:
    """Installe OPNsense dans Proxmox (installateur piloté au clavier), le prépare (agent invité) et l'essaie."""
    from datetime import datetime

    from forgewright import constructeur, depot
    from forgewright import proxmox as pxm
    from forgewright import proxmox_opnsense

    px, mot_de_passe, journal = _proxmox(lab)
    params, _ = _contexte()
    captures = params.journaux / f"captures-proxmox-opnsense-{datetime.now():%Y%m%d-%H%M}"
    typer.echo(f"  Captures d'écran de chaque étape : {captures}")
    try:
        proxmox_opnsense.construire(px, px.hote_ssh, mot_de_passe, captures, depot.BASE_OPNSENSE + depot.IMAGE_OPNSENSE,
                                    depot.EMPREINTE_OPNSENSE, constructeur.ip_hote_nat(), afficher=typer.echo)
    except (pxm.ErreurProxmox, OSError) as exc:
        journal.error("Lab %s : modèle OPNsense Proxmox en échec : %s", lab, exc)
        _erreur(exc)
    journal.info("Lab %s : modèle OPNsense créé et essayé dans Proxmox", lab)
    typer.secho(f"Modèle OPNsense prêt dans Proxmox ({proxmox_opnsense.ID_MODELE_OPNSENSE} "
                f"{proxmox_opnsense.NOM_MODELE_OPNSENSE}).", fg=typer.colors.GREEN)


@proxmox_app.command("modele-windows")
def proxmox_modele_windows(
    lab: str = typer.Argument(..., help="Nom du lab qui contient l'hôte Proxmox"),
    modele: str = typer.Argument(..., help="winserver2025-core, winserver2025-gui ou win11"),
) -> None:
    """Installe Windows dans Proxmox (pilotes virtio, agent invité), le prépare et le scelle, puis l'essaie."""
    from datetime import datetime

    from forgewright import constructeur, modeles, proxmox_windows
    from forgewright import proxmox as pxm
    from paramiko import SSHException

    from forgewright.depot import preparer_openssh

    if modele not in proxmox_windows.MODELES_WINDOWS:
        _erreur(f"Modèle Windows inconnu : {modele} (possibles : {', '.join(proxmox_windows.MODELES_WINDOWS)}).")
    px, _, journal = _proxmox(lab)
    params, _ = _contexte()
    fiche = modeles.obtenir(modele)
    try:
        iso = modeles.trouver_iso(params, fiche)
        typer.echo(f"  ISO : {iso.name} - vérification de l'empreinte...")
        empreinte = modeles.verifier(params, fiche, iso)
        coffre = Coffre(params.coffre)
        cle_publique = modeles.cle_publique_ssh(params, coffre, px.maitre)
        cle_privee = coffre.lire(px.maitre, modeles.SECRET_CLE_SSH)
        msi_openssh = preparer_openssh(params, afficher=typer.echo)
    except (modeles.ErreurModele, ErreurCoffre, depot.ErreurDepot, OSError) as exc:
        _erreur(exc)
    captures = params.journaux / f"captures-proxmox-{modele}-{datetime.now():%Y%m%d-%H%M}"
    typer.echo(f"  Empreinte conforme ; captures d'écran : {captures}")
    try:
        proxmox_windows.construire(
            px, px.hote_ssh, modele, dict(fiche.variables), iso, empreinte.removeprefix("sha256:"), msi_openssh,
            cle_publique, cle_privee, generer_mot_de_passe(24), captures, afficher=typer.echo)
    except (pxm.ErreurProxmox, constructeur.ErreurConstruction, SSHException, OSError) as exc:
        journal.error("Lab %s : modèle %s Proxmox en échec : %s", lab, modele, exc)
        _erreur(exc)
    journal.info("Lab %s : modèle %s créé et essayé dans Proxmox", lab, modele)
    typer.secho(f"Modèle {modele} prêt dans Proxmox ({proxmox_windows.MODELES_WINDOWS[modele]} modele-{modele}).",
                fg=typer.colors.GREEN)


@proxmox_app.command("deployer")
def proxmox_deployer(
    lab: str = typer.Argument(..., help="Nom du lab qui contient l'hôte Proxmox"),
    fichier: Path = typer.Argument(..., callback=_topologie, help="Topologie du lab à déployer dans Proxmox"),
) -> None:
    """Déploie un lab dans Proxmox (pare-feu OPNsense, zones en VLAN, Debian et Windows, rôles), puis le vérifie."""
    from forgewright import plan as plans
    from forgewright import proxmox as pxm
    from forgewright import proxmox_lab
    from forgewright.roles import ErreurRole

    topo, erreurs = charger(fichier)
    if erreurs:
        _erreur("Topologie invalide :\n  " + "\n  ".join(erreurs))
    if topo.sans_pare_feu:
        _erreur("Un lab dans Proxmox a besoin de son pare-feu OPNsense (pare-feu: aucun n'est pas pris en charge).")
    plan = plans.planifier(topo, set(proxmox_lab.MODELES))
    px, mot_de_passe, journal = _proxmox(lab)
    vlans = {zone: cfg.vlan for zone, cfg in topo.zones.items()}
    typer.secho(f"Déploiement du lab {plan.lab} dans Proxmox", bold=True)
    try:
        ids = proxmox_lab.deployer(px, plan, vlans, topo.site.id, mot_de_passe, afficher=typer.echo)
        a_faire = [vm for vm in plan.vms if vm.services or vm.domaine
                   or any(r != "pare-feu" and not r.startswith("regles-") for r in vm.roles)]
        if a_faire:
            from forgewright import constructeur
            from forgewright import lab as labs
            from forgewright import roles

            params, _ = _contexte()
            etat = labs.lire_etat(params, plan.lab)
            etat.update({"hyperviseur": "proxmox", "hote": lab, "fichier": str(fichier.resolve())})
            for vm in plan.vms:
                etat["machines"].setdefault(vm.nom, {"modele": vm.modele, "roles": []})["vmid"] = ids[vm.nom]
            labs.ecrire_etat(params, etat)
            dossier = labs.dossier_lab(params, plan.lab)
            ip_pc, noeud = constructeur.ip_hote_nat(), px.noeud()
            typer.echo("Rôles et services (par l'agent invité) :")
            roles.appliquer(plan, etat, mot_de_passe, dossier, journal,
                            fabrique=lambda vm, utilisateur: proxmox_lab.ExecutantProxmox(
                                px, noeud, ids[vm.nom], vm.nom, dossier / vm.nom, ip_pc, afficher=typer.echo,
                                windows=proxmox_lab.est_windows(vm), utilisateur=utilisateur,
                                mot_de_passe=mot_de_passe),
                            **labs.parametres_roles(params, px.maitre, plan, etat, typer.echo))
        typer.echo("Vérification :")
        resultats = proxmox_lab.verifier(px, plan, ids, afficher=typer.echo)
        resultats += proxmox_lab.verifier_services(px, plan, ids, afficher=typer.echo)
    except (pxm.ErreurProxmox, ErreurRole) as exc:
        journal.error("Lab %s dans Proxmox : %s", plan.lab, exc)
        _erreur(exc)
    ecarts = [r for r in resultats if r["attendu"] != r["obtenu"]]
    journal.info("Lab %s déployé dans Proxmox : %d test(s), %d écart(s)", plan.lab, len(resultats), len(ecarts))
    if ecarts:
        _erreur(f"{len(ecarts)} test(s) en écart.")
    typer.secho(f"Lab {plan.lab} déployé et vérifié dans Proxmox ({len(resultats)} tests).", fg=typer.colors.GREEN)


@proxmox_app.command("executer")
def proxmox_executer(
    lab: str = typer.Argument(..., help="Nom du lab qui contient l'hôte Proxmox"),
    fichier: Path = typer.Argument(..., callback=_topologie, help="Topologie du lab déployé dans Proxmox"),
    machine: str = typer.Argument(..., help="Nom de la machine (ex. CLI-W11-01)"),
    commande: str = typer.Argument(..., help="Commande PowerShell (Windows) ou bash (Linux)"),
) -> None:
    """Lance une commande dans une machine d'un lab Proxmox par l'agent invité (diagnostic, sans réseau)."""
    from forgewright import plan as plans
    from forgewright import proxmox as pxm
    from forgewright import proxmox_lab

    topo, erreurs = charger(fichier)
    if erreurs:
        _erreur("Topologie invalide :\n  " + "\n  ".join(erreurs))
    plan = plans.planifier(topo, set(proxmox_lab.MODELES))
    vm = next((v for v in plan.vms if v.nom.upper() == machine.upper()), None)
    if not vm:
        _erreur(f"Machine {machine} absente du lab {plan.lab} ({', '.join(v.nom for v in plan.vms)}).")
    px, _, _ = _proxmox(lab)
    vmid = proxmox_lab.identifiants(plan, topo.site.id)[vm.nom]
    try:
        code, sortie, erreurs_vm = pxm.executer(px, px.noeud(), vmid, proxmox_lab.commande_vm(vm, commande), delai=300)
    except pxm.ErreurProxmox as exc:
        _erreur(exc)
    typer.echo(sortie.rstrip())
    if erreurs_vm.strip():
        typer.secho(erreurs_vm.rstrip(), fg=typer.colors.RED)
    typer.echo(f"(code de sortie {code}, {vm.nom}, VM {vmid})")


@proxmox_app.command("arreter")
def proxmox_arreter(
    lab: str = typer.Argument(..., help="Nom du lab qui contient l'hôte Proxmox"),
    fichier: Path = typer.Argument(..., callback=_topologie, help="Topologie du lab déployé dans Proxmox"),
) -> None:
    """Éteint proprement les VM d'un lab dans Proxmox (fin de TP) : elles ne consomment plus rien."""
    from forgewright import plan as plans
    from forgewright import proxmox as pxm
    from forgewright import proxmox_lab

    topo, erreurs = charger(fichier)
    if erreurs:
        _erreur("Topologie invalide :\n  " + "\n  ".join(erreurs))
    plan = plans.planifier(topo, set(proxmox_lab.MODELES))
    px, _, journal = _proxmox(lab)
    typer.secho(f"Arrêt du lab {plan.lab} dans Proxmox", bold=True)
    try:
        nombre = proxmox_lab.arreter(px, plan, topo.site.id, afficher=typer.echo)
    except pxm.ErreurProxmox as exc:
        _erreur(exc)
    journal.info("Lab %s arrêté dans Proxmox (%d VM)", plan.lab, nombre)
    typer.secho(f"{nombre} VM arrêtée(s)." if nombre else "Toutes les VM étaient déjà arrêtées.",
                fg=typer.colors.GREEN)


@proxmox_app.command("demarrer")
def proxmox_demarrer(
    lab: str = typer.Argument(..., help="Nom du lab qui contient l'hôte Proxmox"),
    fichier: Path = typer.Argument(..., callback=_topologie, help="Topologie du lab déployé dans Proxmox"),
) -> None:
    """Rallume les VM d'un lab déployé dans Proxmox (pare-feu d'abord, postes en dernier)."""
    from forgewright import plan as plans
    from forgewright import proxmox as pxm
    from forgewright import proxmox_lab

    topo, erreurs = charger(fichier)
    if erreurs:
        _erreur("Topologie invalide :\n  " + "\n  ".join(erreurs))
    plan = plans.planifier(topo, set(proxmox_lab.MODELES))
    px, _, journal = _proxmox(lab)
    typer.secho(f"Démarrage du lab {plan.lab} dans Proxmox", bold=True)
    try:
        nombre = proxmox_lab.demarrer(px, plan, topo.site.id, afficher=typer.echo)
    except pxm.ErreurProxmox as exc:
        _erreur(exc)
    journal.info("Lab %s démarré dans Proxmox (%d VM)", plan.lab, nombre)
    typer.secho(f"{nombre} VM démarrée(s)." if nombre else "Toutes les VM étaient déjà allumées.",
                fg=typer.colors.GREEN)
    typer.echo(f"Penser à les éteindre en fin de TP : forgewright proxmox arreter {lab} {fichier}")


@proxmox_app.command("detruire")
def proxmox_detruire(
    lab: str = typer.Argument(..., help="Nom du lab qui contient l'hôte Proxmox"),
    fichier: Path = typer.Argument(..., callback=_topologie, help="Topologie du lab à supprimer de Proxmox"),
    oui: bool = typer.Option(False, "--oui", help="Ne pas demander de confirmation"),
) -> None:
    """Arrête et supprime de Proxmox toutes les VM d'un lab (les modèles ne sont jamais touchés)."""
    from forgewright import lab as labs
    from forgewright import plan as plans
    from forgewright import proxmox as pxm
    from forgewright import proxmox_lab

    topo, erreurs = charger(fichier)
    if erreurs:
        _erreur("Topologie invalide :\n  " + "\n  ".join(erreurs))
    plan = plans.planifier(topo, set(proxmox_lab.MODELES))
    if not oui and not typer.confirm(f"Supprimer de Proxmox les {len(plan.vms)} VM du lab {plan.lab} ?"):
        raise typer.Exit()
    px, _, journal = _proxmox(lab)
    try:
        nombre = proxmox_lab.detruire(px, plan, topo.site.id, afficher=typer.echo)
    except pxm.ErreurProxmox as exc:
        _erreur(exc)
    params, _ = _contexte()
    etat = labs.dossier_lab(params, plan.lab) / "etat.json"
    if etat.exists():
        etat.unlink()
    journal.info("Lab %s supprimé de Proxmox (%d VM)", plan.lab, nombre)
    typer.secho(f"Lab {plan.lab} supprimé de Proxmox ({nombre} VM).", fg=typer.colors.GREEN)


@proxmox_app.command("essai")
def proxmox_essai(
    lab: str = typer.Argument(..., help="Nom du lab qui contient l'hôte Proxmox"),
    garder: bool = typer.Option(False, "--garder", help="Garder la VM d'essai au lieu de la supprimer"),
) -> None:
    """Deux clones Debian dans une zone VLAN de vmbr1 : agent invité, cloud-init et liaison entre les VM."""
    from forgewright import proxmox as pxm

    px, mot_de_passe, journal = _proxmox(lab)
    try:
        resultat = pxm.essai_vm(px, mot_de_passe, garder=garder, afficher=typer.echo)
    except pxm.ErreurProxmox as exc:
        _erreur(exc)
    journal.info("Lab %s : essai Proxmox réussi (%s)", lab, resultat)
    typer.secho(f"Essai réussi : {resultat}.", fg=typer.colors.GREEN)


@entrainement_app.command("sujets")
def entrainement_sujets(
    fichier: Path | None = typer.Argument(None, callback=_topologie, help="Topologie YAML : indique les sujets réalisables sur ce lab"),
) -> None:
    """Liste le catalogue de sujets d'entraînement."""
    from forgewright import entrainement as ent

    params, _ = _contexte()
    possibles = None
    if fichier:
        _, plan = _plan_valide(fichier, params)
        possibles = {s.id for s in ent.sujets_possibles(plan)}
    for sujet in ent.catalogue():
        marque = "" if possibles is None else ("  [réalisable]" if sujet.id in possibles else "  [non réalisable sur ce lab]")
        typer.echo(f"{ent.TYPES[sujet.type]:<13}{sujet.id:<20}{sujet.titre}{marque}")


@entrainement_app.command("demarrer")
def entrainement_demarrer(
    fichier: Path = typer.Argument(..., callback=_topologie, help="Fichier de topologie YAML du lab déployé"),
    sujet: str = typer.Option("", "--sujet", help="Identifiant du sujet (tiré au sort si absent)"),
    type_sujet: str = typer.Option("", "--type", help="evolution, modification ou depannage"),
    examen: bool = typer.Option(False, "--examen", help="Conditions d'examen : ni procédure ni questions affichées"),
) -> None:
    """Instantané du lab, sujet tiré au sort, panne injectée pour un dépannage, puis minutage de l'épreuve."""
    import time as horloge

    from forgewright import entrainement as ent
    from forgewright import lab as labs
    from forgewright.vmware import ErreurVMware, VMware

    params, journal = _contexte()
    _, plan = _plan_valide(fichier, params)
    if ent.lire_session(params, plan.lab):
        _erreur(f"Un entraînement est déjà en cours sur {plan.lab} : forgewright entrainement etat {plan.lab}, "
                f"ou forgewright entrainement terminer {plan.lab}")
    if type_sujet and type_sujet not in ent.TYPES:
        _erreur(f"Type inconnu « {type_sujet} » : {', '.join(ent.TYPES)}")
    etat = labs.lire_etat(params, plan.lab)
    absentes = [vm.nom for vm in plan.vms if vm.nom not in etat["machines"]]
    if absentes:
        _erreur(f"Lab {plan.lab} incomplet ou non déployé (absentes : {', '.join(absentes)}) : forgewright lab deployer {fichier}")
    try:
        choix, variante = ent.choisir(plan, sujet, type_sujet)
    except ent.ErreurEntrainement as exc:
        _erreur(exc)
    maitre = _maitre()
    try:
        mot_de_passe = Coffre(params.coffre).lire(maitre, labs.secret_admin(plan.lab))
    except ErreurCoffre as exc:
        _erreur(exc)
    vmware = VMware()
    typer.secho("Préparation de l'exercice (instantané de sécurité, environ 2 min)", bold=True)
    try:
        labs.instantane(params, plan.lab, ent.INSTANTANE, vmware=vmware, afficher=typer.echo)
    except (labs.ErreurLab, ErreurVMware) as exc:
        _erreur(f"{exc}" + (f" (ancien exercice : forgewright entrainement terminer {plan.lab})"
                            if "existe déjà" in str(exc) else ""))
    valeurs = ent.contexte(plan)
    if variante is not None:
        try:
            ent.injecter(vmware, plan, etat, mot_de_passe, choix, variante, valeurs)
        except (ent.ErreurEntrainement, ErreurVMware) as exc:
            typer.echo("Retour à l'instantané...")
            labs.restaurer(params, plan.lab, ent.INSTANTANE, vmware=vmware, afficher=lambda _: None)
            labs.supprimer_instantane(params, plan.lab, ent.INSTANTANE, vmware=vmware, afficher=lambda _: None)
            _erreur(exc)
    debut = horloge.time()
    ent.ecrire_session(params, plan.lab, {"sujet": choix.id, "variante": variante, "debut": debut,
                                          "topologie": str(fichier.resolve()), "examen": examen})
    journal.info("Entraînement E6 démarré sur %s : sujet %s", plan.lab, choix.id)  # la panne n'est pas journalisée
    typer.echo("")
    for ligne in ent.enonce(choix, ent.contexte(plan, debut)):
        typer.secho(ligne, bold=ligne.startswith(ent.TYPES[choix.type]))
    typer.echo("")
    typer.secho("Minutage de l'épreuve :", bold=True)
    for ligne in ent.minutage(debut):
        typer.echo(ligne)
    typer.echo("")
    if examen:
        typer.secho("Mode examen : tes notes personnelles seulement, pas de procédure ForgeWright.", bold=True)
    else:
        typer.echo(f"Procédure   : forgewright entrainement procedure {plan.lab}")
    typer.echo(f"Console     : forgewright lab console {plan.lab} <machine>")
    typer.echo(f"Où en suis-je : forgewright entrainement etat {plan.lab}")
    typer.echo(f"Recette     : forgewright entrainement recette {plan.lab}")
    typer.echo(f"Recommencer : forgewright entrainement terminer {plan.lab}")


def _session(params, lab: str):
    from forgewright import entrainement as ent

    session = ent.lire_session(params, lab)
    if not session:
        _erreur(f"Aucun entraînement en cours sur {lab} : forgewright entrainement demarrer <topologie>")
    _, plan = _plan_valide(Path(session["topologie"]), params)
    return session, plan, ent.sujet_par_id(session["sujet"])


@entrainement_app.command("etat")
def entrainement_etat(lab: str = typer.Argument(..., help="Nom du lab")) -> None:
    """Phase de l'épreuve en cours et temps restant ; questions probables pendant l'entretien."""
    import time as horloge

    from forgewright import entrainement as ent

    params, _ = _contexte()
    session, plan, sujet = _session(params, lab)
    valeurs = ent.contexte(plan, session["debut"])
    ecoule = (horloge.time() - session["debut"]) / 60
    nom, reste = ent.phase(ecoule)
    typer.secho(f"{ent.TYPES[sujet.type]} - {ent.remplacer(sujet.titre, valeurs)}", bold=True)
    typer.echo(f"Écoulé : {ecoule:.0f} min. Phase : {nom}" + (f" ({reste:.0f} min restantes)" if reste else ""))
    if nom.startswith("Entretien") and not session.get("examen"):
        typer.echo("")
        typer.secho("Questions probables sur votre démarche :", bold=True)
        for question in sujet.questions:
            typer.echo(f"  - {ent.remplacer(question, valeurs)}")
    typer.echo("")
    for ligne in ent.minutage(session["debut"]):
        typer.echo(ligne)


@entrainement_app.command("recette")
def entrainement_recette(lab: str = typer.Argument(..., help="Nom du lab")) -> None:
    """Tests automatiques du sujet, cause de la panne révélée et compte rendu Markdown."""
    from datetime import datetime

    from forgewright import entrainement as ent
    from forgewright import lab as labs
    from forgewright.vmware import VMware

    params, journal = _contexte()
    session, plan, sujet = _session(params, lab)
    maitre = _maitre()
    try:
        mot_de_passe = Coffre(params.coffre).lire(maitre, labs.secret_admin(lab))
    except ErreurCoffre as exc:
        _erreur(exc)
    vmware = VMware()
    valeurs = ent.contexte(plan, session["debut"])
    acces = labs.acces(params, plan, vmware) if plan.proxy else {"adresse": ""}

    def https(service: str) -> str:
        if not acces["adresse"]:
            return ""
        return labs.requete_https(acces["adresse"], f"{service}.{plan.domaine}", acces["ac"])

    typer.secho(f"Recette : {ent.remplacer(sujet.titre, valeurs)}", bold=True)
    resultats = ent.recette(vmware, plan, labs.lire_etat(params, lab), mot_de_passe, sujet, valeurs,
                            https=https, afficher=typer.echo)
    reussis = sum(1 for r in resultats if r["ok"])
    couleur = typer.colors.GREEN if reussis == len(resultats) else typer.colors.YELLOW
    typer.secho(f"{reussis}/{len(resultats)} test(s) réussi(s).", fg=couleur, bold=True)
    if session.get("variante") is not None:
        typer.echo(f"Panne injectée : {ent.remplacer(sujet.pannes[session['variante']]['description'], valeurs)}.")
    dossier = labs.dossier_lab(params, lab) / "entrainement"
    dossier.mkdir(parents=True, exist_ok=True)
    chemin = dossier / f"rapport-{sujet.id}-{datetime.now():%Y%m%d-%H%M}.md"
    chemin.write_text(ent.rapport(plan, sujet, session, resultats, valeurs), encoding="utf-8")
    journal.info("Entraînement E6 sur %s : recette %d/%d (%s)", lab, reussis, len(resultats), sujet.id)
    typer.echo(f"Compte rendu : {chemin}")


@entrainement_app.command("terminer")
def entrainement_terminer(
    lab: str = typer.Argument(..., help="Nom du lab"),
    garder: bool = typer.Option(False, "--garder", help="Garder le lab dans son état actuel (pas de retour en arrière)"),
) -> None:
    """Remet le lab dans son état d'avant l'exercice (ou garde le travail avec --garder)."""
    from forgewright import entrainement as ent
    from forgewright import lab as labs
    from forgewright.vmware import ErreurVMware

    params, journal = _contexte()
    etat = labs.lire_etat(params, lab)
    try:
        if ent.INSTANTANE in etat.get("instantanes", {}):
            if not garder:
                typer.secho("Retour à l'état d'avant l'exercice", bold=True)
                labs.restaurer(params, lab, ent.INSTANTANE, afficher=typer.echo)
            labs.supprimer_instantane(params, lab, ent.INSTANTANE, afficher=typer.echo)
    except (labs.ErreurLab, ErreurVMware) as exc:
        _erreur(exc)
    ent.fichier_session(params, lab).unlink(missing_ok=True)
    journal.info("Entraînement E6 terminé sur %s (%s)", lab, "travail conservé" if garder else "lab restauré")
    typer.secho(f"Entraînement terminé sur {lab}" + (" (travail conservé)." if garder else " : lab restauré."),
                fg=typer.colors.GREEN)


if __name__ == "__main__":
    app()


# --- VirtualBox -----------------------------------------------------------------------------------------------

def _virtualbox():
    from forgewright.virtualbox import ErreurVirtualBox, VirtualBox

    try:
        return VirtualBox()
    except ErreurVirtualBox as exc:
        _erreur(exc)


@virtualbox_app.command("verifier")
def virtualbox_verifier() -> None:
    """VBoxManage, version, virtualisation matérielle, CD des Guest Additions et VM ForgeWright enregistrées."""
    from pathlib import Path as _Path

    from forgewright import constructeur_virtualbox as cv
    from forgewright.virtualbox import iso_guest_additions

    vbox = _virtualbox()
    params, _ = _contexte()
    hote = vbox.infos_hote()
    additions = iso_guest_additions(_Path(vbox.vboxmanage))
    lignes = [
        ("VBoxManage", vbox.vboxmanage, True),
        ("Version", vbox.version(), True),
        ("Virtualisation matérielle", hote.get("Processor supports HW virtualization", "?"),
         hote.get("Processor supports HW virtualization") == "yes"),
        ("Mémoire du PC", hote.get("Memory size", "?"), True),
        ("CD des Guest Additions", str(additions) if additions else "introuvable", bool(additions)),
    ]
    for libelle, valeur, ok in lignes:
        typer.secho(f"  [{' ok ' if ok else 'ÉCHEC'}] {libelle:<27} {valeur}",
                    fg=typer.colors.GREEN if ok else typer.colors.RED)
    nos_vm = [v for v in vbox.vms() if v.startswith(("forgewright-", "essai-"))]
    typer.echo(f"  VM ForgeWright enregistrées : {', '.join(nos_vm) or 'aucune'}")
    version = cv.version_courante(params, "debian13")
    typer.echo(f"  Modèle debian13 : {version.name if version else 'pas encore construit'}")


from forgewright.constructeur_virtualbox import MODELES_PRIS_EN_CHARGE as MODELES_VIRTUALBOX  # noqa: E402
# Windows 11 sous VirtualBox 7.2 : installation figée sur SATA (« AHCI Port 0 reset »), disque invisible
# pour l'installation sur NVMe et LSI Logic SAS. Mis de côté : les postes Windows 11 restent sur VMware et Proxmox.
MODELES_VIRTUALBOX_EN_ATTENTE = {"win11": "Windows 11 n'est pas encore pris en charge sous VirtualBox "
                                          "(installation bloquée par le disque virtuel) : utiliser VMware ou Proxmox."}


@virtualbox_app.command("modele")
def virtualbox_modele(
    noms: list[str] = typer.Argument(..., help="Modèles : " + ", ".join(MODELES_VIRTUALBOX)),
    sans_test: bool = typer.Option(False, "--sans-test", help="Ne pas tester le modèle sur un clone d'essai"),
    tester_seulement: bool = typer.Option(False, "--tester-seulement", help="Tester la dernière version, sans construire"),
) -> None:
    """Construit puis teste des modèles VirtualBox d'affilée (Debian : 15 min ; Windows : 25 à 40 min chacun)."""
    from forgewright import constructeur_virtualbox as cv
    from forgewright import enchainement
    from forgewright.coffre import Coffre, ErreurCoffre, generer_mot_de_passe
    from forgewright.constructeur import ErreurConstruction
    from forgewright.modeles import (CATALOGUE, SECRET_CLE_SSH, cle_publique_ssh, iso_ou_telechargement,
                                     verifier)
    from forgewright.virtualbox import ErreurVirtualBox

    for nom in noms:
        if nom in MODELES_VIRTUALBOX_EN_ATTENTE:
            typer.secho(MODELES_VIRTUALBOX_EN_ATTENTE[nom], fg=typer.colors.RED, err=True)
            raise typer.Exit(code=1)
    inconnus = [n for n in noms if n not in MODELES_VIRTUALBOX]
    if inconnus:
        _erreur(f"Modèle(s) inconnu(s) pour VirtualBox : {', '.join(inconnus)} "
                f"(possibles : {', '.join(MODELES_VIRTUALBOX)})")
    params, journal = _contexte()
    vbox = _virtualbox()
    maitre = None if tester_seulement else _maitre()
    bilan = []
    with enchainement.sans_veille():
        if maitre:
            try:
                enchainement.verifier_maitre(params, maitre)
            except ErreurCoffre as exc:
                _erreur(exc)
        for nom in noms:
            typer.secho(f"===== {nom} (VirtualBox) =====", bold=True)
            modele = CATALOGUE[nom]
            try:
                if tester_seulement:
                    dossier = cv.version_courante(params, nom)
                    if not dossier:
                        raise ErreurConstruction(f"Aucun modèle {nom} VirtualBox construit.")
                else:
                    iso = iso_ou_telechargement(params, modele, typer.echo)
                    typer.echo(f"ISO : {iso.name} - vérification de l'empreinte...")
                    empreinte = verifier(params, modele, iso)
                    coffre = Coffre(params.coffre)
                    cle = cle_publique_ssh(params, coffre, maitre)
                    if modele.systeme == "windows":
                        from forgewright.depot import preparer_openssh
                        dossier = cv.construire_windows(params, vbox, modele, iso, empreinte,
                                                        preparer_openssh(params, afficher=typer.echo), cle,
                                                        coffre.lire(maitre, SECRET_CLE_SSH),
                                                        generer_mot_de_passe(24), journal, afficher=typer.echo)
                    elif modele.systeme == "opnsense":
                        dossier = cv.construire_opnsense(params, vbox, iso, empreinte, generer_mot_de_passe(24),
                                                         journal, afficher=typer.echo)
                    else:
                        dossier = cv.construire_debian(params, vbox, iso, empreinte, cle, generer_mot_de_passe(24),
                                                       journal, afficher=typer.echo)
                echecs = [] if sans_test else cv.tester(params, vbox, dossier, journal, afficher=typer.echo)
                bilan.append((nom, not echecs, ", ".join(echecs) or "prêt" + ("" if sans_test else " et testé")))
            except (ErreurConstruction, ErreurVirtualBox, ErreurCoffre) as exc:
                typer.secho(str(exc), fg=typer.colors.RED, err=True)
                bilan.append((nom, False, str(exc)[:160]))
    typer.secho("===== Bilan =====", bold=True)
    for nom, ok, texte in bilan:
        typer.secho(f"  [{' ok ' if ok else 'À REVOIR'}] {nom:<20} {texte}",
                    fg=typer.colors.GREEN if ok else typer.colors.RED)
    if not all(ok for _, ok, _ in bilan):
        raise typer.Exit(code=1)


@virtualbox_app.command("modele-debian", hidden=True)
def virtualbox_modele_debian(
    sans_test: bool = typer.Option(False, "--sans-test"),
    tester_seulement: bool = typer.Option(False, "--tester-seulement"),
) -> None:
    """Ancienne forme de « virtualbox modele debian13 »."""
    virtualbox_modele(["debian13"], sans_test=sans_test, tester_seulement=tester_seulement)


# --- Labs sous VirtualBox -------------------------------------------------------------------------------------------

def _plan_virtualbox(fichier: Path, params):
    from forgewright import constructeur_virtualbox as cv
    from forgewright import plan as plans

    topo, erreurs = charger(fichier)
    if erreurs:
        typer.secho(f"{len(erreurs)} erreur(s) dans {fichier.name} :", fg=typer.colors.RED, bold=True)
        for erreur in erreurs:
            typer.echo(f"  - {erreur}")
        raise typer.Exit(code=1)
    construits = {m for m in cv.MODELES_PRIS_EN_CHARGE if cv.version_courante(params, m)}
    return topo, plans.planifier(topo, construits)


@virtualbox_app.command("deployer")
def virtualbox_deployer(fichier: Path = typer.Argument(..., callback=_topologie,
                                                       help="Fichier de topologie YAML"),
                        depart: bool = typer.Option(False, "--depart", help="Prendre ensuite un point de départ (projet revenir)")) -> None:
    """Déploie un lab sous VirtualBox : clones liés des modèles, un réseau interne par zone, puis contrôle."""
    from forgewright import lab as labs
    from forgewright import virtualbox_lab as vl
    from forgewright.constructeur import ErreurConstruction
    from forgewright.virtualbox import ErreurVirtualBox

    params, journal = _contexte()
    topo, plan = _plan_virtualbox(fichier, params)
    messages = vl.refus(plan)
    if messages:
        _erreur(labs.ErreurLab("Lab pas encore déployable sous VirtualBox :\n  - " + "\n  - ".join(messages)))
    maitre = _maitre()
    typer.secho(f"Déploiement du lab {plan.lab} (VirtualBox)", bold=True)
    suivre = _suivi(params, f"deploiement-virtualbox-{plan.lab}")
    debut = horloge.secondes()
    try:
        vl.deployer(params, journal, plan, fichier, maitre, examen=topo.mode == "examen", afficher=suivre)
        suivre("[étape 5/5] Contrôle du réseau et des services (depuis chaque machine et depuis ce PC)")
        resultats = vl.verifier(params, plan.lab, maitre, afficher=suivre, plan=plan, patience=60)
        mot_de_passe = labs.mot_de_passe_lab(params, maitre, plan.lab, topo.mode == "examen")
    except (labs.ErreurLab, ErreurVirtualBox, ErreurConstruction, ErreurCoffre) as exc:
        suivre(f"ÉCHEC : {exc}")
        _erreur(exc)
    echecs = [r for r in resultats if not r["ok"]]
    suivre(f"Lab {plan.lab} prêt en {(horloge.secondes() - debut) / 60:.0f} min, contrôles : "
           f"{len(resultats) - len(echecs)}/{len(resultats)}.")
    if not echecs:
        _apres_creation(params, "virtualbox", plan.lab, depart, suivre)
    if topo.mode == "examen":
        typer.echo(f"Mot de passe des comptes administrateur (console) : {mot_de_passe}")
    else:
        typer.echo(f"Mot de passe des comptes administrateur : forgewright coffre lire {labs.secret_admin(plan.lab)}")
    if echecs:
        raise typer.Exit(code=1)


@virtualbox_app.command("etat")
def virtualbox_etat(lab: str = typer.Argument("", help="Nom du lab (vide : liste des labs VirtualBox)")) -> None:
    """Machines d'un lab VirtualBox et leur état, ou la liste des labs déployés sous VirtualBox."""
    from forgewright import virtualbox_lab as vl

    params, _ = _contexte()
    if not lab:
        noms = vl.labs_deployes(params)
        typer.echo("Labs VirtualBox : " + (", ".join(noms) if noms else "aucun"))
        return
    lignes = vl.etat_lab(params, lab)
    if not lignes:
        typer.echo(f"Aucune machine déployée sous VirtualBox pour le lab {lab}.")
        return
    typer.echo(f"{'Machine':<14}{'Modèle':<22}{'Adresse':<18}État")
    for l in lignes:
        etat = "absente" if not l["existe"] else ("allumée" if l["allumee"] else "éteinte")
        if l["existe"] and l["allumee"] and not l["pret"]:
            etat += ", premier démarrage non terminé"
        typer.echo(f"{l['nom']:<14}{l['modele']:<22}{l['adresse']:<18}{etat}")


@virtualbox_app.command("controler")
def virtualbox_controler(lab: str = typer.Argument(..., help="Nom du lab")) -> None:
    """Contrôle un lab VirtualBox : réseau depuis chaque machine, flux de service, services web, publication."""
    from forgewright import virtualbox_lab as vl

    params, _ = _contexte()
    fichier = vl.lire_etat(params, lab).get("fichier")
    fichier = resoudre(fichier) if fichier else None   # exemple déplacé dans le paquet depuis la 2.4.0
    plan = _plan_virtualbox(fichier, params)[1] if fichier and fichier.exists() else None
    if plan is None:
        typer.echo("Fichier du lab introuvable : contrôle du réseau seulement (pas des services).")
    resultats = vl.verifier(params, lab, _maitre(), afficher=typer.echo, plan=plan)
    echecs = [r for r in resultats if not r["ok"]]
    typer.secho(f"{len(resultats) - len(echecs)}/{len(resultats)} contrôles conformes.",
                fg=typer.colors.RED if echecs else typer.colors.GREEN)
    if echecs:
        raise typer.Exit(code=1)


@virtualbox_app.command("arreter")
def virtualbox_arreter(lab: str = typer.Argument(..., help="Nom du lab")) -> None:
    """Arrête proprement les machines d'un lab VirtualBox."""
    from forgewright import virtualbox_lab as vl

    from forgewright.virtualbox import ErreurVirtualBox

    params, _ = _contexte()
    typer.echo(f"Arrêt du lab {lab}")
    try:
        typer.echo(f"{vl.arreter(params, lab, afficher=typer.echo)} machine(s) arrêtée(s).")
    except ErreurVirtualBox as exc:
        _erreur(exc)


@virtualbox_app.command("demarrer")
def virtualbox_demarrer(lab: str = typer.Argument(..., help="Nom du lab")) -> None:
    """Rallume les machines d'un lab VirtualBox."""
    from forgewright import virtualbox_lab as vl
    from forgewright.constructeur import ErreurConstruction
    from forgewright.virtualbox import ErreurVirtualBox

    params, _ = _contexte()
    typer.echo(f"Démarrage du lab {lab}")
    try:
        typer.echo(f"{vl.demarrer(params, lab, afficher=typer.echo)} machine(s) démarrée(s).")
    except (ErreurConstruction, ErreurVirtualBox) as exc:
        _erreur(exc)


@virtualbox_app.command("detruire")
def virtualbox_detruire(
    lab: str = typer.Argument(..., help="Nom du lab"),
    oui: bool = typer.Option(False, "--oui", help="Ne pas demander de confirmation"),
) -> None:
    """Supprime toutes les machines d'un lab VirtualBox (les modèles ne sont pas touchés)."""
    from forgewright import virtualbox_lab as vl

    params, journal = _contexte()
    machines = vl.lire_etat(params, lab)["machines"]
    if not machines and not vl.dossier_lab(params, lab).exists():
        typer.echo(f"Aucun lab VirtualBox {lab} à détruire.")
        return
    if not oui:
        typer.echo(f"Machines supprimées définitivement : {', '.join(machines) or 'aucune'}")
        typer.confirm(f"Détruire le lab VirtualBox {lab} ?", abort=True)
    from forgewright.virtualbox import ErreurVirtualBox
    try:
        nombre = vl.detruire(params, journal, lab, maitre=_maitre(), afficher=typer.echo)
    except (ErreurVirtualBox, ErreurCoffre) as exc:
        _erreur(exc)
    typer.secho(f"Lab VirtualBox {lab} détruit ({nombre} machine(s)).", fg=typer.colors.GREEN)


@virtualbox_app.command("acces")
def virtualbox_acces(fichier: Path = typer.Argument(..., callback=_topologie,
                                                    help="Fichier de topologie YAML")) -> None:
    """Indique comment ouvrir depuis ce PC les services publiés par un lab VirtualBox (rien n'est modifié)."""
    from forgewright import virtualbox_lab as vl

    params, _ = _contexte()
    _, plan = _plan_virtualbox(fichier, params)
    infos = vl.acces(params, plan)
    if not infos["noms"]:
        typer.echo(f"Le lab {plan.lab} ne publie aucun service web (pas de machine avec le service reverse-proxy).")
        return
    if not infos["ports"]:
        _erreur(f"Le lab VirtualBox {plan.lab} n'a pas de publication : déployez-le d'abord "
                f"(forgewright virtualbox deployer {fichier}).")
    https = infos["ports"]["https"]
    suffixe = "" if https == 443 else f":{https}"
    noms = " ".join(infos["noms"])
    typer.secho(f"Services publiés par le lab VirtualBox {plan.lab} (pare-feu joint par 127.0.0.1)", bold=True)
    for nom in infos["noms"]:
        typer.echo(f"  https://{nom}{suffixe}")
    typer.echo("")
    typer.secho("1. Résolution des noms (PowerShell administrateur, une seule fois par lab) :", bold=True)
    typer.echo(f"   Add-Content -Path $env:SystemRoot\\System32\\drivers\\etc\\hosts -Value \"127.0.0.1 {noms}  # forgewright {plan.lab}\"")
    typer.echo("   Retrait :")
    typer.echo(f"   $h = \"$env:SystemRoot\\System32\\drivers\\etc\\hosts\"; "
               f"[System.IO.File]::WriteAllLines($h, [string[]]@(Get-Content $h | "
               f"Where-Object {{ $_ -notmatch '# forgewright {plan.lab}$' }}))")
    typer.echo("")
    if infos["ac"].exists():
        typer.secho("2. Confiance dans l'AC du lab (PowerShell normal, magasin de l'utilisateur ; Windows demande confirmation) :", bold=True)
        typer.echo(f"   Import-Certificate -FilePath \"{infos['ac']}\" -CertStoreLocation Cert:\\CurrentUser\\Root")
        typer.echo("   Retrait (à faire en détruisant le lab) :")
        typer.echo(f"   Get-ChildItem Cert:\\CurrentUser\\Root | Where-Object Subject -like '*CN={infos['sujet']}*' | Remove-Item")
    else:
        typer.echo("2. Le certificat de l'AC n'existe pas encore : le reverse proxy n'a pas été déployé.")


# --- Projets : actions sur toutes leurs VM (« Mes VMs » de l'interface) ----------------------------------------
projet_app = typer.Typer(help="Démarrer, arrêter ou ramener au départ toutes les VM d'un projet.", no_args_is_help=True)
app.add_typer(projet_app, name="projet")
PROJET = typer.Argument(..., help="Nom du projet, ou « sans-projet » pour les VM non rangées")


def _apres_creation(params, hyperviseur: str, lab: str, depart: bool, afficher) -> None:
    """Point de départ demandé : un échec ici ne remet pas en cause la création, qui a réussi."""
    if not depart:
        return
    from forgewright import seance
    try:
        seance.poser_depart(params, hyperviseur, lab, afficher, automatique=True)
    except Exception as exc:  # noqa: BLE001
        afficher(f"  ! point de départ pas pris ({exc}) : à refaire depuis « Gérer » dans Mes VMs")


def _seance(action, message: str, cible: str) -> None:
    from forgewright import seance

    params, journal = _contexte()
    try:
        nombre = action(params, seance)
    except (seance.ErreurSeance, ValueError) as exc:
        journal.error("%s (%s) : %s", message, cible, exc)
        _erreur(exc)
    journal.info("%s (%s) : %d", message, cible, nombre)
    typer.secho(f"{message} : {nombre}.", fg=typer.colors.GREEN)


@projet_app.command("liste")
def projet_liste() -> None:
    """Liste les projets et ce qu'ils contiennent."""
    from forgewright import projets

    params, _ = _contexte()
    from forgewright import catalogue
    projets.synchroniser(params, catalogue.labs(params))
    for projet in [*projets.liste(params), {"id": projets.SANS, "nom": "Sans projet"}]:
        dedans = projets.contenu(params, projet["id"])
        noms = [l["nom"] for l in dedans["labs"]] + [v["nom"] for v in dedans["adoptees"]]
        typer.echo(f"{projet['nom']:<30} {', '.join(noms) or 'vide'}")


@projet_app.command("demarrer")
def projet_demarrer(projet: str = PROJET) -> None:
    """Démarre toutes les VM d'un projet."""
    _seance(lambda p, s: s.demarrer(p, s.contenu(p, projet), typer.echo), "VM démarrées", projet)


@projet_app.command("arreter")
def projet_arreter(projet: str = PROJET) -> None:
    """Arrête proprement toutes les VM d'un projet."""
    _seance(lambda p, s: s.arreter(p, s.contenu(p, projet), typer.echo), "VM arrêtées", projet)


@projet_app.command("poser-depart")
def projet_poser_depart(projet: str = PROJET) -> None:
    """Fait de l'état actuel le nouveau point de départ du projet."""
    _seance(lambda p, s: s.poser_departs(p, s.contenu(p, projet), typer.echo), "Points de départ pris", projet)


@projet_app.command("revenir")
def projet_revenir(projet: str = PROJET, oui: bool = typer.Option(False, "--oui", help="Ne pas demander de confirmation")) -> None:
    """Ramène tout le projet à son point de départ (ce qui a été fait depuis dans les VM est perdu)."""
    if not oui:
        typer.confirm(f"Ramener {projet} à son point de départ ? Ce qui a été fait depuis dans ses VM sera perdu.", abort=True)
    _seance(lambda p, s: s.revenir(p, s.contenu(p, projet), typer.echo), "Infras revenues au départ", projet)


@app.command("fin-de-seance")
def fin_de_seance() -> None:
    """Arrête proprement toutes les VM gérées par ForgeWright, tous projets confondus."""
    _seance(lambda p, s: s.arreter(p, s.tout(p), typer.echo), "VM arrêtées", "toutes")


# --- Une seule VM : machine d'un lab ou VM adoptée (« Mes VMs » de l'interface) ------------------------------
machine_app = typer.Typer(help="Démarrer, arrêter, afficher, photographier ou supprimer une VM (lab ou VM adoptée).",
                          no_args_is_help=True)
app.add_typer(machine_app, name="machine")
LAB_OU_ADOPTEE = typer.Argument(..., help="Nom du lab, ou @vmware / @virtualbox pour une VM adoptée")
MACHINE = typer.Argument(..., help="Nom de la machine")


def _action_vm(action: str, lab: str, machine: str) -> None:
    from forgewright import actions_vm
    from forgewright.constructeur import ErreurConstruction
    from forgewright.lab import ErreurLab
    from forgewright.virtualbox import ErreurVirtualBox
    from forgewright.vmware import ErreurVMware

    params, journal = _contexte()
    try:
        cible = actions_vm.trouver(params, lab, machine)
        if action in ("ouvrir", "fermer"):
            from forgewright import passage
            if cible.hyperviseur != "virtualbox" or not cible.lab:
                raise actions_vm.ErreurAction("Ouverture depuis ce PC : prévue pour les VM d'une infra VirtualBox.")
            if action == "ouvrir":
                passage.ouvrir(params, _maitre(), cible.lab, cible.nom, afficher=typer.echo)
            else:
                passage.fermer(params, cible.lab, cible.nom, afficher=typer.echo)
        elif action in ("supprimer", "reparer"):
            getattr(actions_vm, action)(params, cible, afficher=typer.echo)
        else:
            getattr(actions_vm, action)(cible, afficher=typer.echo)
    except (actions_vm.ErreurAction, ErreurLab, ErreurVirtualBox, ErreurVMware, ErreurConstruction, OSError) as exc:
        journal.error("VM %s (%s) : %s impossible : %s", machine, lab, action, exc)
        _erreur(exc)
    journal.info("VM %s (%s) : %s", cible.nom, lab, action)


@machine_app.command("demarrer")
def machine_demarrer(lab: str = LAB_OU_ADOPTEE, machine: str = MACHINE) -> None:
    """Démarre une VM (fenêtre affichée dans l'hyperviseur si le réglage « fenêtres des VM » est actif)."""
    _action_vm("demarrer", lab, machine)


@machine_app.command("arreter")
def machine_arreter(lab: str = LAB_OU_ADOPTEE, machine: str = MACHINE) -> None:
    """Arrête proprement une VM (comme un appui court sur le bouton), de force si elle ne répond pas."""
    _action_vm("arreter", lab, machine)


@machine_app.command("console")
def machine_console(lab: str = LAB_OU_ADOPTEE, machine: str = MACHINE) -> None:
    """Affiche l'écran de la VM dans l'hyperviseur (la démarre d'abord si elle est éteinte)."""
    _action_vm("console", lab, machine)


@machine_app.command("instantane")
def machine_instantane(lab: str = LAB_OU_ADOPTEE, machine: str = MACHINE) -> None:
    """Prend un instantané de la VM (pour y revenir : gestionnaire d'instantanés de l'hyperviseur)."""
    _action_vm("instantane", lab, machine)


@machine_app.command("reparer")
def machine_reparer(lab: str = LAB_OU_ADOPTEE, machine: str = MACHINE) -> None:
    """Rend à VirtualBox une VM « introuvable » dont les fichiers sont toujours là (aucun fichier effacé)."""
    _action_vm("reparer", lab, machine)


@machine_app.command("ouvrir")
def machine_ouvrir(lab: str = LAB_OU_ADOPTEE, machine: str = MACHINE) -> None:
    """Ouvre GLPI ou Nextcloud depuis ce PC, à travers le pare-feu (VirtualBox). Une cible à la fois par projet."""
    _action_vm("ouvrir", lab, machine)


@machine_app.command("fermer")
def machine_fermer(lab: str = LAB_OU_ADOPTEE, machine: str = MACHINE) -> None:
    """Referme l'accès ouvert par « forgewright machine ouvrir »."""
    _action_vm("fermer", lab, machine)


@machine_app.command("supprimer")
def machine_supprimer(lab: str = LAB_OU_ADOPTEE, machine: str = MACHINE,
                      oui: bool = typer.Option(False, "--oui", help="Ne pas demander de confirmation")) -> None:
    """Supprime une VM et ses disques (refusé si une autre machine du lab en dépend)."""
    if not oui:
        typer.confirm(f"Supprimer définitivement {machine} et ses disques ?", abort=True)
    _action_vm("supprimer", lab, machine)


@virtualbox_app.command("plan-modif")
def virtualbox_plan_modif(fichier: Path = typer.Argument(..., callback=_topologie,
                                                         help="Fichier de topologie modifié")) -> None:
    """Montre ce qui changerait dans le lab VirtualBox déployé avec le fichier modifié (rien n'est touché)."""
    from forgewright import virtualbox_lab as vl
    from forgewright.modifications import comparer

    params, _ = _contexte()
    _, plan = _plan_virtualbox(fichier, params)
    etat = vl.lire_etat(params, plan.lab)
    if "plan" not in etat:
        _erreur(f"Le lab VirtualBox {plan.lab} n'est pas déployé (ou sans plan mémorisé).")
    changements = comparer(etat["plan"], plan)
    if not changements:
        typer.secho(f"Aucun changement : le lab {plan.lab} correspond déjà au fichier.", fg=typer.colors.GREEN)
        return
    for c in changements:
        typer.secho(f"  {'~' if c.possible else 'x'} {c.cible} : {c.resume}",
                    fg=typer.colors.GREEN if c.possible else typer.colors.RED)
        for action in c.actions:
            typer.echo(f"      - {action}")
        if not c.possible:
            typer.echo(f"      non pris en charge : {c.raison}")


@virtualbox_app.command("appliquer")
def virtualbox_appliquer(
    fichier: Path = typer.Argument(..., callback=_topologie, help="Fichier de topologie modifié"),
    oui: bool = typer.Option(False, "--oui", help="Ne pas demander de confirmation"),
    depart: bool = typer.Option(False, "--depart", help="Refaire ensuite le point de départ (projet revenir)"),
) -> None:
    """Applique le fichier modifié au lab VirtualBox : instantanés, changements, contrôle, retour arrière si échec."""
    from forgewright import lab as labs
    from forgewright import virtualbox_lab as vl
    from forgewright import virtualbox_modifications
    from forgewright.constructeur import ErreurConstruction
    from forgewright.modifications import comparer
    from forgewright.virtualbox import ErreurVirtualBox

    params, journal = _contexte()
    topo, plan = _plan_virtualbox(fichier, params)
    etat = vl.lire_etat(params, plan.lab)
    if "plan" not in etat:
        _erreur(f"Le lab VirtualBox {plan.lab} n'est pas déployé (ou sans plan mémorisé).")
    changements = comparer(etat["plan"], plan)
    if not changements:
        typer.secho(f"Aucun changement : le lab {plan.lab} correspond déjà au fichier.", fg=typer.colors.GREEN)
        return
    for c in changements:
        typer.secho(f"  {'~' if c.possible else 'x'} {c.cible} : {c.resume}",
                    fg=typer.colors.GREEN if c.possible else typer.colors.RED)
    if any(not c.possible for c in changements):
        _erreur("Des changements ne sont pas pris en charge : voir « forgewright virtualbox plan-modif ».")
    if not oui:
        typer.confirm(f"Appliquer ces {len(changements)} changement(s) au lab {plan.lab} ?", abort=True)
    suivre = _suivi(params, f"modification-virtualbox-{plan.lab}")
    debut = horloge.secondes()
    try:
        nombre = virtualbox_modifications.appliquer(params, journal, plan, fichier, _maitre(), topo.mode == "examen",
                                                    afficher=suivre)
    except (labs.ErreurLab, ErreurVirtualBox, ErreurConstruction, ErreurCoffre) as exc:
        journal.error("Lab VirtualBox %s : modification annulée : %s", plan.lab, exc)
        _erreur(exc)
    journal.info("Lab VirtualBox %s : %d changement(s) appliqué(s)", plan.lab, nombre)
    _apres_creation(params, "virtualbox", plan.lab, depart, suivre)
    typer.secho(f"{nombre} changement(s) appliqué(s) et vérifié(s) en {(horloge.secondes() - debut) / 60:.0f} min.",
                fg=typer.colors.GREEN)
