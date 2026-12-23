$friendlyName = "IIS Express Development Certificate"
$certStore = "Cert:\LocalMachine\My"
$appId = "{214124cd-d05b-4309-9af9-9caa44b2b74a}"

function Test-IISExpressCertificate {
    param($Certificate)

    if (-not $Certificate -or $Certificate.FriendlyName -cne $friendlyName -or
        $Certificate.Subject -ine 'CN=localhost' -or $Certificate.Issuer -ine $Certificate.Subject -or
        -not $Certificate.HasPrivateKey -or $Certificate.NotBefore -gt (Get-Date) -or
        $Certificate.NotAfter -lt (Get-Date).AddDays(30)) { return $false }

    try {
        if ($Certificate.PublicKey.Oid.Value -ne '1.2.840.113549.1.1.1' -or
            $Certificate.SignatureAlgorithm.Value -notin @(
                '1.2.840.113549.1.1.11', '1.2.840.113549.1.1.12', '1.2.840.113549.1.1.13'
            )) { return $false }
        $rsa = [System.Security.Cryptography.X509Certificates.RSACertificateExtensions]::GetRSAPublicKey($Certificate)
        if (-not $rsa) { return $false }
        try { if ($rsa.KeySize -lt 3072) { return $false } }
        finally { $rsa.Dispose() }

        $dnsNames = @($Certificate.DnsNameList | ForEach-Object { $_.Unicode })
        if ($dnsNames.Count -ne 1 -or $dnsNames[0] -ine 'localhost' -or
            -not ($Certificate.Extensions | Where-Object { $_.Oid.Value -eq '2.5.29.17' })) { return $false }

        $usage = @($Certificate.Extensions | Where-Object { $_.Oid.Value -eq '2.5.29.15' })
        $eku = @($Certificate.Extensions | Where-Object { $_.Oid.Value -eq '2.5.29.37' })
        if ($usage.Count -ne 1 -or $eku.Count -ne 1) { return $false }
        $keyUsage = [System.Security.Cryptography.X509Certificates.X509KeyUsageExtension]::new($usage[0], $usage[0].Critical).KeyUsages
        $required = [System.Security.Cryptography.X509Certificates.X509KeyUsageFlags]::DigitalSignature -bor
            [System.Security.Cryptography.X509Certificates.X509KeyUsageFlags]::KeyEncipherment
        if (($keyUsage -band $required) -ne $required -or ($keyUsage -band (-bnot $required)) -ne 0) { return $false }
        $enhanced = [System.Security.Cryptography.X509Certificates.X509EnhancedKeyUsageExtension]::new($eku[0], $eku[0].Critical).EnhancedKeyUsages
        return $enhanced.Count -eq 1 -and $enhanced[0].Value -eq '1.3.6.1.5.5.7.3.1'
    } catch { return $false }
}

function Get-IISExpressBindingAction {
    param([string]$BindingText, [string[]]$OwnedThumbprints, [string[]]$ValidThumbprints)

    $hashes = @([regex]::Matches($BindingText, '(?i)\b[0-9a-f]{40}\b') | ForEach-Object { $_.Value })
    $hasAppId = $BindingText.IndexOf($appId, [StringComparison]::OrdinalIgnoreCase) -ge 0
    if ($hashes.Count -eq 0 -and -not $hasAppId) { return 'Add' }
    if ($hashes.Count -ne 1 -or -not $hasAppId -or $hashes[0] -notin $OwnedThumbprints) { return 'Preserve' }
    if ($hashes[0] -in $ValidThumbprints) { return 'Keep' }
    return 'Update'
}

function Get-IISExpressSslSnapshot {
    param([int]$Port)
    if (-not ('IISExpressSslBinding' -as [type])) {
        Add-Type -Path (Join-Path $PSScriptRoot 'IISExpressSslBinding.cs') -ErrorAction Stop
    }
    return [IISExpressSslBinding]::Read($Port)
}

