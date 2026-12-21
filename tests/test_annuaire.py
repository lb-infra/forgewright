from pathlib import Path

from forgewright import annuaire, plan
from forgewright.topologie import charger

EXEMPLES = Path(__file__).parent.parent / "src" / "forgewright" / "exemples"


def ecrire(tmp_path, texte):
    fichier = tmp_path / "u.csv"
    fichier.write_text(texte, encoding="utf-8-sig")
    return fichier


def test_exemple_et_identifiants():
    comptes, erreurs = annuaire.lire(EXEMPLES / "utilisateurs-essai.csv")
    assert erreurs == [] and len(comptes) == 7
    elodie = next(c for c in comptes if c.prenom == "Élodie")
    assert elodie.identifiant == "elodie.faure" and elodie.groupe_service == "GG_Ressources-humaines"
    thomas = next(c for c in comptes if c.nom == "Roux")
    assert thomas.groupes == ["GLPI-Admins", "GLPI-Techniciens"]


def test_homonymes_et_noms_composes(tmp_path):
    comptes, erreurs = annuaire.lire(ecrire(tmp_path, "prenom;nom;service\nJean-Luc;D'Arc de la Tour;IT\n"
                                                       "Jean-Luc;D'Arc de la Tour;IT\n"))
    assert erreurs == []
    assert [c.identifiant for c in comptes] == ["jean-luc.d-arc-de-la", "jean-luc.d-arc-de-l2"]
    assert all(len(c.identifiant) <= 20 for c in comptes)


def test_erreurs_avec_numero_de_ligne(tmp_path):
    _, erreurs = annuaire.lire(ecrire(tmp_path, "prenom;nom;service;fonction;groupes\n"
                                                "Ana;;IT;;\nBob;Lee;R&D, Labo;;\nEve;Kim;Service d'accueil;;\n"))
    assert any("ligne 2" in e and "obligatoires" in e for e in erreurs)
    assert any("ligne 3" in e and "interdit" in e for e in erreurs)
    assert any("ligne 4" in e and "apostrophe" in e for e in erreurs)
    _, erreurs = annuaire.lire(ecrire(tmp_path, "prenom;nom\nA;B\n"))
    assert "colonnes manquantes (service)" in erreurs[0]


def test_csv_windows_et_plan():
    topo, erreurs = charger(EXEMPLES / "essai-web.yml")
    assert erreurs == []
    p = plan.planifier(topo)
    assert len(p.comptes) == 7 and p.examen
    texte = annuaire.vers_csv_windows(p.comptes)
    assert texte.startswith("Identifiant;Prenom;Nom;Service;Fonction;GroupeService;Groupes\r\n")
    assert "thomas.roux;Thomas;Roux;Informatique;Responsable informatique;GG_Informatique;GLPI-Admins,GLPI-Techniciens" in texte
    assert any("Annuaire : 7 utilisateur(s)" in ligne for ligne in plan.decrire(p))
