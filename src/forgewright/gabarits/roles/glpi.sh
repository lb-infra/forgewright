#!/bin/sh
# Rôle glpi (Debian 13) : Apache, PHP, MariaDB, GLPI installé en ligne de commande,
# dossiers sensibles hors de la racine web, comptes par défaut neutralisés,
# authentification par l'annuaire Active Directory (LDAP, compte de service dédié).
# Paramètres lus dans /tmp/role-glpi.env (copié par ForgeWright, supprimé aussitôt).
set -eu
umask 022  # fichiers de configuration lisibles par www-data, quel que soit l'umask du lanceur
. /tmp/role-glpi.env
rm -f /tmp/role-glpi.env
export DEBIAN_FRONTEND=noninteractive

# Base distante (serveur MariaDB dédié) si BDD_HOTE est fourni, sinon base locale.
# Les commandes SQL lisent leurs identifiants dans un fichier réservé à root, supprimé en fin de script :
# le mot de passe n'apparaît jamais dans la liste des processus.
BDD_HOTE=${BDD_HOTE:-}
if [ -n "${BDD_HOTE}" ]; then
    IDENTIFIANTS=/root/.forgewright-bdd.cnf
    (umask 077; printf '[client]\nhost=%s\nuser=glpi\npassword="%s"\n' "${BDD_HOTE}" "${BDD_MDP}" > "${IDENTIFIANTS}")
    trap 'rm -f /root/.forgewright-bdd.cnf' EXIT
    sql() { mariadb --defaults-extra-file="${IDENTIFIANTS}" glpi "$@"; }
else
    sql() { mariadb glpi "$@"; }
fi

# Reprise possible : une installation déjà faite est conservée, seules les étapes
# suivantes (annuaire, site web) sont rejouées.
if [ -f /etc/glpi/config_db.php ]; then
    echo "Déjà installé : reprise à l'étape de l'annuaire."
    rm -f "${ARCHIVE}"
else
if [ -n "${BDD_HOTE}" ]; then
    echo "==> Paquets : Apache, PHP, client MariaDB (base sur ${BDD_HOTE})"
    SERVEUR_BDD=mariadb-client
else
    echo "==> Paquets : Apache, PHP, MariaDB"
    SERVEUR_BDD=mariadb-server
fi
apt-get update -q
apt-get install -y -q apache2 "${SERVEUR_BDD}" php php-mysql php-curl php-gd php-intl php-ldap php-mbstring \
    php-xml php-zip php-bz2 php-bcmath php-opcache libapache2-mod-php >/dev/null

if [ -n "${BDD_HOTE}" ]; then
    echo "==> Base de données distante : ${BDD_HOTE}"
    MDP_BASE=${BDD_MDP}
    sql -e "SELECT 1" >/dev/null  # échoue tout de suite si le serveur de bases est injoignable
else
    echo "==> Base de données"
    MDP_BASE=$(head -c 24 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 24)
    mariadb -e "CREATE DATABASE IF NOT EXISTS glpi CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER IF NOT EXISTS 'glpi'@'localhost' IDENTIFIED BY '${MDP_BASE}';
ALTER USER 'glpi'@'localhost' IDENTIFIED BY '${MDP_BASE}';
GRANT ALL PRIVILEGES ON glpi.* TO 'glpi'@'localhost';
GRANT SELECT ON mysql.time_zone_name TO 'glpi'@'localhost';
FLUSH PRIVILEGES;"
    mariadb-tzinfo-to-sql /usr/share/zoneinfo 2>/dev/null | mariadb mysql
fi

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
chmod 644 /var/www/glpi/inc/downstream.php /etc/glpi/local_define.php  # même s'ils existaient (reprise)
chown -R www-data:www-data /etc/glpi /var/lib/glpi /var/log/glpi
chown -R root:root /var/www/glpi
chown -R www-data:www-data /var/www/glpi/marketplace

