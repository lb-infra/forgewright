# Préparation du modèle Windows Server 2025 ForgeWright (lancé par ForgeWright en SSH).
# 1. SSH par clé (OpenSSH, intégré à Windows Server 2025)
# 2. Script de premier démarrage des clones (configuration par guestinfo sous VMware,
#    par un fichier déposé par l'agent invité QEMU sous Proxmox)
# 3. Script de scellement (lancé par ForgeWright juste avant l'arrêt)
$ErrorActionPreference = "Stop"
New-Item -ItemType Directory -Force C:\ForgeWright | Out-Null
# Le dossier reçoit la configuration des clones (mot de passe compris, effacé après lecture) :
# accès réservé au système et aux administrateurs.
icacls C:\ForgeWright /inheritance:r /grant "*S-1-5-18:(OI)(CI)F" /grant "*S-1-5-32-544:(OI)(CI)F" | Out-Null
$hyperviseur = if ($env:FORGEWRIGHT_HYPERVISEUR) { $env:FORGEWRIGHT_HYPERVISEUR } else { "vmware" }
Set-Content -Path C:\ForgeWright\hyperviseur.txt -Value $hyperviseur -Encoding ascii

Write-Output "==> Serveur OpenSSH"
# Windows Server 2025 l'intègre ; sinon (Windows 11), paquet MSI officiel de
# Microsoft fourni par ForgeWright, plutôt qu'un téléchargement par Windows Update.
if (-not (Get-Service sshd -ErrorAction SilentlyContinue)) {
    Write-Output "    installation depuis le paquet MSI officiel"
    $p = Start-Process msiexec.exe -ArgumentList '/i C:\Windows\Temp\openssh.msi /qn /norestart' -Wait -PassThru
    if ($p.ExitCode -notin 0, 3010) { throw "Échec de l'installation d'OpenSSH (code $($p.ExitCode))." }
}
Remove-Item C:\Windows\Temp\openssh.msi -Force -ErrorAction SilentlyContinue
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

Write-Output "==> Clé SSH de ForgeWright (compte $env:FORGEWRIGHT_ADMIN)"
# Les membres du groupe Administrateurs utilisent administrators_authorized_keys,
# dont les droits doivent être limités à SYSTEM et aux administrateurs (SID).
$cles = "C:\ProgramData\ssh\administrators_authorized_keys"
if (Test-Path $cles) { Set-ItemProperty -Path $cles -Name IsReadOnly -Value $false }
Set-Content -Path $cles -Value $env:FORGEWRIGHT_CLE_SSH -Encoding ascii
icacls $cles /inheritance:r /grant "*S-1-5-18:F" /grant "*S-1-5-32-544:F" | Out-Null

Write-Output "==> Mise en veille désactivée"
# Une VM de labo ne doit jamais s'endormir : sinon Windows 11 se met en veille
# pendant le scellement (15 min d'inactivité) et VMware suspend la VM.
powercfg /change standby-timeout-ac 0
powercfg /change standby-timeout-dc 0
powercfg /change hibernate-timeout-ac 0
powercfg /change hibernate-timeout-dc 0
powercfg /change monitor-timeout-ac 0
powercfg /hibernate off

# Fonctions utilisées par le script de scellement si sysprep refuse de généraliser à cause
# d'une application du Store installée pour un seul utilisateur sans être provisionnée.
# Le poste client est construit sans session interactive, ce qui évite normalement le cas.
Set-Content -Path C:\ForgeWright\applications.ps1 -Encoding utf8 -Value @'
# Retire le paquet, sinon le provisionne pour tous les utilisateurs (ce que demande sysprep).
function Regulariser([string]$nom, [scriptblock]$noter) {
    $p = Get-AppxPackage -AllUsers | Where-Object { $_.PackageFullName -eq $nom }
    if (-not $p) { & $noter "  $nom : absent"; return }
    try { $p | Remove-AppxPackage -AllUsers -ErrorAction Stop; & $noter "  $nom : retiré pour tous les utilisateurs"; return }
    catch { & $noter "  $nom : retrait global refusé ($($_.Exception.Message.Trim()))" }
    foreach ($u in $p.PackageUserInformation) {
        try { Remove-AppxPackage -Package $nom -User $u.UserSecurityId.Sid -ErrorAction Stop; & $noter "  $nom : retiré pour $($u.UserSecurityId.Username)" }
        catch { & $noter "  $nom : retrait pour $($u.UserSecurityId.Username) refusé ($($_.Exception.Message.Trim()))" }
    }
    if (-not (Get-AppxPackage -AllUsers | Where-Object { $_.PackageFullName -eq $nom })) { return }
    try { Add-AppxProvisionedPackage -Online -FolderPath $p.InstallLocation -SkipLicense -ErrorAction Stop | Out-Null; & $noter "  $nom : provisionné pour tous les utilisateurs" }
    catch { & $noter "  $nom : provisionnement refusé ($($_.Exception.Message.Trim()))" }
}
'@

