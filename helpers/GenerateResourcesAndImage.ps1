import-module az.Resources
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'AzureNetworkRestrictions.ps1')
. (Join-Path $PSScriptRoot 'PackerPrerequisites.ps1')

enum ImageType {
    Windows2022         = 1
    Windows2025         = 2
    Windows2025_vs2026  = 3
    Ubuntu2204          = 4
    Ubuntu2404          = 5
    Ubuntu2604          = 6
}

Function Get-PackerTemplate {
    param (
        [Parameter(Mandatory = $True)]
        [string] $RepositoryRoot,
        [Parameter(Mandatory = $True)]
        [ImageType] $ImageType
    )

    switch ($ImageType) {
        # Note: Double Join-Path is required to support PowerShell 5.1
        ([ImageType]::Windows2022) {
            $relativeTemplatePath = Join-Path (Join-Path "windows" "templates") "build.windows-2022.pkr.hcl"
            $imageOS = "win22"
        }
        ([ImageType]::Windows2025) {
            $relativeTemplatePath = Join-Path (Join-Path "windows" "templates") "build.windows-2025.pkr.hcl"
            $imageOS = "win25"
        }
        ([ImageType]::Windows2025_vs2026) {
            $relativeTemplatePath = Join-Path (Join-Path "windows" "templates") "build.windows-2025-vs2026.pkr.hcl"
            $imageOS = "win25-vs2026"
        }
        ([ImageType]::Ubuntu2204) {
            $relativeTemplatePath = Join-Path (Join-Path "ubuntu" "templates") "build.ubuntu-22_04.pkr.hcl"
            $imageOS = "ubuntu22"
        }
        ([ImageType]::Ubuntu2404) {
            $relativeTemplatePath = Join-Path (Join-Path "ubuntu" "templates") "build.ubuntu-24_04.pkr.hcl"
            $imageOS = "ubuntu24"
        }
        ([ImageType]::Ubuntu2604) {
            $relativeTemplatePath = Join-Path (Join-Path "ubuntu" "templates") "build.ubuntu-26_04.pkr.hcl"
            $imageOS = "ubuntu26"
        }
        default { throw "Unknown type of image" }
    }

    $imageTemplatePath = [IO.Path]::Combine($RepositoryRoot, "images", $relativeTemplatePath)
    # Specific template selection using Packer's "-only" functionality
    $buildName = [IO.Path]::GetFileName($imageTemplatePath).Split(".")[1]

    if (-not (Test-Path $imageTemplatePath)) {
        throw "Template for image '$ImageType' doesn't exist on path '$imageTemplatePath'."
    }

    return [PSCustomObject] @{
        "BuildName" = $buildName
        "ImageOS"   = $imageOS
        "Path"      = [IO.Path]::GetDirectoryName($imageTemplatePath)
    }
}

Function Show-LatestCommit {
    [CmdletBinding()]
    param()

    process {
        $latestCommit = (git --no-pager log --pretty=format:"Date: %cd; Commit: %H - %s; Author: %an <%ae>" -1)
        Write-Host "Latest commit: $latestCommit."
    }
}

function Get-GitHubActionsOidcIdToken {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $True)]
        [string] $RequestUrl,
        [Parameter(Mandatory = $True)]
        [string] $RequestToken
    )

    $uri = $null
    if (-not [Uri]::TryCreate($RequestUrl, [UriKind]::Absolute, [ref] $uri) -or
        $uri.Scheme -ne 'https' -or -not $uri.IsDefaultPort -or $uri.UserInfo -or $uri.Fragment -or
        $uri.DnsSafeHost -notmatch '^([a-z0-9-]+[.])*actions[.]githubusercontent[.]com$' -or
        $uri.Query -match '(^|[?&])audience=') {
        throw 'The GitHub Actions OIDC request endpoint is invalid.'
    }
    $Audience = 'api://AzureADTokenExchange'
    $separator = if ($RequestUrl -match '\?') { '&' } else { '?' }
    $urlWithAudience = "${RequestUrl}${separator}audience=$([System.Uri]::EscapeDataString($Audience))"
    $headers = @{ Authorization = "Bearer $RequestToken" }

    try {
        $response = Invoke-RestMethod -Method Get -Uri $urlWithAudience -Headers $headers -MaximumRedirection 0 -ErrorAction Stop -Verbose:$false -Debug:$false
    }
    catch {
        throw "Failed to request GitHub Actions OIDC ID token. Ensure workflow permissions include 'id-token: write'."
    }

    if ($response.value -isnot [string] -or $response.value -notmatch '^[A-Za-z0-9_-]+[.][A-Za-z0-9_-]+[.][A-Za-z0-9_-]+$') {
        throw 'GitHub Actions did not return a valid OIDC ID token.'
    }

    return $response.value
}

