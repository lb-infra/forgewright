# Ouvre WinRM le temps de la construction du modèle (refermé au scellement).
$ErrorActionPreference = "Stop"
Get-NetConnectionProfile | Set-NetConnectionProfile -NetworkCategory Private
Enable-PSRemoting -Force -SkipNetworkProfileCheck
Set-Item WSMan:\localhost\Service\AllowUnencrypted -Value $true
Set-Item WSMan:\localhost\Service\Auth\Basic -Value $true
New-NetFirewallRule -Name "VForge-WinRM-Construction" -DisplayName "VForge - WinRM (construction)" `
    -Direction Inbound -Protocol TCP -LocalPort 5985 -Action Allow | Out-Null
