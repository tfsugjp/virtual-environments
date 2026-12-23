function Test-AzurePublicNetworkRestrictions {
    [CmdletBinding()]
    param (
        [switch] $EnablePublicIp,
        [string[]] $AllowedSourceCidr,
        [int[]] $AllowedInboundPort
    )

    if (-not $EnablePublicIp) {
        if ($AllowedSourceCidr.Count -or $AllowedInboundPort.Count) {
            throw 'Public source ranges and ports require EnablePublicIp.'
        }
        return
    }
    if (-not $AllowedSourceCidr.Count -or -not $AllowedInboundPort.Count) {
        throw 'Public access requires explicit source CIDRs and TCP ports.'
    }
    if (($AllowedSourceCidr.Count * $AllowedInboundPort.Count) -gt 999) {
        throw 'The requested access exceeds the supported NSG rule limit.'
    }

    $networks = @{}
    foreach ($cidr in $AllowedSourceCidr) {
        if ($cidr -notmatch '^([^/%]+)/(\d{1,3})$') {
            throw 'Each public source must be a network CIDR.'
        }
        $ipText, $prefixText = $Matches[1], $Matches[2]
        $address = $null
        if (-not [System.Net.IPAddress]::TryParse($ipText, [ref] $address)) {
            throw 'Invalid public source IP address.'
        }
        $bytes = $address.GetAddressBytes()
        if (($bytes.Length -eq 4 -and $address.ToString() -cne $ipText) -or
            ($bytes.Length -eq 16 -and $address.IsIPv4MappedToIPv6)) {
            throw 'Use a canonical IPv4 or IPv6 network address.'
        }
        $prefix = [int] $prefixText
        $bits = ($bytes | ForEach-Object { [Convert]::ToString($_, 2).PadLeft(8, '0') }) -join ''
        if ($prefix -lt 1 -or $prefix -gt $bits.Length -or $bits.Substring($prefix).Contains('1')) {
            throw 'Public CIDRs must have a nonzero prefix and a network address.'
        }
        $key = "$($bits.Length):$($bits.Substring(0, $prefix))"
        if ($networks.ContainsKey($key)) { throw 'Duplicate public source CIDR.' }
        $networks[$key] = $true
    }

    # Reject a collection of individually valid ranges that covers an entire address family.
    foreach ($width in @(32, 128)) {
        for ($length = $width; $length -gt 0; $length--) {
            foreach ($key in @($networks.Keys)) {
                $parts = $key.Split(':')
                $prefixBits = $parts[1]
                if ([int] $parts[0] -ne $width -or $prefixBits.Length -ne $length -or -not $networks.ContainsKey($key)) { continue }
                $lastBit = $prefixBits.Substring($length - 1)
                $parent = $prefixBits.Substring(0, $length - 1)
                $sibling = if ($lastBit -eq '0') { "${width}:${parent}1" } else { "${width}:${parent}0" }
                if ($networks.ContainsKey($sibling)) {
                    $networks.Remove($key)
                    $networks.Remove($sibling)
                    $networks["${width}:$parent"] = $true
                }
            }
        }
        if ($networks.ContainsKey("${width}:")) {
            throw 'Public source CIDRs must not cover an entire address family.'
        }
    }
    $ports = @{}
    foreach ($port in $AllowedInboundPort) {
        if ($port -lt 1 -or $port -gt 65535 -or $ports.ContainsKey($port)) {
            throw 'Public TCP ports must be unique integers from 1 to 65535.'
        }
        $ports[$port] = $true
    }
}

function ConvertTo-AzurePackerNetworkAccess {
    [CmdletBinding()]
    param (
        [Parameter(Mandatory = $true)][object] $NetworkAccess,
        [Parameter(Mandatory = $true)][int] $CommunicatorPort
    )

    $fields = @('mode', 'virtual_network_name', 'virtual_network_resource_group_name', 'virtual_network_subnet_name', 'allowed_cidrs', 'allowed_ports')
    if ($NetworkAccess -is [Collections.IDictionary]) {
        $keys = @($NetworkAccess.Keys)
        $values = @{}
        foreach ($key in $keys) { $values[$key] = $NetworkAccess[$key] }
    }
    else {
        $keys = @($NetworkAccess.PSObject.Properties.Name)
        $values = @{}
        foreach ($key in $keys) { $values[$key] = $NetworkAccess.$key }
    }
    foreach ($key in $keys) {
        if ($key -cnotin $fields) { throw 'Unknown network access field.' }
    }
    if ($values.mode -cnotin @('private', 'public')) {
        throw 'Network access mode must be private or public.'
    }
    $networkFields = @('virtual_network_name', 'virtual_network_resource_group_name', 'virtual_network_subnet_name')
    foreach ($field in $networkFields) {
        if ($null -ne $values[$field] -and $values[$field] -isnot [string]) {
            throw 'Virtual network fields must be strings.'
        }
        $values[$field] = [string] $values[$field]
    }
    $cidrs = @($values.allowed_cidrs | Where-Object { $null -ne $_ })
    $ports = @($values.allowed_ports | Where-Object { $null -ne $_ })
    if ($values.mode -ceq 'private') {
        foreach ($field in $networkFields) {
            if ([string]::IsNullOrWhiteSpace($values[$field])) { throw 'Private access requires a virtual network, resource group and subnet.' }
        }
        if ($cidrs.Count -or $ports.Count) { throw 'Private access cannot specify public CIDRs or ports.' }
    }
    else {
        foreach ($field in $networkFields) {
            if (-not [string]::IsNullOrEmpty($values[$field])) { throw 'Public access cannot specify a virtual network.' }
        }
        if ($ports.Count -ne 1 -or $ports[0] -is [string] -or [string] $ports[0] -ne [string] $CommunicatorPort) {
            throw 'Public access must specify only the image communicator TCP port.'
        }
        foreach ($cidr in $cidrs) {
            if ($cidr -isnot [string]) { throw 'Public CIDRs must be strings.' }
        }
        Test-AzurePublicNetworkRestrictions -EnablePublicIp -AllowedSourceCidr $cidrs -AllowedInboundPort @($CommunicatorPort)
    }
    return [ordered]@{
        mode = $values.mode
        virtual_network_name = $values.virtual_network_name
        virtual_network_resource_group_name = $values.virtual_network_resource_group_name
        virtual_network_subnet_name = $values.virtual_network_subnet_name
        allowed_cidrs = @($cidrs)
        allowed_ports = @($ports)
    }
}
