"""Exercise the Ubuntu Azure module check with isolated module installations."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


TEST_FILE = (
    Path(__file__).resolve().parents[2]
    / "images/ubuntu/scripts/tests/PowerShellModules.Tests.ps1"
)


@unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 is unavailable")
class AzureModuleValidation(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.target = self.root / "Az_15.6.1"
        # A sibling with a shared prefix must never count as the target.
        self.other = self.root / "Az_15.6.10"

    def install_fixture(self, root, version):
        module = root / "Az" / version
        module.mkdir(parents=True)
        (module / "Az.psd1").write_text(
            "@{ RootModule = 'Az.psm1'; ModuleVersion = '"
            + version
            + "'; GUID = '3bc377d4-7dc5-4963-b43d-114e099d1212' }\n",
            encoding="utf-8",
        )
        (module / "Az.psm1").write_text("", encoding="utf-8")

    def run_check(self):
        # Execute the actual Pester It body with a minimal assertion shim.
        # The job uses real PowerShell module discovery and real manifests.
        script = r"""
$ErrorActionPreference = 'Stop'
$tokens = $null
$errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile(
    $env:TEST_FILE, [ref]$tokens, [ref]$errors
)
if ($errors.Count) { throw ($errors | Out-String) }
$checks = @($ast.FindAll({
    param($node)
    $node -is [System.Management.Automation.Language.CommandAst] -and
    $node.GetCommandName() -eq 'It' -and
    $node.Extent.Text -like '*exists in modules directory*'
}, $true))
if ($checks.Count -ne 1) { throw 'Expected exactly one Azure module check' }
$body = ($checks[0].CommandElements | Where-Object {
    $_ -is [System.Management.Automation.Language.ScriptBlockExpressionAst]
}).ScriptBlock.GetScriptBlock()
function Should {
    param([switch]$BeTrue)
    process {
        if (-not $BeTrue) { throw 'Unexpected assertion' }
        [bool]$_
    }
}
$modulePath = $env:TARGET_PATH
$moduleName = 'Az'
$expectedVersion = '15.6.1'
$env:PSModulePath = $env:OTHER_PATH
$result = & $body
if ($result -isnot [bool]) { throw "Unexpected result: $result" }
[Console]::WriteLine($result.ToString().ToLowerInvariant())
"""
        result = subprocess.run(
            ["pwsh", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
            env={
                **os.environ,
                "TEST_FILE": str(TEST_FILE),
                "TARGET_PATH": str(self.target),
                "OTHER_PATH": str(self.other),
            },
            text=True,
            capture_output=True,
            timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout.strip()

    def test_expected_version_in_target_with_other_versions(self):
        self.install_fixture(self.target, "15.6.1")
        self.install_fixture(self.target, "14.0.0")
        self.install_fixture(self.other, "13.0.0")
        self.assertEqual(self.run_check(), "true")

    def test_expected_version_in_another_root_does_not_pass(self):
        self.install_fixture(self.target, "14.0.0")
        self.install_fixture(self.other, "15.6.1")
        self.assertEqual(self.run_check(), "false")

    def test_missing_target_does_not_match_a_prefix_sibling(self):
        self.install_fixture(self.other, "15.6.1")
        self.assertEqual(self.run_check(), "false")


if __name__ == "__main__":
    unittest.main()
