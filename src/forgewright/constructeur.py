"""Constructeur de modèles ForgeWright, sans Packer.

Packer et son module VMware ne sont pas signés numériquement : sous Windows,
Smart App Control peut les bloquer du jour au lendemain. Ce constructeur
n'utilise que des outils signés : Python, et les outils fournis par VMware
(vmrun, vmware-vdiskmanager).

Déroulé d'une construction :
1. création du disque (vmware-vdiskmanager) et du fichier .vmx ;
2. démarrage sans interface, avec une console VNC locale et temporaire ;
3. Debian : la commande d'installation est tapée au clavier virtuel, la
   préconfiguration est servie par un petit serveur web local ;
   Windows : les réponses automatiques sont sur un CD joint à la VM ;
4. préparation par SSH (Debian : mot de passe de construction ; Windows : clé
   SSH de ForgeWright, installée dès la fin de l'installation) ;
5. scellement, arrêt, retrait des CD et de la console VNC, compactage du disque.
"""

from __future__ import annotations

import base64
import logging
import functools
import http.server
import os
import secrets
import shlex
import string
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import paramiko

from forgewright.processus import SANS_FENETRE
from forgewright.gabarits import rendre
from forgewright.iso import creer_iso
from forgewright.vmware import VMware
from forgewright.vnc import ClientVNC
from forgewright import horloge

DOSSIER_GABARITS = Path(__file__).parent / "gabarits"
PORTS_HTTP = range(8100, 8151)


class ErreurConstruction(Exception):
    """Échec d'une étape de construction."""


@dataclass
class Materiel:
    nom: str
    systeme_invite: str
    processeurs: int
    memoire: int
    disque_mo: int
    carte_reseau: str


# --- Outils VMware ------------------------------------------------------------

def outil_vmware(nom: str, vmware: VMware) -> Path:
    chemin = Path(vmware.vmrun).parent / (f"{nom}.exe" if os.name == "nt" else nom)
    if not chemin.exists():
        raise ErreurConstruction(f"Outil VMware introuvable : {chemin}")
    return chemin


def creer_disque(vmware: VMware, chemin: Path, taille_mo: int) -> None:
    outil = outil_vmware("vmware-vdiskmanager", vmware)
    resultat = subprocess.run([str(outil), "-c", "-s", f"{taille_mo}MB", "-a", "lsilogic", "-t", "0", str(chemin)],
                              capture_output=True, text=True, timeout=120, **SANS_FENETRE)
    if resultat.returncode != 0:
        raise ErreurConstruction(f"Création du disque impossible : {resultat.stdout} {resultat.stderr}".strip())


def compacter_disque(vmware: VMware, chemin: Path) -> None:
    outil = outil_vmware("vmware-vdiskmanager", vmware)
    subprocess.run([str(outil), "-k", str(chemin)], capture_output=True, text=True, timeout=1800, **SANS_FENETRE)


def ip_hote_nat() -> str:
    """Adresse de l'ordinateur sur le réseau NAT de VMware (VMnet8), vue par les VM."""
    if os.name == "nt":
        resultat = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             "(Get-NetIPAddress -InterfaceAlias 'VMware Network Adapter VMnet8' -AddressFamily IPv4).IPAddress"],
            capture_output=True, text=True, timeout=30, **SANS_FENETRE)
    else:
        resultat = subprocess.run(["sh", "-c", "ip -4 -o addr show vmnet8 | awk '{print $4}' | cut -d/ -f1"],
                                  capture_output=True, text=True, timeout=30, **SANS_FENETRE)
    adresse = resultat.stdout.strip().splitlines()[0] if resultat.stdout.strip() else ""
    if not adresse:
        raise ErreurConstruction("Réseau NAT de VMware (VMnet8) introuvable : vérifier l'installation de VMware.")
    return adresse


# --- Fichier .vmx -------------------------------------------------------------

