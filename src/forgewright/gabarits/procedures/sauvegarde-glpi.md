# Procédure - Sauvegarder la base de GLPI et prouver la restauration

## Objectif

Sauvegarder chaque nuit la base glpi sur %serveur_bdd%, garder 7 jours, et prouver qu'une sauvegarde se restaure.

## Notions

| Notion | Définition |
| --- | --- |
| Sauvegarde logique | Export de la base en commandes SQL avec `mariadb-dump`, compressé avec gzip. |
| Cohérence | `--single-transaction` exporte la base à un instant précis sans bloquer GLPI. |
| Rotation | Suppression automatique des sauvegardes trop anciennes (`find -mtime +6 -delete` : 7 jours gardés). |
| Planification | cron lance une commande à heure fixe (`/etc/cron.d`). |
| RPO / RTO | Perte maximale acceptable (24 h avec une sauvegarde par nuit) / temps de remise en service. |
| Règle 3-2-1 | 3 copies, 2 supports, 1 hors site. |

## Schéma

```
 %glpi% --3306--> %serveur_bdd% : base glpi
                       |  cron 23 h 00 lance /usr/local/sbin/sauvegarde-glpi.sh   (A CREER)
                       v
                  /var/backups/glpi/glpi-AAAAMMJJ-HHMM.sql.gz   (7 jours)  (A CREER)
                       |  zcat | mariadb
                       v
                  base glpi_restauration (test)                            (A CREER)
                       ...> copie hors site : à proposer au jury (3-2-1)
```

## Mode opératoire

Console de %serveur_bdd% (`forgewright lab console <lab> %serveur_bdd%`), compte `forgewright`.

### 1. Constater

**Console %serveur_bdd%, forgewright@%serveur_bdd%:~$ - ⌨️ LIGNE PAR LIGNE**
```bash
sudo mariadb -e "SELECT COUNT(*) AS utilisateurs FROM glpi.glpi_users; SELECT COUNT(*) AS tickets FROM glpi.glpi_tickets;"
```
Tape ensuite le mot de passe du lab. Note les deux nombres : ils devront être identiques après restauration.

### 2. Dossier et script

**Console %serveur_bdd%, forgewright@%serveur_bdd%:~$ - 📋 BLOC ENTIER**
```bash
sudo install -d -m 700 /var/backups/glpi
sudo nano /usr/local/sbin/sauvegarde-glpi.sh
```
Dans nano, tape le script ci-dessous, enregistre (Ctrl+O, Entrée) et quitte (Ctrl+X) :
```bash
#!/bin/bash
# Sauvegarde quotidienne de la base glpi (7 jours conservés)
set -euo pipefail
DOSSIER=/var/backups/glpi
FICHIER="$DOSSIER/glpi-$(date +%Y%m%d-%H%M).sql.gz"
mariadb-dump --single-transaction --routines --triggers glpi | gzip > "$FICHIER"
find "$DOSSIER" -name 'glpi-*.sql.gz' -mtime +6 -delete
```
`set -euo pipefail` arrête le script à la première erreur, même si `mariadb-dump` échoue dans le tube vers gzip (sinon on obtient un fichier vide sans erreur).

**Console %serveur_bdd%, forgewright@%serveur_bdd%:~$ - 📋 BLOC ENTIER**
```bash
sudo chmod 700 /usr/local/sbin/sauvegarde-glpi.sh
sudo bash -n /usr/local/sbin/sauvegarde-glpi.sh && echo "syntaxe correcte"
time sudo /usr/local/sbin/sauvegarde-glpi.sh
sudo ls -lh /var/backups/glpi
```
Résultat attendu : « syntaxe correcte », la durée, puis un fichier de plusieurs centaines de Ko.

### 3. Planifier

**Console %serveur_bdd%, forgewright@%serveur_bdd%:~$ - 📋 BLOC ENTIER**
```bash
echo "0 23 * * * root /usr/local/sbin/sauvegarde-glpi.sh" | sudo tee /etc/cron.d/sauvegarde-glpi
systemctl is-active cron
```
Champs : minute, heure, jour, mois, jour de la semaine, puis le compte. Le nom du fichier ne doit pas contenir de point.

### 4. Restaurer dans une base de test et vérifier

**Console %serveur_bdd%, forgewright@%serveur_bdd%:~$ - 📋 BLOC ENTIER**
```bash
sudo mariadb -e "CREATE DATABASE glpi_restauration CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
DERNIER=$(sudo bash -c 'ls -t /var/backups/glpi/glpi-*.sql.gz | head -n 1')
time sudo bash -c "zcat $DERNIER | mariadb glpi_restauration"
sudo mariadb -e "SELECT COUNT(*) FROM glpi_restauration.glpi_users; SELECT COUNT(*) FROM glpi_restauration.glpi_tickets;"
```
Résultat attendu : les mêmes nombres qu'à l'étape 1. La durée de restauration est ton RTO pour cette base.

## Méthode graphique

Webmin (modules « Serveur de bases MySQL » et « Tâches planifiées ») ou phpMyAdmin (onglets Exporter et Importer) : plus visuels, mais chacun ajoute une interface d'administration à sécuriser ; phpMyAdmin ne planifie rien.

## Pièges

- Fichier de sauvegarde vide sans `pipefail` ; toujours vérifier la taille.
- Fichier cron ignoré s'il contient un point dans son nom ou s'il manque le champ du compte.
- Restaurer dans la base de production pour « tester ».
- Sauvegardes seulement sur le même serveur : perdues avec lui.

## Pour l'oral

- **3-2-1 :** ma solution donne 2 copies sur 1 serveur ; il faut une copie externalisée (autre serveur, NAS, stockage hors ligne).
- **RPO 24 h, RTO mesuré** pendant la restauration.
- **Détecter un échec :** supervision de l'âge et de la taille de la dernière sauvegarde.

## Documentation à rendre

Procédure de sauvegarde et de restauration, rapport de test de restauration (fichier, durée, nombres avant et après).
