# Procédure - Accueillir un nouvel arrivant dans l'Active Directory

## Objectif

Créer le compte de Julie Martin dans le service %service%, l'ajouter aux bons groupes et vérifier son profil dans GLPI.

## Notions

| Notion | Définition |
| --- | --- |
| Compte utilisateur | Identité d'une personne dans l'annuaire : identifiant (sAMAccountName), nom, mot de passe, attributs (fonction, service). |
| Unité d'organisation (OU) | Dossier de l'annuaire qui range les objets ; on y applique des GPO et des délégations. Ici : OU=%service%,OU=Utilisateurs,OU=%netbios%. |
| Groupe global | Regroupe des comptes d'un même rôle (GG_%service%, GLPI-Techniciens). On donne les droits aux groupes, jamais aux comptes : méthode AGDLP. |
| Changement du mot de passe à la première connexion | Le mot de passe initial est connu de l'administrateur : l'utilisateur doit le remplacer par un mot de passe que lui seul connaît. |
| Règles d'habilitation GLPI | GLPI lit les groupes du compte dans l'AD (LDAPS) et attribue le profil : GLPI-Techniciens donne le profil Technicien. |

## Schéma

```
 Console de %dc% (Windows Server Core)            SRV-GLPI
 +---------------------------------------+        +---------------------------+
 | OU=%netbios%                          |  LDAPS | GLPI                      |
 |  +- Utilisateurs                      | <------+ lit les groupes du compte |
 |  |   +- %service%                     |   636  | GLPI-Techniciens          |
 |  |       +- julie.martin   (A CREER)  |        |   = profil Technicien     |
 |  +- Groupes                           |        +---------------------------+
 |      +- GG_%service%   (A REJOINDRE)  |
 |      +- GLPI-Techniciens (A REJOINDRE)|
 +---------------------------------------+
```

## Mode opératoire

%dc% est un Windows Server **Core** : pas d'interface graphique, tout se fait en PowerShell. Ouvre sa console avec le bouton Écran, connecte-toi avec `%netbios%\Administrateur` et le mot de passe du lab, puis tape `powershell` si l'invite est `C:\>`.

### 1. Repérer l'OU et les groupes

**Console %dc%, PS C:\> - ⌨️ LIGNE PAR LIGNE**
```powershell
Get-ADOrganizationalUnit -Filter * | Select-Object Name, DistinguishedName
Get-ADGroup -Filter "Name -like 'GG_*' -or Name -like 'GLPI-*'" | Select-Object Name
```
`Get-ADOrganizationalUnit` liste les OU avec leur chemin complet (DistinguishedName) ; `Get-ADGroup` liste les groupes. Résultat attendu : l'OU %service% et les groupes GG_%service% et GLPI-Techniciens. Si GLPI-Techniciens n'existe pas, crée-le à l'étape 3.

### 2. Créer le compte

**Console %dc%, PS C:\> - ⌨️ LIGNE PAR LIGNE**
```powershell
New-ADUser -Name "Julie Martin" -GivenName "Julie" -Surname "Martin" -SamAccountName "julie.martin" -UserPrincipalName "julie.martin@%domaine%" -Title "Technicienne support" -Department "%service%" -Path "OU=%service%,OU=Utilisateurs,OU=%netbios%,%base_dn%" -AccountPassword (Read-Host -AsSecureString "Mot de passe initial") -ChangePasswordAtLogon $true -Enabled $true
```
Tape ensuite un mot de passe initial (12 caractères, majuscule, chiffre, caractère spécial), puis Entrée. `-Path` range le compte dans l'OU du service ; `-ChangePasswordAtLogon $true` impose le changement à la première connexion ; `Read-Host -AsSecureString` évite d'écrire le mot de passe en clair dans l'historique. Résultat attendu : aucun message.

### 3. Ajouter aux groupes

