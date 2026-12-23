"""Exercise CMake release selection and checksum handling without network access."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
INSTALLER = ROOT / "images/ubuntu/scripts/build/install-cmake.sh"


@unittest.skipUnless(os.name == "posix" and shutil.which("bash") and shutil.which("jq"),
                     "Bash and jq are required")
class CMakeInstaller(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.helpers = self.root / "helpers"
        self.helpers.mkdir()
        self.prefix = self.root / "prefix"
        self.log = self.root / "requests"
        self.installer = self.root / "installer.sh"
        self.installer.write_text('''#!/bin/bash
set -e
exclude_subdir=false
for arg in "$@"; do
    case "$arg" in
        --prefix=*) prefix=${arg#--prefix=} ;;
        --exclude-subdir) exclude_subdir=true ;;
    esac
done
[[ "$exclude_subdir" == true && -d "$prefix" && ! -L "$prefix" ]] || exit 42
mkdir -p "$prefix/bin"
for name in cmake ctest cpack; do
    printf '#!/bin/sh\\nexit 0\\n' > "$prefix/bin/$name"
    chmod 0755 "$prefix/bin/$name"
done
touch "$TEST_ROOT/ran"
''', encoding="utf-8")
        (self.helpers / "os.sh").write_text(
            'is_x64() { [[ "$TEST_ARCH" == x86_64 ]]; }\n'
            'is_arm64() { [[ "$TEST_ARCH" == aarch64 ]]; }\n', encoding="utf-8",
        )
        (self.helpers / "build-toolcache.sh").write_text('''
prepare_build_toolcache() {
    export PROVISIONING_PREFIX="$TEST_ROOT/prefix" PROVISIONING_BIN="$TEST_ROOT/prefix/bin"
    mkdir -p "$PROVISIONING_BIN"
}
validate_build_toolcache_stage() { [[ ! -L "$2" ]]; }
create_build_toolcache_stage() { mktemp -d "$TEST_ROOT/stage.XXXXXXXX"; }
link_provisioning_tool() { ln -sfn "$1" "$PROVISIONING_BIN/$2"; }
''', encoding="utf-8")
        (self.helpers / "install.sh").write_text('''
get_toolset_value() { printf '%s\\n' "$REQUESTED"; }
get_github_api_json() {
    printf 'api %s\\n' "$1" >> "$TEST_ROOT/requests"
    [[ "$NO_NETWORK" != 1 ]] || return 1
    cat "$TEST_ROOT/release.json"
}
download_with_retry() {
    printf 'download %s\\n' "$1" >> "$TEST_ROOT/requests"
    case "$1" in
        "$INSTALLER_URL") cp "$TEST_ROOT/installer.sh" "$2" ;;
        "$CHECKSUM_URL") cp "$TEST_ROOT/checksums.txt" "$2" ;;
        *) return 1 ;;
    esac
    printf '%s\\n' "$2"
}
use_checksum_comparison() {
    local hash
    hash=$(sha256sum "$1")
    [[ "${hash%% *}" == "$2" ]]
}
invoke_tests() { :; }
''', encoding="utf-8")

    def release(self, version="4.5.2", arch="x86_64", tag=None, bad_url=False):
        tag = tag or f"v{version}"
        base = f"https://github.com/Kitware/CMake/releases/download/{tag}"
        installer_name = f"cmake-{version}-linux-{arch}.sh"
        checksum_name = f"cmake-{version}-SHA-256.txt"
        self.installer_url = f"{base}/{installer_name}"
        self.checksum_url = f"{base}/{checksum_name}"
        release = {
            "tag_name": tag, "draft": False, "prerelease": False,
            "assets": [
                {"name": installer_name, "browser_download_url":
                 "https://example.invalid/installer" if bad_url else self.installer_url},
                {"name": checksum_name, "browser_download_url": self.checksum_url},
            ],
        }
        (self.root / "release.json").write_text(json.dumps(release), encoding="utf-8")
        digest = hashlib.sha256(self.installer.read_bytes()).hexdigest()
        (self.root / "checksums.txt").write_text(f"{digest}  {installer_name}\n", encoding="utf-8")

    def run_installer(self, requested, arch="x86_64", no_network="0"):
        return subprocess.run(
            ["bash", str(INSTALLER)],
            env={**os.environ, "HELPER_SCRIPTS": str(self.helpers), "TEST_ROOT": str(self.root),
                 "REQUESTED": requested, "TEST_ARCH": arch, "NO_NETWORK": no_network,
                 "INSTALLER_URL": self.installer_url, "CHECKSUM_URL": self.checksum_url},
            text=True, capture_output=True, timeout=30, check=False,
        )

    def test_latest_uses_one_release_for_both_assets(self):
        self.release()
        result = self.run_installer("latest")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.prefix / "cmake-4.5.2/bin/cmake").is_file())
        self.assertTrue((self.prefix / "bin/cmake").is_symlink())
        self.assertEqual(self.log.read_text().splitlines(), [
            "api repos/Kitware/CMake/releases/latest",
            f"download {self.installer_url}", f"download {self.checksum_url}",
        ])
        self.assertEqual(list(self.root.glob("stage.*")), [])

    def test_pinned_arm64_and_existing_installation(self):
        self.release("3.31.6", "aarch64")
        result = self.run_installer("3.31.6", "aarch64")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("api repos/Kitware/CMake/releases/tags/v3.31.6", self.log.read_text())
        before = self.log.read_text()
        result = self.run_installer("3.31.6", "aarch64", no_network="1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.log.read_text(), before)

    def test_rejects_nonrelease_tag_and_untrusted_asset(self):
        self.release(tag="v4.6.0-rc1")
        result = self.run_installer("latest")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.root / "ran").exists())
        self.release(bad_url=True)
        result = self.run_installer("latest")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.root / "ran").exists())
        self.assertEqual(list(self.root.glob("stage.*")), [])

    def test_rejects_bad_checksum_before_execution(self):
        self.release()
        (self.root / "checksums.txt").write_text(
            "0" * 64 + "  cmake-4.5.2-linux-x86_64.sh\n", encoding="utf-8",
        )
        result = self.run_installer("latest")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.root / "ran").exists())
        self.assertFalse((self.prefix / "cmake-4.5.2").exists())
        self.assertEqual(list(self.root.glob("stage.*")), [])


if __name__ == "__main__":
    unittest.main()