def texte_vmx(materiel: Materiel, cdroms: list[Path], port_vnc: int, mot_de_passe_vnc: str) -> str:
    lignes = {
        ".encoding": "UTF-8",
        "config.version": "8",
        "virtualHW.version": "19",
        "displayName": materiel.nom,
        "guestOS": materiel.systeme_invite,
        "firmware": "efi",
        "numvcpus": str(materiel.processeurs),
        "memsize": str(materiel.memoire),
        "nvme0.present": "TRUE",
        "nvme0:0.present": "TRUE",
        "nvme0:0.fileName": "disk.vmdk",
        "sata0.present": "TRUE",
        "ethernet0.present": "TRUE",
        "ethernet0.connectionType": "nat",
        "ethernet0.virtualDev": materiel.carte_reseau,
        "ethernet0.addressType": "generated",
        "pciBridge0.present": "TRUE",
        "pciBridge4.present": "TRUE",
        "pciBridge4.virtualDev": "pcieRootPort",
        "pciBridge4.functions": "8",
        "pciBridge5.present": "TRUE",
        "pciBridge5.virtualDev": "pcieRootPort",
        "pciBridge5.functions": "8",
        "pciBridge6.present": "TRUE",
        "pciBridge6.virtualDev": "pcieRootPort",
        "pciBridge6.functions": "8",
        "pciBridge7.present": "TRUE",
        "pciBridge7.virtualDev": "pcieRootPort",
        "pciBridge7.functions": "8",
        "vmci0.present": "TRUE",
        "hpet0.present": "TRUE",
        "usb.present": "FALSE",
        "sound.present": "FALSE",
        "floppy0.present": "FALSE",
        "tools.syncTime": "TRUE",
        "RemoteDisplay.vnc.enabled": "TRUE",
        "RemoteDisplay.vnc.ip": "127.0.0.1",
        "RemoteDisplay.vnc.port": str(port_vnc),
        "RemoteDisplay.vnc.password": mot_de_passe_vnc,
    }
    for numero, iso in enumerate(cdroms):
        lignes[f"sata0:{numero}.present"] = "TRUE"
        lignes[f"sata0:{numero}.deviceType"] = "cdrom-image"
        lignes[f"sata0:{numero}.fileName"] = str(iso)
    return "".join(f'{cle} = "{valeur}"\n' for cle, valeur in lignes.items())


def nettoyer_vmx(vmx: Path) -> None:
    """Après construction : plus de CD, plus de console VNC."""
    gardees = []
    for ligne in vmx.read_text(encoding="utf-8").splitlines():
        cle = ligne.split("=", 1)[0].strip().lower()
        if cle.startswith("remotedisplay.vnc") or cle.startswith("sata0:"):
            continue
        gardees.append(ligne)
    vmx.write_text("\n".join(gardees) + "\n", encoding="utf-8")


def port_libre(debut: int = 5950, fin: int = 6000) -> int:
    import socket

    for port in range(debut, fin):
        with socket.socket() as prise:
            if prise.connect_ex(("127.0.0.1", port)) != 0:
                return port
    raise ErreurConstruction("Aucun port libre pour la console VNC temporaire.")


# --- Serveur web temporaire (préconfiguration Debian) ---------------------------

class _Gestionnaire(http.server.BaseHTTPRequestHandler):
    def __init__(self, *args, fichiers: dict[str, bytes], **kwargs):
        self.fichiers = fichiers
        super().__init__(*args, **kwargs)

    def do_GET(self):  # noqa: N802 (nom imposé par http.server)
        contenu = self.fichiers.get(self.path)
        if contenu is None:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(contenu)))
        self.end_headers()
        self.wfile.write(contenu)

    def do_PUT(self):  # noqa: N802 - journal renvoyé par la VM (curl -T)
        longueur = int(self.headers.get("Content-Length") or 0)
        self.fichiers[self.path] = self.rfile.read(longueur)
        self.send_response(204)
        self.end_headers()

    def log_message(self, *args):
        pass


def demarrer_serveur(ip: str, fichiers: dict[str, bytes]) -> http.server.ThreadingHTTPServer:
    gestionnaire = functools.partial(_Gestionnaire, fichiers=fichiers)
    for port in PORTS_HTTP:
        try:
            serveur = http.server.ThreadingHTTPServer((ip, port), gestionnaire)
        except OSError:
            continue
        threading.Thread(target=serveur.serve_forever, daemon=True).start()
        return serveur
    raise ErreurConstruction("Aucun port libre entre 8100 et 8150 pour le serveur de préconfiguration.")


