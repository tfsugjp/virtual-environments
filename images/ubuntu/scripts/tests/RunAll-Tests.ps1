if ($env:LIVE_HOST_PROVISIONING -eq 'true') {
    # PowerShell adds shared module paths during startup. Reset them before
    # importing any modules or allowing module auto-loading.
    $PSModuleAutoLoadingPreference = 'None'
    if ($PSHOME -ne '/opt/microsoft/powershell/7') {
        throw "Unexpected PowerShell installation: $PSHOME"
    }
    $privateModulePaths = @(
        '/opt/runner-provisioning/powershell-az-modules'
        '/opt/runner-provisioning/powershell-modules'
        "$PSHOME/Modules"
    )
    foreach ($path in @($PSHOME) + $privateModulePaths) {
        & /usr/bin/python3 -I "$PSScriptRoot/../helpers/check-build-toolcache.py" $path
        if ($LASTEXITCODE -ne 0) { throw "Unsafe PowerShell module path: $path" }
    }
    $env:PSModulePath = $privateModulePaths -join ':'
    $PSModuleAutoLoadingPreference = 'All'
}

Import-Module "$PSScriptRoot/Helpers.psm1" -DisableNameChecking

Invoke-PesterTests "*"
