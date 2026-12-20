#!/bin/sh
# Rôle reverse-proxy (Debian 13, zone DMZ) : nginx publie en HTTPS les services web du lab.
# - HTTP redirigé vers HTTPS ; TLS 1.2 et 1.3 uniquement ;
# - certificat émis par l'autorité de certification du lab (contrainte au domaine du lab) ;
# - en-têtes de sécurité (HSTS, nosniff, protection contre l'intégration dans un cadre) ;
# - chaque site relaie vers son service, dans la zone serveurs, par le seul flux ouvert sur le pare-feu.
# Paramètres dans /tmp/role-reverse-proxy.env ; certificat et clé dans /tmp/forgewright-web.{crt,key}.
set -eu
. /tmp/role-reverse-proxy.env
rm -f /tmp/role-reverse-proxy.env
export DEBIAN_FRONTEND=noninteractive

echo "==> Paquet nginx"
apt-get update -q >/dev/null
apt-get install -y -q nginx >/dev/null

echo "==> Certificat du lab"
install -d -m 750 -o root -g www-data /etc/nginx/forgewright
install -m 644 /tmp/forgewright-web.crt /etc/nginx/forgewright/web.crt
install -m 640 -g www-data /tmp/forgewright-web.key /etc/nginx/forgewright/web.key
rm -f /tmp/forgewright-web.crt /tmp/forgewright-web.key

# nginx.conf de Debian règle déjà ssl_protocols, ssl_prefer_server_ciphers et server_tokens au niveau http :
# tous les réglages ForgeWright sont posés dans chaque site (niveau server, prioritaire). Un doublon au niveau
# http ferait échouer la configuration.
rm -f /etc/nginx/conf.d/forgewright-securite.conf

# « http2 on; » existe depuis nginx 1.25.1 (Debian 13 : 1.26) ; avant, HTTP/2 se déclare sur la ligne listen.
VERSION=$(nginx -v 2>&1 | sed 's|.*nginx/||; s| .*||')
if [ "$(printf '%s\n1.25.1\n' "${VERSION}" | sort -V | head -n 1)" = "1.25.1" ]; then
    ECOUTE="listen 443 ssl;
    http2 on;"
else
    ECOUTE="listen 443 ssl http2;"
fi

rm -f /etc/nginx/sites-enabled/default /etc/nginx/sites-enabled/forgewright-*
# SITES : « nom|adresse:port;... »
echo "${SITES}" | tr ';' '\n' | while IFS='|' read -r nom cible; do
    [ -n "${nom}" ] || continue
    cat > "/etc/nginx/sites-available/forgewright-${nom}" <<NGINX
server {
    listen 80;
    server_name ${nom};
    return 301 https://\$host\$request_uri;
}
server {
    ${ECOUTE}
    server_name ${nom};
    ssl_certificate /etc/nginx/forgewright/web.crt;
    ssl_certificate_key /etc/nginx/forgewright/web.key;
    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_prefer_server_ciphers off;
    ssl_session_cache shared:FORGEWRIGHT:10m;
    server_tokens off;
    add_header Strict-Transport-Security "max-age=31536000" always;
    add_header X-Content-Type-Options nosniff always;
    add_header X-Frame-Options SAMEORIGIN always;
    add_header Referrer-Policy strict-origin-when-cross-origin always;
    client_max_body_size 100m;
    location / {
        proxy_pass http://${cible};
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto https;
    }
}
NGINX
    ln -sf "/etc/nginx/sites-available/forgewright-${nom}" "/etc/nginx/sites-enabled/forgewright-${nom}"
    echo "==> Site https://${nom}/ -> http://${cible}/"
done
if ! nginx -t 2>/tmp/nginx-test.txt; then
    cat /tmp/nginx-test.txt
    exit 1
fi
systemctl reload-or-restart nginx
echo "==> Reverse proxy prêt"
