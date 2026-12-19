#!/bin/sh
# Rôle jonction-linux (Debian 13) : jonction au domaine Active Directory avec realmd et SSSD.
# - les comptes du domaine ouvrent une session sous leur identifiant court (camille.durand) ;
# - le dossier personnel est créé à la première connexion ;
# - la jonction est vérifiée en résolvant le compte administrateur du domaine.
# Paramètres lus dans /tmp/role-jonction-linux.env (copié par ForgeWright, supprimé aussitôt) :
#   DOMAINE=essai.internal   MDP=<mot de passe de l'administrateur du domaine>
set -eu
. /tmp/role-jonction-linux.env
rm -f /tmp/role-jonction-linux.env
export DEBIAN_FRONTEND=noninteractive

echo "==> Paquets : realmd, SSSD, adcli"
apt-get update -q
apt-get install -y -q realmd sssd sssd-tools adcli libnss-sss libpam-sss samba-common-bin \
    oddjob oddjob-mkhomedir krb5-user >/dev/null

if realm list --name-only | grep -qx "${DOMAINE}"; then
    echo "==> Déjà membre du domaine ${DOMAINE}"
else
    echo "==> Jonction au domaine ${DOMAINE}"
    # Mot de passe sur l'entrée standard : jamais dans la liste des processus.
    # --install=/ : paquets déjà installés ci-dessus ; sans cette option, realmd interroge PackageKit
    # (absent de Debian serveur) et les croit manquants.
    printf '%s' "${MDP}" | realm join --install=/ --user=Administrateur "${DOMAINE}"
fi

# Identifiants courts et dossier personnel /home/<identifiant>.
sed -i 's/^use_fully_qualified_names = .*/use_fully_qualified_names = False/;
        s|^fallback_homedir = .*|fallback_homedir = /home/%u|' /etc/sssd/sssd.conf
systemctl restart sssd
pam-auth-update --enable mkhomedir

for ESSAI in 1 2 3 4 5 6; do
    if id "administrateur@${DOMAINE}" >/dev/null 2>&1 || id administrateur >/dev/null 2>&1; then
        echo "==> Comptes du domaine reconnus (SSSD)"
        exit 0
    fi
    sleep 5
done
echo "ERREUR : jonction faite mais les comptes du domaine ne sont pas reconnus (voir journalctl -u sssd)"
exit 1
