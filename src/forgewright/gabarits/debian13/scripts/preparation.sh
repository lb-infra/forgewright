#!/bin/sh
# Préparation du modèle Debian 13 ForgeWright (lancé par ForgeWright avec sudo).
# 1. mises à jour  2. accès SSH par clé  3. script de scellement final
set -eu
export DEBIAN_FRONTEND=noninteractive

echo "==> Mises à jour"
apt-get update
apt-get -y full-upgrade
apt-get -y autoremove --purge
apt-get clean

echo "==> Clavier français (AZERTY) sur la console"
# Le choix de l'installateur (xkb-keymap fr) ne s'applique qu'à l'interface graphique : sans
# console-setup, la console VMware reste en QWERTY et les commandes sont pénibles à taper.
cat > /etc/default/keyboard <<'CLAVIER'
XKBMODEL="pc105"
XKBLAYOUT="fr"
XKBVARIANT="latin9"
XKBOPTIONS=""
BACKSPACE="guess"
CLAVIER
apt-get -y install console-setup keyboard-configuration
setupcon --save-only || true
apt-get clean

echo "==> Clé SSH de VForge"
install -d -m 700 -o vforge -g vforge /home/vforge/.ssh
printf '%s\n' "$SSH_PUBLIC_KEY" > /home/vforge/.ssh/authorized_keys
chown vforge:vforge /home/vforge/.ssh/authorized_keys
chmod 600 /home/vforge/.ssh/authorized_keys

echo "==> Clés d'hôte SSH régénérées au premier démarrage de chaque clone"
cat > /etc/systemd/system/vforge-cles-ssh.service <<'EOF'
[Unit]
Description=VForge - génération des clés d'hôte SSH au premier démarrage
Before=ssh.service
ConditionPathExists=!/etc/ssh/ssh_host_ed25519_key

[Service]
Type=oneshot
ExecStart=/usr/bin/ssh-keygen -A

[Install]
WantedBy=multi-user.target
EOF
systemctl enable vforge-cles-ssh.service

echo "==> Configuration du clone au premier démarrage (nom, adresse, mot de passe)"
# ForgeWright transmet la configuration par les variables guestinfo des VMware Tools :
# elle n'a pas besoin du réseau, donc elle marche aussi dans une zone isolée.
mkdir -p /var/lib/vforge
cat > /usr/local/sbin/vforge-premier-demarrage <<'EOF'
#!/bin/sh
set -u
journal=/var/log/vforge-premier-demarrage.log
lire() { vmware-rpctool "info-get guestinfo.vforge.$1" 2>/dev/null || true; }
noter() { echo "$(date -Is) $*" >> "$journal"; }
noter "premier démarrage"
nom=$(lire nom)
if [ -n "$nom" ]; then
    echo "$nom" > /etc/hostname
    hostname "$nom"
    sed -i "s/^127\.0\.1\.1.*/127.0.1.1\t$nom/" /etc/hosts
    noter "nom : $nom"
fi
ip=$(lire ip)
if [ -n "$ip" ] && [ "$ip" != "dhcp" ]; then
    carte=$(ls /sys/class/net | grep -v '^lo$' | head -n 1)
    passerelle=$(lire passerelle)
    dns=$(lire dns)
    {
        echo "auto lo"
        echo "iface lo inet loopback"
        echo ""
        echo "allow-hotplug $carte"
        echo "iface $carte inet static"
        echo "    address $ip"
        [ -n "$passerelle" ] && echo "    gateway $passerelle"
    } > /etc/network/interfaces
    if [ -n "$dns" ]; then
        echo "$dns" | tr ',' '\n' | sed 's/^/nameserver /' > /etc/resolv.conf
    fi
    noter "adresse : $ip sur $carte, passerelle $passerelle, DNS $dns"
fi
mdp=$(lire mdp)
if [ -n "$mdp" ]; then
    # Pour la console uniquement : SSH reste réservé à la clé.
    echo "vforge:$mdp" | chpasswd
    vmware-rpctool "info-set guestinfo.vforge.mdp " >/dev/null 2>&1 || true
    noter "mot de passe du compte vforge défini"
fi
touch /var/lib/vforge/premier-demarrage.fait
vmware-rpctool "info-set guestinfo.vforge.etat pret" >/dev/null 2>&1 || true
noter "terminé"
EOF
chmod 755 /usr/local/sbin/vforge-premier-demarrage
cat > /etc/systemd/system/vforge-premier-demarrage.service <<'EOF'
[Unit]
Description=VForge - configuration du clone au premier démarrage
DefaultDependencies=no
After=local-fs.target
Before=network-pre.target vforge-cles-ssh.service
Wants=network-pre.target
ConditionPathExists=!/var/lib/vforge/premier-demarrage.fait

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/vforge-premier-demarrage

[Install]
WantedBy=multi-user.target
EOF
systemctl enable vforge-premier-demarrage.service

echo "==> Script de scellement (lancé par VForge juste avant l'arrêt)"
cat > /usr/local/sbin/vforge-scellement <<'EOF'
#!/bin/sh
# Scelle le modèle : plus aucun mot de passe utilisable, identité machine vidée.
# Lancé en dernier, car il coupe l'accès par mot de passe utilisé pour la construction.
set -eu
passwd -l vforge
passwd -l root
cat > /etc/ssh/sshd_config.d/10-vforge.conf <<'CONF'
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin no
CONF
rm -f /etc/ssh/ssh_host_*
truncate -s 0 /etc/machine-id
rm -f /var/lib/dbus/machine-id
# Identifiant DHCP (DUID) : sinon tous les clones se présentent comme le même
# client auprès du serveur DHCP et se disputent la même adresse.
rm -f /var/lib/dhcpcd/duid /var/lib/dhcpcd/secret /var/lib/dhcpcd/*.lease* /etc/dhcpcd.duid /etc/dhcpcd.secret
rm -f /var/lib/dhcp/*.leases
rm -rf /var/log/installer /tmp/* /var/tmp/*
find /var/log -type f -exec truncate -s 0 {} +
rm -f /root/.bash_history /home/vforge/.bash_history
rm -f "$0"
# Blocs libérés rendus au disque virtuel extensible : le compactage du disque les récupère ensuite.
fstrim -av || true
sync
shutdown -P now
EOF
chmod 700 /usr/local/sbin/vforge-scellement

echo "==> Préparation terminée"
