"""Client VNC minimal pour taper la commande de démarrage d'une VM.

VMware Workstation peut exposer la console d'une VM en VNC (sur 127.0.0.1
seulement, avec un mot de passe aléatoire). ForgeWright s'en sert uniquement pour
envoyer quelques touches au tout premier démarrage (menu GRUB de Debian,
« appuyez sur une touche » de Windows). Protocole RFB 3.8, en pur Python.
"""

from __future__ import annotations

import socket
import struct
import time
import zlib
from pathlib import Path

from cryptography.hazmat.decrepit.ciphers.algorithms import TripleDES
from cryptography.hazmat.primitives.ciphers import Cipher, modes
from forgewright import horloge

TOUCHES = {"entree": 0xFF0D, "espace": 0x0020, "tab": 0xFF09, "echap": 0xFF1B,
           "gauche": 0xFF51, "haut": 0xFF52, "droite": 0xFF53, "bas": 0xFF54}
MAJ = 0xFFE1
AVEC_MAJ = set("ABCDEFGHIJKLMNOPQRSTUVWXYZ~!@#$%^&*()_+{}|:\"<>?")


class ErreurVNC(Exception):
    """Échec de connexion ou d'authentification VNC."""


def _cle_des(mot_de_passe: str) -> bytes:
    # Particularité VNC : les bits de chaque octet de la clé sont inversés.
    brut = mot_de_passe.encode("latin-1")[:8].ljust(8, b"\0")
    return bytes(int(f"{octet:08b}"[::-1], 2) for octet in brut)


def reponse_defi(mot_de_passe: str, defi: bytes) -> bytes:
    cle = _cle_des(mot_de_passe)
    chiffreur = Cipher(TripleDES(cle * 3), modes.ECB()).encryptor()
    return chiffreur.update(defi) + chiffreur.finalize()


class ClientVNC:
    def __init__(self, hote: str, port: int, mot_de_passe: str, delai: int = 60, intervalle: float = 0.1) -> None:
        self.intervalle = intervalle
        limite = horloge.secondes() + delai
        while True:
            try:
                self.prise = socket.create_connection((hote, port), timeout=10)
                break
            except OSError:
                if horloge.secondes() > limite:
                    raise ErreurVNC(f"Console VNC injoignable sur {hote}:{port}") from None
                time.sleep(1)
        self._negocier(mot_de_passe)

    def _lire(self, taille: int) -> bytes:
        donnees = b""
        while len(donnees) < taille:
            morceau = self.prise.recv(taille - len(donnees))
            if not morceau:
                raise ErreurVNC("Connexion VNC fermée par la VM")
            donnees += morceau
        return donnees

    def _negocier(self, mot_de_passe: str) -> None:
        self._lire(12)
        self.prise.sendall(b"RFB 003.008\n")
        nombre = self._lire(1)[0]
        if nombre == 0:
            raise ErreurVNC("La console VNC a refusé la connexion")
        types = self._lire(nombre)
        if 2 in types:
            self.prise.sendall(b"\x02")
            self.prise.sendall(reponse_defi(mot_de_passe, self._lire(16)))
        elif 1 in types:
            self.prise.sendall(b"\x01")
        else:
            raise ErreurVNC(f"Méthode d'authentification VNC non gérée : {list(types)}")
        if struct.unpack("!I", self._lire(4))[0] != 0:
            raise ErreurVNC("Mot de passe VNC refusé")
        self.prise.sendall(b"\x01")
        self.largeur, self.hauteur, _, longueur = struct.unpack("!HH16sI", self._lire(24))
        self._lire(longueur)

    def _touche(self, code: int, enfoncee: bool) -> None:
        # Une pause après chaque événement, comme Packer : la console VMware perd
        # des touches si l'appui et le relâchement arrivent au même instant.
        self.prise.sendall(struct.pack("!BBxxI", 4, 1 if enfoncee else 0, code))
        time.sleep(self.intervalle)

    def appuyer(self, nom: str) -> None:
        code = TOUCHES[nom]
        self._touche(code, True)
        self._touche(code, False)
        time.sleep(self.intervalle)

    def taper(self, texte: str) -> None:
        for caractere in texte:
            maj = caractere in AVEC_MAJ
            if maj:
                self._touche(MAJ, True)
            self._touche(ord(caractere), True)
            self._touche(ord(caractere), False)
            if maj:
                self._touche(MAJ, False)
            time.sleep(self.intervalle)

    def jouer(self, sequence: list[tuple[str, object]]) -> None:
        """Séquence d'actions : ("texte", "..."), ("touche", "entree"), ("attente", 3)."""
        for action, valeur in sequence:
            if action == "texte":
                self.taper(str(valeur))
            elif action == "touche":
                self.appuyer(str(valeur))
            elif action == "attente":
                time.sleep(float(valeur))

    def capturer(self, destination: Path) -> Path:
        """Enregistre une capture de l'écran de la VM en PNG (pour comprendre un blocage)."""
        # Format demandé : 32 bits, petit-boutiste, rouge/vert/bleu sur 8 bits (octets B, V, R, X).
        self.prise.sendall(struct.pack("!B3xBBBBHHHBBB3x", 0, 32, 24, 0, 1, 255, 255, 255, 16, 8, 0))
        self.prise.sendall(struct.pack("!BxHi", 2, 1, 0))  # encodage brut uniquement
        self.prise.sendall(struct.pack("!BBHHHH", 3, 0, 0, 0, self.largeur, self.hauteur))
        image = bytearray(self.largeur * self.hauteur * 3)
        while True:
            type_message = self._lire(1)[0]
            if type_message == 0:
                break
            if type_message == 2:  # sonnerie
                continue
            if type_message == 3:  # presse-papiers
                self._lire(3)
                self._lire(struct.unpack("!I", self._lire(4))[0])
                continue
            raise ErreurVNC(f"Message VNC inattendu ({type_message})")
        self._lire(1)
        for _ in range(struct.unpack("!H", self._lire(2))[0]):
            x, y, l, h, encodage = struct.unpack("!HHHHi", self._lire(12))
            if encodage != 0:
                raise ErreurVNC(f"Encodage VNC non géré ({encodage})")
            pixels = self._lire(l * h * 4)
            for ligne in range(h):
                debut = ((y + ligne) * self.largeur + x) * 3
                source = pixels[ligne * l * 4:(ligne + 1) * l * 4]
                rvb = bytearray(l * 3)
                rvb[0::3], rvb[1::3], rvb[2::3] = source[2::4], source[1::4], source[0::4]
                image[debut:debut + l * 3] = rvb
        destination.write_bytes(png(self.largeur, self.hauteur, bytes(image)))
        return destination

    def fermer(self) -> None:
        self.prise.close()


def png(largeur: int, hauteur: int, rvb: bytes) -> bytes:
    def bloc(nature: bytes, donnees: bytes) -> bytes:
        return struct.pack("!I", len(donnees)) + nature + donnees + struct.pack("!I", zlib.crc32(nature + donnees))
    pas = largeur * 3
    brut = b"".join(b"\0" + rvb[i * pas:(i + 1) * pas] for i in range(hauteur))
    return (b"\x89PNG\r\n\x1a\n" + bloc(b"IHDR", struct.pack("!IIBBBBB", largeur, hauteur, 8, 2, 0, 0, 0))
            + bloc(b"IDAT", zlib.compress(brut, 6)) + bloc(b"IEND", b""))
