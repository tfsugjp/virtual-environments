"""Exercise .NET Pester tests with protected and untrusted command fixtures."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "images/ubuntu/scripts"
PWSH = shutil.which("pwsh")


@unittest.skipUnless(os.name == "posix" and PWSH, "POSIX PowerShell is unavailable")
class DotnetPesterEnvironment(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        available = subprocess.run(
            [PWSH, "-NoProfile", "-NonInteractive", "-Command",
             "if (Get-Module -ListAvailable Pester | Where-Object { $_.Version.Major -eq 5 }) { exit 0 }; exit 1"],
            capture_output=True, text=True, timeout=30, check=False,
        )
        if available.returncode:
            raise unittest.SkipTest("Pester 5 is unavailable")

    def test_live_and_protected_image_do_not_execute_untrusted_tools(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            prefix = root / "protected"
            protected_bin = prefix / "bin"
            untrusted_bin = root / "untrusted/bin"
            protected_bin.mkdir(parents=True)
            untrusted_bin.mkdir(parents=True)
            (root / "tests").mkdir()
            (root / "helpers").mkdir()
            shutil.copy(SCRIPTS / "helpers/Common.Helpers.psm1", root / "helpers")
            test_file = root / "tests/DotnetSDK.Tests.ps1"
            test_file.write_text(
                (SCRIPTS / "tests/DotnetSDK.Tests.ps1").read_text(encoding="utf-8")
                .replace("/opt/runner-provisioning", str(prefix)),
                encoding="utf-8",
            )
            (root / "toolset.json").write_text(json.dumps({
                "dotnet": {"versions": ["8.0", "10.0"],
                           "tools": [{"name": "nbgv", "test": "nbgv --version"}]},
            }), encoding="utf-8")
            dotnet = protected_bin / "dotnet"
            dotnet.write_text(
                '#!/bin/sh\n'
                '[ "$DOTNET_ROOT" = "$EXPECTED_DOTNET_ROOT" ] || exit 41\n'
                '[ -z "${DOTNET_ROOT_X64+x}" ] && [ -z "${DOTNET_STARTUP_HOOKS+x}" ] || exit 42\n'
                'printf "dotnet %s\\n" "$*" >> "$COMMAND_LOG"\n'
                'case "$1" in\n'
                '  --list-sdks) printf "8.0.408 [/sdk]\\n10.0.101 [/sdk]\\n" ;;\n'
                '  --list-runtimes) printf "Microsoft.NETCore.App 8.0.15 [/runtime]\\nMicrosoft.NETCore.App 10.0.1 [/runtime]\\n" ;;\n'
                '  --version) echo 10.0.101 ;;\n'
                '  *) exit 1 ;;\n'
                'esac\n', encoding="utf-8",
            )
            nbgv = protected_bin / "nbgv"
            nbgv.write_text(
                '#!/bin/sh\n'
                'printf "nbgv %s\\n" "$*" >> "$COMMAND_LOG"\n'
                '[ ! -e "$FAIL_NBGV" ] || exit 43\n'
                'echo 1.0\n', encoding="utf-8",
            )
            for tool in (dotnet, nbgv):
                tool.chmod(0o755)
            for name in ("dotnet", "nbgv"):
                tool = untrusted_bin / name
                tool.write_text('#!/bin/sh\necho unsafe >> "$POISON_LOG"\nexit 33\n', encoding="utf-8")
                tool.chmod(0o755)

            runner = r'''
$ErrorActionPreference = "Stop"
$pester = Get-Module -ListAvailable Pester | Where-Object { $_.Version.Major -eq 5 } |
    Sort-Object Version -Descending | Select-Object -First 1
Import-Module $pester.Path
Import-Module $env:PESTER_HELPERS -DisableNameChecking
$env:DOTNET_ROOT = "/untrusted"
$env:DOTNET_ROOT_X64 = "/untrusted"
$env:DOTNET_STARTUP_HOOKS = "/untrusted/hook.dll"
$originalPath = $env:PATH
$result = Invoke-Pester -Path $env:DOTNET_TEST_FILE -PassThru -Output None
@{ total = $result.TotalCount; failed = $result.FailedCount; containers = $result.FailedContainersCount
   restored = ($env:PATH -eq $originalPath -and $env:DOTNET_ROOT -eq "/untrusted" -and
               $env:DOTNET_ROOT_X64 -eq "/untrusted" -and $env:DOTNET_STARTUP_HOOKS -eq "/untrusted/hook.dll") } |
    ConvertTo-Json -Compress
'''
            env = {
                **os.environ, "PATH": f"{untrusted_bin}:/usr/sbin:/usr/bin:/sbin:/bin",
                "INSTALLER_SCRIPT_FOLDER": str(root),
                "PESTER_HELPERS": str(SCRIPTS / "tests/Helpers.psm1"),
                "DOTNET_TEST_FILE": str(test_file),
                "EXPECTED_DOTNET_ROOT": str(prefix / "dotnet"),
                "COMMAND_LOG": str(root / "commands"),
                "POISON_LOG": str(root / "poison"),
                "FAIL_NBGV": str(root / "fail-nbgv"),
            }

            def counts(live):
                env["LIVE_HOST_PROVISIONING"] = live
                result = subprocess.run(
                    [PWSH, "-NoProfile", "-NonInteractive", "-Command", runner],
                    env=env, text=True, capture_output=True, timeout=90, check=False,
                )
                self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
                return json.loads(result.stdout.splitlines()[-1])

            expected = {"total": 8, "failed": 0, "containers": 0, "restored": True}
            for live in ("true", "false"):
                with self.subTest(live=live):
                    self.assertEqual(counts(live), expected)
            self.assertIn("nbgv --version", (root / "commands").read_text(encoding="utf-8"))
            self.assertFalse((root / "poison").exists())
            (root / "fail-nbgv").touch()
            self.assertEqual(counts("true"), {**expected, "failed": 1})
            self.assertFalse((root / "poison").exists())


if __name__ == "__main__":
    unittest.main()
