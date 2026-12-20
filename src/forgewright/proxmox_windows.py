"""Modèles Windows (Server 2025, Windows 11) dans Proxmox VE.

Même démarche que sur VMware (constructeur.construire_windows), avec trois différences propres à Proxmox :
- pilotes : le disque (virtio-scsi) et la carte réseau (virtio) demandent les pilotes virtio-win, que
  l'installation de Windows charge depuis l'ISO officielle (chemins ajoutés au fichier de réponses) ;
- agent : les outils invités virtio installent l'agent invité QEMU. Le projet virtio-win ne signe pas cet
  installateur et ne publie aucune empreinte : ForgeWright fixe une version archivée de l'ISO (qui ne change plus)
  et son empreinte SHA-256, que Proxmox vérifie au téléchargement. Les pilotes, eux, sont signés ;
- configuration des clones : un fichier C:\\ForgeWright\\config.json déposé par l'agent remplace guestinfo.
La préparation et le scellement (sysprep) sont exactement ceux de VMware, en SSH par la clé de ForgeWright.
"""

from __future__ import annotations

import fnmatch
import json
import tempfile
import time
from pathlib import Path

from forgewright import proxmox as pxm
from forgewright import horloge

MODELES_WINDOWS = {"winserver2025-core": 9020, "winserver2025-gui": 9021, "win11": 9022}
DECALAGE_ESSAI = 100  # clone d'essai : 9120, 9121, 9122
# Version « stable » du 15/12/2026, prise dans les archives (adresse permanente, contrairement à « stable »).
# Empreinte relevée sur deux téléchargements identiques ; changer de version = changer ces trois lignes.
VERSION_VIRTIO = "0.1.302"
ISO_VIRTIO = f"virtio-win-{VERSION_VIRTIO}.iso"
URL_VIRTIO = ("https://fedorapeople.org/groups/virt/virtio-win/direct-downloads/archive-virtio/"
              f"virtio-win-{VERSION_VIRTIO}-1/{ISO_VIRTIO}")
EMPREINTE_VIRTIO = "303f7ae40dad495d6ae474fdc571df58958a4dbc5c37a522d80f9a203867949d"
LECTEURS = "CDEFGHIJ"
PILOTES_VIRTIO = ("vioscsi", "NetKVM", "vioserial")  # lettre des CD dans l'environnement d'installation : inconnue d'avance
TOUCHES_DEMARRAGE = 10  # une par seconde
MEMOIRE_VM = 4096  # Mo, pendant la construction
MARGE_MEMOIRE = 256  # Mo pour QEMU lui-même (4,4 Go libres suffisent : construction réussie à 14h38)
MARGE_STOCKAGE = 1024**3  # 1 Go laissé libre sur le stockage « local » après l'envoi de l'ISO
SCRIPTS = Path(__file__).parent / "gabarits" / "windows" / "scripts"
# ISO que ForgeWright peut retirer du stockage « local » pour faire de la place : les autres ISO Windows (recopiés
# depuis le PC au besoin) et l'installateur OPNsense (le modèle 9010 est déjà construit ; Proxmox le
# retéléchargerait seul pour le reconstruire). Jamais la version fixée de virtio-win.
RETIRABLES = ("*SERVER_EVAL*", "winserver2025*", "*CLIENTENTERPRISEEVAL*", "win11*", "OPNsense-*",
              "virtio-win.iso")  # ancienne copie « stable », non vérifiée


def id_modele(nom: str) -> int:
    if nom not in MODELES_WINDOWS:
        raise pxm.ErreurProxmox(f"Modèle Windows inconnu pour Proxmox : {nom} ({', '.join(MODELES_WINDOWS)}).")
    return MODELES_WINDOWS[nom]


def pilotes_virtio(poste_client: bool) -> str:
    """Composant PnpCustomizationsWinPE : pilotes disque (vioscsi), réseau (NetKVM) et port série virtio
    (vioserial, canal de l'agent invité) de virtio-win, intégrés à Windows dès l'installation.
    Un chemin absent est ignoré par l'installation : on liste toutes les lettres possibles."""
    dossier = "w11" if poste_client else "2k25"
    chemins = [f"{lettre}:\\{pilote}\\{dossier}\\amd64" for lettre in LECTEURS for pilote in PILOTES_VIRTIO]
    lignes = "".join(
        f'        <PathAndCredentials wcm:action="add" wcm:keyValue="{n}"><Path>{c}</Path></PathAndCredentials>\n'
        for n, c in enumerate(chemins, 1))
    return ('    <component name="Microsoft-Windows-PnpCustomizationsWinPE" processorArchitecture="amd64" '
            'publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS">\n'
            f"      <DriverPaths>\n{lignes}      </DriverPaths>\n    </component>\n")


