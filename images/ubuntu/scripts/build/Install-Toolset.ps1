################################################################################
##  File:  Install-Toolset.ps1
##  Team:  CI-Build
##  Desc:  Install toolset
################################################################################

$ErrorActionPreference = "Stop"
$PSModuleAutoLoadingPreference = 'None'
. "$PSScriptRoot/Initialize-ProvisioningEnvironment.ps1"

# Provisioning must never use the runner-writable cache, even if inherited.
$env:AGENT_TOOLSDIRECTORY = "/opt/hostedtoolcache"
$env:RUNNER_TOOL_CACHE = $env:AGENT_TOOLSDIRECTORY

function Assert-ProtectedModuleTree {
    param([Parameter(Mandatory)] [string]$Path)

    if ([string]::IsNullOrWhiteSpace($env:HELPER_SCRIPTS)) {
        throw "HELPER_SCRIPTS must identify the build helper directory."
    }
    & /usr/bin/python3 -I "$env:HELPER_SCRIPTS/check-build-toolcache.py" $Path
    if ($LASTEXITCODE -ne 0) {
        throw "Unsafe PowerShell module path: $Path"
    }
}

function Initialize-ProtectedModulePath {
    # Validate each tree before allowing PowerShell to auto-load from it.
    if ($env:LIVE_HOST_PROVISIONING -eq 'true') {
        Initialize-PrivatePowerShellModulePath
        return
    }
    Assert-ProtectedModuleTree -Path "$PSHOME/Modules"
    Assert-ProtectedModuleTree -Path '/usr/local/share/powershell/Modules'
    $env:PSModulePath = "/usr/local/share/powershell/Modules:$PSHOME/Modules"
}

if ($env:LIVE_HOST_PROVISIONING -eq 'true') {
    . "$PSScriptRoot/Private-PowerShellModules.ps1"
}

function Assert-BuildToolcache {
    if ([string]::IsNullOrWhiteSpace($env:HELPER_SCRIPTS)) {
        throw "HELPER_SCRIPTS must identify the build helper directory."
    }

    & /usr/bin/python3 -I "$env:HELPER_SCRIPTS/check-build-toolcache.py" $env:AGENT_TOOLSDIRECTORY
    if ($LASTEXITCODE -ne 0) {
        throw "The protected build toolcache failed validation."
    }
}

Initialize-ProtectedModulePath
$PSModuleAutoLoadingPreference = 'All'
Assert-BuildToolcache
Import-Module "$env:HELPER_SCRIPTS/../tests/Helpers.psm1"

function Install-Asset {
    param(
        [Parameter(Mandatory = $true)]
        [object] $ReleaseAsset
    )

    # Keep downloads and extracted scripts in a private directory during root execution.
    $tempDirectory = & /usr/bin/mktemp -d /tmp/toolset.XXXXXXXXXX
    if ($LASTEXITCODE -ne 0 -or $tempDirectory -notmatch '^/tmp/toolset\.[A-Za-z0-9]+$') {
        throw "Unable to create a private toolset installation directory."
    }
    $tempPermissions = & /usr/bin/stat -c '%u:%a' -- $tempDirectory
    if ($LASTEXITCODE -ne 0 -or $tempPermissions -ne '0:700') {
        throw "The toolset installation directory is not private and root-owned."
    }
    try {
        Write-Host "Download $($ReleaseAsset.filename)"
        $assetArchivePath = Invoke-DownloadWithRetry $ReleaseAsset.download_url -DestinationPath (Join-Path $tempDirectory "asset.tar.gz")

        Write-Host "Extract $($ReleaseAsset.filename) content..."
        $assetFolderPath = Join-Path $tempDirectory "extract"
        New-Item -ItemType Directory -Path $assetFolderPath | Out-Null
        & /usr/bin/tar -xzf $assetArchivePath -C $assetFolderPath
        if ($LASTEXITCODE -ne 0) {
            throw "Failed to extract $($ReleaseAsset.filename)."
        }

        Write-Host "Invoke installation script..."
        Push-Location -Path $assetFolderPath
        try {
            & /usr/bin/env -i "PATH=$env:PATH" "HOME=/root" "LANG=C.UTF-8" `
                "SUDO_USER=root" "SUDO_UID=0" "SUDO_GID=0" `
                "AGENT_TOOLSDIRECTORY=$env:AGENT_TOOLSDIRECTORY" "RUNNER_TOOL_CACHE=$env:RUNNER_TOOL_CACHE" `
                "TMPDIR=$tempDirectory" "RUNNER_TEMP=$tempDirectory" /bin/bash ./setup.sh
            if ($LASTEXITCODE -ne 0) {
                throw "Toolset installation failed for $($ReleaseAsset.filename)."
            }
        } finally {
            Pop-Location
        }
    } finally {
        & /usr/bin/rm -rf --one-file-system -- $tempDirectory
        if ($LASTEXITCODE -ne 0) {
            throw "Failed to remove the private toolset installation directory."
        }
    }

    Assert-BuildToolcache
}

# Get toolcache content from toolset
$tools = (Get-ToolsetContent).toolcache | Where-Object { $_.url -ne $null }

foreach ($tool in $tools) {
    # Get versions manifest for current tool
    $assets = Invoke-RestMethod $tool.url

    # Get github release asset for each version
    foreach ($toolVersion in $tool.versions) {
        $asset = $assets | Where-Object { ($_.version -like $toolVersion) -and ($_.version -as [version] -ne $null) } `
            | Select-Object -ExpandProperty files `
            | Where-Object { ($_.platform -eq $tool.platform) -and ($_.arch -eq $tool.arch) -and ($_.platform_version -eq $tool.platform_version) } `
            | Select-Object -First 1

        if (-not $asset) {
            Write-Host "Asset for $($tool.name) $toolVersion $($tool.arch) not found in versions manifest"
            exit 1
        }

        Write-Host "Installing $($tool.name) $toolVersion $($tool.arch)..."
        Install-Asset -ReleaseAsset $asset
    }
}
