# Ouvre WinRM le temps de la construction du modèle (refermé au scellement).
$ErrorActionPreference = "Stop"
Get-NetConnectionProfile | Set-NetConnectionProfile -NetworkCategory Private
Enable-PSRemoting -Force -SkipNetworkProfileCheck
Set-Item WSMan:\localhost\Service\AllowUnencrypted -Value $true
Set-Item WSMan:\localhost\Service\Auth\Basic -Value $true
New-NetFirewallRule -Name "VForge-WinRM-Construction" -DisplayName "VForge - WinRM (construction)" `
    -Direction Inbound -Protocol TCP -LocalPort 5985 -Action Allow | Out-Null
# Pas de mises à jour automatiques des applications du Store pendant la
# construction : elles empêcheraient sysprep de généraliser un poste client.
New-Item -Path "HKLM:\SOFTWARE\Policies\Microsoft\WindowsStore" -Force | Out-Null
Set-ItemProperty -Path "HKLM:\SOFTWARE\Policies\Microsoft\WindowsStore" -Name AutoDownload -Value 2 -Type DWord
New-Item -Path "HKLM:\SOFTWARE\Policies\Microsoft\Windows\CloudContent" -Force | Out-Null
Set-ItemProperty -Path "HKLM:\SOFTWARE\Policies\Microsoft\Windows\CloudContent" -Name DisableWindowsConsumerFeatures -Value 1 -Type DWord