def fichier_reponses(variables: dict[str, str], mot_de_passe: str) -> str:
    from forgewright.gabarits import rendre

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
    afficher(f"  Téléchargement de {ISO_VIRTIO} (pilotes et agent invité, Fedora) par Proxmox, "
             "empreinte SHA-256 fixée dans ForgeWright vérifiée")
    px.attendre_tache(noeud, px.requete("POST", f"/nodes/{noeud}/storage/local/download-url", {
        "content": "iso", "filename": ISO_VIRTIO, "url": URL_VIRTIO,
        "checksum": EMPREINTE_VIRTIO, "checksum-algorithm": "sha256"}), delai=3600)


def assurer_iso_windows(px: pxm.Proxmox, noeud: str, hote, iso: Path, sha256: str, afficher=print) -> str:
    """ISO Windows dans le stockage « local » (copié depuis le PC). Le stockage est petit : les autres ISO
    Windows déposés par ForgeWright sont retirés si la place manque. Renvoie le volume (local:iso/...)."""
    volume = f"local:iso/{iso.name}"
    taille = iso.stat().st_size
    presents = _isos(px, noeud)
    if presents.get(volume) == taille:
        afficher(f"  {iso.name} déjà présent sur l'hôte Proxmox")
        return volume
    libre = int(px.requete("GET", f"/nodes/{noeud}/storage/local/status").get("avail") or 0)
    # Windows d'abord, l'installateur OPNsense en dernier recours
    candidats = sorted(presents.items(), key=lambda c: c[0].split("/", 1)[-1].startswith("OPNsense-"))
    for autre, taille_autre in candidats:
        if libre >= taille + MARGE_STOCKAGE:
            break
        fichier = autre.split("/", 1)[-1]
        if autre == volume or any(fnmatch.fnmatch(fichier, motif) for motif in RETIRABLES):
            afficher(f"  Place insuffisante : {fichier} retiré du stockage local ({taille_autre / 1024**3:.1f} Go)")
            px.requete("DELETE", f"/nodes/{noeud}/storage/local/content/{autre}")
            libre += taille_autre
    if libre < taille + MARGE_STOCKAGE:
        raise pxm.ErreurProxmox(f"Stockage « local » de Proxmox trop petit pour {iso.name} : "
                                f"{libre / 1024**3:.1f} Go libres, {(taille + MARGE_STOCKAGE) / 1024**3:.1f} Go nécessaires.")
    afficher(f"  Copie de {iso.name} ({taille / 1024**3:.1f} Go) vers l'hôte Proxmox")
    hote.deposer_iso(iso, iso.name, sha256, afficher=afficher)
    return volume


def verifier_memoire(px: pxm.Proxmox, noeud: str, besoin_mo: int = MEMOIRE_VM) -> None:
    """Refuse de démarrer la VM si l'hôte n'a pas la mémoire libre : sinon QEMU est tué juste après le démarrage."""
    memoire = px.requete("GET", f"/nodes/{noeud}/status").get("memory", {})
    libre = int(memoire.get("available") or memoire.get("free") or 0) // 1024**2
    if libre >= besoin_mo + MARGE_MEMOIRE:
        return
    allumees = [f"{i} {m.get('name', '')}" for i, m in sorted(px.machines(noeud).items()) if m.get("status") == "running"]
    raise pxm.ErreurProxmox(
        f"Mémoire libre insuffisante sur l'hôte Proxmox : {libre} Mo, il en faut {besoin_mo + MARGE_MEMOIRE}. "
        f"VM allumées : {', '.join(allumees) or 'aucune'}. Détruire ou arrêter un lab d'essai, puis relancer.")


def appuyer(px: pxm.Proxmox, noeud: str, vmid: int, touche: str) -> None:
    """Touche envoyée à la VM ; une erreur passagère de la console est ignorée, un arrêt de la VM ne l'est pas."""
    try:
        px.requete("PUT", f"/nodes/{noeud}/qemu/{vmid}/sendkey", {"key": touche})
    except pxm.ErreurProxmox:
        if px.requete("GET", f"/nodes/{noeud}/qemu/{vmid}/status/current").get("status") != "running":
            raise pxm.ErreurProxmox(
                f"La VM {vmid} s'est arrêtée juste après son démarrage (mémoire de l'hôte Proxmox insuffisante, "
                "ou UEFI refusé) : voir le journal de la tâche « VM start » dans l'interface de Proxmox.") from None


