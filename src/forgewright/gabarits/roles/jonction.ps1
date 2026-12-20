# Jonction au domaine ; le script programme lui-même le redémarrage.
param([string]$Domaine, [string]$Netbios, [string]$Mdp)
$ErrorActionPreference = "Stop"
Start-Transcript -Path C:\ForgeWright\role-jonction.log -Force | Out-Null
try {
    if ((Get-CimInstance Win32_ComputerSystem).PartOfDomain) {
        Write-Output "Déjà membre du domaine : rien à faire."
        exit 0
    }
    # Adresse DHCP : le serveur n'était peut-être pas prêt au démarrage de la machine.
    ipconfig /renew | Out-Null
    $limite = (Get-Date).AddMinutes(10)
    while (-not (Resolve-DnsName $Domaine -ErrorAction SilentlyContinue)) {
        if ((Get-Date) -gt $limite) { throw "Le domaine $Domaine reste introuvable par le DNS." }
        Start-Sleep -Seconds 15
        ipconfig /renew | Out-Null
    }
    Write-Output "==> Jonction au domaine $Domaine"
    $compte = New-Object System.Management.Automation.PSCredential("$Netbios\Administrateur",
        (ConvertTo-SecureString $Mdp -AsPlainText -Force))
    Add-Computer -DomainName $Domaine -Credential $compte -Force
    Write-Output "==> Membre du domaine, redémarrage dans 20 secondes"
    shutdown.exe /r /t 20 /c "ForgeWright : jonction au domaine"
    exit 0
} catch {
    Write-Output "ERREUR : $_"
    exit 1
} finally {
    Stop-Transcript | Out-Null
}
