Describe "PowerShellModules" {
    $modules = (Get-ToolsetContent).powershellModules
    $modulesWithoutVersions = $modules | Where-Object { -not $_.versions } | ForEach-Object {
        @{moduleName = $_.name}
    }

    $modulesWithVersions = $modules | Where-Object { $_.versions } | ForEach-Object {
        $moduleName = $_.name
        $_.versions | ForEach-Object {
            @{moduleName = $moduleName; expectedVersion = $_}
        }
    }

    It "<moduleName> is installed" -TestCases $modulesWithoutVersions {
        Get-Module -Name $moduleName -ListAvailable | Should -BeTrue
    }

    if ($modulesWithVersions) {
        It "<moduleName> with <expectedVersion> is installed" -TestCases $modulesWithVersions {
            (Get-Module -Name $moduleName -ListAvailable).Version -contains $expectedVersion | Should -BeTrue
        }
    }
}

Describe "AzureModules" {
    $modules = (Get-ToolsetContent).azureModules
    $liveHost = $env:LIVE_HOST_PROVISIONING -eq 'true'
    $modulesRootPath = if ($liveHost) { '/opt/runner-provisioning/powershell-az-modules' } else { '/usr/share' }

    foreach ($module in $modules) {
        $moduleName = $module.name

        Context "$moduleName" {
            foreach ($version in $module.versions) {
                $modulePath = if ($liveHost) { $modulesRootPath } else {
                    Join-Path -Path $modulesRootPath -ChildPath "${moduleName}_${version}"
                }
                $moduleInfo = @{ moduleName = $moduleName; modulePath = $modulePath; expectedVersion = $version }

                It "<expectedVersion> exists in modules directory" -TestCases $moduleInfo {
                    $testJob = Start-Job -ScriptBlock {
                        param (
                            $modulePath,
                            $moduleName
                        )

                        $ErrorActionPreference = "Stop"
                        $env:PSModulePath = "${modulePath}:${env:PSModulePath}"
                        $moduleRoot = [System.IO.Path]::GetFullPath($modulePath).TrimEnd(
                            [System.IO.Path]::DirectorySeparatorChar
                        ) + [System.IO.Path]::DirectorySeparatorChar

                        Get-Module -ListAvailable -Name $moduleName |
                            Where-Object {
                                $_.ModuleBase -and $_.ModuleBase.StartsWith(
                                    $moduleRoot, [System.StringComparison]::Ordinal
                                )
                            } |
                            ForEach-Object { $_.Version.ToString() }
                    } -ArgumentList $modulePath, $moduleName

                    try {
                        $moduleVersions = $testJob | Wait-Job | Receive-Job -ErrorAction Stop
                        $moduleVersions -contains $expectedVersion | Should -BeTrue
                    } finally {
                        Remove-Job $testJob
                    }
                }
            }
        }
    }
}
