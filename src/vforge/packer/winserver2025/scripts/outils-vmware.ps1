# Installe les VMware Tools depuis le CD joint par Packer (tools_mode = attach).
$ErrorActionPreference = "Stop"
$installeur = Get-PSDrive -PSProvider FileSystem |
    ForEach-Object { Join-Path $_.Root "setup64.exe" } |
    Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $installeur) { throw "Installeur des VMware Tools introuvable sur les lecteurs." }
Write-Output "==> VMware Tools : $installeur"
$p = Start-Process -FilePath $installeur -ArgumentList '/s /v "/qn REBOOT=R"' -Wait -PassThru
if ($p.ExitCode -notin 0, 3010) { throw "Échec de l'installation des VMware Tools (code $($p.ExitCode))." }
Write-Output "==> VMware Tools installés (redémarrage à suivre)"
