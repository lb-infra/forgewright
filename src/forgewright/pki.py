"""Autorité de certification d'un lab et certificats des services web.

Chaque lab a sa propre autorité (AC racine), générée par ForgeWright :
- clé privée gardée dans le coffre chiffré, jamais écrite en clair sur le disque de l'hôte ;
- contrainte de nom (RFC 5280, « Name Constraints ») limitée au domaine du lab : même
  approuvée sur le PC, elle ne peut pas servir à signer un certificat pour un autre site ;
- validité de 2 ans pour l'AC, 397 jours pour un certificat de serveur (plafond des
  navigateurs pour les certificats publics, repris ici par cohérence).
"""

from __future__ import annotations

import datetime

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

DUREE_AC = datetime.timedelta(days=730)
DUREE_SERVEUR = datetime.timedelta(days=397)


def _nom(commun: str, organisation: str = "ForgeWright") -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, organisation),
                      x509.NameAttribute(NameOID.COMMON_NAME, commun)])


def creer_ac(lab: str, domaine: str) -> tuple[str, str]:
    """Renvoie (clé privée PEM, certificat PEM) de l'AC du lab."""
    cle = ec.generate_private_key(ec.SECP256R1())
    maintenant = datetime.datetime.now(datetime.timezone.utc)
    nom = _nom(f"AC ForgeWright {lab}")
    certificat = (
        x509.CertificateBuilder()
        .subject_name(nom).issuer_name(nom)
        .public_key(cle.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(maintenant - datetime.timedelta(minutes=5))
        .not_valid_after(maintenant + DUREE_AC)
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(x509.KeyUsage(digital_signature=False, content_commitment=False, key_encipherment=False,
                                     data_encipherment=False, key_agreement=False, key_cert_sign=True,
                                     crl_sign=True, encipher_only=False, decipher_only=False), critical=True)
        .add_extension(x509.NameConstraints(permitted_subtrees=[x509.DNSName(domaine)], excluded_subtrees=None),
                       critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(cle.public_key()), critical=False)
        .sign(cle, hashes.SHA256())
    )
    return _pem_cle(cle), certificat.public_bytes(serialization.Encoding.PEM).decode("ascii")


def emettre(cle_ac_pem: str, certificat_ac_pem: str, noms: list[str], rsa_2048: bool = False) -> tuple[str, str]:
    """Certificat de serveur pour une liste de noms DNS. Renvoie (clé PEM, certificat PEM).

    rsa_2048 : clé RSA plutôt que courbe elliptique, pour les services Windows (LDAPS du contrôleur
    de domaine), où RSA reste la valeur sûre."""
    cle_ac = serialization.load_pem_private_key(cle_ac_pem.encode("ascii"), password=None)
    ac = x509.load_pem_x509_certificate(certificat_ac_pem.encode("ascii"))
    cle = rsa.generate_private_key(public_exponent=65537, key_size=2048) if rsa_2048 else ec.generate_private_key(ec.SECP256R1())
    maintenant = datetime.datetime.now(datetime.timezone.utc)
    certificat = (
        x509.CertificateBuilder()
        .subject_name(_nom(noms[0])).issuer_name(ac.subject)
        .public_key(cle.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(maintenant - datetime.timedelta(minutes=5))
        .not_valid_after(min(maintenant + DUREE_SERVEUR, ac.not_valid_after_utc))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=rsa_2048,
                                     data_encipherment=False, key_agreement=False, key_cert_sign=False,
                                     crl_sign=False, encipher_only=False, decipher_only=False), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(n) for n in noms]), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(cle_ac.public_key()), critical=False)
        .sign(cle_ac, hashes.SHA256())
    )
    return _pem_cle(cle), certificat.public_bytes(serialization.Encoding.PEM).decode("ascii")


def pfx(cle_pem: str, certificat_pem: str, certificat_ac_pem: str, mot_de_passe: str) -> bytes:
    """Clé et certificat au format PKCS#12 (.pfx) chiffré, pour l'import dans le magasin de Windows."""
    from cryptography.hazmat.primitives.serialization import pkcs12
    return pkcs12.serialize_key_and_certificates(
        b"forgewright", serialization.load_pem_private_key(cle_pem.encode("ascii"), password=None),
        x509.load_pem_x509_certificate(certificat_pem.encode("ascii")),
        [x509.load_pem_x509_certificate(certificat_ac_pem.encode("ascii"))],
        serialization.BestAvailableEncryption(mot_de_passe.encode("utf-8")))


def _pem_cle(cle) -> str:
    return cle.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption()).decode("ascii")
