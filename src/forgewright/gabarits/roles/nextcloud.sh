#!/bin/sh
# Nextcloud sur Debian 13 (Apache, PHP 8.4), archive officielle vérifiée par ForgeWright.
# Paramètres (/tmp/role-nextcloud.env, supprimé dès la lecture) :
#   ARCHIVE, VERSION, MDP_ADMIN, NOM_WEB, ADRESSE, URL_PUBLIQUE et PROXY (si publié), BDD_HOTE et BDD_MDP
#   (base sur le serveur MariaDB du lab ; sinon base locale), DC, DOMAINE, BASEDN, COMPTE_LDAP, MDP_LDAP
#   (annuaire Active Directory en LDAPS, si le lab a un contrôleur de domaine).
set -eu
export DEBIAN_FRONTEND=noninteractive
. /tmp/role-nextcloud.env
rm -f /tmp/role-nextcloud.env
RACINE=/var/www/nextcloud
DONNEES=/var/lib/nextcloud   # données hors de la racine web
occ() { sudo -u www-data php "${RACINE}/occ" --no-interaction "$@"; }

BDD_HOTE=${BDD_HOTE:-}
if [ -n "${BDD_HOTE}" ]; then
    echo "==> Paquets : Apache, PHP 8.4, client MariaDB (base sur ${BDD_HOTE})"
    SERVEUR_BDD=mariadb-client
else
    echo "==> Paquets : Apache, PHP 8.4, MariaDB (base locale)"
    SERVEUR_BDD=mariadb-server
fi
apt-get update -q
apt-get install -y -q apache2 libapache2-mod-php "${SERVEUR_BDD}" bzip2 cron php php-mysql php-gd php-curl php-mbstring \
    php-intl php-xml php-zip php-bcmath php-gmp php-apcu php-ldap

if [ -z "${BDD_HOTE}" ]; then
    echo "==> Base de données locale nextcloud (compte réservé à localhost)"
    BDD_MDP=$(head -c 24 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 24)
    mariadb -e "CREATE DATABASE IF NOT EXISTS nextcloud CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci;
CREATE USER IF NOT EXISTS 'nextcloud'@'localhost' IDENTIFIED BY '${BDD_MDP}';
ALTER USER 'nextcloud'@'localhost' IDENTIFIED BY '${BDD_MDP}';
GRANT ALL PRIVILEGES ON nextcloud.* TO 'nextcloud'@'localhost';"
    BDD_HOTE=localhost
fi

echo "==> Réglages PHP recommandés (mémoire 512 Mo, cache APCu, OPcache)"
for INI in /etc/php/*/apache2/php.ini /etc/php/*/cli/php.ini; do
    sed -i 's/^;*memory_limit.*/memory_limit = 512M/; s/^;*upload_max_filesize.*/upload_max_filesize = 100M/;
            s/^;*post_max_size.*/post_max_size = 100M/; s/^;*opcache.interned_strings_buffer.*/opcache.interned_strings_buffer = 16/' "$INI"
done
for MODS in /etc/php/*/mods-available; do
    printf 'apc.enable_cli=1\n' > "${MODS}/forgewright-apcu-cli.ini"
done
phpenmod forgewright-apcu-cli

echo "==> Nextcloud ${VERSION}"
rm -rf "${RACINE}"
tar -xjf "${ARCHIVE}" -C /var/www
rm -f "${ARCHIVE}"
install -d -o www-data -g www-data -m 750 "${DONNEES}"
chown -R www-data:www-data "${RACINE}"

echo "==> Installation (base ${BDD_HOTE}, compte admin)"
# occ n'accepte les mots de passe qu'en arguments : la commande ne dure que le temps de l'installation,
# dans une machine du lab, et rien n'est écrit dans un journal.
occ maintenance:install --database mysql --database-name nextcloud --database-host "${BDD_HOTE}" \
    --database-user nextcloud --database-pass "${BDD_MDP}" --admin-user admin --admin-pass "${MDP_ADMIN}" \
    --data-dir "${DONNEES}" >/dev/null
occ config:system:set trusted_domains 0 --value=localhost
occ config:system:set trusted_domains 1 --value="${NOM_WEB}"
occ config:system:set trusted_domains 2 --value="${ADRESSE}"
occ config:system:set overwrite.cli.url --value="http://${NOM_WEB}"
occ config:system:set memcache.local --value='\OC\Memcache\APCu'
occ config:system:set default_phone_region --value=FR
occ config:system:set maintenance_window_start --type=integer --value=1
occ background:cron >/dev/null
echo "*/5 * * * * php -f ${RACINE}/cron.php" | crontab -u www-data -

