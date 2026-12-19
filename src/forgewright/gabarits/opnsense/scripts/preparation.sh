#!/bin/sh
# Préparation du modèle OPNsense ForgeWright, lancée une fois l'installation terminée.
# Sa sortie est renvoyée au constructeur ForgeWright (journal de construction).
set -eu

echo "==> Version"
opnsense-version

echo "==> VMware Tools (greffon officiel os-vmware)"
pkg install -y os-vmware
test -x /usr/local/bin/vmware-rpctool

echo "==> Configuration du pare-feu au premier démarrage de chaque clone"
mkdir -p /usr/local/etc/rc.syshook.d/early /var/db/vforge
fetch -q -o /usr/local/sbin/vforge-premier-demarrage.py "${VFORGE_URL}/vforge-premier-demarrage.py"
chmod 755 /usr/local/sbin/vforge-premier-demarrage.py
cat > /usr/local/etc/rc.syshook.d/early/50-vforge <<'HOOK'
#!/bin/sh
# Avant le chargement de la configuration : applique celle transmise par ForgeWright (guestinfo).
# Le marqueur contient la génération de configuration appliquée ; ForgeWright l'augmente pour une
# modification du lab (nouvelle zone, nouveaux flux) : la configuration est alors regénérée.
generation=$(/usr/local/bin/vmware-rpctool "info-get guestinfo.vforge.generation" 2>/dev/null || true)
[ -f /var/db/vforge/premier-demarrage.fait ] && [ "$(cat /var/db/vforge/premier-demarrage.fait)" = "${generation:-1}" ] && exit 0
/usr/local/bin/python3 /usr/local/sbin/vforge-premier-demarrage.py >> /var/log/vforge-premier-demarrage.log 2>&1
HOOK
chmod 755 /usr/local/etc/rc.syshook.d/early/50-vforge

echo "==> Scellement : clés d'hôte SSH et baux DHCP supprimés"
rm -f /conf/sshd/ssh_host_* /etc/ssh/ssh_host_* /var/db/dhclient.leases.* 2>/dev/null || true
echo "==> Préparation terminée"
echo "VFORGE-OK"
