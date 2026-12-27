# Procédure - Passer GLPI en HTTPS

## Objectif

GLPI ne répond plus qu'en HTTPS sur %glpi%, avec un certificat au nom de glpi.%domaine%.

## Notions

| Notion | Définition |
| --- | --- |
| TLS | Protocole qui chiffre la connexion et vérifie l'identité du serveur. HTTPS = HTTP dans TLS. |
| Certificat | Fichier public qui associe un nom à une clé. Le nom est lu dans le champ subjectAltName. |
| Clé privée | Reste secrète sur le serveur : quiconque la copie peut se faire passer pour lui. |
| Auto-signé | Certificat signé par lui-même : il chiffre, mais personne ne garantit l'identité, d'où l'alerte du navigateur. |

## Mode opératoire

Tout se fait sur %glpi% (bouton Écran), avec le compte `forgewright`. Le copier-coller ne marche pas dans cet écran : tape les commandes.

### 1. Créer la clé et le certificat

**Console %glpi%, forgewright@%glpi%:~$ - ⌨️ LIGNE PAR LIGNE**
```bash
sudo openssl req -x509 -newkey rsa:3072 -nodes -days 365 -subj "/CN=glpi.%domaine%" -addext "subjectAltName=DNS:glpi.%domaine%,IP:%ip_glpi%" -keyout /etc/ssl/private/glpi.key -out /etc/ssl/certs/glpi.crt
sudo chown root:root /etc/ssl/private/glpi.key
sudo chmod 600 /etc/ssl/private/glpi.key
```
`-x509` crée directement un certificat auto-signé ; `-nodes` laisse la clé sans phrase secrète, sinon Apache la demanderait à chaque démarrage.

### 2. Ajouter le site HTTPS

**Console %glpi%, forgewright@%glpi%:~$ - ⌨️ LIGNE PAR LIGNE**
```bash
sudo nano /etc/apache2/sites-available/glpi.conf
```
Dans ce fichier : change `*:80` en `*:443`, puis ajoute sous `ServerName` :
```apache
SSLEngine on
SSLCertificateFile /etc/ssl/certs/glpi.crt
SSLCertificateKeyFile /etc/ssl/private/glpi.key
```
Ajoute ensuite, à la fin du fichier, le site HTTP qui renvoie vers HTTPS :
```apache
<VirtualHost *:80>
    ServerName glpi.%domaine%
    Redirect permanent / https://%ip_glpi%/
</VirtualHost>
```

### 3. Activer et vérifier

**Console %glpi%, forgewright@%glpi%:~$ - ⌨️ LIGNE PAR LIGNE**
```bash
sudo a2enmod ssl
sudo apache2ctl configtest
sudo systemctl restart apache2
curl -kI https://localhost/
curl -I http://localhost/
```
Résultat attendu : `Syntax OK`, une réponse 200 ou 302 en HTTPS, et `Location: https://...` en HTTP.

## Pièges

- Clé privée lisible par tous : le certificat ne protège plus rien.
- Oublier le site HTTP : les anciens favoris ne marchent plus.
- Redémarrer Apache sans `configtest` : une faute de frappe coupe GLPI.

## Pour l'oral

- **Auto-signé ou autorité interne ?** Avec une autorité interne installée sur les postes, plus d'alerte, et un seul certificat à diffuser.
- **Expiration :** supervision de la date, renouvellement automatisé, date notée dans la documentation.
