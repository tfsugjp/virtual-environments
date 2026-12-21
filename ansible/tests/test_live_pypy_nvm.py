"""Exercise live PyPy detection and NVM preservation in temporary directories."""

import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
PYPY = ROOT / "images/ubuntu/scripts/build/install-pypy.sh"
NVM = ROOT / "images/ubuntu/scripts/build/install-nvm.sh"


@unittest.skipUnless(os.name == "posix" and shutil.which("bash"), "POSIX Bash is unavailable")
class LivePyPy(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.version = self.root / "PyPy/3.10.14"
        script = PYPY.read_text(encoding="utf-8")
        self.function = re.search(r"(?ms)^check_live_pypy_version\(\) \{\n.*?^\}\n", script)[0]

    def detect(self, version):
        return subprocess.run(
            ["bash", "-c", self.function + '\ncheck_live_pypy_version "$1"', "bash", version],
            env={**os.environ, "AGENT_TOOLSDIRECTORY": str(self.root)},
            text=True, capture_output=True, timeout=15,
        )

    def test_missing_incomplete_and_complete_entries(self):
        self.assertEqual(self.detect("3.10").returncode, 1)
        self.version.mkdir(parents=True)
        self.assertEqual(self.detect("3.10").returncode, 2)
        binary = self.version / "x64/bin"
        binary.mkdir(parents=True)
        for name in ("python", "python3", "pypy3"):
            path = binary / name
            path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            path.chmod(0o755)
        (self.version / "x64/PYPY_VERSION").write_text("7.3.17\n", encoding="utf-8")
        self.assertEqual(self.detect("3.10").returncode, 2)
        (self.version / "x64.complete").touch()
        self.assertEqual(self.detect("3.10").returncode, 0)
        self.assertEqual(self.detect("3.11").returncode, 1)
        self.assertEqual(self.detect("3.10*").returncode, 2)

    def test_linked_entries_are_not_accepted(self):
        target = self.root / "other"
        target.mkdir()
        self.version.parent.mkdir()
        self.version.symlink_to(target, target_is_directory=True)
        self.assertEqual(self.detect("3.10").returncode, 2)


@unittest.skipUnless(os.name == "posix" and shutil.which("bash"), "POSIX Bash is unavailable")
class LiveNvm(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.skel = self.root / "skel"
        self.skel.mkdir()
        self.environment = self.root / "environment"
        self.environment.write_text("CUSTOM=keep\n", encoding="utf-8")
        self.helpers = self.root / "helpers"
        self.helpers.mkdir()
        (self.helpers / "install.sh").write_text('''
validate_download_path() { return 0; }
get_github_api_json() { [[ ${NO_NETWORK:-0} != 1 ]] || return 90; echo '{}'; }
jq() { echo v0.40.3; }
download_with_retry() {
    cp "$HELPER_SCRIPTS/fixture.sh" "$2" || return 1
    printf '%s\\n' "$2"
}
''', encoding="utf-8")
        (self.helpers / "etc-environment.sh").touch()
        (self.helpers / "build-toolcache.sh").write_text(
            'validate_build_toolcache_stage() { [[ -d "$2" && ! -L "$2" ]]; }\n', encoding="utf-8"
        )
        (self.helpers / "fixture.sh").write_text('''
mkdir -p "$NVM_DIR/test"
printf 'nvm fixture\\n' > "$NVM_DIR/nvm.sh"
''', encoding="utf-8")
        self.script = self.root / "install-nvm.sh"
        self.script.write_text(
            NVM.read_text(encoding="utf-8").replace("/etc/skel", str(self.skel))
            .replace("/etc/environment", str(self.environment)), encoding="utf-8"
        )

    def run_nvm(self, **settings):
        return subprocess.run(
            ["bash", str(self.script), "--live-host"],
            env={**os.environ, "HELPER_SCRIPTS": str(self.helpers), **settings},
            text=True, capture_output=True, timeout=15,
        )

    def test_existing_install_and_configuration_are_preserved(self):
        nvm = self.skel / ".nvm"
        nvm.mkdir()
        (nvm / "nvm.sh").write_text("existing\n", encoding="utf-8")
        (nvm / "alias").mkdir()
        (nvm / "alias/default").write_text("custom\n", encoding="utf-8")
        profile = self.skel / ".profile"
        profile.write_text("export CUSTOM=keep\n", encoding="utf-8")
        self.environment.write_text("NVM_DIR=/custom/nvm\nCUSTOM=keep\n", encoding="utf-8")
        result = self.run_nvm(NO_NETWORK="1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((nvm / "nvm.sh").read_text(), "existing\n")
        self.assertEqual((nvm / "alias/default").read_text(), "custom\n")
        self.assertEqual(self.environment.read_text(), "NVM_DIR=/custom/nvm\nCUSTOM=keep\n")
        self.assertFalse((self.skel / ".bash_profile").exists())
        original = profile.read_text()
        self.assertTrue(original.startswith("export CUSTOM=keep\n"))
        self.assertEqual(original.count("nvm.sh"), 2)
        result = self.run_nvm(NO_NETWORK="1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(profile.read_text(), original)

    def test_new_install_is_staged_and_failed_install_is_removed(self):
        fixture = self.helpers / "fixture.sh"
        working_fixture = fixture.read_text(encoding="utf-8")
        fixture.write_text(working_fixture + "\nexit 23\n", encoding="utf-8")
        result = self.run_nvm()
        self.assertEqual(result.returncode, 23, result.stderr)
        self.assertFalse((self.skel / ".nvm").exists())
        self.assertEqual(list(self.skel.glob(".nvm-stage.*")), [])
        self.assertEqual(self.environment.read_text(), "CUSTOM=keep\n")
        fixture.write_text(working_fixture, encoding="utf-8")
        result = self.run_nvm()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.skel / ".nvm/alias/default").read_text(), "system\n")
        self.assertFalse((self.skel / ".nvm/test").exists())
        self.assertEqual(list(self.skel.glob(".nvm-stage.*")), [])
        self.assertIn("NVM_DIR=$HOME/.nvm", self.environment.read_text())
        self.assertEqual(self.run_nvm(NO_NETWORK="1").returncode, 0)

    def test_incomplete_existing_install_is_not_replaced(self):
        (self.skel / ".nvm").mkdir()
        (self.skel / ".nvm/keep").write_text("keep", encoding="utf-8")
        result = self.run_nvm(NO_NETWORK="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Incomplete existing NVM", result.stderr)
        self.assertEqual((self.skel / ".nvm/keep").read_text(), "keep")


if __name__ == "__main__":
    unittest.main()