def adresse_ipv4(px: pxm.Proxmox, noeud: str, vmid: int, delai: int = 600) -> str:
    """Adresse IPv4 de la VM lue par l'agent invité (comme vmrun getGuestIPAddress sur VMware)."""
    limite = horloge.secondes() + delai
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
        if horloge.secondes() > limite:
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
    from forgewright import constructeur
    from forgewright.iso import creer_iso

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
    nom_config = f"forgewright-config-{vmid}.iso"
    with tempfile.TemporaryDirectory() as dossier:
        config = creer_iso(Path(dossier) / nom_config, {
            "autounattend.xml": fichier_reponses(variables, mot_de_passe).encode("utf-8"),
            "forgewright-agent.ps1": (SCRIPTS / "forgewright-agent.ps1").read_bytes(),
            "forgewright-ssh.ps1": (SCRIPTS / "forgewright-ssh.ps1").read_bytes(),
            "openssh.msi": msi_openssh,
            "forgewright.pub": (cle_publique + "\n").encode("ascii"),
        }, volume="FW_CONFIG")
        hote.deposer_iso(config, nom_config, afficher=lambda _: None)
    verifier_memoire(px, noeud)
    try:
        # UEFI sans clés Secure Boot préchargées (comme sur VMware : lab), disque virtio-scsi fin de 60 Go.
        afficher(f"  VM {vmid} ({nom_vm}) : 2 vCPU, 4 Go, disque de 60 Go sur {pxm.STOCKAGE_VM}, UEFI")
        px.attendre_tache(noeud, px.requete("POST", f"/nodes/{noeud}/qemu", {
            "vmid": vmid, "name": nom_vm, "ostype": "win11", "machine": "q35", "bios": "ovmf",
            "efidisk0": f"{pxm.STOCKAGE_VM}:1,efitype=4m,pre-enrolled-keys=0", "memory": MEMOIRE_VM, "cores": 2,
            "cpu": "host", "scsihw": "virtio-scsi-single", "scsi0": f"{pxm.STOCKAGE_VM}:60,discard=on,iothread=1",
            "sata0": f"{volume_iso},media=cdrom", "sata1": f"local:iso/{ISO_VIRTIO},media=cdrom",
            "sata2": f"local:iso/{nom_config},media=cdrom", "boot": "order=scsi0;sata0",
            "net0": "virtio,bridge=vmbr0", "agent": "enabled=1",
            "description": f"ForgeWright : {nom}, agent invite QEMU, SSH par cle, sysprep"}))
        px.attendre_tache(noeud, px.requete("POST", f"/nodes/{noeud}/qemu/{vmid}/status/start"))
        # « Appuyez sur une touche pour démarrer à partir du CD » : affiché quelques secondes après le démarrage.
        # Fenêtre courte : des touches envoyées trop longtemps arrivent dans l'assistant d'installation déjà
        # affiché (l'ISO est alors en cache) et y ouvrent le lien « Support », ce qui bloque tout (constaté).
        for _ in range(TOUCHES_DEMARRAGE):
            appuyer(px, noeud, vmid, "spc")
            time.sleep(1)
        _capturer(hote, vmid, captures, "01-demarrage")
        afficher("  Installation de Windows (20 à 40 minutes en virtualisation imbriquée) ; "
                 f"une capture d'écran toutes les 5 minutes dans {captures}")
        limite = horloge.secondes() + 5400
        prochaine, numero = horloge.secondes() + 300, 2
        while not pxm.agent_repond(px, noeud, vmid):
            if horloge.secondes() > limite:
                raise pxm.ErreurProxmox(
                    "L'agent invité ne répond pas après 90 minutes : voir les captures d'écran dans "
                    f"{captures} (et C:\\ForgeWright\\forgewright-agent.log dans la VM).")
            if horloge.secondes() >= prochaine:
                _capturer(hote, vmid, captures, f"{numero:02d}-installation")
                prochaine, numero = prochaine + 300, numero + 1
            time.sleep(15)
        afficher("  Agent invité QEMU actif (outils virtio installés)")
        ip = adresse_ipv4(px, noeud, vmid)
        afficher(f"  Adresse de la VM : {ip}, attente de la fin de l'installation (SSH)")
        client = _attendre_windows(ip, admin, cle_privee, afficher)
        afficher("  Redémarrage (pilotes virtio)")
        client = redemarrer(client, ip, admin, cle_privee, afficher)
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


COMMANDE_DEMARRAGE = "(Get-CimInstance Win32_OperatingSystem).LastBootUpTime.ToString('o')"


def _sortie(client, commande: str) -> str:
    _, sortie, _ = client.exec_command(commande, timeout=120)
    return sortie.read().decode(errors="replace").strip()


