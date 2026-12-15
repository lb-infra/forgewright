"""Modèles Windows (Server 2025, Windows 11) dans Proxmox VE.

Même démarche que sur VMware (constructeur.construire_windows), avec trois différences propres à Proxmox :
- pilotes : le disque (virtio-scsi) et la carte réseau (virtio) demandent les pilotes virtio-win, que
  l'installation de Windows charge depuis l'ISO officielle (chemins ajoutés au fichier de réponses) ;
- agent : les outils invités virtio installent l'agent invité QEMU, après vérification de la signature
  numérique de leur installateur (éditeur Red Hat), car l'ISO virtio-win ne publie pas d'empreinte ;
- configuration des clones : un fichier C:\\VForge\\config.json déposé par l'agent remplace guestinfo.
La préparation et le scellement (sysprep) sont exactement ceux de VMware, en SSH par la clé de VForge.
"""

from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path

from vforge import proxmox as pxm

MODELES_WINDOWS = {"winserver2025-core": 9020, "winserver2025-gui": 9021, "win11": 9022}
DECALAGE_ESSAI = 100  # clone d'essai : 9120, 9121, 9122
ISO_VIRTIO = "virtio-win.iso"
URL_VIRTIO = "https://fedorapeople.org/groups/virt/virtio-win/direct-downloads/stable-virtio/virtio-win.iso"
LECTEURS = "CDEFGHIJ"  # lettre des CD dans l'environnement d'installation : inconnue d'avance
MARGE_STOCKAGE = 1024**3  # 1 Go laissé libre sur le stockage « local » après l'envoi de l'ISO
SCRIPTS = Path(__file__).parent / "gabarits" / "windows" / "scripts"


def id_modele(nom: str) -> int:
    if nom not in MODELES_WINDOWS:
        raise pxm.ErreurProxmox(f"Modèle Windows inconnu pour Proxmox : {nom} ({', '.join(MODELES_WINDOWS)}).")
    return MODELES_WINDOWS[nom]


def pilotes_virtio(poste_client: bool) -> str:
    """Composant PnpCustomizationsWinPE : pilotes disque (vioscsi) et réseau (NetKVM) de virtio-win.
    Un chemin absent est ignoré par l'installation : on liste toutes les lettres possibles."""
    dossier = "w11" if poste_client else "2k25"
    chemins = [f"{lettre}:\\{pilote}\\{dossier}\\amd64" for lettre in LECTEURS for pilote in ("vioscsi", "NetKVM")]
    lignes = "".join(
        f'        <PathAndCredentials wcm:action="add" wcm:keyValue="{n}"><Path>{c}</Path></PathAndCredentials>\n'
        for n, c in enumerate(chemins, 1))
    return ('    <component name="Microsoft-Windows-PnpCustomizationsWinPE" processorArchitecture="amd64" '
            'publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS">\n'
            f"      <DriverPaths>\n{lignes}      </DriverPaths>\n    </component>\n")


def fichier_reponses(variables: dict[str, str], mot_de_passe: str) -> str:
    from vforge.gabarits import rendre

    client_poste = variables.get("poste_client") == "true"
    gabarit = (Path(__file__).parent / "gabarits" / "windows" / "autounattend.pkrtpl").read_text(encoding="utf-8")
    return rendre(gabarit, {
        "build_password": mot_de_passe, "image_index": variables["image_index"],
        "admin_user": variables.get("admin_user", "Administrateur"), "poste_client": client_poste,
        "connexion_auto": not client_poste, "pilotes_virtio": pilotes_virtio(client_poste)})


def _isos(px: pxm.Proxmox, noeud: str) -> dict[str, int]:
    return {c["volid"]: int(c.get("size") or 0)
            for c in px.requete("GET", f"/nodes/{noeud}/storage/local/content", {"content": "iso"})}


def assurer_virtio(px: pxm.Proxmox, noeud: str, afficher=print) -> None:
    if f"local:iso/{ISO_VIRTIO}" in _isos(px, noeud):
        return
    afficher(f"  Téléchargement de {ISO_VIRTIO} (pilotes et agent invité, Fedora/Red Hat) par Proxmox")
    px.attendre_tache(noeud, px.requete("POST", f"/nodes/{noeud}/storage/local/download-url", {
        "content": "iso", "filename": ISO_VIRTIO, "url": URL_VIRTIO}), delai=3600)


