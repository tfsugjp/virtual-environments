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
    IMAGE_ONLY_DESCRIBES = (
        "Disk free space", "Azure resource disk mount timeout", "fwupd removed",
        "tmp.mount masked", "/tmp emptied at boot", "Kernel parameters",
        "ReadAhead udev rule", "Root filesystem performance options", "Dpkg options",
    )

    def image_only_headers(self):
        source = SYSTEM_TESTS.read_text(encoding="utf-8")
        headers = dict(re.findall(r'^Describe "([^"]+)"(.*?) \{$', source, re.MULTILINE))
        self.assertIn("$liveHost = $env:LIVE_HOST_PROVISIONING -eq 'true'", source)
        for name in self.IMAGE_ONLY_DESCRIBES:
            self.assertIn(name, headers)
            self.assertIn("$liveHost", headers[name], name)
            self.assertIn("-Skip:", headers[name], name)
        return headers

    def test_image_only_checks_skip_live(self):
        self.image_only_headers()

    @unittest.skipUnless(PWSH, "PowerShell is required to exercise skip conditions")
    def test_image_only_skip_conditions_without_pester(self):
        headers = self.image_only_headers()
        script = (
            "function Test-IsUbuntu22 { $env:TEST_UBUNTU -eq '22' }\n"
            "function Test-IsUbuntu26 { $env:TEST_UBUNTU -eq '26' }\n"
            "function Describe { param([string]$Name, [switch]$Skip, [scriptblock]$Fixture) "
            '"$Name|$($Skip.IsPresent)" }\n'
            "$liveHost = $env:LIVE_HOST_PROVISIONING -eq 'true'\n"
            + "\n".join(f'Describe "{name}"{headers[name]} {{}}' for name in self.IMAGE_ONLY_DESCRIBES)
        )
        for live, ubuntu, runner in (("true", "24", ""), ("true", "26", ""),
                                     ("false", "22", ""), ("false", "24", ""),
                                     ("false", "26", ""), ("false", "26", "runner")):
            with self.subTest(live=live, ubuntu=ubuntu, runner=runner):
                env = {**os.environ, "LIVE_HOST_PROVISIONING": live, "TEST_UBUNTU": ubuntu,
                       "AGENT_NAME": "", "RUNNER_NAME": runner}
                result = subprocess.run(
                    [PWSH, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
                    env=env, text=True, capture_output=True, check=False,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                actual = dict(line.split("|", 1) for line in result.stdout.splitlines())
                expected = {name: live == "true" for name in self.IMAGE_ONLY_DESCRIBES}
                expected["Disk free space"] |= bool(runner)
                expected["tmp.mount masked"] |= ubuntu != "26"
                expected["ReadAhead udev rule"] |= ubuntu == "22"
                self.assertEqual(actual, {name: str(skip) for name, skip in expected.items()})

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
