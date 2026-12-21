"""Check the live system validation command without reading host sysctls."""

import os
from pathlib import Path
import re
import shutil
import subprocess
import unittest


SYSTEM_TESTS = Path(__file__).resolve().parents[2] / "images/ubuntu/scripts/tests/System.Tests.ps1"
PWSH = shutil.which("pwsh")


class SystemLiveValidationTests(unittest.TestCase):
    def sysctl_helper(self):
        source = SYSTEM_TESTS.read_text(encoding="utf-8")
        match = re.search(
            r"(?ms)^(?P<indent>[ \t]*)function Get-SystemValidationSysctl\s*\{.*?"
            r"^(?P=indent)\}[ \t]*$", source,
        )
        self.assertIsNotNone(match, "Missing system validation sysctl helper")
        return source, match.group()

    def test_live_sysctl_uses_absolute_paths(self):
        source, helper = self.sysctl_helper()
        self.assertIn("$env:LIVE_HOST_PROVISIONING -eq 'true'", helper)
        self.assertIn("/usr/bin/sudo /usr/sbin/sysctl -n $Name", helper)
        self.assertIn("sudo sysctl -n $Name", helper)
        self.assertNotIn("sudo sysctl", source.replace(helper, ""))
        self.assertIn("Get-SystemValidationSysctl -Name $Name", source)
        self.assertIn("Get-SystemValidationSysctl -Name vm.max_map_count", source)

    @unittest.skipUnless(PWSH, "PowerShell is required to exercise the helper")
    def test_sysctl_mode_selection_without_sudo(self):
        _, helper = self.sysctl_helper()
        helper = helper.replace("/usr/bin/sudo /usr/sbin/sysctl", "Invoke-TestLiveSysctl")
        helper = helper.replace("sudo sysctl", "Invoke-TestImageSysctl")
        script = (
            "function Invoke-TestLiveSysctl { 'live:' + ($args -join ' ') }\n"
            "function Invoke-TestImageSysctl { 'image:' + ($args -join ' ') }\n"
            + helper + "\nGet-SystemValidationSysctl -Name vm.max_map_count\n"
        )
        for live, expected in (("true", "live:-n vm.max_map_count"),
                               ("false", "image:-n vm.max_map_count")):
            with self.subTest(live=live):
                result = subprocess.run(
                    [PWSH, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
                    env={**os.environ, "LIVE_HOST_PROVISIONING": live},
                    text=True, capture_output=True, check=False,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip(), expected)


if __name__ == "__main__":
    unittest.main()