def assurer_iso_windows(px: pxm.Proxmox, noeud: str, hote, iso: Path, sha256: str, afficher=print) -> str:
    """ISO Windows dans le stockage « local » (copié depuis le PC). Le stockage est petit : les autres ISO
    Windows déposés par VForge sont retirés si la place manque. Renvoie le volume (local:iso/...)."""
    volume = f"local:iso/{iso.name}"
    taille = iso.stat().st_size
    presents = _isos(px, noeud)
    if presents.get(volume) == taille:
        afficher(f"  {iso.name} déjà présent sur l'hôte Proxmox")
        return volume
    libre = int(px.requete("GET", f"/nodes/{noeud}/storage/local/status").get("avail") or 0)
    for autre, taille_autre in presents.items():
        if libre >= taille + MARGE_STOCKAGE:
            break
        if autre == volume or any(m in autre for m in ("SERVER_EVAL", "CLIENTENTERPRISEEVAL")):
            afficher(f"  Place insuffisante : {autre} retiré du stockage local ({taille_autre / 1024**3:.1f} Go)")
            px.requete("DELETE", f"/nodes/{noeud}/storage/local/content/{autre}")
            libre += taille_autre
    if libre < taille + MARGE_STOCKAGE:
        raise pxm.ErreurProxmox(f"Stockage « local » de Proxmox trop petit pour {iso.name} : "
                                f"{libre / 1024**3:.1f} Go libres, {(taille + MARGE_STOCKAGE) / 1024**3:.1f} Go nécessaires.")
    afficher(f"  Copie de {iso.name} ({taille / 1024**3:.1f} Go) vers l'hôte Proxmox")
    hote.deposer_iso(iso, iso.name, sha256, afficher=afficher)
    return volume


def adresse_ipv4(px: pxm.Proxmox, noeud: str, vmid: int, delai: int = 600) -> str:
    """Adresse IPv4 de la VM lue par l'agent invité (comme vmrun getGuestIPAddress sur VMware)."""
    limite = time.monotonic() + delai
    while True:
        try:
            cartes = px.requete("GET", f"/nodes/{noeud}/qemu/{vmid}/agent/network-get-interfaces").get("result", [])
        except pxm.ErreurProxmox:
            cartes = []
        for carte in cartes:
            for adresse in carte.get("ip-addresses", []):
                ip = adresse.get("ip-address", "")
                if adresse.get("ip-address-type") == "ipv4" and not ip.startswith(("127.", "169.254.")):
                    return ip
        if time.monotonic() > limite:
            raise pxm.ErreurProxmox(f"Aucune adresse IPv4 pour la VM {vmid} après {delai // 60} min.")
        time.sleep(10)


def _capturer(hote, vmid: int, captures: Path, nom: str) -> None:
    """Capture d'écran pour le suivi ; jamais bloquante."""
    try:
        hote.capturer_ecran(vmid, captures / f"{nom}.png")
    except Exception:  # noqa: BLE001 - simple aide au diagnostic
        pass


def _lire(px: pxm.Proxmox, noeud: str, vmid: int, chemin: str) -> str:
    try:
        return pxm.lire_fichier(px, noeud, vmid, chemin).lstrip("\ufeff").strip()
    except pxm.ErreurProxmox:
        return ""


