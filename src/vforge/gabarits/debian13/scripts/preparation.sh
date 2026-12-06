#!/bin/sh
# Préparation du modèle Debian 13 VForge (lancé par VForge avec sudo).
# 1. mises à jour  2. accès SSH par clé  3. script de scellement final
set -eu
export DEBIAN_FRONTEND=noninteractive

echo "==> Mises à jour"
apt-get update
apt-get -y full-upgrade
apt-get -y autoremove --purge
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
sync
shutdown -P now
EOF
chmod 700 /usr/local/sbin/vforge-scellement

echo "==> Préparation terminée"