function Get-IISExpressPolicyArguments {
    param($Snapshot)
    if (-not $Snapshot -or $Snapshot.HasExtended -or
        ($Snapshot.Store -and $Snapshot.Store -ine 'MY')) {
        throw 'Cannot preserve the SSL certificate store or extended policy'
    }
    $mode = [int64]$Snapshot.CheckMode
    $flags = [int64]$Snapshot.Flags
    # Reject unknown bits and settings without a netsh representation.
    $knownFlags = 1 -bor 2 -bor 8 -bor 16 -bor 32 -bor 64 -bor 128 -bor 256 -bor
        512 -bor 1024 -bor 2048 -bor 4096 -bor 16384
    if (($mode -band (-bnot 0x10007)) -or ($flags -band (-bnot $knownFlags)) -or
        (($mode -band 3) -eq 3) -or
        (($mode -band 4) -and $Snapshot.Freshness -eq 0) -or
        (-not ($mode -band 4) -and $Snapshot.Freshness -ne 0)) {
        throw 'Cannot represent the existing SSL certificate policy'
    }
    $arguments = @(
        'certstorename=MY'
        "verifyclientcertrevocation=$(if ($mode -band 1) { 'disable' } else { 'enable' })"
        "verifyrevocationwithcachedclientcertonly=$(if ($mode -band 2) { 'enable' } else { 'disable' })"
        "usagecheck=$(if ($mode -band 0x10000) { 'disable' } else { 'enable' })"
    )
    if ($mode -band 4) { $arguments += "revocationfreshnesstime=$($Snapshot.Freshness)" }
    $arguments += "urlretrievaltimeout=$($Snapshot.Timeout)"
    foreach ($pair in @(
        @{ Name = 'sslctlidentifier'; Value = $Snapshot.CtlIdentifier }
        @{ Name = 'sslctlstorename'; Value = $Snapshot.CtlStore }
    )) {
        if ($null -ne $pair.Value) {
            if ($pair.Value -notmatch '^[A-Za-z0-9_.-]+$') { throw 'Cannot represent the SSL CTL policy' }
            $arguments += "$($pair.Name)=$($pair.Value)"
        }
    }
    foreach ($pair in @(
        @{ Mask = 1; Name = 'dsmapperusage' }, @{ Mask = 2; Name = 'clientcertnegotiation' },
        @{ Mask = 8; Name = 'reject' }, @{ Mask = 16; Name = 'disablehttp2' },
        @{ Mask = 32; Name = 'disablequic' }, @{ Mask = 64; Name = 'disabletls13' },
        @{ Mask = 128; Name = 'disableocspstapling' }, @{ Mask = 256; Name = 'enabletokenbinding' },
        @{ Mask = 512; Name = 'logextendedevents' }, @{ Mask = 1024; Name = 'disablelegacytls' },
        @{ Mask = 2048; Name = 'enablesessionticket' }, @{ Mask = 4096; Name = 'disabletls12' },
        @{ Mask = 16384; Name = 'disablesessionid' }
    )) {
        $value = if ($flags -band $pair.Mask) { 'enable' } else { 'disable' }
        $arguments += "$($pair.Name)=$value"
    }
    return $arguments
}

function Assert-IISExpressNetshArguments {
    param([string[]]$Arguments)
    $help = @(& netsh.exe http update sslcert '?' 2>&1) -join [Environment]::NewLine
    foreach ($argument in $Arguments) {
        $name = $argument.Split('=')[0]
        if ($help -notmatch ([regex]::Escape($name) + '=')) {
            throw "This netsh version cannot preserve SSL policy parameter $name"
        }
    }
}

function Invoke-IISExpressSslUpdate {
    param([int]$Port, $Before, [string]$Thumbprint)
    $arguments = @(Get-IISExpressPolicyArguments $Before)
    Assert-IISExpressNetshArguments (@('ipport=', 'appid=', 'certhash=') + $arguments)
    $current = Get-IISExpressSslSnapshot $Port
    if (-not $Before.SameRecord($current)) { throw "SSL binding changed before update on port $Port" }
    $endpoint = "ipport=0.0.0.0:$Port"
    $application = "appid={$($Before.AppId)}"
    try {
        & netsh.exe http update sslcert $endpoint $application "certhash=$Thumbprint" @arguments | Out-Host
        if ($LASTEXITCODE -ne 0) { throw "netsh returned $LASTEXITCODE" }
        $after = Get-IISExpressSslSnapshot $Port
        if (-not $Before.SamePolicy($after) -or $after.Hash -ine $Thumbprint) {
            throw 'SSL binding verification failed'
        }
    } catch {
        $failure = $_.Exception.Message
        try { $current = Get-IISExpressSslSnapshot $Port }
        catch { throw "Update failed on port $Port ($failure); cannot inspect binding for restoration: $($_.Exception.Message)" }
        if ($Before.SameRecord($current)) { throw "Update failed on port $Port ($failure); original binding is unchanged" }
        if (-not $current -or $current.AppId -ne $Before.AppId -or $current.Hash -ine $Thumbprint -or $current.HasExtended) {
            throw "Update failed on port $Port ($failure); binding changed or has unknown policy, refusing restoration"
        }
        try {
            # Restore only while the binding still references our certificate.
            $null = @(Get-IISExpressPolicyArguments $current)
            $restore = @(Get-IISExpressPolicyArguments $Before)
            Assert-IISExpressNetshArguments (@('ipport=', 'appid=', 'certhash=') + $restore)
            $check = Get-IISExpressSslSnapshot $Port
            if (-not $current.SameRecord($check)) { throw 'Binding changed before restoration' }
            & netsh.exe http update sslcert $endpoint $application "certhash=$($Before.Hash)" @restore | Out-Host
            if ($LASTEXITCODE -ne 0) { throw "netsh returned $LASTEXITCODE" }
            if (-not $Before.SameRecord((Get-IISExpressSslSnapshot $Port))) { throw 'Restored binding did not verify' }
        } catch { throw "Update failed on port $Port ($failure); restoration failed: $($_.Exception.Message)" }
        throw "Update failed on port $Port ($failure); original binding restored"
    }
}

