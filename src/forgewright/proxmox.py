"""Client de l'API de Proxmox VE (bibliothèque standard uniquement).

Authentification par jeton d'API (en-tête « PVEAPIToken »), jamais par mot de passe. Le certificat de Proxmox
est autosigné : au lieu de désactiver la vérification, ForgeWright épingle son empreinte SHA-256 au premier contact
(confiance au premier usage) et refuse ensuite toute connexion dont le certificat a changé.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import ssl
import time
import urllib.parse
from forgewright import horloge

PORT = 8006
IMAGE_DEBIAN = "debian-13-genericcloud-amd64.qcow2"
URL_DEBIAN = "https://cloud.debian.org/images/cloud/trixie/latest/"
ID_MODELE_DEBIAN = 9001  # 9000 : premier essai sans agent, gardé tant que son clone existe
NOM_MODELE_DEBIAN = "modele-debian13-agent"
STOCKAGE_VM = "forgewright"


class ErreurProxmox(Exception):
    pass


class Proxmox:
    def __init__(self, hote: str, jeton: str, empreinte: str = "", port: int = PORT, delai: int = 60):
        self.hote, self.port, self.jeton, self.delai = hote, port, jeton, delai
        self.empreinte = empreinte.lower().replace(":", "")

    # Connexion -------------------------------------------------------------------------------
    def _connexion(self) -> http.client.HTTPSConnection:
        contexte = ssl.create_default_context()
        contexte.check_hostname = False
        contexte.verify_mode = ssl.CERT_NONE  # remplacé par l'épinglage de l'empreinte ci-dessous
        connexion = http.client.HTTPSConnection(self.hote, self.port, context=contexte, timeout=self.delai)
        connexion.connect()
        vue = hashlib.sha256(connexion.sock.getpeercert(binary_form=True)).hexdigest()
        if not self.empreinte:
            self.empreinte = vue  # premier contact : l'appelant enregistre cette empreinte
        elif vue != self.empreinte:
            connexion.close()
            raise ErreurProxmox(f"Certificat de {self.hote} différent de celui enregistré : connexion refusée "
                                f"(attendu {self.empreinte[:16]}..., reçu {vue[:16]}...).")
        return connexion

    def requete(self, methode: str, chemin: str, donnees: dict | None = None):
        # doseq : une liste devient un paramètre répété (ex. « command » de l'agent invité)
        corps = urllib.parse.urlencode({k: v for k, v in (donnees or {}).items() if v is not None},
                                       doseq=True) if donnees else None
        if methode in ("GET", "DELETE") and corps:  # paramètres dans l'adresse pour GET et DELETE
            chemin, corps = f"{chemin}?{corps}", None
        entetes = {"Authorization": f"PVEAPIToken={self.jeton}", "Accept": "application/json"}
        if corps is not None:
            entetes["Content-Type"] = "application/x-www-form-urlencoded"
        connexion = self._connexion()
        try:
            connexion.request(methode, f"/api2/json{chemin}", body=corps, headers=entetes)
            reponse = connexion.getresponse()
            texte = reponse.read().decode("utf-8", errors="replace")
        except OSError as exc:
            raise ErreurProxmox(f"Proxmox injoignable sur {self.hote}:{self.port} ({exc})") from None
        finally:
            connexion.close()
        if reponse.status >= 400:
            raise ErreurProxmox(f"{methode} {chemin} : {reponse.status} {reponse.reason} {texte[:300]}".strip())
        return json.loads(texte).get("data") if texte else None

    # Raccourcis --------------------------------------------------------------------------------
    def version(self) -> str:
        return self.requete("GET", "/version")["version"]

    def noeud(self) -> str:
        noeuds = self.requete("GET", "/nodes")
        if not noeuds:
            raise ErreurProxmox("Aucun nœud Proxmox.")
        return noeuds[0]["node"]

    def attendre_tache(self, noeud: str, upid: str, delai: int = 1800, afficher=lambda _: None) -> None:
        limite = horloge.secondes() + delai
        chemin = f"/nodes/{noeud}/tasks/{urllib.parse.quote(upid, safe='')}/status"
        while True:
            etat = self.requete("GET", chemin)
            if etat.get("status") == "stopped":
                if etat.get("exitstatus") != "OK":
                    raise ErreurProxmox(f"Tâche Proxmox en échec : {etat.get('exitstatus')} ({upid})")
                return
            if horloge.secondes() > limite:
                raise ErreurProxmox(f"Tâche Proxmox trop longue ({delai // 60} min) : {upid}")
            time.sleep(3)

    def machines(self, noeud: str) -> dict[int, dict]:
        return {int(vm["vmid"]): vm for vm in self.requete("GET", f"/nodes/{noeud}/qemu")}

    def stockages(self, noeud: str) -> dict[str, dict]:
        return {s["storage"]: s for s in self.requete("GET", f"/nodes/{noeud}/storage")}


# Réseau du lab ---------------------------------------------------------------------------------------
PONT_LAB = "vmbr1"


def assurer_pont_vlan(px: Proxmox, noeud: str, ports: str = "", afficher=print) -> bool:
    """Pont des zones du lab, compatible VLAN : une étiquette VLAN par zone (comme un switch administrable).
    ports : carte physique reliée au switch (mini-PC) ; vide pour un hôte imbriqué (réseau interne).
    Renvoie True si le pont a été créé ou modifié."""
    cartes = {c["iface"]: c for c in px.requete("GET", f"/nodes/{noeud}/network")}
    pont = cartes.get(PONT_LAB)
    if pont and int(pont.get("bridge_vlan_aware") or 0) == 1 and (pont.get("bridge_ports") or "") == ports:
        afficher(f"  Pont {PONT_LAB} déjà prêt (compatible VLAN{', relié à ' + ports if ports else ', interne'})")
        return False
    reglages = {"type": "bridge", "autostart": 1, "bridge_vlan_aware": 1, "bridge_ports": ports or None,
                "comments": "ForgeWright : zones du lab (une etiquette VLAN par zone)"}
    if pont:
        px.requete("PUT", f"/nodes/{noeud}/network/{PONT_LAB}", reglages)
    else:
        px.requete("POST", f"/nodes/{noeud}/network", {"iface": PONT_LAB, **reglages})
    afficher(f"  Pont {PONT_LAB} compatible VLAN{' relié à ' + ports if ports else ' (interne)'} : application")
    upid = px.requete("PUT", f"/nodes/{noeud}/network")  # applique la configuration (ifreload), sans redémarrage
    if upid:
        px.attendre_tache(noeud, upid, delai=120)
    actif = {c["iface"]: c for c in px.requete("GET", f"/nodes/{noeud}/network")}.get(PONT_LAB, {})
    if not actif.get("active"):
        raise ErreurProxmox(f"Le pont {PONT_LAB} n'est pas actif après application.")
    return True


# Agent invité QEMU : l'équivalent des VMware Tools (commandes et fichiers dans la VM, sans réseau) ------------
TAILLE_MAX_FICHIER_AGENT = 60 * 1024  # limite de l'API file-write de Proxmox


def agent_repond(px: Proxmox, noeud: str, vmid: int) -> bool:
    try:
        px.requete("POST", f"/nodes/{noeud}/qemu/{vmid}/agent/ping")
        return True
    except ErreurProxmox:
        return False


def attendre_agent(px: Proxmox, noeud: str, vmid: int, delai: int = 300) -> None:
    limite = horloge.secondes() + delai
    while not agent_repond(px, noeud, vmid):
        if horloge.secondes() > limite:
            raise ErreurProxmox(f"L'agent invité de la VM {vmid} ne répond pas après {delai // 60} min.")
        time.sleep(5)


def executer(px: Proxmox, noeud: str, vmid: int, commande: list[str], delai: int = 600) -> tuple[int, str, str]:
    """Lance une commande dans la VM par l'agent invité ; renvoie (code de sortie, sortie, erreurs)."""
    pid = px.requete("POST", f"/nodes/{noeud}/qemu/{vmid}/agent/exec", {"command": commande})["pid"]
    limite = horloge.secondes() + delai
    echecs = 0
    while True:
        try:
            etat = px.requete("GET", f"/nodes/{noeud}/qemu/{vmid}/agent/exec-status", {"pid": pid})
            echecs = 0
        except ErreurProxmox:
            # Agent momentanément occupé (« got timeout ») : on réessaie une minute avant d'abandonner.
            echecs += 1
            if echecs > 20:
                raise
            time.sleep(3)
            continue
        if etat.get("exited"):
            return int(etat.get("exitcode", 0)), etat.get("out-data", ""), etat.get("err-data", "")
        if horloge.secondes() > limite:
            raise ErreurProxmox(f"Commande trop longue dans la VM {vmid} ({delai // 60} min) : {commande[0]}")
        time.sleep(2)


