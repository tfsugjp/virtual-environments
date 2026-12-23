function Read-WinRMDerLength {
    param([byte[]] $Data, [ref] $Offset)
    if ($Offset.Value -ge $Data.Length) { throw 'Invalid DER length.' }
    $length = [int]$Data[$Offset.Value]
    $Offset.Value++
    if (($length -band 0x80) -eq 0) { return $length }
    $count = $length -band 0x7f
    if ($count -eq 0 -or $count -gt 3 -or $Offset.Value + $count -gt $Data.Length) {
        throw 'Invalid DER length.'
    }
    $length = 0
    for ($i = 0; $i -lt $count; $i++) {
        $length = ($length -shl 8) -bor [int]$Data[$Offset.Value]
        $Offset.Value++
    }
    return $length
}

function Get-WinRMCertificateIP {
    param([System.Security.Cryptography.X509Certificates.X509Certificate2] $Certificate)
    $san = @($Certificate.Extensions | Where-Object { $_.Oid.Value -eq '2.5.29.17' })
    if ($san.Count -ne 1) { return }
    $data = $san[0].RawData
    $offset = 0
    if ($data.Length -lt 2 -or $data[$offset++] -ne 0x30) { throw 'Invalid certificate subject alternative name.' }
    $length = Read-WinRMDerLength $data ([ref]$offset)
    $end = $offset + $length
    if ($end -ne $data.Length) { throw 'Invalid certificate subject alternative name.' }
    while ($offset -lt $end) {
        $tag = $data[$offset++]
        $size = Read-WinRMDerLength $data ([ref]$offset)
        if ($size -lt 0 -or $offset + $size -gt $end) { throw 'Invalid certificate subject alternative name.' }
        if ($tag -eq 0x87 -and ($size -eq 4 -or $size -eq 16)) {
            $bytes = [byte[]]::new($size)
            [Array]::Copy($data, $offset, $bytes, 0, $size)
            [System.Net.IPAddress]::new($bytes).ToString()
        }
        $offset += $size
    }
}

function Get-WinRMCertificateSha256 {
    param([System.Security.Cryptography.X509Certificates.X509Certificate2] $Certificate)
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        return [BitConverter]::ToString($sha.ComputeHash($Certificate.RawData)).Replace('-', '').ToLowerInvariant()
    } finally {
        $sha.Dispose()
    }
}

function Assert-WinRMCertificate {
    param(
        [System.Security.Cryptography.X509Certificates.X509Certificate2] $Certificate,
        [string] $Address,
        [string] $Sha256
    )
    if ((Get-WinRMCertificateSha256 $Certificate) -ne $Sha256.ToLowerInvariant()) {
        throw 'Certificate fingerprint does not match the approved certificate.'
    }
    $addresses = @(Get-WinRMCertificateIP $Certificate)
    if ($Address -and $addresses -notcontains ([System.Net.IPAddress]::Parse($Address).ToString())) {
        throw 'Certificate IP subject alternative name does not match the connection address.'
    }
    if (-not @($addresses | Where-Object { [System.Net.IPAddress]::Parse($_).AddressFamily -eq [System.Net.Sockets.AddressFamily]::InterNetwork }).Count) {
        throw 'Certificate must contain at least one IPv4 subject alternative name.'
    }
    $now = [DateTime]::UtcNow
    if ($Certificate.NotBefore.ToUniversalTime() -gt $now -or $Certificate.NotAfter.ToUniversalTime() -le $now) {
        throw 'Certificate is not currently valid.'
    }
    $eku = @($Certificate.Extensions | Where-Object { $_.Oid.Value -eq '2.5.29.37' })
    if ($eku.Count -ne 1 -or @($eku[0].EnhancedKeyUsages | Where-Object { $_.Value -eq '1.3.6.1.5.5.7.3.1' }).Count -eq 0) {
        throw 'Certificate must explicitly permit TLS server authentication.'
    }
    $rsa = [System.Security.Cryptography.X509Certificates.RSACertificateExtensions]::GetRSAPublicKey($Certificate)
    if ($null -eq $rsa) { throw 'An RSA certificate is required for WinRM.' }
    try {
        if ($rsa.KeySize -lt 2048) { throw 'The certificate RSA key must be at least 2048 bits.' }
    } finally {
        $rsa.Dispose()
    }
    $chain = [System.Security.Cryptography.X509Certificates.X509Chain]::new()
    try {
        $chain.ChainPolicy.RevocationMode = [System.Security.Cryptography.X509Certificates.X509RevocationMode]::Online
        $chain.ChainPolicy.VerificationFlags = [System.Security.Cryptography.X509Certificates.X509VerificationFlags]::NoFlag
        if (-not $chain.Build($Certificate)) { throw 'Certificate chain or revocation validation failed.' }
    } finally {
        $chain.Dispose()
    }
}
