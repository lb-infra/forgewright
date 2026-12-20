from pathlib import Path

from forgewright import constructeur, horloge


def test_horloge_avance():
    a = horloge.secondes()
    assert horloge.secondes() >= a


def test_capture_d_ecran_jamais_bloquante(tmp_path, monkeypatch):
    """Diagnostic seulement : sans destination rien n'est fait, et une console injoignable ne lève rien."""
    constructeur.capturer_ecran(5999, "secret", None)
    def injoignable(*_):
        raise OSError("console fermée")
    monkeypatch.setattr(constructeur, "ClientVNC", injoignable)
    constructeur.capturer_ecran(5999, "secret", tmp_path / "ecran.png")
    assert not (tmp_path / "ecran.png").exists()
