# Politique de sécurité

## Signaler une faille

Merci de **ne pas ouvrir de ticket public** pour une faille de sécurité. Utiliser le signalement privé de GitHub :
onglet **Security** du dépôt, puis **Report a vulnerability**. Indiquer la version de ForgeWright (`forgewright version`), le
système hôte, les étapes pour reproduire le problème et son effet.

Chaque signalement reçoit une réponse sous 7 jours. ForgeWright est un projet étudiant maintenu sur le temps libre : les
corrections sont publiées dès que possible, et le signalement est mentionné dans la note de version, avec l'accord
de son auteur.

## Versions suivies

Seule la dernière version publiée reçoit des corrections de sécurité.

## Périmètre

ForgeWright crée des **environnements de formation** : les labs ne doivent pas être exposés à Internet ni contenir de
données réelles. Le mode `examen` utilise volontairement des mots de passe simples, affichés à l'écran : ce n'est
pas une faille.

Sont dans le périmètre, par exemple :

- la fuite d'un secret du coffre (journaux, fichiers de lab, ligne de commande, interface web) ;
- l'accès à l'interface web locale (`forgewright web`) depuis une autre machine ou sans son jeton ;
- l'acceptation d'une image ou d'un paquet dont l'empreinte ou la signature ne correspond pas ;
- l'exécution de code non prévu à partir d'un fichier de lab.

## Mesures en place

- Coffre chiffré (scrypt, puis Fernet : AES-128-CBC et HMAC-SHA256) ; le mot de passe maître n'est enregistré nulle
  part.
- Secrets transmis aux machines par des variables effacées par la machine après lecture, jamais sur une ligne
  de commande ni dans les journaux. Limite connue : le mot de passe du premier démarrage reste écrit dans le
  fichier `.vmx` de la machine (dossier du lab, sur le PC) jusqu'à son arrêt par `forgewright lab arreter`, qui
  l'en retire ; il est aussi rangé dans le coffre.
- Images vérifiées par leur empreinte officielle, ISO Windows par la signature de Microsoft, pilotes virtio-win par
  une empreinte SHA-256 fixée dans le code.
- Connexion SSH aux machines par clé uniquement ; certificat de Proxmox épinglé au premier contact.
- Limite connue : la clé d'hôte SSH d'une machine est acceptée sans vérification, car elle vient d'être créée et personne ne
  la connaît encore. Sous VirtualBox et VMware, la connexion reste sur le PC (127.0.0.1 ou réseau virtuel local). Avec un
  serveur Proxmox distant, utiliser un réseau de confiance.
- Interface web limitée au PC lui-même, avec un jeton différent à chaque lancement et un contrôle de l'origine des
  formulaires.
- Tests automatiques sous Windows et Linux à chaque modification ; aucune image, disque de VM ni secret dans le dépôt.
