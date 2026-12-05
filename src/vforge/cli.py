"""Ligne de commande de VForge."""

from pathlib import Path

import typer

from vforge import __version__
from vforge.topologie import charger

app = typer.Typer(help="VForge : déploiement automatisé de labs réseau.", no_args_is_help=True)


@app.command()
def version() -> None:
    """Affiche la version de VForge."""
    typer.echo(f"VForge {__version__}")


@app.command()
def valider(fichier: Path = typer.Argument(..., exists=True, readable=True, help="Fichier de topologie YAML")) -> None:
    """Vérifie un fichier de topologie et affiche le plan d'adressage."""
    topo, erreurs = charger(fichier)
    if erreurs:
        typer.secho(f"{len(erreurs)} erreur(s) dans {fichier.name} :", fg=typer.colors.RED, bold=True)
        for erreur in erreurs:
            typer.echo(f"  - {erreur}")
        raise typer.Exit(code=1)

    typer.secho(f"Topologie « {topo.lab} » valide.", fg=typer.colors.GREEN, bold=True)
    typer.echo(f"Domaine : {topo.site.domaine} ({topo.site.netbios}) - profil {topo.profil} - mode {topo.mode}")
    typer.echo("")
    typer.echo(f"{'Machine':<16}{'Zone':<10}{'VLAN':<6}{'Adresse':<16}Rôles et services")
    for m in topo.machines:
        details = ", ".join(m.roles + [s if isinstance(s, str) else next(iter(s)) for s in m.services])
        vlan = topo.zones[m.zone].vlan
        typer.echo(f"{m.nom:<16}{m.zone:<10}{vlan:<6}{topo.adresse(m):<16}{details}")


if __name__ == "__main__":
    app()
