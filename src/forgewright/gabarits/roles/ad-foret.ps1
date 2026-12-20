# Rôle ad-foret : crée la forêt Active Directory et son DNS intégré.
# Le script programme lui-même le redémarrage ; ForgeWright attend ensuite que le domaine réponde.
param([string]$Domaine, [string]$Netbios, [string]$Mdp)
$ErrorActionPreference = "Stop"
Start-Transcript -Path C:\ForgeWright\role-ad-foret.log -Force | Out-Null
try {
    if ((Get-CimInstance Win32_ComputerSystem).DomainRole -ge 4) {
        Write-Output "Déjà contrôleur de domaine : rien à faire."
        exit 0
    }
    Write-Output "==> Installation du rôle AD DS"
    Install-WindowsFeature AD-Domain-Services -IncludeManagementTools | Out-Null
    Write-Output "==> Création de la forêt $Domaine ($Netbios)"
    Import-Module ADDSDeployment
    Install-ADDSForest -DomainName $Domaine -DomainNetbiosName $Netbios -InstallDns `
        -SafeModeAdministratorPassword (ConvertTo-SecureString $Mdp -AsPlainText -Force) `
        -NoRebootOnCompletion -Force | Out-Null
    # Redémarrage programmé par le script lui-même : juste après la promotion, Windows
    # n'accepte plus de nouvelle connexion de compte, ForgeWright ne pourrait pas le demander.
    Write-Output "==> Forêt créée, redémarrage dans 20 secondes"
    shutdown.exe /r /t 20 /c "ForgeWright : fin de la création de la forêt"
    exit 0
} catch {
    Write-Output "ERREUR : $_"
    exit 1
} finally {
    Stop-Transcript | Out-Null
}
