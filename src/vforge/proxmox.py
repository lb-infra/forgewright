"""Client de l'API de Proxmox VE (bibliothèque standard uniquement).

Authentification par jeton d'API (en-tête « PVEAPIToken »), jamais par mot de passe. Le certificat de Proxmox
est autosigné : au lieu de désactiver la vérification, VForge épingle son empreinte SHA-256 au premier contact
(confiance au premier usage) et refuse ensuite toute connexion dont le certificat a changé.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import ssl
import time
import urllib.parse

PORT = 8006
IMAGE_DEBIAN = "debian-13-genericcloud-amd64.qcow2"
URL_DEBIAN = "https://cloud.debian.org/images/cloud/trixie/latest/"
ID_MODELE_DEBIAN = 9000
STOCKAGE_VM = "vforge"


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
        corps = urllib.parse.urlencode({k: v for k, v in (donnees or {}).items() if v is not None}) if donnees else None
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
        limite = time.monotonic() + delai
        chemin = f"/nodes/{noeud}/tasks/{urllib.parse.quote(upid, safe='')}/status"
        while True:
            etat = self.requete("GET", chemin)
            if etat.get("status") == "stopped":
                if etat.get("exitstatus") != "OK":
                    raise ErreurProxmox(f"Tâche Proxmox en échec : {etat.get('exitstatus')} ({upid})")
                return
            if time.monotonic() > limite:
                raise ErreurProxmox(f"Tâche Proxmox trop longue ({delai // 60} min) : {upid}")
            time.sleep(3)

    def machines(self, noeud: str) -> dict[int, dict]:
        return {int(vm["vmid"]): vm for vm in self.requete("GET", f"/nodes/{noeud}/qemu")}

    def stockages(self, noeud: str) -> dict[str, dict]:
        return {s["storage"]: s for s in self.requete("GET", f"/nodes/{noeud}/storage")}


def sommes_debian(ouvrir) -> str:
    """Empreinte SHA-512 officielle de l'image cloud de Debian 13 (fichier SHA512SUMS du site Debian)."""
    with ouvrir(URL_DEBIAN + "SHA512SUMS") as reponse:
        for ligne in reponse.read().decode("utf-8").splitlines():
            somme, _, nom = ligne.partition("  ")
            if nom.strip() == IMAGE_DEBIAN:
                return somme
    raise ErreurProxmox(f"{IMAGE_DEBIAN} absent de SHA512SUMS sur {URL_DEBIAN}")


def creer_modele_debian(px: Proxmox, ouvrir, afficher=print) -> str:
    """Modèle Debian 13 dans Proxmox : image cloud officielle (empreinte vérifiée par Proxmox), cloud-init."""
    noeud = px.noeud()
    if ID_MODELE_DEBIAN in px.machines(noeud):
        afficher(f"  Modèle {ID_MODELE_DEBIAN} déjà présent")
        return noeud
    local = px.requete("GET", "/storage/local")
    contenus = set(local.get("content", "").split(","))
    if "import" not in contenus:
        px.requete("PUT", "/storage/local", {"content": ",".join(sorted(contenus | {"import"}))})
    images = {c["volid"] for c in px.requete("GET", f"/nodes/{noeud}/storage/local/content", {"content": "import"})}
    volume = f"local:import/{IMAGE_DEBIAN}"
    if volume not in images:
        afficher(f"  Téléchargement de {IMAGE_DEBIAN} par Proxmox (empreinte SHA-512 vérifiée)")
        upid = px.requete("POST", f"/nodes/{noeud}/storage/local/download-url", {
            "content": "import", "filename": IMAGE_DEBIAN, "url": URL_DEBIAN + IMAGE_DEBIAN,
            "checksum": sommes_debian(ouvrir), "checksum-algorithm": "sha512"})
        px.attendre_tache(noeud, upid, afficher=afficher)
    afficher(f"  Création du modèle {ID_MODELE_DEBIAN} (modele-debian13) sur le stockage {STOCKAGE_VM}")
    upid = px.requete("POST", f"/nodes/{noeud}/qemu", {
        "vmid": ID_MODELE_DEBIAN, "name": "modele-debian13", "ostype": "l26", "memory": 1024, "cores": 1,
        "scsihw": "virtio-scsi-single", "scsi0": f"{STOCKAGE_VM}:0,import-from={volume}",
        "ide2": f"{STOCKAGE_VM}:cloudinit", "boot": "order=scsi0", "serial0": "socket", "vga": "serial0",
        "net0": "virtio,bridge=vmbr0", "agent": "enabled=1"})
    px.attendre_tache(noeud, upid, afficher=afficher)
    px.requete("POST", f"/nodes/{noeud}/qemu/{ID_MODELE_DEBIAN}/template")
    return noeud


def essai_vm(px: Proxmox, mot_de_passe: str, garder: bool = False, afficher=print, attente: int = 90) -> str:
    """Clone lié du modèle, démarré : prouve que la virtualisation imbriquée (KVM) fonctionne."""
    noeud = px.noeud()
    vmid = 9100
    if vmid in px.machines(noeud):
        _supprimer(px, noeud, vmid)
    afficher(f"  Clone lié {vmid} (essai-debian) depuis le modèle {ID_MODELE_DEBIAN}")
    px.attendre_tache(noeud, px.requete("POST", f"/nodes/{noeud}/qemu/{ID_MODELE_DEBIAN}/clone",
                                        {"newid": vmid, "name": "essai-debian", "full": 0}))
    px.requete("PUT", f"/nodes/{noeud}/qemu/{vmid}/config",
               {"ciuser": "vforge", "cipassword": mot_de_passe, "ipconfig0": "ip=dhcp"})
    afficher("  Démarrage (KVM imbriqué)")
    px.attendre_tache(noeud, px.requete("POST", f"/nodes/{noeud}/qemu/{vmid}/status/start"))
    time.sleep(attente)
    etat = px.requete("GET", f"/nodes/{noeud}/qemu/{vmid}/status/current")
    if etat.get("status") != "running":
        raise ErreurProxmox(f"La VM d'essai ne tourne pas ({etat.get('status')}).")
    resultat = f"VM {vmid} en marche depuis {etat.get('uptime', 0)} s, {etat.get('cpus')} vCPU"
    if not garder:
        _supprimer(px, noeud, vmid)
        resultat += ", puis supprimée"
    return resultat


def _supprimer(px: Proxmox, noeud: str, vmid: int) -> None:
    etat = px.requete("GET", f"/nodes/{noeud}/qemu/{vmid}/status/current")
    if etat.get("status") == "running":
        px.attendre_tache(noeud, px.requete("POST", f"/nodes/{noeud}/qemu/{vmid}/status/stop"))
    px.attendre_tache(noeud, px.requete("DELETE", f"/nodes/{noeud}/qemu/{vmid}"))
