#!/bin/sh
# Proxmox VE sur Debian 13, phase 1 : nom résolu, dépôt officiel, noyau Proxmox.
# Méthode officielle : https://pve.proxmox.com/wiki/Install_Proxmox_VE_on_Debian_13_Trixie
# ForgeWright redémarre ensuite la machine sur le noyau Proxmox, puis lance la phase 2 (proxmox.sh).
set -eu
export DEBIAN_FRONTEND=noninteractive
CLE=/usr/share/keyrings/proxmox-archive-keyring.gpg
EMPREINTE=136673be77aba35dcce385b28737689ad64fd785a797e57897589aed08db6e45

echo "==> Nom de la machine résolu vers son adresse (exigé par Proxmox)"
nom=$(hostname)
ip=$(hostname -I | awk '{print $1}')
[ -n "$ip" ] || { echo "Aucune adresse IP : réseau non configuré"; exit 1; }
sed -i '/^127\.0\.1\.1/d' /etc/hosts
sed -i "/[[:space:]]$nom\$/d" /etc/hosts
echo "$ip $nom.forgewright.internal $nom" >> /etc/hosts
[ "$(hostname --ip-address | awk '{print $1}')" = "$ip" ] || { echo "hostname --ip-address ne donne pas $ip"; exit 1; }

echo "==> Clé du dépôt Proxmox, empreinte vérifiée"
apt-get update -q
apt-get -y -q install wget curl ca-certificates
wget -q https://enterprise.proxmox.com/debian/proxmox-archive-keyring-trixie.gpg -O "$CLE"
echo "$EMPREINTE  $CLE" | sha256sum -c --quiet || { echo "Empreinte de la clé Proxmox incorrecte"; rm -f "$CLE"; exit 1; }

echo "==> Dépôt pve-no-subscription"
cat > /etc/apt/sources.list.d/pve-install-repo.sources <<EOF
Types: deb
URIs: http://download.proxmox.com/debian/pve
Suites: trixie
Components: pve-no-subscription
Signed-By: $CLE
EOF
apt-get update -q
apt-get -y -q -o Dpkg::Options::=--force-confold full-upgrade

echo "==> Noyau Proxmox"
apt-get -y -q -o Dpkg::Options::=--force-confold install proxmox-default-kernel
echo "==> Phase 1 terminée : redémarrage sur le noyau Proxmox"
