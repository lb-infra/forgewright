#!/bin/sh
# Préparation du modèle OPNsense ForgeWright pour Proxmox, lancée une fois l'installation terminée.
# Équivalent de preparation.sh (VMware) : l'agent invité QEMU remplace les VMware Tools, et la configuration
# arrive par /conf/vforge/config.json (déposé par l'agent) au lieu de guestinfo.
set -eu

echo "==> Version"
opnsense-version

echo "==> Agent invité QEMU (greffon officiel os-qemu-guest-agent)"
pkg install -y os-qemu-guest-agent
test -x /usr/local/etc/rc.d/qemu-guest-agent

echo "==> Démarrage de l'agent à chaque démarrage, sans dépendre du réglage du greffon"
mkdir -p /usr/local/etc/rc.syshook.d/early /var/db/vforge /conf/vforge
cat > /usr/local/etc/rc.syshook.d/early/40-vforge-agent <<'HOOK'
#!/bin/sh
# Canal virtio de l'agent invité, puis l'agent : ForgeWright pilote la machine par là (sans réseau).
kldload -n virtio_console 2>/dev/null || true
/usr/local/etc/rc.d/qemu-guest-agent onestart >/dev/null 2>&1 || true
HOOK
chmod 755 /usr/local/etc/rc.syshook.d/early/40-vforge-agent

echo "==> Configuration du pare-feu au premier démarrage de chaque clone"
fetch -q -o /usr/local/sbin/vforge-premier-demarrage.py "${VFORGE_URL}/vforge-premier-demarrage.py"
chmod 755 /usr/local/sbin/vforge-premier-demarrage.py
cat > /usr/local/etc/rc.syshook.d/early/50-vforge <<'HOOK'
#!/bin/sh
# Avant le chargement de la configuration : applique celle déposée par ForgeWright (/conf/vforge/config.json).
# Le marqueur contient la génération appliquée ; ForgeWright l'augmente pour une modification du lab.
generation=$(/usr/local/bin/python3 -c 'import json; print(json.load(open("/conf/vforge/config.json")).get("generation", "1"))' 2>/dev/null || echo 1)
[ -f /var/db/vforge/premier-demarrage.fait ] && [ "$(cat /var/db/vforge/premier-demarrage.fait)" = "${generation}" ] && exit 0
/usr/local/bin/python3 /usr/local/sbin/vforge-premier-demarrage.py >> /var/log/vforge-premier-demarrage.log 2>&1
HOOK
chmod 755 /usr/local/etc/rc.syshook.d/early/50-vforge

echo "==> Scellement : clés d'hôte SSH, baux DHCP et marqueurs supprimés"
rm -f /conf/sshd/ssh_host_* /etc/ssh/ssh_host_* /var/db/dhclient.leases.* /var/db/vforge/* 2>/dev/null || true
echo "==> Préparation terminée"
echo "VFORGE-OK"
