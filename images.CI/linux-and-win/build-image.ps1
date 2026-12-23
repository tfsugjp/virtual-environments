param(
    [String] [Parameter (Mandatory=$true)] $TemplatePath,
    [String] [Parameter (Mandatory=$true)] $BuildTemplateName,
    [String] [Parameter (Mandatory=$true)] $ClientId,
    [String] [Parameter (Mandatory=$false)] $ClientSecret,
    [String] [Parameter (Mandatory=$true)] $Location,
    [String] [Parameter (Mandatory=$true)] $ImageName,
    [String] [Parameter (Mandatory=$true)] $ImageResourceGroupName,
    [String] [Parameter (Mandatory=$true)] $TempResourceGroupName,
    [String] [Parameter (Mandatory=$true)] $SubscriptionId,
    [String] [Parameter (Mandatory=$true)] $TenantId,
    [String] [Parameter (Mandatory=$true)] $ImageOS, # e.g. "ubuntu22", "ubuntu24" or "win22", "win25"
    [String] [Parameter (Mandatory=$false)] $UseAzureCliAuth = "false",
    [String] [Parameter (Mandatory=$false)] $PluginVersion = "2.3.3",
    [String] [Parameter (Mandatory=$false)] $VirtualNetworkName,
    [String] [Parameter (Mandatory=$false)] $VirtualNetworkRG,
    [String] [Parameter (Mandatory=$false)] $VirtualNetworkSubnet,
    [String] [Parameter (Mandatory=$false)] $AllowedInboundIpAddresses = "[]",
    [String] [Parameter (Mandatory=$false)] $NetworkAccess = $env:AZURE_NETWORK_ACCESS,
    [hashtable] [Parameter (Mandatory=$false)] $Tags = @{},
    [String] [Parameter (Mandatory=$false)] $AmazonPluginVersion = "1.8.2"
)

if (-not (Test-Path $TemplatePath))
{
    Write-Error "'-TemplatePath' parameter is not valid. You have to specify correct Template Path"
    exit 1
}

$buildName = $($BuildTemplateName).Split(".")[1]
. (Join-Path $PSScriptRoot '../../helpers/AzureNetworkRestrictions.ps1')
if (-not [string]::IsNullOrWhiteSpace($AllowedInboundIpAddresses) -and $AllowedInboundIpAddresses.Trim() -ne '[]') {
    throw 'AllowedInboundIpAddresses is no longer supported. Specify NetworkAccess explicitly for public builds.'
}
$communicatorPort = if ($ImageOS -like 'win*') { 5986 } else { 22 }
if (-not [string]::IsNullOrWhiteSpace($NetworkAccess)) {
    if ($VirtualNetworkName -or $VirtualNetworkRG -or $VirtualNetworkSubnet) {
        throw 'Specify NetworkAccess or legacy private VNet parameters, not both.'
    }
    $network = $NetworkAccess | ConvertFrom-Json
} else {
    $network = @{
        mode                                = 'private'
        virtual_network_name                = if ($VirtualNetworkName) { $VirtualNetworkName } else { $env:VNET_NAME }
        virtual_network_resource_group_name = if ($VirtualNetworkRG) { $VirtualNetworkRG } else { $env:VNET_RESOURCE_GROUP }
        virtual_network_subnet_name         = if ($VirtualNetworkSubnet) { $VirtualNetworkSubnet } else { $env:VNET_SUBNET }
        allowed_cidrs                       = @()
        allowed_ports                       = @()
    }
}
$networkJson = ConvertTo-AzurePackerNetworkAccess -NetworkAccess $network -CommunicatorPort $communicatorPort |
    ConvertTo-Json -Depth 5 -Compress
$InstallPassword = [System.GUID]::NewGuid().ToString('N').ToUpperInvariant() +
    [System.GUID]::NewGuid().ToString('N').ToLowerInvariant() + 'Aa1'

$SensitiveData = @(
    'OSType',
    'StorageAccountLocation',
    'OSDiskUri',
    'OSDiskUriReadOnlySas',
    'TemplateUri',
    'TemplateUriReadOnlySas',
    ':  ->'
)

$azure_tags = $Tags | ConvertTo-Json -Compress

Write-Host "Show Packer Version"
packer --version

Write-Host "Download packer plugins"
packer plugins install github.com/hashicorp/azure $pluginVersion

if ($LASTEXITCODE -ne 0) {
    throw "Packer Azure plugin download failed."
}

if ($ImageOS -like "ubuntu*") {
    # Packer decodes all sources in the template directory, including unselected AWS sources.
    packer plugins install github.com/hashicorp/amazon $AmazonPluginVersion

    if ($LASTEXITCODE -ne 0) {
        throw "Packer Amazon plugin download failed."
    }
}

Write-Host "Validate packer template"
packer validate -syntax-only -only "$buildName.*" $TemplatePath

Write-Host "Build $buildName VM"
if ($ImageOS -like 'win*' -and [string]::IsNullOrWhiteSpace($env:AZURE_WINRM_PREFLIGHT_FILE)) {
    throw 'Windows builds require AZURE_WINRM_PREFLIGHT_FILE from Invoke-AzureWinRMPreflight.ps1.'
}
$previousClientSecret = [Environment]::GetEnvironmentVariable('PKR_VAR_client_secret', 'Process')
$previousInstallPassword = [Environment]::GetEnvironmentVariable('PKR_VAR_install_password', 'Process')
$previousNetworkAccess = [Environment]::GetEnvironmentVariable('PKR_VAR_network_access', 'Process')
try {
    [Environment]::SetEnvironmentVariable('PKR_VAR_client_secret', $ClientSecret, 'Process')
    [Environment]::SetEnvironmentVariable('PKR_VAR_install_password', $InstallPassword, 'Process')
    [Environment]::SetEnvironmentVariable('PKR_VAR_network_access', $networkJson, 'Process')
packer build    -only "$buildName.*" `
                -var "client_id=$ClientId" `
                -var "location=$Location" `
                -var "image_os=$ImageOS" `
                -var "managed_image_name=$ImageName" `
                -var "managed_image_resource_group_name=$ImageResourceGroupName" `
                -var "subscription_id=$SubscriptionId" `
                -var "temp_resource_group_name=$TempResourceGroupName" `
                -var "tenant_id=$TenantId" `
                -var "use_azure_cli_auth=$UseAzureCliAuth" `
                -var "azure_tags=$azure_tags" `
                -color=false `
                $TemplatePath `
        | Where-Object {
            #Filter sensitive data from Packer logs
            $currentString = $_
            $sensitiveString = $SensitiveData | Where-Object { $currentString -match $_ }
            $sensitiveString -eq $null
        }
    $buildExitCode = $LASTEXITCODE
} finally {
    [Environment]::SetEnvironmentVariable('PKR_VAR_client_secret', $previousClientSecret, 'Process')
    [Environment]::SetEnvironmentVariable('PKR_VAR_install_password', $previousInstallPassword, 'Process')
    [Environment]::SetEnvironmentVariable('PKR_VAR_network_access', $previousNetworkAccess, 'Process')
}
if ($buildExitCode -ne 0) { throw 'Packer build failed.' }
