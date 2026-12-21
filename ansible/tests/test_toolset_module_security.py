"""Regression checks for privileged PowerShell toolset execution."""

import io
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest


BUILD = Path(__file__).resolve().parents[2] / "images/ubuntu/scripts/build"
PWSH = shutil.which("pwsh")
SCRIPTS = ("Install-Toolset.ps1", "Configure-Toolset.ps1")


class ToolsetModuleSecurity(unittest.TestCase):
    def test_imports_follow_module_tree_validation(self):
        for name in SCRIPTS:
            with self.subTest(name=name):
                source = (BUILD / name).read_text(encoding="utf-8-sig")
                self.assertIn("$PSModuleAutoLoadingPreference = 'None'", source)
                self.assertIn('Assert-ProtectedModuleTree -Path "$PSHOME/Modules"', source)
                self.assertIn("Assert-ProtectedModuleTree -Path '/usr/local/share/powershell/Modules'", source)
                self.assertNotIn("/usr/share/powershell/Modules:", source)
                initialize = source.index("\nInitialize-ProtectedModulePath\n")
                enable = source.index("$PSModuleAutoLoadingPreference = 'All'")
                module_import = source.index("Import-Module")
                self.assertLess(initialize, enable)
                self.assertLess(enable, module_import)

    @unittest.skipUnless(PWSH, "PowerShell 7 is required")
    def test_failed_tree_validation_does_not_enable_the_search_path(self):
        script = r"""
$ErrorActionPreference = 'Stop'
$tokens = $null
$errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile(
    $env:TEST_SCRIPT, [ref] $tokens, [ref] $errors)
if ($errors.Count) { throw 'Invalid script' }
$function = $ast.Find({ param($node)
    $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
    $node.Name -eq 'Initialize-ProtectedModulePath'
}, $true)
if (-not $function) { throw 'Missing initializer' }
. ([scriptblock]::Create($function.Extent.Text))
function Assert-ProtectedModuleTree {
    param([string] $Path)
    $script:checked += $Path
    if ($script:reject -and $Path -eq '/usr/local/share/powershell/Modules') {
        throw 'Rejected module tree'
    }
}
$script:checked = @()
$script:reject = $true
$env:PSModulePath = "$PSHOME/Modules"
$failed = $false
try { Initialize-ProtectedModulePath } catch { $failed = $true }
if (-not $failed -or $env:PSModulePath -ne "$PSHOME/Modules") {
    throw 'Failed validation enabled an untrusted path'
}
$script:checked = @()
$script:reject = $false
Initialize-ProtectedModulePath
if ($script:checked.Count -ne 2 -or $script:checked[0] -ne "$PSHOME/Modules" -or
    $script:checked[1] -ne '/usr/local/share/powershell/Modules') {
    throw 'Expected module trees were not checked'
}
if ($env:PSModulePath -ne "/usr/local/share/powershell/Modules:$PSHOME/Modules") {
    throw 'Unexpected module search path'
}
"""
        for name in SCRIPTS:
            with self.subTest(name=name):
                result = subprocess.run(
                    [PWSH, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
                    env={**os.environ, "TEST_SCRIPT": str(BUILD / name)},
                    text=True, capture_output=True,
                )
                self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipUnless(
        PWSH and sys.platform == "linux" and hasattr(os, "geteuid") and os.geteuid() == 0,
        "Linux root and PowerShell 7 are required for private staging checks",
    )
    def test_private_staging_is_removed_after_success_and_failure(self):
        script = r"""
$ErrorActionPreference = 'Stop'
$tokens = $null
$errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile(
    $env:TEST_SCRIPT, [ref] $tokens, [ref] $errors)
if ($errors.Count) { throw 'Invalid script' }
$function = $ast.Find({ param($node)
    $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
    $node.Name -eq 'Install-Asset'
}, $true)
if (-not $function) { throw 'Missing installer' }
. ([scriptblock]::Create($function.Extent.Text))
function Invoke-DownloadWithRetry {
    param([string] $Url, [string] $DestinationPath)
    Copy-Item -LiteralPath $env:TEST_ARCHIVE -Destination $DestinationPath
    return $DestinationPath
}
function Assert-BuildToolcache {}
$env:AGENT_TOOLSDIRECTORY = '/opt/hostedtoolcache'
$env:RUNNER_TOOL_CACHE = $env:AGENT_TOOLSDIRECTORY
$asset = @{ filename = 'fixture'; download_url = 'unused' }
$failed = $false
try { Install-Asset -ReleaseAsset $asset } catch { $failed = $true }
if ($failed -ne ($env:TEST_FAILURE -eq '1')) { throw 'Unexpected install result' }
"""
        with tempfile.TemporaryDirectory() as temporary:
            for failure in (False, True):
                with self.subTest(failure=failure):
                    archive = Path(temporary) / f"fixture-{failure}.tar.gz"
                    content = (
                        '#!/bin/bash\nprintf "STAGING=%s\\n" "$RUNNER_TEMP"\n'
                        f"exit {23 if failure else 0}\n"
                    ).encode()
                    with tarfile.open(archive, "w:gz") as output:
                        entry = tarfile.TarInfo("setup.sh")
                        entry.size = len(content)
                        output.addfile(entry, io.BytesIO(content))
                    result = subprocess.run(
                        [PWSH, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
                        env={**os.environ, "TEST_SCRIPT": str(BUILD / SCRIPTS[0]),
                             "TEST_ARCHIVE": str(archive), "TEST_FAILURE": str(int(failure))},
                        text=True, capture_output=True,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    match = re.search(r"^STAGING=(/tmp/toolset\.[A-Za-z0-9]+)$", result.stdout, re.MULTILINE)
                    self.assertIsNotNone(match, result.stdout)
                    self.assertFalse(Path(match[1]).exists())


if __name__ == "__main__":
    unittest.main()
