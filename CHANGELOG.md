# Notes de version

Les versions suivent le [versionnage sémantique](https://semver.org/lang/fr/) : le premier chiffre change quand un
fichier de lab ou une commande existante cesse de fonctionner comme avant.

## 2.4.0 - 21/12/2026

Version téléchargeable : installation en trois commandes sous Windows et Linux, raccourci, interface complète.

- **Interface** refaite en assistant, dans la charte « Braise » : accueil (hyperviseurs détectés, création du coffre,
  labs déployés), modèles de VM (état VMware et VirtualBox, construction, enregistrement d'un ISO Windows), catalogue
  d'infrastructures (chiffres clés, plan réseau, flux ouverts, fiche de chaque machine, compatibilité par hyperviseur),
  déploiement suivi en direct, page de lab (état, vérification, démarrage, arrêt, destruction confirmée, accès HTTPS
  depuis le PC, mots de passe à la demande). Chaque action affiche la commande équivalente.
- Les actions lancent la commande ForgeWright dans un processus à part ; le mot de passe maître lui parvient par un tube
  (entrée standard), jamais en argument, variable d'environnement ou fichier. Politique de sécurité du contenu stricte
  (styles, scripts et polices servis par l'interface, aucun appel extérieur).
- `forgewright raccourci [--bureau] [--retirer]` : ForgeWright dans le menu Démarrer (Windows, sans console) ou la
  liste des applications (Linux). Fonctionne avec Smart App Control : seul Python, signé, s'exécute.
- Les exemples sont livrés dans le paquet : `forgewright exemples [--copier <nom>]`, et toutes les commandes acceptent
  le nom d'un exemple (`forgewright lab deployer essai-glpi`). Les anciens chemins `exemples\...` restent acceptés,
  y compris ceux enregistrés par les labs déjà déployés.
- Publication automatique : un tag `vX.Y.Z` construit et essaie le paquet, publie la release GitHub avec le fichier
  `.whl`, les empreintes SHA-256 et une attestation de provenance. Site du projet sur GitHub Pages, avec la page de
  téléchargement.
- Linux : données dans `~/ForgeWright` par défaut (sans droits administrateur) ; `/srv/forgewright` reste utilisé s'il
  existe.

## 2.3.0 - 21/12/2026

Version de finalisation : contrôles complets sous VirtualBox, dépendances à jour.

- `forgewright virtualbox controler` et le déploiement VirtualBox contrôlent aussi les services, comme
  `forgewright lab verifier` : flux de service et port témoin, GLPI et Nextcloud qui répondent, services publiés
  ouverts en HTTPS depuis ce PC (127.0.0.1, certificat vérifié avec l'AC du lab).
- Dépendances : cryptography 49 et paramiko 5 au minimum (failles connues dans les versions antérieures,
  relevées par pip-audit et les alertes du dépôt).
- Labs VirtualBox : les VM sont rangées directement dans `labs\<lab>\` (plus de sous-dossiers par groupe).

## 2.2.0 - 21/12/2026

Troisième hyperviseur : Oracle VirtualBox 7 (libre et gratuit), sans Extension Pack.

### VirtualBox

- `forgewright virtualbox verifier` : VBoxManage, version, virtualisation matérielle, CD des Guest Additions.
- `forgewright virtualbox modele-debian` : modèle Debian 13 construit dans VirtualBox (préconfiguration servie au
  NAT de VirtualBox, Guest Additions compilées depuis le CD fourni), instantané de base pour les clones liés, puis
  test sur un clone d'essai configuré par les propriétés invitées /ForgeWright/*.
- `forgewright virtualbox modele <noms>` : construit et teste d'affilée les modèles VirtualBox, Debian 13 et Windows
  (Server 2025 Core et GUI) : mêmes réponses automatiques que sous VMware, Guest Additions installées
  après l'installation (certificats d'Oracle approuvés), clones configurés par les propriétés invitées.
- Disque des modèles en SATA (le contrôleur NVMe de VirtualBox pouvait se figer au redémarrage) ; disque de la
  préconfiguration Debian passé en variable (/dev/sda sous VirtualBox, /dev/nvme0n1 sous VMware).
- Sans Extension Pack : clavier virtuel et captures d'écran par VBoxManage controlvm, commandes dans les VM par
  VBoxManage guestcontrol.
- Windows : VBoxControl lu dans System32 (Guest Additions 7.x), vérification des propriétés invitées dès la
  construction, 4 processeurs virtuels ; surveillance de l'installation (arrêt immédiat si le disque virtuel
  se fige ou n'est jamais écrit, avec capture d'écran).
- Labs sous VirtualBox : `forgewright virtualbox deployer <fichier>` (clones liés des modèles, un réseau interne
  par zone, configuration par les propriétés invitées, contrôle par pings depuis chaque machine), `etat`,
  `controler`, `arreter`, `demarrer`, `detruire`.
- Modèle OPNsense sous VirtualBox (`forgewright virtualbox modele opnsense`) : installateur piloté au clavier
  virtuel avec captures, Guest Additions par le greffon officiel os-virtualbox, configuration des clones par les
  propriétés invitées. Dans un lab VirtualBox, le pare-feu relie les zones (réseaux internes) et les mène à
  Internet par sa carte NAT ; contrôle de la passerelle, d'Internet et de la politique « base » entre zones.
- Rôles et services dans les labs VirtualBox (annuaire, DNS, DHCP, jonction, GLPI, web, MariaDB...) : mêmes
  scripts que sous VMware, déposés et lancés par `VBoxManage guestcontrol` (copyto, copyfrom, run ; compte du
  domaine passé en --domain). Un rôle qui redémarre la machine s'arrête tout de suite si son journal contient
  déjà une erreur. Service Proxmox imbriqué pas encore pris en charge.
- Accès depuis le PC aux services publiés par un lab VirtualBox : redirection de la carte NAT du pare-feu
  (127.0.0.1:443 et 80, ou les ports libres suivants) vers la publication 80/443 du reverse proxy ;
  `forgewright virtualbox acces <fichier>` donne la ligne hosts et l'import de l'AC du lab.
- Windows 11 mis de côté sous VirtualBox 7.2 : installation figée sur SATA (« AHCI Port 0 reset »), disque
  invisible pour l'installation sur NVMe (même avec ICH9) et LSI Logic SAS. Postes Windows 11 : VMware ou Proxmox.

## 2.1.0 - 20/12/2026

Fin du changement de nom : les noms techniques inscrits dans les machines passent eux aussi de VForge à
ForgeWright. Les fichiers de lab et les commandes ne changent pas ; **les modèles sont à reconstruire**.

### Changements

- Dans les machines : compte d'automatisation `forgewright` des Debian, dossier `C:\ForgeWright` des Windows,
  variables `guestinfo.forgewright.*`, tâches planifiées `ForgeWrightAgent` et `ForgeWrightScellement`, scripts de
  premier démarrage d'OPNsense, descriptions des règles du pare-feu (« ForgeWright : ... »), instantanés
  `forgewright-*`.
- Sous Proxmox : stockage `forgewright` et jeton d'API `admin@pve!forgewright`.
- Sur le PC : clé SSH `ssh/forgewright` dans le coffre, marqueur `# forgewright <lab>` dans le fichier hosts,
  certificat `ac-forgewright-<lab>.crt`, règle de pare-feu « ForgeWright - Packer HTTP depuis VMnet8 ».

### Fiabilité des constructions

- Pendant `modele preparer`, l'écran reste allumé : sur les portables à veille moderne, l'écran éteint
  mettait le PC en veille malgré la demande de ForgeWright (couvercle à laisser ouvert).
- Les délais d'attente ne comptent plus la veille du PC : un PC qui s'endort pendant une construction la reprend
  au réveil au lieu de la déclarer en échec.
- Windows : la touche qui lance l'installation depuis le CD est envoyée pendant 20 s (5 s auparavant), pour un
  PC chargé qui affiche l'invite en retard ; c'est la tabulation, sans effet dans la fenêtre d'installation (Espace
  y actionnait « Annuler »).
- Windows : en cas d'échec de l'installation, l'écran de la VM est enregistré dans les journaux.
- Le mot de passe maître est vérifié sans exiger la clé SSH, créée par la première construction.

### Reprise d'une installation 2.0.0

- Un modèle construit avant la 2.1.0 est refusé au déploiement et au test, avec la commande qui le reconstruit.
- La règle de pare-feu créée sous l'ancien nom fonctionne toujours ; `forgewright diagnostic --corriger` (en
  Administrateur) lui donne son nom actuel.
- Les labs déployés avec les anciens modèles sont à détruire puis redéployer.

## 2.0.0 - 19/12/2026

Le projet change de nom : **VForge devient ForgeWright**. Le nom VForge était déjà pris (paquet Python `vforge`,
autres projets du même nom). Version majeure, car la commande change de nom ; les fichiers de lab, eux, ne
changent pas.

### Changements

- Commande `forgewright` (et son alias court `fw`), lancement par `python -m forgewright`, paquet Python
  `forgewright`.
- Données dans `C:\ForgeWright` (`/srv/forgewright` sous Linux), variable `FORGEWRIGHT_RACINE` ; journal général
  `forgewright-<année>-<mois>.log` ; dossier « ForgeWright » dans la bibliothèque de VMware Workstation.
- Dépôt GitHub `lb-infra/forgewright` (l'ancienne adresse redirige automatiquement).

### Reprise d'une installation VForge 1.0.0

- Tant que `C:\VForge` n'est pas déplacé, il est repris tel quel ; `VFORGE_RACINE` est encore lue.
- Après le déplacement du dossier (avec une jonction `C:\VForge` vers `C:\ForgeWright`), les labs déjà déployés
  continuent de fonctionner : les clones liés retrouvent leur modèle, et le nettoyage des anciennes versions de
  modèles reconnaît les clones créés sous l'ancien chemin (aucune version utilisée n'est supprimée).
- Le dossier « VForge » de la bibliothèque de Workstation est renommé « ForgeWright » au premier passage.
- Les identifiants techniques inscrits dans les modèles déjà construits (compte `vforge` des Debian, variables
  `guestinfo.vforge.*`, dossier `C:\VForge` dans les machines Windows, tâches planifiées, stockage Proxmox) gardent
  leur nom : les modèles existants restent utilisables sans reconstruction.

## 1.0.0 - 19/12/2026

Première version publique, sous le nom VForge (commandes `vforge ...` dans les notes ci-dessous).

### Déployer des labs

- Description d'un lab dans un fichier YAML : zones en VLAN, adressage `10.<site>.<vlan>.0/24`, machines, rôles et
  services ; contrôle du fichier (`vforge valider`) et plan sans rien créer (`vforge lab plan`).
- Pare-feu OPNsense multi-zones, règles par alias avec refus par défaut, relais DHCP, publication HTTPS par un
  reverse proxy en DMZ.
- Active Directory sur Windows Server 2025 (forêt, DNS, DHCP, LDAPS), postes Windows 11 et serveurs Debian joints au
  domaine.
- Services : GLPI avec authentification LDAP, MariaDB, Nextcloud, reverse proxy, autorité de certification du lab.
- Vérification automatique de chaque lab : flux autorisés et bloqués, services, publication HTTPS.
- Fiche des machines, accès aux services depuis le PC, console, interface web locale (`vforge web`).

### Faire évoluer et s'entraîner

- Modification d'un lab en service avec instantané de sécurité et retour arrière automatique en cas d'écart
  (`vforge lab plan-modif`, `vforge lab appliquer`) ; instantanés manuels.
- Mode entraînement à l'épreuve E6 : sujets tirés au sort, pannes injectées, minutage des quatre phases, modes
  opératoires, recette automatique.

### Modèles et hyperviseurs

- Construction automatique et sans surveillance des modèles Debian 13, OPNsense, Windows Server 2025 (Core et
  interface graphique) et Windows 11, depuis les images officielles vérifiées ; machines en clones liés.
- VMware Workstation Pro et Proxmox VE 9 (API à jeton, certificat épinglé, agent invité QEMU, zones en VLAN) avec
  les mêmes fichiers de lab.

### Sobriété

- Arrêt et redémarrage propres des labs (`vforge lab arreter`, `vforge lab demarrer`, équivalents Proxmox), sans
  fichier de mémoire laissé sur le disque ; VM d'un lab Proxmox non redémarrées avec l'hôte.
- Machines rangées dans la bibliothèque de VMware Workstation, un dossier par lab.
- Bilan et ménage de la place disque (`vforge espace`), contrôle de la place avant déploiement, suppression
  automatique des anciennes versions de modèles.
- Modèles compressés (VMDK streamOptimized et fiche), un seul exemplaire par modèle, décompression automatique au
  déploiement.

### Sécurité

- Coffre chiffré pour tous les secrets ; aucun secret dans les journaux ni sur une ligne de commande des machines.
- Vérification des images par empreinte et signature ; pilotes virtio-win fixés par empreinte SHA-256.
- Tests automatiques sous Windows et Linux et recherche de secrets dans tout l'historique à chaque envoi.

### Limites connues

- Windows est la plateforme de référence : sous Linux, les tests passent mais le déploiement réel n'est pas encore
  validé.
- L'hôte Proxmox est déployé par VForge dans VMware Workstation ; la connexion à un Proxmox existant est prévue.
- Le mot de passe du premier démarrage d'une machine reste dans son fichier `.vmx` jusqu'à l'arrêt du lab.
