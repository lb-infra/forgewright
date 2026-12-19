#!/bin/sh
# Proxmox VE, préparation pour ForgeWright : stockage LVM-thin des VM sur le second disque, realm « Proxmox VE »
# par défaut à la connexion, jeton d'API de ForgeWright (déposé dans /tmp/vforge-jeton, que ForgeWright range dans
# son coffre puis efface).
set -eu

echo "==> Stockage des VM : groupe LVM « vforge » et pool thin « donnees » sur le second disque"
if pvesm status | awk '{print $1}' | grep -qx vforge; then
    echo "Déjà fait : stockage vforge présent"
else
    racine=$(lsblk -no PKNAME "$(findmnt -no SOURCE /)" | head -n 1)
    disque=""
    for d in $(lsblk -dno NAME,TYPE | awk '$2 == "disk" {print $1}'); do
        [ "$d" = "$racine" ] && continue
        [ -z "$(lsblk -no NAME "/dev/$d" | tail -n +2)" ] || continue   # disque sans partition
        disque=/dev/$d; break
    done
    [ -n "$disque" ] || { echo "Aucun disque libre pour le stockage des VM"; exit 1; }
    pvcreate -q "$disque"
    vgcreate -q vforge "$disque"
    lvcreate -q -l 95%FREE -T vforge/donnees
    pvesm add lvmthin vforge --vgname vforge --thinpool donnees --content images,rootdir
    echo "==> Stockage vforge créé sur $disque"
fi

echo "==> Realm « Proxmox VE authentication server » proposé par défaut à la connexion"
pveum realm modify pve --default 1

echo "==> Jeton d'API admin@pve!vforge (remplacé à chaque passage)"
pveum user token remove admin@pve vforge >/dev/null 2>&1 || true
valeur=$(pveum user token add admin@pve vforge --privsep 0 --comment "VForge" --output-format json \
         | sed -n 's/.*"value"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p')
[ -n "$valeur" ] || { echo "Création du jeton impossible"; exit 1; }
umask 077
echo "admin@pve!vforge=$valeur" > /tmp/vforge-jeton
chown vforge /tmp/vforge-jeton
echo "==> Jeton créé (transmis à VForge, jamais affiché)"