# --- SSH ----------------------------------------------------------------------

DELAI_REFUS_SSH = 300  # durée pendant laquelle un refus d'identifiants est considéré comme temporaire


def connecter(ip: str, utilisateur: str, delai: int, cle_privee: str | None = None,
              mot_de_passe: str | None = None, afficher=lambda _: None, port: int = 22) -> paramiko.SSHClient:
    import io

    cle = paramiko.Ed25519Key.from_private_key(io.StringIO(cle_privee)) if cle_privee else None
    # Les tentatives ratées sont normales pendant l'installation (et sous VirtualBox, la redirection de port
    # accepte puis coupe la connexion) : paramiko les journaliserait avec leur trace complète à chaque essai.
    logging.getLogger("paramiko").setLevel(logging.CRITICAL)
    debut = horloge.secondes()
    limite = debut + delai
    prochain = debut + 60
    refus_depuis = None
    while True:
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            client.connect(ip, port=port, username=utilisateur, pkey=cle, password=mot_de_passe, timeout=15,
                           banner_timeout=15, auth_timeout=15, channel_timeout=15,
                           look_for_keys=False, allow_agent=False)
            return client
        except paramiko.AuthenticationException:
            # Refus temporaire possible : au premier démarrage de Windows, le serveur SSH
            # démarre quelques instants avant que la clé de ForgeWright soit en place.
            client.close()
            refus_depuis = refus_depuis or horloge.secondes()
            if horloge.secondes() - refus_depuis > DELAI_REFUS_SSH:
                raise ErreurConstruction(
                    f"SSH sur {ip} : identifiants refusés pour {utilisateur} depuis "
                    f"{DELAI_REFUS_SSH // 60} min") from None
            time.sleep(10)
            continue
        except (paramiko.SSHException, OSError, EOFError) as exc:
            client.close()
            if horloge.secondes() > limite:
                raise ErreurConstruction(f"SSH sans réponse sur {ip} après {delai // 60} min ({exc})") from None
            if horloge.secondes() >= prochain:
                afficher(f"  SSH pas encore prêt sur {ip} ({horloge.secondes() - debut:.0f} s) : {exc}")
                prochain += 60
            time.sleep(10)


def decoder(octets: bytes) -> str:
    """Sortie de commande : UTF-8 (Linux), sinon page de code de la console Windows française (850)."""
    try:
        return octets.decode("utf-8")
    except UnicodeDecodeError:
        return octets.decode("cp850", errors="replace")


def connecter_vm(vmware: VMware, vmx: Path, utilisateur: str, delai: int, cle_privee: str | None = None,
                 mot_de_passe: str | None = None, afficher=print) -> tuple[str, paramiko.SSHClient]:
    """Attend que la VM installée réponde en SSH, en relisant son adresse à chaque essai.

    L'adresse change en cours de route : l'installateur obtient un premier bail DHCP,
    puis le système installé en demande un nouveau (autre identifiant client) au redémarrage.
    """
    debut = horloge.secondes()
    limite = debut + delai
    derniere = None
    prochain = debut + 60
    while True:
        reste = max(60, int(limite - horloge.secondes()))
        ip = vmware.adresse_ip(vmx, delai=reste)
        if ip != derniere:
            afficher(f"==> Adresse de la VM : {ip}, attente de SSH")
            derniere = ip
        try:
            return ip, connecter(ip, utilisateur, 20, cle_privee=cle_privee, mot_de_passe=mot_de_passe)
        except ErreurConstruction as exc:
            if "identifiants refusés" in str(exc) or horloge.secondes() > limite:
                raise
            if horloge.secondes() >= prochain:
                afficher(f"  SSH pas encore prêt sur {ip} ({horloge.secondes() - debut:.0f} s)")
                prochain += 60


COMMANDE_WINDOWS_PRET = (
    "if ((Get-ItemProperty 'HKLM:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Setup\\State').ImageState "
    "-eq 'IMAGE_STATE_COMPLETE') { exit 0 } else { exit 1 }")


