# LDAPS sur le contrôleur de domaine : certificat émis par l'AC du lab (Windows Server 2025 exige
# la signature LDAP : une application qui s'authentifie par liaison simple doit passer par TLS, port 636).
# - AC du lab ajoutée aux autorités racines de l'ordinateur ;
# - certificat (.pfx) importé dans le magasin personnel de l'ordinateur, clé non exportable ;
# - le service d'annuaire recharge son certificat (renewServerCertificate), sans redémarrage ;
# - contrôle : connexion TLS sur le port 636 avec vérification du certificat et du nom.
param([string]$Pfx, [string]$Mdp, [string]$Ac, [string]$Nom)
$ErrorActionPreference = "Stop"
Start-Transcript -Path C:\ForgeWright\role-ldaps.log -Force | Out-Null
try {
    Import-Certificate -FilePath $Ac -CertStoreLocation Cert:\LocalMachine\Root | Out-Null
    Write-Output "==> AC du lab approuvée par le contrôleur"
    $secret = ConvertTo-SecureString $Mdp -AsPlainText -Force
    $certificat = Import-PfxCertificate -FilePath $Pfx -CertStoreLocation Cert:\LocalMachine\My -Password $secret
    Write-Output "==> Certificat LDAPS installé pour $Nom (expire le $($certificat.NotAfter.ToString('dd/MM/yyyy')))"
    $racine = [ADSI]"LDAP://RootDSE"
    $racine.Put("renewServerCertificate", 1)
    $racine.SetInfo()
    for ($essai = 1; $essai -le 12; $essai++) {
        try {
            $tcp = New-Object System.Net.Sockets.TcpClient($Nom, 636)
            $tls = New-Object System.Net.Security.SslStream($tcp.GetStream(), $false)
            $tls.AuthenticateAsClient($Nom)
            Write-Output "==> LDAPS répond sur le port 636 ($($tls.SslProtocol), certificat vérifié)"
            $tls.Dispose(); $tcp.Dispose()
            exit 0
        } catch {
            Start-Sleep -Seconds 5
        }
    }
    throw "le port 636 ne répond pas en TLS avec un certificat valide pour $Nom"
} catch {
    Write-Output "ERREUR : $_"
    exit 1
} finally {
    Remove-Item -Force $Pfx, $Ac -ErrorAction SilentlyContinue
    Stop-Transcript | Out-Null
}
