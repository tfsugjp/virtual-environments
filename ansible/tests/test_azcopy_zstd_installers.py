"""Check private staging and destination boundaries for AzCopy and zstd."""

import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import textwrap
import unittest


BUILD = Path(__file__).resolve().parents[2] / "images/ubuntu/scripts/build"


@unittest.skipUnless(shutil.which("bash"), "Bash is required")
class AzCopyZstdInstallers(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.opt = self.root / "opt"
        self.opt.mkdir()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.stubs = self.root / "stubs"
        self.stubs.mkdir()
        self.log = self.root / "calls"
        (self.stubs / "check-opt-permissions.sh").write_text(
            'validate_opt_directory() { :; }\n', encoding="utf-8"
        )
        (self.stubs / "os.sh").write_text(
            'is_x64() { return 0; }\nis_arm64() { return 1; }\n', encoding="utf-8"
        )
        (self.stubs / "build-toolcache.sh").write_text(textwrap.dedent("""
            prepare_build_toolcache() {
                export PROVISIONING_PREFIX="$TEST_OPT/runner-provisioning"
                export PROVISIONING_BIN="$TEST_BIN"
                if [[ -L "$PROVISIONING_BIN/zstd" ]]; then
                    echo "Refusing conflicting provisioning destination" >&2
                    return 1
                fi
            }
        """), encoding="utf-8")
        (self.stubs / "install.sh").write_text(textwrap.dedent("""
            get_github_api_json() { echo '{"tag_name":"v1.5.7"}'; }
            download_with_retry() {
                echo "download $2" >> "$CALL_LOG"
                return 1
            }
        """), encoding="utf-8")
        jq = self.stubs / "jq"
        jq.write_text('#!/bin/bash\ncat >/dev/null\nprintf "%s\\n" "$TEST_TAG"\n', encoding="utf-8")
        jq.chmod(0o755)

    def run_installer(self, name, tag="v1.5.7"):
        script = (BUILD / f"install-{name}.sh").read_text(encoding="utf-8")
        # Replace system destinations in a disposable copy.
        script = script.replace('"$EUID" -ne 0', f'"$EUID" -ne {os.geteuid()}')
        script = script.replace("/usr/local/bin", shlex.quote(str(self.bin)))
        script = script.replace("/opt/", str(self.opt) + "/")
        script = script.replace("/opt ", str(self.opt) + " ")
        script = script.replace("export PATH=/usr/sbin:/usr/bin:/sbin:/bin",
                                'export PATH="$TEST_STUBS:/usr/sbin:/usr/bin:/sbin:/bin"')
        copy = self.root / f"install-{name}.sh"
        copy.write_text(script, encoding="utf-8")
        env = os.environ.copy()
        env.update(HELPER_SCRIPTS=str(self.stubs), TEST_STUBS=str(self.stubs),
                   TEST_OPT=str(self.opt), TEST_BIN=str(self.bin),
                   CALL_LOG=str(self.log), TEST_TAG=tag)
        return subprocess.run(["bash", "-e", str(copy)], env=env, text=True,
                              capture_output=True, timeout=15, check=False)

    def test_download_failure_cleans_private_stage(self):
        for name in ("azcopy", "zstd"):
            with self.subTest(name=name):
                result = self.run_installer(name)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(list(self.opt.glob(f".{name}.*")), [])
                calls = self.log.read_text(encoding="utf-8")
                self.assertIn(f"{self.opt}/.{name}.", calls)
                self.log.unlink()

    def test_conflicting_destinations_fail_before_download(self):
        outside = self.root / "outside"
        outside.write_text("keep", encoding="utf-8")
        for name in ("azcopy", "zstd"):
            with self.subTest(name=name):
                destination = self.bin / name
                destination.symlink_to(outside)
                result = self.run_installer(name)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Refusing conflicting", result.stderr)
                self.assertFalse(self.log.exists())
                self.assertEqual(outside.read_text(encoding="utf-8"), "keep")
                destination.unlink()

    def test_invalid_zstd_tag_fails_before_download(self):
        result = self.run_installer("zstd", tag="v1.5.7/../../other")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Invalid zstd release tag", result.stderr)
        self.assertFalse(self.log.exists())
        self.assertEqual(list(self.opt.glob(".zstd.*")), [])

    def test_extracted_sources_are_checked_before_use(self):
        for name, use in (("azcopy", 'publish_provisioning_binary "$installer_stage/payload/azcopy"'),
                          ("zstd", 'make -C "$source_dir')):
            with self.subTest(name=name):
                script = (BUILD / f"install-{name}.sh").read_text(encoding="utf-8")
                self.assertLess(script.index("check-build-toolcache.py"), script.index(use))
                self.assertIn("""trap 'rm -rf -- "$installer_stage"' EXIT""", script)
                self.assertNotIn("/tmp/", script)


if __name__ == "__main__":
    unittest.main()
