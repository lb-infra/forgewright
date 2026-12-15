# Lancé pendant l'installation de Windows dans Proxmox (CD de configuration VForge), avant vforge-ssh.ps1 :
# installe les outils invités virtio (pilotes, agent invité QEMU) depuis l'ISO virtio-win.
# Le projet virtio-win ne signe pas cet installateur et ne publie aucune empreinte : l'intégrité est
# garantie en amont, par l'empreinte SHA-256 de la version fixée de l'ISO, que VForge fait vérifier
# par Proxmox au téléchargement. Les pilotes eux-mêmes sont signés (Windows refuse les autres).
# L'agent invité permet ensuite à VForge de piloter la machine par l'API de Proxmox, sans réseau.
$ErrorActionPreference = "Stop"
New-Item -ItemType Directory -Force C:\VForge | Out-Null
Start-Transcript -Path C:\VForge\vforge-agent.log -Append | Out-Null

$installeur = Get-PSDrive -PSProvider FileSystem | ForEach-Object { Join-Path $_.Root "virtio-win-guest-tools.exe" } |
    Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $installeur) { throw "virtio-win-guest-tools.exe introuvable sur les lecteurs (ISO virtio-win absente ?)." }
Write-Output "==> Outils invités virtio : $installeur"

$p = Start-Process $installeur -ArgumentList "/install", "/quiet", "/norestart" -Wait -PassThru
if ($p.ExitCode -notin 0, 3010) { throw "Échec de l'installation des outils invités virtio (code $($p.ExitCode))." }
Set-Service QEMU-GA -StartupType Automatic -ErrorAction SilentlyContinue
Start-Service QEMU-GA -ErrorAction SilentlyContinue
Write-Output "==> Agent invité QEMU : $((Get-Service QEMU-GA -ErrorAction SilentlyContinue).Status)"
Stop-Transcript | Out-Null
