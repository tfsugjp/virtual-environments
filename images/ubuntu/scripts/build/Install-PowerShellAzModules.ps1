################################################################################
##  File:  Install-PowerShellAzModules.ps1
##  Desc:  Install Az modules for PowerShell
################################################################################

$ErrorActionPreference = "Stop"
$PSModuleAutoLoadingPreference = 'None'
. "$PSScriptRoot/Initialize-ProvisioningEnvironment.ps1"
$ProgressPreference = "SilentlyContinue"

function Assert-ProtectedModuleTree {
    param([Parameter(Mandatory)] [string]$Path)

    & /usr/bin/python3 -I "$env:HELPER_SCRIPTS/check-build-toolcache.py" $Path
    if ($LASTEXITCODE -ne 0) { throw "Unsafe PowerShell module path: $Path" }
}

function Update-PSModulePath {
    param(
        [Parameter(Mandatory)] [string]$Path,
        [Parameter(Mandatory)] [AllowEmptyCollection()] [string[]]$ModulePaths
    )

    $lines = [System.IO.File]::ReadAllLines($Path)
    $paths = [System.Collections.Generic.List[string]]::new()
    $seen = [System.Collections.Generic.HashSet[string]]::new([StringComparer]::Ordinal)
    $found = $false
    foreach ($line in $lines) {
        if ($line -match '^PSModulePath=(.*)$') {
            $found = $true
            $value = $Matches[1].Trim()
            if ($value.Length -ge 2 -and (($value[0] -eq '"' -and $value[-1] -eq '"') -or
                    ($value[0] -eq "'" -and $value[-1] -eq "'"))) {
                $value = $value.Substring(1, $value.Length - 2)
            }
            foreach ($entry in $value.Split(':')) {
                if ($entry -and $seen.Add($entry)) { $paths.Add($entry) }
            }
        }
    }
    if (-not $found) {
        foreach ($entry in ($env:PSModulePath -split ':')) {
            if ($entry -and $seen.Add($entry)) { $paths.Add($entry) }
        }
    }
    foreach ($entry in $ModulePaths) {
        if ($entry -and $seen.Add($entry)) { $paths.Add($entry) }
    }

    $replacement = "PSModulePath=$($paths -join ':')"
    $updated = [System.Collections.Generic.List[string]]::new()
    $written = $false
    foreach ($line in $lines) {
        if ($line -match '^PSModulePath=') {
            if (-not $written) { $updated.Add($replacement); $written = $true }
        } else {
            $updated.Add($line)
        }
    }
    if (-not $written) { $updated.Add($replacement) }
    if (($lines -join "`n") -ceq ($updated -join "`n")) { return $false }
    [System.IO.File]::WriteAllLines($Path, $updated.ToArray(), [System.Text.UTF8Encoding]::new($false))
    return $true
}

function Test-AzureModuleVersion {
    param(
        [Parameter(Mandatory)] [string]$Name,
        [Parameter(Mandatory)] [version]$Version,
        [Parameter(Mandatory)] [string]$Path
    )

    $previousModulePath = $env:PSModulePath
    try {
        $prefix = [System.IO.Path]::GetFullPath($Path).TrimEnd([System.IO.Path]::DirectorySeparatorChar) +
            [System.IO.Path]::DirectorySeparatorChar
        $env:PSModulePath = $Path
        $installed = @(Get-Module -ListAvailable -Name $Name | Where-Object {
            $_.Version -eq $Version -and $_.ModuleBase -and
            $_.ModuleBase.StartsWith($prefix, [StringComparison]::Ordinal)
        })
        return [bool]$installed.Count
    } finally {
        $env:PSModulePath = $previousModulePath
    }
}

# Live provisioning never searches the shared system module directory.
if ($env:LIVE_HOST_PROVISIONING -eq 'true') {
    . "$PSScriptRoot/Private-PowerShellModules.ps1"
    Initialize-PrivatePowerShellModulePath
} else {
    Assert-ProtectedModuleTree -Path "$PSHOME/Modules"
    Assert-ProtectedModuleTree -Path '/usr/local/share/powershell/Modules'
    $env:PSModulePath = "/usr/local/share/powershell/Modules:$PSHOME/Modules"
}
$PSModuleAutoLoadingPreference = 'All'
Import-Module "$env:HELPER_SCRIPTS/../tests/Helpers.psm1"

if ($env:LIVE_HOST_PROVISIONING -eq 'true') {
    $requests = @()
    foreach ($module in (Get-ToolsetContent).azureModules) {
        foreach ($version in $module.versions) {
            $requests += @{ Name = $module.name; Version = $version }
        }
    }
    Install-PrivatePowerShellModules -Tree 'powershell-az-modules' -Requests $requests
    Initialize-PrivatePowerShellModulePath
    Invoke-PesterTests -TestFile "PowerShellModules" -TestName "AzureModules"
    exit 0
}

# Get modules content from toolset
$modules = (Get-ToolsetContent).azureModules
$installPSModulePath = "/usr/share"
$modulePaths = [System.Collections.Generic.List[string]]::new()

foreach ($module in $modules) {
    $moduleName = $module.name

    foreach ($version in $module.versions) {
        if ($moduleName -notmatch '^[A-Za-z0-9][A-Za-z0-9._-]*$' -or
                $version -notmatch '^[0-9]+(\.[0-9]+){1,3}$') {
            throw "Invalid Azure module name or version."
        }
        $modulePath = Join-Path -Path $installPSModulePath -ChildPath "${moduleName}_${version}"
        Assert-ProtectedModuleTree -Path $modulePath
        $modulePaths.Add($modulePath)
        if (-not (Test-AzureModuleVersion -Name $moduleName -Version $version -Path $modulePath)) {
            Write-Host "Installing $moduleName $version to $modulePath"
            & /usr/bin/install -d -o root -g root -m 0755 -- $modulePath
            if ($LASTEXITCODE -ne 0) { throw "Cannot create Azure module directory: $modulePath" }
            Save-Module -Path $modulePath -Name $moduleName -RequiredVersion $version -Force
            Assert-ProtectedModuleTree -Path $modulePath
        }
    }
}

if (Update-PSModulePath -Path '/etc/environment' -ModulePaths $modulePaths.ToArray()) {
    Write-Host 'Updated PSModulePath in /etc/environment.'
}

Invoke-PesterTests -TestFile "PowerShellModules" -TestName "AzureModules"
