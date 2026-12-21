"""Check the process-local environment used by privileged PowerShell scripts."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


BUILD = Path(__file__).resolve().parents[2] / "images/ubuntu/scripts/build"
INITIALIZER = BUILD / "Initialize-ProvisioningEnvironment.ps1"
SCRIPTS = (
    "Configure-Toolset.ps1",
    "Install-Toolset.ps1",
    "Install-PowerShellModules.ps1",
    "Install-PowerShellAzModules.ps1",
)
SYSTEM_PATH = "/usr/sbin:/usr/bin:/sbin:/bin"
PROVISIONING_PATH = SYSTEM_PATH + ":/opt/runner-provisioning/bin"


class ProvisioningScriptConfiguration(unittest.TestCase):
    def test_all_scripts_initialize_before_loading_modules(self):
        for name in SCRIPTS:
            with self.subTest(script=name):
                script = (BUILD / name).read_text(encoding="utf-8")
                initialize = script.index('. "$PSScriptRoot/Initialize-ProvisioningEnvironment.ps1"')
                self.assertLess(initialize, script.index("Import-Module"))
                self.assertNotIn("/usr/local/bin", script)
                self.assertNotIn("/usr/local/sbin", script)
                self.assertNotIn("/usr/local/sbin", INITIALIZER.read_text(encoding="utf-8"))


@unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("pwsh")
                     and Path("/usr/bin/python3").exists(), "Linux PowerShell 7 is required")
class ProvisioningEnvironment(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.log = self.root / "checker.json"
        checker = self.root / "check-build-toolcache.py"
        checker.write_text(
            "import json, os, sys\n"
            "with open(os.environ['CHECK_LOG'], 'w') as log:\n"
            "    json.dump({'path': os.environ['PATH'], 'args': sys.argv[1:]}, log)\n"
            "sys.exit(int(os.environ['CHECK_STATUS']))\n", encoding="utf-8",
        )

    def initialize(self, status):
        command = r"""
$ErrorActionPreference = 'Stop'
. $env:TEST_INITIALIZER
[Console]::WriteLine("PATH=$env:PATH")
[Console]::WriteLine("HOME=$env:HOME")
[Console]::WriteLine("MODULES=$env:PSModulePath")
[Console]::WriteLine("AUTO=$PSModuleAutoLoadingPreference")
"""
        pwsh = shutil.which("pwsh")
        return subprocess.run(
            [pwsh, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", command],
            env={**os.environ, "PATH": str(self.root / "untrusted") + ":" + os.environ["PATH"],
                 "PSModulePath": str(self.root / "untrusted-modules"), "HOME": str(self.root),
                 "HELPER_SCRIPTS": str(self.root), "TEST_INITIALIZER": str(INITIALIZER),
                 "CHECK_LOG": str(self.log), "CHECK_STATUS": str(status)},
            text=True, capture_output=True, timeout=60,
        )

    def test_protected_bin_is_checked_before_it_is_added(self):
        result = self.initialize(0)
        self.assertEqual(result.returncode, 0, result.stderr)
        check = json.loads(self.log.read_text(encoding="utf-8"))
        self.assertEqual(check, {"path": SYSTEM_PATH, "args": ["--provisioning-bin"]})
        self.assertIn("PATH=" + PROVISIONING_PATH, result.stdout)
        self.assertIn("HOME=/root", result.stdout)
        self.assertIn("AUTO=None", result.stdout)
        self.assertNotIn("untrusted", result.stdout)

    def test_validation_failure_prevents_initialization(self):
        result = self.initialize(3)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("protected provisioning bin directory failed validation", result.stderr)
        self.assertNotIn("PATH=", result.stdout)


if __name__ == "__main__":
    unittest.main()
