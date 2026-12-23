#requires -Version 7.0
<#
.SYNOPSIS
Validates the public Key Vault certificate and prepares a nonsecret Packer input file.
.DESCRIPTION
The certificate must have a trusted chain, TLS server authentication and IPv4
subject alternative names covering the possible build addresses. The VM checks
its actual address against those names before enabling WinRM. The user-assigned
identity needs permission to read the certificate's versioned secret. Its
exportable PKCS12 private key remains in Key Vault until the VM retrieves it.
The controller and VM must trust the issuing chain.
Set AZURE_WINRM_PREFLIGHT_FILE to the output file or pass it to
GenerateResourcesAndImage as -AzureWinRMPreflightFile.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidatePattern('^https://[a-zA-Z0-9-]+\.vault\.azure\.net/certificates/[a-zA-Z0-9-]+/[a-fA-F0-9]{32}$')]
    [string] $CertificateId,
    [Parameter(Mandatory = $true)]
    [ValidatePattern('^/subscriptions/[a-fA-F0-9-]+/resourceGroups/[a-zA-Z0-9._()-]+/providers/Microsoft\.ManagedIdentity/userAssignedIdentities/[a-zA-Z0-9_-]+$')]
    [string] $IdentityResourceId,
    [Parameter(Mandatory = $true)]
    [ValidatePattern('^[a-fA-F0-9]{8}-[a-fA-F0-9]{4}-[a-fA-F0-9]{4}-[a-fA-F0-9]{4}-[a-fA-F0-9]{12}$')]
    [string] $IdentityClientId,
    [Parameter(Mandatory = $true)]
    [string] $OutputPath
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'azure-winrm-certificate.ps1')

# Read only the public certificate. The VM retrieves the versioned secret using its own identity.
$json = & az keyvault certificate show --id $CertificateId --output json --only-show-errors
if ($LASTEXITCODE -ne 0) { throw 'Unable to read the public Key Vault certificate.' }
$metadata = ($json -join "`n") | ConvertFrom-Json
$identity = & az identity show --ids $IdentityResourceId --query clientId --output tsv --only-show-errors
if ($LASTEXITCODE -ne 0 -or ($identity -join '').Trim() -ne $IdentityClientId) {
    throw 'The managed identity resource and client ID do not match.'
}
$expectedSecretId = $CertificateId -replace '/certificates/', '/secrets/'
if ($metadata.id -ne $CertificateId -or $metadata.sid -ne $expectedSecretId -or
    $metadata.attributes.enabled -ne $true -or -not $metadata.cer) {
    throw 'The certificate must be enabled and have a matching versioned secret.'
}
$encoded = $metadata.cer.Replace('-', '+').Replace('_', '/')
$encoded = $encoded.PadRight($encoded.Length + ((4 - $encoded.Length % 4) % 4), '=')
$certificate = [System.Security.Cryptography.X509Certificates.X509Certificate2]::new([Convert]::FromBase64String($encoded))
try {
    if ($certificate.HasPrivateKey) { throw 'The preflight must contain only a public certificate.' }
    $sha256 = Get-WinRMCertificateSha256 $certificate
    Assert-WinRMCertificate $certificate '' $sha256
} finally {
    $certificate.Dispose()
}

$configuration = [ordered]@{
    identity_resource_id = $IdentityResourceId
    identity_client_id   = $IdentityClientId
    secret_id            = $expectedSecretId
    certificate_sha256   = $sha256
}
$bytes = [System.Text.UTF8Encoding]::new($false).GetBytes(($configuration | ConvertTo-Json))
$stream = [System.IO.File]::Open([System.IO.Path]::GetFullPath($OutputPath), [System.IO.FileMode]::CreateNew,
    [System.IO.FileAccess]::Write, [System.IO.FileShare]::None)
try {
    $stream.Write($bytes, 0, $bytes.Length)
} finally {
    $stream.Dispose()
}
