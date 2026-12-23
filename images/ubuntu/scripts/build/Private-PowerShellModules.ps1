# Manage live PowerShell modules in private, root-owned provisioning trees.
$script:PrivateModulesRoot = '/opt/runner-provisioning/powershell-modules'
$script:PrivateAzModulesRoot = '/opt/runner-provisioning/powershell-az-modules'

function Assert-PrivatePowerShellTree {
    param([Parameter(Mandatory)] [string]$Path)

    & /usr/bin/python3 -I "$env:HELPER_SCRIPTS/check-build-toolcache.py" $Path
    if ($LASTEXITCODE -ne 0) { throw "Unsafe PowerShell module path: $Path" }
}

function Initialize-PrivatePowerShellModulePath {
    Assert-PrivatePowerShellTree -Path "$PSHOME/Modules"
    Assert-PrivatePowerShellTree -Path $script:PrivateModulesRoot
    Assert-PrivatePowerShellTree -Path $script:PrivateAzModulesRoot
    $env:PSModulePath = @($script:PrivateAzModulesRoot, $script:PrivateModulesRoot, "$PSHOME/Modules") -join ':'
    # Use the bundled resource manager, which does not require a NuGet provider.
    $resourceManifest = "$PSHOME/Modules/Microsoft.PowerShell.PSResourceGet/Microsoft.PowerShell.PSResourceGet.psd1"
    Import-Module -Name $resourceManifest -ErrorAction Stop
    $resourceModule = Get-Module -Name Microsoft.PowerShell.PSResourceGet
    if (-not $resourceModule -or $resourceModule.Version -lt [version]'1.1.0') {
        throw 'The bundled PSResourceGet module must be version 1.1.0 or newer.'
    }
}

function Assert-OfficialPowerShellGallery {
    $gallery = Get-PSResourceRepository -Name PSGallery -ErrorAction Stop
    if (-not $gallery -or $gallery.Uri.ToString().TrimEnd('/') -ne 'https://www.powershellgallery.com/api/v2') {
        throw 'PSGallery must use the official PowerShell Gallery endpoint.'
    }
}

function Resolve-PrivatePowerShellModules {
    param([Parameter(Mandatory)] [object[]]$Requests)

    foreach ($request in $Requests) {
        $name = [string]$request.Name
        $version = [string]$request.Version
        if ($name -notmatch '^[A-Za-z0-9][A-Za-z0-9._-]*$') {
            throw "Invalid PowerShell module name: $name"
        }
        if (-not $version) {
            $release = Find-PSResource -Name $name -Type Module -Repository PSGallery -ErrorAction Stop
            if (-not $release) { throw "No Gallery release found for $name." }
            $version = $release.Version.ToString()
        }
        if ($version -notmatch '^[0-9]+(\.[0-9]+){1,3}$') {
            throw "Invalid PowerShell module version: $name $version"
        }
        @{ Name = $name; Version = $version }
    }
}

function Test-PrivatePowerShellModules {
    param(
        [Parameter(Mandatory)] [string]$Root,
        [Parameter(Mandatory)] [object[]]$Requests
    )

    $previousPath = $env:PSModulePath
    try {
        $env:PSModulePath = @($Root, "$PSHOME/Modules") -join ':'
        $prefix = $Root.TrimEnd('/') + '/'
        foreach ($request in $Requests) {
            $found = @(Get-Module -ListAvailable -Name $request.Name | Where-Object {
                $_.Version -eq [version]$request.Version -and $_.ModuleBase -and
                $_.ModuleBase.StartsWith($prefix, [StringComparison]::Ordinal)
            })
            if (-not $found.Count) { return $false }
            if ($found[0].Path.EndsWith('.psd1', [StringComparison]::OrdinalIgnoreCase)) {
                try {
                    Test-ModuleManifest -Path $found[0].Path -ErrorAction Stop | Out-Null
                } catch {
                    return $false
                }
            }
        }
        return $true
    } finally {
        $env:PSModulePath = $previousPath
    }
}

function Install-PrivatePowerShellModules {
    param(
        [Parameter(Mandatory)] [ValidateSet('powershell-modules', 'powershell-az-modules')] [string]$Tree,
        [Parameter(Mandatory)] [object[]]$Requests
    )

    Assert-OfficialPowerShellGallery
    $resolved = @(Resolve-PrivatePowerShellModules -Requests $Requests)
    if (-not $resolved.Count) { throw 'No PowerShell modules were requested.' }
    $destination = "/opt/runner-provisioning/$Tree"
    Assert-PrivatePowerShellTree -Path $destination
    if (Test-PrivatePowerShellModules -Root $destination -Requests $resolved) { return }

    $stage = & /bin/bash -e -c 'source "$1/build-toolcache.sh"; prepare_build_toolcache "$1" >/dev/null; create_build_toolcache_stage' bash $env:HELPER_SCRIPTS
    if ($LASTEXITCODE -ne 0 -or $stage -notmatch '^/opt/\.build-toolcache\.[A-Za-z0-9]+$') {
        throw 'Cannot create private PowerShell module staging directory.'
    }
    $permissions = & /usr/bin/stat -c '%u:%a' -- $stage
    if ($LASTEXITCODE -ne 0 -or $permissions -ne '0:700') {
        throw 'PowerShell module staging directory must be private and root-owned.'
    }
    try {
        $payload = "$stage/$Tree"
        & /usr/bin/install -d -o root -g root -m 0755 -- $payload
        if ($LASTEXITCODE -ne 0) { throw 'Cannot create PowerShell module staging tree.' }
        $temporary = "$stage/resource-temp"
        & /usr/bin/install -d -o root -g root -m 0700 -- $temporary
        if ($LASTEXITCODE -ne 0) { throw 'Cannot create private resource staging directory.' }
        foreach ($request in $resolved) {
            Write-Host "Saving $($request.Name) $($request.Version) from PSGallery"
            # PSResourceGet saves dependencies and uses only the private stage.
            $parameters = @{
                Name = $request.Name
                Version = $request.Version
                Path = $payload
                TemporaryPath = $temporary
                Repository = 'PSGallery'
                TrustRepository = $true
                AcceptLicense = $true
                Confirm = $false
                ErrorAction = 'Stop'
            }
            Save-PSResource @parameters
        }
        Assert-PrivatePowerShellTree -Path $payload
        if (-not (Test-PrivatePowerShellModules -Root $payload -Requests $resolved)) {
            throw 'Staged PowerShell modules do not match the requested versions.'
        }
        & /bin/bash -e -c 'source "$1/build-toolcache.sh"; publish_provisioning_tree "$1" "$2" "$3"' bash $env:HELPER_SCRIPTS $payload $Tree
        if ($LASTEXITCODE -ne 0) { throw 'Cannot publish the protected PowerShell module tree.' }
        Assert-PrivatePowerShellTree -Path $destination
    } finally {
        & /usr/bin/rm -rf --one-file-system -- $stage
        if ($LASTEXITCODE -ne 0) { throw 'Cannot remove the private PowerShell module stage.' }
    }
}
