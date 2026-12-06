# Installe les VMware Tools depuis le CD joint par Packer (tools_mode = attach).
# Le CD des outils est repéré parmi tous les lecteurs CD par l'éditeur de son
# installeur (VMware), pour ne pas le confondre avec le DVD de Windows.
$ErrorActionPreference = "Stop"
$lecteurs = Get-CimInstance Win32_LogicalDisk -Filter "DriveType=5" | Where-Object { $_.DeviceID }
Write-Output "==> Lecteurs CD : $(($lecteurs | ForEach-Object { "$($_.DeviceID) [$($_.VolumeName)]" }) -join ', ')"
$installeur = foreach ($lecteur in $lecteurs) {
    foreach ($nom in "setup64.exe", "setup.exe") {
        $chemin = Join-Path "$($lecteur.DeviceID)\" $nom
        if ((Test-Path $chemin) -and ((Get-Item $chemin).VersionInfo.CompanyName -match "VMware|Broadcom")) { $chemin }
    }
}
$installeur = $installeur | Select-Object -First 1
if (-not $installeur) { throw "Installeur des VMware Tools introuvable sur les lecteurs CD." }
Write-Output "==> VMware Tools : $installeur"
$p = Start-Process -FilePath $installeur -ArgumentList '/s /v "/qn REBOOT=R"' -Wait -PassThru
if ($p.ExitCode -notin 0, 3010) { throw "Échec de l'installation des VMware Tools (code $($p.ExitCode))." }
Write-Output "==> VMware Tools installés (redémarrage à suivre)"
