"""Regression tests for live-host installer protections."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / "images/ubuntu/scripts/build"
HELPERS = ROOT / "images/ubuntu/scripts/helpers"


class LiveInstallerTests(unittest.TestCase):
    def test_installers_use_explicit_live_mode(self):
        for name in (
            "swift",
            "microsoft-edge",
            "google-chrome",
            "java-tools",
            "azure-cli",
            "kubernetes-tools",
        ):
            with self.subTest(name=name):
                script = (BUILD / f"install-{name}.sh").read_text(encoding="utf-8")
                self.assertIn("--live-host", script)
        for name in ("swift", "microsoft-edge", "google-chrome"):
            with self.subTest(temporary_apt_source=name):
                script = (BUILD / f"install-{name}.sh").read_text(encoding="utf-8")
                self.assertIn("prepare_live_apt_sources", script)
                self.assertIn("live-apt-sources.sh", script)
        for name in ("java-tools", "azure-cli", "kubernetes-tools"):
            with self.subTest(protected_prefix=name):
                script = (BUILD / f"install-{name}.sh").read_text(encoding="utf-8")
                self.assertIn('prepare_build_toolcache "$HELPER_SCRIPTS"', script)
                self.assertIn("$PROVISIONING_", script)

    def test_temporary_sources_do_not_replace_host_sources(self):
        helper = (HELPERS / "live-apt-sources.sh").read_text(encoding="utf-8")
        self.assertIn("Dir::Etc::sourceparts=", helper)
        self.assertIn("signed-by=%s", helper)
        self.assertIn('export GNUPGHOME="$live_apt_dir/gnupg"', helper)
        self.assertIn("trap cleanup_live_apt_sources EXIT", helper)
        self.assertNotIn("> /etc/apt/", helper)
        self.assertNotIn("> /usr/share/keyrings/", helper)

    def test_live_package_installs_use_protected_installer(self):
        for name in ("google-chrome", "azure-cli"):
            with self.subTest(name=name):
                script = (BUILD / f"install-{name}.sh").read_text(encoding="utf-8")
                self.assertIn("install_live_apt_packages", script)
        for name in ("google-chrome", "microsoft-edge"):
            with self.subTest(signed_package=name):
                script = (BUILD / f"install-{name}.sh").read_text(encoding="utf-8")
                self.assertIn("update_live_apt_cache", script)
                self.assertIn("apt-get download", script)
                self.assertIn("apt-get -s --no-upgrade --no-remove satisfy", script)
                self.assertIn("apt-get -y --no-upgrade --no-remove satisfy", script)
                self.assertIn('publish_provisioning_tree "$HELPER_SCRIPTS"', script)
        for name in ("java-tools", "kubernetes-tools"):
            with self.subTest(vendor_archives=name):
                script = (BUILD / f"install-{name}.sh").read_text(encoding="utf-8")
                self.assertIn("use_checksum_comparison", script)
                self.assertNotIn("apt-get install", script)

    @unittest.skipUnless(os.name == "posix" and shutil.which("bash"), "requires Bash on Linux")
    def test_binary_publication_refuses_existing_or_linked_destinations(self):
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            source = directory / "source"
            destination = directory / "destination"
            source.write_bytes(b"verified binary")
            command = (
                'source "$1/install.sh"; source "$1/live-apt-sources.sh"; '
                'validate_download_path() { [[ ! -L "$1" ]]; }; '
                'install_live_tool_binary "$2" "$3"'
            )

            def publish():
                return subprocess.run(
                    ["bash", "-c", command, "test", str(HELPERS), str(source), str(destination)],
                    capture_output=True,
                    text=True,
                    check=False,
                )

            self.assertEqual(publish().returncode, 0)
            self.assertEqual(destination.read_bytes(), b"verified binary")
            source.write_bytes(b"different binary")
            self.assertNotEqual(publish().returncode, 0)
            self.assertEqual(destination.read_bytes(), b"verified binary")
            destination.unlink()
            destination.symlink_to(source)
            self.assertNotEqual(publish().returncode, 0)
            self.assertTrue(destination.is_symlink())
            self.assertEqual(source.read_bytes(), b"different binary")


if __name__ == "__main__":
    unittest.main()