def capturer_ecran(port: int, secret: str, destination: Path | None, afficher=print) -> None:
    """Enregistre l'écran de la VM par sa console VNC ; ne lève jamais d'erreur (diagnostic seulement)."""
    if destination is None:
        return
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        console = ClientVNC("127.0.0.1", port, secret)
        try:
            console.capturer(destination)
        finally:
            console.fermer()
        afficher(f"  écran de la VM enregistré : {destination}")
    except Exception:  # noqa: BLE001
        pass


def attendre_windows_pret(vmware: VMware, vmx: Path, admin: str, cle_privee: str, delai: int,
                          afficher=print) -> tuple[str, paramiko.SSHClient]:
    """Attend que Windows ait vraiment fini de s'installer, pas seulement que SSH réponde.

    SSH est installé pendant l'installation (phase specialize) : il peut répondre alors que
    l'OOBE n'est pas finie et que Windows va encore redémarrer, ce qui couperait la connexion.
    """
    limite = horloge.secondes() + delai
    annonce = False
    while True:
        reste = max(60, int(limite - horloge.secondes()))
        ip, client = connecter_vm(vmware, vmx, admin, reste, cle_privee=cle_privee, afficher=afficher)
        try:
            if executer(client, COMMANDE_WINDOWS_PRET, 60, afficher=lambda _: None) == 0:
                return ip, client
            if not annonce:
                afficher("  SSH répond, Windows finit son installation")
                annonce = True
        except (paramiko.SSHException, OSError, EOFError, ErreurConstruction):
            afficher("  connexion coupée (Windows redémarre), nouvelle tentative")
        client.close()
        if horloge.secondes() > limite:
            raise ErreurConstruction(f"Windows n'a pas fini de s'installer après {delai // 60} min")
        time.sleep(20)


def executer(client: paramiko.SSHClient, commande: str, delai: int, afficher=print) -> int:
    """Exécute une commande en affichant sa sortie au fil de l'eau."""
    canal = client.get_transport().open_session()
    canal.set_combine_stderr(True)
    canal.exec_command(commande)
    limite = horloge.secondes() + delai
    reste = b""
    while not canal.exit_status_ready() or canal.recv_ready():
        if canal.recv_ready():
            reste += canal.recv(65536)
            *lignes, reste = reste.split(b"\n")
            for ligne in lignes:
                afficher("    " + decoder(ligne).rstrip())
        elif horloge.secondes() > limite:
            canal.close()
            raise ErreurConstruction(f"Commande trop longue (plus de {delai // 60} min)")
        else:
            time.sleep(0.2)
    if reste.strip():
        afficher("    " + decoder(reste).rstrip())
    return canal.recv_exit_status()


def envoyer_windows(client: paramiko.SSHClient, contenu: bytes, destination: str) -> None:
    """Dépose un fichier sur Windows par morceaux encodés (sans dépendre de SFTP)."""
    code = base64.b64encode(contenu).decode("ascii")
    executer(client, f"Remove-Item '{destination}' -ErrorAction SilentlyContinue", 60, afficher=lambda _: None)
    for debut in range(0, len(code), 6000):
        morceau = code[debut:debut + 6000]
        commande = (f"$o = [IO.File]::Open('{destination}', 'Append'); $b = [Convert]::FromBase64String('{morceau}'); "
                    "$o.Write($b, 0, $b.Length); $o.Close()")
        if executer(client, commande, 60, afficher=lambda _: None) != 0:
            raise ErreurConstruction(f"Envoi de {destination} impossible")


def suspendue(vmx: Path) -> bool:
    """Vrai si la VM a été mise en pause (état mémoire enregistré) au lieu d'être éteinte."""
    texte = vmx.read_text(encoding="utf-8", errors="replace").lower()
    return any(l.strip().startswith("checkpoint.vmstate") and l.split("=", 1)[1].strip(' "')
               for l in texte.splitlines() if "=" in l)


