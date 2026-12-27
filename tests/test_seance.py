"""Séance : ce que l'utilisateur voit pendant que le point de départ est pris."""


def test_le_point_de_depart_compte_comme_une_etape(monkeypatch):
    from forgewright import cli, seance
    lignes = []
    monkeypatch.setattr(seance, "poser_depart", lambda *a, **k: a[3]("  SRV : instantané"))
    suivre = cli._avec_depart(lignes.append, True)
    suivre("[étape 4/4] Lab prêt")
    cli._apres_creation(None, "vmware", "essai", True, suivre)
    assert lignes == ["[étape 4/5] Lab prêt", "[étape 5/5] Point de départ : instantané des VM (quelques minutes)", "  SRV : instantané"]
    assert cli._avec_depart(lignes.append, False)("[étape 4/4] Lab prêt") is None and lignes[-1] == "[étape 4/4] Lab prêt"
