#!/bin/sh
# Préparation du modèle OPNsense ForgeWright pour VirtualBox, lancée une fois l'installation terminée.
# Équivalent de preparation.sh (VMware) : les Guest Additions (greffon os-virtualbox) remplacent les VMware Tools,
# et la configuration arrive par les propriétés invitées /ForgeWright/* (VBoxControl) au lieu de guestinfo.
set -eu

echo "==> Version"
opnsense-version

echo "==> Guest Additions de VirtualBox (greffon os-virtualbox)"
pkg install -y os-virtualbox
VBOXCONTROL=""
for chemin in /usr/local/sbin/VBoxControl /usr/local/bin/VBoxControl; do
    [ -x "$chemin" ] && VBOXCONTROL="$chemin" && break
done
if [ -z "$VBOXCONTROL" ]; then
    echo "VBoxControl introuvable après l'installation du greffon"
    pkg info -l virtualbox-ose-additions-nox11 2>/dev/null | grep -i vbox || true
    exit 1
fi
echo "VBoxControl : $VBOXCONTROL"
ln -sf "$VBOXCONTROL" /usr/local/sbin/forgewright-vboxcontrol

echo "==> Pilote et service des Guest Additions à chaque démarrage, sans dépendre du réglage du greffon"
mkdir -p /usr/local/etc/rc.syshook.d/early /var/db/forgewright
cat > /usr/local/etc/rc.syshook.d/early/40-forgewright-vbox <<'HOOK'
#!/bin/sh
# Pilote vboxguest (propriétés invitées) puis VBoxService (adresse publiée, commandes de l'hôte).
kldload -n vboxguest 2>/dev/null || true
/usr/local/etc/rc.d/vboxguest onestart >/dev/null 2>&1 || true
/usr/local/etc/rc.d/vboxservice onestart >/dev/null 2>&1 || true
HOOK
chmod 755 /usr/local/etc/rc.syshook.d/early/40-forgewright-vbox
kldload -n vboxguest
/usr/local/sbin/forgewright-vboxcontrol --nologo guestproperty set /ForgeWright/preparation en-cours

echo "==> Configuration du pare-feu au premier démarrage de chaque clone"
fetch -q -o /usr/local/sbin/forgewright-premier-demarrage.py "${FORGEWRIGHT_URL}/forgewright-premier-demarrage.py"
chmod 755 /usr/local/sbin/forgewright-premier-demarrage.py
cat > /usr/local/etc/rc.syshook.d/early/50-forgewright <<'HOOK'
#!/bin/sh
# Avant le chargement de la configuration : applique celle transmise par ForgeWright (propriétés invitées).
# Le marqueur contient la génération de configuration appliquée ; ForgeWright l'augmente pour une modification du lab.
generation=$(/usr/local/sbin/forgewright-vboxcontrol --nologo guestproperty get /ForgeWright/generation 2>/dev/null \
    | sed -n 's/^Value: //p')
[ -f /var/db/forgewright/premier-demarrage.fait ] && [ "$(cat /var/db/forgewright/premier-demarrage.fait)" = "${generation:-1}" ] && exit 0
/usr/local/bin/python3 /usr/local/sbin/forgewright-premier-demarrage.py >> /var/log/forgewright-premier-demarrage.log 2>&1
HOOK
chmod 755 /usr/local/etc/rc.syshook.d/early/50-forgewright

echo "==> Scellement : clés d'hôte SSH, baux DHCP et marqueurs supprimés"
/usr/local/sbin/forgewright-vboxcontrol --nologo guestproperty delete /ForgeWright/preparation || true
rm -f /conf/sshd/ssh_host_* /etc/ssh/ssh_host_* /var/db/dhclient.leases.* /var/db/forgewright/* 2>/dev/null || true
echo "==> Préparation terminée"
echo "FORGEWRIGHT-OK"
