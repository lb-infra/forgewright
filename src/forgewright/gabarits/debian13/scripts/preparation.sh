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

if [ "${FORGEWRIGHT_HYPERVISEUR:-vmware}" = "virtualbox" ]; then
    echo "==> Guest Additions de VirtualBox (configuration des clones, commandes ForgeWright)"
    # Pas de paquet Debian : on compile les modules depuis le CD livré avec VirtualBox.
    apt-get -y install build-essential dkms bzip2 linux-headers-amd64 "linux-headers-$(uname -r)" || \
        apt-get -y install build-essential dkms bzip2 linux-headers-amd64
    mkdir -p /mnt/additions
    for lecteur in /dev/sr0 /dev/sr1 /dev/sr2; do
        if mount -o ro "$lecteur" /mnt/additions 2>/dev/null; then
            [ -f /mnt/additions/VBoxLinuxAdditions.run ] && break
            umount /mnt/additions
        fi
    done
    [ -f /mnt/additions/VBoxLinuxAdditions.run ] || { echo "CD des Guest Additions introuvable"; exit 1; }
    # Code de sortie 2 : composants graphiques absents, normal sur un serveur sans interface.
    sh /mnt/additions/VBoxLinuxAdditions.run --nox11 || [ $? -eq 2 ]
    umount /mnt/additions
    # Modules aussi pour un noyau installé par la mise à jour mais pas encore démarré.
    /sbin/rcvboxadd quicksetup all || true
    apt-get clean
    VBoxControl --nologo --version
fi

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

echo "==> Clé SSH de ForgeWright"
install -d -m 700 -o forgewright -g forgewright /home/forgewright/.ssh
printf '%s\n' "$SSH_PUBLIC_KEY" > /home/forgewright/.ssh/authorized_keys
chown forgewright:forgewright /home/forgewright/.ssh/authorized_keys
chmod 600 /home/forgewright/.ssh/authorized_keys

echo "==> Clés d'hôte SSH régénérées au premier démarrage de chaque clone"
cat > /etc/systemd/system/forgewright-cles-ssh.service <<'EOF'
[Unit]
Description=ForgeWright - génération des clés d'hôte SSH au premier démarrage
Before=ssh.service
ConditionPathExists=!/etc/ssh/ssh_host_ed25519_key

[Service]
Type=oneshot
ExecStart=/usr/bin/ssh-keygen -A

[Install]
WantedBy=multi-user.target
EOF
systemctl enable forgewright-cles-ssh.service

echo "==> Configuration du clone au premier démarrage (nom, adresse, mot de passe)"
# ForgeWright transmet la configuration par les variables guestinfo des VMware Tools, ou sous VirtualBox par les
# propriétés invitées /ForgeWright/* des Guest Additions : elle n'a pas besoin du réseau, donc elle marche aussi dans
# une zone isolée.
mkdir -p /var/lib/forgewright
cat > /usr/local/sbin/forgewright-premier-demarrage <<'EOF'
#!/bin/sh
set -u
journal=/var/log/forgewright-premier-demarrage.log
if [ "$(systemd-detect-virt 2>/dev/null)" = "oracle" ]; then
    modprobe vboxguest 2>/dev/null || true  # le service tourne tôt, avant le chargement automatique des modules
    lire() { VBoxControl --nologo guestproperty get "/ForgeWright/$1" 2>/dev/null | sed -n 's/^Value: //p'; }
    ecrire() { if [ -n "$2" ]; then VBoxControl --nologo guestproperty set "/ForgeWright/$1" "$2"; \
               else VBoxControl --nologo guestproperty delete "/ForgeWright/$1"; fi >/dev/null 2>&1 || true; }
else
    lire() { vmware-rpctool "info-get guestinfo.forgewright.$1" 2>/dev/null || true; }
    ecrire() { vmware-rpctool "info-set guestinfo.forgewright.$1 $2" >/dev/null 2>&1 || true; }
fi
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
    echo "forgewright:$mdp" | chpasswd
    ecrire mdp ""
    noter "mot de passe du compte forgewright défini"
fi
touch /var/lib/forgewright/premier-demarrage.fait
ecrire etat pret
noter "terminé"
EOF
chmod 755 /usr/local/sbin/forgewright-premier-demarrage
cat > /etc/systemd/system/forgewright-premier-demarrage.service <<'EOF'
[Unit]
Description=ForgeWright - configuration du clone au premier démarrage
DefaultDependencies=no
After=local-fs.target
Before=network-pre.target forgewright-cles-ssh.service
Wants=network-pre.target
ConditionPathExists=!/var/lib/forgewright/premier-demarrage.fait

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/forgewright-premier-demarrage

[Install]
WantedBy=multi-user.target
EOF
systemctl enable forgewright-premier-demarrage.service

echo "==> Script de scellement (lancé par ForgeWright juste avant l'arrêt)"
cat > /usr/local/sbin/forgewright-scellement <<'EOF'
#!/bin/sh
# Scelle le modèle : plus aucun mot de passe utilisable, identité machine vidée.
# Lancé en dernier, car il coupe l'accès par mot de passe utilisé pour la construction.
set -eu
passwd -l forgewright
passwd -l root
cat > /etc/ssh/sshd_config.d/10-forgewright.conf <<'CONF'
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
rm -f /root/.bash_history /home/forgewright/.bash_history
rm -f "$0"
# Blocs libérés rendus au disque virtuel extensible : le compactage du disque les récupère ensuite.
fstrim -av || true
sync
shutdown -P now
EOF
chmod 700 /usr/local/sbin/forgewright-scellement

echo "==> Préparation terminée"
