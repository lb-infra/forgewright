# VForge

Déploiement automatisé d'infrastructures réseau virtuelles pour les labs BTS SIO SISR : pare-feu OPNsense multi-zones, Active Directory, postes clients et services (GLPI, reverse proxy, HTTPS), à partir d'un simple fichier de topologie.

> **Statut :** lot 0 en cours (fondations). Le projet n'est pas encore utilisable pour déployer un lab.

## Principe

1. Un lab est décrit dans un fichier YAML, la seule source de vérité.
2. VForge valide le fichier et affiche ce qu'il va faire (le plan).
3. Après accord, il crée les VM à partir de modèles clonés et les configure.
4. Des tests de santé vérifient le résultat.

## Installation (développement)

```powershell
cd C:\Dev\vforge
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

Sous Linux : `source .venv/bin/activate` à la place de la 3e ligne.

## Utilisation

```powershell
vforge valider exemples\tp-ad-glpi.yml
```

## Tests

```powershell
pytest
```

## Organisation

| Dossier | Contenu |
|---|---|
| `src/vforge/` | code source |
| `exemples/` | fichiers de topologie d'exemple |
| `tests/` | tests automatisés |
| `docs/` | journal de projet et documentation |

Les données (ISO, modèles, labs, secrets) vivent hors du dépôt, dans `C:\VForge` (ou `/srv/vforge` sous Linux), et ne sont jamais versionnées.

## Licence

© 2026 lb-infra. Tous droits réservés.
