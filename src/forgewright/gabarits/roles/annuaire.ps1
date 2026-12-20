# Annuaire du lab : OU, groupes et utilisateurs à partir du CSV préparé par ForgeWright.
#   OU=<Racine>
#     OU=Utilisateurs  -> une OU par service (OU=Informatique, OU=Comptabilité...)
#     OU=Groupes       -> GG_<Service> (groupe global de sécurité) et groupes supplémentaires
# Rejouable : ce qui existe déjà est conservé, les attributs et appartenances sont remis à jour.
# Mot de passe initial : celui du lab ; -Changer 1 impose son changement à la première connexion.
param([string]$Csv, [string]$Racine, [string]$Mdp, [int]$Changer = 0)
$ErrorActionPreference = "Stop"
Start-Transcript -Path C:\ForgeWright\role-annuaire.log -Force | Out-Null

function Assurer-OU([string]$Nom, [string]$Parent) {
    $dn = "OU=$Nom,$Parent"
    if (-not (Get-ADOrganizationalUnit -Filter "DistinguishedName -eq '$dn'" -ErrorAction SilentlyContinue)) {
        New-ADOrganizationalUnit -Name $Nom -Path $Parent -ProtectedFromAccidentalDeletion $true
        Write-Host "==> OU $Nom"
    }
    return $dn
}

function Assurer-Groupe([string]$Nom, [string]$Chemin) {
    if (-not (Get-ADGroup -Filter "SamAccountName -eq '$Nom'" -ErrorAction SilentlyContinue)) {
        New-ADGroup -Name $Nom -SamAccountName $Nom -GroupScope Global -GroupCategory Security -Path $Chemin
        Write-Host "==> Groupe $Nom"
    }
}

try {
    $domaine = Get-ADDomain
    $racineDn = Assurer-OU $Racine $domaine.DistinguishedName
    $ouUtilisateurs = Assurer-OU "Utilisateurs" $racineDn
    $ouGroupes = Assurer-OU "Groupes" $racineDn
    $secret = ConvertTo-SecureString $Mdp -AsPlainText -Force
    $crees = 0; $majs = 0
    foreach ($l in (Import-Csv -Path $Csv -Delimiter ";" -Encoding UTF8)) {
        $ouService = Assurer-OU $l.Service $ouUtilisateurs
        $groupes = @($l.GroupeService) + @($l.Groupes.Split(",") | Where-Object { $_ })
        foreach ($g in $groupes) { Assurer-Groupe $g $ouGroupes }
        $attributs = @{
            GivenName = $l.Prenom; Surname = $l.Nom.ToUpper(); DisplayName = "$($l.Prenom) $($l.Nom.ToUpper())"
            Department = $l.Service; UserPrincipalName = "$($l.Identifiant)@$($domaine.DNSRoot)"
        }
        if ($l.Fonction) { $attributs.Title = $l.Fonction }
        $compte = Get-ADUser -Filter "SamAccountName -eq '$($l.Identifiant)'" -ErrorAction SilentlyContinue
        if (-not $compte) {
            New-ADUser -Name "$($l.Prenom) $($l.Nom.ToUpper())" -SamAccountName $l.Identifiant -Path $ouService `
                -AccountPassword $secret -Enabled $true -ChangePasswordAtLogon ([bool]$Changer) @attributs
            $crees++
        } else {
            Set-ADUser -Identity $compte @attributs
            if ($compte.DistinguishedName -notlike "*,$ouService") { Move-ADObject -Identity $compte -TargetPath $ouService }
            $majs++
        }
        foreach ($g in $groupes) { Add-ADGroupMember -Identity $g -Members $l.Identifiant }
    }
    Write-Output "==> Utilisateurs : $crees créé(s), $majs mis à jour"
    exit 0
} catch {
    Write-Output "ERREUR : $_"
    exit 1
} finally {
    Remove-Item -Force $Csv -ErrorAction SilentlyContinue
    Stop-Transcript | Out-Null
}