$existing = @(Get-ChildItem -Path $certStore | Where-Object {
    $_.FriendlyName -ceq $friendlyName -and $_.Subject -ieq 'CN=localhost'
})
$valid = @($existing | Where-Object { Test-IISExpressCertificate $_ } | Sort-Object NotAfter -Descending)
$cert = $valid | Select-Object -First 1
$ownedThumbprints = @($existing | ForEach-Object { $_.Thumbprint })
$validThumbprints = @($valid | ForEach-Object { $_.Thumbprint })

# Inspect every binding before creating a certificate or changing HTTP.sys.
$planned = @{}
foreach ($port in 44300..44399) {
    $endpoint = "ipport=0.0.0.0:$port"
    $binding = @(& netsh.exe http show sslcert $endpoint 2>&1) -join [Environment]::NewLine
    $action = Get-IISExpressBindingAction -BindingText $binding -OwnedThumbprints $ownedThumbprints -ValidThumbprints $validThumbprints
    if ($action -eq 'Update') {
        $snapshot = Get-IISExpressSslSnapshot $port
        if (-not $snapshot -or $snapshot.AppId -ne [Guid]$appId -or $snapshot.Hash -notin $ownedThumbprints) {
            throw "Cannot verify IIS Express SSL binding ownership on port $port"
        }
        $policy = @(Get-IISExpressPolicyArguments $snapshot)
        Assert-IISExpressNetshArguments (@('ipport=', 'appid=', 'certhash=') + $policy)
        $planned[$port] = $snapshot
    }
}

if (-not $cert) {
    Write-Host "Creating a TLS certificate for $friendlyName"
    $parameters = @{
        Subject = 'localhost'
        DnsName = 'localhost'
        KeyAlgorithm = 'RSA'
        KeyLength = 3072
        NotBefore = (Get-Date).AddMinutes(-5)
        NotAfter = (Get-Date).AddYears(5)
        CertStoreLocation = $certStore
        FriendlyName = $friendlyName
        HashAlgorithm = 'SHA256'
        KeyUsage = 'DigitalSignature', 'KeyEncipherment'
        TextExtension = @('2.5.29.37={text}1.3.6.1.5.5.7.3.1')
    }
    $created = New-SelfSignedCertificate @parameters
    $cert = Get-Item -LiteralPath (Join-Path $certStore $created.Thumbprint)
    if (-not (Test-IISExpressCertificate $cert)) {
        Remove-Item -LiteralPath $cert.PSPath -Confirm:$false
        throw 'The new IIS Express certificate does not meet the TLS requirements'
    }
}

# Add only missing bindings. HTTP.sys rejects an existing IP:port, including
# one created after the inspection, without replacing it.
$ownedThumbprints += $cert.Thumbprint
$validThumbprints += $cert.Thumbprint
foreach ($port in 44300..44399) {
    $endpoint = "ipport=0.0.0.0:$port"
    $binding = @(& netsh.exe http show sslcert $endpoint 2>&1) -join [Environment]::NewLine
    $action = Get-IISExpressBindingAction -BindingText $binding -OwnedThumbprints $ownedThumbprints -ValidThumbprints $validThumbprints
    if ($action -eq 'Preserve') {
        Write-Warning "Preserving an unrelated or unrecognized SSL binding on port $port"
        continue
    }
    if ($action -eq 'Keep') { continue }

    if ($action -eq 'Update') {
        if (-not $planned.ContainsKey($port)) { throw "SSL binding appeared on port $port; refusing update" }
        Invoke-IISExpressSslUpdate -Port $port -Before $planned[$port] -Thumbprint $cert.Thumbprint
    } else {
        & netsh.exe http add sslcert $endpoint "certhash=$($cert.Thumbprint)" "appid=$appId" 'certstorename=MY'
        if ($LASTEXITCODE -ne 0) { throw "Failed to add IIS Express SSL binding on port $port" }
    }
    $verified = @(& netsh.exe http show sslcert $endpoint 2>&1) -join [Environment]::NewLine
    if ((Get-IISExpressBindingAction -BindingText $verified -OwnedThumbprints $ownedThumbprints -ValidThumbprints $validThumbprints) -ne 'Keep') {
        throw "Could not verify IIS Express SSL binding on port $port"
    }
}
