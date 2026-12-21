#!/usr/local/bin/python3
"""Premier démarrage d'un clone OPNsense ForgeWright (crochet « early », avant la configuration).

ForgeWright transmet par guestinfo (VMware), par les propriétés invitées /ForgeWright/* (VirtualBox) ou par
/conf/forgewright/config.json déposé par l'agent invité (Proxmox) :
  forgewright.cartes  « MAC=zone=adresse/masque;... » (zone « wan » en DHCP)
  forgewright.lan     nom de la zone d'administration (interface LAN d'OPNsense)
  forgewright.nom     nom d'hôte, forgewright.domaine, forgewright.mdp (mot de passe root)
  forgewright.regles  politique de filtrage (« base » pour l'instant)
  forgewright.relais  « zone=serveur;... » : zones dont le serveur DHCP est dans une autre zone
  forgewright.publication « proxy|cible:port,... » : HTTP/HTTPS du WAN vers le reverse proxy
Rien n'est transmis (test du modèle) : la configuration d'usine est gardée.
"""
import signal
import subprocess
import sys
import traceback
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

CONFIG = Path("/conf/config.xml")
FAIT = Path("/var/db/forgewright/premier-demarrage.fait")  # contient la génération de configuration appliquée
JOURNAL = Path("/var/log/forgewright-premier-demarrage.log")


RPCTOOL = Path("/usr/local/bin/vmware-rpctool")
# VirtualBox : propriétés invitées /ForgeWright/<nom>, par VBoxControl des Guest Additions (greffon os-virtualbox).
VBOXCONTROL = Path("/usr/local/sbin/forgewright-vboxcontrol")
# Proxmox (et tout hyperviseur sans guestinfo) : ForgeWright dépose les mêmes valeurs dans un fichier JSON par
# l'agent invité QEMU, et relit l'état par le même chemin.
CONFIG_AGENT = Path("/conf/forgewright/config.json")
ETAT_AGENT = Path("/var/db/forgewright/etat")


