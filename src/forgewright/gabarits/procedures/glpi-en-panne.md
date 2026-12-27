# Procédure de diagnostic - GLPI ne répond plus

Cette fiche donne une méthode, pas la réponse : on remonte le chemin d'une demande, maillon par maillon, jusqu'au premier qui ne répond pas.

## Notions

| Notion | Définition |
| --- | --- |
| Chaîne de service | Navigateur -> réseau -> Apache -> GLPI (PHP) -> MariaDB. Le service tombe dès qu'un maillon casse. |
| Service systemd | Programme lancé par Linux : `active` = il tourne maintenant, `enabled` = il démarre avec la machine. Il faut les deux. |
| Port | Numéro sur lequel un programme attend les demandes : 80 pour HTTP, 3306 pour MariaDB. |
| Codes HTTP | 200 = OK, 302 = redirection (normal pour GLPI), 500 = erreur de l'application, souvent la base. |

## Méthode

Tout se fait sur %glpi% (bouton Écran), avec le compte `forgewright`. Le copier-coller ne marche pas dans cet écran : tape les commandes.

### 1. Le réseau répond-il ?

**Console %glpi%, forgewright@%glpi%:~$ - ⌨️ LIGNE PAR LIGNE**
```bash
ip -br address
ping -c 2 $(ip route show default | cut -d ' ' -f 3)
```
La machine doit avoir l'adresse %ip_glpi% et joindre sa passerelle. Si oui, le problème est plus haut.

### 2. Le serveur web répond-il ?

**Console %glpi%, forgewright@%glpi%:~$ - ⌨️ LIGNE PAR LIGNE**
```bash
curl -sI http://localhost/ | head -n 1
systemctl status apache2 --no-pager
sudo ss -ltnp
```
« Connexion refusée » veut dire que rien n'écoute sur le port 80. Dans `ss -ltnp`, la colonne « Local Address:Port » donne le port de chaque programme. Attendu : `apache2` sur `*:80` et `mariadbd` sur `127.0.0.1:3306`.

### 3. La base répond-elle ?

**Console %glpi%, forgewright@%glpi%:~$ - ⌨️ LIGNE PAR LIGNE**
```bash
systemctl status mariadb --no-pager
sudo mariadb -e "SELECT COUNT(*) FROM glpi.glpi_users;"
```
Si la page web s'affiche avec une erreur, c'est souvent ici que se trouve la cause.

### 4. Que disent les journaux ?

**Console %glpi%, forgewright@%glpi%:~$ - ⌨️ LIGNE PAR LIGNE**
```bash
sudo journalctl -b --no-pager -p warning | tail -n 30
sudo tail -n 20 /var/log/apache2/error.log
sudo ls -lt /etc/apache2 | head
```
La date de modification des fichiers montre ce qui a changé récemment. Sous VirtualBox, les lignes `vmwgfx` et `VBoxService` sont normales : ignore-les.

## Corriger

**Un service est arrêté :** démarre-le et active-le d'un coup, puis vérifie les deux. Remplace `SERVICE` par le nom trouvé aux étapes 2 et 3 : `apache2` ou `mariadb`.

**Console %glpi%, forgewright@%glpi%:~$ - ⌨️ LIGNE PAR LIGNE**
```bash
sudo systemctl enable --now SERVICE
systemctl is-active SERVICE
systemctl is-enabled SERVICE
```

**Un fichier de configuration est faux :** ouvre-le, corrige la valeur, enregistre avec Ctrl+O puis Entrée, et quitte avec Ctrl+X. Remplace `FICHIER` par le nom du fichier modifié trouvé à l'étape 4.

**Console %glpi%, forgewright@%glpi%:~$ - ⌨️ LIGNE PAR LIGNE**
```bash
sudo nano /etc/apache2/FICHIER
sudo apache2ctl configtest
sudo systemctl restart apache2
```
`configtest` doit répondre « Syntax OK » : ne redémarre pas Apache avant.

Refais ensuite l'étape 2 : c'est ce que voit l'utilisateur.

## Pièges

- Redémarrer toute la machine sans chercher : l'incident semble clos, la cause est toujours là.
- Démarrer le service sans l'activer : la panne revient au prochain redémarrage.

## Pour l'oral

- **Ordre du diagnostic :** du réseau vers la base, une preuve à chaque étape.
- **Web ou base ?** Sans réponse du tout, c'est le serveur web ; une page d'erreur de GLPI, c'est l'application ou la base.
- **Être alerté avant les utilisateurs :** supervision (Zabbix) de la page et des services, avec alerte automatique.
