"""Tests de santé d'une VM Linux par SSH.

Sert d'abord à vérifier un modèle : on en fait un clone lié jetable, on le
démarre, et on contrôle que le scellement a bien fonctionné (connexion par clé
seulement, mots de passe verrouillés, identité propre au clone).
"""

from __future__ import annotations

import io
import shutil
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from logging import Logger

import paramiko

from forgewright.coffre import Coffre, generer_mot_de_passe
from forgewright.config import Parametres
from forgewright.modeles import SECRET_CLE_SSH, Modele
from forgewright.vmware import VMware
from forgewright import horloge

UTILISATEUR = "forgewright"


@dataclass
class Resultat:
    nom: str
    reussi: bool
    detail: str


def methodes_acceptees(ip: str, utilisateur: str = UTILISATEUR, port: int = 22) -> list[str]:
    """Demande au serveur SSH quelles méthodes d'authentification il accepte."""
    transport = paramiko.Transport((ip, port))
    try:
        transport.start_client(timeout=15)
        try:
            transport.auth_none(utilisateur)
            return ["none"]
        except paramiko.BadAuthenticationType as exc:
            return list(exc.allowed_types)
    finally:
        transport.close()


def connecter(ip: str, cle_privee: str, delai: int = 180, utilisateur: str = UTILISATEUR) -> paramiko.SSHClient:
    """Connexion par clé. La clé d'hôte, toute neuve, est affichée pour traçabilité."""
    cle = paramiko.Ed25519Key.from_private_key(io.StringIO(cle_privee))
    limite = horloge.secondes() + delai
    while True:
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            client.connect(ip, username=utilisateur, pkey=cle, timeout=15, banner_timeout=15,
                           auth_timeout=15, channel_timeout=15, look_for_keys=False, allow_agent=False)
            return client
        except (paramiko.SSHException, OSError, EOFError):
            client.close()
            if horloge.secondes() > limite:
                raise TimeoutError(f"SSH sans réponse sur {ip} après {delai} s") from None
            time.sleep(5)


def executer(client: paramiko.SSHClient, commande: str, delai: int = 120) -> tuple[int, str]:
    """Exécute une commande ; une commande qui ne rend pas la main est abandonnée après delai."""
    _, sortie, erreur = client.exec_command(commande, timeout=delai)
    canal = sortie.channel
    if not canal.status_event.wait(delai):
        canal.close()
        return -1, f"pas de réponse après {delai} s"
    code = canal.recv_exit_status()
    return code, (sortie.read() + erreur.read()).decode("utf-8", errors="replace").strip()


# Les réponses de PowerShell restent en ASCII : l'encodage de la console Windows
# peut varier d'une machine à l'autre.
def attendre_premier_demarrage(client: paramiko.SSHClient, ip: str, cle_privee: str, utilisateur: str,
                               afficher=print, delai: int = 900) -> paramiko.SSHClient:
    """Attend la fin du script de premier démarrage, qui peut redémarrer la VM (renommage)."""
    limite = horloge.secondes() + delai
    while horloge.secondes() < limite:
        try:
            _, sortie = executer(client, "Test-Path C:\\ForgeWright\\premier-demarrage.fait", delai=30)
            if sortie == "True":
                return client
        except (paramiko.SSHException, OSError, EOFError):
            afficher("  redémarrage du clone (nom de machine), reconnexion...")
            client.close()
            time.sleep(15)
            client = connecter(ip, cle_privee, delai=max(60, int(limite - horloge.secondes())), utilisateur=utilisateur)
            continue
        time.sleep(10)
    return client


