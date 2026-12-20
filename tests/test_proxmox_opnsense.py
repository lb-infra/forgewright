import pytest

from forgewright import proxmox_opnsense as po


def test_touches_qemu_du_clavier_americain():
    assert [po.touche_qemu(c) for c in "aL1!:/-' |"] == [
        "a", "shift-l", "1", "shift-1", "shift-semicolon", "slash", "minus", "apostrophe", "spc", "shift-backslash"]
    with pytest.raises(ValueError):
        po.touche_qemu("é")


def test_commande_de_preparation_tapable():
    # Tout ce que ForgeWright tape dans la console doit exister sur le clavier QEMU (pas d'accent, pas de caractère inconnu).
    url = "http://192.168.12.1:51234"
    commande = (f"sh -c 'dhclient vtnet0; fetch -o /tmp/p.sh {url}/preparation.sh && env FORGEWRIGHT_URL={url} "
                f"sh /tmp/p.sh > /tmp/p.log 2>&1; curl -s -T /tmp/p.log {url}/journal; "
                "grep -q FORGEWRIGHT-OK /tmp/p.log && shutdown -p now'")
    assert all(po.touche_qemu(c) for c in commande)
    assert all(po.touche_qemu(c) for c in "Essai-1234!")


def test_premier_demarrage_lit_le_fichier_de_l_agent(tmp_path, monkeypatch):
    import importlib.util
    spec = importlib.util.spec_from_file_location("pd", po.GABARITS / "forgewright-premier-demarrage.py")
    pd = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pd)
    config = tmp_path / "config.json"
    config.write_text('{"nom": "FW-01", "mdp": "Essai-1234!", "generation": "2"}', encoding="utf-8")
    monkeypatch.setattr(pd, "CONFIG_AGENT", config)
    monkeypatch.setattr(pd, "ETAT_AGENT", tmp_path / "etat")
    monkeypatch.setattr(pd, "RPCTOOL", tmp_path / "absent")
    assert pd.lire("nom") == "FW-01" and pd.lire("generation") == "2" and pd.lire("inconnu") == ""
    pd.effacer_mdp()
    assert pd.lire("mdp") == "" and pd.lire("nom") == "FW-01"   # le mot de passe ne reste pas sur le disque
    pd.signaler("pret")
    assert (tmp_path / "etat").read_text() == "pret"