def ecrire_fichier(px: Proxmox, noeud: str, vmid: int, chemin: str, contenu: bytes) -> None:
    """Dépose un petit fichier dans la VM (scripts, paramètres) ; les gros fichiers passent par un autre chemin."""
    import base64

    encode = base64.b64encode(contenu).decode("ascii")
    if len(encode) > TAILLE_MAX_FICHIER_AGENT:  # la limite porte sur le texte envoyé (base64, un tiers plus gros)
        raise ErreurProxmox(f"{chemin} : {len(contenu) // 1024} Ko, trop gros pour l'agent invité (45 Ko au plus).")
    px.requete("POST", f"/nodes/{noeud}/qemu/{vmid}/agent/file-write",
               {"file": chemin, "content": encode, "encode": 0})


def lire_fichier(px: Proxmox, noeud: str, vmid: int, chemin: str) -> str:
    """Contenu d'un fichier de la VM, en texte. L'API renvoie les octets du fichier un par un (comme du
    Latin-1) : on les ré-assemble puis on les lit en UTF-8, sinon « prêt » devient « prÃªt »."""
    brut = px.requete("GET", f"/nodes/{noeud}/qemu/{vmid}/agent/file-read", {"file": chemin}).get("content", "")
    try:
        return brut.encode("latin-1").decode("utf-8", errors="replace")
    except UnicodeEncodeError:  # déjà décodé correctement
        return brut


