# Rôle dhcp : serveur DHCP autorisé dans l'AD, une étendue par zone servie.
# Etendues : « zone|réseau|début|fin|passerelle;... » (adresses complètes).
param([string]$Domaine, [string]$Adresse, [string]$Dns, [string]$Etendues)
$ErrorActionPreference = "Stop"
Start-Transcript -Path C:\ForgeWright\role-dhcp.log -Force | Out-Null
try {
    Write-Output "==> Installation du rôle DHCP"
    Install-WindowsFeature DHCP -IncludeManagementTools | Out-Null
    Add-DhcpServerSecurityGroup -ErrorAction SilentlyContinue
    if (-not (Get-DhcpServerInDC | Where-Object IPAddress -eq $Adresse)) {
        Add-DhcpServerInDC -DnsName "$($env:COMPUTERNAME).$Domaine" -IPAddress $Adresse
    }
    # Fin de l'assistant post-installation (sinon Server Manager le réclame).
    Set-ItemProperty -Path HKLM:\SOFTWARE\Microsoft\ServerManager\Roles\12 -Name ConfigurationState -Value 2
    Restart-Service DHCPServer
    foreach ($e in $Etendues.Split(";")) {
        $zone, $reseau, $debut, $fin, $passerelle = $e.Split("|")
        if (-not (Get-DhcpServerv4Scope -ScopeId $reseau -ErrorAction SilentlyContinue)) {
            Add-DhcpServerv4Scope -Name $zone -StartRange $debut -EndRange $fin -SubnetMask 255.255.255.0 -State Active
        }
        Set-DhcpServerv4OptionValue -ScopeId $reseau -Router $passerelle -DnsServer $Dns -DnsDomain $Domaine -Force
        Write-Output "==> Étendue $zone : $debut à $fin, passerelle $passerelle"
    }
    exit 0
} catch {
    Write-Output "ERREUR : $_"
    exit 1
} finally {
    Stop-Transcript | Out-Null
}
