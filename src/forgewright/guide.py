"""Guide complet intégré à l'interface : les « ? » des champs mènent à la section correspondante."""

SECTIONS = [
    ("principe", "En deux mots",
     "<p>ForgeWright crée des machines virtuelles (VM) pour toi : tu dis ce que tu veux, il installe, configure et vérifie. "
     "Tu peux créer une seule VM pour essayer un système, ou une <b>infra</b> : plusieurs machines reliées, comme dans "
     "une petite entreprise.</p><p>Tout reste sur ton PC. Tu ne risques rien : une VM se supprime en un clic.</p>"),
    ("hyperviseur", "L'hyperviseur",
     "<p>C'est le logiciel qui fait tourner les VM. ForgeWright pilote <b>VirtualBox</b> et <b>VMware Workstation Pro</b>, tous "
     "les deux gratuits. S'il n'y en a qu'un sur ton PC, il est choisi tout seul.</p><p>Un seul peut faire tourner des VM "
     "à la fois : éteins les VM de l'un avant de démarrer celles de l'autre. Les postes Windows 11 ne marchent pour "
     "l'instant que sous VMware.</p>"),
    ("coffre", "Le mot de passe maître",
     "<p>ForgeWright range les mots de passe de tes machines dans un coffre chiffré. Le <b>mot de passe maître</b> ouvre ce "
     "coffre : c'est toi qui le choisis au premier lancement (12 caractères au moins), et il n'est écrit nulle part.</p>"
     "<p>Il est demandé une fois à l'ouverture, puis gardé en mémoire jusqu'à la fermeture de ForgeWright. Si tu l'oublies, "
     "personne ne peut le retrouver : tes VM restent, mais pas leurs mots de passe enregistrés.</p>"),
    ("projets", "Les projets",
     "<p>Un <b>projet</b> est un dossier pour ranger tes VM : « TP GLPI », « Épreuve E6 »... Tu le choisis en premier, en haut du formulaire. Dans Mes VMs, clique dessus pour l'ouvrir ou le replier.</p><ul><li>Un projet a au plus un pare-feu. Le pare-feu et les VM de ses zones changent de projet ensemble.</li><li>Un nom de VM ne sert qu'une fois par projet. Deux projets peuvent avoir chacun leur SRV-DC01.</li><li>Supprimer un projet ne supprime pas ses VM : elles passent dans <b>Sans projet</b>, tout en bas.</li></ul>"),
    ("modeles", "Les modèles",
     "<p>Un <b>modèle</b> est un système déjà installé (Debian, Windows Server...). Il se prépare une seule fois, tout seul, en "
     "10 à 40 minutes ; ensuite, chaque VM en est une copie créée en quelques secondes.</p><p>Debian et OPNsense se "
     "téléchargent automatiquement. Pour Windows, télécharge l'ISO d'évaluation gratuit sur le site de Microsoft (Evaluation "
     "Center), puis indique le fichier dans la page Modèles.</p>"),
    ("vm", "Créer une seule VM",
     "<p>Onglet <b>Une VM</b> : choisis le projet, le système et le réseau, puis « Créer la VM ». Un champ vide prend la valeur écrite en gris.</p><p>Pour construire une infra pas à pas : installe d'abord le pare-feu du projet dans « Mon PC », puis ajoute tes VM une à une dans ses zones. Commence par le contrôleur de domaine si tu en veux un : les VM créées ensuite pourront rejoindre son domaine.</p>"),
    ("reseau", "NAT, Bridge ou zone",
     "<ul><li><b>NAT</b> : la VM a Internet à travers ton PC. Elle n'est pas visible des autres ordinateurs. Le choix "
     "simple.</li><li><b>Bridge</b> : la VM est branchée sur le même réseau que ton PC, comme un ordinateur de plus. Les autres "
     "appareils la voient. À éviter sur le réseau d'une école ou d'une entreprise sans accord.</li><li><b>Zone</b> : la "
     "VM est derrière le pare-feu du projet, avec une adresse fixe.</li></ul><p>Sous VirtualBox, deux VM en NAT ne se voient pas entre "
     "elles : prends Bridge ou une zone du pare-feu.</p>"),
    ("infra", "Créer une infra d'un coup",
     "<ol><li>Donne un nom au projet.</li><li>Laisse la case <b>Pare-feu OPNsense</b> cochée et choisis les zones.</li><li>Ajoute une machine par serveur ou poste.</li><li>Ouvre <b>Fonctionnalités</b> pour cocher ce qu'elle doit faire (Active Directory, GLPI...).</li><li>Clique sur « Créer l'infra ».</li></ol><p>Pas d'idée ? « Partir de : un exemple » remplit tout ; tu peux ensuite modifier.</p>"),
    ("parefeu", "Le pare-feu OPNsense",
     "<p>Il relie les zones entre elles et à Internet, et ne laisse passer que ce qui est utile : c'est le principe du "
     "<b>moindre privilège</b>. Il s'appelle FW-01 et porte l'adresse .254 dans chaque zone (la passerelle).</p><p>Sans lui, "
     "les machines sont simplement en NAT ou en Bridge, avec des adresses automatiques : Active Directory, DHCP et la "
     "publication HTTPS ne sont alors pas possibles.</p>"),
    ("zones", "Les zones et leurs adresses",
     "<p>Une zone est un réseau séparé (un VLAN). Les adresses suivent toujours la même règle : "
     "<code>10.&lt;site&gt;.&lt;VLAN&gt;.0/24</code>. Tu peux changer le troisième nombre.</p><table><tr><th>Zone</th><th>Pour quoi</th></tr>"
     "<tr><td>serveurs</td><td>annuaire, GLPI, bases de données</td></tr><tr><td>clients</td><td>postes des utilisateurs</td></tr>"
     "<tr><td>dmz</td><td>ce qui est exposé à l'extérieur (reverse proxy)</td></tr><tr><td>applis</td><td>applications métier</td></tr>"
     "<tr><td>stockage</td><td>fichiers, sauvegardes</td></tr><tr><td>admin</td><td>la seule qui joint toutes les autres</td></tr></table>"),
    ("ip", "L'adresse IP",
     "<p>Laisse vide : ForgeWright prend la première adresse libre. Sinon, tape le dernier nombre (<code>25</code>), "
     "l'adresse complète (<code>10.1.10.25</code>) ou <code>dhcp</code> si un serveur DHCP est coché dans l'infra.</p>"),
    ("ressources", "CPU, RAM et disque",
     "<p>Les valeurs en gris conviennent à un TP. « Modifier CPU / RAM / disque » permet de les changer.</p><p>La <b>taille des "
     "VM</b> règle la mémoire de toutes les machines d'un coup : « légère » pour un PC chargé, « confortable » s'il reste "
     "beaucoup de mémoire libre. ForgeWright choisit selon la mémoire libre de ton PC.</p><p>Le disque d'une VM faite depuis un "
     "modèle est fixé par ce modèle (20 Go pour Debian, 60 Go pour Windows). Elle n'occupe au départ que quelques Go : "
     "seules ses différences avec le modèle sont enregistrées. La taille se choisit pour un « Autre système (ISO) ».</p>"),
    ("fonctions", "Les fonctionnalités",
     "<table><tr><th>À cocher</th><th>Ce que ça fait</th><th>Sur</th></tr><tr><td>Active Directory</td><td>annuaire des utilisateurs "
     "et domaine, avec le DNS</td><td>Windows Server</td></tr><tr><td>DHCP</td><td>donne une adresse aux postes</td><td>la même "
     "machine qu'Active Directory</td></tr><tr><td>GLPI</td><td>gestion de parc et tickets</td><td>Debian</td></tr><tr><td>Nextcloud</td>"
     "<td>partage de fichiers</td><td>Debian</td></tr><tr><td>MariaDB</td><td>bases de données sur une machine à part</td><td>Debian</td></tr>"
     "<tr><td>Publier en HTTPS</td><td>rend GLPI ou Nextcloud accessible en https:// ; un reverse proxy est ajouté en DMZ s'il "
     "n'y en a pas</td><td>Debian</td></tr><tr><td>Joindre au domaine</td><td>la machine reconnaît les comptes de l'annuaire</td>"
     "<td>Windows ou Debian</td></tr></table>"),
    ("domaine", "Le nom de domaine",
     "<p>Demandé seulement si Active Directory est coché. Prends un nom en <code>.internal</code> (réservé aux réseaux privés) "
     "ou un sous-domaine d'un domaine que tu possèdes. Jamais <code>.local</code>, réservé à un autre usage (mDNS).</p>"),
    ("avance", "Les options avancées",
     "<ul><li><b>Mots de passe simples</b> : mode examen, comme demandé à l'épreuve E6. Sinon ils sont longs et aléatoires, "
     "dans le coffre.</li><li><b>Numéro de site</b> : le deuxième nombre des adresses (10.<b>3</b>.10.1). Deux infras n'ont jamais le "
     "même.</li><li><b>Nom NetBIOS</b> : nom court du domaine, affiché à l'ouverture de session (LAB\\utilisateur).</li></ul>"),
    ("mesvms", "Mes VMs",
     "<ul><li><b>Écran</b> ouvre la fenêtre de la VM dans l'hyperviseur, et la démarre si besoin.</li><li><b>Connexion</b> donne l'adresse, les liens, l'identifiant et le mot de passe.</li><li><b>Plus...</b> : instantané, modification, changement de projet, vérification, suppression.</li><li><b>Fin de séance</b> éteint proprement toutes les VM, tous projets confondus.</li></ul>"),
    ("entrainement", "S'entraîner à l'épreuve E6",
     "<p>Dans Mes VMs, <b>S'entraîner</b> donne un sujet comme à l'épreuve : ajouter quelque chose (évolution), changer ce qui existe "
     "(modification) ou réparer une panne (dépannage). ForgeWright prend d'abord un instantané de tes VM : tu peux tout casser.</p>"
     "<p><b>Vérifier mon travail</b> lance des tests dans tes VM, autant de fois que tu veux. La cause d'une panne reste cachée tant que tu ne "
     "la demandes pas. À la fin, tes VM reviennent comme avant, ou tu gardes ton travail.</p><p>Les sujets dépendent du projet : avec un "
     "pare-feu et GLPI, quatre sont possibles ; un Active Directory ou un reverse proxy en ouvrent d'autres.</p>"),
    ("partage", "Dupliquer ou partager un projet",
     "<p>Dans <b>Gérer</b>, <b>Dupliquer</b> recrée la même infra à côté, avec des VM neuves, d'autres mots de passe et son propre réseau : "
     "garde un TP réussi et recommences-en un autre. Ce que tu as configuré à la main dans les VM n'est pas copié.</p>"
     "<p><b>Partager</b> télécharge un petit fichier <b>.forgewright.yml</b> qui décrit l'infra. Un camarade l'ouvre avec <b>Ouvrir un "
     "projet partagé</b>, en haut de Mes VMs : il voit ce qui sera créé avant d'accepter. Le fichier ne contient ni mot de passe, ni "
     "disque, ni image Windows, ni script, ni liste d'utilisateurs, et un fichier reçu ne peut rien faire exécuter.</p>"),
    ("navigateur", "Ouvrir GLPI ou Nextcloud depuis ton PC",
     "<p>Le réseau d'un projet est isolé : ton PC ne voit pas ses machines, comme un serveur d'entreprise vu d'Internet. Dans "
     "<b>Connexion</b>, « Ouvrir depuis ce PC » crée un passage à travers le pare-feu, utilisable depuis ton PC seulement "
     "(VirtualBox).</p><p>La première fois, le pare-feu redémarre et reprend les règles de ForgeWright : fais-le avant d'ajouter "
     "les tiennes dans OPNsense, sinon elles seront effacées. Ensuite, ouvrir et fermer est immédiat. Un seul site à la fois par "
     "projet, et « Revenir au départ » remet l'accès comme il était au moment du point de départ.</p>"),
    ("depart", "Revenir au départ",
     "<p>À la fin de chaque création, ForgeWright garde un <b>point de départ</b> : une photo de toutes les VM du projet. Dans <b>Gérer</b>, « Revenir au départ » les y ramène, pour refaire un TP autant de fois que tu veux. Ce que tu as fait depuis dans ces VM est perdu.</p><p>Le point de départ est refait après chaque modification de l'infra. « Refaire le point de départ » le prend maintenant, par exemple après avoir préparé un exercice.</p><p>Sous VirtualBox, les VM s'éteignent proprement le temps de cette photo, puis se rallument. Sous VMware, elle comprend la mémoire des VM allumées et prend donc plus de place.</p>"),
    ("schema", "Le schéma réseau",
     "<p>Dans <b>Gérer</b>, « Schéma réseau » dessine le pare-feu, les zones et les VM du projet. Télécharge-le en image pour ton compte rendu : aucun mot de passe n'y figure.</p>"),
    ("adoption", "Les autres VM de l'hyperviseur",
     "<p>ForgeWright peut aussi gérer les VM que tu as créées toi-même : « Gérer avec ForgeWright » les ajoute à Mes VMs pour les "
     "démarrer, arrêter, photographier ou supprimer. Il ne touche jamais à ce qu'elles contiennent. Les VM d'un même dossier "
     "sont ajoutées ensemble. « Retirer de la liste » les enlève de ForgeWright sans rien effacer.</p>"),
    ("probleme", "En cas de problème",
     "<ul><li>L'erreur s'affiche sous la VM ou la création concernée ; « Voir le journal » donne le détail.</li><li>Une création "
     "en échec se relance avec « Réessayer » : elle reprend là où elle s'est arrêtée.</li><li>Une VM ne démarre pas : ferme "
     "l'autre hyperviseur, puis libère de la mémoire.</li><li>Les journaux sont dans le dossier <code>journaux</code> des données "
     "de ForgeWright (chemin en bas de chaque page).</li></ul>"),
]
TITRES = {cle: titre for cle, titre, _ in SECTIONS}