Write-Output "==> Script de premier démarrage des clones"
# Tâche planifiée au démarrage (en SYSTEM) plutôt que SetupComplete.cmd, que
# Windows 11 n'exécute pas toujours après un sysprep. Elle s'efface après usage.
Set-Content -Path C:\ForgeWright\premier-demarrage.ps1 -Encoding utf8 -Value @'
# Premier démarrage d'un clone ForgeWright (tâche planifiée ForgeWrightPremierDemarrage, en SYSTEM).
# ForgeWright transmet mot de passe, nom et adresse par les variables VMware guestinfo.forgewright.*,
# sous VirtualBox par les propriétés invitées /ForgeWright/* (Guest Additions), ou sous Proxmox par le fichier
# C:\ForgeWright\config.json déposé par l'agent invité QEMU.
# Chaque valeur est effacée après lecture (variable vidée, propriété supprimée, clé retirée du fichier).
$journal = "C:\ForgeWright\premier-demarrage.log"
$rpc = "C:\Program Files\VMware\VMware Tools\rpctool.exe"
# VBoxControl est installé dans System32 par les Guest Additions 7.x (dans leur dossier avant).
$vbox = @("$env:SystemRoot\System32\VBoxControl.exe", "C:\Program Files\Oracle\VirtualBox Guest Additions\VBoxControl.exe") |
    Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $vbox) { $vbox = "$env:SystemRoot\System32\VBoxControl.exe" }
$configuration = "C:\ForgeWright\config.json"
function Ecrire($texte) { "$(Get-Date -Format s) $texte" | Out-File $journal -Append -Encoding utf8 }
function Lire($nom) {
    if (Test-Path $rpc) {
        $valeur = & $rpc "info-get guestinfo.forgewright.$nom" 2>$null
        if ($LASTEXITCODE -eq 0 -and $valeur) { & $rpc "info-set guestinfo.forgewright.$nom " | Out-Null; return $valeur }
    }
    if (Test-Path $vbox) {
        $ligne = & $vbox --nologo guestproperty get "/ForgeWright/$nom" 2>$null | Select-String '^Value: '
        if ($ligne) {
            & $vbox --nologo guestproperty delete "/ForgeWright/$nom" 2>$null | Out-Null
            return ($ligne.Line -replace '^Value: ', '')
        }
    }
    if (Test-Path $configuration) {
        $config = Get-Content $configuration -Raw -Encoding UTF8 | ConvertFrom-Json
        $valeur = $config.$nom
        if ($valeur) {
            $config.PSObject.Properties.Remove($nom)
            $config | ConvertTo-Json -Compress | Set-Content $configuration -Encoding UTF8
            return [string]$valeur
        }
    }
    return $null
}
# Fin du premier démarrage, lue par ForgeWright : fichier (agent invité) et variable VMware.
function Signaler($etat) {
    Set-Content -Path C:\ForgeWright\etat -Value $etat -Encoding ascii
    if (Test-Path $rpc) { & $rpc "info-set guestinfo.forgewright.etat $etat" | Out-Null }
    if (Test-Path $vbox) { & $vbox --nologo guestproperty set /ForgeWright/etat $etat 2>$null | Out-Null }
}
Ecrire "premier démarrage"
Remove-Item C:\Windows\System32\Sysprep\forgewright-unattend.xml -Force -ErrorAction SilentlyContinue

# 1. Clés d'hôte SSH propres au clone (tout de suite : SSH en dépend). Toujours
#    régénérées une fois, même si des clés existent : le service sshd peut en recréer
#    pendant l'arrêt du modèle, après leur suppression au scellement.
if (-not (Test-Path C:\ForgeWright\cles-ssh.fait)) {
    Stop-Service sshd -ErrorAction SilentlyContinue
    Remove-Item C:\ProgramData\ssh\ssh_host_* -Force -ErrorAction SilentlyContinue
    $keygen = @("C:\Windows\System32\OpenSSH\ssh-keygen.exe", "C:\Program Files\OpenSSH\ssh-keygen.exe") |
        Where-Object { Test-Path $_ } | Select-Object -First 1
    Push-Location C:\ProgramData\ssh
    & $keygen -A
    Pop-Location
    Start-Service sshd
    New-Item -ItemType File -Force C:\ForgeWright\cles-ssh.fait | Out-Null
    Ecrire "clés d'hôte SSH générées"
}

