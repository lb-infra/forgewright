# Lance un script de rôle VForge dans une VM Windows de Proxmox (appelé par l'agent invité QEMU, en SYSTEM).
# Sous VMware, les VMware Tools lancent le rôle sous le compte demandé (administrateur local, ou du domaine
# pour autoriser un serveur DHCP dans l'AD par exemple) ; l'agent invité, lui, ne connaît que SYSTEM. Ce
# lanceur rétablit la même règle : le rôle tourne sous le compte demandé, par une tâche planifiée temporaire
# (sans compte : en SYSTEM).
# Les paramètres (mots de passe compris) arrivent dans C:\VForge\role-<nom>.json, jamais sur une ligne de
# commande ; le fichier est effacé dès sa lecture. Code de sortie : celui du script de rôle.
param([string]$Nom, [switch]$Interne)
$fichier = "C:\VForge\role-$Nom.json"

if ($Interne) {
    $donnees = Get-Content $fichier -Raw -Encoding UTF8 | ConvertFrom-Json
    Remove-Item $fichier -Force
    $parametres = @{}
    $donnees.parametres.PSObject.Properties | ForEach-Object { $parametres[$_.Name] = [string]$_.Value }
    & "C:\VForge\role-$Nom.ps1" @parametres
    exit $LASTEXITCODE
}

$donnees = Get-Content $fichier -Raw -Encoding UTF8 | ConvertFrom-Json
if (-not $donnees.compte) {
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $PSCommandPath -Nom $Nom -Interne
    exit $LASTEXITCODE
}

# Son mot de passe sert à créer la tâche, puis disparaît du fichier.
$compte, $mdp = $donnees.compte, $donnees.mdp_compte
$donnees.PSObject.Properties.Remove("mdp_compte")
$donnees | ConvertTo-Json -Depth 4 -Compress | Set-Content $fichier -Encoding UTF8
$tache = "VForgeRole-$Nom"
$action = New-ScheduledTaskAction -Execute powershell.exe `
    -Argument "-NoProfile -ExecutionPolicy Bypass -File C:\VForge\executer-role.ps1 -Nom $Nom -Interne"
$reglages = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Hours 2) -AllowStartIfOnBatteries
try {
    Register-ScheduledTask -TaskName $tache -Action $action -User $compte -Password $mdp -RunLevel Highest `
        -Settings $reglages -Force | Out-Null
    Start-ScheduledTask -TaskName $tache
    # 267011 : pas encore lancée ; 267009 : en cours
    $limite = (Get-Date).AddMinutes(130)
    do {
        Start-Sleep -Seconds 3
        $info = Get-ScheduledTaskInfo -TaskName $tache
        $etat = (Get-ScheduledTask -TaskName $tache).State
        if ((Get-Date) -gt $limite) { throw "le rôle ne s'est pas terminé (état $etat, code $($info.LastTaskResult))" }
    } while ($etat -eq "Running" -or $etat -eq "Queued" -or $info.LastTaskResult -in 267009, 267011)
    exit $info.LastTaskResult
} catch {
    "$(Get-Date -Format s) ERREUR : lancement du rôle $Nom sous $compte impossible : $_" |
        Out-File "C:\VForge\role-$Nom.log" -Append -Encoding utf8
    exit 1
} finally {
    Unregister-ScheduledTask -TaskName $tache -Confirm:$false -ErrorAction SilentlyContinue
    Remove-Item $fichier -Force -ErrorAction SilentlyContinue
}