def attendre_arret(vmware: VMware, vmx: Path, delai: int, surveiller_scellement: bool = False) -> None:
    limite = horloge.secondes() + delai
    while vmx in vmware.en_marche():
        if horloge.secondes() > limite:
            raise ErreurConstruction(f"La VM ne s'est pas éteinte après {delai // 60} min")
        if surveiller_scellement:
            # Le script de scellement signale lui-même un échec (sysprep refusé...) : inutile d'attendre.
            etat = vmware.lire_variable_invite(vmx, "forgewright.scellement")
            if etat.startswith("echec"):
                raise ErreurConstruction(f"Le scellement a échoué dans la VM : {etat[6:].strip()}")
        time.sleep(10)
    if suspendue(vmx):
        raise ErreurConstruction(
            "La VM a été suspendue au lieu de s'éteindre : le PC s'est probablement mis en veille "
            "ou VMware a été fermé pendant la construction. Relance la construction.")


def attendre_redemarrage(client: paramiko.SSHClient, ip: str, utilisateur: str, cle_privee: str) -> paramiko.SSHClient:
    client.close()
    time.sleep(45)
    return connecter(ip, utilisateur, 1200, cle_privee=cle_privee)


def mot_de_passe_vnc() -> str:
    return "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(8))


# --- Constructions ----------------------------------------------------------------

def _preparer(sortie: Path, materiel: Materiel, cdroms: list[Path], vmware: VMware, afficher):
    sortie.mkdir(parents=True)
    afficher("==> Création du disque virtuel")
    creer_disque(vmware, sortie / "disk.vmdk", materiel.disque_mo)
    port, secret = port_libre(), mot_de_passe_vnc()
    vmx = sortie / f"{materiel.nom}.vmx"
    vmx.write_text(texte_vmx(materiel, cdroms, port, secret), encoding="utf-8")
    afficher("==> Démarrage de la VM (sans interface)")
    vmware.demarrer(vmx)
    return vmx, port, secret


def _finir(vmware: VMware, vmx: Path, afficher) -> None:
    afficher("==> Attente de l'arrêt (scellement)")
    attendre_arret(vmware, vmx, 3600, surveiller_scellement=True)
    afficher("==> Retrait des CD et de la console VNC, compactage du disque")
    nettoyer_vmx(vmx)
    compacter_disque(vmware, vmx.parent / "disk.vmdk")
    for inutile in ("vmware.log", f"{vmx.stem}.scoreboard", "config.iso"):
        (vmx.parent / inutile).unlink(missing_ok=True)


def construire_debian(sortie: Path, iso: Path, mot_de_passe: str, cle_publique: str,
                      vmware: VMware, afficher=print) -> Path:
    gabarits = DOSSIER_GABARITS / "debian13"
    preseed = rendre((gabarits / "preseed.pkrtpl").read_text(encoding="utf-8"),
                     {"build_password": mot_de_passe, "disque": "/dev/nvme0n1"})
    ip = ip_hote_nat()
    serveur = demarrer_serveur(ip, {"/preseed.cfg": preseed.encode("utf-8")})
    materiel = Materiel("debian13", "debian12-64", 2, 2048, 20480, "vmxnet3")
    try:
        vmx, port, secret = _preparer(sortie, materiel, [iso], vmware, afficher)
        afficher("==> Commande d'installation tapée dans la VM")
        time.sleep(5)
        url = f"http://{ip}:{serveur.server_port}/preseed.cfg"
        console = ClientVNC("127.0.0.1", port, secret)
        console.jouer([
            ("texte", "c"), ("attente", 3),
            ("texte", f"linux /install.amd/vmlinuz auto=true priority=critical url={url} "
                      "locale=fr_FR.UTF-8 keymap=fr hostname=debian13 domain= interface=auto --- quiet"),
            ("touche", "entree"),
            ("texte", "initrd /install.amd/initrd.gz"), ("touche", "entree"),
            ("texte", "boot"), ("touche", "entree"),
        ])
        console.fermer()
        afficher("==> Installation de Debian (environ 5 minutes)")
        ip_vm, client = connecter_vm(vmware, vmx, "forgewright", 3600, mot_de_passe=mot_de_passe, afficher=afficher)
    finally:
        serveur.shutdown()
    afficher(f"==> Connecté en SSH ({ip_vm}), préparation")
    sftp = client.open_sftp()
    sftp.put(str(gabarits / "scripts" / "preparation.sh"), "/tmp/preparation.sh")
    sftp.close()
    commande = f"sudo -E env SSH_PUBLIC_KEY={shlex.quote(cle_publique)} sh -eu /tmp/preparation.sh"
    if executer(client, commande, 3600, afficher) != 0:
        raise ErreurConstruction("Échec du script de préparation")
    afficher("==> Scellement")
    try:
        client.exec_command("sudo /usr/local/sbin/forgewright-scellement")
        time.sleep(5)
    finally:
        client.close()
    _finir(vmware, vmx, afficher)
    return vmx