# 2. Attendre la fin de la personnalisation de Windows, sinon le mot de passe
#    posé ici serait écrasé par celui des réponses automatiques du sysprep.
$limite = (Get-Date).AddMinutes(30)
while ((Get-ItemProperty HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Setup\State).ImageState -ne "IMAGE_STATE_COMPLETE" -and (Get-Date) -lt $limite) {
    Start-Sleep -Seconds 10
}
Ecrire "personnalisation de Windows terminée"

# 2 bis. Proxmox : attendre la configuration déposée par ForgeWright (une seule fois : après le
#        redémarrage du renommage, ce qui reste du fichier suffit).
$surProxmox = (Get-Content C:\ForgeWright\hyperviseur.txt -ErrorAction SilentlyContinue) -eq "proxmox"
if ($surProxmox -and -not (Test-Path C:\ForgeWright\config.recue)) {
    $limite = (Get-Date).AddMinutes(20)
    while (-not (Test-Path $configuration) -and (Get-Date) -lt $limite) { Start-Sleep -Seconds 5 }
    Start-Sleep -Seconds 2  # laisse l'agent finir d'écrire le fichier
    if (Test-Path $configuration) { Ecrire "configuration reçue par l'agent invité" }
    else { Ecrire "aucune configuration reçue en 20 min : réglages par défaut" }
    New-Item -ItemType File -Force C:\ForgeWright\config.recue | Out-Null
}

# 3. Compte administrateur intégré (sysprep peut le désactiver sur Windows 11)
$admin = (Get-LocalUser | Where-Object { $_.SID -like "S-1-5-21-*-500" }).Name
Enable-LocalUser -Name $admin
$mdp = Lire "mdp"
if ($mdp) {
    Set-LocalUser -Name $admin -Password (ConvertTo-SecureString $mdp -AsPlainText -Force)
    Ecrire "mot de passe de $admin défini"
}

# 3 bis. Adresse IP fixe transmise par ForgeWright (« 10.1.10.1/24 »), passerelle et DNS.
#        Sans adresse transmise, ou avec « dhcp », la carte reste en DHCP.
$ip = Lire "ip"
if ($ip -and $ip -ne "dhcp") {
    $adresse, $longueur = $ip.Split("/")
    $carte = Get-NetAdapter -Physical | Sort-Object ifIndex | Select-Object -First 1
    Set-NetIPInterface -InterfaceIndex $carte.ifIndex -Dhcp Disabled
    Get-NetIPAddress -InterfaceIndex $carte.ifIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue |
        Remove-NetIPAddress -Confirm:$false -ErrorAction SilentlyContinue
    Remove-NetRoute -InterfaceIndex $carte.ifIndex -DestinationPrefix 0.0.0.0/0 -Confirm:$false -ErrorAction SilentlyContinue
    $reglage = @{ InterfaceIndex = $carte.ifIndex; IPAddress = $adresse; PrefixLength = [int]$longueur }
    $passerelle = Lire "passerelle"
    if ($passerelle) { $reglage.DefaultGateway = $passerelle }
    New-NetIPAddress @reglage | Out-Null
    $dns = Lire "dns"
    if ($dns) { Set-DnsClientServerAddress -InterfaceIndex $carte.ifIndex -ServerAddresses ($dns -split ",") }
    Ecrire "adresse $ip, passerelle $passerelle, DNS $dns"
}

# 4. Nom de machine : celui transmis par ForgeWright, sinon un nom aléatoire s'il est
#    encore celui du modèle (Windows 11 ne le change pas toujours au sysprep).
#    Le renommage impose un redémarrage ; la tâche se relance alors et termine.
$nomModele = Get-Content C:\ForgeWright\nom-modele.txt -ErrorAction SilentlyContinue
$nom = Lire "nom"
if (-not $nom -and $env:COMPUTERNAME -eq $nomModele) {
    $nom = "WIN-" + -join ((48..57) + (65..90) | Get-Random -Count 11 | ForEach-Object { [char]$_ })
}
if ($nom -and $nom -ne $env:COMPUTERNAME) {
    Rename-Computer -NewName $nom -Force
    Ecrire "nom défini : $nom (redémarrage)"
    shutdown /r /t 5 /c "ForgeWright : nouveau nom de machine"
    exit 0
}

