# Lancé à la première ouverture de session (serveurs, FirstLogonCommands) ou par le
# système pendant la phase specialize de l'installation (Windows 11, sans session),
# depuis le CD de configuration ForgeWright : prépare l'accès SSH par clé qui sert
# ensuite à toute la construction. Aucun WinRM, aucun mot de passe réseau.
$ErrorActionPreference = "Stop"
$ici = Split-Path -Parent $MyInvocation.MyCommand.Path
New-Item -ItemType Directory -Force C:\ForgeWright | Out-Null
Start-Transcript -Path C:\ForgeWright\forgewright-ssh.log -Append | Out-Null

# Proxmox : outils invités virtio (agent invité QEMU) d'abord, dans un processus à part pour qu'un
# échec n'empêche pas la suite. Absent du CD de configuration VMware.
if (Test-Path "$ici\forgewright-agent.ps1") {
    powershell -NoProfile -ExecutionPolicy Bypass -File "$ici\forgewright-agent.ps1"
}

# Peut échouer pendant l'installation (réseau pas encore identifié) : sans gravité,
# la règle de pare-feu SSH vaut pour tous les profils.
Get-NetConnectionProfile -ErrorAction SilentlyContinue | Set-NetConnectionProfile -NetworkCategory Private -ErrorAction SilentlyContinue

# Pas de mises à jour automatiques des applications du Store pendant la
# construction : elles empêcheraient sysprep de généraliser un poste client.
New-Item -Path "HKLM:\SOFTWARE\Policies\Microsoft\WindowsStore" -Force | Out-Null
Set-ItemProperty -Path "HKLM:\SOFTWARE\Policies\Microsoft\WindowsStore" -Name AutoDownload -Value 2 -Type DWord
New-Item -Path "HKLM:\SOFTWARE\Policies\Microsoft\Windows\CloudContent" -Force | Out-Null
Set-ItemProperty -Path "HKLM:\SOFTWARE\Policies\Microsoft\Windows\CloudContent" -Name DisableWindowsConsumerFeatures -Value 1 -Type DWord

# Serveur OpenSSH : intégré à Windows Server 2025, paquet MSI officiel sinon.
if (-not (Get-Service sshd -ErrorAction SilentlyContinue)) {
    $p = Start-Process msiexec.exe -ArgumentList "/i `"$ici\openssh.msi`" /qn /norestart" -Wait -PassThru
    if ($p.ExitCode -notin 0, 3010) { throw "Échec de l'installation d'OpenSSH (code $($p.ExitCode))." }
}
New-Item -ItemType Directory -Force C:\ProgramData\ssh | Out-Null
$cles = "C:\ProgramData\ssh\administrators_authorized_keys"
# Contenu recopié plutôt que le fichier : un fichier copié depuis un CD garde
# l'attribut lecture seule, ce qui bloquerait sa mise à jour ensuite.
Set-Content -Path $cles -Value (Get-Content "$ici\forgewright.pub" -Raw).Trim() -Encoding ascii
icacls $cles /inheritance:r /grant "*S-1-5-18:F" /grant "*S-1-5-32-544:F" | Out-Null
New-ItemProperty -Path "HKLM:\SOFTWARE\OpenSSH" -Name DefaultShell -PropertyType String -Force `
    -Value "C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe" | Out-Null
if (-not (Get-NetFirewallRule -Name "OpenSSH-Server-In-TCP" -ErrorAction SilentlyContinue)) {
    New-NetFirewallRule -Name "OpenSSH-Server-In-TCP" -DisplayName "OpenSSH Server (sshd)" `
        -Direction Inbound -Protocol TCP -LocalPort 22 -Action Allow | Out-Null
}
Set-NetFirewallRule -Name "OpenSSH-Server-In-TCP" -Enabled True -Profile Any
Set-Service sshd -StartupType Automatic
# Pendant l'installation, le service démarre au redémarrage suivant s'il ne peut pas démarrer tout de suite.
Start-Service sshd -ErrorAction SilentlyContinue
Stop-Transcript | Out-Null
