# Après le redémarrage du contrôleur : DNS vers Internet par la passerelle (pare-feu).
param([string]$Passerelle)
$ErrorActionPreference = "Stop"
Start-Transcript -Path C:\ForgeWright\role-ad-apres.log -Force | Out-Null
try {
    Get-ADDomain | Out-Null
    Write-Output "==> Redirection DNS vers $Passerelle"
    Set-DnsServerForwarder -IPAddress $Passerelle -PassThru | Out-Null
    exit 0
} catch {
    Write-Output "ERREUR : $_"
    exit 1
} finally {
    Stop-Transcript | Out-Null
}
