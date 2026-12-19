# VForge

[![Tests](https://github.com/lb-infra/vforge/actions/workflows/tests.yml/badge.svg)](https://github.com/lb-infra/vforge/actions/workflows/tests.yml)
[![Licence MIT](https://img.shields.io/badge/licence-MIT-blue.svg)](LICENSE)

**VForge monte automatiquement des infrastructures d'entreprise virtuelles pour s'entraîner au BTS SIO SISR.**
On décrit le lab voulu dans un petit fichier texte ; VForge crée les machines, configure le pare-feu, l'annuaire et
les services, puis vérifie que tout fonctionne. Un lab complet est prêt en 15 à 20 minutes au lieu d'une journée.

```yaml
lab: tp-ad-glpi
profil: 16go
site: { id: 1, domaine: vertex.internal, netbios: VERTEX }
zones:
  serveurs: { vlan: 10 }
  clients:  { vlan: 20, dhcp: { plage: [100, 200], serveur: SRV-DC01 } }
  dmz:      { vlan: 30 }
machines:
  - { nom: SRV-DC01, modele: winserver2025-core, zone: serveurs, ip: 1, roles: [ad-foret, dns, dhcp] }
  - { nom: SRV-GLPI, modele: debian13, zone: serveurs, ip: 10,
      services: [ glpi: { ldap: SRV-DC01, publier: { via: reverse-proxy, https: true } } ] }
  - { nom: SRV-RP, modele: debian13, zone: dmz, ip: 10, services: [reverse-proxy] }
  - { nom: CLI-W11-01, modele: win11, zone: clients, ip: dhcp, domaine: true }
```

```powershell
vforge lab deployer exemples\tp-ad-glpi.yml   # crée et configure tout le lab
vforge lab verifier exemples\tp-ad-glpi.yml   # teste les flux autorisés, les blocages et les services
vforge lab arreter tp-ad-glpi                 # fin du TP : tout est éteint proprement
```

## Ce que fait VForge

- **Réseau :** pare-feu OPNsense multi-zones (serveurs, clients, DMZ, administration), une zone par VLAN, règles par
  alias avec refus par défaut, adressage `10.<site>.<vlan>.0/24` choisi par l'utilisateur.
- **Annuaire :** forêt Active Directory sur Windows Server 2025 (DNS, DHCP, LDAPS), postes Windows 11 et serveurs
  Debian joints au domaine.
- **Services :** GLPI avec authentification LDAP, MariaDB, Nextcloud, reverse proxy et HTTPS par une autorité de
  certification propre au lab.
- **Vérification :** chaque déploiement se termine par des tests automatiques (flux qui doivent passer ou être
  bloqués, services, publication HTTPS).
- **Évolution d'un lab en service :** déplacer un serveur dans un autre VLAN, passer un service en HTTPS, ajouter
  des utilisateurs... avec instantané de sécurité et retour arrière automatique en cas d'écart.
- **Entraînement à l'épreuve E6 :** sujets tirés au sort (évolution, modification, dépannage avec panne injectée),
  minutage des quatre phases, mode opératoire, recette automatique.
- **Sobriété :** aucune machine ne tourne sans utilisation, les modèles inutilisés sont compressés, une commande
  montre ce qui occupe le disque et libère ce qui ne sert plus.
- **Deux hyperviseurs :** VMware Workstation Pro (gratuit) et Proxmox VE 9, avec les mêmes fichiers de lab.

## Prérequis

| Élément | Minimum | Conseillé |
|---|---|---|
| Système | Windows 10 ou 11 (64 bits) | Windows 11 |
| Mémoire vive | 16 Go | 32 Go |
| Disque libre | 150 Go | 250 Go |
| Processeur | virtualisation matérielle activée (VT-x ou AMD-V) | 8 cœurs |
| Logiciels | VMware Workstation Pro (gratuit, site de Broadcom), [Python 3.12 ou plus récent](https://www.python.org/downloads/), [Git](https://git-scm.com/downloads) | - |

Aucun droit administrateur n'est nécessaire pour utiliser VForge. Sous Linux, les tests automatiques passent mais
le déploiement réel n'a pas encore été validé : Windows est la plateforme de référence de cette version.

## Installation

Dans un PowerShell normal (pas en administrateur) :

```powershell
git clone https://github.com/lb-infra/vforge.git C:\Dev\vforge
cd C:\Dev\vforge
python -m venv .venv
.\.venv\Scripts\python -m pip install -e .
.\.venv\Scripts\python -m vforge init
.\.venv\Scripts\python -m vforge diagnostic --corriger
```

VForge se lance toujours par `.\.venv\Scripts\python -m vforge` (noté `vforge` dans la documentation) : cette forme
fonctionne même avec Smart App Control et sans autoriser les scripts PowerShell.

## Premier lab

1. **Créer le coffre de secrets** (mot de passe maître de 12 caractères minimum, enregistré nulle part) :
   `vforge coffre creer`
2. **Récupérer les images officielles :** `vforge depot telecharger debian13` et `vforge depot telecharger opnsense` ;
   pour Windows, télécharger les ISO d'évaluation sur le site de Microsoft puis `vforge depot enregistrer <fichier>.iso`.
3. **Construire les modèles** (une seule fois, 1 h 30 environ, sans surveillance) : `vforge modele preparer`
4. **Déployer un lab :** `vforge lab plan exemples\tp-ad-glpi.yml` pour voir ce qui va être créé, puis
   `vforge lab deployer exemples\tp-ad-glpi.yml`
5. **En fin de TP :** `vforge lab arreter tp-ad-glpi`, et `vforge lab detruire tp-ad-glpi` quand le lab ne sert plus.

Tout est détaillé dans le **[guide de l'étudiant](docs/guide-etudiant.md)** : prérequis, installation pas à pas,
description d'un lab, commandes, Proxmox, sobriété et dépannage.

## Sécurité et licences

- Les secrets (mots de passe, clés, jetons) sont dans un coffre chiffré ; ils n'apparaissent ni dans les journaux,
  ni dans les fichiers de topologie, ni sur la ligne de commande des machines.
- Les images téléchargées sont vérifiées par leur empreinte officielle, les ISO Windows par la signature de Microsoft.
- Les images Windows ne sont **jamais redistribuées** : chacun construit ses modèles depuis les ISO d'évaluation
  officielles de Microsoft, dans le respect de leur licence.
- Signaler une faille : voir [SECURITY.md](SECURITY.md).

## Développement

```powershell
.\.venv\Scripts\python -m pip install -e ".[dev]"
.\.venv\Scripts\python -m pytest -q
```

Les tests tournent automatiquement sous Windows et sous Linux à chaque envoi sur GitHub. Le
[journal de projet](docs/journal-de-projet.md) retrace les choix techniques, les difficultés rencontrées et leurs
solutions.

| Dossier | Contenu |
|---|---|
| `src/vforge/` | code source |
| `exemples/` | labs prêts à l'emploi |
| `tests/` | tests automatisés |
| `docs/` | guide de l'étudiant, journal de projet, planning |

Les données (ISO, modèles, labs, coffre, journaux) vivent hors du dépôt, dans `C:\VForge` (`/srv/vforge` sous
Linux, ou le dossier indiqué par la variable `VFORGE_RACINE`), et ne sont jamais versionnées.

## Licence

VForge est distribué sous [licence MIT](LICENSE) : libre d'utilisation, de modification et de redistribution, à
condition de conserver la mention de copyright. Projet réalisé dans le cadre du BTS SIO option SISR.