def redemarrer(client, ip: str, admin: str, cle_privee: str, afficher=print, delai: int = 1800):
    """Redémarre Windows et renvoie une connexion SSH ouverte APRÈS le redémarrage.

    Attendre un temps fixe ne suffit pas : Windows avec interface met parfois plus d'une minute à s'arrêter,
    et une connexion ouverte pendant l'arrêt est coupée en pleine préparation (constaté le 15/12). On compare
    l'heure de démarrage de Windows avant et après."""
    import paramiko

    from forgewright import constructeur

    avant = _sortie(client, COMMANDE_DEMARRAGE)
    try:
        client.exec_command("shutdown /r /t 5")
    finally:
        client.close()
    limite = horloge.secondes() + delai
    while True:
        time.sleep(30)
        try:
            nouveau = constructeur.connecter(ip, admin, 300, cle_privee=cle_privee)
            if (_sortie(nouveau, COMMANDE_DEMARRAGE) not in ("", avant) and constructeur.executer(
                    nouveau, constructeur.COMMANDE_WINDOWS_PRET, 60, afficher=lambda _: None) == 0):
                return nouveau
            nouveau.close()
        except (constructeur.ErreurConstruction, paramiko.SSHException, OSError, EOFError):
            pass
        if horloge.secondes() > limite:
            raise pxm.ErreurProxmox(f"Windows n'est pas revenu en SSH sur {ip} {delai // 60} min après son redémarrage.")


def _attendre_windows(ip: str, admin: str, cle_privee: str, afficher):
    """SSH répond dès la phase specialize : attendre que Windows ait fini de s'installer (OOBE comprise)."""
    import paramiko

    from forgewright import constructeur

    limite = horloge.secondes() + 3600
    while True:
        try:
            client = constructeur.connecter(ip, admin, 600, cle_privee=cle_privee, afficher=afficher)
            if constructeur.executer(client, constructeur.COMMANDE_WINDOWS_PRET, 60, afficher=lambda _: None) == 0:
                return client
            client.close()
        except (constructeur.ErreurConstruction, paramiko.SSHException, OSError, EOFError):
            if horloge.secondes() > limite:
                raise
        if horloge.secondes() > limite:
            raise pxm.ErreurProxmox(f"Windows n'a pas fini de s'installer sur {ip} après 60 minutes.")
        time.sleep(20)


def _attendre_scellement(px: pxm.Proxmox, noeud: str, vmid: int, delai: int = 3600) -> None:
    limite = horloge.secondes() + delai
    while px.requete("GET", f"/nodes/{noeud}/qemu/{vmid}/status/current").get("status") != "stopped":
        etat = _lire(px, noeud, vmid, r"C:\ForgeWright\scellement.etat")
        if etat.startswith("echec"):
            journal = _lire(px, noeud, vmid, r"C:\ForgeWright\scellement.log")
            raise pxm.ErreurProxmox(f"Le scellement a échoué dans la VM : {etat[6:].strip()}\n"
                                    f"Journal du scellement :\n{journal[-1500:] or '(illisible)'}")
        if horloge.secondes() > limite:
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
        pxm.ecrire_fichier(px, noeud, essai, r"C:\ForgeWright\config.json",
                           json.dumps({"nom": nom_machine}).encode("utf-8"))
        limite = horloge.secondes() + 1800
        etat = ""
        while etat != "pret":
            etat = _lire(px, noeud, essai, r"C:\ForgeWright\etat")
            if etat and etat != "pret":
                raise pxm.ErreurProxmox(f"Premier démarrage du clone d'essai en échec : {etat}")
            if horloge.secondes() > limite:
                journal = _lire(px, noeud, essai, r"C:\ForgeWright\premier-demarrage.log")
                raise pxm.ErreurProxmox("Le clone d'essai ne signale pas la fin de son premier démarrage en 30 min. "
                                        f"Journal : {journal[-500:] or '(illisible)'}")
            time.sleep(10)
        _, sortie, _ = pxm.executer(px, noeud, essai, ["cmd", "/c", "hostname"])
        if sortie.strip().upper() != nom_machine:
            raise pxm.ErreurProxmox(f"Nom de machine du clone : {sortie.strip()} au lieu de {nom_machine}.")
        reste = _lire(px, noeud, essai, r"C:\ForgeWright\config.json")
        if reste:
            raise pxm.ErreurProxmox("La configuration du clone n'a pas été effacée après usage.")
        resultat = f"{nom} : agent invité OK, configuration lue et effacée, nom {nom_machine}, premier démarrage « pret »"
        afficher(f"  Essai : {resultat}")
        return resultat
    finally:
        pxm._supprimer(px, noeud, essai)
