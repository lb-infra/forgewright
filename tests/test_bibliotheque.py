from pathlib import Path

from forgewright import bibliotheque as bib

EXISTANT = '''.encoding = "windows-1252"
vmlist1.config = "folder1"
vmlist1.Type = "2"
vmlist1.DisplayName = "VM Base"
vmlist1.ParentID = "0"
vmlist1.ItemID = "1"
vmlist1.SeqID = "0"
vmlist1.IsFavorite = "FALSE"
vmlist1.UUID = "folder:52 78 0d 9c ce 8c 3c a2-a4 0a c6 f9 72 b3 64 b5"
vmlist1.Expanded = "TRUE"
vmlist3.config = "C:\\Users\\Léo\\Documents\\Virtual Machines\\BASE Debian 13\\BASE Debian 13.vmx"
vmlist3.DisplayName = "BASE Debian 13"
vmlist3.ParentID = "1"
vmlist3.ItemID = "3"
vmlist3.SeqID = "0"
vmlist4.config = ""
vmlist2.config = "{labs}\\essai-web\\SRV-GLPI\\SRV-GLPI.vmx"
vmlist2.DisplayName = "SRV-GLPI"
vmlist2.ParentID = "0"
vmlist2.ItemID = "2"
vmlist2.SeqID = "4"
vmlist2.IsClone = "TRUE"
vmlist9.config = "{labs}\\ancien\\SRV-X\\SRV-X.vmx"
vmlist9.DisplayName = "SRV-X"
vmlist9.ParentID = "0"
index0.field0.name = "guest"
index0.id = "C:\\Users\\Léo\\Documents\\Virtual Machines\\BASE Debian 13\\BASE Debian 13.vmx"
index0.field.count = "1"
index1.field0.name = "guest"
index1.id = "{labs}\\ancien\\SRV-X\\SRV-X.vmx"
index1.field.count = "1"
index.count = "2"
'''


def _vmx(labs: Path, lab: str, nom: str) -> Path:
    vmx = labs / lab / nom / f"{nom}.vmx"
    vmx.parent.mkdir(parents=True, exist_ok=True)
    vmx.write_text('uuid.bios = "56 4d 01 02 03 04 05 06-07 08 09 0a 0b 0c 0d 0e"\n', encoding="utf-8")
    return vmx


def test_vm_des_labs_rangees_par_lab_le_reste_intact(tmp_path):
    labs = tmp_path / "labs"
    fichier = tmp_path / "inventory.vmls"
    fichier.write_bytes(EXISTANT.replace("{labs}", str(labs))
                        .replace("\n", "\r\n").encode("windows-1252"))
    glpi, bdd, fw = _vmx(labs, "essai-web", "SRV-GLPI"), _vmx(labs, "essai-web", "SRV-BDD"), _vmx(labs, "pve", "FW-01")
    bilan = bib.synchroniser({"essai-web": {"SRV-GLPI": glpi, "SRV-BDD": bdd}, "pve": {"FW-01": fw}}, labs,
                             fichier, ouvert=lambda: False)
    assert bilan["ajoutees"] == ["essai-web/SRV-BDD", "pve/FW-01"]
    assert bilan["deplacees"] == ["essai-web/SRV-GLPI"] and bilan["retirees"] == ["SRV-X"]

    texte = fichier.read_bytes().decode("windows-1252")
    biblio = bib.Bibliotheque(texte)
    racine = biblio.dossiers(0)
    assert set(racine) == {"VM Base", "ForgeWright"}
    forgewright = racine["ForgeWright"]
    assert set(biblio.dossiers(forgewright)) == {"essai-web", "pve"}
    assert biblio._champ(biblio.vm(glpi), "ParentID") == str(biblio.dossiers(forgewright)["essai-web"])
    assert biblio._champ(biblio.vm(bdd), "UUID") == "56 4d 01 02 03 04 05 06-07 08 09 0a 0b 0c 0d 0e"
    # Entrées de l'utilisateur intactes, entrée de lab disparue retirée (et son index), sauvegarde faite.
    assert 'vmlist3.DisplayName = "BASE Debian 13"' in texte and 'vmlist4.config = ""' in texte
    assert "SRV-X" not in texte and 'index.count = "1"' in texte and "\r\n" in texte
    assert (tmp_path / "inventory.vmls.forgewright.bak").exists()

    # Deuxième passage : rien à changer, fichier non réécrit.
    avant = fichier.read_bytes()
    bilan = bib.synchroniser({"essai-web": {"SRV-GLPI": glpi, "SRV-BDD": bdd}, "pve": {"FW-01": fw}}, labs,
                             fichier, ouvert=lambda: False)
    assert not (bilan["ajoutees"] or bilan["deplacees"] or bilan["retirees"])
    assert fichier.read_bytes() == avant

    # Lab détruit : ses entrées et son dossier disparaissent ; plus aucun lab : le dossier ForgeWright aussi.
    for vmx in (glpi, bdd):
        vmx.unlink()
    bib.synchroniser({"pve": {"FW-01": fw}}, labs, fichier, ouvert=lambda: False)
    biblio = bib.Bibliotheque(fichier.read_bytes().decode("windows-1252"))
    assert set(biblio.dossiers(biblio.dossiers(0)["ForgeWright"])) == {"pve"}
    fw.unlink()
    bib.synchroniser({}, labs, fichier, ouvert=lambda: False)
    biblio = bib.Bibliotheque(fichier.read_bytes().decode("windows-1252"))
    assert set(biblio.dossiers(0)) == {"VM Base"}


