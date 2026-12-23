"""Exercise live service smoke tests without contacting any services."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


TESTS = Path(__file__).resolve().parents[2] / "images/ubuntu/scripts/tests"
PWSH = shutil.which("pwsh")


class LiveServiceSmokeSafetyTests(unittest.TestCase):
    def test_image_tests_remain_available_and_live_branches_are_read_only(self):
        for name in ("WebServers", "Databases"):
            source = (TESTS / f"{name}.Tests.ps1").read_text(encoding="utf-8")
            branches = source.split("if ($env:LIVE_HOST_PROVISIONING -eq 'true')")[1:]
            self.assertEqual(len(branches), 2)
            for branch in branches:
                live = branch.split("\n        }", 1)[0]
                self.assertIn("systemctl is-active --quiet", live)
                self.assertIn("Set-ItResult -Skipped -Because", live)
                for forbidden in ("systemctl start", "systemctl stop", "CREATE DATABASE", "DROP DATABASE"):
                    self.assertNotIn(forbidden, live)
            self.assertIn("systemctl start", source)
            self.assertIn("systemctl stop", source)
        self.assertIn("CREATE DATABASE smoke_test", (TESTS / "Databases.Tests.ps1").read_text(encoding="utf-8"))

    @unittest.skipUnless(PWSH and sys.platform.startswith("linux"), "requires PowerShell on Linux")
    def test_live_active_and_inactive_services_without_starting_them(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            systemctl = root / "systemctl"
            systemctl.write_text('#!/bin/sh\nprintf "STATUS:%s\\n" "$*"\n[ "$TEST_ACTIVE" = true ]\n',
                                 encoding="utf-8")
            systemctl.chmod(0o755)
            harness = root / "harness.ps1"
            harness.write_text("""
function Describe { param($Name, [scriptblock] $Body) & $Body }
function It { param($Name, [scriptblock] $Body) & $Body }
function Set-ItResult {
    param([switch] $Skipped, [string] $Because)
    Write-Output "SKIPPED:$Because"
}
function Should {
    param([Parameter(ValueFromPipeline)] $ActualValue, [switch] $ReturnZeroExitCode, [string] $BeLike)
    process { if ($ReturnZeroExitCode) { Write-Output "CHECK:$ActualValue" } }
}
function Get-ToolsetContent { @{ postgresql = @{ version = '16' } } }
function psql { 'psql (PostgreSQL) 16.0' }
function pg_config { 'PostgreSQL 16.0' }
. $env:TEST_SCRIPT
""", encoding="utf-8")
            for name, checks in (
                ("WebServers", ("apachectl configtest", "sudo -n nginx -t")),
                ("Databases", ("pg_isready -h /var/run/postgresql -p 5432 -t 5",
                               "mysqladmin --no-defaults --protocol=socket --socket=/var/run/mysqld/mysqld.sock --connect-timeout=5 ping")),
            ):
                script = root / f"{name}.Tests.ps1"
                source = (TESTS / f"{name}.Tests.ps1").read_text(encoding="utf-8")
                script.write_text(source.replace("/usr/bin/systemctl", f"'{systemctl}'"), encoding="utf-8")
                for active in ("true", "false"):
                    with self.subTest(name=name, active=active):
                        env = dict(os.environ, TEST_SCRIPT=str(script), TEST_ACTIVE=active, LIVE_HOST_PROVISIONING="true")
                        result = subprocess.run([PWSH, "-NoLogo", "-NoProfile", "-NonInteractive", "-File", str(harness)],
                                                env=env, text=True, capture_output=True, check=False)
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertEqual(result.stdout.count("STATUS:is-active --quiet"), 2, result.stdout)
                        self.assertEqual(result.stdout.count("SKIPPED:"), 0 if active == "true" else 2, result.stdout)
                        for check in checks:
                            self.assertEqual("CHECK:" + check in result.stdout, active == "true", result.stdout)
                        for forbidden in ("systemctl start", "systemctl stop", "CREATE DATABASE", "DROP DATABASE"):
                            self.assertNotIn("CHECK:" + forbidden, result.stdout)


if __name__ == "__main__":
    unittest.main()