def construire_windows(sortie: Path, iso: Path, outils: Path, msi_openssh: Path, variables: dict[str, str],
                       mot_de_passe: str, cle_publique: str, cle_privee: str, vmware: VMware,
                       capture_echec: Path | None = None, afficher=print) -> Path:
    gabarits = DOSSIER_GABARITS / "windows"
    client_poste = variables.get("poste_client") == "true"
    admin = variables.get("admin_user", "Administrateur")
    reponses = rendre((gabarits / "autounattend.pkrtpl").read_text(encoding="utf-8"), {
        "build_password": mot_de_passe, "image_index": variables["image_index"],
        "admin_user": admin, "poste_client": client_poste,
        # Serveurs : session automatique puis FirstLogonCommands ; poste client : aucune session (voir le gabarit).
        "connexion_auto": not client_poste, "pilotes_virtio": ""})
    sortie.mkdir(parents=True)
    config = creer_iso(sortie / "config.iso", {
        "autounattend.xml": reponses.encode("utf-8"),
        "forgewright-ssh.ps1": (gabarits / "scripts" / "forgewright-ssh.ps1").read_bytes(),
        "openssh.msi": msi_openssh,
        "forgewright.pub": (cle_publique + "\n").encode("ascii"),
    }, volume="FW_CONFIG")
    materiel = Materiel(variables["vm_name"], variables["guest_os_type"], 2, 4096, 61440, "e1000e")
    afficher("==> Création du disque virtuel")
    creer_disque(vmware, sortie / "disk.vmdk", materiel.disque_mo)
    port, secret = port_libre(), mot_de_passe_vnc()
    vmx = sortie / f"{materiel.nom}.vmx"
    vmx.write_text(texte_vmx(materiel, [iso, outils, config], port, secret), encoding="utf-8")
    afficher("==> Démarrage de la VM (sans interface)")
    vmware.demarrer(vmx)
    time.sleep(2)
    # « Appuyez sur une touche pour démarrer à partir du CD » ne reste que quelques secondes, et le PC chargé
    # (une autre VM qui s'arrête, un disque qu'on compacte) peut retarder son affichage : sans touche, la VM
    # démarre sur un disque vide et attend indéfiniment. Une pression par seconde pendant 20 s couvre ce retard.
    # Tabulation et non espace : quand l'installation démarre vite, les pressions suivantes arrivent dans sa
    # fenêtre, où Espace actionnerait le bouton « Annuler » (vu le 20/12) ; Tab ne fait que déplacer le focus.
    console = ClientVNC("127.0.0.1", port, secret)
    console.jouer([("touche", "tab"), ("attente", 1)] * 20)
    console.fermer()
    afficher("==> Installation de Windows (10 à 20 minutes)")
    try:
        ip_vm, client = attendre_windows_pret(vmware, vmx, admin, cle_privee, 5400, afficher)
    except Exception:
        capturer_ecran(port, secret, capture_echec, afficher)  # ce que la VM affichait, pour comprendre
        raise
    afficher(f"==> Connecté en SSH ({ip_vm}), installation de Windows terminée")

    afficher("==> VMware Tools")
    envoyer_windows(client, (gabarits / "scripts" / "outils-vmware.ps1").read_bytes(), r"C:\Windows\Temp\outils-vmware.ps1")
    if executer(client, r"powershell -NoProfile -ExecutionPolicy Bypass -File C:\Windows\Temp\outils-vmware.ps1",
                1800, afficher) != 0:
        raise ErreurConstruction("Échec de l'installation des VMware Tools")
    executer(client, "shutdown /r /t 5", 60, afficher=lambda _: None)
    afficher("==> Redémarrage")
    client = attendre_redemarrage(client, ip_vm, admin, cle_privee)

    preparer_windows(client, admin, cle_publique, client_poste, "vmware", afficher)
    lancer_scellement(client, afficher)
    _finir(vmware, vmx, afficher)
    return vmx


