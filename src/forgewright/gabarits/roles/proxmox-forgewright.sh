#!/bin/sh
# Proxmox VE, préparation pour ForgeWright : stockage LVM-thin des VM sur le second disque, realm « Proxmox VE »
# par défaut à la connexion, jeton d'API de ForgeWright (déposé dans /tmp/forgewright-jeton, que ForgeWright range dans
# son coffre puis efface).
set -eu

echo "==> Stockage des VM : groupe LVM « forgewright » et pool thin « donnees » sur le second disque"
if pvesm status | awk '{print $1}' | grep -qx forgewright; then
    echo "Déjà fait : stockage forgewright présent"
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
    vgcreate -q forgewright "$disque"
    lvcreate -q -l 95%FREE -T forgewright/donnees
    pvesm add lvmthin forgewright --vgname forgewright --thinpool donnees --content images,rootdir
    echo "==> Stockage forgewright créé sur $disque"
fi

echo "==> Realm « Proxmox VE authentication server » proposé par défaut à la connexion"
pveum realm modify pve --default 1

echo "==> Jeton d'API admin@pve!forgewright (remplacé à chaque passage)"
pveum user token remove admin@pve forgewright >/dev/null 2>&1 || true
valeur=$(pveum user token add admin@pve forgewright --privsep 0 --comment "ForgeWright" --output-format json \
         | sed -n 's/.*"value"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p')
[ -n "$valeur" ] || { echo "Création du jeton impossible"; exit 1; }
umask 077
echo "admin@pve!forgewright=$valeur" > /tmp/forgewright-jeton
chown forgewright /tmp/forgewright-jeton
echo "==> Jeton créé (transmis à ForgeWright, jamais affiché)"
