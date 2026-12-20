# Lance un script de rôle ForgeWright dans une VM Windows de Proxmox (appelé par l'agent invité QEMU, en SYSTEM).
# Sous VMware, les VMware Tools lancent le rôle sous le compte demandé ; l'agent invité, lui, ne connaît que
# SYSTEM. Ce lanceur rétablit la règle là où elle compte :
# - compte du domaine (DOMAINE\Administrateur) : le rôle tourne sous ce compte, par une tâche planifiée
#   temporaire (autoriser un serveur DHCP dans l'AD, par exemple, demande un administrateur du domaine) ;
# - compte local ou aucun : le rôle tourne en SYSTEM, qui a au moins les droits de l'administrateur local
#   (sur Windows 11, une tâche sous l'administrateur local reste « en file d'attente » sans jamais démarrer).
# Les paramètres (mots de passe compris) arrivent dans C:\ForgeWright\role-<nom>.json, jamais sur une ligne de
# commande ; le fichier est effacé dès sa lecture. Code de sortie : celui du script de rôle.
param([string]$Nom, [switch]$Interne)
$fichier = "C:\ForgeWright\role-$Nom.json"
# Journal du lanceur, à part : le script de rôle réécrit role-<nom>.log (Start-Transcript -Force).
$suivi = "C:\ForgeWright\lanceur-$Nom.log"
function Noter($texte) { "$(Get-Date -Format s) $texte" | Out-File $suivi -Append -Encoding utf8; Write-Output $texte }

if ($Interne) {
    Noter "rôle $Nom lancé sous $(whoami)"
    $donnees = Get-Content $fichier -Raw -Encoding UTF8 | ConvertFrom-Json
    Remove-Item $fichier -Force
    $parametres = @{}
    $donnees.parametres.PSObject.Properties | ForEach-Object { $parametres[$_.Name] = [string]$_.Value }
    & "C:\ForgeWright\role-$Nom.ps1" @parametres
    exit $LASTEXITCODE
}

$donnees = Get-Content $fichier -Raw -Encoding UTF8 | ConvertFrom-Json
if ($donnees.compte -and $donnees.compte -notmatch "\\") { $donnees.compte = "" }
# Lanceur et tâche restés d'un essai précédent (arrêté en cours de route) : arrêtés et retirés avant tout.
Get-CimInstance Win32_Process -Filter "Name = 'powershell.exe'" |
    Where-Object { $_.ProcessId -ne $PID -and $_.CommandLine -like "*executer-role.ps1 -Nom $Nom*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Get-ScheduledTask -TaskName "ForgeWrightRole-$Nom" -ErrorAction SilentlyContinue |
    ForEach-Object { Stop-ScheduledTask -TaskName $_.TaskName; Unregister-ScheduledTask -TaskName $_.TaskName -Confirm:$false }
Remove-Item $suivi -Force -ErrorAction SilentlyContinue
Noter "lanceur du rôle $Nom (compte demandé : $(if ($donnees.compte) { $donnees.compte } else { 'SYSTEM' }))"
if (-not $donnees.compte) {
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $PSCommandPath -Nom $Nom -Interne
    exit $LASTEXITCODE
}

# Son mot de passe sert à créer la tâche, puis disparaît du fichier.
$compte, $mdp = $donnees.compte, $donnees.mdp_compte
$donnees.PSObject.Properties.Remove("mdp_compte")
$donnees | ConvertTo-Json -Depth 4 -Compress | Set-Content $fichier -Encoding UTF8
$tache = "ForgeWrightRole-$Nom"
$action = New-ScheduledTaskAction -Execute powershell.exe `
    -Argument "-NoProfile -ExecutionPolicy Bypass -File C:\ForgeWright\executer-role.ps1 -Nom $Nom -Interne"
$reglages = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Hours 2) -AllowStartIfOnBatteries
try {
    Register-ScheduledTask -TaskName $tache -Action $action -User $compte -Password $mdp -RunLevel Highest `
        -Settings $reglages -Force | Out-Null
    Noter "tâche $tache créée sous $compte, démarrage"
    Start-ScheduledTask -TaskName $tache
    # 267011 : pas encore lancée ; 267009 : en cours
    $debut = Get-Date
    $limite = $debut.AddMinutes(130)
    do {
        Start-Sleep -Seconds 3
        $info = Get-ScheduledTaskInfo -TaskName $tache
        $etat = (Get-ScheduledTask -TaskName $tache).State
        if ((Get-Date) -gt $limite) { throw "le rôle ne s'est pas terminé (état $etat, code $($info.LastTaskResult))" }
        # Tâche jamais lancée (compte refusé, en file d'attente sans fin...)
        if ($etat -in "Ready", "Queued" -and $info.LastTaskResult -eq 267011 -and (Get-Date) -gt $debut.AddMinutes(2)) {
            throw "la tâche ne démarre pas sous $compte (état $etat, code 267011)"
        }
    } while ($etat -eq "Running" -or $etat -eq "Queued" -or $info.LastTaskResult -in 267009, 267011)
    Noter "rôle $Nom terminé, code $($info.LastTaskResult)"
    exit $info.LastTaskResult
} catch {
    Noter "ERREUR : lancement du rôle $Nom sous $compte impossible : $_"
    exit 1
} finally {
    Unregister-ScheduledTask -TaskName $tache -Confirm:$false -ErrorAction SilentlyContinue
    Remove-Item $fichier -Force -ErrorAction SilentlyContinue
}
