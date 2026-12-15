# Lancé pendant l'installation de Windows dans Proxmox (CD de configuration VForge), avant vforge-ssh.ps1 :
# installe les outils invités virtio (pilotes réseau, ballon mémoire, agent invité QEMU) depuis l'ISO
# officielle virtio-win, après avoir vérifié la signature numérique de l'installateur (éditeur Red Hat).
# L'agent invité permet ensuite à VForge de piloter la machine par l'API de Proxmox, sans réseau.
$ErrorActionPreference = "Stop"
New-Item -ItemType Directory -Force C:\VForge | Out-Null
Start-Transcript -Path C:\VForge\vforge-agent.log -Append | Out-Null

$installeur = Get-PSDrive -PSProvider FileSystem | ForEach-Object { Join-Path $_.Root "virtio-win-guest-tools.exe" } |
    Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $installeur) { throw "virtio-win-guest-tools.exe introuvable sur les lecteurs (ISO virtio-win absente ?)." }
Write-Output "==> Outils invités virtio : $installeur"

$signature = Get-AuthenticodeSignature $installeur
if ($signature.Status -ne "Valid" -or $signature.SignerCertificate.Subject -notmatch "Red Hat") {
    throw "Signature de $installeur refusée : $($signature.Status), $($signature.SignerCertificate.Subject)"
}
Write-Output "    signature valide : $($signature.SignerCertificate.Subject)"

$p = Start-Process $installeur -ArgumentList "/install", "/quiet", "/norestart" -Wait -PassThru
if ($p.ExitCode -notin 0, 3010) { throw "Échec de l'installation des outils invités virtio (code $($p.ExitCode))." }
Set-Service QEMU-GA -StartupType Automatic -ErrorAction SilentlyContinue
Start-Service QEMU-GA -ErrorAction SilentlyContinue
Write-Output "==> Agent invité QEMU : $((Get-Service QEMU-GA -ErrorAction SilentlyContinue).Status)"
Stop-Transcript | Out-Null
