# Notes de version

Les versions suivent le [versionnage sémantique](https://semver.org/lang/fr/) : le premier chiffre change quand un
fichier de lab ou une commande existante cesse de fonctionner comme avant.

## 2.9.0 - 28/12/2026

- **S'entraîner à l'épreuve E6** depuis l'application, sous VirtualBox comme sous VMware (avant : VMware, en ligne de commande) :
  sujet choisi ou tiré au sort, à ton rythme avec une aide, ou dans le temps de l'épreuve. Vérification automatique autant de fois
  que voulu, cause de la panne montrée seulement sur demande, compte rendu à télécharger, retour des VM à leur état d'avant.
- **Trois nouveaux sujets**, possibles avec un pare-feu et GLPI : « GLPI ne répond plus », « Passer GLPI en HTTPS » et « Les mises
  à jour ne passent plus ». Les sujets impossibles sur un projet disent ce qui lui manque.
- Un projet ne peut être ni modifié ni ramené à son point de départ pendant un exercice.
- Création d'un projet : le point de départ (instantané des VM, plusieurs minutes sous VMware) compte comme une étape. Avant,
  « étape 4 sur 4 : Lab prêt » restait affichée et la création semblait bloquée.
- **Quitter** prévient si des VM sont encore allumées et propose de les éteindre avant de fermer.
- Correction : une VM VirtualBox à qui l'on demandait de s'éteindre pendant son démarrage ne s'éteignait jamais. L'ordre est maintenant
  répété jusqu'à l'arrêt.
- Correction : « Écran » ramène devant les autres une fenêtre de VM déjà ouverte ou réduite, au lieu de ne rien montrer.

## 2.8.0 - 27/12/2026

- **Dupliquer un projet** (dans « Gérer ») : même infra à côté, avec des VM neuves, d'autres mots de passe et un réseau libre.
- **Partager un projet** : un petit fichier `.forgewright.yml` décrit l'infra, sans mot de passe, disque, image Windows, script ni
  liste d'utilisateurs. « Ouvrir un projet partagé », en haut de Mes VMs, montre ce qui sera créé, les modèles qui manquent et la
  mémoire nécessaire avant de créer quoi que ce soit.
- **Ouvrir depuis ce PC** : l'avancement s'affiche à la place du bouton, et le site s'ouvre tout seul dans le navigateur une fois prêt.
- Un fichier reçu est contrôlé : clés et valeurs connues seulement, aucun script ni chemin de fichier.
- Sécurité : en-têtes HTTP limités à une ligne, TLS 1.2 au minimum pour le contrôle des sites publiés.

## 2.7.0 - 26/12/2026

- **Ouvrir depuis ce PC** (VirtualBox) : GLPI ou Nextcloud s'ouvre dans le navigateur, à travers le pare-feu du projet. L'accès
  n'existe que sur ce PC (127.0.0.1), se ferme d'un clic et se rouvre sans attendre. Commandes `forgewright machine ouvrir` et
  `fermer`.
- **Ouverture directe sur Mes VMs** : l'ancien accueil devient l'onglet « Infos » ; il ne s'affiche plus qu'au tout premier
  lancement. Nouvel onglet « Mes VMs ».
- **Site** : fonctionnement et premiers pas présentés comme dans l'application ; menu lisible dans une fenêtre étroite.
- Correction : ajouter une zone ou une machine à un projet VirtualBox déjà publié en HTTPS tentait de recréer des redirections
  existantes.

## 2.6.8 - 26/12/2026

Première version publiée depuis la 2.3.0 : ForgeWright s'utilise maintenant sans ligne de commande.

- **Application** à télécharger pour Windows et Linux : une icône, une fenêtre, un mot de passe maître demandé une seule fois.
- **Créer mon lab** sur une seule page : une VM seule, un pare-feu, ou toute une infra (OPNsense, Active Directory, GLPI,
  Nextcloud...), avec la mémoire demandée comparée à celle du PC.
- **Mes VMs** rangées par projet : démarrer, arrêter, écran, connexion, modifier la mémoire, schéma réseau, fin de séance.
- **Point de départ** : refaire un TP autant de fois qu'on veut.
- **VirtualBox** : création, arrêt, retour au départ et changement de mémoire vérifiés sur un vrai PC sous Windows.

## 2.6.7 - 22/12/2026 (non publiée)

- **Modifier un projet dont les VM sont éteintes** (VirtualBox) : la modification était annulée, car le réseau était contrôlé
  3 secondes après le rallumage du pare-feu. ForgeWright attend maintenant que les VM rallumées répondent, et laisse
  jusqu'à 2 minutes au réseau pour repartir.
- Une VM éteinte avant une modification est de nouveau éteinte à la fin, que la modification réussisse ou non (sauf si une
  VM a été ajoutée : elle a besoin de son pare-feu).

## 2.6.6 - 22/12/2026 (non publiée)

- **Changer la mémoire ou les processeurs sous VirtualBox** : la modification échouait après 10 minutes d'attente, puis était
  annulée. ForgeWright attendait un signal que la VM n'envoie qu'à son tout premier démarrage ; il vérifie maintenant
  qu'elle répond.

## 2.6.5 - 22/12/2026 (non publiée)

- **Point de départ** : il n'était plus pris à la fin d'une création (régression de la 2.6.4). VirtualBox refuse de répondre
  pendant les premières secondes du démarrage d'une VM : ForgeWright redemande au lieu d'abandonner.

## 2.6.4 - 22/12/2026 (non publiée)

- **VM Linux figée au démarrage** : sans signe de vie au bout de 3 minutes, elle est éteinte puis rallumée automatiquement (deux
  fois au plus), au lieu d'une attente de 30 minutes. Vaut aussi pour les redémarrages après un instantané.
- **« guest execution service is not ready »** : ForgeWright attend que la VM accepte les fichiers et les commandes, au lieu
  d'annuler la création quand il arrive une seconde trop tôt.

## 2.6.3 - 22/12/2026 (non publiée)

- **Fenêtres noires sous Windows** : ouverte par son raccourci, l'interface faisait apparaître une console à chaque question
  posée à VirtualBox ou VMware. Toutes les commandes se lancent maintenant sans fenêtre.
- **VM « introuvable »** : bouton « Réparer » pour une VM d'une infra VirtualBox dont les fichiers sont toujours là. Il retire de
  la liste de VirtualBox un disque d'instantané disparu, ou réinscrit la VM ; aucun fichier n'est effacé.
- Une VM occupée par un instantané s'affiche « occupée » au lieu de « éteinte ».

## 2.6.2 - 22/12/2026 (non publiée)

- **Quitter** : la dernière page garde son aspect, puis la fenêtre se ferme toute seule sous Windows.
- **Fond** : plus de lignes de raccord ; le grain est dessiné d'un seul tenant à la taille de la fenêtre.

## 2.6.1 - 22/12/2026 (non publiée)

- **VM impossible à arrêter sous VirtualBox** : l'instantané pris à chaud à la fin d'une création pouvait tourner sans fin, et
  la VM refusait tout arrêt pendant ce temps. Les instantanés se prennent maintenant VM éteintes : elles s'arrêtent proprement,
  sont photographiées, puis rallumées. Vaut aussi pour l'instantané de sécurité avant une modification et pour « Prendre un
  instantané ».
- Un arrêt qui échoue le dit et explique pourquoi, au lieu d'annoncer « arrêtée ». Une VM bloquée n'empêche plus d'éteindre
  les autres.
- Un point de départ pris avant l'ajout d'une VM n'est plus proposé : y revenir remettrait le pare-feu dans un état ancien.

## 2.6.0 - 22/12/2026 (non publiée)

Les VM se rangent par projet, et un TP se refait autant de fois qu'on veut.

- **Projets** : dossiers nommés dans Mes VMs, ouverts ou repliés d'une fois sur l'autre, avec « Tout démarrer » et « Tout
  arrêter ». Le projet se choisit en premier à la création. Un pare-feu au plus par projet ; un nom de VM n'y sert qu'une fois,
  mais deux projets peuvent avoir les mêmes noms. Supprimer un projet laisse ses VM dans « Sans projet ». Les infras déjà en
  place reçoivent un projet à leur nom.
- **Pare-feu installé seul** depuis « Mon PC », puis VM ajoutées une à une dans ses zones. Toutes les fonctionnalités sont
  proposées dès qu'une zone est choisie, chacune avec une phrase d'explication.
- **Point de départ** : instantané de tout le projet à la fin d'une création, refait après chaque modification ; « Revenir au
  départ » y ramène toutes ses VM.
- **Fin de séance** : éteint proprement toutes les VM, tous projets confondus.
- **Schéma réseau** d'un projet, dessiné à partir de ses VM, à télécharger en PNG ou en SVG. Aucun mot de passe n'y figure.
- **Mes VMs** en tableau (nom, système, réseau, adresse IP, état, actions). « Connexion » réunit adresse, liens, identifiant et
  mot de passe à la demande ; « Plus... » les actions moins courantes. Une VM en création y apparaît tout de suite.
- **Suivi d'une création** : une ligne sous le bouton Créer, à la place du grand encadré. Aspect repris de la maquette « Braise ».
- Commandes `forgewright projet liste | demarrer | arreter | revenir | poser-depart` et `forgewright fin-de-seance` ; option
  `--depart` de `deployer` et `appliquer`.
- Corrections : une VM VirtualBox créée à la main et portant le nom d'une nouvelle VM bloque la création au lieu d'être prise
  pour un reste à effacer ; le relais DHCP du pare-feu est refait quand un contrôleur de domaine arrive après lui.

## 2.5.0 - 21/12/2026 (non publiée)

Interface entièrement repensée pour un étudiant qui débute : une seule page pour créer et gérer ses VM.

- **Accueil** : premiers pas, état du PC et une grande flèche « Créer mon lab ». Guide complet intégré ; chaque « ? » y mène.
- **Créer mon lab**, sur une seule page. Onglet « Une VM » (NAT, bridge, ou zone d'une infra existante) ou « Une infra »
  (pare-feu et zones à cocher, une ligne par machine, fonctionnalités à cocher sous chacune, départ d'un exemple). Un champ
  vide prend la valeur écrite en gris ; résumé en direct : VM, CPU, mémoire demandée face à la mémoire libre, erreurs.
- **Mes VMs** au bas de la même page, rangées par infra : démarrer, arrêter, écran, instantané, supprimer, sans changer de
  page ; bouton « en cours » animé, erreur affichée sous la VM.
- **Autres VM de l'hyperviseur** : « Gérer avec ForgeWright » les ajoute à Mes VMs, par dossier VMware ou groupe
  VirtualBox, sans toucher à leur contenu.
- **« Ton lab est prêt »** à la fin d'une création : liens, identifiants, mots de passe à la demande.
- **Mot de passe maître demandé une seule fois** à l'ouverture, gardé en mémoire jusqu'à la fermeture (bouton Verrouiller).
- **Activité** : pastille en bas à droite, repliable et refermable, absente quand rien ne tourne.
- **VM sans pare-feu** : `pare-feu: { type: aucun }` dans un fichier de lab, machines en `zone: nat` ou `zone: pont` (bridge).
- Commandes `forgewright machine instantane | supprimer <lab> <machine>` ; `@vmware` et `@virtualbox` désignent les VM adoptées.
- Mise à jour : une ancienne version restée ouverte est fermée au lancement de la nouvelle (sauf si une tâche y tourne), et
  l'interface signale une nouvelle version installée.
- Corrections : journal vide pendant l'arrêt d'une VM ; badges trop longs de la page Modèles ; accès aux services d'un lab
  VMware contenant une machine libre.

## 2.4.0 - 21/12/2026 (non publiée)

Version téléchargeable et application guidée : on construit son infrastructure étape par étape, on la déploie,
puis on la gère, sans ligne de commande.

- **Application** : double-clic sur l'icône ForgeWright (Bureau, menu Démarrer, applications Linux) ; l'interface
  s'ouvre dans sa propre fenêtre (mode application d'Edge ou de Chrome), une seule à la fois, et s'arrête seule
  5 minutes après sa fermeture si rien ne tourne. Fond « Braise » de la maquette (lueurs, grain, braises).
- **Assistant en cascade** : hyperviseur (détecté ou non), ressources du PC (mémoire, disque, processeurs, images
  et modèles prêts, besoin de l'infra), réseau (organisation toute prête ou zones à la main, zones manquantes
  créées à l'ajout d'une machine, DHCP réglé seul), domaine demandé seulement sur le contrôleur de domaine, machines pré-remplies selon leur rôle (contrôleur de
  domaine, serveur Windows, GLPI, Nextcloud, MariaDB, reverse proxy, Debian, poste Windows 11, machine libre),
  récapitulatif avec plan, flux et fiche de chaque machine, puis déploiement. L'assistant écrit le fichier de
  topologie dans `infras\` : l'infrastructure reste décrite comme du code. Départ possible d'un exemple.
- **Panneau d'activité** sur toutes les pages : barres de progression des téléchargements, constructions et
  déploiements (le moteur annonce ses étapes), journal en direct de chaque tâche.
- **Mes infras** : état de chaque VM (en marche, éteinte), mémoire et processeurs, démarrer, arrêter, afficher son
  écran dans l'hyperviseur, vérifier, instantané, modifier l'infra, documentation Markdown, destruction confirmée.
- **Modifications d'une infra déployée** depuis l'assistant, sous VMware et désormais sous VirtualBox
  (`forgewright virtualbox plan-modif` et `appliquer`) : nouvelles machines, rôles, services, paquets, mémoire et
  processeurs, déplacement d'une Debian, zones et flux du pare-feu ; instantané avant, retour arrière si un
  contrôle échoue ; les machines retirées sont supprimées une fois la modification validée.
- **VM visibles** : les machines des labs s'ouvrent dans la fenêtre de l'hyperviseur (réglage sur l'accueil) ;
  sous VirtualBox, chaque infrastructure a son groupe `ForgeWright-<lab>` dans le gestionnaire.
- **Machines libres** (ISO de son choix, installation à la main, réseau et pare-feu réglés par ForgeWright),
  **paquets Debian** en plus et **script personnalisé** exécuté sur une Debian.
- Commandes `forgewright machine demarrer | arreter | console <lab> <machine>`, `forgewright raccourci`,
  `forgewright exemples` ; les exemples sont livrés dans le paquet et désignés par leur nom.
- Publication automatique (release, empreintes SHA-256, attestation de provenance) et site GitHub Pages avec
  la page de téléchargement Windows et Linux. Linux : données dans `~/ForgeWright` par défaut.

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
