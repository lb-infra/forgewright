# Journal de projet VForge

Une entrée par séance de travail : ce qui a été fait, décidé ou bloqué. Ce journal sert de preuve du travail en mode projet pour le portfolio E5.

| Date | Avancement | Décisions | Blocages |
|---|---|---|---|
| 03/12/2026 | Analyse du besoin, architecture, cahier des charges v1 | OPNsense, VMware Workstation + VirtualBox, plan 10.site.VLAN.0/24, domaine .internal | - |
| 04/12/2026 | Nettoyage du poste (22 à environ 235 Go libres), dépôt local `C:\VForge` avec ISO d'évaluation officiels vérifiés, installation de Packer | Licences 100 % officielles (évaluations), domaine nom de domaine personnel, switch Zyxel GS1900-8 | Compte Broadcom en attente pour la mise à jour de VMware |
| 05/12/2026 | Compte GitHub `lb-infra`, dépôt `vforge` privé, lot 0 démarré : structure du projet, modèle de topologie, validation, tests | Pseudonyme pour la confidentialité, dépôt privé jusqu'à la v1 | - |
| 05/12/2026 | Lot 0 suite : configuration des dossiers de données, journal des actions, coffre de secrets chiffré, commandes init/infos/coffre, 17 tests | Lancement par `python -m vforge` (Smart App Control), coffre scrypt + Fernet, aucun secret dans le journal | - |
| 05/12/2026 | Lot 1 démarré : modèle Packer Debian 13 (préconfiguration, préparation, scellement), commandes `modele liste` et `modele construire`, 27 tests | ISO vérifié contre SHA512SUMS officiel, une version par dossier (jamais écrasée), clé SSH ed25519 dans le coffre, mot de passe de construction aléatoire puis verrouillé | - |
| 05/12/2026 | Automatisation des prérequis : `diagnostic` (Python, dossiers, coffre, Packer, VMware, ISO, pare-feu) avec `--corriger`, `depot telecharger` (ISO officiel, reprise après coupure, vérification SHA-512), 33 tests | Tout ce qui est fait à la main pendant le développement doit devenir une commande VForge pour l'utilisateur final | Téléchargement manuel de l'ISO coupé (fin de flux inattendue) |
| 05/12/2026 | Premier modèle Debian 13.8 construit en 4 min 42 s (installation automatique, mises à jour, clé SSH, scellement) | Construction sans interface graphique par défaut (`--afficher` en option), lancement hors Administrateur, Ctrl+C laisse Packer nettoyer, journal Packer écrit en direct | Résolus : Smart App Control bloquait une copie temporaire du module Packer 2.1.7 (la 2.1.6 installée fonctionne) ; Packer bloqué sur « Powering on » en fenêtre Administrateur avec interface VMware ; Ctrl+C laissait une VM orpheline |
