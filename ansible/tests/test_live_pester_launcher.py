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
    def test_launcher_rejects_missing_file_and_extra_arguments(self):
        script = HELPERS / "invoke-tests.sh"
        for args in ([], [""], ["Tools", "name", "extra"]):
            with self.subTest(args=args):
                result = subprocess.run(["bash", "-e", str(script), *args],
                                        capture_output=True, text=True, check=False)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn("Usage:", result.stderr)

    @unittest.skipUnless(PWSH, "requires PowerShell")
    def test_optional_test_name_in_live_and_image_modes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            helpers, tests = root / "helpers", root / "tests"
            helpers.mkdir()
            tests.mkdir()
            (helpers / "check-build-toolcache.py").write_text("pass\n", encoding="utf-8")
            (tests / "Helpers.psm1").write_text(
                "function Invoke-PesterTests {\n"
                "    param([string]$TestFile, [string]$TestName)\n"
                "    [Console]::WriteLine('FILE:' + $TestFile)\n"
                "    [Console]::WriteLine('NAME_BOUND:' + $PSBoundParameters.ContainsKey('TestName'))\n"
                "    [Console]::WriteLine('NAME:' + $TestName)\n"
                "}\n"
                "Export-ModuleMember -Function Invoke-PesterTests\n", encoding="utf-8",
            )
            pwsh_root, provisioning, bin_dir = root / "pwsh", root / "provisioning", root / "bin"
            for path in (pwsh_root, provisioning, bin_dir):
                path.mkdir()
            for path, flags in ((pwsh_root / "pwsh", ""),
                                (bin_dir / "pwsh", "-NoLogo -NoProfile -NonInteractive ")):
                path.write_text(f'#!/bin/sh\nexec "$TEST_REAL_PWSH" {flags}"$@"\n', encoding="utf-8")
                path.chmod(0o755)
            script = root / "invoke-tests.sh"
            script.write_text(
                (HELPERS / "invoke-tests.sh").read_text(encoding="utf-8")
                .replace("/opt/microsoft/powershell/7", str(pwsh_root))
                .replace("/opt/runner-provisioning", str(provisioning)), encoding="utf-8",
            )
            for live in ("true", "false"):
                env = dict(os.environ, HELPER_SCRIPTS=str(helpers), LIVE_HOST_PROVISIONING=live,
                           TEST_REAL_PWSH=PWSH, HOME=str(root),
                           PATH=str(bin_dir) + os.pathsep + os.environ.get("PATH", ""))
                for args in (["ActionArchiveCache"], ["Android"], ["DotnetSDK"],
                             ["Tools", "name; exit 9"], ["Tools", ""]):
                    with self.subTest(live=live, args=args):
                        result = subprocess.run(["bash", "-e", str(script), *args], env=env,
                                                capture_output=True, text=True, check=False)
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertIn("FILE:" + args[0], result.stdout)
                        named = len(args) > 1 and bool(args[1])
                        self.assertIn("NAME_BOUND:" + str(named), result.stdout)
                        if named:
                            self.assertIn("NAME:" + args[1], result.stdout)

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

    def test_haskell_uses_only_a_validated_ghcup_tree(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            helpers, pwsh_root, provisioning = root / "helpers", root / "pwsh", root / "provisioning"
            ghcup_root = root / "local" / ".ghcup"
            for path in (helpers, pwsh_root, provisioning, ghcup_root / "bin"):
                path.mkdir(parents=True)
            (helpers / "check-build-toolcache.py").write_text(
                "import os, sys\n"
                "with open(os.environ['CHECK_LOG'], 'a') as log: log.write(sys.argv[1] + '\\n')\n"
                "if sys.argv[1] == os.environ.get('FAIL_CHECK'): sys.exit(1)\n", encoding="utf-8",
            )
            pwsh = pwsh_root / "pwsh"
            pwsh.write_text('#!/bin/sh\nprintf "PATH:%s\\nGHCUP_BASE:%s\\n" "$PATH" '
                            '"${GHCUP_INSTALL_BASE_PREFIX:-}"\n', encoding="utf-8")
            pwsh.chmod(0o755)
            ghcup = ghcup_root / "bin/ghcup"
            ghcup.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            ghcup.chmod(0o755)
            script = root / "invoke-tests.sh"
            script.write_text(
                (HELPERS / "invoke-tests.sh").read_text(encoding="utf-8")
                .replace("/opt/microsoft/powershell/7", str(pwsh_root))
                .replace("/opt/runner-provisioning", str(provisioning))
                .replace("/usr/local/.ghcup", str(ghcup_root)), encoding="utf-8",
            )
            log = root / "checks"
            env = dict(os.environ, HELPER_SCRIPTS=str(helpers), LIVE_HOST_PROVISIONING="true",
                       CHECK_LOG=str(log), GHCUP_USE_XDG_DIRS="1")
            env.pop("FAIL_CHECK", None)
            command = ["bash", "-e", str(script)]
            result = subprocess.run(command + ["Haskell"], env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(log.read_text(encoding="utf-8").splitlines()[-1], str(ghcup_root))
            self.assertIn(f"PATH:{ghcup_root}/bin:{provisioning}/bin:/usr/sbin:/usr/bin:/sbin:/bin", result.stdout)
            self.assertIn(f"GHCUP_BASE:{ghcup_root.parent}", result.stdout)
            result = subprocess.run(command + ["Haskell"], env=dict(env, FAIL_CHECK=str(ghcup_root)),
                                    capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("PATH:", result.stdout)
            ghcup.unlink()
            log.write_text("", encoding="utf-8")
            result = subprocess.run(command + ["Tools"], env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotIn(str(ghcup_root), log.read_text(encoding="utf-8"))
            self.assertNotIn(str(ghcup_root), result.stdout)
            result = subprocess.run(command + ["Haskell"], env=env, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("PATH:", result.stdout)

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
