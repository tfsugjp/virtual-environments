$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

${certificate_helpers}

function Invoke-AzureMetadata {
    param([string] $Path)
    $request = [System.Net.HttpWebRequest]::Create("http://169.254.169.254/$Path")
    $request.Proxy = $null
    $request.Timeout = 15000
    $request.Headers.Add('Metadata', 'true')
    $response = $request.GetResponse()
    try {
        $reader = [System.IO.StreamReader]::new($response.GetResponseStream())
        try { return ($reader.ReadToEnd() | ConvertFrom-Json) }
        finally { $reader.Dispose() }
    } finally {
        $response.Dispose()
    }
}

$pfxBytes = $null
$ephemeral = $null
$installed = $null
try {
    $configuration = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('${configuration}')) | ConvertFrom-Json
    if ($configuration.secret_id -notmatch '^https://[a-zA-Z0-9-]+\.vault\.azure\.net/secrets/[a-zA-Z0-9-]+/[a-fA-F0-9]{32}$' -or
        $configuration.identity_client_id -notmatch '^[a-fA-F0-9]{8}-[a-fA-F0-9]{4}-[a-fA-F0-9]{4}-[a-fA-F0-9]{4}-[a-fA-F0-9]{12}$' -or
        $configuration.certificate_sha256 -notmatch '^[a-fA-F0-9]{64}$' -or
        $configuration.endpoint -notin @('private', 'public')) {
        throw 'Invalid WinRM configuration.'
    }

    # The Azure builder connects to the first NIC's selected IP, not a DNS name.
    $network = Invoke-AzureMetadata 'metadata/instance/network/interface/0/ipv4/ipAddress/0?api-version=2021-02-01'
    $address = if ($configuration.endpoint -eq 'private') { $network.privateIpAddress } else { $network.publicIpAddress }
    if (-not $address) { throw 'The assigned connection address is unavailable.' }

    $token = Invoke-AzureMetadata ("metadata/identity/oauth2/token?api-version=2018-02-01&resource=https%3A%2F%2Fvault.azure.net&client_id=" +
        $configuration.identity_client_id)
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $request = @{
        Method = 'Get'
        Uri = $configuration.secret_id + '?api-version=7.4'
        Headers = @{ Authorization = "Bearer $($token.access_token)" }
        MaximumRedirection = 0
        UseBasicParsing = $true
    }
    $secret = Invoke-RestMethod @request
    if ($secret.contentType -ne 'application/x-pkcs12' -or -not $secret.value) {
        throw 'An exportable PKCS12 certificate secret is required.'
    }
    $pfxBytes = [Convert]::FromBase64String($secret.value)
    $ephemeral = [System.Security.Cryptography.X509Certificates.X509Certificate2]::new(
        $pfxBytes, [string]::Empty, [System.Security.Cryptography.X509Certificates.X509KeyStorageFlags]::EphemeralKeySet)
    if (-not $ephemeral.HasPrivateKey) { throw 'The certificate has no private key.' }
    Assert-WinRMCertificate $ephemeral $address $configuration.certificate_sha256

    # Protect all privileged upload locations before the communicator is enabled.
    $guard = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('${directory_guard_b64}'))
    & ([ScriptBlock]::Create($guard)) -Paths $configuration.managed_paths
    $copyHelper = 'C:\RunnerProvisioning\Copy-ProtectedDirectoryContents.ps1'
    $copyHelperBytes = [Convert]::FromBase64String('${copy_helper_b64}')
    if ([System.IO.File]::Exists($copyHelper)) {
        if ([Convert]::ToBase64String([System.IO.File]::ReadAllBytes($copyHelper)) -ne [Convert]::ToBase64String($copyHelperBytes)) {
            throw 'An unexpected protected copy helper already exists.'
        }
    } else {
        $stream = [System.IO.File]::Open($copyHelper, [System.IO.FileMode]::CreateNew, [System.IO.FileAccess]::Write, [System.IO.FileShare]::None)
        try { $stream.Write($copyHelperBytes, 0, $copyHelperBytes.Length) }
        finally { $stream.Dispose() }
    }

    # Persist only after all checks pass. Private material is never written to user data.
    $flags = [System.Security.Cryptography.X509Certificates.X509KeyStorageFlags]::MachineKeySet -bor
        [System.Security.Cryptography.X509Certificates.X509KeyStorageFlags]::PersistKeySet
    $installed = [System.Security.Cryptography.X509Certificates.X509Certificate2]::new($pfxBytes, [string]::Empty, $flags)
    $rsa = [System.Security.Cryptography.X509Certificates.RSACertificateExtensions]::GetRSAPrivateKey($installed)
    try {
        if ($rsa -is [System.Security.Cryptography.RSACng]) {
            $keyPath = Join-Path "$env:ProgramData\Microsoft\Crypto\Keys" $rsa.Key.UniqueName
        } elseif ($rsa -is [System.Security.Cryptography.RSACryptoServiceProvider]) {
            $keyPath = Join-Path "$env:ProgramData\Microsoft\Crypto\RSA\MachineKeys" $rsa.CspKeyContainerInfo.UniqueKeyContainerName
        } else {
            throw 'Unsupported WinRM private key provider.'
        }
        $acl = Get-Acl -LiteralPath $keyPath
        $rule = [System.Security.AccessControl.FileSystemAccessRule]::new(
            [System.Security.Principal.SecurityIdentifier]::new('S-1-5-20'),
            [System.Security.AccessControl.FileSystemRights]::Read,
            [System.Security.AccessControl.AccessControlType]::Allow)
        $acl.AddAccessRule($rule)
        Set-Acl -LiteralPath $keyPath -AclObject $acl
    } finally {
        if ($null -ne $rsa) { $rsa.Dispose() }
    }
    $store = [System.Security.Cryptography.X509Certificates.X509Store]::new('My', 'LocalMachine')
    try {
        $store.Open([System.Security.Cryptography.X509Certificates.OpenFlags]::ReadWrite)
        $store.Add($installed)
    } finally {
        $store.Dispose()
    }

    Set-Service -Name WinRM -StartupType Automatic
    Start-Service -Name WinRM
    Set-Item -Path WSMan:\localhost\Service\AllowUnencrypted -Value $false
    Set-Item -Path WSMan:\localhost\Service\Auth\Basic -Value $false
    Set-Item -Path WSMan:\localhost\Service\Auth\Negotiate -Value $true
    foreach ($listener in @(Get-ChildItem WSMan:\localhost\Listener)) {
        if ($listener.Keys -contains 'Transport=HTTPS' -or $listener.Keys -contains 'Transport=HTTP') {
            $listener | Remove-Item -Recurse -Force
        }
    }
    New-Item -Path WSMan:\localhost\Listener -Transport HTTPS -Address '*' -CertificateThumbprint $installed.Thumbprint -Force | Out-Null
    Get-NetFirewallRule -Name 'WINRM-HTTP-In-TCP*' -ErrorAction SilentlyContinue | Disable-NetFirewallRule | Out-Null
    if (-not (Get-NetFirewallRule -Name 'WINRM-HTTPS-In-TCP' -ErrorAction SilentlyContinue)) {
        New-NetFirewallRule -Name 'WINRM-HTTPS-In-TCP' -DisplayName 'WinRM HTTPS' -Direction Inbound -Protocol TCP -LocalPort 5986 -Action Allow | Out-Null
    } else {
        Enable-NetFirewallRule -Name 'WINRM-HTTPS-In-TCP' | Out-Null
    }
} catch {
    # Exception details can contain HTTP request information. Never emit them.
    throw 'WinRM certificate bootstrap failed. Check the preflight, VM identity and Key Vault access.'
} finally {
    if ($null -ne $pfxBytes) { [Array]::Clear($pfxBytes, 0, $pfxBytes.Length) }
    if ($null -ne $ephemeral) { $ephemeral.Dispose() }
    if ($null -ne $installed) { $installed.Dispose() }
    $token = $null
    $secret = $null
}