echo "==> Installation de la base GLPI (quelques minutes)"
# --force : une installation interrompue a pu laisser des tables (pas de config_db.php : on repart de zéro).
sudo -u www-data php /var/www/glpi/bin/console db:install --no-interaction --force --default-language=fr_FR \
    --db-host="${BDD_HOTE:-localhost}" --db-name=glpi --db-user=glpi --db-password="${MDP_BASE}" >/dev/null
rm -f /var/www/glpi/install/install.php

echo "==> Comptes par défaut : glpi reçoit le mot de passe du lab, les autres sont désactivés"
EMPREINTE=$(php -r 'echo password_hash($argv[1], PASSWORD_DEFAULT);' "${MDP_ADMIN}")
sql -e "UPDATE glpi_users SET password='${EMPREINTE}' WHERE name='glpi';
UPDATE glpi_users SET is_active=0 WHERE name IN ('tech','normal','post-only');"
fi


# Sans contrôleur de domaine dans le lab : comptes internes de GLPI seulement.
if [ -n "${DC:-}" ]; then
echo "==> Annuaire Active Directory (LDAPS ${DC}, port 636)"
# Windows Server 2025 refuse les liaisons LDAP simples non chiffrées : GLPI passe par LDAPS,
# en vérifiant le certificat du contrôleur avec l'AC du lab (ajoutée aux autorités du système).
if [ -f /tmp/forgewright-ac.crt ]; then
    install -m 644 /tmp/forgewright-ac.crt /usr/local/share/ca-certificates/forgewright-lab.crt
    rm -f /tmp/forgewright-ac.crt
    update-ca-certificates >/dev/null