**Console %dc%, PS C:\> - ⌨️ LIGNE PAR LIGNE**
```powershell
if (-not (Get-ADGroup -Filter "Name -eq 'GLPI-Techniciens'")) { New-ADGroup -Name "GLPI-Techniciens" -GroupScope Global -GroupCategory Security -Path "OU=Groupes,OU=%netbios%,%base_dn%" }
Add-ADGroupMember -Identity "GG_%service%" -Members "julie.martin"
Add-ADGroupMember -Identity "GLPI-Techniciens" -Members "julie.martin"
Get-ADPrincipalGroupMembership julie.martin | Select-Object Name
```
Résultat attendu : la liste contient Utilisateurs du domaine, GG_%service% et GLPI-Techniciens.

### 4. Vérifier le compte

**Console %dc%, PS C:\> - ⌨️ LIGNE PAR LIGNE**
```powershell
Get-ADUser julie.martin -Properties Title, Department, pwdLastSet, Enabled | Select-Object Name, DistinguishedName, Title, Enabled, pwdLastSet
```
Résultat attendu : le chemin contient `OU=%service%`, Enabled = True et pwdLastSet = 0 (0 signifie « doit changer son mot de passe »).

### 5. Vérifier le profil dans GLPI

Piège : tant que le compte doit changer son mot de passe, l'AD refuse toute connexion LDAP (erreur 773). GLPI ne peut donc pas l'authentifier. Pour le test, on fixe un mot de passe, on teste, puis on remet l'obligation de changement.

**Console %dc%, PS C:\> - ⌨️ LIGNE PAR LIGNE**
```powershell
Set-ADAccountPassword julie.martin -Reset -NewPassword (Read-Host -AsSecureString "Mot de passe de test")
```
Tape ensuite un mot de passe de test. Puis :

**Console %dc%, PS C:\> - ⌨️ LIGNE PAR LIGNE**
```powershell
Set-ADUser julie.martin -ChangePasswordAtLogon $false
```
Connecte-toi à https://glpi.%domaine% avec `julie.martin` et le mot de passe de test : le menu des profils, en haut à droite, doit indiquer **Technician**. Déconnecte-toi, puis :

**Console %dc%, PS C:\> - ⌨️ LIGNE PAR LIGNE**
```powershell
Set-ADUser julie.martin -ChangePasswordAtLogon $true
```

## Méthode graphique

Sur un poste Windows avec les outils RSAT, ou sur un serveur avec interface graphique : **Utilisateurs et ordinateurs Active Directory** (dsa.msc) > clic droit sur l'OU %service% > Nouveau > Utilisateur ; cocher « L'utilisateur doit changer le mot de passe à la prochaine ouverture de session » ; onglet **Membre de** > Ajouter pour les groupes. Le **Centre d'administration Active Directory** (dsac.exe) fait de même et affiche l'équivalent PowerShell de chaque action en bas de la fenêtre (historique PowerShell) : pratique pour apprendre les commandes.

## Pièges

- Compte créé dans le conteneur par défaut `CN=Users` faute de `-Path` : il échappe aux GPO de l'OU.
- Droits donnés directement au compte au lieu du groupe : ingérable au départ de la personne.
- Test GLPI impossible tant que le changement de mot de passe est imposé (erreur LDAP 773) : voir l'étape 5.

## Pour l'oral

- **Pourquoi des groupes ?** Un départ ou un changement de poste se règle en retirant le compte d'un groupe, sans toucher aux droits.
- **Automatiser 50 arrivées ?** Un script PowerShell qui lit un fichier CSV des RH (`Import-Csv` puis `New-ADUser` en boucle) : c'est ce que fait ForgeWright pour l'annuaire du lab.
- **Le départ ?** Désactiver le compte le jour même (`Disable-ADAccount`), le déplacer dans une OU « Partants », le supprimer après la durée de conservation prévue.

## Documentation à rendre

Procédure de création d'un compte pour le support, et rapport de test : compte, OU, groupes, pwdLastSet = 0, profil GLPI vérifié.
