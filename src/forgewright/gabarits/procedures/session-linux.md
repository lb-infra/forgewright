# Procédure de diagnostic - Les comptes du domaine ne se connectent plus sur un serveur Linux

Méthode, pas réponse : vérifier chaque brique dont dépend une connexion avec un compte AD sur %membre_linux%.

## Notions

| Notion | Définition |
| --- | --- |
| SSSD | Service Linux qui interroge l'AD (LDAP et Kerberos) et met les comptes en cache. |
| NSS (/etc/nsswitch.conf) | Indique où le système cherche les comptes : `files` (fichiers locaux) puis `sss` (SSSD, donc l'AD). |
| PAM | Modules qui vérifient le mot de passe à la connexion ; `pam_sss` délègue la vérification à SSSD. |
| Kerberos | Protocole d'authentification de l'AD par tickets ; il exige un DNS correct et des horloges proches. |
| Enregistrements SRV | Entrées DNS qui indiquent où sont les contrôleurs de domaine (_ldap._tcp.%domaine%). |
| adcli testjoin | Vérifie que le compte machine du serveur est toujours valide dans l'AD. |

## Schéma

```
 Connexion de prenom.nom sur %membre_linux%
   PAM --> SSSD --> DNS : où est le contrôleur ?  -->  %dc% (%ip_dc%)
   NSS --> SSSD         Kerberos : heure correcte ?     LDAP / Kerberos
 Briques à vérifier : (1) DNS  (2) heure  (3) SSSD  (4) NSS  (5) compte machine
```

## Méthode

Console de %membre_linux% (`forgewright lab console <lab> %membre_linux%`), compte local `forgewright`.

### 1. Le compte est-il connu du système ?

**Console %membre_linux%, forgewright@%membre_linux%:~$ - 📋 BLOC ENTIER**
```bash
id %utilisateur%
getent passwd %utilisateur%
```
Rien en retour = le système ne voit plus les comptes du domaine : piste SSSD, NSS ou DNS.

### 2. DNS : le contrôleur se résout-il ?

**Console %membre_linux%, forgewright@%membre_linux%:~$ - 📋 BLOC ENTIER**
```bash
cat /etc/resolv.conf
getent hosts %dc_fqdn%
```
Le serveur DNS (`nameserver`) doit être le contrôleur %ip_dc%. Si le nom ne se résout pas, Kerberos et SSSD ne trouvent plus le domaine.

### 3. L'heure

**Console %membre_linux%, forgewright@%membre_linux%:~$ - 📋 BLOC ENTIER**
```bash
date
timedatectl
```
Comparer avec l'heure du contrôleur. Kerberos tolère 5 minutes d'écart côté Windows ; les clients Linux récents (MIT krb5, option `kdc_timesync`) compensent un écart, mais une heure fausse reste à corriger.

### 4. SSSD et NSS

**Console %membre_linux%, forgewright@%membre_linux%:~$ - 📋 BLOC ENTIER**
```bash
systemctl is-active sssd; systemctl is-enabled sssd
sudo sssctl domain-status %domaine%
grep -E '^(passwd|group|shadow):' /etc/nsswitch.conf
sudo journalctl -u sssd -n 30 --no-pager
```
`sssctl domain-status` dit si SSSD est en ligne avec l'AD ; les lignes passwd, group et shadow de nsswitch.conf doivent contenir `sss` ; le journal de SSSD donne la cause d'une erreur.

### 5. Le lien avec le domaine

**Console %membre_linux%, forgewright@%membre_linux%:~$ - 📋 BLOC ENTIER**
```bash
realm list
sudo adcli testjoin --domain %domaine%
```
`realm list` montre la configuration de la jonction ; `adcli testjoin` doit répondre « Successfully validated join to domain ».

## Corriger

- Après chaque correction : `sudo sss_cache -E` (vide le cache de SSSD) et `sudo systemctl restart sssd`, puis refaire l'étape 1.
- Service arrêté : `sudo systemctl enable --now sssd`.
- Fichier modifié : remettre la bonne valeur avec `sudo nano <fichier>`.
- Ne refaire la jonction (`realm leave` puis `realm join`) que si `adcli testjoin` échoue alors que DNS et heure sont bons.

## Pièges

- Rejoindre de nouveau le domaine sans avoir trouvé la cause.
- Oublier de vider le cache de SSSD : l'ancien état reste visible.
- La console VMware est en QWERTY sur d'anciens modèles : `sudo loadkeys fr` ne marche pas sans les cartes clavier ; utiliser `sudo dpkg-reconfigure keyboard-configuration` puis `sudo setupcon`.

## Pour l'oral

- **Prérequis de Kerberos :** DNS qui trouve le contrôleur (enregistrements SRV), horloges proches, compte machine valide.
- **SSSD ou LDAP simple ?** SSSD gère Kerberos, le cache (connexion possible si le contrôleur est injoignable un moment) et la découverte du domaine.
- **Pourquoi les postes Windows n'étaient pas touchés ?** La panne est locale au serveur Linux : ses propres DNS, SSSD ou NSS.

## Documentation à rendre

Rapport d'incident : symptôme, commandes de diagnostic et résultats, cause, correction, vérification (`id`, `adcli testjoin`).
