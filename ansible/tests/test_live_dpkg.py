"""Exercise the live dpkg setup with isolated, offline fixtures."""
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "images/ubuntu/scripts/build/configure-dpkg.sh"
HELPER = ROOT / "images/ubuntu/scripts/helpers/install.sh"
PINNED_SHA256 = "58a154f6307289813da2276f900498ef536ae7c0522d2cf31a3c3c5cf62dfd9a"


@unittest.skipUnless(sys.platform.startswith("linux"), "Live dpkg uses Linux tools")
class LiveDpkg(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.helpers = self.root / "helpers"
        self.helpers.mkdir()
        (self.helpers / "os.sh").write_text(
            'is_ubuntu24() { [[ $UBUNTU24 == yes ]]; }\n'
            'is_x64() { [[ $ARCH == x64 ]]; }\n'
        )
        (self.helpers / "install.sh").write_text('source "$REAL_HELPER"\n' + r'''
validate_download_path() { [[ $1 == /opt && $2 == directory ]]; }
download_with_retry() {
    [[ $1 == https://archive.ubuntu.com/ubuntu/pool/main/i/icu/libicu70_70.1-2_amd64.deb ]] || return 1
    printf '%s' "$PAYLOAD" > "$2"
    printf '%s\n' "$2"
}
install_live_apt_packages() {
    [[ $1 == -- && $(stat -c %a "${2%/*}") == 755 ]] || return 1
    printf '%s\n' "$2" >> "$INSTALL_LOG"
}
''')
        source = SCRIPT.read_text()
        self.assertEqual(source.count(PINNED_SHA256), 1)
        # The fixture has a synthetic package and a matching synthetic digest.
        digest = hashlib.sha256(b"verified").hexdigest()
        self.script = self.root / "configure-dpkg.sh"
        self.script.write_text(source.replace(PINNED_SHA256, digest))

    def run_live(self, **overrides):
        shell = r'''
dpkg-query() {
    [[ $ICU_INSTALLED == yes ]] || return 1
    printf 'install ok installed'
}
mktemp() {
    [[ $* == '-d /opt/.libicu70.XXXXXXXX' ]] || return 1
    mkdir "$FIXTURE/stage" || return 1
    printf '%s\n' "$FIXTURE/stage"
}
shasum() {
    [[ $1 == --algorithm && $2 == 256 ]] || return 1
    sha256sum -- "$3"
}
source "$1" --live-host
'''
        env = dict(os.environ, HELPER_SCRIPTS=str(self.helpers), REAL_HELPER=str(HELPER),
                   FIXTURE=str(self.root), INSTALL_LOG=str(self.root / "installed"),
                   ICU_INSTALLED="no", UBUNTU24="yes", ARCH="x64", PAYLOAD="verified")
        env.update(overrides)
        return subprocess.run(["bash", "-e", "-c", shell, "--", str(self.script)],
                              env=env, capture_output=True, text=True, check=False)

    def test_verified_missing_package_is_installed_and_stage_removed(self):
        result = self.run_live()
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertTrue((self.root / "installed").exists())
        self.assertFalse((self.root / "stage").exists())

    def test_existing_package_and_other_releases_are_unchanged(self):
        for values in ({"ICU_INSTALLED": "yes"}, {"UBUNTU24": "no"}):
            with self.subTest(values=values):
                result = self.run_live(**values)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertFalse((self.root / "installed").exists())
                self.assertFalse((self.root / "stage").exists())

    def test_bad_checksum_and_unsupported_architecture_do_not_install(self):
        for values in ({"PAYLOAD": "corrupt"}, {"ARCH": "arm64"}):
            with self.subTest(values=values):
                result = self.run_live(**values)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse((self.root / "installed").exists())
                self.assertFalse((self.root / "stage").exists())
