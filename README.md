# VForge

Déploiement automatisé d'infrastructures réseau virtuelles pour les labs BTS SIO SISR : pare-feu OPNsense multi-zones, Active Directory, postes clients et services (GLPI, reverse proxy, HTTPS), à partir d'un simple fichier de topologie.

> **Statut :** lot 1 en cours (modèles de VM). Le projet n'est pas encore utilisable pour déployer un lab.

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

VForge se lance avec `python -m vforge` (compatible avec Smart App Control sous Windows).

```powershell
python -m vforge diagnostic --corriger               # vérifie tout et corrige ce qui peut l'être
python -m vforge init                                # crée C:\VForge et ses sous-dossiers
python -m vforge infos                               # état des dossiers, ISO présents, coffre
python -m vforge valider exemples\tp-ad-glpi.yml     # vérifie une topologie et affiche l'adressage
python -m vforge coffre creer                        # crée le coffre de secrets chiffré
python -m vforge coffre ajouter lab1/admin --generer # ajoute un mot de passe généré
python -m vforge coffre liste                        # liste les noms des secrets
python -m vforge depot telecharger debian13          # télécharge et vérifie l'ISO officiel
python -m vforge depot enregistrer <iso Windows>     # vérifie la signature Microsoft et enregistre l'empreinte
python -m vforge modele liste                        # modèles disponibles et versions construites
python -m vforge modele construire debian13          # construit le modèle Debian 13 avec le constructeur VForge
python -m vforge modele tester debian13              # vérifie le modèle sur un clone lié jetable
python -m vforge modele preparer                     # construit et teste tous les modèles d'affilée (sans surveillance, bilan à la fin)
python -m vforge lab plan exemples/tp-ad-glpi.yml   # montre ce qu'un lab va créer, sans rien toucher
python -m vforge lab deployer exemples/essai-reseau.yml  # crée les machines manquantes, attend qu'elles soient prêtes
python -m vforge lab etat essai-reseau              # machines, adresses prévues et vues, état
python -m vforge lab verifier exemples/essai-pare-feu.yml  # pings depuis chaque machine, comparés à la politique de filtrage
python -m vforge lab acces exemples/essai-web.yml   # ouvrir depuis le PC les services publiés en HTTPS
python -m vforge lab detruire essai-reseau          # supprime les machines du lab (après confirmation)
python -m vforge modele nettoyer debian13            # aperçu des anciennes versions inutilisées (--appliquer)
python -m vforge essais nettoyer                     # éteint et supprime les clones d'essai restants
```

Le dossier des données peut être changé avec la variable d'environnement `VFORGE_RACINE`.

## Réglages appliqués aux modèles

Les modèles construits par VForge diffèrent d'une installation standard sur quelques points, visibles avec `vforge modele liste` :

- connexion SSH par clé uniquement ;
- Windows : mise en veille et hibernation désactivées. Une VM de labo qui s'endort se retrouve suspendue par VMware ; c'est aussi ce qui interrompait le scellement de Windows 11.

## Sécurité

- Les secrets sont stockés dans un coffre chiffré (scrypt + Fernet : AES-128-CBC et HMAC-SHA256). Le mot de passe maître (12 caractères minimum) n'est enregistré nulle part.
- Le journal des actions (`journaux/vforge-AAAA-MM.log`) ne contient jamais de secret.
- ISO, disques de VM et secrets sont exclus du dépôt Git par `.gitignore`.

## Tests

```powershell
python -m pytest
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
