# Enregistrements DNS du lab dans la zone du domaine : un nom par serveur à adresse fixe,
# plus les alias de service (ex. glpi -> SRV-GLPI). Enregistrements : « nom=adresse;... »,
# alias : « alias=cible;... ».
param([string]$Domaine, [string]$Enregistrements, [string]$Alias)
$ErrorActionPreference = "Stop"
Start-Transcript -Path C:\VForge\role-dns.log -Force | Out-Null
try {
    foreach ($e in ($Enregistrements.Split(";") | Where-Object { $_ })) {
        $nom, $adresse = $e.Split("=")
        if (-not (Get-DnsServerResourceRecord -ZoneName $Domaine -Name $nom -RRType A -ErrorAction SilentlyContinue)) {
            Add-DnsServerResourceRecordA -ZoneName $Domaine -Name $nom -IPv4Address $adresse
            Write-Output "==> DNS : $nom.$Domaine -> $adresse"
        }
    }
    foreach ($a in ($Alias.Split(";") | Where-Object { $_ })) {
        $nom, $cible = $a.Split("=")
        if (-not (Get-DnsServerResourceRecord -ZoneName $Domaine -Name $nom -ErrorAction SilentlyContinue)) {
            Add-DnsServerResourceRecordCName -ZoneName $Domaine -Name $nom -HostNameAlias "$cible.$Domaine"
            Write-Output "==> DNS : alias $nom.$Domaine -> $cible.$Domaine"
        }
    }
    exit 0
} catch {
    Write-Output "ERREUR : $_"
    exit 1
} finally {
    Stop-Transcript | Out-Null
}
