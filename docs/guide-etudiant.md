# Guide de l'étudiant

Ce guide accompagne pas à pas l'installation et l'utilisation de ForgeWright, de la première installation à
l'entraînement à l'épreuve E6. Dans tout le guide, `forgewright` désigne la commande complète
`.\.venv\Scripts\python -m forgewright`, lancée depuis le dossier de ForgeWright (`C:\Dev\forgewright`). Ajouter `--help` après
n'importe quelle commande affiche ses options.

## Sommaire

1. [Prérequis](#1-prérequis)
2. [Installation](#2-installation)
3. [Comment fonctionne ForgeWright](#3-comment-fonctionne-forgewright)
4. [Préparer les images et les modèles](#4-préparer-les-images-et-les-modèles)
5. [Décrire un lab](#5-décrire-un-lab)
6. [Déployer, vérifier, utiliser](#6-déployer-vérifier-utiliser)
7. [Fin de TP et place disque](#7-fin-de-tp-et-place-disque)
8. [Faire évoluer un lab](#8-faire-évoluer-un-lab)
9. [S'entraîner à l'épreuve E6](#9-sentraîner-à-lépreuve-e6)
10. [Proxmox VE](#10-proxmox-ve)
11. [VirtualBox](#11-virtualbox)
12. [Dépannage](#12-dépannage)
13. [Aide-mémoire](#13-aide-mémoire)

## 1. Prérequis

| Élément | Minimum | Conseillé | Pourquoi |
|---|---|---|---|
| Système | Windows 10 ou 11, 64 bits | Windows 11 | plateforme de référence de cette version |
| Mémoire vive | 16 Go | 32 Go | un lab complet fait tourner 4 à 6 machines |
| Disque libre | 150 Go | 250 Go | modèles (40 à 50 Go), labs, instantanés |
| Processeur | virtualisation matérielle activée | 8 cœurs | sans VT-x ou AMD-V, aucune VM ne démarre |

**Logiciels à installer avant ForgeWright :**

- **VMware Workstation Pro**, gratuit pour tout usage. Il se télécharge sur le site de Broadcom (création d'un compte
  gratuit demandée).
- **Python 3.12 ou plus récent**, depuis [python.org](https://www.python.org/downloads/). À l'installation, cocher
  « Add python.exe to PATH ».
- **Git**, depuis [git-scm.com](https://git-scm.com/downloads), pour récupérer ForgeWright et ses mises à jour.

**Virtualisation matérielle :** si `forgewright diagnostic` la signale désactivée, il faut l'activer dans le BIOS ou
l'UEFI du PC (option « Intel Virtualization Technology », « VT-x » ou « SVM Mode » selon les marques).

Aucun droit administrateur n'est nécessaire pour utiliser ForgeWright : tout se fait dans un PowerShell normal.

## 2. Installation

**Installation simple (recommandée).** La [page de téléchargement](https://lb-infra.github.io/forgewright/#telecharger)
donne trois commandes à copier dans un PowerShell normal (pas en administrateur) :

```powershell
py -m venv "$env:LOCALAPPDATA\ForgeWright\python"
& "$env:LOCALAPPDATA\ForgeWright\python\Scripts\python.exe" -m pip install https://github.com/lb-infra/forgewright/releases/download/v2.9.0/forgewright-2.9.0-py3-none-any.whl
& "$env:LOCALAPPDATA\ForgeWright\python\Scripts\python.exe" -m forgewright raccourci --bureau
```

La première crée un environnement Python réservé à ForgeWright, la deuxième y installe la version publiée sur GitHub,
la troisième ajoute le raccourci **ForgeWright** au menu Démarrer et au Bureau. Le raccourci ouvre l'interface dans le
navigateur, sans fenêtre de console. Sous Linux, mêmes étapes avec `python3 -m venv ~/.local/share/forgewright/python`
(voir la page de téléchargement) ; le raccourci s'ajoute à la liste des applications.

Pourquoi pas un `.exe` : Smart App Control bloque tout exécutable non signé, sans exception possible. ForgeWright n'en
contient aucun : seul Python (signé par la Python Software Foundation) s'exécute.

**Installation depuis le code source** (pour modifier ForgeWright) :

```powershell
git clone https://github.com/lb-infra/forgewright.git C:\Dev\forgewright
cd C:\Dev\forgewright
python -m venv .venv
.\.venv\Scripts\python -m pip install -e .
```

Ces commandes récupèrent ForgeWright, créent un environnement Python isolé (`.venv`) et y installent ForgeWright avec ses
dépendances. On n'active pas l'environnement avec `Activate.ps1` : Windows bloque souvent les scripts PowerShell, et
la forme `.\.venv\Scripts\python -m forgewright` fonctionne partout, y compris avec Smart App Control.

**Premiers réglages :**

```powershell
.\.venv\Scripts\python -m forgewright init
.\.venv\Scripts\python -m forgewright coffre creer
.\.venv\Scripts\python -m forgewright diagnostic --corriger
```

- `init` crée les dossiers de données dans `C:\ForgeWright` : dépôt d'images, modèles, modèles compressés, labs, coffre,
  journaux. La variable d'environnement `FORGEWRIGHT_RACINE` permet d'en choisir un autre (un second disque par exemple).
- `coffre creer` crée le coffre chiffré où ForgeWright range les mots de passe, clés et jetons des labs. Il demande un
  **mot de passe maître** de 12 caractères minimum. Il n'est enregistré nulle part : le perdre, c'est perdre l'accès
  aux secrets des labs (les labs eux-mêmes peuvent être recréés).
- `diagnostic --corriger` vérifie Python, les dossiers, le coffre, VMware, les images et le pare-feu de Windows, et
  corrige ce qui peut l'être.

**Mettre à jour ForgeWright plus tard :** installation simple, relancer la deuxième commande avec l'adresse de la
nouvelle version (page de téléchargement) ; depuis le code source :

```powershell
cd C:\Dev\forgewright
git pull
.\.venv\Scripts\python -m pip install -e .
```

## 3. Comment fonctionne ForgeWright

1. **Un fichier décrit le lab.** Zones réseau, machines, rôles et services sont écrits dans un fichier YAML. C'est la
   seule source de vérité : ForgeWright calcule tout le reste (adresses, règles du pare-feu, ordre des étapes).
2. **Des modèles servent de base.** Chaque système (Debian, Windows Server, Windows 11, OPNsense) est installé une
   seule fois, automatiquement, puis « scellé » : pour Windows, sysprep lui donne une identité neuve à chaque copie.
3. **Les machines sont des clones liés.** Un clone lié ne stocke que ses différences avec le modèle : il est créé en
   une seconde et ne pèse que quelques Go. C'est pourquoi un modèle utilisé par un lab ne doit être ni modifié, ni
   déplacé, ni supprimé.
4. **Chaque clone se personnalise au premier démarrage :** nom, adresse, mot de passe et clés SSH qui lui sont
   propres. Ces valeurs passent par des variables de VMware (ou un fichier déposé par l'agent invité sous Proxmox),
   effacées aussitôt lues.
5. **Les rôles sont appliqués dans l'ordre :** pare-feu, contrôleur de domaine, DNS, DHCP, bases de données,
   applications, reverse proxy, jonctions au domaine.
6. **Tout est vérifié.** Chaque déploiement se termine par des tests : flux qui doivent passer, flux qui doivent être
   bloqués, services, publication HTTPS. Chaque ligne affiche `ok` ou `ÉCART`.

Relancer une commande ne refait que ce qui manque : après une erreur, on corrige la cause et on relance la même
commande, qui reprend où elle s'était arrêtée.

## 4. Préparer les images et les modèles

**Images officielles** (rangées dans `C:\ForgeWright\depot\iso`) :

- Debian et OPNsense : `forgewright depot telecharger debian13` et `forgewright depot telecharger opnsense`. ForgeWright télécharge
  la version la plus récente et vérifie son empreinte officielle ; un téléchargement coupé reprend où il s'était
  arrêté.
- Windows Server 2025 et Windows 11 : télécharger soi-même les ISO **d'évaluation** sur le site de Microsoft
  (Evaluation Center), les copier dans `C:\ForgeWright\depot\iso`, puis `forgewright depot enregistrer <fichier>.iso`. ForgeWright
  vérifie la signature numérique de Microsoft. Les images Windows ne sont jamais redistribuées avec ForgeWright.

**Construire les modèles** (une seule fois) :

```powershell
.\.venv\Scripts\python -m forgewright modele preparer
```

La commande construit puis teste chaque modèle d'affilée, garde le PC éveillé et écrit un bilan dans les journaux :
on la lance, on peut partir. Un échec n'arrête pas les modèles suivants.

| Modèle | Système | Durée mesurée |
|---|---|---|
| `debian13` | Debian 13 | 4 min |
| `opnsense` | pare-feu OPNsense | 12 min |
| `winserver2025-core` | Windows Server 2025 sans interface graphique | 7 à 10 min |
| `winserver2025-gui` | Windows Server 2025 avec interface graphique | 12 à 18 min |
| `win11` | Windows 11 Entreprise | 35 min |

**Réglages imposés aux modèles**, visibles avec `forgewright modele liste` : connexion SSH par clé uniquement (mots de
passe refusés en SSH) et, pour Windows, mise en veille désactivée (une VM de labo qui s'endort est suspendue par
l'hyperviseur). Le modèle Windows 11 contourne les contrôles TPM et Secure Boot : il est réservé aux labs.

**Entretien :**

- `forgewright modele liste` : modèles, versions et état (prêt ou compressé).
- `forgewright modele tester <modèle>` : contrôles de sécurité sur un clone jetable (SID neuf, clés SSH propres, comptes).
- Les anciennes versions sont supprimées automatiquement après chaque construction, dès qu'aucun lab ne les utilise.

## 5. Décrire un lab

ForgeWright est livré avec des labs d'exemple : `forgewright exemples` les liste, et les commandes acceptent leur nom
seul (`forgewright lab deployer tp-ad-glpi`). Pour en adapter un, `forgewright exemples --copier tp-ad-glpi` le
recopie dans `C:\ForgeWright\infras`, où l'interface le présente comme « mon infra » (le déploiement depuis l'interface
fait cette copie tout seul). Exemple complet (`tp-ad-glpi.yml`) :

```yaml
lab: tp-ad-glpi              # nom du lab : minuscules, chiffres et tirets
profil: 16go                 # 16go ou 32go : mémoire donnée à chaque machine selon le PC
mode: examen                 # examen : mots de passe simples affichés ; standard : mots de passe générés
site:
  id: 1                      # plan d'adressage 10.1.x.x
  domaine: vertex.internal
  netbios: VERTEX
zones:                       # le VLAN donne le 3e octet, passerelle en .254
  serveurs: { vlan: 10 }
  clients:  { vlan: 20, dhcp: { plage: [100, 200], serveur: SRV-DC01 } }
  dmz:      { vlan: 30 }
  admin:    { vlan: 99 }
pare-feu:
  type: opnsense
  regles: base
machines:
  - nom: SRV-DC01
    modele: winserver2025-core
    zone: serveurs
    ip: 1                    # 10.1.10.1
    roles: [ad-foret, dns, dhcp]
  - nom: SRV-GLPI
    modele: debian13
    zone: serveurs
    ip: 10
    services:
      - glpi: { ldap: SRV-DC01, publier: { via: reverse-proxy, https: true } }
  - nom: SRV-RP
    modele: debian13
    zone: dmz
    ip: 10
    services: [reverse-proxy]
  - nom: CLI-W11-01
    modele: win11
    zone: clients
    ip: dhcp
    domaine: true            # jointe au domaine vertex.internal
```

| Clé d'une machine | Valeurs possibles |
|---|---|
| `modele` | `debian13`, `winserver2025-core`, `winserver2025-gui`, `win11` (le pare-feu `opnsense` est ajouté par ForgeWright) |
| `roles` (Windows Server) | `ad-foret`, `dns`, `dhcp` |
| `services` (Debian) | `glpi`, `mariadb`, `nextcloud`, `reverse-proxy`, `proxmox` |
| `ip` | numéro de l'hôte dans la zone, ou `dhcp` |
| `domaine` | `true` pour joindre la machine au domaine (Windows ou Debian) |
| `zone` | une zone du fichier ; `nat` pour un hôte Proxmox ; `nat` ou `pont` pour toutes les machines d'un lab sans pare-feu |

**Bonnes pratiques reprises par ForgeWright :** un domaine en `.internal` (réservé à cet usage) plutôt qu'en `.local`
(réservé à mDNS) ; refus par défaut sur le pare-feu, seuls les flux nécessaires sont ouverts ; base de données jamais
exposée en DMZ.

**Avant de déployer :**

- `forgewright valider <fichier>` signale les erreurs (adresse en double, zone inconnue, base exposée en DMZ...) et
  affiche le plan d'adressage.
- `forgewright lab plan <fichier>` montre les réseaux, les machines, leurs adresses et la mémoire nécessaire, sans rien
  créer.

## 6. Déployer, vérifier, utiliser

| Commande | Effet |
|---|---|
| `forgewright lab deployer <fichier>` | crée et configure le lab ; relancée, ne refait que ce qui manque |
| `forgewright lab verifier <fichier>` | teste flux, blocages, services et publication HTTPS |
| `forgewright lab fiche <fichier>` | rôle, zone, adresses, services, comptes et flux de chaque machine (mots de passe masqués ; `--secrets` pour les voir, `--sortie fiche.md` pour une version Markdown sans mot de passe) |
| `forgewright lab acces <fichier>` | comment ouvrir depuis le PC les services publiés en HTTPS (fichier hosts, autorité de certification du lab) ; rien n'est modifié sans l'utilisateur |
| `forgewright lab console <lab> <machine>` | ouvre la machine dans VMware Workstation et rappelle le compte à utiliser |
| `forgewright lab etat <lab>` | machines, adresses prévues et vues, état |
| `forgewright web` | interface locale (voir plus bas) |

Les machines des labs apparaissent dans la bibliothèque de VMware Workstation, dans un dossier **ForgeWright** avec un
sous-dossier par lab. La bibliothèque n'est mise à jour que Workstation fermé (sinon `forgewright lab bibliotheque` plus
tard), car Workstation la réécrit en quittant.

**Interface :** double-clic sur l'icône ForgeWright (ou `forgewright web`). Elle s'ouvre dans sa propre fenêtre, joignable
depuis ce PC seulement. Le mot de passe maître est demandé une fois à l'ouverture, puis gardé en mémoire jusqu'à la
fermeture (ou « Verrouiller »). Quand une tâche tourne, une pastille en bas à droite montre son avancement.

| Page | Contenu |
|---|---|
| Créer mon lab, Mes VMs | page ouverte au lancement, sur Mes VMs ; les deux onglets mènent au haut et au bas de la même page |
| Infos | premiers pas, ressources du PC, « Comment ça marche » (affichée d'office au tout premier lancement) |
| Créer mon lab | à gauche, « Mon PC » (hyperviseur, pare-feu du projet, mémoire, disque) ; à droite, le projet, puis l'onglet « Une VM » ou « Une infra », le bouton Créer et le suivi |
| Mes VMs (bas de la même page) | VM rangées par projet : démarrer, arrêter, écran, connexion (adresse et mots de passe), plus (instantané, modification, suppression) ; « Gérer » un projet : point de départ, dupliquer, partager, schéma réseau, nom ; « Fin de séance » éteint tout |
| Modèles | préparer un modèle, ajouter un ISO Windows |
| Guide | explication de chaque champ ; les « ? » y mènent |

Un champ vide prend la valeur écrite en gris. L'interface écrit le fichier de l'infrastructure dans
`C:\ForgeWright\infras` : on peut le relire, le modifier à la main ou le déployer en ligne de commande. « Modifier », dans
Mes VMs, rouvre une infra en place : instantané avant, retour arrière automatique si un contrôle échoue.

**VM seule, sans pare-feu :** l'onglet « Une VM » écrit un fichier avec `pare-feu: { type: aucun }`. La machine est en `zone:
nat` (Internet à travers le PC) ou `zone: pont` (bridge, même réseau que le PC), toujours avec `ip: dhcp`. Active Directory, DHCP,
MariaDB à part et reverse proxy demandent des adresses fixes, donc le pare-feu. Sous VirtualBox, les VM en NAT ne se voient
pas entre elles, et le site d'un GLPI ou d'un Nextcloud s'ouvre sur `http://127.0.0.1:<port>`.

**Machine libre :** ForgeWright crée une machine vide dans la zone choisie, avec l'ISO de votre choix ; vous installez
le système dans sa fenêtre, avec l'adresse indiquée sur sa fiche. Sur une Debian, vous pouvez aussi demander des
paquets en plus (installés avec apt) et un script à exécuter.

## 7. Fin de TP et place disque

**Aucune machine ne doit tourner sans utilisation.** En fin de TP :

```powershell
.\.venv\Scripts\python -m forgewright lab arreter tp-ad-glpi
```

Les machines s'éteignent proprement, dans l'ordre inverse du démarrage : postes, serveurs, annuaire, puis pare-feu.
Une machine suspendue est d'abord reprise puis éteinte. Les machines ne gardent aucun fichier de mémoire sur le
disque. `forgewright lab arreter --tous` éteint tous les labs, `forgewright lab demarrer <lab>` les rallume (pare-feu d'abord).

**Voir et libérer la place :**

```powershell
.\.venv\Scripts\python -m forgewright espace
.\.venv\Scripts\python -m forgewright espace --liberer
```

`espace` montre ce qu'occupent les modèles, les labs, le dépôt et les journaux, et ce qui peut partir sans rien
casser. `--liberer` fait ce ménage après confirmation : anciennes versions de modèles, images retéléchargeables,
journaux de plus de 14 jours, mémoire des labs suspendus, modèles inutilisés depuis 30 jours. Un lab terminé se
supprime avec `forgewright lab detruire <lab>` (les modèles restent).

**Modèles compressés :** un modèle qu'aucun lab n'utilise peut être compressé (`forgewright modele compresser <modèle>
--appliquer`) : il ne reste que son paquet, environ 25 % plus petit pour Windows, 50 à 70 % pour Debian et
OPNsense. Au déploiement suivant, ForgeWright le décompresse tout seul en quelques minutes, après avoir vérifié son
empreinte, au lieu de le reconstruire. `forgewright modele fiche <modèle>` décrit le paquet (système, matériel, réglages,
logiciels inclus, empreinte, licence).

Avant de créer des machines, ForgeWright vérifie qu'il reste assez de place sur le disque et refuse de commencer sinon.

## 8. Faire évoluer un lab

Pour répondre à une demande du type « déplacer GLPI dans un nouveau VLAN » ou « passer GLPI en HTTPS » :

1. Copier le fichier du lab et y faire le changement.
2. `forgewright lab plan-modif <fichier modifié>` liste chaque changement et les actions prévues ; un changement non pris en
   charge est refusé avec la marche à suivre. Rien n'est touché.
3. `forgewright lab appliquer <fichier modifié>` prend un instantané de sécurité, applique, puis vérifie. Au moindre écart,
   le lab revient tout seul à son état d'avant.

Les exemples `essai-web-modif.yml`, `essai-https-modif.yml` et `essai-web-nextcloud.yml` montrent trois évolutions.

**Instantanés manuels**, pour essayer librement et revenir en une minute : `forgewright lab instantane <lab> <nom>`,
`forgewright lab restaurer <lab> <nom>`, `forgewright lab instantanes <lab>`, `forgewright lab supprimer-instantane <lab> <nom>`.

## 9. S'entraîner à l'épreuve E6

**Dans l'application (VirtualBox et VMware) :** dans Mes VMs, clique sur **S'entraîner** à côté du projet.

1. Choisis un type de sujet, ou « Surprends-moi », puis « À mon rythme » (avec une aide pas à pas) ou « Comme à l'examen ».
2. ForgeWright prend un instantané de tes VM, installe la panne si c'est un dépannage, et affiche le sujet.
3. Travaille dans tes VM, puis clique sur **Vérifier mon travail**. La cause de la panne ne s'affiche que si tu la demandes.
4. Télécharge le compte rendu, puis termine : tes VM reviennent comme avant, ou tu gardes ton travail.

Tant qu'un exercice est en cours, le projet ne peut être ni modifié ni ramené à son point de départ.

**En ligne de commande :**

Le mode entraînement tire au sort un sujet adapté au lab, injecte une panne s'il s'agit d'un dépannage, minute les
quatre phases de l'épreuve, puis vérifie le travail.

| Commande | Effet |
|---|---|
| `forgewright entrainement sujets <fichier>` | sujets possibles pour ce lab |
| `forgewright entrainement demarrer <fichier>` | instantané, tirage du sujet (`--sujet`, `--type evolution`, `modification` ou `depannage`), minutage ; `--examen` : conditions d'examen, ni procédure ni questions |
| `forgewright entrainement etat <lab>` | phase en cours, temps restant, questions probables pendant l'entretien |
| `forgewright entrainement procedure <lab>` | mode opératoire : notions, schéma, commandes expliquées, méthode graphique, pièges ; pour un dépannage, la méthode sans la panne |
| `forgewright entrainement recette <lab>` | tests du sujet, cause de la panne révélée, compte rendu Markdown |
| `forgewright entrainement terminer <lab>` | retour à l'état d'avant l'exercice (`--garder` conserve le travail) |

| Phase | Minutes |
|---|---|
| Préparation : analyse de l'expression des besoins | 0 à 30 |
| Entretien sur la démarche envisagée | 30 à 50 |
| Réalisation seul (1 h, plus 10 min en cas d'aléa) | 50 à 120 |
| Recette et explicitation | 120 à 140 |

## 10. Proxmox VE

ForgeWright déploie les mêmes labs dans Proxmox VE 9, avec le même fichier : seul le numéro de site change. Les machines
sont pilotées par l'API de Proxmox (jeton d'API rangé dans le coffre, certificat épinglé) et par l'agent invité QEMU.
Chaque zone devient une étiquette VLAN sur le pont `vmbr1`.

Dans cette version, l'hôte Proxmox est lui-même déployé par ForgeWright comme une VM de VMware Workstation
(`exemples\essai-proxmox.yml`, profil `32go`, 16 Go pour Proxmox). La connexion à un Proxmox existant (serveur de
l'établissement, mini-PC) est prévue pour une prochaine version.

| Étape | Commande |
|---|---|
| Déployer l'hôte | `forgewright lab deployer exemples\essai-proxmox.yml` |
| Vérifier l'API | `forgewright proxmox verifier essai-proxmox` |
| Créer le pont des zones | `forgewright proxmox reseau essai-proxmox` |
| Modèles | `forgewright proxmox modele-debian essai-proxmox`, `modele-opnsense`, `modele-windows essai-proxmox <modèle>` |
| Déployer un lab | `forgewright proxmox deployer essai-proxmox exemples\pve-recette.yml` |
| Arrêter, rallumer | `forgewright proxmox arreter` et `forgewright proxmox demarrer`, mêmes arguments |
| Commande dans une machine | `forgewright proxmox executer essai-proxmox <fichier> <machine> '<commande>'` |
| Détruire | `forgewright proxmox detruire essai-proxmox <fichier>` |

Interface web de Proxmox : `https://<adresse de SRV-PVE>:8006`, compte `admin`, domaine « Proxmox VE authentication
server ». Pour faire tourner Proxmox dans Workstation, Hyper-V et la sécurité basée sur la virtualisation doivent
être désactivés sur le PC (`forgewright diagnostic` le vérifie).

## 11. VirtualBox

Oracle VirtualBox 7 est le troisième hyperviseur de ForgeWright, libre et gratuit, pour les PC où VMware Workstation
n'est pas disponible. Il reprend les mêmes fichiers de lab et le même principe, sans Extension Pack :

| Élément | Avec VirtualBox |
|---|---|
| Modèles | construits une fois depuis les mêmes images officielles, avec un instantané de base |
| Clones | clones liés depuis l'instantané de base (moins d'une seconde par machine) |
| Zones | un réseau interne VirtualBox par zone (`forgewright-<lab>-<zone>`), isolé du PC et des autres zones |
| Configuration des machines | propriétés invitées `/ForgeWright/*`, lues dans la VM par les Guest Additions |
| Contrôle | commandes lancées dans les machines par `VBoxManage guestcontrol` |

Disponible aujourd'hui : modèles Debian 13, Windows Server 2025 Core et GUI, OPNsense ; labs avec pare-feu
(il relie les zones et les mène à Internet par sa carte NAT), rôles et services (annuaire, DNS, DHCP, LDAPS, GLPI...),
avec les mêmes scripts que sous VMware, et accès depuis le PC aux services publiés par le reverse proxy. Pas encore :
service Proxmox imbriqué, Windows 11 (installation bloquée par le disque virtuel sous VirtualBox 7.2 : utiliser VMware
ou Proxmox pour les postes Windows 11).

Accès depuis le PC : les réseaux internes de VirtualBox sont isolés du PC ; ForgeWright redirige les ports 443 et 80 de
`127.0.0.1` (ou les suivants s'ils sont pris : 8443, 8080...) vers la carte NAT du pare-feu, qui publie déjà le reverse
proxy. `forgewright virtualbox acces <fichier>` donne la ligne du fichier hosts (vers 127.0.0.1) et l'import de l'AC.

VirtualBox et VMware ne peuvent pas faire tourner de VM en même temps (la virtualisation du processeur sert à
un seul hyperviseur) : ForgeWright refuse de démarrer un lab VirtualBox tant qu'une VM VMware est allumée.

| Commande | Rôle |
|---|---|
| `forgewright virtualbox verifier` | vérifie VirtualBox (version, virtualisation, CD des Guest Additions) |
| `forgewright virtualbox modele debian13 opnsense winserver2025-core` | construit puis teste les modèles demandés |
| `forgewright virtualbox deployer exemples\essai-reseau.yml` | déploie le lab, attend les machines, contrôle le réseau |
| `forgewright virtualbox etat <lab>` | machines du lab et leur état (sans nom : liste des labs) |
| `forgewright virtualbox controler <lab>` | contrôle depuis chaque machine : passerelle, Internet, autres machines (ping, ou port SSH vers un Windows) |
| `forgewright virtualbox acces <fichier>` | ouvrir depuis le PC les services publiés (hosts, AC du lab) |
| `forgewright virtualbox arreter <lab>` / `demarrer <lab>` | éteint proprement / rallume le lab |
| `forgewright virtualbox detruire <lab>` | supprime les machines du lab (les modèles restent) |

Les labs VirtualBox sont rangés dans `C:\ForgeWright\virtualbox\labs`, les modèles dans
`C:\ForgeWright\virtualbox\modeles`, et les journaux de construction et de déploiement dans `C:\ForgeWright\journaux`
(`construction-virtualbox-...`, `deploiement-virtualbox-...`).

## 12. Dépannage

Tout ce que fait ForgeWright est écrit dans `C:\ForgeWright\journaux` : on commence toujours par là, puis on relance la même
commande.

| Fichier | Contenu |
|---|---|
| `forgewright-<année>-<mois>.log` | journal général de toutes les commandes |
| `deploiement-<lab>-<date>.log` | déroulé d'un déploiement |
| `modification-<lab>-<date>.log` | déroulé d'une modification, retour arrière compris |
| `verification-<lab>-<date>.log` | résultat de chaque test |
| `construction-<modèle>-<date>.log`, `bilan-<date>.txt` | construction des modèles |
| `C:\ForgeWright\labs\<lab>\<machine>\role-<rôle>.log` | sortie détaillée d'un rôle dans la machine |

**Outils :** `forgewright diagnostic` (état du poste), `forgewright lab diagnostic <lab> <machine>` (démarrage, réseau et
filtrage d'une machine, même sans réseau), `forgewright ecran` (capture de l'écran des machines en construction),
`forgewright lab console <lab> <machine>`.

| Symptôme | Cause probable | Que faire |
|---|---|---|
| « Mot de passe maître incorrect » | erreur de saisie | le retaper ; il n'est récupérable nulle part |
| Le lab ne tient pas en mémoire | un autre lab tourne | `forgewright lab arreter <autre lab>` |
| « Espace disque insuffisant » | disque presque plein | `forgewright espace`, puis `forgewright espace --liberer` |
| `ÉCART` sur un flux après une modification | règle manquante ou service arrêté | lire le journal de modification ; le lab est déjà revenu à son instantané |
| Une construction de modèle n'avance plus | écran bloqué dans la VM | `forgewright ecran` pour voir l'écran, puis Ctrl+C : la construction inachevée est supprimée |
| Les machines n'apparaissent pas dans Workstation | Workstation était ouvert | le fermer, puis `forgewright lab bibliotheque` |
| Proxmox refuse la connexion web | mauvais domaine | choisir « Proxmox VE authentication server » |
| Le PC n'ouvre pas `https://glpi...` | fichier hosts ou autorité non importés | suivre `forgewright lab acces` |

## 13. Aide-mémoire

| Commande | Rôle |
|---|---|
| `init`, `diagnostic --corriger`, `infos`, `version` | installer, vérifier et corriger le poste |
| `coffre creer / liste / lire / ajouter / supprimer` | coffre chiffré des secrets |
| `depot telecharger <modèle>`, `depot enregistrer <iso>`, `depot nettoyer` | images officielles |
| `modele preparer / construire / tester / liste / nettoyer` | construire et entretenir les modèles |
| `modele compresser / decompresser / fiche / empaqueter` | modèles compressés |
| `valider <fichier>`, `lab plan <fichier>` | contrôler un fichier de lab, voir le plan |
| `lab deployer / verifier / fiche / acces <fichier>` | créer, tester et utiliser un lab |
| `lab arreter / demarrer / etat / console / detruire <lab>` | cycle de vie d'un lab |
| `lab plan-modif / appliquer <fichier>` | faire évoluer un lab en service |
| `lab instantane / restaurer / instantanes / supprimer-instantane` | instantanés |
| `lab bibliotheque` | ranger les machines dans la bibliothèque de Workstation |
| `espace`, `espace --liberer`, `essais nettoyer` | place disque |
| `entrainement sujets / demarrer / etat / procedure / recette / terminer` | entraînement à l'E6 |
| `proxmox verifier / reseau / modele-* / deployer / arreter / demarrer / executer / detruire` | Proxmox VE |
| `lab diagnostic`, `ecran`, `ssh` | diagnostic |
| `web`, `raccourci [--bureau / --retirer]` | interface locale et son raccourci |
| `exemples [--copier <nom>]` | labs d'exemple livrés |
