"""Modèle OPNsense dans Proxmox VE.

Même démarche que sur VMware (constructeur.construire_opnsense) : l'installateur est piloté au clavier,
ici par l'API « sendkey » de Proxmox, avec une capture d'écran de chaque étape rapatriée dans les journaux
(par SSH, la console QEMU n'étant pas exposée par l'API). La préparation installe l'agent invité QEMU ;
la configuration de chaque clone arrive ensuite par un fichier déposé par l'agent.
"""

from __future__ import annotations

import time
from pathlib import Path

from forgewright import proxmox as pxm
from forgewright import horloge

ID_MODELE_OPNSENSE = 9010
NOM_MODELE_OPNSENSE = "modele-opnsense"
ID_ESSAI_OPNSENSE = 9110
GABARITS = Path(__file__).parent / "gabarits" / "opnsense" / "scripts"

# Caractère -> touche QEMU (clavier américain, celui de l'installateur et de la console d'OPNsense)
_SPECIAUX = {" ": "spc", "-": "minus", "=": "equal", "/": "slash", ".": "dot", ",": "comma", ";": "semicolon",
             "'": "apostrophe", "`": "grave_accent", "[": "bracket_left", "]": "bracket_right", "\\": "backslash",
             "!": "shift-1", "@": "shift-2", "#": "shift-3", "$": "shift-4", "%": "shift-5", "^": "shift-6",
             "&": "shift-7", "*": "shift-8", "(": "shift-9", ")": "shift-0", "_": "shift-minus", "+": "shift-equal",
             ":": "shift-semicolon", '"': "shift-apostrophe", "<": "shift-comma", ">": "shift-dot",
             "?": "shift-slash", "|": "shift-backslash", "{": "shift-bracket_left", "}": "shift-bracket_right",
             "~": "shift-grave_accent"}
TOUCHES = {"entree": "ret", "bas": "down", "haut": "up", "tab": "tab"}


def touche_qemu(caractere: str) -> str:
    if caractere.isascii() and caractere.isalpha():
        return f"shift-{caractere.lower()}" if caractere.isupper() else caractere
    if caractere.isascii() and caractere.isdigit():
        return caractere
    if caractere in _SPECIAUX:
        return _SPECIAUX[caractere]
    raise ValueError(f"caractère impossible à taper au clavier QEMU : {caractere!r}")


class Clavier:
    def __init__(self, px: pxm.Proxmox, noeud: str, vmid: int, hote, captures: Path):
        self.px, self.noeud, self.vmid, self.hote, self.captures = px, noeud, vmid, hote, captures
        self.numero = 0

    def touche(self, nom: str) -> None:
        self.px.requete("PUT", f"/nodes/{self.noeud}/qemu/{self.vmid}/sendkey", {"key": TOUCHES.get(nom, nom)})
        time.sleep(0.15)

    def texte(self, texte: str) -> None:
        for caractere in texte:
            self.touche(touche_qemu(caractere))

    def etape(self, nom: str, actions: list[tuple], attente: float = 3) -> None:
        """Joue les actions (« texte », « touche », « attente »), attend, puis capture l'écran obtenu."""
        for genre, valeur in actions:
            if genre == "texte":
                self.texte(valeur)
            elif genre == "touche":
                self.touche(valeur)
            else:
                time.sleep(valeur)
        time.sleep(attente)
        self.numero += 1
        try:
            self.hote.capturer_ecran(self.vmid, self.captures / f"{self.numero:02d}-{nom}.png")
        except Exception:  # noqa: BLE001 - une capture manquée ne doit pas arrêter la construction
            pass


