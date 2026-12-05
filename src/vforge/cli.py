"""Ligne de commande de VForge."""

from pathlib import Path

import typer

from vforge import __version__
from vforge.coffre import Coffre, ErreurCoffre, generer_mot_de_passe
from vforge.config import Parametres
from vforge.journal import obtenir_journal
from vforge.topologie import charger

app = typer.Typer(help="VForge : déploiement automatisé de labs réseau.", no_args_is_help=True)
coffre_app = typer.Typer(help="Gérer le coffre de secrets chiffré.", no_args_is_help=True)
app.add_typer(coffre_app, name="coffre")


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


if __name__ == "__main__":
    app()