def sommes_debian(ouvrir) -> str:
    """Empreinte SHA-512 officielle de l'image cloud de Debian 13 (fichier SHA512SUMS du site Debian)."""
    with ouvrir(URL_DEBIAN + "SHA512SUMS") as reponse:
        for ligne in reponse.read().decode("utf-8").splitlines():
            somme, _, nom = ligne.partition("  ")
            if nom.strip() == IMAGE_DEBIAN:
                return somme
    raise ErreurProxmox(f"{IMAGE_DEBIAN} absent de SHA512SUMS sur {URL_DEBIAN}")


SNIPPET_MODELE = "forgewright-modele-debian.yaml"
# Préparation unique du modèle, avec Internet (pont vmbr0) : agent invité installé, puis cloud-init remis à zéro
# pour que chaque clone se configure à son premier démarrage, et arrêt de la VM.
CLOUD_INIT_MODELE = """#cloud-config
package_update: true
packages:
  - qemu-guest-agent
runcmd:
  - [systemctl, enable, qemu-guest-agent]
  - [cloud-init, clean, --logs]
  - [sh, -c, "truncate -s 0 /etc/machine-id && rm -f /var/lib/dbus/machine-id"]
power_state:
  mode: poweroff
  timeout: 60
"""


class HoteSSH:
    """Accès SSH à l'hôte Proxmox, seulement pour ce que l'API ne fait pas : déposer un snippet cloud-init."""

    def __init__(self, connecter):
        self._connecter = connecter  # fonction sans argument qui renvoie un client paramiko connecté

    def _commande(self, client, commande: str, delai: int = 60) -> str:
        _, sortie, erreurs = client.exec_command(commande, timeout=delai)
        if sortie.channel.recv_exit_status() != 0:
            raise ErreurProxmox(f"Hôte Proxmox : « {commande} » en échec ({erreurs.read().decode(errors='replace')})")
        return sortie.read().decode(errors="replace")

    def deposer_iso(self, local, nom: str, sha256: str = "", afficher=print) -> None:
        """Copie un ISO dans le stockage « local » (SFTP vers /var/tmp, empreinte SHA-256 recalculée sur l'hôte,
        puis déplacement dans /var/lib/vz/template/iso) : l'API n'accepte pas d'envoi aussi gros sans risque."""
        taille = local.stat().st_size
        partiel = f"/var/tmp/{nom}.part"
        client = self._connecter()
        try:
            etapes = {"suivante": 10}

            def progression(envoye: int, _total: int) -> None:
                if envoye * 100 >= etapes["suivante"] * taille:
                    afficher(f"    {etapes['suivante']} %")
                    etapes["suivante"] += 10

            with client.open_sftp() as sftp:
                sftp.put(str(local), partiel, callback=progression)
            if sha256:
                vue = self._commande(client, f"sha256sum {partiel}", delai=1800).split()[0].lower()
                if vue != sha256.lower():
                    self._commande(client, f"rm -f {partiel}")
                    raise ErreurProxmox(f"{nom} : empreinte différente après copie sur l'hôte ({vue[:16]}...).")
                afficher("    empreinte SHA-256 identique sur l'hôte")
            # mv et non install : même système de fichiers, donc aucune seconde copie de plusieurs Go
            self._commande(client, f"sudo chown root:root {partiel} && sudo chmod 644 {partiel} && "
                                   f"sudo mv {partiel} /var/lib/vz/template/iso/{nom}")
        finally:
            client.close()

    def deposer_snippet(self, nom: str, contenu: str) -> None:
        client = self._connecter()
        try:
            with client.open_sftp() as sftp, sftp.open(f"/tmp/{nom}", "w") as fichier:
                fichier.write(contenu)
            self._commande(client, f"sudo install -D -m 644 /tmp/{nom} /var/lib/vz/snippets/{nom} && rm -f /tmp/{nom}")
        finally:
            client.close()

    def capturer_ecran(self, vmid: int, destination) -> None:
        """Capture PNG de l'écran d'une VM (moniteur QEMU par la bibliothèque de Proxmox), rapatriée par SFTP."""
        distant = f"/tmp/forgewright-ecran-{vmid}.png"
        client = self._connecter()
        try:
            self._commande(client, "sudo perl -MPVE::QemuServer::Monitor=mon_cmd -e "
                                   f"'mon_cmd({int(vmid)}, \"screendump\", filename => \"{distant}\", format => \"png\")'"
                                   f" && sudo chmod 644 {distant}")
            with client.open_sftp() as sftp:
                sftp.get(distant, str(destination))
            self._commande(client, f"sudo rm -f {distant}")
        finally:
            client.close()

    def supprimer_snippet(self, nom: str) -> None:
        client = self._connecter()
        try:
            self._commande(client, f"sudo rm -f /var/lib/vz/snippets/{nom}")
        finally:
            client.close()


