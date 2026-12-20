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
mkdir -p /usr/local/etc/rc.syshook.d/early /var/db/forgewright
fetch -q -o /usr/local/sbin/forgewright-premier-demarrage.py "${FORGEWRIGHT_URL}/forgewright-premier-demarrage.py"
chmod 755 /usr/local/sbin/forgewright-premier-demarrage.py
cat > /usr/local/etc/rc.syshook.d/early/50-forgewright <<'HOOK'
#!/bin/sh
# Avant le chargement de la configuration : applique celle transmise par ForgeWright (guestinfo).
# Le marqueur contient la génération de configuration appliquée ; ForgeWright l'augmente pour une
# modification du lab (nouvelle zone, nouveaux flux) : la configuration est alors regénérée.
generation=$(/usr/local/bin/vmware-rpctool "info-get guestinfo.forgewright.generation" 2>/dev/null || true)
[ -f /var/db/forgewright/premier-demarrage.fait ] && [ "$(cat /var/db/forgewright/premier-demarrage.fait)" = "${generation:-1}" ] && exit 0
/usr/local/bin/python3 /usr/local/sbin/forgewright-premier-demarrage.py >> /var/log/forgewright-premier-demarrage.log 2>&1
HOOK
chmod 755 /usr/local/etc/rc.syshook.d/early/50-forgewright

echo "==> Scellement : clés d'hôte SSH et baux DHCP supprimés"
rm -f /conf/sshd/ssh_host_* /etc/ssh/ssh_host_* /var/db/dhclient.leases.* 2>/dev/null || true
echo "==> Préparation terminée"
echo "FORGEWRIGHT-OK"
