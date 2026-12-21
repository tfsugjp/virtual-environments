Describe "Android" -Skip:(Test-IsArm64) {
    function Get-AndroidSDKRoot {
        if ($env:ANDROID_SDK_ROOT) { return $env:ANDROID_SDK_ROOT }
        if ($env:ANDROID_HOME) { return $env:ANDROID_HOME }
        return "/usr/local/lib/android/sdk"
    }

    function Get-AndroidPackages {
        <#
        .SYNOPSIS
            This function returns a list of available Android packages.

        .DESCRIPTION
            The function queries sdkmanager for available packages without changing the SDK.

        .PARAMETER SDKRootPath
            The root path of the Android SDK installation.
            If not specified, the function uses the configured Android SDK root.

        .EXAMPLE
            Get-AndroidPackages -SDKRootPath "/usr/local/lib/android/sdk"

            This command returns a list of available Android packages for the specified SDK root path.

        .NOTES
            This function requires the Android SDK to be installed.
        #>
        param (
            [Parameter(Mandatory=$false)]
            [string] $SDKRootPath
        )

        if (-not $SDKRootPath) {
            $SDKRootPath = Get-AndroidSDKRoot
        }

        $sdkmanager = Join-Path $SDKRootPath "cmdline-tools/latest/bin/sdkmanager"
        $packages = & $sdkmanager "--sdk_root=$SDKRootPath" --list --verbose 2>&1
        if ($LASTEXITCODE -ne 0) {
            throw "Unable to list Android SDK packages."
        }
        return $packages |
            Where-Object { $_ -Match "^[^\s]" } |
            Where-Object { $_ -NotMatch "^(Loading |Info: Parsing |---|\[=+|Installed |Available )" } |
            Where-Object { $_ -NotMatch "^[^;]*$" }
    }

    # Skip discovery-time setup on arm64 where Android SDK isn't installed; the Describe is skipped anyway.
    BeforeDiscovery {
        if (Test-IsArm64) { return }
        $androidSdkManagerPackages = Get-AndroidPackages
        [int]$platformMinVersion = (Get-ToolsetContent).android.platform_min_version
        [version]$buildToolsMinVersion = (Get-ToolsetContent).android.build_tools_min_version
        [array]$ndkVersions = (Get-ToolsetContent).android.ndk.versions
        $sdkRoot = Get-AndroidSDKRoot
        $ndkPackages = $ndkVersions | ForEach-Object { "ndk;${_}" }
        # Platforms starting with a letter are the preview versions, which is not installed on the image
        $platformVersionsList = ($androidSdkManagerPackages |
            Where-Object { "$_".StartsWith("platforms;") }) -replace 'platforms;android-', '' |
            Where-Object { $_ -match "^\d" } | Sort-Object -Unique
        $platformsInstalled = $platformVersionsList |
            Where-Object { [int]($_.Split("-")[0]) -ge $platformMinVersion } |
            ForEach-Object { "platforms/android-${_}" }

        $buildToolsList = ($androidSdkManagerPackages | Where-Object { "$_".StartsWith("build-tools;") }) -replace 'build-tools;', ''
        $buildTools = $buildToolsList |
            Where-Object { $_ -match "\d+(\.\d+){2,}$"} |
            Where-Object { [version]$_ -ge $buildToolsMinVersion } |
            Sort-Object -Unique |
            ForEach-Object { "build-tools/${_}" }

        $androidPackages = @(
            $platformsInstalled,
            $buildTools,
            $ndkPackages,
            "platform-tools",
            ((Get-ToolsetContent).android.extra_list | ForEach-Object { "extras/${_}" }),
            ((Get-ToolsetContent).android.addon_list | ForEach-Object { "add-ons/${_}" }),
            ((Get-ToolsetContent).android.additional_tools | ForEach-Object { "${_}" })
        )

        $androidPackages = $androidPackages | ForEach-Object { $_ }
        if (-not $platformsInstalled -or -not $buildTools) {
            throw "Unable to discover Android platform or build-tools packages."
        }
    }

    Context "SDKManagers" {
        $testCases = @(
            @{
                PackageName = "Command-line tools"
                    Sdkmanager = "$(Get-AndroidSDKRoot)/cmdline-tools/latest/bin/sdkmanager"
            }
        )

        It "Sdkmanager from <PackageName> is available" -TestCases $testCases {
            & $Sdkmanager --version | Out-Null
            $LASTEXITCODE | Should -Be 0
        }
    }

    Context "Packages" {
        # Pester runs It blocks in a separate scope from discovery.
        $testCases = $androidPackages | ForEach-Object { @{ PackageName = $_; SDKRootPath = $sdkRoot } }

        It "<PackageName>" -TestCases $testCases {
            if ($PackageName -match '^ndk;([0-9]+)$') {
                $ndkMajor = $Matches[1]
                $ndkRoot = Join-Path $SDKRootPath "ndk"
                $versions = @(Get-ChildItem -LiteralPath $ndkRoot -Directory -Filter "$ndkMajor.*" -ErrorAction SilentlyContinue |
                    Where-Object { $_.Name -match "^${ndkMajor}\.[0-9]+(\.[0-9]+)*$" })
                $versions.Count | Should -BeGreaterThan 0
                return
            }
            # Convert 'cmake;3.6.4111459' -> 'cmake/3.6.4111459'
            $PackageName = $PackageName.Replace(";", "/")
            $targetPath = Join-Path $SDKRootPath $PackageName
            $targetPath | Should -Exist
        }
    }
}