def _contenus_local(px: Proxmox, *voulus: str) -> None:
    contenus = set(px.requete("GET", "/storage/local").get("content", "").split(","))
    if not set(voulus) <= contenus:
        px.requete("PUT", "/storage/local", {"content": ",".join(sorted(contenus | set(voulus)))})


def figer_en_modele(px: Proxmox, noeud: str, vmid: int, delai: int = 300) -> None:
    """Passe la VM en modèle et attend la fin : Proxmox renomme alors son disque (vm-... devient base-...),
    et un clone lié lancé avant la fin échoue (« Linked clone feature is not supported »)."""
    upid = px.requete("POST", f"/nodes/{noeud}/qemu/{vmid}/template")
    if isinstance(upid, str) and upid.startswith("UPID:"):
        px.attendre_tache(noeud, upid, delai=delai)
    limite = horloge.secondes() + delai
    while int(px.machines(noeud).get(vmid, {}).get("template") or 0) != 1:
        if horloge.secondes() > limite:
            raise ErreurProxmox(f"La VM {vmid} n'est pas devenue un modèle après {delai // 60} min.")
        time.sleep(3)


def attendre_arret(px: Proxmox, noeud: str, vmid: int, delai: int = 1200) -> None:
    limite = horloge.secondes() + delai
    while px.requete("GET", f"/nodes/{noeud}/qemu/{vmid}/status/current").get("status") != "stopped":
        if horloge.secondes() > limite:
            raise ErreurProxmox(f"La VM {vmid} ne s'est pas arrêtée après {delai // 60} min (préparation bloquée ?).")
        time.sleep(10)