def _valeurs_agent():
    import json
    try:
        return json.loads(CONFIG_AGENT.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def lire(nom):
    if CONFIG_AGENT.exists():
        return str(_valeurs_agent().get(nom, "")).strip()
    if RPCTOOL.exists():
        resultat = subprocess.run([str(RPCTOOL), f"info-get guestinfo.forgewright.{nom}"], capture_output=True,
                                  text=True)
        return resultat.stdout.strip() if resultat.returncode == 0 else ""
    if VBOXCONTROL.exists():
        resultat = subprocess.run([str(VBOXCONTROL), "--nologo", "guestproperty", "get", f"/ForgeWright/{nom}"],
                                  capture_output=True, text=True)
        for ligne in resultat.stdout.splitlines():
            if ligne.startswith("Value: "):
                return ligne[len("Value: "):].strip()
    return ""


def effacer_mdp():
    """Le mot de passe ne reste pas là où ForgeWright l'a déposé (guestinfo ou fichier de l'agent)."""
    if CONFIG_AGENT.exists():
        import json
        valeurs = _valeurs_agent()
        valeurs.pop("mdp", None)
        CONFIG_AGENT.write_text(json.dumps(valeurs), encoding="utf-8")
    elif RPCTOOL.exists():
        subprocess.run([str(RPCTOOL), "info-set guestinfo.forgewright.mdp "])
    elif VBOXCONTROL.exists():
        subprocess.run([str(VBOXCONTROL), "--nologo", "guestproperty", "delete", "/ForgeWright/mdp"])


def signaler(texte):
    ETAT_AGENT.parent.mkdir(parents=True, exist_ok=True)
    ETAT_AGENT.write_text(texte, encoding="utf-8")
    if RPCTOOL.exists():
        subprocess.run([str(RPCTOOL), f"info-set guestinfo.forgewright.etat {texte}"])
    elif VBOXCONTROL.exists():
        subprocess.run([str(VBOXCONTROL), "--nologo", "guestproperty", "set", "/ForgeWright/etat", texte])


def cartes_par_mac():
    """MAC -> nom d'interface FreeBSD (vmx0... sous VMware, vtnet0... sous Proxmox et VirtualBox)."""
    sortie = subprocess.run(["ifconfig", "-a", "ether"], capture_output=True, text=True).stdout
    noms, courant = {}, None
    for ligne in sortie.splitlines():
        if ligne and not ligne[0].isspace():
            courant = ligne.split(":")[0]
        elif "ether " in ligne and courant:
            noms[ligne.split("ether ")[1].split()[0].lower()] = courant
    return noms


def element(parent, nom, texte=None):
    enfant = parent.find(nom)
    if enfant is None:
        enfant = ET.SubElement(parent, nom)
    if texte is not None:
        enfant.text = texte
    return enfant


def marquer_fait():
    FAIT.parent.mkdir(parents=True, exist_ok=True)
    FAIT.write_text(lire("generation") or "1")


def regle(filtre, interface, description, destination=None, sauf=None, protocole=None, port=None):
    """Règle « pass » depuis le réseau de la zone.

    destination : nom de réseau OPNsense (« opt1 », « lanip »...) ; sauf : adresse
    exclue (« tout sauf 10.0.0.0/8 », c'est-à-dire Internet sans les autres zones).
    """
    r = ET.SubElement(filtre, "rule")
    element(r, "type", "pass")
    element(r, "interface", interface)
    element(r, "ipprotocol", "inet")
    element(r, "statetype", "keep state")
    element(r, "descr", description)
    if protocole:
        element(r, "protocol", protocole)
    element(element(r, "source"), "network", interface)
    cible = element(r, "destination")
    if sauf:
        element(cible, "address", sauf)
        element(cible, "not", "1")
    elif destination:
        element(cible, "network", destination)
    else:
        element(cible, "any")
    if port:
        element(cible, "port", port)


def zone_de(adresse, noms_internes, adresses):
    """Zone dont le réseau /24 contient l'adresse."""
    return next(z for z, i in noms_internes.items()
                if i != "wan" and adresse.startswith(".".join(adresses[z].split(".")[:3]) + "."))


def main():
    cartes = lire("cartes")
    if not cartes:
        FAIT.parent.mkdir(parents=True, exist_ok=True)
        marquer_fait()
        signaler("pret")
        return
    arbre = ET.parse(CONFIG)
    racine = arbre.getroot()
    macs = cartes_par_mac()
    zone_lan = lire("lan")
    interfaces = racine.find("interfaces")
    for enfant in list(interfaces):
        interfaces.remove(enfant)

    noms_internes = {}
    adresses = {}
    numero = 1
    for entree in cartes.split(";"):
        mac, zone, adresse = entree.split("=")
        carte = macs[mac.lower()]
        if zone == "wan":
            interne = "wan"
        elif zone == zone_lan:
            interne = "lan"
        else:
            interne = f"opt{numero}"
            numero += 1
        noms_internes[zone] = interne
        adresses[zone] = adresse
        bloc = element(interfaces, interne)
        element(bloc, "enable", "1")
        element(bloc, "if", carte)
        element(bloc, "descr", zone.upper())
        if adresse == "dhcp":
            # WAN sur le NAT de VMware : adresse privée, donc pas de blocage des réseaux privés.
            element(bloc, "ipaddr", "dhcp")
        else:
            ip, masque = adresse.split("/")
            element(bloc, "ipaddr", ip)
            element(bloc, "subnet", masque)

    systeme = racine.find("system")
    if lire("nom"):
        element(systeme, "hostname", lire("nom").lower())
    if lire("domaine"):
        element(systeme, "domain", lire("domaine"))

    # Politique « base », refus par défaut (tout ce qui n'est pas autorisé est bloqué) :
    # - chaque zone joint sa passerelle (ping, DNS) et Internet, mais pas les autres zones ;
    # - l'administration joint toutes les zones ;
    # - les clients joignent les serveurs.
    # Toutes les zones du lab sont dans 10.0.0.0/8 : « Internet » = tout sauf ce réseau.
    filtre = racine.find("filter")
    for ancienne in filtre.findall("rule"):
        filtre.remove(ancienne)
    for zone, interne in noms_internes.items():
        if interne == "wan":
            continue
        regle(filtre, interne, f"ForgeWright : {zone}, ping de la passerelle", destination=f"{interne}ip", protocole="icmp")
        regle(filtre, interne, f"ForgeWright : {zone}, DNS de la passerelle", destination=f"{interne}ip",
              protocole="tcp/udp", port="53")
        if interne == "lan":
            regle(filtre, interne, "ForgeWright : administration vers toutes les zones")
            continue
        regle(filtre, interne, f"ForgeWright : {zone} vers Internet", sauf="10.0.0.0/8")
        if zone == "clients" and "serveurs" in noms_internes:
            regle(filtre, interne, "ForgeWright : clients vers serveurs", destination=noms_internes["serveurs"])

    # Relais DHCP (modèle OPNsense/DHCRelay) : la zone n'a pas de serveur DHCP chez elle,
    # le pare-feu transmet les demandes au serveur, qui répond à l'adresse du pare-feu
    # dans la zone (port 67) : cette réponse arrive par la zone du serveur et doit être autorisée.
    relais = [r.split("=") for r in lire("relais").split(";") if r]
    if relais:
        racine_mvc = element(racine, "OPNsense")
        ancien = racine_mvc.find("DHCRelay")
        if ancien is not None:
            racine_mvc.remove(ancien)
        modele_relais = ET.SubElement(racine_mvc, "DHCRelay", {"version": "1.0.1"})
        destinations = {}
        for zone, serveur in relais:
            if serveur not in destinations:
                destinations[serveur] = str(uuid.uuid4())
                d = ET.SubElement(modele_relais, "destinations", {"uuid": destinations[serveur]})
                element(d, "name", f"DHCP-{serveur}")
                element(d, "server", serveur)
            r = ET.SubElement(modele_relais, "relays", {"uuid": str(uuid.uuid4())})
            element(r, "enabled", "1")
            element(r, "interface", noms_internes[zone])
            element(r, "destination", destinations[serveur])
            element(r, "agent_info", "0")
            zone_serveur = zone_de(serveur, noms_internes, adresses)
            r = ET.SubElement(filtre, "rule")
            element(r, "type", "pass")
            element(r, "interface", noms_internes[zone_serveur])
            element(r, "ipprotocol", "inet")
            element(r, "protocol", "udp")
            element(r, "descr", f"ForgeWright : réponses du serveur DHCP {serveur} au relais")
            element(element(r, "source"), "address", serveur)
            cible = element(r, "destination")
            element(cible, "network", "(self)")
            element(cible, "port", "67")

    # Publication web : redirection (Destination NAT, modèle monté sur /nat/rule) des ports
    # 80 et 443 de l'adresse WAN vers le reverse proxy, trafic autorisé par l'option « pass » ;
    # dans la zone du proxy, seul le flux du proxy vers chaque service publié est ouvert.
    publication = lire("publication")
    if publication:
        proxy, cibles = publication.split("|")
        nat = element(racine, "nat")
        for ancienne in nat.findall("rule"):
            nat.remove(ancienne)
        for numero, port in enumerate(("80", "443"), 1):
            r = ET.SubElement(nat, "rule", {"uuid": str(uuid.uuid4())})
            element(r, "sequence", str(numero))
            element(r, "interface", "wan")
            element(r, "ipprotocol", "inet")
            element(r, "protocol", "tcp")
            element(element(r, "source"), "network", "any")
            cible = element(r, "destination")
            element(cible, "network", "wanip")
            element(cible, "port", port)
            element(r, "target", proxy)
            element(r, "local-port", port)
            element(r, "pass", "pass")
            element(r, "descr", f"ForgeWright : publication web, port {port} vers le reverse proxy")
        zone_proxy = zone_de(proxy, noms_internes, adresses)
        for cible_port in [c for c in cibles.split(",") if c]:
            adresse_cible, port = cible_port.split(":")
            r = ET.SubElement(filtre, "rule")
            element(r, "type", "pass")
            element(r, "interface", noms_internes[zone_proxy])
            element(r, "ipprotocol", "inet")
            element(r, "protocol", "tcp")
            element(r, "descr", f"ForgeWright : reverse proxy vers {adresse_cible} (port {port})")
            element(element(r, "source"), "address", proxy)
            destination = element(r, "destination")
            element(destination, "address", adresse_cible)
            element(destination, "port", port)

    # Flux de service (moindre privilège) : seulement les ports dont un service a besoin, d'une machine
    # précise vers une autre, sur l'interface de la zone source. Ex. GLPI -> contrôleur de domaine, 636/tcp.
    for entree in [f for f in lire("flux").split(";") if f]:
        source, destination, protocole, port, motif = entree.split("|", 4)
        r = ET.SubElement(filtre, "rule")
        element(r, "type", "pass")
        element(r, "interface", noms_internes[zone_de(source, noms_internes, adresses)])
        element(r, "ipprotocol", "inet")
        element(r, "statetype", "keep state")
        element(r, "protocol", protocole)
        element(r, "descr", f"ForgeWright : {motif}"[:255])
        element(element(r, "source"), "address", source)
        cible = element(r, "destination")
        element(cible, "address", destination)
        element(cible, "port", port)

    mdp = lire("mdp")
    if mdp:
        empreinte = subprocess.run(["php", "-r", "echo password_hash($argv[1], PASSWORD_BCRYPT);", mdp],
                                   capture_output=True, text=True, check=True).stdout
        for utilisateur in systeme.findall("user"):
            if utilisateur.findtext("name") == "root":
                element(utilisateur, "password", empreinte)
        effacer_mdp()

    arbre.write(CONFIG, encoding="utf-8", xml_declaration=True)
    Path("/tmp/config.cache").unlink(missing_ok=True)
    FAIT.parent.mkdir(parents=True, exist_ok=True)
    marquer_fait()
    signaler("pret")


def secours(erreur):
    """Échec : trace écrite dans le journal, erreur signalée à ForgeWright (qui arrête d'attendre), et seul
    le mot de passe root du lab appliqué, pour permettre « forgewright lab diagnostic » par les VMware Tools."""
    with JOURNAL.open("a", encoding="utf-8") as journal:
        journal.write(traceback.format_exc())
    try:
        mdp = lire("mdp")
        if mdp:
            arbre = ET.parse(CONFIG)
            empreinte = subprocess.run(["php", "-r", "echo password_hash($argv[1], PASSWORD_BCRYPT);", mdp],
                                       capture_output=True, text=True, check=True).stdout
            for utilisateur in arbre.getroot().find("system").findall("user"):
                if utilisateur.findtext("name") == "root":
                    element(utilisateur, "password", empreinte)
            arbre.write(CONFIG, encoding="utf-8", xml_declaration=True)
            Path("/tmp/config.cache").unlink(missing_ok=True)
    finally:
        FAIT.parent.mkdir(parents=True, exist_ok=True)
        marquer_fait()  # pas de nouvel essai à chaque démarrage
        signaler(f"erreur {type(erreur).__name__}: {erreur}"[:200])


def trop_long(*_):
    raise TimeoutError("premier démarrage bloqué plus de 5 min")


if __name__ == "__main__":
    signal.signal(signal.SIGALRM, trop_long)
    signal.alarm(300)  # un blocage est signalé comme une erreur, jamais une attente muette
    try:
        main()
        signal.alarm(0)
    except Exception as exc:  # noqa: BLE001 - tout échec doit être signalé, jamais une attente muette
        secours(exc)
        sys.exit(1)
