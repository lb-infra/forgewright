# Compte de service dans l'AD (lecture de l'annuaire par une application, ex. GLPI).
# Droits minimaux : simple utilisateur du domaine, mot de passe sans expiration.
param([string]$Nom, [string]$Mdp, [string]$Description)
$ErrorActionPreference = "Stop"
Start-Transcript -Path C:\ForgeWright\role-compte-service.log -Force | Out-Null
try {
    $secret = ConvertTo-SecureString $Mdp -AsPlainText -Force
    $compte = Get-ADUser -Filter "SamAccountName -eq '$Nom'"
    if ($compte) {
        Set-ADAccountPassword -Identity $Nom -NewPassword $secret -Reset
        Write-Output "==> Compte de service $Nom déjà présent, mot de passe remis à jour"
    } else {
        New-ADUser -Name $Nom -SamAccountName $Nom -Description $Description -AccountPassword $secret `
            -Enabled $true -PasswordNeverExpires $true -CannotChangePassword $true
        Write-Output "==> Compte de service $Nom créé"
    }
    exit 0
} catch {
    Write-Output "ERREUR : $_"
    exit 1
} finally {
    Stop-Transcript | Out-Null
}