def controles_windows(client: paramiko.SSHClient, ip: str, utilisateur: str, debut_utc: datetime) -> list[Resultat]:
    resultats = []
    methodes = methodes_acceptees(ip, utilisateur)
    resultats.append(Resultat("Connexion par clé uniquement", methodes == ["publickey"],
                              f"méthodes acceptées : {', '.join(methodes)}"))

    # SSH répond parfois avant que Windows ait fini sa personnalisation : on
    # attend que l'image passe à l'état « terminé » (5 minutes au plus).
    limite = horloge.secondes() + 300
    while True:
        _, etat = executer(client, "(Get-ItemProperty HKLM:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Setup\\State).ImageState")
        if etat == "IMAGE_STATE_COMPLETE" or horloge.secondes() > limite:
            break
        time.sleep(10)
    resultats.append(Resultat("Sysprep effectué (SID neuf)", etat == "IMAGE_STATE_COMPLETE", etat))

    _, sid = executer(client, "(Get-LocalUser | Where-Object { $_.SID -like 'S-1-5-21-*-500' }).SID.Value")
    resultats.append(Resultat("SID de la machine", sid.startswith("S-1-5-21-"), sid))

    # Lecture dans le registre et non par le lecteur WSMan:, qui demande
    # interactivement de démarrer WinRM quand le service est arrêté (Windows 11).
    _, sortie = executer(client, (
        "$regle = Get-NetFirewallRule -Name ForgeWright-WinRM-Construction -ErrorAction SilentlyContinue; "
        "$cle = Get-ItemProperty HKLM:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\WSMAN\\Service -ErrorAction SilentlyContinue; "
        "$basic = [int]$cle.auth_basic; $clair = [int]$cle.allow_unencrypted; "
        "if (-not $regle -and $basic -eq 0 -and $clair -eq 0) { 'ferme' } else { \"regle=$([bool]$regle) basic=$basic clair=$clair\" }"))
    resultats.append(Resultat("WinRM de construction refermé", sortie == "ferme", sortie))

    _, sortie = executer(client, (
        "if ((Test-Path C:\\ForgeWright\\scellement.ps1) -or (Test-Path C:\\Windows\\System32\\Sysprep\\forgewright-unattend.xml)) "
        "{ 'present' } else { 'absent' }"))
    resultats.append(Resultat("Scellement et réponses sysprep supprimés", sortie == "absent", sortie))

    _, sortie = executer(client, "if (Test-Path C:\\ForgeWright\\premier-demarrage.fait) { 'execute' } else { 'non execute' }")
    resultats.append(Resultat("Premier démarrage exécuté", sortie == "execute", sortie))

    _, sortie = executer(client, "(Get-Service VMTools).Status")
    resultats.append(Resultat("Outils VMware actifs", sortie == "Running", sortie))

    # Date d'écriture et non de création : NTFS redonne à un fichier recréé sous le même nom, dans les 15 s
    # qui suivent la suppression de l'ancien, la date de création de celui-ci (« tunneling »). Le clone supprime
    # puis régénère ses clés aussitôt : leur date de création reste celle du scellement du modèle.
    _, cree = executer(client, "(Get-Item C:\\ProgramData\\ssh\\ssh_host_ed25519_key).LastWriteTimeUtc.ToString('o')")
    neuve = False
    try:
        neuve = datetime.fromisoformat(cree.replace("Z", "+00:00")) >= debut_utc
    except ValueError:
        pass
    resultats.append(Resultat("Clés d'hôte SSH propres au clone", neuve, f"écrites le {cree}"))

    _, sortie = executer(client, "\"$env:COMPUTERNAME|$(Get-Content C:\\ForgeWright\\nom-modele.txt -ErrorAction SilentlyContinue)\"")
    nom, _, nom_modele = sortie.partition("|")
    resultats.append(Resultat("Nom de machine propre au clone", bool(nom) and nom != nom_modele,
                              f"{nom} (modèle : {nom_modele or 'inconnu'})"))
    return resultats