def construire(px: pxm.Proxmox, hote, nom: str, variables: dict[str, str], iso: Path, sha256: str, msi_openssh: Path,
               cle_publique: str, cle_privee: str, mot_de_passe: str, captures: Path, afficher=print) -> None:
    """Installe Windows dans la VM du modèle, la prépare et la scelle comme sur VMware, en fait un modèle Proxmox,
    puis l'essaie avec un clone."""
    from vforge import constructeur
    from vforge.iso import creer_iso

    noeud = px.noeud()
    vmid = id_modele(nom)
    nom_vm = f"modele-{nom}"
    existante = px.machines(noeud).get(vmid)
    if existante and int(existante.get("template") or 0) == 1:
        afficher(f"  Modèle {vmid} déjà présent : essai d'un clone")
        essayer(px, nom, afficher=afficher)
        return
    if existante:
        afficher(f"  VM {vmid} d'une construction interrompue : supprimée")
        pxm._supprimer(px, noeud, vmid)
    captures.mkdir(parents=True, exist_ok=True)
    client_poste = variables.get("poste_client") == "true"
    admin = variables.get("admin_user", "Administrateur")

    assurer_virtio(px, noeud, afficher)
    volume_iso = assurer_iso_windows(px, noeud, hote, iso, sha256, afficher)
    nom_config = f"vforge-config-{vmid}.iso"
    with tempfile.TemporaryDirectory() as dossier:
        config = creer_iso(Path(dossier) / nom_config, {
            "autounattend.xml": fichier_reponses(variables, mot_de_passe).encode("utf-8"),
            "vforge-agent.ps1": (SCRIPTS / "vforge-agent.ps1").read_bytes(),
            "vforge-ssh.ps1": (SCRIPTS / "vforge-ssh.ps1").read_bytes(),
            "openssh.msi": msi_openssh,
            "vforge.pub": (cle_publique + "\n").encode("ascii"),
        }, volume="VFORGE_CONFIG")
        hote.deposer_iso(config, nom_config, afficher=lambda _: None)
    try:
        # UEFI sans clés Secure Boot préchargées (comme sur VMware : lab), disque virtio-scsi fin de 60 Go.
        afficher(f"  VM {vmid} ({nom_vm}) : 2 vCPU, 4 Go, disque de 60 Go sur {pxm.STOCKAGE_VM}, UEFI")
        px.attendre_tache(noeud, px.requete("POST", f"/nodes/{noeud}/qemu", {
            "vmid": vmid, "name": nom_vm, "ostype": "win11", "machine": "q35", "bios": "ovmf",
            "efidisk0": f"{pxm.STOCKAGE_VM}:1,efitype=4m,pre-enrolled-keys=0", "memory": 4096, "cores": 2,
            "cpu": "host", "scsihw": "virtio-scsi-single", "scsi0": f"{pxm.STOCKAGE_VM}:60,discard=on,iothread=1",
            "sata0": f"{volume_iso},media=cdrom", "sata1": f"local:iso/{ISO_VIRTIO},media=cdrom",
            "sata2": f"local:iso/{nom_config},media=cdrom", "boot": "order=scsi0;sata0",
            "net0": "virtio,bridge=vmbr0", "agent": "enabled=1",
            "description": f"VForge : {nom}, agent invite QEMU, SSH par cle, sysprep"}))
        px.attendre_tache(noeud, px.requete("POST", f"/nodes/{noeud}/qemu/{vmid}/status/start"))
        # « Appuyez sur une touche pour démarrer à partir du CD » : quelques secondes seulement
        for _ in range(25):
            px.requete("PUT", f"/nodes/{noeud}/qemu/{vmid}/sendkey", {"key": "spc"})
            time.sleep(1)
        _capturer(hote, vmid, captures, "01-demarrage")
        afficher("  Installation de Windows (20 à 40 minutes en virtualisation imbriquée) ; "
                 f"une capture d'écran toutes les 5 minutes dans {captures}")
        limite = time.monotonic() + 5400
        prochaine, numero = time.monotonic() + 300, 2
        while not pxm.agent_repond(px, noeud, vmid):
            if time.monotonic() > limite:
                raise pxm.ErreurProxmox(
                    "L'agent invité ne répond pas après 90 minutes : voir les captures d'écran dans "
                    f"{captures} (et C:\\VForge\\vforge-agent.log dans la VM).")
            if time.monotonic() >= prochaine:
                _capturer(hote, vmid, captures, f"{numero:02d}-installation")
                prochaine, numero = prochaine + 300, numero + 1
            time.sleep(15)
        afficher("  Agent invité QEMU actif (outils virtio installés)")
        ip = adresse_ipv4(px, noeud, vmid)
        afficher(f"  Adresse de la VM : {ip}, attente de la fin de l'installation (SSH)")
        client = _attendre_windows(ip, admin, cle_privee, afficher)
        afficher("  Redémarrage (pilotes virtio)")
        constructeur.executer(client, "shutdown /r /t 5", 60, afficher=lambda _: None)
        client = constructeur.attendre_redemarrage(client, ip, admin, cle_privee)
        constructeur.preparer_windows(client, admin, cle_publique, client_poste, "proxmox", afficher)
        constructeur.lancer_scellement(client, afficher)
        afficher("  Attente de l'arrêt (sysprep : 5 à 15 minutes)")
        _attendre_scellement(px, noeud, vmid)
        px.requete("PUT", f"/nodes/{noeud}/qemu/{vmid}/config",
                   {"delete": "sata0,sata1,sata2", "boot": "order=scsi0"})
    finally:
        # Le CD de configuration contient le mot de passe de construction : jamais laissé sur l'hôte.
        try:
            px.requete("DELETE", f"/nodes/{noeud}/storage/local/content/local:iso/{nom_config}")
        except pxm.ErreurProxmox as exc:
            afficher(f"  Attention : {nom_config} non supprimé de l'hôte ({exc})")
    pxm.figer_en_modele(px, noeud, vmid, delai=600)
    afficher(f"  Modèle {vmid} figé ; essai d'un clone")
    essayer(px, nom, afficher=afficher)


