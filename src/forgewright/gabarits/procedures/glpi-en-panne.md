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

Tout se fait sur %glpi% (bouton Écran), avec le compte `forgewright`.

### 1. Le réseau répond-il ?

**Console %glpi%, forgewright@%glpi%:~$ - 📋 BLOC ENTIER**
```bash
ip -br address
ping -c 2 $(ip route show default | cut -d ' ' -f 3)
```
La machine doit avoir l'adresse %ip_glpi% et joindre sa passerelle. Si oui, le problème est plus haut.

### 2. Le serveur web répond-il ?

**Console %glpi%, forgewright@%glpi%:~$ - 📋 BLOC ENTIER**
```bash
curl -sI http://localhost/ | head -n 1
systemctl status apache2 --no-pager
sudo ss -ltnp
```
« Connexion refusée » veut dire que rien n'écoute sur le port 80. `ss -ltnp` montre quel programme écoute, et sur quel port : compare avec ce que tu attends.

### 3. La base répond-elle ?

**Console %glpi%, forgewright@%glpi%:~$ - 📋 BLOC ENTIER**
```bash
systemctl status mariadb --no-pager
sudo mariadb -e "SELECT COUNT(*) FROM glpi.glpi_users;"
```
Si la page web s'affiche avec une erreur, c'est souvent ici que se trouve la cause.

### 4. Que disent les journaux ?

**Console %glpi%, forgewright@%glpi%:~$ - 📋 BLOC ENTIER**
```bash
sudo journalctl -b --no-pager -p warning | tail -n 30
sudo tail -n 20 /var/log/apache2/error.log
sudo ls -lt /etc/apache2 | head
```
La date de modification des fichiers montre ce qui a changé récemment.

## Corriger

- Service arrêté : le démarrer **et** l'activer (`enable`), puis vérifier `is-active` et `is-enabled`.
- Configuration modifiée : corriger le fichier, le tester (`sudo apache2ctl configtest`), redémarrer le service.
- Refaire ensuite l'étape 2 : c'est ce que voit l'utilisateur.

## Pièges

- Redémarrer toute la machine sans chercher : l'incident semble clos, la cause est toujours là.
- Démarrer le service sans l'activer : la panne revient au prochain redémarrage.

## Pour l'oral

- **Ordre du diagnostic :** du réseau vers la base, une preuve à chaque étape.
- **Web ou base ?** Sans réponse du tout, c'est le serveur web ; une page d'erreur de GLPI, c'est l'application ou la base.
- **Être alerté avant les utilisateurs :** supervision (Zabbix) de la page et des services, avec alerte automatique.