def construire(px: pxm.Proxmox, hote, mot_de_passe: str, captures: Path, url_iso: str, empreinte_bz2: str,
               ip_serveur: str, afficher=print) -> None:
    """Installe OPNsense dans la VM 9010, la prépare (agent invité), en fait un modèle, puis l'essaie."""
    from forgewright import constructeur

    noeud = px.noeud()
    existante = px.machines(noeud).get(ID_MODELE_OPNSENSE)
    if existante and int(existante.get("template") or 0) == 1:
        afficher(f"  Modèle {ID_MODELE_OPNSENSE} déjà présent : essai d'un clone")
        essayer(px, afficher=afficher)
        return
    if existante:  # construction précédente interrompue : on repart de zéro
        afficher(f"  VM {ID_MODELE_OPNSENSE} d'une construction interrompue : supprimée")
        pxm._supprimer(px, noeud, ID_MODELE_OPNSENSE)
    captures.mkdir(parents=True, exist_ok=True)
    nom_iso = url_iso.rsplit("/", 1)[1].removesuffix(".bz2")
    isos = {c["volid"] for c in px.requete("GET", f"/nodes/{noeud}/storage/local/content", {"content": "iso"})}
    if f"local:iso/{nom_iso}" not in isos:
        afficher(f"  Téléchargement de {nom_iso} par Proxmox (empreinte SHA-256 de l'annonce officielle vérifiée, "
                 "décompression bzip2)")
        px.attendre_tache(noeud, px.requete("POST", f"/nodes/{noeud}/storage/local/download-url", {
            "content": "iso", "filename": nom_iso, "url": url_iso, "compression": "bz2",
            "checksum": empreinte_bz2, "checksum-algorithm": "sha256"}), delai=3600)

    # 3 Go pendant la construction (l'installateur l'exige), une seule carte sur vmbr0 (Internet pour pkg).
    afficher(f"  VM {ID_MODELE_OPNSENSE} ({NOM_MODELE_OPNSENSE}) : 2 vCPU, 3 Go, disque de 12 Go sur {pxm.STOCKAGE_VM}")
    px.attendre_tache(noeud, px.requete("POST", f"/nodes/{noeud}/qemu", {
        "vmid": ID_MODELE_OPNSENSE, "name": NOM_MODELE_OPNSENSE, "ostype": "other", "memory": 3072, "cores": 2,
        "cpu": "host", "scsihw": "virtio-scsi-single", "scsi0": f"{pxm.STOCKAGE_VM}:12",
        "ide2": f"local:iso/{nom_iso},media=cdrom", "boot": "order=ide2;scsi0", "net0": "virtio,bridge=vmbr0",
        "agent": "enabled=1", "description": "ForgeWright : OPNsense, agent invite QEMU"}))
    fichiers = {"/preparation.sh": (GABARITS / "preparation-proxmox.sh").read_bytes(),
                "/forgewright-premier-demarrage.py": (GABARITS / "forgewright-premier-demarrage.py").read_bytes()}
    serveur = constructeur.demarrer_serveur(ip_serveur, fichiers)
    url = f"http://{ip_serveur}:{serveur.server_port}"
    clavier = Clavier(px, noeud, ID_MODELE_OPNSENSE, hote, captures)
    try:
        afficher("  Démarrage du système d'installation (environ 2 minutes)")
        px.attendre_tache(noeud, px.requete("POST", f"/nodes/{noeud}/qemu/{ID_MODELE_OPNSENSE}/status/start"))
        time.sleep(150)
        # Écrans de l'installateur 26.7, relevés sur VMware : clavier -> tâche (ZFS, UFS juste dessous)
        # -> disque -> « Last Chance » (YES sélectionné) -> copie -> mot de passe root -> fin.
        clavier.etape("connexion-installateur", [("texte", "installer"), ("touche", "entree"), ("attente", 2),
                                                 ("texte", "opnsense"), ("touche", "entree")], attente=8)
        afficher("  Installateur : clavier, puis installation sur disque (UFS)")
        clavier.etape("menu-taches", [("touche", "entree")])
        clavier.etape("liste-disques", [("touche", "bas"), ("touche", "entree")], attente=5)
        # Sous Proxmox, le lecteur de CD (cd0) est listé avant le disque (da0) : une ligne plus bas.
        clavier.etape("derniere-chance", [("touche", "bas"), ("touche", "entree")], attente=5)
        clavier.etape("copie", [("touche", "entree")], attente=30)
        afficher("  Copie du système sur le disque (quelques minutes)")
        for minute in range(1, 6):
            time.sleep(60)
            clavier.etape(f"copie-{minute}min", [], attente=0)
        clavier.etape("mot-de-passe-root", [("touche", "entree"), ("attente", 2), ("texte", mot_de_passe),
                                            ("touche", "entree"), ("attente", 2), ("texte", mot_de_passe),
                                            ("touche", "entree")], attente=5)
        clavier.etape("terminer", [("touche", "bas"), ("touche", "entree")], attente=10)

        afficher("  Redémarrage sur le disque, sans le CD")
        px.attendre_tache(noeud, px.requete("POST", f"/nodes/{noeud}/qemu/{ID_MODELE_OPNSENSE}/status/stop"))
        px.requete("PUT", f"/nodes/{noeud}/qemu/{ID_MODELE_OPNSENSE}/config",
                   {"ide2": "none,media=cdrom", "boot": "order=scsi0"})
        px.attendre_tache(noeud, px.requete("POST", f"/nodes/{noeud}/qemu/{ID_MODELE_OPNSENSE}/status/start"))
        time.sleep(150)
        clavier.etape("connexion-root", [("texte", "root"), ("touche", "entree"), ("attente", 2),
                                         ("texte", mot_de_passe), ("touche", "entree")], attente=6)
        clavier.etape("shell", [("texte", "8"), ("touche", "entree")], attente=3)
        afficher("  Préparation (agent invité QEMU, configuration au premier démarrage)")
        clavier.etape("preparation", [
            ("texte", f"sh -c 'dhclient vtnet0; fetch -o /tmp/p.sh {url}/preparation.sh && env FORGEWRIGHT_URL={url} "
                      f"sh /tmp/p.sh > /tmp/p.log 2>&1; curl -s -T /tmp/p.log {url}/journal; "
                      "grep -q FORGEWRIGHT-OK /tmp/p.log && shutdown -p now'"),
            ("touche", "entree")], attente=10)
        limite = horloge.secondes() + 1800
        while "/journal" not in fichiers:
            if horloge.secondes() > limite:
                raise pxm.ErreurProxmox(f"La préparation d'OPNsense n'a pas répondu en 30 minutes (captures dans "
                                        f"{captures}).")
            time.sleep(10)
        journal = fichiers["/journal"].decode("utf-8", errors="replace")
        (captures / "preparation.log").write_text(journal, encoding="utf-8")
        for ligne in journal.splitlines():
            afficher("    " + ligne)
        if "FORGEWRIGHT-OK" not in journal:
            raise pxm.ErreurProxmox(f"Échec de la préparation d'OPNsense (journal ci-dessus, captures dans {captures}).")
    finally:
        serveur.shutdown()
    pxm.attendre_arret(px, noeud, ID_MODELE_OPNSENSE, delai=600)
    px.requete("PUT", f"/nodes/{noeud}/qemu/{ID_MODELE_OPNSENSE}/config", {"memory": 1024, "delete": "ide2"})
    pxm.figer_en_modele(px, noeud, ID_MODELE_OPNSENSE)
    afficher(f"  Modèle {ID_MODELE_OPNSENSE} figé ; essai d'un clone")
    essayer(px, afficher=afficher)


