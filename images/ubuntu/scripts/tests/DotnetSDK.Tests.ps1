Import-Module "$PSScriptRoot/../helpers/Common.Helpers.psm1"

Describe "Dotnet and tools" {
    BeforeAll {
        $previousEnvironment = @{}
        foreach ($name in @("PATH", "DOTNET_ROOT", "DOTNET_MULTILEVEL_LOOKUP", "DOTNET_ROOT_X64",
                "DOTNET_ROOT_ARM64", "DOTNET_ROOT(x86)", "DOTNET_ADDITIONAL_DEPS", "DOTNET_SHARED_STORE",
                "DOTNET_STARTUP_HOOKS", "DOTNET_HOST_PATH")) {
            $previousEnvironment[$name] = [Environment]::GetEnvironmentVariable($name, "Process")
        }
        $provisioningRoot = "/opt/runner-provisioning"
        if ($env:LIVE_HOST_PROVISIONING -eq "true" -or
            (Test-Path -LiteralPath "$provisioningRoot/bin/dotnet" -PathType Leaf)) {
            # Live tests must never resolve tools from the user-writable skeleton.
            $env:PATH = "$provisioningRoot/bin:/usr/sbin:/usr/bin:/sbin:/bin"
            $env:DOTNET_ROOT = "$provisioningRoot/dotnet"
            $env:DOTNET_MULTILEVEL_LOOKUP = "0"
            foreach ($name in @("DOTNET_ROOT_X64", "DOTNET_ROOT_ARM64", "DOTNET_ROOT(x86)",
                    "DOTNET_ADDITIONAL_DEPS", "DOTNET_SHARED_STORE", "DOTNET_STARTUP_HOOKS", "DOTNET_HOST_PATH")) {
                Remove-Item -LiteralPath "Env:$name" -ErrorAction SilentlyContinue
            }
        } else {
            $env:PATH = "/etc/skel/.dotnet/tools:$($env:PATH)"
        }
        $dotnetSDKs = dotnet --list-sdks | ConvertTo-Json
        $dotnetRuntimes = dotnet --list-runtimes | ConvertTo-Json
    }

    AfterAll {
        foreach ($name in $previousEnvironment.Keys) {
            if ($null -eq $previousEnvironment[$name]) {
                Remove-Item -LiteralPath "Env:$name" -ErrorAction SilentlyContinue
            } else {
                [Environment]::SetEnvironmentVariable($name, $previousEnvironment[$name], "Process")
            }
        }
    }

    $dotnetVersions = (Get-ToolsetContent).dotnet.versions

    Context "Default" {
        It "Default Dotnet SDK is available" {
            "dotnet --version" | Should -ReturnZeroExitCode
        }
    }

    Context "Latest" {
        $latestVersion = @($dotnetVersions | Sort-Object { [Version] $_ })[-1]
        $dotnetLatest = @{ dotnetVersion = $latestVersion }

        It "Latest SDK <dotnetVersion> is available" -TestCases $dotnetLatest {
            $dotnetSDKs | Should -Match "$dotnetVersion.[1-9]*"
        }

        It "Default 'dotnet --version' resolves to the latest SDK <dotnetVersion>" -TestCases $dotnetLatest {
            (dotnet --version) | Should -BeLike "$dotnetVersion.*"
        }
    }

    foreach ($version in $dotnetVersions) {
        Context "Dotnet $version" {
            $dotnet = @{ dotnetVersion = $version }

            It "SDK <dotnetVersion> is available" -TestCases $dotnet {
                $dotnetSDKs | Should -Match "$dotnetVersion.[1-9]*"
            }

            It "Runtime <dotnetVersion> is available" -TestCases $dotnet {
                $dotnetRuntimes | Should -Match "$dotnetVersion.[1-9]*"
            }
        }
    }

    Context "Dotnet tools" {
        $dotnetTools = (Get-ToolsetContent).dotnet.tools
        $testCases = $dotnetTools | ForEach-Object { @{ ToolName = $_.name; TestInstance = $_.test }}

        It "<ToolName> is available" -TestCases $testCases {
            "$TestInstance" | Should -ReturnZeroExitCode
        }
    }
}