def creer_modele_debian(px: Proxmox, ouvrir, hote: HoteSSH, afficher=print) -> str:
    """Modèle Debian 13 : image cloud officielle (SHA-512 vérifiée), agent invité QEMU installé une fois avec
    Internet, cloud-init remis à zéro ; les clones se configurent ensuite sans Internet."""
    noeud = px.noeud()
    if ID_MODELE_DEBIAN in px.machines(noeud):
        afficher(f"  Modèle {ID_MODELE_DEBIAN} déjà présent")
        return noeud
    _contenus_local(px, "import", "snippets")
    images = {c["volid"] for c in px.requete("GET", f"/nodes/{noeud}/storage/local/content", {"content": "import"})}
    volume = f"local:import/{IMAGE_DEBIAN}"
    if volume not in images:
        afficher(f"  Téléchargement de {IMAGE_DEBIAN} par Proxmox (empreinte SHA-512 vérifiée)")
        upid = px.requete("POST", f"/nodes/{noeud}/storage/local/download-url", {
            "content": "import", "filename": IMAGE_DEBIAN, "url": URL_DEBIAN + IMAGE_DEBIAN,
            "checksum": sommes_debian(ouvrir), "checksum-algorithm": "sha512"})
        px.attendre_tache(noeud, upid, afficher=afficher)
    afficher(f"  Création de la VM {ID_MODELE_DEBIAN} ({NOM_MODELE_DEBIAN}) sur le stockage {STOCKAGE_VM}")
    hote.deposer_snippet(SNIPPET_MODELE, CLOUD_INIT_MODELE)
    try:
        px.attendre_tache(noeud, px.requete("POST", f"/nodes/{noeud}/qemu", {
            "vmid": ID_MODELE_DEBIAN, "name": NOM_MODELE_DEBIAN, "ostype": "l26", "memory": 1024, "cores": 1,
            "cpu": "host", "scsihw": "virtio-scsi-single", "scsi0": f"{STOCKAGE_VM}:0,import-from={volume}",
            "ide2": f"{STOCKAGE_VM}:cloudinit", "boot": "order=scsi0", "serial0": "socket", "vga": "serial0",
            "net0": "virtio,bridge=vmbr0", "ipconfig0": "ip=dhcp", "agent": "enabled=1",
            "cicustom": f"user=local:snippets/{SNIPPET_MODELE}",
            "description": "ForgeWright : Debian 13 cloud, agent invite QEMU, cloud-init"}), afficher=afficher)
        afficher("  Préparation (agent invité QEMU par Internet, puis arrêt) : quelques minutes")
        px.attendre_tache(noeud, px.requete("POST", f"/nodes/{noeud}/qemu/{ID_MODELE_DEBIAN}/status/start"))
        attendre_arret(px, noeud, ID_MODELE_DEBIAN)
        px.requete("PUT", f"/nodes/{noeud}/qemu/{ID_MODELE_DEBIAN}/config", {"delete": "cicustom"})
        figer_en_modele(px, noeud, ID_MODELE_DEBIAN)
    finally:
        hote.supprimer_snippet(SNIPPET_MODELE)
    return noeud


