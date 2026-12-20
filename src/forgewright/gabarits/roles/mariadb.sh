#!/bin/sh
# Rôle mariadb (Debian 13) : serveur de bases de données dédié pour les applications du lab.
# - le serveur n'écoute que sur sa propre adresse (pas sur toutes les interfaces) ;
# - un compte par base, autorisé uniquement depuis l'adresse de son application ;
# - fuseaux horaires chargés (exigés par GLPI).
# Paramètres lus dans /tmp/role-mariadb.env (copié par ForgeWright, supprimé aussitôt) :
#   ADRESSE=10.x.y.z   BASES="base|adresse_application|mot_de_passe;..."
set -eu
. /tmp/role-mariadb.env
rm -f /tmp/role-mariadb.env
export DEBIAN_FRONTEND=noninteractive

echo "==> Paquet MariaDB"
apt-get update -q
apt-get install -y -q mariadb-server >/dev/null

echo "==> Écoute sur ${ADRESSE} uniquement"
cat > /etc/mysql/mariadb.conf.d/99-forgewright.cnf <<CNF
[mysqld]
bind-address = ${ADRESSE}
CNF
systemctl restart mariadb
mariadb-tzinfo-to-sql /usr/share/zoneinfo 2>/dev/null | mariadb mysql

IFS_AVANT=$IFS
IFS=';'
for ENTREE in ${BASES}; do
    IFS='|' read -r BASE CLIENT MDP <<FIN
${ENTREE}
FIN
    # Relancer le rôle remet le mot de passe à jour (reprise sans erreur).
    mariadb -e "CREATE DATABASE IF NOT EXISTS \`${BASE}\` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER IF NOT EXISTS '${BASE}'@'${CLIENT}' IDENTIFIED BY '${MDP}';
ALTER USER '${BASE}'@'${CLIENT}' IDENTIFIED BY '${MDP}';
GRANT ALL PRIVILEGES ON \`${BASE}\`.* TO '${BASE}'@'${CLIENT}';
GRANT SELECT ON mysql.time_zone_name TO '${BASE}'@'${CLIENT}';
FLUSH PRIVILEGES;"
    # Application déplacée : l'accès depuis toute autre adresse est retiré.
    IFS=$IFS_AVANT
    for ANCIEN in $(mariadb -N -e "SELECT Host FROM mysql.user WHERE User = '${BASE}' AND Host <> '${CLIENT}'"); do
        mariadb -e "DROP USER '${BASE}'@'${ANCIEN}'"
        echo "==> Base ${BASE} : accès depuis ${ANCIEN} retiré"
    done
    IFS=';'
    echo "==> Base ${BASE} : accès réservé à ${CLIENT}"
done
IFS=$IFS_AVANT
echo "==> Serveur de bases prêt"