# 5. Fin : marqueur pour ForgeWright, puis la tâche s'efface
Ecrire "premier démarrage terminé ($env:COMPUTERNAME)"
New-Item -ItemType File -Force C:\ForgeWright\premier-demarrage.fait | Out-Null
Remove-Item $configuration -Force -ErrorAction SilentlyContinue
Signaler "pret"  # lu par ForgeWright : vmrun readVariable (VMware) ou lecture du fichier par l'agent (Proxmox)
Unregister-ScheduledTask -TaskName ForgeWrightPremierDemarrage -Confirm:$false -ErrorAction SilentlyContinue
'@
$action = New-ScheduledTaskAction -Execute "powershell.exe" `
    -Argument "-NoProfile -ExecutionPolicy Bypass -File C:\ForgeWright\premier-demarrage.ps1"
$declencheur = New-ScheduledTaskTrigger -AtStartup
$compte = New-ScheduledTaskPrincipal -UserId "S-1-5-18" -LogonType ServiceAccount -RunLevel Highest
$reglages = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Hours 1) -AllowStartIfOnBatteries
Register-ScheduledTask -TaskName ForgeWrightPremierDemarrage -Action $action -Trigger $declencheur `
    -Principal $compte -Settings $reglages -Force | Out-Null
# La tâche ne doit pas tourner sur le modèle lui-même : elle est activée au scellement.
Disable-ScheduledTask -TaskName ForgeWrightPremierDemarrage | Out-Null