ZONE_ESSAI = (10, "10.99.10")  # VLAN et réseau de la zone d'essai sur vmbr1 (isolée, sans Internet)


def essai_vm(px: Proxmox, mot_de_passe: str, garder: bool = False, afficher=print) -> str:
    """Deux clones liés dans une zone du pont vmbr1 (VLAN 10) : l'agent invité répond, cloud-init a appliqué
    l'adresse, et l'un joint l'autre (virtualisation imbriquée, VLAN, agent)."""
    noeud = px.noeud()
    vlan, reseau = ZONE_ESSAI
    machines = {9101: (f"{reseau}.1", "essai-debian-1"), 9102: (f"{reseau}.2", "essai-debian-2")}
    for vmid, (adresse, nom) in machines.items():
        if vmid in px.machines(noeud):
            _supprimer(px, noeud, vmid)
        afficher(f"  Clone lié {vmid} ({nom}) : zone VLAN {vlan} sur {PONT_LAB}, {adresse}/24")
        px.attendre_tache(noeud, px.requete("POST", f"/nodes/{noeud}/qemu/{ID_MODELE_DEBIAN}/clone",
                                            {"newid": vmid, "name": nom, "full": 0}))
        px.requete("PUT", f"/nodes/{noeud}/qemu/{vmid}/config", {
            "net0": f"virtio,bridge={PONT_LAB},tag={vlan}", "ipconfig0": f"ip={adresse}/24",
            "ciuser": "forgewright", "cipassword": mot_de_passe})
        px.attendre_tache(noeud, px.requete("POST", f"/nodes/{noeud}/qemu/{vmid}/status/start"))
    afficher("  Attente de l'agent invité des deux VM")
    for vmid in machines:
        attendre_agent(px, noeud, vmid)
    code, sortie, _ = executer(px, noeud, 9101, ["sh", "-c", ". /etc/os-release && echo $PRETTY_NAME"])
    systeme = sortie.strip() or "?"
    code_ip, sortie_ip, _ = executer(px, noeud, 9102, ["ip", "-4", "-br", "addr"])
    if f"{reseau}.2/24" not in sortie_ip:
        raise ErreurProxmox(f"cloud-init n'a pas appliqué l'adresse {reseau}.2 : {sortie_ip.strip()}")
    afficher(f"  {systeme} ; adresse {reseau}.2 appliquée par cloud-init")
    # ping, ou à défaut une connexion au port SSH de l'autre VM (bash) : l'image cloud n'a pas toujours ping
    code_ping, sortie_ping, _ = executer(px, noeud, 9101, ["bash", "-c", f"ping -c 3 -W 2 {reseau}.2 2>/dev/null || "
                                                           f"timeout 5 bash -c 'echo > /dev/tcp/{reseau}.2/22'"])
    if code_ping != 0:
        raise ErreurProxmox(f"essai-debian-1 ne joint pas essai-debian-2 dans le VLAN {vlan} : {sortie_ping.strip()}")
    resultat = f"{systeme}, agent invité OK, {reseau}.1 joint {reseau}.2 dans le VLAN {vlan}"
    if not garder:
        for vmid in machines:
            _supprimer(px, noeud, vmid)
        resultat += " ; VM d'essai supprimées"
    return resultat


def _supprimer(px: Proxmox, noeud: str, vmid: int) -> None:
    etat = px.requete("GET", f"/nodes/{noeud}/qemu/{vmid}/status/current")
    if etat.get("status") == "running":
        px.attendre_tache(noeud, px.requete("POST", f"/nodes/{noeud}/qemu/{vmid}/status/stop"))
    px.attendre_tache(noeud, px.requete("DELETE", f"/nodes/{noeud}/qemu/{vmid}"))