def preparer_windows(client: paramiko.SSHClient, admin: str, cle_publique: str, client_poste: bool,
                     hyperviseur: str, afficher=print) -> None:
    """Script de préparation commun aux hyperviseurs (SSH, premier démarrage des clones, scellement)."""
    afficher("==> Préparation")
    envoyer_windows(client, (DOSSIER_GABARITS / "windows" / "scripts" / "preparation.ps1").read_bytes(),
                    r"C:\Windows\Temp\preparation.ps1")
    environnement = (f"$env:FORGEWRIGHT_ADMIN = '{admin}'; $env:FORGEWRIGHT_CLE_SSH = '{cle_publique}'; "
                     f"$env:FORGEWRIGHT_CLIENT = '{'true' if client_poste else 'false'}'; "
                     f"$env:FORGEWRIGHT_HYPERVISEUR = '{hyperviseur}'; ")
    if executer(client, environnement + r"powershell -NoProfile -ExecutionPolicy Bypass -File C:\Windows\Temp\preparation.ps1",
                3600, afficher) != 0:
        raise ErreurConstruction("Échec du script de préparation")


def lancer_scellement(client: paramiko.SSHClient, afficher=print) -> None:
    """Sysprep par une tâche planifiée en SYSTEM (il éteint la VM) ; la connexion SSH est fermée."""
    afficher("==> Scellement (sysprep)")
    try:
        client.exec_command(
            "$a = New-ScheduledTaskAction -Execute powershell.exe -Argument '-NoProfile -ExecutionPolicy Bypass -File C:\\ForgeWright\\scellement.ps1'; "
            "$p = New-ScheduledTaskPrincipal -UserId 'S-1-5-18' -LogonType ServiceAccount -RunLevel Highest; "
            "Register-ScheduledTask -TaskName ForgeWrightScellement -Action $a -Principal $p -Force | Out-Null; "
            "Start-ScheduledTask -TaskName ForgeWrightScellement")
        time.sleep(10)
    finally:
        client.close()


# --- OPNsense -----------------------------------------------------------------
#
# L'installateur d'OPNsense est interactif : ForgeWright le pilote au clavier par la
# console VNC, comme une personne devant l'écran, et enregistre une capture de
# chaque étape dans les journaux (utile si une version change ses écrans).
# Une fois le système installé, une commande tapée dans le shell télécharge le
# script de préparation depuis le petit serveur web de ForgeWright ; son journal est
# renvoyé au serveur (curl -T) puis le système s'éteint.