# Publication par le reverse proxy : Nextcloud génère ses liens en HTTPS et ne fait confiance qu'au proxy
# pour l'adresse réelle des visiteurs (X-Forwarded-For).
if [ -n "${URL_PUBLIQUE:-}" ]; then
    occ config:system:set overwriteprotocol --value=https
    occ config:system:set overwritehost --value="${NOM_WEB}"
    occ config:system:set overwrite.cli.url --value="${URL_PUBLIQUE}"
    occ config:system:set trusted_proxies 0 --value="${PROXY}"
    echo "==> Adresse publique : ${URL_PUBLIQUE} (proxy de confiance ${PROXY})"
fi

if [ -n "${DC:-}" ]; then
    echo "==> Annuaire Active Directory (LDAPS ${DC}, port 636, comptes actifs du domaine)"
    if [ -f /tmp/forgewright-ac.crt ]; then
        install -m 644 /tmp/forgewright-ac.crt /usr/local/share/ca-certificates/forgewright-lab.crt
        rm -f /tmp/forgewright-ac.crt
        update-ca-certificates >/dev/null
    fi
    occ app:enable user_ldap >/dev/null
    occ ldap:delete-config s01 >/dev/null 2>&1 || true
    occ ldap:create-empty-config >/dev/null
    for REGLAGE in "ldapHost|ldaps://${DC}" "ldapPort|636" "ldapAgentName|${COMPTE_LDAP}@${DOMAINE}" \
        "ldapBase|${BASEDN}" "ldapBaseUsers|${BASEDN}" "ldapBaseGroups|${BASEDN}" \
        "ldapUserFilter|(&(objectClass=user)(objectCategory=person)(!(userAccountControl:1.2.840.113556.1.4.803:=2)))" \
        "ldapLoginFilter|(&(objectClass=user)(objectCategory=person)(sAMAccountName=%uid))" \
        "ldapGroupFilter|(&(objectClass=group)(cn=GG_*))" "ldapUserDisplayName|displayName" \
        "ldapEmailAttribute|mail" "ldapExpertUsernameAttr|sAMAccountName" "ldapGroupMemberAssocAttr|member" \
        "turnOnPasswordChange|0" "ldapConfigurationActive|1"; do
        occ ldap:set-config s01 "${REGLAGE%%|*}" "${REGLAGE#*|}" >/dev/null
    done
    occ ldap:set-config s01 ldapAgentPassword "${MDP_LDAP}" >/dev/null
    if ! occ ldap:test-config s01 | grep -q "connection could be established"; then
        occ ldap:test-config s01 || true
        echo "Liaison LDAPS de Nextcloud refusée"
        exit 1
    fi
    echo "==> Liaison LDAPS du compte ${COMPTE_LDAP} vérifiée (connexion avec l'identifiant du domaine)"
else
    echo "==> Pas de contrôleur de domaine dans le lab : comptes internes de Nextcloud (admin) seulement"
fi

echo "==> Site web Apache (racine : ${RACINE})"
cat > /etc/apache2/sites-available/nextcloud.conf <<APACHE
<VirtualHost *:80>
    ServerName ${NOM_WEB}
    DocumentRoot ${RACINE}
    <Directory ${RACINE}>
        Require all granted
        AllowOverride All
        Options FollowSymLinks MultiViews
        <IfModule mod_dav.c>
            Dav off
        </IfModule>
    </Directory>
</VirtualHost>
APACHE
a2enmod -q rewrite headers env dir mime
a2dissite -q 000-default
a2ensite -q nextcloud
systemctl reload apache2

curl -fsS http://localhost/status.php | grep -q '"installed":true'
echo "==> Nextcloud prêt : http://${NOM_WEB}/ (compte admin)"