def controles(client: paramiko.SSHClient, ip: str) -> list[Resultat]:
    resultats = []
    methodes = methodes_acceptees(ip)
    resultats.append(Resultat("Connexion par clé uniquement", methodes == ["publickey"],
                              f"méthodes acceptées : {', '.join(methodes)}"))

    code, etat = executer(client, "sudo -n passwd -S forgewright; sudo -n passwd -S root")
    verrouilles = code == 0 and all(l.split()[1] == "L" for l in etat.splitlines() if l.strip())
    resultats.append(Resultat("Mots de passe verrouillés", verrouilles, etat.replace("\n", " | ")))

    code, machine_id = executer(client, "cat /etc/machine-id")
    resultats.append(Resultat("Identifiant machine régénéré", code == 0 and len(machine_id) == 32, machine_id))

    code, empreinte = executer(client, "ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub")
    resultats.append(Resultat("Clés d'hôte SSH propres au clone", code == 0, empreinte))

    code, sortie = executer(client, (
        "f=$(ls /var/lib/dhcpcd/duid /etc/dhcpcd.duid 2>/dev/null | head -1); "
        "if [ -z \"$f\" ]; then echo 'pas de DUID'; "
        "elif [ -n \"$(find \"$f\" -newermt \"$(uptime -s)\")\" ]; then echo 'créé à ce démarrage'; "
        "else echo 'hérité du modèle'; fi"))
    resultats.append(Resultat("Identifiant DHCP propre au clone", sortie != "hérité du modèle", sortie))

    code, sortie = executer(client, "sudo -n true && echo ok")
    resultats.append(Resultat("sudo pour l'automatisation", sortie == "ok", sortie))

    code, sortie = executer(client, "systemctl is-active open-vm-tools")
    resultats.append(Resultat("Outils VMware actifs", sortie == "active", sortie))

    code, sortie = executer(client, "test -e /usr/local/sbin/forgewright-scellement && echo present || echo absent")
    resultats.append(Resultat("Script de scellement supprimé", sortie == "absent", sortie))
    return resultats


def tester_modele(params: Parametres, journal: Logger, modele: Modele, maitre: str,
                  garder: bool = False, afficher=print) -> list[Resultat]:
    from forgewright import paquets  # modèle compressé : décompressé d'abord, comme pour un déploiement

    try:
        version = paquets.version_prete(params, journal, modele, afficher=afficher)
    except paquets.ErreurPaquet as exc:
        raise RuntimeError(str(exc)) from None
    if version is None:
        raise RuntimeError(f"Aucune version construite du modèle {modele.nom}.")
    from forgewright.modeles import identifiants_a_jour, message_ancien_modele
    if not identifiants_a_jour(version):
        raise RuntimeError(message_ancien_modele(modele.nom))
    paquets.noter_utilisation(version)
    modele_vmx = version / f"{modele.nom}.vmx"
    if modele.systeme == "opnsense":
        return tester_opnsense(params, journal, modele, modele_vmx, garder, afficher)
    cle_privee = Coffre(params.coffre).lire(maitre, SECRET_CLE_SSH)

    vmware = VMware()
    debut_utc = datetime.now(timezone.utc) - timedelta(minutes=2)
    nom = f"essai-{modele.nom}-{datetime.now():%Y%m%d-%H%M%S}"
    clone_vmx = params.labs / "_essais" / nom / f"{nom}.vmx"
    journal.info("Test du modèle %s (version %s) avec le clone %s", modele.nom, version.name, nom)

    afficher(f"Modèle : {modele.nom} version {version.name}")
    afficher("Instantané de base du modèle...")
    vmware.assurer_instantane_base(modele_vmx)
    debut = horloge.secondes()
    afficher(f"Clone lié : {nom}")
    vmware.cloner(modele_vmx, clone_vmx, nom)
    afficher(f"  créé en {horloge.secondes() - debut:.1f} s")
    if modele.systeme == "windows":
        # Mot de passe administrateur propre à ce clone, transmis par guestinfo et
        # appliqué par le script de premier démarrage (utile pour ouvrir la console).
        mot_de_passe = generer_mot_de_passe()
        vmware.definir_guestinfo(clone_vmx, {"forgewright.mdp": mot_de_passe})
        if garder:
            afficher(f"  mot de passe de {modele.utilisateur} sur ce clone : {mot_de_passe}")
    try:
        afficher("Démarrage...")
        vmware.demarrer(clone_vmx)
        ip = vmware.adresse_ip(clone_vmx, afficher=afficher)
        afficher(f"  adresse IP : {ip} ({horloge.secondes() - debut:.0f} s depuis le clonage)")
        afficher("Connexion SSH par la clé du coffre...")
        windows = modele.systeme == "windows"
        if windows:
            afficher("  Windows termine sa personnalisation (sysprep), cela peut prendre quelques minutes")
        client = connecter(ip, cle_privee, delai=900 if windows else 180, utilisateur=modele.utilisateur)
        if windows:
            client = attendre_premier_demarrage(client, ip, cle_privee, modele.utilisateur, afficher)
        try:
            resultats = controles_windows(client, ip, modele.utilisateur, debut_utc) if windows else controles(client, ip)
        finally:
            client.close()
    finally:
        if garder:
            afficher(f"Clone conservé : {clone_vmx}")
            afficher("  pour le voir : VMware Workstation > File > Open, puis ce fichier .vmx")
        else:
            afficher("Suppression du clone d'essai...")
            vmware.supprimer(clone_vmx, racine_autorisee=params.labs)
    reussis = sum(r.reussi for r in resultats)
    journal.info("Test du modèle %s : %d/%d contrôles réussis", modele.nom, reussis, len(resultats))
    return resultats


