#!/bin/sh
# Proxmox VE sur Debian 13, phase 2 (après redémarrage sur le noyau Proxmox) : paquets, retrait du noyau
# Debian, pont réseau vmbr0, compte d'administration admin@pve. VForge redémarre ensuite la machine.
set -eu
export DEBIAN_FRONTEND=noninteractive
. /tmp/role-proxmox.env
rm -f /tmp/role-proxmox.env

case "$(uname -r)" in
    *pve*) ;;
    *) echo "La machine ne tourne pas sur le noyau Proxmox ($(uname -r)) : phase 1 incomplète"; exit 1 ;;
esac

echo "==> Paquets Proxmox VE (proxmox-ve, postfix en local, open-iscsi, chrony)"
echo "postfix postfix/main_mailer_type select Local only" | debconf-set-selections
echo "postfix postfix/mailname string $(hostname).vforge.internal" | debconf-set-selections
apt-get -y -q -o Dpkg::Options::=--force-confold install proxmox-ve postfix open-iscsi chrony

echo "==> Retrait du noyau Debian et de os-prober"
apt-get -y -q remove linux-image-amd64 'linux-image-6.12*' os-prober || true
update-grub

echo "==> Pont réseau vmbr0 (les VM de Proxmox sortent par la carte de la machine)"
carte=$(ls /sys/class/net | grep -Ev '^(lo|vmbr[0-9]+)$' | head -n 1)
cat > /etc/network/interfaces <<EOF
auto lo
iface lo inet loopback

iface $carte inet manual

auto vmbr0
iface vmbr0 inet dhcp
    bridge-ports $carte
    bridge-stp off
    bridge-fd 0
EOF

echo "==> Compte d'administration admin@pve (domaine « Proxmox VE authentication server »)"
pveum user delete admin@pve >/dev/null 2>&1 || true
pveum user add admin@pve --password "$MDP" --comment "Administrateur VForge"
pveum acl modify / --users admin@pve --roles Administrator
echo "==> Phase 2 terminée : interface web https://$(hostname -I | awk '{print $1}'):8006 (compte admin)"
