# Enregistrements DNS du lab dans la zone du domaine : un nom par serveur à adresse fixe,
# plus les alias de service (ex. glpi -> SRV-GLPI). Enregistrements : « nom=adresse;... »,
# alias : « alias=cible;... ».
param([string]$Domaine, [string]$Enregistrements, [string]$Alias)
$ErrorActionPreference = "Stop"
Start-Transcript -Path C:\ForgeWright\role-dns.log -Force | Out-Null
try {
    foreach ($e in ($Enregistrements.Split(";") | Where-Object { $_ })) {
        $nom, $adresse = $e.Split("=")
        # Rejouable : un enregistrement qui pointe ailleurs (machine déplacée) est remplacé.
        $existants = @(Get-DnsServerResourceRecord -ZoneName $Domaine -Name $nom -RRType A -ErrorAction SilentlyContinue)
        $anciens = @($existants | Where-Object { $_.RecordData.IPv4Address.IPAddressToString -ne $adresse })
        foreach ($ancien in $anciens) {
            Remove-DnsServerResourceRecord -ZoneName $Domaine -InputObject $ancien -Force
            Write-Output "==> DNS : $nom.$Domaine ne pointe plus vers $($ancien.RecordData.IPv4Address)"
        }
        if ($existants.Count -eq $anciens.Count) {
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
