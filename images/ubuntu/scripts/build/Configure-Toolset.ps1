################################################################################
##  File:  Configure-Toolset.ps1
##  Team:  CI-Build
##  Desc:  Configure toolset
################################################################################

$ErrorActionPreference = "Stop"

# Provisioning must never use the runner-writable cache, even if inherited.
$env:AGENT_TOOLSDIRECTORY = "/opt/hostedtoolcache"
$env:RUNNER_TOOL_CACHE = $env:AGENT_TOOLSDIRECTORY
$env:PATH = "/usr/sbin:/usr/bin:/sbin:/bin:/usr/local/sbin:/usr/local/bin"
$env:HOME = "/root"
$PSModuleAutoLoadingPreference = 'None'
$env:PSModulePath = "$PSHOME/Modules"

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
    Assert-ProtectedModuleTree -Path "$PSHOME/Modules"
    Assert-ProtectedModuleTree -Path '/usr/local/share/powershell/Modules'
    $env:PSModulePath = "/usr/local/share/powershell/Modules:$PSHOME/Modules"
}

if ([string]::IsNullOrWhiteSpace($env:HELPER_SCRIPTS)) {
    throw "HELPER_SCRIPTS must identify the build helper directory."
}
& /usr/bin/python3 -I "$env:HELPER_SCRIPTS/check-build-toolcache.py" $env:AGENT_TOOLSDIRECTORY
if ($LASTEXITCODE -ne 0) {
    throw "The protected build toolcache failed validation."
}

Initialize-ProtectedModulePath
$PSModuleAutoLoadingPreference = 'All'
Import-Module "$env:HELPER_SCRIPTS/../tests/Helpers.psm1"

function Get-TCToolVersionPath {
    param(
        [Parameter(Mandatory)]
        [string] $ToolName,
        [Parameter(Mandatory)]
        [string] $ToolVersion,
        [Parameter(Mandatory)]
        [string] $ToolArchitecture
    )

    if ($ToolName -notmatch '^[a-zA-Z0-9_-]+$' -or
        $ToolVersion -notmatch '^(?:\d+(?:\.(?:\d+|\*))*|\*)$' -or
        $ToolArchitecture -notmatch '^[a-zA-Z0-9_-]+$') {
        throw "Invalid toolcache path components."
    }

    $toolPath = Join-Path -Path $env:AGENT_TOOLSDIRECTORY -ChildPath $ToolName
    $toolPathVersion = Join-Path -Path $toolPath -ChildPath $ToolVersion
    $foundVersion = Get-Item $toolPathVersion | Sort-Object -Property { [version] $_.name } -Descending | Select-Object -First 1
    $installationDir = Join-Path -Path $foundVersion -ChildPath $ToolArchitecture

    if (-not (Test-Path -LiteralPath $installationDir -PathType Container)) {
        throw "Toolcache installation directory not found: $installationDir"
    }

    return $installationDir
}

function Add-GlobalEnvironmentVariable {
    param(
        [Parameter(Mandatory)]
        [string] $Name,
        [Parameter(Mandatory)]
        [string] $Value,
        [string] $FilePath = "/etc/environment"
    )

    $envVar = "{0}={1}" -f $Name, $Value
    Tee-Object -InputObject $envVar -FilePath $FilePath -Append
}

if ( Test-IsArm64 ) {
    $envVarTemplate = "GOROOT_{0}_{1}_AARCH64"
} else {
    $envVarTemplate = "GOROOT_{0}_{1}_X64"
}

Write-Host "Configure toolcache tools environment..."
$toolEnvConfigs = @{
    go = @{
        linkBinaries     = $true
        variableTemplate = $envVarTemplate
    }
}

# Get toolcache content from toolset
$tools = (Get-ToolsetContent).toolcache | Where-Object { $toolEnvConfigs.Keys -contains $_.name }

foreach ($tool in $tools) {
    $toolEnvConfig = $toolEnvConfigs[$tool.name]

    if (-not ([string]::IsNullOrEmpty($toolEnvConfig.variableTemplate))) {
        foreach ($toolVersion in $tool.versions) {
            Write-Host "Set $($tool.name) $toolVersion environment variable..."
            $toolPath = Get-TCToolVersionPath -ToolName $tool.name -ToolVersion $toolVersion -ToolArchitecture $tool.arch
            $envVariableName = $toolEnvConfig.variableTemplate -f $toolVersion.split(".")

            Add-GlobalEnvironmentVariable -Name $envVariableName -Value $toolPath
        }
    }

    # Invoke command and add env variable for the default tool version
    if (-not ([string]::IsNullOrEmpty($tool.default))) {
        $toolDefaultPath = Get-TCToolVersionPath -ToolName $tool.name -ToolVersion $tool.default -ToolArchitecture $tool.arch

        if (-not ([string]::IsNullOrEmpty($toolEnvConfig.defaultVariable))) {
            Write-Host "Set default $($toolEnvConfig.defaultVariable) for $($tool.name) $($tool.default) environment variable..."
            Add-GlobalEnvironmentVariable -Name $toolEnvConfig.defaultVariable -Value $toolDefaultPath
        }

        if ($toolEnvConfig.linkBinaries) {
            $binDirectory = Join-Path $toolDefaultPath "bin"
            foreach ($executable in (Get-ChildItem -LiteralPath $binDirectory -File)) {
                $linkPath = Join-Path "/usr/bin" $executable.Name
                # Check the link itself without following a possibly old runtime target.
                & /usr/bin/test -L $linkPath
                if ($LASTEXITCODE -ne 0) {
                    & /usr/bin/test -e $linkPath
                    if ($LASTEXITCODE -eq 0) {
                        throw "Refusing to replace a non-symlink: $linkPath"
                    }
                }

                Write-Host "Link $linkPath to $($executable.FullName)"
                & /usr/bin/ln -sfnT -- $executable.FullName $linkPath
                if ($LASTEXITCODE -ne 0) {
                    throw "Failed to create toolcache link: $linkPath"
                }
            }
        }
    }
}

Invoke-PesterTests -TestFile "Toolset" -TestName "Toolset"