function Start-Sleep($seconds) {
    $doneDT = (Get-Date).AddSeconds($seconds)
    while ($doneDT -gt (Get-Date)) {
        $secondsLeft = $doneDT.Subtract((Get-Date)).TotalSeconds
        $percent = ($seconds - $secondsLeft) / $seconds * 100
        Write-Progress -Activity "Sleeping" -Status "Sleeping..." -SecondsRemaining $secondsLeft -PercentComplete $percent
        [System.Threading.Thread]::Sleep(500)
    }
    Write-Progress -Activity "Sleeping" -Status "Sleeping..." -SecondsRemaining 0 -Completed
}

function Invoke-PackerWithProtectedVariables {
    [CmdletBinding()]
    param (
        [Parameter(Mandatory = $true)][string] $PackerPath,
        [Parameter(Mandatory = $true)][string[]] $Arguments,
        [Parameter(Mandatory = $true)][hashtable] $Variables
    )

    $previous = @{}
    $credentialDefaults = @('ARM_CLIENT_SECRET', 'ARM_CLIENT_CERT_PATH', 'ARM_CLIENT_JWT', 'ARM_OBJECT_ID')
    $names = @($Variables.Keys | ForEach-Object { "PKR_VAR_$_" }) + @('PACKER_LOG', 'PACKER_LOG_PATH') + $credentialDefaults
    try {
        foreach ($name in $names) {
            $previous[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
        }
        foreach ($key in $Variables.Keys) {
            $value = if ($null -eq $Variables[$key]) { $null } else { [string] $Variables[$key] }
            [Environment]::SetEnvironmentVariable("PKR_VAR_$key", $value, 'Process')
        }
        # Debug logging can include provider request data.
        [Environment]::SetEnvironmentVariable('PACKER_LOG', $null, 'Process')
        [Environment]::SetEnvironmentVariable('PACKER_LOG_PATH', $null, 'Process')
        # Do not let unrelated Azure credentials override the selected identity.
        foreach ($name in $credentialDefaults) {
            [Environment]::SetEnvironmentVariable($name, $null, 'Process')
        }
        & $PackerPath @Arguments
        if ($LASTEXITCODE -ne 0) { throw 'Packer command failed.' }
    }
    finally {
        foreach ($name in $previous.Keys) {
            [Environment]::SetEnvironmentVariable($name, $previous[$name], 'Process')
        }
    }
}

Function GenerateResourcesAndImage {
    <#
        .SYNOPSIS
            A helper function to help generate an image.
        .DESCRIPTION
            This function will generate the Azure resources and image for the specified image type.
        .PARAMETER SubscriptionId
            The Azure subscription id where the Azure resources will be created.
        .PARAMETER ResourceGroupName
            The name of the resource group to store the resulting artifact. Resource group must already exist.
        .PARAMETER ImageType
            The type of image to generate. Valid values are: Windows2022, Windows2025, Windows2025_vs2026, Ubuntu2204, Ubuntu2404, Ubuntu2604.
        .PARAMETER ManagedImageName
            The name of the managed image to create. The default is "Runner-Image-{{ImageType}}".
        .PARAMETER AzureLocation
            The Azure location where the Azure resources will be created. For example: "East US"
        .PARAMETER ImageGenerationRepositoryRoot
            The root directory of the image generation repository. This is used to locate the packer template.
        .PARAMETER SecondsToWaitForServicePrincipalSetup
            The number of seconds to wait for the service principal to be setup. The default is 120 seconds.
        .PARAMETER AzureClientId
            The Azure client id to use to authenticate with Azure. If not specified, the current user's credentials will be used.
        .PARAMETER AzureClientSecret
            The Azure client secret to use to authenticate with Azure. If not specified, the current user's credentials will be used.
        .PARAMETER AzureTenantId
            The Azure tenant id to use to authenticate with Azure. If not specified, the current user's credentials will be used.
        .PARAMETER UseOidc
            If set, authenticate using GitHub Actions OIDC (federated credentials) instead of a client secret.
            Requires AzureClientId and AzureTenantId, and OidcRequestToken/OidcRequestUrl parameters.
        .PARAMETER OidcRequestToken
            GitHub Actions OIDC request token.
        .PARAMETER OidcRequestUrl
            GitHub Actions OIDC request URL.
        .PARAMETER RestrictToAgentIpAddress
            This legacy option is rejected. Specify NetworkAccess explicitly for public builds.
        .PARAMETER NetworkAccess
            Explicit private virtual network or public CIDR and communicator port configuration.
            If omitted, the template uses its private virtual network defaults.
        .PARAMETER AzureWinRMPreflightFile
            The public certificate preflight file produced by Invoke-AzureWinRMPreflight.ps1.
            Windows builds also accept the AZURE_WINRM_PREFLIGHT_FILE environment variable.
        .PARAMETER OnError
            Specify how packer handles an error during image creation.
            Options:
                abort - abort immediately
                ask - ask user for input
                cleanup - attempt to cleanup and then abort
                run-cleanup-provisioner - run the cleanup provisioner and then abort
            The default is 'ask'.
        .PARAMETER Tags
            Tags to be applied to the Azure resources created.
        .PARAMETER PluginVersion
            Specify the version of the packer Azure plugin to use. The default is "2.6.5".
        .PARAMETER AmazonPluginVersion
            Specify the version of the Packer Amazon plugin required by Ubuntu templates. The default is "1.8.2".
        .EXAMPLE
            GenerateResourcesAndImage -SubscriptionId {YourSubscriptionId} -ResourceGroupName "shsamytest1" -ImageGenerationRepositoryRoot "C:\runner-images" -ImageType Ubuntu2204 -AzureLocation "East US"
    #>
    param (
        [Parameter(Mandatory = $True)]
        [string] $SubscriptionId,
        [Parameter(Mandatory = $True)]
        [string] $ResourceGroupName,
        [Parameter(Mandatory = $True)]
        [ImageType] $ImageType,
        [Parameter(Mandatory = $False)]
        [string] $ManagedImageName = "Runner-Image-$($ImageType)",
        [Parameter(Mandatory = $False)]
        [string] $AzureLocation,
        [Parameter(Mandatory = $False)]
        [string] $ImageGenerationRepositoryRoot = $pwd,
        [Parameter(Mandatory = $False)]
        [int] $SecondsToWaitForServicePrincipalSetup = 120,
        [Parameter(Mandatory = $False)]
        [string] $AzureClientId,
        [Parameter(Mandatory = $False)]
        [string] $AzureClientSecret,
        [Parameter(Mandatory = $False)]
        [string] $AzureTenantId,
        [Parameter(Mandatory = $False)]
        [switch] $UseOidc,
        [Parameter(Mandatory = $False)]
        [ValidateNotNullOrEmpty()]
        [string] $OidcRequestToken,
        [Parameter(Mandatory = $False)]
        [ValidateNotNullOrEmpty()]
        [string] $OidcRequestUrl,
        [Parameter(Mandatory = $False)]
        [string] $PluginVersion = "2.6.5",
        [Parameter(Mandatory = $False)]
        [switch] $RestrictToAgentIpAddress,
        [Parameter(Mandatory = $False)]
        [object] $NetworkAccess,
        [Parameter(Mandatory = $False)]
        [string] $AzureWinRMPreflightFile = $env:AZURE_WINRM_PREFLIGHT_FILE,
        [Parameter(Mandatory = $False)]
        [ValidateSet("abort", "ask", "cleanup", "run-cleanup-provisioner")]
        [string] $OnError = "ask",
        [Parameter(Mandatory = $False)]
        [hashtable] $Tags = @{},
        [Parameter(Mandatory = $False)]
        [bool]$useDeviceCode = $false,
        [Parameter(Mandatory = $False)]
        [string] $AmazonPluginVersion = "1.8.2"
    )

    Show-LatestCommit -ErrorAction SilentlyContinue

    # Validate packer is installed
    $PackerBinary = Get-Command "packer"
    if (-not ($PackerBinary)) {
        throw "'packer' binary is not found on PATH."
    }

    # Get template path
    $PackerTemplate = Get-PackerTemplate -RepositoryRoot $ImageGenerationRepositoryRoot -ImageType $ImageType
    Write-Debug "Template path: $($PackerTemplate.Path)."

    if ($RestrictToAgentIpAddress) {
        throw 'RestrictToAgentIpAddress is no longer supported. Specify NetworkAccess with explicit public CIDRs and the image communicator port.'
    }
    $networkAccessJson = $null
    if ($PSBoundParameters.ContainsKey('NetworkAccess')) {
        $communicatorPort = if ($ImageType.ToString() -like 'Windows*') { 5986 } else { 22 }
        $validatedNetworkAccess = ConvertTo-AzurePackerNetworkAccess -NetworkAccess $NetworkAccess -CommunicatorPort $communicatorPort
        $networkAccessJson = $validatedNetworkAccess | ConvertTo-Json -Depth 5 -Compress
    }
    if ($UseOidc -and [string]::IsNullOrEmpty($AzureClientId)) {
        throw 'AzureClientId is required for OIDC authentication.'
    }

    # Prepare tags
    $TagsList = $Tags.GetEnumerator() | ForEach-Object { "$($_.Key)=$($_.Value)" }
    Write-Debug "Tags list: $TagsList."
    $TagsJson = $Tags | ConvertTo-Json -Compress
    if ($PSVersionTable.PSVersion.Major -eq 5) {
        Write-Verbose "PowerShell 5 detected. Replacing double quotes with escaped double quotes in tags JSON."
        $TagsJson = $TagsJson -replace '"', '\"'
    }
    elseif ($PSVersionTable.PSVersion.Major -eq 7 -and $PSVersionTable.PSVersion.Minor -le 2) {
        Write-Verbose "PowerShell 7.0-7.2 detected. Replacing double quotes with escaped double quotes in tags JSON."
        $TagsJson = $TagsJson -replace '"', '\"'
    }
    Write-Debug "Tags JSON: $TagsJson."

    $InstallPassword = [System.GUID]::NewGuid().ToString('N').ToUpperInvariant() +
        [System.GUID]::NewGuid().ToString('N').ToLowerInvariant() + 'Aa1'

    Write-Host "Initializing Packer plugins..."
    Initialize-PackerTemplate -PackerPath $PackerBinary.Source -TemplatePath $PackerTemplate.Path `
        -AzurePluginVersion $PluginVersion -AmazonPluginVersion $AmazonPluginVersion

    $protectedVariables = @{
        client_secret = 'fake'
        client_jwt = ''
        install_password = $InstallPassword
        network_access = $networkAccessJson
    }
    if ($PackerTemplate.ImageOS -like 'win*') {
        if ([string]::IsNullOrWhiteSpace($AzureWinRMPreflightFile)) {
            throw 'Windows builds require -AzureWinRMPreflightFile or AZURE_WINRM_PREFLIGHT_FILE.'
        }
        $preflightFile = Get-Item -LiteralPath $AzureWinRMPreflightFile -ErrorAction Stop
        if ($preflightFile.PSIsContainer) { throw 'The Azure WinRM preflight path must be a file.' }
        $protectedVariables.azure_winrm_preflight_file = $preflightFile.FullName
    }
    $commonPackerArguments = @(
        "-only=$($PackerTemplate.BuildName).*"
        "-var=subscription_id=$SubscriptionId"
        "-var=location=$AzureLocation"
        "-var=image_os=$($PackerTemplate.ImageOS)"
        "-var=managed_image_name=$ManagedImageName"
        "-var=managed_image_resource_group_name=$ResourceGroupName"
        "-var=azure_tags=$TagsJson"
        $PackerTemplate.Path
    )
    Write-Host "Validating packer template..."
    Invoke-PackerWithProtectedVariables -PackerPath $PackerBinary.Source `
        -Arguments (@('validate', '-var=client_id=fake', '-var=tenant_id=fake') + $commonPackerArguments) `
        -Variables $protectedVariables

    $ADCleanupRequired = $false
    $ServicePrincipalAppId = $null
    try {
        # Login to Azure subscription
        if ([string]::IsNullOrEmpty($AzureClientId)) {
            Write-Verbose "No AzureClientId was provided, will use interactive login."
            az login --output none
            if ($LASTEXITCODE -ne 0) { throw 'Azure interactive login failed.' }
            az account set --subscription $SubscriptionId
            if ($LASTEXITCODE -ne 0) { throw 'Azure subscription selection failed.' }
            $ResourceGroupExists = [System.Convert]::ToBoolean((az group exists --name $ResourceGroupName))
            if ($LASTEXITCODE -ne 0) { throw 'Azure resource group lookup failed.' }
        }
        elseif ($UseOidc) {
            if ([string]::IsNullOrEmpty($AzureTenantId)) {
                throw "AzureTenantId is required for OIDC authentication."
            }

            Write-Verbose "Using OIDC service principal login (federated credentials)."
            $idToken = Get-GitHubActionsOidcIdToken -RequestUrl $OidcRequestUrl -RequestToken $OidcRequestToken
            try {
                $azureContext = Connect-AzAccount -ServicePrincipal -ApplicationId $AzureClientId -Tenant $AzureTenantId `
                    -FederatedToken $idToken -Subscription $SubscriptionId -Scope Process -ErrorAction Stop -Debug:$false -Verbose:$false
            }
            catch { throw 'Azure federated authentication failed.' }
            finally { $idToken = $null }
        }
        else {
            if ([string]::IsNullOrEmpty($AzureClientSecret) -or [string]::IsNullOrEmpty($AzureTenantId)) {
                throw "AzureClientSecret and AzureTenantId are required for service principal login unless -UseOidc is specified."
            }
            Write-Verbose "AzureClientId was provided, will use service principal login (client secret)."
            $secret = ConvertTo-SecureString $AzureClientSecret -AsPlainText -Force
            $credential = [PSCredential]::new($AzureClientId, $secret)
            try {
                $azureContext = Connect-AzAccount -ServicePrincipal -Credential $credential -Tenant $AzureTenantId `
                    -Subscription $SubscriptionId -Scope Process -ErrorAction Stop -Debug:$false -Verbose:$false
            }
            catch { throw 'Azure service principal authentication failed.' }
            finally { $credential = $null; $secret = $null }
        }

        if (-not [string]::IsNullOrEmpty($AzureClientId)) {
            try {
                $ResourceGroupExists = [bool] (Get-AzResourceGroup -Name $ResourceGroupName -DefaultProfile $azureContext.Context -ErrorAction Stop)
            }
            catch { throw "Resource group '$ResourceGroupName' could not be found or accessed." }
        }

        # Check resource group
        if ($ResourceGroupExists) {
            Write-Verbose "Resource group '$ResourceGroupName' already exists."
        }
        else {
            throw "Resource group '$ResourceGroupName' does not exist."
        }

        # Create / choose authentication for packer
        if ([string]::IsNullOrEmpty($AzureClientId)) {
            Write-Host "Creating service principal for packer..."
            $ADCleanupRequired = $true

            $ServicePrincipalName = "packer-" + [System.GUID]::NewGuid().ToString().ToUpper()
            $ServicePrincipal = az ad sp create-for-rbac --name $ServicePrincipalName --role Contributor --scopes /subscriptions/$SubscriptionId --only-show-errors | ConvertFrom-Json
            if ($LastExitCode -ne 0) {
                throw "Failed to create service principal '$ServicePrincipalName'."
            }

            $ServicePrincipalAppId = $ServicePrincipal.appId
            $ServicePrincipalPassword = $ServicePrincipal.password
            $TenantId = $ServicePrincipal.tenant

            Write-Verbose "Waiting for service principal to propagate..."
            Start-Sleep $SecondsToWaitForServicePrincipalSetup
            Write-Host "Service principal created with id '$ServicePrincipalAppId'. It will be deleted after the build."
        }
        else {
            if ($UseOidc) {
                if ([string]::IsNullOrEmpty($AzureTenantId)) {
                    throw "AzureTenantId is required for OIDC authentication."
                }

                $ServicePrincipalAppId = $AzureClientId
                $ServicePrincipalPassword = ""
                $TenantId = $AzureTenantId
            }
            else {
                if ([string]::IsNullOrEmpty($AzureClientSecret) -or [string]::IsNullOrEmpty($AzureTenantId)) {
                    throw "AzureClientSecret and AzureTenantId are required for service principal authentication unless -UseOidc is specified."
                }
                $ServicePrincipalAppId = $AzureClientId
                $ServicePrincipalPassword = $AzureClientSecret
                $TenantId = $AzureTenantId
            }
        }
        Write-Debug "Service principal app id: $ServicePrincipalAppId."
        Write-Debug "Tenant id: $TenantId."

        $protectedVariables.client_secret = $ServicePrincipalPassword
        if ($UseOidc) {
            # Request a fresh assertion immediately before Packer starts.
            $protectedVariables.client_jwt = Get-GitHubActionsOidcIdToken -RequestUrl $OidcRequestUrl -RequestToken $OidcRequestToken
        }
        try {
            Invoke-PackerWithProtectedVariables -PackerPath $PackerBinary.Source `
                -Arguments (@('build', "-on-error=$OnError", "-var=client_id=$ServicePrincipalAppId", "-var=tenant_id=$TenantId") + $commonPackerArguments) `
                -Variables $protectedVariables
        } finally {
            $protectedVariables.client_jwt = ''
        }
    } catch {
        throw
    } finally {
        Write-Verbose "`nCleaning up..."

        # Remove ADServicePrincipal and ADApplication
        if ($ADCleanupRequired -and $ServicePrincipalAppId) {
            Write-Host "Removing ADServicePrincipal..."
            if (az ad sp show --id $ServicePrincipalAppId --query id) {
                az ad sp delete --id $ServicePrincipalAppId
            }

            Write-Host "Removing ADApplication..."
            if (az ad app show --id $ServicePrincipalAppId --query id) {
                az ad app delete --id $ServicePrincipalAppId
            }
        }
        Write-Verbose "Cleanup completed."
    }
}
