#!/usr/local/bin/python3
"""Premier démarrage d'un clone OPNsense VForge (crochet « early », avant la configuration).

VForge transmet par guestinfo :
  vforge.cartes  « MAC=zone=adresse/masque;... » (zone « wan » en DHCP)
  vforge.lan     nom de la zone d'administration (interface LAN d'OPNsense)
  vforge.nom     nom d'hôte, vforge.domaine, vforge.mdp (mot de passe root)
  vforge.regles  politique de filtrage (« base » pour l'instant)
  vforge.relais  « zone=serveur;... » : zones dont le serveur DHCP est dans une autre zone
Rien n'est transmis (test du modèle) : la configuration d'usine est gardée.
"""
import subprocess
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

CONFIG = Path("/conf/config.xml")
FAIT = Path("/var/db/vforge/premier-demarrage.fait")


def lire(nom):
    resultat = subprocess.run(["/usr/local/bin/vmware-rpctool", f"info-get guestinfo.vforge.{nom}"],
                              capture_output=True, text=True)
    return resultat.stdout.strip() if resultat.returncode == 0 else ""


def signaler(texte):
    subprocess.run(["/usr/local/bin/vmware-rpctool", f"info-set guestinfo.vforge.etat {texte}"])


def cartes_par_mac():
    """MAC -> nom d'interface FreeBSD (vmx0, vmx1...)."""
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


def main():
    cartes = lire("cartes")
    if not cartes:
        FAIT.parent.mkdir(parents=True, exist_ok=True)
        FAIT.touch()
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
        regle(filtre, interne, f"VForge : {zone}, ping de la passerelle", destination=f"{interne}ip", protocole="icmp")
        regle(filtre, interne, f"VForge : {zone}, DNS de la passerelle", destination=f"{interne}ip",
              protocole="tcp/udp", port="53")
        if interne == "lan":
            regle(filtre, interne, "VForge : administration vers toutes les zones")
            continue
        regle(filtre, interne, f"VForge : {zone} vers Internet", sauf="10.0.0.0/8")
        if zone == "clients" and "serveurs" in noms_internes:
            regle(filtre, interne, "VForge : clients vers serveurs", destination=noms_internes["serveurs"])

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
            zone_serveur = next(z for z, i in noms_internes.items()
                                if i != "wan" and serveur.startswith(".".join(adresses[z].split(".")[:3]) + "."))
            r = ET.SubElement(filtre, "rule")
            element(r, "type", "pass")
            element(r, "interface", noms_internes[zone_serveur])
            element(r, "ipprotocol", "inet")
            element(r, "protocol", "udp")
            element(r, "descr", f"VForge : réponses du serveur DHCP {serveur} au relais")
            element(element(r, "source"), "address", serveur)
            cible = element(r, "destination")
            element(cible, "network", "(self)")
            element(cible, "port", "67")

    mdp = lire("mdp")
    if mdp:
        empreinte = subprocess.run(["php", "-r", "echo password_hash($argv[1], PASSWORD_BCRYPT);", mdp],
                                   capture_output=True, text=True, check=True).stdout
        for utilisateur in systeme.findall("user"):
            if utilisateur.findtext("name") == "root":
                element(utilisateur, "password", empreinte)
        subprocess.run(["/usr/local/bin/vmware-rpctool", "info-set guestinfo.vforge.mdp "])

    arbre.write(CONFIG, encoding="utf-8", xml_declaration=True)
    Path("/tmp/config.cache").unlink(missing_ok=True)
    FAIT.parent.mkdir(parents=True, exist_ok=True)
    FAIT.touch()
    signaler("pret")


if __name__ == "__main__":
    main()