fi
# Chiffrement avec la clé de GLPI (glpicrypt.key). Le chargeur de GLPI définit GLPI_ROOT
# mais pas GLPI_CONFIG_DIR (posé par le noyau complet) : on le pose après, s'il manque.
SECRET=$(sudo -u www-data php -r 'require "/var/www/glpi/vendor/autoload.php"; if (!defined("GLPI_CONFIG_DIR")) { define("GLPI_CONFIG_DIR", "/etc/glpi"); } echo (new GLPIKey())->encrypt($argv[1]);' "${MDP_LDAP}")
test -n "${SECRET}"
sql -e "DELETE FROM glpi_authldaps WHERE name='Active Directory ${DOMAINE}';
INSERT INTO glpi_authldaps (name, host, basedn, rootdn, rootdn_passwd, port, \`condition\`,
    login_field, sync_field, use_tls, group_field, group_condition, group_search_type, group_member_field,
    email1_field, realname_field, firstname_field, phone_field, use_dn, is_active, is_default, date_creation)
VALUES ('Active Directory ${DOMAINE}', 'ldaps://${DC}', '${BASEDN}', '${COMPTE_LDAP}@${DOMAINE}', '${SECRET}', 636,
    '(&(objectClass=user)(objectCategory=person)(!(userAccountControl:1.2.840.113556.1.4.803:=2)))',
    'samaccountname', 'objectguid', 0, 'memberof', '(&(objectClass=user)(objectCategory=person))', 0, 'member',
    'mail', 'sn', 'givenname', 'telephonenumber', 1, 1, 1, NOW());"

# Contrôle : vraie liaison du compte de service (mot de passe passé par l'environnement, jamais en argument).
if ! LIAISON="${COMPTE_LDAP}@${DOMAINE}" MDP="${MDP_LDAP}" php -r '
    $c = ldap_connect("ldaps://" . $argv[1] . ":636");
    ldap_set_option($c, LDAP_OPT_PROTOCOL_VERSION, 3);
    ldap_set_option($c, LDAP_OPT_REFERRALS, 0);
    if (!@ldap_bind($c, getenv("LIAISON"), getenv("MDP"))) {
        ldap_get_option($c, LDAP_OPT_DIAGNOSTIC_MESSAGE, $detail);
        fwrite(STDERR, "liaison LDAPS refusée : " . ldap_error($c) . " " . $detail . "\n");
        exit(1);
    }' "${DC}"; then
    exit 1
fi
echo "==> Liaison LDAPS du compte ${COMPTE_LDAP} vérifiée"

# Droits par groupe AD (règles d'habilitation, réappliquées à chaque connexion) :
# membres de GLPI-Admins -> Super-Admin, de GLPI-Techniciens -> Technician ; les autres : Self-Service.
# Chaque règle fixe aussi le profil ouvert à la connexion ; toutes les règles s'appliquent dans l'ordre,
# la dernière qui correspond l'emporte : la règle Admin vient donc après la règle Technicien.
echo "==> Droits GLPI par groupe AD : GLPI-Admins (Super-Admin), GLPI-Techniciens (Technician)"
sql -e "DELETE r, c, a FROM glpi_rules r LEFT JOIN glpi_rulecriterias c ON c.rules_id = r.id
    LEFT JOIN glpi_ruleactions a ON a.rules_id = r.id WHERE r.sub_type = 'RuleRight' AND r.name LIKE 'ForgeWright - %';"
for DROIT in "GLPI-Techniciens|Technician" "GLPI-Admins|Super-Admin"; do
    GROUPE=${DROIT%|*}
    PROFIL=${DROIT#*|}
    sql -e "INSERT INTO glpi_rules (entities_id, sub_type, ranking, name, description, \`match\`, is_active, is_recursive,
        uuid, \`condition\`, date_mod, date_creation)
    SELECT 0, 'RuleRight', COALESCE(MAX(ranking), 0) + 1, 'ForgeWright - groupe AD ${GROUPE}',
        'Profil ${PROFIL} pour les membres du groupe AD ${GROUPE}', 'AND', 1, 1, UUID(), 0, NOW(), NOW()
    FROM glpi_rules WHERE sub_type = 'RuleRight';
SET @regle = LAST_INSERT_ID();
INSERT INTO glpi_rulecriterias (rules_id, criteria, \`condition\`, pattern) VALUES (@regle, 'memberof', 2, 'CN=${GROUPE},');
INSERT INTO glpi_ruleactions (rules_id, action_type, field, value) VALUES
    (@regle, 'assign', 'profiles_id', (SELECT id FROM glpi_profiles WHERE name = '${PROFIL}')),
    (@regle, 'assign', '_profiles_id_default', (SELECT id FROM glpi_profiles WHERE name = '${PROFIL}')),
    (@regle, 'assign', 'entities_id', '0'),
    (@regle, 'assign', 'is_recursive', '1');"
done
else
    echo "==> Pas de contrôleur de domaine dans le lab : comptes internes de GLPI (glpi) seulement"
fi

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

# Adresse publique (derrière le reverse proxy) : liens et redirections générés par GLPI en HTTPS.
if [ -n "${URL_PUBLIQUE:-}" ]; then
    sql -e "UPDATE glpi_configs SET value='${URL_PUBLIQUE}' WHERE context='core' AND name='url_base';"
    echo "==> Adresse publique : ${URL_PUBLIQUE}"
fi

# Données de démonstration des tableaux de bord : désactivées pour n'afficher que les vraies données.
# Le nom exact du réglage change selon les versions : on désactive tout réglage « demo » du cœur.
DEMO=$(sql -N -e "SELECT GROUP_CONCAT(name) FROM glpi_configs WHERE context='core' AND name LIKE '%demo%' AND value<>'0';")
if [ -n "${DEMO}" ] && [ "${DEMO}" != "NULL" ]; then
    sql -e "UPDATE glpi_configs SET value='0' WHERE context='core' AND name LIKE '%demo%';"
    echo "==> Données de démonstration désactivées (${DEMO})"
else
    echo "==> Aucune donnée de démonstration active"
fi

echo "==> GLPI prêt : http://${NOM_WEB}/ (compte glpi)"
