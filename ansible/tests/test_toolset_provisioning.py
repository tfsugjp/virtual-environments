"""Validate PowerShell toolset provisioning without installing tools."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


BUILD = Path(__file__).resolve().parents[2] / "images/ubuntu/scripts/build"
PWSH = shutil.which("pwsh")


@unittest.skipUnless(PWSH, "PowerShell 7 is required")
class ToolsetProvisioning(unittest.TestCase):
    def run_powershell(self, script, **environment):
        return subprocess.run(
            [PWSH, "-NoProfile", "-NonInteractive", "-Command", script],
            env={**os.environ, **environment}, text=True, capture_output=True,
        )

    def test_scripts_parse(self):
        for name in ("Install-Toolset.ps1", "Configure-Toolset.ps1"):
            with self.subTest(name=name):
                result = self.run_powershell("""
$tokens = $null
$errors = $null
$null = [System.Management.Automation.Language.Parser]::ParseFile(
    $env:TEST_SCRIPT, [ref] $tokens, [ref] $errors)
if ($errors.Count) { $errors | Out-String | Write-Error; exit 1 }
""", TEST_SCRIPT=str(BUILD / name))
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_version_lookup_uses_only_valid_cache_components(self):
        with tempfile.TemporaryDirectory() as cache:
            for version in ("1.26.1", "1.26.3", "1.25.9"):
                (Path(cache) / "go" / version / "x64").mkdir(parents=True)
            result = self.run_powershell("""
$ErrorActionPreference = 'Stop'
$tokens = $null
$errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile(
    $env:TEST_SCRIPT, [ref] $tokens, [ref] $errors)
if ($errors.Count) { throw 'Invalid script' }
$function = $ast.Find({ param($node)
    $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
    $node.Name -eq 'Get-TCToolVersionPath'
}, $true)
if (-not $function) { throw 'Missing function' }
. ([scriptblock]::Create($function.Extent.Text))
$actual = Get-TCToolVersionPath -ToolName go -ToolVersion '1.26.*' -ToolArchitecture x64
if ($actual -ne (Join-Path $env:AGENT_TOOLSDIRECTORY 'go/1.26.3/x64')) { throw 'Wrong version' }
foreach ($inputCase in @(
    @('../go', '1.26.*', 'x64'),
    @('go', '../1.26', 'x64'),
    @('go', '1.26.*', '../../outside'),
    @('go', '1.26.*', 'missing')
)) {
    $failed = $false
    try {
        $null = Get-TCToolVersionPath -ToolName $inputCase[0] -ToolVersion $inputCase[1] -ToolArchitecture $inputCase[2]
    } catch { $failed = $true }
    if (-not $failed) { throw "Unexpectedly accepted $inputCase" }
}
""", TEST_SCRIPT=str(BUILD / "Configure-Toolset.ps1"), AGENT_TOOLSDIRECTORY=cache)
            self.assertEqual(result.returncode, 0, result.stderr)
