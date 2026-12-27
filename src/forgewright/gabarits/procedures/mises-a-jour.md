# Procédure de diagnostic - Un serveur ne se met plus à jour

Méthode, pas réponse : une mise à jour a besoin de quatre choses, dans cet ordre. On cherche la première qui manque.

## Notions

| Notion | Définition |
| --- | --- |
| Adresse et passerelle | L'adresse situe la machine ; la passerelle est la porte de sortie vers les autres réseaux. |
| DNS | Traduit un nom (deb.debian.org) en adresse. Sans lui, Internet marche, mais seulement par adresse. |
| Dépôt | Serveur de paquets, décrit dans `/etc/apt/sources.list`. |

## Schéma

```
 %linux% (%ip_linux%) --> passerelle %passerelle_linux% --> Internet --> DNS --> deb.debian.org
        (1)                      (2)                    (3)      (4)        (5)
```

## Méthode

Tout se fait sur %linux% (bouton Écran), avec le compte `forgewright`. Le copier-coller ne marche pas dans cet écran : tape les commandes.

### 1. Lire l'erreur exacte

**Console %linux%, forgewright@%linux%:~$ - ⌨️ LIGNE PAR LIGNE**
```bash
sudo apt update
```
Lis le message : nom introuvable, délai dépassé et serveur inconnu n'ont pas la même cause.

### 2. Adresse et passerelle

**Console %linux%, forgewright@%linux%:~$ - ⌨️ LIGNE PAR LIGNE**
```bash
ip -br address
ip route
ping -c 2 %passerelle_linux%
cat /etc/network/interfaces
```
La ligne `default via` doit donner la passerelle de la fiche. `ip route` montre l'état présent, le fichier montre ce qui sera appliqué au prochain démarrage.

### 3. Internet par adresse

**Console %linux%, forgewright@%linux%:~$ - ⌨️ LIGNE PAR LIGNE**
```bash
ping -c 2 1.1.1.1
```
Si ça répond, le chemin est bon : le problème est dans les noms ou dans apt.

### 4. Le DNS

**Console %linux%, forgewright@%linux%:~$ - ⌨️ LIGNE PAR LIGNE**
```bash
cat /etc/resolv.conf
getent hosts deb.debian.org || echo "nom introuvable"
```

### 5. Les dépôts

**Console %linux%, forgewright@%linux%:~$ - ⌨️ LIGNE PAR LIGNE**
```bash
grep -rv '^#' /etc/apt/sources.list /etc/apt/sources.list.d/
```
Compare avec les dépôts officiels d'une Debian 13.

## Corriger

- Corriger le fichier avec `sudo nano`, puis appliquer. Pour la passerelle : `sudo ip route replace default via <passerelle>`.
- Corriger seulement l'état présent ne suffit pas : le fichier doit être juste, sinon la panne revient au redémarrage.
- Refaire `sudo apt update` : aucune ligne ne doit commencer par Err, E ou W.

## Pour l'oral

- **Ordre des tests :** adresse, passerelle, Internet par adresse, nom, dépôt. Chaque test élimine une cause.
- **DNS ou routage ?** Si l'adresse 1.1.1.1 répond et pas les noms, c'est le DNS.
- **Risque :** failles connues non corrigées, première porte d'entrée des rançongiciels.
