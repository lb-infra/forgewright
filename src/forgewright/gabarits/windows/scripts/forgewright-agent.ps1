# Lancé pendant l'installation de Windows dans Proxmox (CD de configuration ForgeWright), avant forgewright-ssh.ps1 :
# installe l'agent invité QEMU depuis l'ISO virtio-win.
# Le projet virtio-win ne signe pas ce paquet et ne publie aucune empreinte : l'intégrité est
# garantie en amont, par l'empreinte SHA-256 de la version fixée de l'ISO, que ForgeWright fait vérifier
# par Proxmox au téléchargement. Les pilotes eux-mêmes sont signés (Windows refuse les autres).
# L'agent invité permet ensuite à ForgeWright de piloter la machine par l'API de Proxmox, sans réseau.
$ErrorActionPreference = "Stop"
New-Item -ItemType Directory -Force C:\ForgeWright | Out-Null
Start-Transcript -Path C:\ForgeWright\forgewright-agent.log -Append | Out-Null

# Seul l'agent invité est installé (paquet MSI) : les pilotes nécessaires, dont le port série virtio qui
# relie l'agent à Proxmox, sont déjà intégrés par l'installation de Windows (chemins du fichier de réponses).
# Windows Installer refuse ce paquet pendant la phase specialize de Windows 11 (code 1603, constaté) : le
# paquet est copié sur le disque et installé par une tâche planifiée (SYSTEM) une fois Windows entièrement
# installé. Sur les serveurs (script lancé après l'ouverture de session), la tâche s'exécute tout de suite.
$paquet = Get-PSDrive -PSProvider FileSystem | ForEach-Object { Join-Path $_.Root "guest-agent\qemu-ga-x86_64.msi" } |
    Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $paquet) { throw "guest-agent\qemu-ga-x86_64.msi introuvable sur les lecteurs (ISO virtio-win absente ?)." }
Copy-Item $paquet C:\ForgeWright\qemu-ga.msi -Force
Write-Output "==> Agent invité QEMU : paquet copié depuis $paquet"

Set-Content -Path C:\ForgeWright\installer-agent.ps1 -Encoding utf8 -Value @'
# Tâche ForgeWrightAgent : installe l'agent invité QEMU quand Windows a fini de s'installer, puis s'efface.
# -SansAttente : lancé par SetupComplete.cmd, que Windows exécute à la toute fin de son installation et
# attend : attendre ici la fin de l'installation bloquerait les deux.
param([switch]$SansAttente)
function Noter($t) { "$(Get-Date -Format s) $t" | Out-File C:\ForgeWright\forgewright-agent.log -Append -Encoding utf8 }
$limite = (Get-Date).AddMinutes(60)
while (-not $SansAttente -and (Get-ItemProperty HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Setup\State).ImageState -ne "IMAGE_STATE_COMPLETE" -and (Get-Date) -lt $limite) {
    Start-Sleep -Seconds 10
}
Noter "fin de l'installation de Windows constatée, installation du paquet"
$p = Start-Process msiexec.exe -ArgumentList "/i", "C:\ForgeWright\qemu-ga.msi", "/qn", "/norestart", "/l*v", "C:\ForgeWright\qemu-ga-msi.log" -Wait -PassThru
Noter "installation de l'agent invité QEMU : code $($p.ExitCode)"
if ($p.ExitCode -in 0, 3010) {
    Set-Service QEMU-GA -StartupType Automatic -ErrorAction SilentlyContinue
    Start-Service QEMU-GA -ErrorAction SilentlyContinue
    Noter "service QEMU-GA : $((Get-Service QEMU-GA -ErrorAction SilentlyContinue).Status)"
    Remove-Item C:\ForgeWright\qemu-ga.msi, C:\Windows\Setup\Scripts\SetupComplete.cmd -Force -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName ForgeWrightAgent -Confirm:$false -ErrorAction SilentlyContinue
}
'@
# Deux déclencheurs, par sécurité : SetupComplete.cmd (lancé par Windows à la fin de son installation)
# et une tâche planifiée au démarrage. Le premier qui réussit efface l'autre.
New-Item -ItemType Directory -Force C:\Windows\Setup\Scripts | Out-Null
Set-Content -Path C:\Windows\Setup\Scripts\SetupComplete.cmd -Encoding ascii `
    -Value "powershell -NoProfile -ExecutionPolicy Bypass -File C:\ForgeWright\installer-agent.ps1 -SansAttente"
$action = New-ScheduledTaskAction -Execute powershell.exe -Argument "-NoProfile -ExecutionPolicy Bypass -File C:\ForgeWright\installer-agent.ps1"
$compte = New-ScheduledTaskPrincipal -UserId "S-1-5-18" -LogonType ServiceAccount -RunLevel Highest
try {
    Register-ScheduledTask -TaskName ForgeWrightAgent -Action $action -Trigger (New-ScheduledTaskTrigger -AtStartup) `
        -Principal $compte -Force | Out-Null
    Write-Output "==> Tâche ForgeWrightAgent enregistrée"
    Start-ScheduledTask -TaskName ForgeWrightAgent
    Write-Output "    lancée tout de suite (elle attend la fin de l'installation de Windows)"
} catch { Write-Output "    tâche planifiée impossible pour l'instant ($($_.Exception.Message)) : SetupComplete.cmd prendra le relais" }
Stop-Transcript | Out-Null
