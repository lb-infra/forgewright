#!/bin/sh
# Rôle glpi (Debian 13) : Apache, PHP, MariaDB, GLPI installé en ligne de commande,
# dossiers sensibles hors de la racine web, comptes par défaut neutralisés,
# authentification par l'annuaire Active Directory (LDAP, compte de service dédié).
# Paramètres lus dans /tmp/role-glpi.env (copié par VForge, supprimé aussitôt).
set -eu
. /tmp/role-glpi.env
rm -f /tmp/role-glpi.env
export DEBIAN_FRONTEND=noninteractive

# Reprise possible : une installation déjà faite est conservée, seules les étapes
# suivantes (annuaire, site web) sont rejouées.
if [ -f /etc/glpi/config_db.php ]; then
    echo "Déjà installé : reprise à l'étape de l'annuaire."
    rm -f "${ARCHIVE}"
else
echo "==> Paquets : Apache, PHP, MariaDB"
apt-get update -q
apt-get install -y -q apache2 mariadb-server php php-mysql php-curl php-gd php-intl php-ldap php-mbstring \
    php-xml php-zip php-bz2 php-bcmath php-opcache libapache2-mod-php >/dev/null

echo "==> Base de données"
MDP_BASE=$(head -c 24 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 24)
mariadb -e "CREATE DATABASE IF NOT EXISTS glpi CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER IF NOT EXISTS 'glpi'@'localhost' IDENTIFIED BY '${MDP_BASE}';
GRANT ALL PRIVILEGES ON glpi.* TO 'glpi'@'localhost';
GRANT SELECT ON mysql.time_zone_name TO 'glpi'@'localhost';
FLUSH PRIVILEGES;"
mariadb-tzinfo-to-sql /usr/share/zoneinfo 2>/dev/null | mariadb mysql

echo "==> GLPI ${VERSION}"
tar -xzf "${ARCHIVE}" -C /var/www
rm -f "${ARCHIVE}"
mkdir -p /etc/glpi /var/lib/glpi /var/log/glpi
cp -a /var/www/glpi/files/. /var/lib/glpi/
cat > /var/www/glpi/inc/downstream.php <<'PHP'
<?php
define('GLPI_CONFIG_DIR', '/etc/glpi/');
if (file_exists(GLPI_CONFIG_DIR . '/local_define.php')) {
    require_once GLPI_CONFIG_DIR . '/local_define.php';
}
PHP
cat > /etc/glpi/local_define.php <<'PHP'
<?php
define('GLPI_VAR_DIR', '/var/lib/glpi');
define('GLPI_LOG_DIR', '/var/log/glpi');
PHP
chown -R www-data:www-data /etc/glpi /var/lib/glpi /var/log/glpi
chown -R root:root /var/www/glpi
chown -R www-data:www-data /var/www/glpi/marketplace

echo "==> Installation de la base GLPI (quelques minutes)"
sudo -u www-data php /var/www/glpi/bin/console db:install --no-interaction --default-language=fr_FR \
    --db-host=localhost --db-name=glpi --db-user=glpi --db-password="${MDP_BASE}" >/dev/null
rm -f /var/www/glpi/install/install.php

echo "==> Comptes par défaut : glpi reçoit le mot de passe du lab, les autres sont désactivés"
EMPREINTE=$(php -r 'echo password_hash($argv[1], PASSWORD_DEFAULT);' "${MDP_ADMIN}")
mariadb glpi -e "UPDATE glpi_users SET password='${EMPREINTE}' WHERE name='glpi';
UPDATE glpi_users SET is_active=0 WHERE name IN ('tech','normal','post-only');"
fi


echo "==> Annuaire Active Directory (LDAP ${DC})"
# Chiffrement avec la clé de GLPI (glpicrypt.key). Le chargeur de GLPI définit GLPI_ROOT
# mais pas GLPI_CONFIG_DIR (posé par le noyau complet) : on le pose après, s'il manque.
SECRET=$(sudo -u www-data php -r 'require "/var/www/glpi/vendor/autoload.php"; if (!defined("GLPI_CONFIG_DIR")) { define("GLPI_CONFIG_DIR", "/etc/glpi"); } echo (new GLPIKey())->encrypt($argv[1]);' "${MDP_LDAP}")
test -n "${SECRET}"
mariadb glpi -e "DELETE FROM glpi_authldaps WHERE name='Active Directory ${DOMAINE}';
INSERT INTO glpi_authldaps (name, host, basedn, rootdn, rootdn_passwd, port, \`condition\`,
    login_field, sync_field, use_tls, group_field, group_condition, group_search_type, group_member_field,
    email1_field, realname_field, firstname_field, phone_field, use_dn, is_active, is_default, date_creation)
VALUES ('Active Directory ${DOMAINE}', '${DC}', '${BASEDN}', '${COMPTE_LDAP}@${DOMAINE}', '${SECRET}', 389,
    '(&(objectClass=user)(objectCategory=person)(!(userAccountControl:1.2.840.113556.1.4.803:=2)))',
    'samaccountname', 'objectguid', 0, 'memberof', '(&(objectClass=user)(objectCategory=person))', 0, 'member',
    'mail', 'sn', 'givenname', 'telephonenumber', 1, 1, 1, NOW());"

echo "==> Site web Apache (racine : /var/www/glpi/public)"
cat > /etc/apache2/sites-available/glpi.conf <<APACHE
<VirtualHost *:80>
    ServerName ${NOM_WEB}
    DocumentRoot /var/www/glpi/public
    <Directory /var/www/glpi/public>
        Require all granted
        RewriteEngine On
        RewriteCond %{HTTP:Authorization} ^(.+)$
        RewriteRule .* - [E=HTTP_AUTHORIZATION:%{HTTP:Authorization}]
        RewriteCond %{REQUEST_FILENAME} !-f
        RewriteRule ^(.*)$ index.php [QSA,L]
    </Directory>
</VirtualHost>
APACHE
PHPINI=$(ls -d /etc/php/*/apache2/php.ini | head -n 1)
sed -i 's/^;*session.cookie_httponly.*/session.cookie_httponly = On/' "$PHPINI"
a2enmod -q rewrite
a2dissite -q 000-default
a2ensite -q glpi
systemctl reload apache2

echo "==> GLPI prêt : http://${NOM_WEB}/ (compte glpi)"
