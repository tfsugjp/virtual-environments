"""Check PowerShell module installation decisions with isolated fixtures."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


BUILD = Path(__file__).resolve().parents[2] / "images/ubuntu/scripts/build"

LOAD_FUNCTION = r"""
$ErrorActionPreference = 'Stop'
$tokens = $null
$errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile(
    $env:TEST_SCRIPT, [ref]$tokens, [ref]$errors
)
if ($errors.Count) { throw ($errors | Out-String) }
$definitions = @($ast.FindAll({
    param($node)
    $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
        $node.Name -eq $env:TEST_FUNCTION
}, $true))
if ($definitions.Count -ne 1) { throw 'Expected one function definition.' }
. ([scriptblock]::Create($definitions[0].Extent.Text))
"""


@unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 is unavailable")
class PowerShellModuleInstall(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def run_function(self, script, function, body, **environment):
        return subprocess.run(
            ["pwsh", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", LOAD_FUNCTION + body],
            env={**os.environ, "TEST_SCRIPT": str(BUILD / script),
                 "TEST_FUNCTION": function, **environment},
            text=True, capture_output=True, timeout=60, check=False,
        )

    def test_environment_paths_are_merged_once(self):
        path = self.root / "environment"
        path.write_text('LANG=en_US.UTF-8\nPSModulePath="/a:/b"\n'
                        'OTHER=value\nPSModulePath=/b:/c\n', encoding="utf-8")
        body = r"""
$first = Update-PSModulePath -Path $env:TEST_ENV_FILE -ModulePaths @('/usr/share/az_15.6.1')
$second = Update-PSModulePath -Path $env:TEST_ENV_FILE -ModulePaths @('/usr/share/az_15.6.1')
[Console]::WriteLine("$first,$second")
"""
        result = self.run_function("Install-PowerShellAzModules.ps1", "Update-PSModulePath", body,
                                   TEST_ENV_FILE=str(path))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "True,False")
        self.assertEqual(path.read_text(encoding="utf-8"),
                         "LANG=en_US.UTF-8\nPSModulePath=/a:/b:/c:/usr/share/az_15.6.1\nOTHER=value\n")

    def test_new_environment_entry_uses_current_paths(self):
        path = self.root / "environment"
        path.write_text("LANG=C\n", encoding="utf-8")
        body = r"""
$env:PSModulePath = '/a:/b:/a'
$null = Update-PSModulePath -Path $env:TEST_ENV_FILE -ModulePaths @('/b', '/c')
"""
        result = self.run_function("Install-PowerShellAzModules.ps1", "Update-PSModulePath", body,
                                   TEST_ENV_FILE=str(path))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(path.read_text(encoding="utf-8"), "LANG=C\nPSModulePath=/a:/b:/c\n")

    @staticmethod
    def module_fixture(root, version):
        directory = root / "Az" / version
        directory.mkdir(parents=True)
        (directory / "Az.psd1").write_text(
            "@{ RootModule = 'Az.psm1'; ModuleVersion = '" + version + "'; "
            "GUID = '3bc377d4-7dc5-4963-b43d-114e099d1212' }\n", encoding="utf-8")
        (directory / "Az.psm1").write_text("", encoding="utf-8")

    def test_azure_version_must_be_in_the_requested_root(self):
        target = self.root / "az_15.6.1"
        sibling = self.root / "az_15.6.10"
        self.module_fixture(sibling, "15.6.1")
        self.module_fixture(target, "14.0.0")
        body = r"""
$before = $env:PSModulePath
$result = Test-AzureModuleVersion -Name Az -Version 15.6.1 -Path $env:TEST_TARGET
if ($before -cne $env:PSModulePath) { throw 'PSModulePath was not restored.' }
[Console]::WriteLine($result)
"""
        result = self.run_function("Install-PowerShellAzModules.ps1", "Test-AzureModuleVersion", body,
                                   TEST_TARGET=str(target))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "False")
        self.module_fixture(target, "15.6.1")
        result = self.run_function("Install-PowerShellAzModules.ps1", "Test-AzureModuleVersion", body,
                                   TEST_TARGET=str(target))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "True")

    def test_system_modules_use_pins_and_follow_latest_for_unpinned(self):
        body = r"""
function Write-Host { param($Object) }
function Assert-ProtectedModuleTree { param([string]$Path) }
function Get-Module {
    param([switch]$ListAvailable, [string]$Name)
    [pscustomobject]@{ Version = [version]'5.9.0'; ModuleBase = '/usr/local/share/powershell/Modules/Pester/5.9.0' }
    [pscustomobject]@{ Version = [version]'2.0.0'; ModuleBase = '/root/.local/share/powershell/Modules/Graph/2.0.0' }
}
function Find-Module {
    [CmdletBinding()]
    param([string]$Name, [string]$Repository)
    [pscustomobject]@{ Version = [version]'2.0.0' }
}
function Install-Module {
    [CmdletBinding(SupportsShouldProcess)]
    param([string]$Name, [string]$RequiredVersion, [string]$Scope, [string]$Repository,
          [switch]$Force, [switch]$SkipPublisherCheck)
    $script:calls.Add("$Name|$RequiredVersion|$Scope|$Repository")
}
$script:calls = [System.Collections.Generic.List[string]]::new()
Install-RequiredSystemModule -Name Pester -Version 5.9.0
Install-RequiredSystemModule -Name Pester -Version 5.8.0
Install-RequiredSystemModule -Name Graph
[Console]::WriteLine(($script:calls -join ','))
"""
        result = self.run_function("Install-PowerShellModules.ps1", "Install-RequiredSystemModule", body)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(),
                         "Pester|5.8.0|AllUsers|PSGallery,Graph|2.0.0|AllUsers|PSGallery")

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux validator invocation")
    def test_module_tree_validation_failure_stops_both_scripts(self):
        checker = self.root / "check-build-toolcache.py"
        checker.write_text("import os, sys\nsys.exit(int(os.environ['CHECK_STATUS']))\n", encoding="utf-8")
        body = "Assert-ProtectedModuleTree -Path '/some/module/path'\n"
        for script in ("Install-PowerShellAzModules.ps1", "Install-PowerShellModules.ps1"):
            with self.subTest(script=script):
                good = self.run_function(script, "Assert-ProtectedModuleTree", body,
                                         HELPER_SCRIPTS=str(self.root), CHECK_STATUS="0")
                self.assertEqual(good.returncode, 0, good.stderr)
                bad = self.run_function(script, "Assert-ProtectedModuleTree", body,
                                        HELPER_SCRIPTS=str(self.root), CHECK_STATUS="3")
                self.assertNotEqual(bad.returncode, 0)
                self.assertIn("Unsafe PowerShell module path", bad.stderr)


if __name__ == "__main__":
    unittest.main()