def test_rien_n_est_ecrit_quand_workstation_est_ouvert(tmp_path):
    fichier = tmp_path / "inventory.vmls"
    fichier.write_text('.encoding = "UTF-8"\n', encoding="utf-8")
    vmx = _vmx(tmp_path / "labs", "essai", "A")
    bilan = bib.synchroniser({"essai": {"A": vmx}}, tmp_path / "labs", fichier, ouvert=lambda: True)
    assert bilan["reporte"] and fichier.read_text(encoding="utf-8") == '.encoding = "UTF-8"\n'


def test_bibliotheque_absente_creee(tmp_path):
    fichier = tmp_path / "VMware" / "inventory.vmls"
    vmx = _vmx(tmp_path / "labs", "essai", "A")
    bib.synchroniser({"essai": {"A": vmx}}, tmp_path / "labs", fichier, ouvert=lambda: False)
    biblio = bib.Bibliotheque(fichier.read_text(encoding="windows-1252"))
    assert biblio.vm(vmx) is not None and "ForgeWright" in biblio.dossiers(0)


def test_dossier_de_l_ancien_nom_renomme(tmp_path):
    """Bibliothèque rangée par VForge 1.0.0 : le dossier « VForge » devient « ForgeWright », contenu gardé."""
    fichier = tmp_path / "inventory.vmls"
    vmx = _vmx(tmp_path / "labs", "essai", "A")
    fichier.write_text('.encoding = "windows-1252"\n'
                       'vmlist1.config = "folder1"\nvmlist1.Type = "2"\nvmlist1.DisplayName = "VForge"\n'
                       'vmlist1.ParentID = "0"\nvmlist1.ItemID = "1"\nvmlist1.SeqID = "0"\n'
                       'vmlist2.config = "folder2"\nvmlist2.Type = "2"\nvmlist2.DisplayName = "essai"\n'
                       'vmlist2.ParentID = "1"\nvmlist2.ItemID = "2"\nvmlist2.SeqID = "0"\n'
                       f'vmlist3.config = "{vmx}"\nvmlist3.DisplayName = "A"\nvmlist3.ParentID = "2"\n'
                       'vmlist3.ItemID = "3"\nvmlist3.SeqID = "0"\n', encoding="windows-1252")
    bilan = bib.synchroniser({"essai": {"A": vmx}}, tmp_path / "labs", fichier, ouvert=lambda: False)
    biblio = bib.Bibliotheque(fichier.read_text(encoding="windows-1252"))
    assert set(biblio.dossiers(0)) == {"ForgeWright"} and bilan["ajoutees"] == []
    assert biblio._champ(biblio.vm(vmx), "ParentID") == str(biblio.dossiers(biblio.dossiers(0)["ForgeWright"])["essai"])