def _attendre_windows(ip: str, admin: str, cle_privee: str, afficher):
    """SSH répond dès la phase specialize : attendre que Windows ait fini de s'installer (OOBE comprise)."""
    from vforge import constructeur

    limite = time.monotonic() + 3600
    while True:
        try:
            client = constructeur.connecter(ip, admin, 600, cle_privee=cle_privee, afficher=afficher)
            if constructeur.executer(client, constructeur.COMMANDE_WINDOWS_PRET, 60, afficher=lambda _: None) == 0:
                return client
            client.close()
        except constructeur.ErreurConstruction:
            if time.monotonic() > limite:
                raise
        if time.monotonic() > limite:
            raise pxm.ErreurProxmox(f"Windows n'a pas fini de s'installer sur {ip} après 60 minutes.")
        time.sleep(20)


def _attendre_scellement(px: pxm.Proxmox, noeud: str, vmid: int, delai: int = 3600) -> None:
    limite = time.monotonic() + delai
    while px.requete("GET", f"/nodes/{noeud}/qemu/{vmid}/status/current").get("status") != "stopped":
        etat = _lire(px, noeud, vmid, r"C:\VForge\scellement.etat")
        if etat.startswith("echec"):
            raise pxm.ErreurProxmox(f"Le scellement a échoué dans la VM : {etat[6:].strip()}")
        if time.monotonic() > limite:
            raise pxm.ErreurProxmox(f"La VM {vmid} ne s'est pas éteinte après {delai // 60} min (sysprep bloqué ?).")
        time.sleep(20)


def essayer(px: pxm.Proxmox, nom: str, afficher=print) -> str:
    """Clone lié : l'agent répond, le premier démarrage lit sa configuration (nom de machine) dans le fichier
    déposé par l'agent, renomme la machine, redémarre et signale « pret »."""
    noeud = px.noeud()
    vmid = id_modele(nom)
    essai = vmid + DECALAGE_ESSAI
    nom_machine = f"ESSAI-{essai}"
    if essai in px.machines(noeud):
        pxm._supprimer(px, noeud, essai)
    px.attendre_tache(noeud, px.requete("POST", f"/nodes/{noeud}/qemu/{vmid}/clone",
                                        {"newid": essai, "name": f"essai-{nom}", "full": 0}))
    try:
        px.attendre_tache(noeud, px.requete("POST", f"/nodes/{noeud}/qemu/{essai}/status/start"))
        afficher("  Clone démarré : personnalisation de Windows (5 à 10 minutes)")
        pxm.attendre_agent(px, noeud, essai, delai=1200)
        pxm.ecrire_fichier(px, noeud, essai, r"C:\VForge\config.json",
                           json.dumps({"nom": nom_machine}).encode("utf-8"))
        limite = time.monotonic() + 1800
        etat = ""
        while etat != "pret":
            etat = _lire(px, noeud, essai, r"C:\VForge\etat")
            if etat and etat != "pret":
                raise pxm.ErreurProxmox(f"Premier démarrage du clone d'essai en échec : {etat}")
            if time.monotonic() > limite:
                journal = _lire(px, noeud, essai, r"C:\VForge\premier-demarrage.log")
                raise pxm.ErreurProxmox("Le clone d'essai ne signale pas la fin de son premier démarrage en 30 min. "
                                        f"Journal : {journal[-500:] or '(illisible)'}")
            time.sleep(10)
        _, sortie, _ = pxm.executer(px, noeud, essai, ["cmd", "/c", "hostname"])
        if sortie.strip().upper() != nom_machine:
            raise pxm.ErreurProxmox(f"Nom de machine du clone : {sortie.strip()} au lieu de {nom_machine}.")
        reste = _lire(px, noeud, essai, r"C:\VForge\config.json")
        if reste:
            raise pxm.ErreurProxmox("La configuration du clone n'a pas été effacée après usage.")
        resultat = f"{nom} : agent invité OK, configuration lue et effacée, nom {nom_machine}, premier démarrage « pret »"
        afficher(f"  Essai : {resultat}")
        return resultat
    finally:
        pxm._supprimer(px, noeud, essai)
