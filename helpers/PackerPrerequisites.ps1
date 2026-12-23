function Initialize-PackerTemplate {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string] $PackerPath,
        [Parameter(Mandatory = $true)][string] $TemplatePath,
        [string] $AzurePluginVersion = '2.6.5',
        [string] $AmazonPluginVersion = '1.8.2'
    )

    if ($AzurePluginVersion -ne '2.6.5' -or $AmazonPluginVersion -ne '1.8.2') {
        throw 'Plugin versions must match the template constraints.'
    }
    $previousLog = [Environment]::GetEnvironmentVariable('PACKER_LOG', 'Process')
    $previousLogPath = [Environment]::GetEnvironmentVariable('PACKER_LOG_PATH', 'Process')
    try {
        [Environment]::SetEnvironmentVariable('PACKER_LOG', $null, 'Process')
        [Environment]::SetEnvironmentVariable('PACKER_LOG_PATH', $null, 'Process')
        $versionText = (& $PackerPath version | Out-String)
        if ($LASTEXITCODE -ne 0 -or $versionText -notmatch '(?m)^Packer v(\d+\.\d+\.\d+)(?:\s|$)') {
            throw 'Unable to determine the Packer version.'
        }
        if ([version] $Matches[1] -lt [version] '1.14.0') {
            throw 'Packer 1.14.0 or newer is required to install the pinned plugins.'
        }
        & $PackerPath init $TemplatePath
        if ($LASTEXITCODE -ne 0) { throw 'Packer template initialization failed.' }
    } finally {
        [Environment]::SetEnvironmentVariable('PACKER_LOG', $previousLog, 'Process')
        [Environment]::SetEnvironmentVariable('PACKER_LOG_PATH', $previousLogPath, 'Process')
    }
}
