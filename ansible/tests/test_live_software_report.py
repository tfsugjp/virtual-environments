"""Check live reporting and Homebrew boundaries without running Homebrew."""

from pathlib import Path
import os
import re
import shutil
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[2]
REPORT = ROOT / "images/ubuntu/scripts/docs-gen/SoftwareReport.Common.psm1"
POST_INSTALL = ROOT / "ansible/ubuntu2404/roles/post_install/tasks/main.yml"
PWSH = shutil.which("pwsh")


class LiveSoftwareReport(unittest.TestCase):
    def test_homebrew_install_is_skipped_for_live_hosts(self):
        source = POST_INSTALL.read_text(encoding="utf-8")
        task = source.split("- name: Install Homebrew\n", 1)[1].split("\n- name:", 1)[0]
        self.assertIn("install-homebrew.sh", task)
        self.assertIn("when: not (live_host_provisioning | default(false) | bool)", task)

    def test_dotnet_report_uses_private_commands_on_live_hosts(self):
        source = REPORT.read_text(encoding="utf-8")
        tools = source.split("function Get-DotnetTools {", 1)[1].split("\n}", 1)[0]
        live, image = tools.split('$env:PATH = "/etc/skel/.dotnet/tools:', 1)
        self.assertIn("Assert-LiveReportProvisioningBin", live)
        self.assertIn("/opt/runner-provisioning/bin/$name", live)
        self.assertNotIn("/etc/skel", live)
        self.assertIn("Invoke-Expression", image)

    def test_homebrew_note_distinguishes_live_hosts_and_images(self):
        source = (REPORT.parent / "Generate-SoftwareReport.ps1").read_text(encoding="utf-8")
        section = source.split('# Package Management', 1)[1].split('# Project Management', 1)[0]
        note = section.split('if ($env:LIVE_HOST_PROVISIONING -eq ', 1)[1]
        live, image = note.split("} else {", 1)
        self.assertIn("unavailable for live provisioning", live)
        self.assertNotIn("shellenv", live)
        self.assertIn("shellenv", image)

    def test_live_report_resets_module_path_before_imports(self):
        source = (REPORT.parent / "Generate-SoftwareReport.ps1").read_text(encoding="utf-8")
        reset = source.index("$env:PSModulePath =")
        imports = source.index("Import-Module ")
        self.assertLess(reset, imports)
        block = source[source.rindex("if ($env:LIVE_HOST_PROVISIONING", 0, reset):imports]
        self.assertIn("/opt/runner-provisioning/powershell-az-modules", block)
        self.assertIn("/opt/runner-provisioning/powershell-modules", block)
        self.assertIn("$PSHOME/Modules", block)
        self.assertNotIn("/usr/local/share", block)
        self.assertNotIn("/usr/share", block)

    @unittest.skipUnless(PWSH and os.name == "posix", "Linux PowerShell is required")
    def test_live_report_replaces_startup_module_paths(self):
        source = (REPORT.parent / "Generate-SoftwareReport.ps1").read_text(encoding="utf-8")
        block = re.search(r"if \(\$env:LIVE_HOST_PROVISIONING -eq 'true'\) \{\n.*?\n\}", source, re.DOTALL).group()
        script = r"""
$env:PSModulePath = '/untrusted/modules'
""" + block + r"""
$expected = @('/opt/runner-provisioning/powershell-az-modules',
    '/opt/runner-provisioning/powershell-modules', "$PSHOME/Modules") -join ':'
if ($env:PSModulePath -ne $expected) { throw 'Unexpected module search path' }
"""
        for live in (False, True):
            with self.subTest(live=live):
                check = script if live else script.replace(
                    "if ($env:PSModulePath -ne $expected)", "if ($env:PSModulePath -ne '/untrusted/modules')"
                )
                result = subprocess.run(
                    [PWSH, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", check],
                    env={**os.environ, "LIVE_HOST_PROVISIONING": str(live).lower()},
                    text=True, capture_output=True, check=False,
                )
                self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipUnless(PWSH and os.name == "posix", "Linux PowerShell is required")
    def test_homebrew_report_never_executes_brew_on_live_hosts(self):
        source = REPORT.read_text(encoding="utf-8")
        function = re.search(r"function Get-HomebrewVersion \{.*?\n\}", source, re.DOTALL).group()
        script = r"""
$ErrorActionPreference = 'Stop'
function Get-CommandResult {
    param($Command)
    if ($env:LIVE_HOST_PROVISIONING -eq 'true') { throw 'Homebrew executed on a live host' }
    if ($Command -ne '/home/linuxbrew/.linuxbrew/bin/brew --version') { throw 'Unexpected command' }
    [pscustomobject]@{ Output = 'Homebrew 4.5.6' }
}
""" + function + r"""
$env:LIVE_HOST_PROVISIONING = 'true'
if ((Get-HomebrewVersion) -ne 'Unavailable (not provisioned on live hosts)') { throw 'Missing live status' }
$env:LIVE_HOST_PROVISIONING = 'false'
if ((Get-HomebrewVersion) -ne '4.5.6') { throw 'Image reporting changed' }
"""
        result = subprocess.run([PWSH, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
                                text=True, capture_output=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
