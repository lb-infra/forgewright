import pytest
from cryptography import x509
from cryptography.hazmat.primitives.asymmetric import ec

from forgewright import pki


def test_ac_et_certificat_de_serveur():
    cle_ac, ac_pem = pki.creer_ac("essai", "essai.internal")
    ac = x509.load_pem_x509_certificate(ac_pem.encode())
    assert ac.extensions.get_extension_for_class(x509.BasicConstraints).value.ca
    contrainte = ac.extensions.get_extension_for_class(x509.NameConstraints)
    assert contrainte.critical and contrainte.value.permitted_subtrees == [x509.DNSName("essai.internal")]

    _, cert_pem = pki.emettre(cle_ac, ac_pem, ["glpi.essai.internal"])
    cert = x509.load_pem_x509_certificate(cert_pem.encode())
    assert cert.issuer == ac.subject
    noms = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(x509.DNSName)
    assert noms == ["glpi.essai.internal"]
    # Signature vérifiable avec la clé publique de l'AC.
    ac.public_key().verify(cert.signature, cert.tbs_certificate_bytes, ec.ECDSA(cert.signature_hash_algorithm))
    assert (cert.not_valid_after_utc - cert.not_valid_before_utc).days <= 398


def test_requete_https_verifie_le_certificat_avec_l_ac_du_lab(tmp_path):
    import socket
    import ssl
    import threading
    from forgewright import lab
    cle_ac, cert_ac = pki.creer_ac("essai", "essai.internal")
    cle, cert = pki.emettre(cle_ac, cert_ac, ["glpi.essai.internal"])
    (tmp_path / "ac.crt").write_text(cert_ac)
    (tmp_path / "web.crt").write_text(cert + cert_ac)
    (tmp_path / "web.key").write_text(cle)
    serveur = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    serveur.load_cert_chain(tmp_path / "web.crt", tmp_path / "web.key")
    ecoute = socket.create_server(("127.0.0.1", 0))
    port = ecoute.getsockname()[1]

    def servir(n):
        for _ in range(n):
            client, _ = ecoute.accept()
            try:
                with serveur.wrap_socket(client, server_side=True) as tls:
                    tls.recv(1024)
                    tls.sendall(b"HTTP/1.1 302 Found\r\nContent-Length: 0\r\n\r\n")
            except (ssl.SSLError, OSError):
                pass

    fil = threading.Thread(target=servir, args=(2,), daemon=True)
    fil.start()
    assert lab.requete_https("127.0.0.1", "glpi.essai.internal", tmp_path / "ac.crt", delai=5, port=port) == "302 Found"
    # Autre AC (ex. lab recréé) : certificat refusé, pas de faux positif.
    _, autre = pki.creer_ac("autre", "essai.internal")
    (tmp_path / "autre.crt").write_text(autre)
    resultat = lab.requete_https("127.0.0.1", "glpi.essai.internal", tmp_path / "autre.crt", delai=5, port=port)
    assert resultat.startswith("certificat refusé")
    fil.join(5)
    ecoute.close()
