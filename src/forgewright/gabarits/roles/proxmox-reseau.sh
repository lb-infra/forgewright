#!/bin/sh
# Proxmox VE : pont réseau vmbr0 (les VM de Proxmox sortent par la carte de la machine).
# Écrit au format de Proxmox et sans fichier « interfaces.new » en attente : au démarrage, Proxmox
# recopie ce fichier par-dessus /etc/network/interfaces (c'est ce qui effaçait le pont auparavant).
# ForgeWright redémarre ensuite la machine et vérifie que vmbr0 porte bien l'adresse.
set -eu
# Carte physique uniquement : celles qui ont un périphérique (« device »). Le noyau Proxmox ajoute par exemple
# « bonding_masters » dans /sys/class/net, qui n'est pas une carte.
carte=""
for chemin in /sys/class/net/*; do
    if [ -e "$chemin/device" ]; then carte=$(basename "$chemin"); break; fi
done
if [ -z "$carte" ]; then echo "Aucune carte réseau physique trouvée"; ls /sys/class/net; exit 1; fi
echo "==> Pont vmbr0 sur la carte $carte (adresse par DHCP)"
rm -f /etc/network/interfaces.new
cat > /etc/network/interfaces <<EOF
# Configuration réseau écrite par ForgeWright (pont vmbr0 pour les VM de Proxmox)

source /etc/network/interfaces.d/*

auto lo
iface lo inet loopback

iface $carte inet manual

auto vmbr0
iface vmbr0 inet dhcp
	bridge-ports $carte
	bridge-stp off
	bridge-fd 0
EOF
echo "==> Fichier « interfaces.new » en attente supprimé : la configuration survivra au redémarrage"
