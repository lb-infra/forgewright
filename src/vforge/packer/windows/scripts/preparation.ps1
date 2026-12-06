# Préparation du modèle Windows Server 2025 VForge (lancé par Packer en WinRM).
# 1. SSH par clé (OpenSSH, intégré à Windows Server 2025)
# 2. Script de premier démarrage des clones (lit sa configuration dans guestinfo)
# 3. Script de scellement (lancé par Packer juste avant l'arrêt)
$ErrorActionPreference = "Stop"
New-Item -ItemType Directory -Force C:\VForge | Out-Null

Write-Output "==> Serveur OpenSSH"
$capacite = Get-WindowsCapability -Online -Name "OpenSSH.Server*" | Select-Object -First 1
if ($capacite.State -ne "Installed") { Add-WindowsCapability -Online -Name $capacite.Name | Out-Null }
Set-Service sshd -StartupType Automatic
Start-Service sshd
if (-not (Get-NetFirewallRule -Name "OpenSSH-Server-In-TCP" -ErrorAction SilentlyContinue)) {
    New-NetFirewallRule -Name "OpenSSH-Server-In-TCP" -DisplayName "OpenSSH Server (sshd)" `
        -Direction Inbound -Protocol TCP -LocalPort 22 -Action Allow | Out-Null
}
# La règle livrée avec Windows peut être désactivée ou limitée à un profil réseau :
# après sysprep, le réseau d'un clone repart en profil Public.
Set-NetFirewallRule -Name "OpenSSH-Server-In-TCP" -Enabled True -Profile Any
New-ItemProperty -Path "HKLM:\SOFTWARE\OpenSSH" -Name DefaultShell -PropertyType String -Force `
    -Value "C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe" | Out-Null

Write-Output "==> Clé SSH de VForge (compte $env:VFORGE_ADMIN)"
# Les membres du groupe Administrateurs utilisent administrators_authorized_keys,
# dont les droits doivent être limités à SYSTEM et aux administrateurs (SID).
$cles = "C:\ProgramData\ssh\administrators_authorized_keys"
Set-Content -Path $cles -Value $env:VFORGE_CLE_SSH -Encoding ascii
icacls $cles /inheritance:r /grant "*S-1-5-18:F" /grant "*S-1-5-32-544:F" | Out-Null

Write-Output "==> Script de premier démarrage des clones"
New-Item -ItemType Directory -Force C:\Windows\Setup\Scripts | Out-Null
Set-Content -Path C:\Windows\Setup\Scripts\SetupComplete.cmd -Encoding ascii -Value `
    "powershell -NoProfile -ExecutionPolicy Bypass -File C:\VForge\premier-demarrage.ps1"
Set-Content -Path C:\VForge\premier-demarrage.ps1 -Encoding utf8 -Value @'
# Premier démarrage d'un clone VForge (lancé par SetupComplete.cmd, en SYSTEM).
# VForge peut transmettre un mot de passe et un nom par les variables VMware
# guestinfo.vforge.mdp et guestinfo.vforge.nom ; elles sont effacées après lecture.
$journal = "C:\VForge\premier-demarrage.log"
$rpc = "C:\Program Files\VMware\VMware Tools\rpctool.exe"
function Lire($nom) {
    $valeur = & $rpc "info-get guestinfo.vforge.$nom" 2>$null
    if ($LASTEXITCODE -eq 0 -and $valeur) { & $rpc "info-set guestinfo.vforge.$nom " | Out-Null; return $valeur }
    return $null
}
"$(Get-Date -Format s) premier démarrage" | Out-File $journal -Append
Remove-Item C:\Windows\System32\Sysprep\vforge-unattend.xml -Force -ErrorAction SilentlyContinue
if (-not (Test-Path C:\ProgramData\ssh\ssh_host_ed25519_key)) {
    Push-Location C:\ProgramData\ssh
    & C:\Windows\System32\OpenSSH\ssh-keygen.exe -A
    Pop-Location
    Restart-Service sshd
    "clés d'hôte SSH générées" | Out-File $journal -Append
}
$admin = (Get-LocalUser | Where-Object { $_.SID -like "S-1-5-21-*-500" }).Name
$mdp = Lire "mdp"
if ($mdp) {
    Set-LocalUser -Name $admin -Password (ConvertTo-SecureString $mdp -AsPlainText -Force)
    "mot de passe de $admin défini" | Out-File $journal -Append
}
$nom = Lire "nom"
if ($nom) {
    Rename-Computer -NewName $nom -Force
    "nom défini : $nom (redémarrage)" | Out-File $journal -Append
    shutdown /r /t 10 /c "VForge : nouveau nom de machine"
}
'@

Write-Output "==> Script de scellement"
$oobeClient = ""
if ($env:VFORGE_CLIENT -eq "true") {
    $oobeClient = "<HideLocalAccountScreen>true</HideLocalAccountScreen><HideOEMRegistrationScreen>true</HideOEMRegistrationScreen>"
}
$scellement = @'
# Scelle le modèle : WinRM refermé, SSH par clé seulement, puis sysprep.
# Le mot de passe administrateur posé par sysprep est aléatoire et jamais
# enregistré : les clones reçoivent le leur par guestinfo, sinon seule la clé
# SSH de VForge permet de s'y connecter.
$ErrorActionPreference = "Stop"
function Etape($texte) { "$(Get-Date -Format HH:mm:ss) $texte" | Out-File C:\VForge\scellement.log -Append -Encoding utf8 }
Etape "début du scellement"
schtasks /delete /tn VForgeScellement /f | Out-Null
Etape "fermeture de WinRM"
Remove-NetFirewallRule -Name "VForge-WinRM-Construction" -ErrorAction SilentlyContinue
Set-Item WSMan:\localhost\Service\AllowUnencrypted -Value $false
Set-Item WSMan:\localhost\Service\Auth\Basic -Value $false
Etape "configuration SSH"
$config = "C:\ProgramData\ssh\sshd_config"
$texte = Get-Content $config -Raw
foreach ($option in "PasswordAuthentication", "KbdInteractiveAuthentication") {
    $texte = $texte -replace "(?m)^#?\s*$option\s+\w+", "$option no"
    if ($texte -notmatch "(?m)^$option no") { $texte = "$option no`r`n" + $texte }
}
Set-Content -Path $config -Value $texte -Encoding ascii
# Clés d'hôte SSH : régénérées au premier démarrage de chaque clone.
Etape "suppression des clés d'hôte SSH"
Remove-Item C:\ProgramData\ssh\ssh_host_* -Force -ErrorAction SilentlyContinue
$alphabet = [char[]]"abcdefghijkmnopqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789-_!@#%+="
$aleatoire = -join (1..32 | ForEach-Object { $alphabet | Get-Random })
$reponses = @"
<?xml version="1.0" encoding="utf-8"?>
<unattend xmlns="urn:schemas-microsoft-com:unattend">
  <settings pass="oobeSystem">
    <component name="Microsoft-Windows-International-Core" processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS">
      <InputLocale>040c:0000040c</InputLocale><SystemLocale>fr-FR</SystemLocale><UILanguage>fr-FR</UILanguage><UserLocale>fr-FR</UserLocale>
    </component>
    <component name="Microsoft-Windows-Shell-Setup" processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS">
      <OOBE><HideEULAPage>true</HideEULAPage><HideOnlineAccountScreens>true</HideOnlineAccountScreens><HideWirelessSetupInOOBE>true</HideWirelessSetupInOOBE>__OOBE_CLIENT__<ProtectYourPC>3</ProtectYourPC></OOBE>
      <UserAccounts><AdministratorPassword><Value>$aleatoire</Value><PlainText>true</PlainText></AdministratorPassword></UserAccounts>
      <TimeZone>Romance Standard Time</TimeZone>
    </component>
  </settings>
</unattend>
"@
# Poste client : sysprep refuse de généraliser si une application du Store a été
# installée ou mise à jour pour un seul utilisateur sans être provisionnée.
Etape "nettoyage des applications (poste client)"
if ("__CLIENT__" -eq "true" -and (Get-Command Get-AppxPackage -ErrorAction SilentlyContinue)) {
    try {
        $provisionnees = (Get-AppxProvisionedPackage -Online).PackageName
        Get-AppxPackage -AllUsers | Where-Object { $_.PackageFullName -notin $provisionnees -and -not $_.IsFramework -and $_.SignatureKind -eq "Store" } |
            ForEach-Object { Remove-AppxPackage -Package $_.PackageFullName -AllUsers -ErrorAction SilentlyContinue }
    } catch { }
}
$fichier = "C:\Windows\System32\Sysprep\vforge-unattend.xml"
Set-Content -Path $fichier -Value $reponses -Encoding utf8
Remove-Item C:\VForge\scellement.ps1 -Force
Etape "lancement de sysprep"
& C:\Windows\System32\Sysprep\sysprep.exe /generalize /oobe /shutdown /quiet /mode:vm "/unattend:$fichier"
'@
Set-Content -Path C:\VForge\scellement.ps1 -Encoding utf8 -Value ($scellement -replace "__OOBE_CLIENT__", $oobeClient -replace "__CLIENT__", $env:VFORGE_CLIENT)
Write-Output "==> Préparation terminée"
