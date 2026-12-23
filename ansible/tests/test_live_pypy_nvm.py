"""Exercise live PyPy detection and protected NVM provisioning in temporary directories."""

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
        self.prefix = self.root / "provisioning"
        self.profiles = self.root / "profile.d"
        self.profiles.mkdir()
        self.skel = self.root / "skel"
        self.skel.mkdir()
        self.environment = self.root / "environment"
        self.environment.write_text("CUSTOM=keep\n", encoding="utf-8")
        self.helpers = self.root / "helpers"
        self.helpers.mkdir()
        (self.helpers / "install.sh").write_text('''
validate_download_path() { return 0; }
get_github_api_json() { [[ "$NO_NETWORK" != 1 ]] || return 90; echo '{}'; }
jq() { echo v0.40.3; }
download_with_retry() {
    cp "$HELPER_SCRIPTS/fixture.sh" "$2" || return 1
    printf '%s\\n' "$2"
}
''', encoding="utf-8")
        (self.helpers / "build-toolcache.sh").write_text('''
prepare_build_toolcache() {
    export PROVISIONING_PREFIX="$TEST_ROOT/provisioning"
    mkdir -p "$PROVISIONING_PREFIX"
}
create_build_toolcache_stage() { mktemp -d "$TEST_ROOT/.build-toolcache.XXXXXXXX"; }
validate_build_toolcache_stage() { [[ -d "$2" && ! -L "$2" ]]; }
publish_provisioning_tree() { mv -T "$2" "$PROVISIONING_PREFIX/$3"; }
''', encoding="utf-8")
        (self.helpers / "fixture.sh").write_text('''
mkdir -p "$NVM_DIR/test"
cat > "$NVM_DIR/nvm.sh" <<'NVM'
nvm() { [[ "$1" == --version ]]; }
NVM
printf 'fixture\\n' > "$NVM_DIR/nvm-exec"
''', encoding="utf-8")
        self.script = self.root / "install-nvm.sh"
        self.script.write_text(
            NVM.read_text(encoding="utf-8")
            .replace("/etc/profile.d", str(self.profiles))
            .replace("/opt/runner-provisioning", str(self.prefix)),
            encoding="utf-8",
        )

    def run_nvm(self, **settings):
        return subprocess.run(
            ["bash", str(self.script), "--live-host"],
            env={**os.environ, "HELPER_SCRIPTS": str(self.helpers),
                 "TEST_ROOT": str(self.root), "NO_NETWORK": "0", **settings},
            text=True, capture_output=True, timeout=15,
        )

    def test_existing_install_and_configuration_are_preserved(self):
        nvm = self.prefix / "nvm"
        nvm.mkdir(parents=True)
        (nvm / "nvm.sh").write_text("nvm() { [[ \"$1\" == --version ]]; }\n", encoding="utf-8")
        (nvm / "nvm-exec").write_text("existing\n", encoding="utf-8")
        old_nvm = self.skel / ".nvm"
        old_nvm.mkdir()
        (old_nvm / "nvm.sh").write_text("existing user configuration\n", encoding="utf-8")
        self.environment.write_text("NVM_DIR=/custom/nvm\nCUSTOM=keep\n", encoding="utf-8")
        result = self.run_nvm(NO_NETWORK="1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((old_nvm / "nvm.sh").read_text(), "existing user configuration\n")
        self.assertEqual((nvm / "nvm-exec").read_text(), "existing\n")
        self.assertEqual(self.environment.read_text(), "NVM_DIR=/custom/nvm\nCUSTOM=keep\n")
        profile = self.profiles / "runner-nvm.sh"
        original = profile.read_text()
        self.assertIn(str(nvm / "nvm.sh"), original)
        self.assertEqual(self.run_nvm(NO_NETWORK="1").returncode, 0)
        self.assertEqual(profile.read_text(), original)

    def test_new_install_is_staged_and_failed_install_is_removed(self):
        fixture = self.helpers / "fixture.sh"
        working_fixture = fixture.read_text(encoding="utf-8")
        fixture.write_text(working_fixture + "\nexit 23\n", encoding="utf-8")
        result = self.run_nvm()
        self.assertEqual(result.returncode, 23, result.stderr)
        self.assertFalse((self.prefix / "nvm").exists())
        self.assertEqual(list(self.root.glob(".build-toolcache.*")), [])
        self.assertEqual(list(self.profiles.iterdir()), [])
        fixture.write_text(working_fixture, encoding="utf-8")
        result = self.run_nvm()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.prefix / "nvm/nvm.sh").is_file())
        self.assertFalse((self.prefix / "nvm/test").exists())
        self.assertEqual(list(self.root.glob(".build-toolcache.*")), [])
        self.assertEqual(self.environment.read_text(), "CUSTOM=keep\n")
        self.assertEqual(self.run_nvm(NO_NETWORK="1").returncode, 0)

    def test_incomplete_existing_install_is_not_replaced(self):
        nvm = self.prefix / "nvm"
        nvm.mkdir(parents=True)
        (nvm / "keep").write_text("keep", encoding="utf-8")
        result = self.run_nvm(NO_NETWORK="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Incomplete existing NVM", result.stderr)
        self.assertEqual((nvm / "keep").read_text(), "keep")
        self.assertEqual(list(self.profiles.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
