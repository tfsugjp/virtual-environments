"""Check the privileged Pester launcher without starting PowerShell."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


HELPERS = Path(__file__).resolve().parents[2] / "images/ubuntu/scripts/helpers"
RUN_ALL = HELPERS.parent / "tests/RunAll-Tests.ps1"
PWSH = shutil.which("pwsh")


@unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("bash"), "requires Bash on Linux")
class LivePesterLauncherTests(unittest.TestCase):
    def test_run_all_resets_module_paths_before_import(self):
        source = RUN_ALL.read_text(encoding="utf-8")
        reset = source.index("$env:PSModulePath =")
        self.assertLess(source.index("$PSModuleAutoLoadingPreference = 'None'"), reset)
        self.assertLess(source.index("check-build-toolcache.py"), reset)
        self.assertLess(reset, source.index("Import-Module"))
        for path in ("powershell-az-modules", "powershell-modules", "$PSHOME/Modules"):
            self.assertIn(path, source)

    @unittest.skipUnless(PWSH, "requires PowerShell")
    def test_run_all_replaces_startup_module_paths_before_loading_helpers(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            checker = root / "checker.py"
            checker.write_text(
                "import os, sys\n"
                "with open(os.environ['CHECK_LOG'], 'a') as log: log.write(sys.argv[1] + '\\n')\n"
                "if sys.argv[1] == os.environ.get('FAIL_CHECK'): sys.exit(1)\n",
                encoding="utf-8",
            )
            source = RUN_ALL.read_text(encoding="utf-8")
            source = source.replace(
                "if ($PSHOME -ne '/opt/microsoft/powershell/7')", "if ($false)"
            ).replace("/opt/runner-provisioning", str(root / "provisioning"))
            source = source.replace('"$PSScriptRoot/../helpers/check-build-toolcache.py"', '"$env:TEST_CHECKER"')
            source = source.replace('Import-Module "$PSScriptRoot/Helpers.psm1" -DisableNameChecking',
                                    '[Console]::WriteLine("MODULES:" + $env:PSModulePath)')
            source = source.replace('Invoke-PesterTests "*"',
                                    '[Console]::WriteLine("PREFERENCE:" + $PSModuleAutoLoadingPreference)')
            script = root / "RunAll-Tests.ps1"
            script.write_text(source, encoding="utf-8")
            log = root / "checks"
            env = dict(os.environ, LIVE_HOST_PROVISIONING="true", PSModulePath="/untrusted/modules",
                       TEST_CHECKER=str(checker), CHECK_LOG=str(log))
            command = [PWSH, "-NoLogo", "-NoProfile", "-NonInteractive", "-File", str(script)]
            result = subprocess.run(command, env=env, capture_output=True, text=True, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            paths = log.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(paths), 4)
            self.assertIn("MODULES:" + ":".join(paths[1:]), result.stdout)
            self.assertIn("PREFERENCE:All", result.stdout)
            self.assertNotIn("/untrusted/modules", result.stdout)
            result = subprocess.run(command, env=dict(env, FAIL_CHECK=paths[1]),
                                    capture_output=True, text=True, check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("MODULES:", result.stdout)

    def test_live_launcher_validates_paths_and_uses_only_private_modules(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            helpers = root / "helpers"
            helpers.mkdir()
            (helpers / "check-build-toolcache.py").write_text(
                "import os, sys\n"
                "with open(os.environ['CHECK_LOG'], 'a') as log: log.write(sys.argv[1] + '\\n')\n"
                "if sys.argv[1] == os.environ.get('FAIL_CHECK'): sys.exit(1)\n",
                encoding="utf-8",
            )
            pwsh_root = root / "pwsh"
            pwsh_root.mkdir()
            pwsh = pwsh_root / "pwsh"
            pwsh.write_text(
                '#!/bin/sh\n'
                'printf "HOME:%s\\nPATH:%s\\nMODULES:%s\\nFILE:%s\\nNAME:%s\\n" '
                '"$HOME" "$PATH" "$PSModulePath" "$RUNNER_PESTER_TEST_FILE" "$RUNNER_PESTER_TEST_NAME"\n'
                'for arg do printf "ARG:%s\\n" "$arg"; done\n',
                encoding="utf-8",
            )
            pwsh.chmod(0o755)
            provisioning = root / "provisioning"
            provisioning.mkdir()
            script = root / "invoke-tests.sh"
            script.write_text(
                (HELPERS / "invoke-tests.sh").read_text(encoding="utf-8")
                .replace("/opt/microsoft/powershell/7", str(pwsh_root))
                .replace("/opt/runner-provisioning", str(provisioning)),
                encoding="utf-8",
            )
            log = root / "checks"
            env = dict(os.environ, HELPER_SCRIPTS=str(helpers), LIVE_HOST_PROVISIONING="true",
                       CHECK_LOG=str(log), PSModulePath="/untrusted/modules")
            command = ["bash", "-e", str(script), "Tools", "name; exit 9"]
            result = subprocess.run(command, env=env, capture_output=True, text=True, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(log.read_text(encoding="utf-8").splitlines(), [
                str(pwsh_root), str(provisioning / "powershell-modules"),
                str(provisioning / "powershell-az-modules"), "--provisioning-bin",
            ])
            self.assertIn("ARG:-NoProfile", result.stdout)
            self.assertIn("ARG:-NonInteractive", result.stdout)
            self.assertIn('$PSModuleAutoLoadingPreference = "None"', result.stdout)
            self.assertIn("$env:PSModulePath = $env:RUNNER_PROTECTED_PSMODULEPATH", result.stdout)
            self.assertLess(result.stdout.index("$env:PSModulePath ="), result.stdout.index("Import-Module"))
            self.assertIn("HOME:/root", result.stdout)
            self.assertIn(f"MODULES:{provisioning}/powershell-az-modules:"
                          f"{provisioning}/powershell-modules:{pwsh_root}/Modules", result.stdout)
            self.assertIn("NAME:name; exit 9", result.stdout)
            self.assertNotIn("name; exit 9", "\n".join(
                line for line in result.stdout.splitlines() if line.startswith("ARG:")))
            for fail in (str(pwsh_root), str(provisioning / "powershell-modules"),
                         str(provisioning / "powershell-az-modules"), "--provisioning-bin"):
                with self.subTest(fail=fail):
                    result = subprocess.run(command, env=dict(env, FAIL_CHECK=fail),
                                            capture_output=True, text=True, check=False)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertNotIn("ARG:-NoProfile", result.stdout)
            pwsh.unlink()
            pwsh.symlink_to(root / "external-pwsh")
            result = subprocess.run(command, env=env, capture_output=True, text=True, check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Protected PowerShell executable", result.stderr)

    def test_install_helper_propagates_live_mode_and_preserves_inherited_mode(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "invoke-tests.sh").write_text(
                'printf "%s:%s:%s\\n" "${LIVE_HOST_PROVISIONING:-unset}" "$1" "$2"\n',
                encoding="utf-8",
            )
            command = ["bash", "-e", "-c",
                       'source "$1"; live_host="$2"; invoke_tests Tools Example', "test",
                       str(HELPERS / "install.sh")]
            for live_host, inherited, expected in (
                ("true", "false", "true"), ("false", "true", "true"), ("false", "false", "false"),
            ):
                with self.subTest(live_host=live_host, inherited=inherited):
                    result = subprocess.run(
                        command + [live_host], env=dict(os.environ, HELPER_SCRIPTS=str(root),
                                                        LIVE_HOST_PROVISIONING=inherited),
                        capture_output=True, text=True, check=False,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout.strip(), f"{expected}:Tools:Example")


if __name__ == "__main__":
    unittest.main()