def tester_opnsense(params: Parametres, journal: Logger, modele, modele_vmx: Path, garder: bool,
                    afficher=print) -> list[Resultat]:
    """Pare-feu : pas de SSH ; le clone doit démarrer, faire tourner ses VMware Tools et
    exécuter son script de premier démarrage (qui signale « pret » par guestinfo)."""
    vmware = VMware()
    nom = f"essai-{modele.nom}-{datetime.now():%Y%m%d-%H%M%S}"
    clone_vmx = params.labs / "_essais" / nom / f"{nom}.vmx"
    journal.info("Test du modèle %s avec le clone %s", modele.nom, nom)
    vmware.assurer_instantane_base(modele_vmx)
    vmware.cloner(modele_vmx, clone_vmx, nom)
    afficher(f"Clone lié : {nom}")
    resultats: list[Resultat] = []
    try:
        vmware.demarrer(clone_vmx)
        afficher("Démarrage du pare-feu...")
        debut = horloge.secondes()
        etat = ""
        while horloge.secondes() - debut < 600 and etat != "pret":
            time.sleep(10)
            etat = vmware.lire_variable_invite(clone_vmx, "forgewright.etat")
        resultats.append(Resultat("Premier démarrage ForgeWright", etat == "pret",
                                  f"signalé en {horloge.secondes() - debut:.0f} s" if etat == "pret" else "aucun signal en 10 min"))
        # Les VMware Tools publient l'adresse peu après le signal du script : on lui laisse 2 min.
        adresse, limite = "", horloge.secondes() + 120
        while not adresse and horloge.secondes() < limite:
            adresse = vmware.lire_variable_invite(clone_vmx, "ip")
            if not adresse:
                time.sleep(5)
        resultats.append(Resultat("VMware Tools actifs", bool(adresse), adresse or "aucune adresse publiée"))
        for r in resultats:
            afficher(f"  [{'ok' if r.reussi else 'ÉCHEC'}] {r.nom} : {r.detail}")
    finally:
        if garder:
            afficher(f"Clone conservé : {clone_vmx}")
        else:
            afficher("Suppression du clone d'essai...")
            vmware.supprimer(clone_vmx, racine_autorisee=params.labs)
    journal.info("Test du modèle %s : %d/%d contrôles réussis", modele.nom, sum(r.reussi for r in resultats), len(resultats))
    return resultats


def nettoyer_essais(params: Parametres, journal: Logger, afficher=print, vmware: VMware | None = None) -> int:
    """Éteint et supprime tous les clones d'essai (labs/_essais), même laissés par un test interrompu."""
    dossier = params.labs / "_essais"
    if not dossier.exists():
        return 0
    vmware = vmware or VMware()
    supprimes = 0
    for vmx in sorted(p for p in dossier.rglob("*") if p.is_file() and p.suffix.lower() == ".vmx"):
        afficher(f"  {vmx.parent.name}")
        vmware.supprimer(vmx, racine_autorisee=params.labs)
        journal.info("Clone d'essai supprimé : %s", vmx.parent.name)
        supprimes += 1
    for reste in sorted(dossier.iterdir()):
        if reste.is_dir():
            shutil.rmtree(reste)
    if not any(dossier.iterdir()):
        dossier.rmdir()  # plus aucun clone : le dossier _essais lui-même disparaît
    return supprimes
