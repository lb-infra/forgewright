# Procédure de diagnostic - Un service web ne répond plus (GLPI)

Cette fiche donne une méthode, pas la réponse : on remonte le chemin d'une requête, maillon par maillon, jusqu'au premier qui ne répond pas.

## Notions

| Notion | Définition |
| --- | --- |
| Chaîne de service | Navigateur -> DNS -> pare-feu -> reverse proxy -> serveur web -> application -> base de données. Le service tombe dès qu'un maillon casse. |
| Reverse proxy | Serveur placé devant le service (%proxy%, nginx) : il reçoit les requêtes HTTPS et les transmet au vrai serveur. |
| Service systemd | Programme lancé par Linux : `active` = il tourne maintenant, `enabled` = il démarre avec la machine. Les deux sont nécessaires. |
| Codes HTTP | 200 = OK, 302 = redirection (normal pour GLPI), 502 = le proxy ne joint pas le serveur, 500 = erreur de l'application, 503 = service indisponible. |
| Incident ou problème (ITIL) | Incident = l'interruption à rétablir vite ; problème = la cause, à traiter pour qu'il ne se reproduise pas. |

## Schéma

```
 PC  --HTTPS 443-->  %proxy% (nginx)  --HTTP 80-->  %glpi% (Apache + GLPI)  --3306-->  %bdd% (MariaDB)
 (1)                   (2)                            (3)                               (4)
 Tester dans l'ordre : le premier maillon qui échoue est la piste.
```

## Méthode

### 1. Depuis le PC : le nom et le proxy répondent-ils ?

**PowerShell Windows normal - 📋 BLOC ENTIER**
```powershell
Resolve-DnsName glpi.%domaine% -ErrorAction SilentlyContinue
curl.exe -skI https://glpi.%domaine%%port_https%/
```
`Resolve-DnsName` vérifie le nom (sur le PC, il vient du fichier hosts : voir la fiche du projet) ; `curl.exe -I` n'affiche que l'en-tête de la réponse, `-k` accepte le certificat du lab. Lecture : pas de réponse du tout = le proxy ou le pare-feu ; `502 Bad Gateway` = le proxy tourne mais ne joint pas GLPI ; `500` = GLPI répond mais plante (souvent la base).

### 2. Sur %proxy% : nginx tourne-t-il, joint-il GLPI ?

**Console %proxy%, forgewright@%proxy%:~$ - ⌨️ LIGNE PAR LIGNE**
```bash
systemctl is-active nginx; systemctl is-enabled nginx
sudo nginx -t
sudo tail -n 20 /var/log/nginx/error.log
curl -sI http://%ip_glpi%/ | head -n 1
```
`is-active` / `is-enabled` : état et démarrage automatique ; `nginx -t` teste la configuration ; le journal d'erreurs donne la cause d'un 502 ; le dernier `curl` teste GLPI en direct depuis le proxy.

### 3. Sur %glpi% : Apache et GLPI répondent-ils ?

**Console %glpi%, forgewright@%glpi%:~$ - ⌨️ LIGNE PAR LIGNE**
```bash
systemctl is-active apache2; systemctl is-enabled apache2
curl -sI http://localhost/ | head -n 1
sudo tail -n 20 /var/log/apache2/error.log
sudo ls -t /var/log/glpi/ | head -n 3
```
Le journal d'Apache et les journaux de GLPI (/var/log/glpi) signalent une base injoignable par une erreur de connexion SQL.

### 4. La base est-elle joignable ?

**Console %glpi%, forgewright@%glpi%:~$ - ⌨️ LIGNE PAR LIGNE**
```bash
timeout 4 bash -c '</dev/tcp/%ip_bdd%/3306' && echo "port 3306 ouvert" || echo "port 3306 FERME"
```
**Console %bdd%, forgewright@%bdd%:~$ - ⌨️ LIGNE PAR LIGNE**
```bash
systemctl is-active mariadb; systemctl is-enabled mariadb
sudo ss -ltnp | grep 3306
grep -r "bind-address" /etc/mysql/
```
`ss -ltnp` montre sur quelle adresse MariaDB écoute : 127.0.0.1 signifie « seulement en local », donc injoignable depuis GLPI ; il doit écouter sur %ip_bdd%.

## Corriger

- `SERVICE` est à remplacer par le nom du service en cause.
- Service arrêté : `sudo systemctl enable --now SERVICE` (démarre et active au démarrage), puis vérifier `is-active` et `is-enabled`.
- Configuration modifiée : corriger le fichier, tester (`nginx -t`), redémarrer le service (`sudo systemctl restart SERVICE`).
- Toujours revérifier depuis le PC (étape 1) : c'est ce que voit l'utilisateur.

## Pièges

- Redémarrer sans chercher la cause : l'incident est clos, le problème reviendra.
- Démarrer le service sans l'activer : la panne revient au prochain redémarrage.
- Conclure trop vite « GLPI est en panne » alors que le maillon cassé est avant ou après lui.

## Pour l'oral

- **Ordre du diagnostic :** du client vers la base, ou l'inverse, mais toujours maillon par maillon, avec une preuve à chaque étape.
- **Proxy ou serveur ?** Un 502 vient du proxy qui ne joint pas le serveur ; un 500 vient de l'application.
- **Être alerté avant les utilisateurs :** supervision (Zabbix) d'une page web et des services, avec alerte et ticket automatiques.

## Documentation à rendre

Rapport d'incident : symptôme, heure, diagnostic (commandes et résultats), cause, correction, vérification, mesure préventive.
