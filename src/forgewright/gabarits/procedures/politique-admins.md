# Procédure - Durcir les mots de passe des administrateurs (PSO)

## Objectif

Imposer aux membres du groupe Admins du domaine un mot de passe de 14 caractères minimum et un verrouillage après 5 essais, sans changer la règle des autres utilisateurs.

## Notions

| Notion | Définition |
| --- | --- |
| Stratégie de mot de passe du domaine | Définie dans la GPO Default Domain Policy : elle s'applique à tous les comptes du domaine. |
| PSO (stratégie de mot de passe affinée) | Objet de l'AD qui impose une autre règle à des utilisateurs ou à des groupes globaux précis. Elle remplace la stratégie du domaine pour eux. |
| Priorité (Precedence) | Si plusieurs PSO s'appliquent à un compte, la plus petite valeur gagne. |
| Stratégie résultante | La règle réellement appliquée à un compte : `Get-ADUserResultantPasswordPolicy`. |
| Seuil de verrouillage | Nombre d'échecs avant blocage du compte : protège contre les attaques par force brute. |

## Schéma

```
 Domaine %domaine%
 +-------------------------------------------------------------+
 | Default Domain Policy (GPO) : règle de TOUS les comptes     |
 |   -> ne pas la durcir : elle toucherait tout le monde        |
 |                                                             |
 |  PSO-Admins (A CREER)  ----s'applique à---->  groupe        |
 |  14 caractères, complexité,                  Admins du      |
 |  verrouillage après 5 essais                 domaine        |
 |                                              (SID ...-512)  |
 +-------------------------------------------------------------+
```

## Mode opératoire

Console de %dc% (`forgewright lab console <lab> %dc%`), compte `%netbios%\Administrateur`, puis `powershell`.

### 1. Constater la règle actuelle

**Console %dc%, PS C:\> - 📋 BLOC ENTIER**
```powershell
Get-ADDefaultDomainPasswordPolicy | Select-Object MinPasswordLength, ComplexityEnabled, LockoutThreshold
Get-ADFineGrainedPasswordPolicy -Filter * | Select-Object Name, Precedence, MinPasswordLength
```
Résultat attendu : la règle du domaine (par exemple 7 caractères), et aucune PSO, ou celles qui existent déjà.

### 2. Créer la PSO

**Console %dc%, PS C:\> - 📋 BLOC ENTIER**
```powershell
New-ADFineGrainedPasswordPolicy -Name "PSO-Admins" -Precedence 10 -MinPasswordLength 14 -ComplexityEnabled $true -PasswordHistoryCount 24 -MinPasswordAge "1.00:00:00" -MaxPasswordAge "180.00:00:00" -LockoutThreshold 5 -LockoutDuration "00:30:00" -LockoutObservationWindow "00:30:00" -ReversibleEncryptionEnabled $false
```
`-Precedence 10` : priorité ; `-PasswordHistoryCount 24` : interdit de réutiliser les 24 derniers mots de passe ; `-LockoutDuration` : durée du blocage (jours.heures:minutes:secondes) ; la fenêtre d'observation ne doit pas dépasser la durée de verrouillage. Résultat attendu : aucun message.

### 3. L'appliquer au groupe Admins du domaine

**Console %dc%, PS C:\> - 📋 BLOC ENTIER**
```powershell
$admins = Get-ADGroup -Identity "$((Get-ADDomain).DomainSID)-512"
$admins.Name
Add-ADFineGrainedPasswordPolicySubject -Identity "PSO-Admins" -Subjects $admins
```
On retrouve le groupe par son SID (identifiant de sécurité) qui finit toujours par -512, car son nom change selon la langue (« Admins du domaine » en français). Résultat attendu : le nom du groupe s'affiche, puis aucun message.

### 4. Vérifier

**Console %dc%, PS C:\> - 📋 BLOC ENTIER**
```powershell
Get-ADUserResultantPasswordPolicy Administrateur | Select-Object Name, MinPasswordLength, LockoutThreshold
Get-ADDefaultDomainPasswordPolicy | Select-Object MinPasswordLength
```
Résultat attendu : PSO-Admins, 14 et 5 pour l'administrateur ; la règle du domaine n'a pas changé.

## Méthode graphique

**Centre d'administration Active Directory** (dsac.exe, depuis un poste RSAT) : domaine > System > Password Settings Container > Nouveau > Paramètres de mot de passe ; renseigner les valeurs, puis « S'applique directement à » > Ajouter le groupe. La fenêtre « Historique de Windows PowerShell » en bas montre la commande équivalente.

## Pièges

- Durcir la Default Domain Policy : la règle s'applique alors à tous les salariés.
- Appliquer une PSO à une OU : impossible, une PSO ne vise que des utilisateurs ou des groupes globaux.
- Le compte Administrateur intégré (RID 500) n'est en pratique pas verrouillé pour ne pas bloquer l'accès de secours : le seuil protège surtout les autres comptes d'administration.
- La nouvelle longueur s'applique au prochain changement de mot de passe, pas aux mots de passe actuels.

## Pour l'oral

- **Pourquoi pas la GPO ?** Elle s'applique à tout le domaine ; la PSO cible un groupe : moindre contrainte pour les utilisateurs, plus de sécurité où le risque est le plus grand.
- **Vérifier ce qui s'applique ?** `Get-ADUserResultantPasswordPolicy`.
- **Autres protections des comptes d'administration :** comptes d'administration séparés des comptes de tous les jours, modèle en niveaux (tiering) de l'ANSSI, groupe Protected Users, LAPS pour les mots de passe des administrateurs locaux.

## Documentation à rendre

Note de changement : besoin (audit), paramètres choisis et leur justification, impact (aucun pour les utilisateurs), test réalisé avec sa capture.