def construire_opnsense(sortie: Path, iso: Path, mot_de_passe: str, vmware: VMware, captures: Path,
                        afficher=print) -> Path:
    gabarits = DOSSIER_GABARITS / "opnsense" / "scripts"
    ip = ip_hote_nat()
    fichiers = {"/preparation.sh": (gabarits / "preparation.sh").read_bytes(),
                "/forgewright-premier-demarrage.py": (gabarits / "forgewright-premier-demarrage.py").read_bytes()}
    serveur = demarrer_serveur(ip, fichiers)
    url = f"http://{ip}:{serveur.server_port}"
    # 3 Go pendant la construction : en dessous, l'installateur avertit que la copie du système
    # peut échouer. Les clones déployés ne reçoivent que la mémoire prévue par le plan (1 Go).
    materiel = Materiel("opnsense", "freebsd14-64", 2, 3072, 12288, "vmxnet3")
    captures.mkdir(parents=True, exist_ok=True)
    numero = [0]

    def etape(console: ClientVNC, nom: str, actions: list, attente: float = 3) -> None:
        console.jouer(actions)
        time.sleep(attente)
        numero[0] += 1
        try:
            console.capturer(captures / f"{numero[0]:02d}-{nom}.png")
        except Exception:  # noqa: BLE001 - une capture manquée ne doit pas arrêter la construction
            pass

    try:
        vmx, port, secret = _preparer(sortie, materiel, [iso], vmware, afficher)
        afficher("==> Démarrage du système d'installation (environ 2 minutes)")
        time.sleep(120)
        console = ClientVNC("127.0.0.1", port, secret, intervalle=0.08)
        etape(console, "connexion-installateur", [("texte", "installer"), ("touche", "entree"), ("attente", 2),
                                                  ("texte", "opnsense"), ("touche", "entree")], attente=8)
        afficher("==> Installateur : clavier, puis installation sur disque (UFS)")
        # Écrans de l'installateur 26.7 (relevés sur les captures) :
        # clavier -> tâche (ZFS en premier, UFS juste dessous) -> disque nda0 -> « Last Chance »
        # avec YES déjà sélectionné.
        # Chaque capture montre l'écran obtenu APRÈS la touche.
        etape(console, "menu-taches", [("touche", "entree")])
        etape(console, "liste-disques", [("touche", "bas"), ("touche", "entree")], attente=5)
        etape(console, "derniere-chance", [("touche", "entree")], attente=5)
        etape(console, "copie", [("touche", "entree")], attente=30)
        afficher("==> Copie du système sur le disque (quelques minutes)")
        for minute in range(1, 5):
            time.sleep(60)
            etape(console, f"copie-{minute}min", [], attente=0)
        etape(console, "mot-de-passe-root", [("touche", "entree"), ("attente", 2),
                                             ("texte", mot_de_passe), ("touche", "entree"), ("attente", 2),
                                             ("texte", mot_de_passe), ("touche", "entree")], attente=5)
        etape(console, "terminer", [("touche", "bas"), ("touche", "entree")], attente=10)
        console.fermer()

        afficher("==> Redémarrage sur le disque, sans le CD")
        vmware.arreter(vmx, force=True)
        nettoyer_vmx(vmx)
        texte = vmx.read_text(encoding="utf-8")  # console VNC remise pour la suite de la préparation
        vmx.write_text(texte + f'RemoteDisplay.vnc.enabled = "TRUE"\nRemoteDisplay.vnc.ip = "127.0.0.1"\n'
                       f'RemoteDisplay.vnc.port = "{port}"\nRemoteDisplay.vnc.password = "{secret}"\n',
                       encoding="utf-8")
        vmware.demarrer(vmx)
        time.sleep(150)
        console = ClientVNC("127.0.0.1", port, secret, intervalle=0.08)
        etape(console, "connexion-root", [("texte", "root"), ("touche", "entree"), ("attente", 2),
                                          ("texte", mot_de_passe), ("touche", "entree")], attente=6)
        etape(console, "shell", [("texte", "8"), ("touche", "entree")], attente=3)
        afficher("==> Préparation (VMware Tools, configuration au premier démarrage)")
        etape(console, "preparation", [
            # Tout passe par sh -c : le shell de la console peut être csh, dont la syntaxe diffère.
            ("texte", f"sh -c 'dhclient vmx0; fetch -o /tmp/p.sh {url}/preparation.sh && env FORGEWRIGHT_URL={url} "
                      f"sh /tmp/p.sh > /tmp/p.log 2>&1; curl -s -T /tmp/p.log {url}/journal; "
                      "grep -q FORGEWRIGHT-OK /tmp/p.log && shutdown -p now'"),
            ("touche", "entree")], attente=10)
        console.fermer()

        limite = horloge.secondes() + 1800
        while "/journal" not in fichiers:
            if horloge.secondes() > limite:
                raise ErreurConstruction("La préparation d'OPNsense n'a pas répondu en 30 minutes "
                                         f"(captures dans {captures}).")
            time.sleep(10)
        journal = fichiers["/journal"].decode("utf-8", errors="replace")
        for ligne in journal.splitlines():
            afficher("    " + ligne)
        if "FORGEWRIGHT-OK" not in journal:
            raise ErreurConstruction("Échec de la préparation d'OPNsense (journal ci-dessus).")
    finally:
        serveur.shutdown()
    afficher("==> Attente de l'arrêt")
    attendre_arret(vmware, vmx, 600)
    afficher("==> Retrait de la console VNC, compactage du disque")
    nettoyer_vmx(vmx)
    compacter_disque(vmware, vmx.parent / "disk.vmdk")
    for inutile in ("vmware.log", f"{vmx.stem}.scoreboard"):
        (vmx.parent / inutile).unlink(missing_ok=True)
    return vmx
