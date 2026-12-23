################################################################################
##  File:  Install-PowerShellModules.ps1
##  Desc:  Install modules for PowerShell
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
    $requests = @(@{ Name = 'PowerShellGet'; Version = $null })
    foreach ($module in (Get-ToolsetContent).powershellModules) {
        if ($module.versions) {
            foreach ($version in $module.versions) {
                $requests += @{ Name = $module.name; Version = $version }
            }
        } else {
            $requests += @{ Name = $module.name; Version = $null }
        }
    }
    Install-PrivatePowerShellModules -Tree 'powershell-modules' -Requests $requests
    Initialize-PrivatePowerShellModulePath
    Invoke-PesterTests -TestFile "PowerShellModules" -TestName "PowerShellModules"
    exit 0
}

function Install-RequiredSystemModule {
    param(
        [Parameter(Mandatory)] [string]$Name,
        [string]$Version
    )

    # Unpinned modules continue to follow the latest stable Gallery release.
    if (-not $Version) {
        $release = Find-Module -Name $Name -Repository PSGallery -ErrorAction Stop
        if (-not $release) { throw "No Gallery release found for $Name." }
        $Version = $release.Version.ToString()
    }
    $moduleRoot = '/usr/local/share/powershell/Modules/'
    $installed = @(Get-Module -ListAvailable -Name $Name | Where-Object {
        $_.Version -eq [version]$Version -and $_.ModuleBase -and
        $_.ModuleBase.StartsWith($moduleRoot, [StringComparison]::Ordinal)
    })
    if ($installed.Count) { return }

    Write-Host "Installing $Name $Version"
    $parameters = @{
        Name = $Name
        RequiredVersion = $Version
        Scope = 'AllUsers'
        Repository = 'PSGallery'
        Force = $true
        Confirm = $false
    }
    if ($Name -ne 'PowerShellGet') { $parameters.SkipPublisherCheck = $true }
    Install-Module @parameters
    Assert-ProtectedModuleTree -Path $moduleRoot.TrimEnd('/')
}

# Specifies the installation policy
Set-PSRepository -InstallationPolicy Trusted -Name PSGallery

# Update PowerShellGet before installing the remaining modules when needed.
Install-RequiredSystemModule -Name PowerShellGet

# Install PowerShell modules
$modules = (Get-ToolsetContent).powershellModules

foreach($module in $modules) {
    $moduleName = $module.name

    if ($module.versions) {
        foreach ($version in $module.versions) {
            Install-RequiredSystemModule -Name $moduleName -Version $version
        }
    } else {
        Install-RequiredSystemModule -Name $moduleName
    }
}

Invoke-PesterTests -TestFile "PowerShellModules" -TestName "PowerShellModules"