Write-Output "==> Script de scellement"
# Nom du modèle, pour vérifier que chaque clone reçoit bien un nom à lui.
Set-Content -Path C:\ForgeWright\nom-modele.txt -Value $env:COMPUTERNAME -Encoding ascii
$oobeClient = ""
$deploiementClient = ""
if ($env:FORGEWRIGHT_CLIENT -eq "true") {
    # Windows 11 : sysprep désactive à nouveau l'administrateur intégré ; sans compte
    # actif, le premier démarrage du clone resterait bloqué sur la création d'un compte.
    $deploiementClient = '<component name="Microsoft-Windows-Deployment" processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS"><RunSynchronous><RunSynchronousCommand wcm:action="add" xmlns:wcm="http://schemas.microsoft.com/WMIConfig/2002/State"><Order>1</Order><Path>powershell -NoProfile -Command "Get-LocalUser | Where-Object { `$_.SID -like ''S-1-5-21-*-500'' } | Enable-LocalUser"</Path></RunSynchronousCommand></RunSynchronous></component>'

    $oobeClient = "<HideLocalAccountScreen>true</HideLocalAccountScreen><HideOEMRegistrationScreen>true</HideOEMRegistrationScreen>"
}
$scellement = @'
# Scelle le modèle : réglages WinRM sûrs, SSH par clé seulement, puis sysprep.
# Le mot de passe administrateur posé par sysprep est aléatoire et jamais
# enregistré : les clones reçoivent le leur par guestinfo, sinon seule la clé
# SSH de ForgeWright permet de s'y connecter.
$ErrorActionPreference = "Stop"
function Etape($texte) { "$(Get-Date -Format HH:mm:ss) $texte" | Out-File C:\ForgeWright\scellement.log -Append -Encoding utf8 }
# Message renvoyé à ForgeWright par les VMware Tools (lu sur l'hôte avec vmrun readVariable).
function Signaler($texte) {
    Set-Content -Path C:\ForgeWright\scellement.etat -Value $texte -Encoding utf8  # lu par l'agent invité (Proxmox)
    $outil = "C:\Program Files\VMware\VMware Tools\vmtoolsd.exe"
    if (Test-Path $outil) { & $outil --cmd "info-set guestinfo.forgewright.scellement $texte" | Out-Null }
    $vbox = @("$env:SystemRoot\System32\VBoxControl.exe", "C:\Program Files\Oracle\VirtualBox Guest Additions\VBoxControl.exe") |
        Where-Object { Test-Path $_ } | Select-Object -First 1
    if ($vbox) { & $vbox --nologo guestproperty set /ForgeWright/scellement "$texte" 2>$null | Out-Null }
}
# Toute erreur inattendue est notée et signalée à ForgeWright, qui arrête alors d'attendre.
trap { Etape "erreur : $_"; Signaler "echec: $_"; break }
Etape "début du scellement"
schtasks /delete /tn ForgeWrightScellement /f | Out-Null
Etape "réglages WinRM"
Remove-NetFirewallRule -Name "ForgeWright-WinRM-Construction" -ErrorAction SilentlyContinue
# WinRM n'est plus utilisé pour la construction : on s'assure seulement que ses
# réglages restent sûrs, dans le registre (le lecteur WSMan: poserait une question
# si le service est arrêté, ce qui bloquerait le scellement).
$wsman = "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\WSMAN\Service"
if (Test-Path $wsman) {
    Set-ItemProperty -Path $wsman -Name auth_basic -Value 0 -Type DWord
    Set-ItemProperty -Path $wsman -Name allow_unencrypted -Value 0 -Type DWord
}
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
__SPECIALIZE_CLIENT__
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
. C:\ForgeWright\applications.ps1
$global:refus = ""
$noter = { param($t) Etape $t; if ($t -match "refusé") { $global:refus = $t.Trim() } }
$fichier = "C:\Windows\System32\Sysprep\forgewright-unattend.xml"
Set-Content -Path $fichier -Value $reponses -Encoding utf8
Remove-Item C:\ForgeWright\scellement.ps1 -Force
Enable-ScheduledTask -TaskName ForgeWrightPremierDemarrage | Out-Null
# Sysprep éteint la VM s'il réussit. S'il rend la main, il a refusé : le plus souvent à
# cause d'une application du Store mise à jour pour un seul utilisateur pendant la
# construction. On retire celles qu'il désigne et on recommence (3 essais au plus).
$erreurs = "C:\Windows\System32\Sysprep\Panther\setuperr.log"
for ($essai = 1; $essai -le 3; $essai++) {
    $dejaLues = if (Test-Path $erreurs) { (Get-Content $erreurs).Count } else { 0 }
    Etape "lancement de sysprep (essai $essai)"
    # sysprep.exe est une application graphique : « & » rendrait la main tout de suite. On attend la fin du
    # processus (plusieurs minutes en virtualisation imbriquée), puis l'arrêt qu'il déclenche en cas de succès.
    Start-Process -FilePath C:\Windows\System32\Sysprep\sysprep.exe -Wait `
        -ArgumentList "/generalize", "/oobe", "/shutdown", "/quiet", "/mode:vm", "/unattend:$fichier"
    Start-Sleep -Seconds 120  # en cas de succès, l'arrêt de la VM intervient pendant cette attente
    $nouvelles = if (Test-Path $erreurs) { Get-Content $erreurs | Select-Object -Skip $dejaLues } else { @() }
    $nouvelles | ForEach-Object { Etape "  sysprep : $_" }
    $paquets = $nouvelles | ForEach-Object { if ($_ -match "Package (\S+) was installed for a user") { $Matches[1] } } | Sort-Object -Unique
    if (-not $paquets) { break }
    foreach ($paquet in $paquets) { try { Regulariser $paquet $noter } catch { Etape "  $paquet : $($_.Exception.Message)" } }
}
$premiere = ($nouvelles | Select-Object -First 1) -replace '.*SYSPRP\s+', ''
Etape "échec du scellement : $premiere"
Signaler "echec: sysprep a refuse de sceller ($premiere) - dernier refus : $global:refus"
'@
# Nom de machine aléatoire pour chaque clone (Windows 11 garderait sinon celui du modèle).
$specialize = '<settings pass="specialize">' + $deploiementClient +
    '<component name="Microsoft-Windows-Shell-Setup" processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS"><ComputerName>*</ComputerName></component></settings>'
Set-Content -Path C:\ForgeWright\scellement.ps1 -Encoding utf8 -Value $scellement.Replace("__OOBE_CLIENT__", $oobeClient).Replace("__SPECIALIZE_CLIENT__", $specialize).Replace("__CLIENT__", "$env:FORGEWRIGHT_CLIENT")
# Pas d'allègement par DISM /ResetBase ni Compact OS ici : essayés le 19/12/2026, ils laissent des opérations
# à terminer au prochain arrêt ; l'arrêt demandé par sysprep devient alors un redémarrage, et le modèle démarre
# sur l'écran de création de compte au lieu de s'éteindre scellé. À reprendre, avec un redémarrage avant sysprep.
# Disque fin (VMDK extensible, LVM-thin de Proxmox) : rendre les blocs libérés, que le compactage récupère ensuite.
Write-Output "==> Libération des blocs inutilisés du disque (TRIM)"
Optimize-Volume -DriveLetter C -ReTrim -ErrorAction SilentlyContinue
Write-Output "==> Préparation terminée"
