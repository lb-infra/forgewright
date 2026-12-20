# Installe les Guest Additions de VirtualBox depuis le CD joint par ForgeWright.
# Le CD est repéré par son installeur, pour ne pas le confondre avec le DVD de Windows. Les certificats
# d'Oracle sont d'abord approuvés (outil VBoxCertUtil du CD), sans quoi l'installation silencieuse
# s'arrêterait sur la question « Voulez-vous installer ce logiciel de périphérique ? ».
$ErrorActionPreference = "Stop"
$lecteurs = Get-CimInstance Win32_LogicalDisk -Filter "DriveType=5" | Where-Object { $_.DeviceID }
Write-Output "==> Lecteurs CD : $(($lecteurs | ForEach-Object { "$($_.DeviceID) [$($_.VolumeName)]" }) -join ', ')"
$cd = $lecteurs | Where-Object { Test-Path "$($_.DeviceID)\VBoxWindowsAdditions.exe" } | Select-Object -First 1
if (-not $cd) { throw "CD des Guest Additions introuvable sur les lecteurs CD." }
$racine = "$($cd.DeviceID)\"
$outil = Join-Path $racine "cert\VBoxCertUtil.exe"
if (Test-Path $outil) {
    Get-ChildItem (Join-Path $racine "cert") -Filter "vbox*.cer" | ForEach-Object {
        & $outil add-trusted-publisher $_.FullName --root $_.FullName | Out-Null
    }
    Write-Output "==> Certificats d'Oracle approuvés"
}
$p = Start-Process -FilePath (Join-Path $racine "VBoxWindowsAdditions.exe") -ArgumentList "/S" -Wait -PassThru
if ($p.ExitCode -notin 0, 3010) { throw "Échec de l'installation des Guest Additions (code $($p.ExitCode))." }
Write-Output "==> Guest Additions installées (redémarrage à suivre)"