def essayer(px: pxm.Proxmox, afficher=print) -> str:
    """Clone lié du modèle : l'agent invité répond et le premier démarrage signale « pret »."""
    noeud = px.noeud()
    if ID_ESSAI_OPNSENSE in px.machines(noeud):
        pxm._supprimer(px, noeud, ID_ESSAI_OPNSENSE)
    px.attendre_tache(noeud, px.requete("POST", f"/nodes/{noeud}/qemu/{ID_MODELE_OPNSENSE}/clone",
                                        {"newid": ID_ESSAI_OPNSENSE, "name": "essai-opnsense", "full": 0}))
    try:
        px.attendre_tache(noeud, px.requete("POST", f"/nodes/{noeud}/qemu/{ID_ESSAI_OPNSENSE}/status/start"))
        pxm.attendre_agent(px, noeud, ID_ESSAI_OPNSENSE, delai=600)
        limite = horloge.secondes() + 300
        etat = ""
        while not etat:
            try:
                etat = pxm.lire_fichier(px, noeud, ID_ESSAI_OPNSENSE, "/var/db/forgewright/etat").strip()
            except pxm.ErreurProxmox:
                etat = ""
            if not etat and horloge.secondes() > limite:
                raise pxm.ErreurProxmox("Le clone d'essai OPNsense ne signale pas la fin de son premier démarrage.")
            time.sleep(5)
        if etat != "pret":
            raise pxm.ErreurProxmox(f"Premier démarrage du clone d'essai OPNsense en échec : {etat}")
        _, version, _ = pxm.executer(px, noeud, ID_ESSAI_OPNSENSE, ["opnsense-version"])
        resultat = f"{version.strip()}, agent invité OK, premier démarrage « pret »"
        afficher(f"  Essai : {resultat}")
        return resultat
    finally:
        pxm._supprimer(px, noeud, ID_ESSAI_OPNSENSE)
