"""Regression checks for Windows software report dependencies."""

import os
from pathlib import Path
import re
import shutil
import subprocess
import unittest


REPORT_DIR = Path(__file__).resolve().parents[2] / "images/windows/scripts/docs-gen"


class WindowsReportDependencies(unittest.TestCase):
    def test_report_imports_android_module(self):
        report = (REPORT_DIR / "Generate-SoftwareReport.ps1").read_text(encoding="utf-8")
        self.assertRegex(
            report,
            r'(?m)^Import-Module \(Join-Path \$PSScriptRoot "SoftwareReport\.Android\.psm1"\)',
        )

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 is unavailable")
    def test_report_modules_export_required_functions(self):
        script = r"""
$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $env:REPORT_DIR 'SoftwareReport.Tools.psm1') -DisableNameChecking
Import-Module (Join-Path $env:REPORT_DIR 'SoftwareReport.Android.psm1') -DisableNameChecking
Get-Command -Name Build-AndroidTable, Build-AndroidEnvironmentTable -Module SoftwareReport.Android | Out-Null

# Supply a registry fixture inside the tools module so no Windows registry is needed.
& (Get-Module SoftwareReport.Tools) {
    function script:Get-ItemProperty {
        param([string] $Path)
        [pscustomobject]@{ BundleCachePath = 'C:\cache\Other.exe'; DisplayName = 'Other' }
        [pscustomobject]@{ BundleCachePath = 'C:\cache\WiX311.exe'; DisplayName = 'WiX Toolset v3.11.2' }
    }
}
$version = Get-WixVersion
if ($version -ne '3.11.2') { throw "Unexpected WiX version: $version" }
"""
        result = subprocess.run(
            ["pwsh", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
            env={**os.environ, "REPORT_DIR": str(REPORT_DIR)},
            text=True,
            capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
