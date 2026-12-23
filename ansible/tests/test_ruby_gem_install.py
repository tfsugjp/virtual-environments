"""Exercise Ruby gem staging and publication without installing gems."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest


BUILD = Path(__file__).resolve().parents[2] / "images/ubuntu/scripts/build"
SCRIPT = BUILD / "install-ruby.sh"
HELPER = BUILD.parent / "helpers/build-toolcache.sh"


STUBS = r'''
set -eu
source "$1"
gem() {
    printf '%s\n' "$*" >> "$FIXTURE/calls"
    local bindir= name
    if [[ "$3" == --bindir ]]; then
        bindir=$4
        name=$5
    else
        name=$3
    fi
    [[ "$name" != "${FAIL_GEM:-}" ]] || return 1
    if [[ -n "$bindir" ]]; then
        printf '#!/bin/sh\n' > "$bindir/multi_json"
        chmod 0755 "$bindir/multi_json"
        if [[ "$name" == fastlane ]]; then
            case "${WRAPPER:-regular}" in
                regular)
                    printf '#!/bin/sh\n# fastlane\n' > "$bindir/fastlane"
                    chmod 0755 "$bindir/fastlane" ;;
                symlink) ln -s "$FIXTURE/unrelated" "$bindir/fastlane" ;;
                missing) ;;
                nonexecutable) printf 'not executable\n' > "$bindir/fastlane" ;;
            esac
        fi
    fi
}
publish_provisioning_binary() {
    printf '%s\n' "$2" >> "$FIXTURE/published"
    [[ "${FAIL_PUBLISH:-}" != true ]] || return 1
    cp -- "$1" "$FIXTURE/bin/$2"
}
install_toolset_ruby_gems "$2" "$3" "$FIXTURE/stage"
'''


class RubyGemInstallTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "fixture with spaces"
        self.root.mkdir()
        (self.root / "stage").mkdir()
        (self.root / "bin").mkdir()
        (self.root / "unrelated").write_text("untouched", encoding="utf-8")

    def run_gems(self, names, live, **settings):
        return subprocess.run(
            ["bash", "-c", STUBS, "--", str(SCRIPT), names, live],
            env={**os.environ, "FIXTURE": str(self.root), **settings},
            text=True, capture_output=True, check=False,
        )

    def test_live_publishes_only_fastlane_after_all_installs(self):
        result = self.run_gems("fastlane\nother-gem", "true")
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = (self.root / "calls").read_text(encoding="utf-8").splitlines()
        self.assertEqual(calls, [
            f"install --no-document --bindir {self.root}/stage/gem-bin fastlane",
            f"install --no-document --bindir {self.root}/stage/gem-bin other-gem",
        ])
        self.assertEqual((self.root / "published").read_text(encoding="utf-8"), "fastlane\n")
        self.assertEqual([path.name for path in (self.root / "bin").iterdir()], ["fastlane"])
        self.assertTrue((self.root / "stage/gem-bin/multi_json").exists())
        self.assertEqual((self.root / "unrelated").read_text(encoding="utf-8"), "untouched")

    def test_image_keeps_original_gem_install(self):
        result = self.run_gems("fastlane", "false")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / "calls").read_text(encoding="utf-8"),
                         "install --no-document fastlane\n")
        self.assertFalse((self.root / "stage/gem-bin").exists())
        self.assertFalse((self.root / "published").exists())

    def test_live_without_fastlane_does_not_publish_transitive_executables(self):
        result = self.run_gems("other-gem", "true")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.root / "published").exists())

    def test_install_failure_does_not_publish_even_after_fastlane(self):
        result = self.run_gems("fastlane\nother-gem", "true", FAIL_GEM="other-gem")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.root / "published").exists())
        self.assertEqual(list((self.root / "bin").iterdir()), [])

    def test_missing_symlink_and_nonexecutable_wrappers_are_rejected(self):
        for wrapper in ("missing", "symlink", "nonexecutable"):
            with self.subTest(wrapper=wrapper):
                result = self.run_gems("fastlane", "true", WRAPPER=wrapper)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse((self.root / "published").exists())
                stage = self.root / "stage/gem-bin"
                for child in stage.iterdir():
                    child.unlink()
                stage.rmdir()
                self.assertEqual((self.root / "unrelated").read_text(encoding="utf-8"), "untouched")

    def test_invalid_name_fails_before_any_install(self):
        result = self.run_gems("fastlane\n--malicious", "true")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.root / "calls").exists())
        self.assertFalse((self.root / "published").exists())

    def test_publisher_failure_is_propagated(self):
        result = self.run_gems("fastlane", "true", FAIL_PUBLISH="true")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(list((self.root / "bin").iterdir()), [])

    def test_publisher_checks_protected_file_before_installing(self):
        helper = HELPER.read_text(encoding="utf-8")
        block = helper.split("publish_provisioning_file() (", 1)[1].split(
            "publish_provisioning_binary()", 1)[0]
        self.assertLess(block.index('--protected-file "$source"'), block.index('/usr/bin/install -o root'))


if __name__ == "__main__":
    unittest.main()
