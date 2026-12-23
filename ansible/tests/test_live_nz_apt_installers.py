"""Verify live package requests without invoking APT or changing the host."""

import os
from pathlib import Path
import re
import shutil
import subprocess
import unittest


BUILD = Path(__file__).resolve().parents[2] / "images/ubuntu/scripts/build"


@unittest.skipUnless(os.name == "posix" and shutil.which("bash"), "POSIX Bash is unavailable")
class LiveAptInstallers(unittest.TestCase):
    def test_live_and_image_package_requests(self):
        cases = (
            ("python", "install_python_packages",
             ["python3", "python3-dev", "python3-pip", "python3-venv"],
             ["-o", "APT::Install-Recommends=false", "--"],
             ["install", "--no-install-recommends"]),
            ("ruby", "install_ruby_packages", ["ruby-full", "libz-dev", "openssl", "libssl-dev"],
             ["--"], ["install"]),
            ("zstd", "install_zstd_packages", ["liblz4-dev"], ["--"], ["-y", "install"]),
        )
        for name, function, packages, live_options, image_options in cases:
            with self.subTest(installer=name):
                script = (BUILD / f"install-{name}.sh").read_text(encoding="utf-8")
                match = re.search(rf"(?ms)^{function}\(\) \{{\n.*?^\}}\n", script)
                self.assertIsNotNone(match)
                shell = match.group() + r'''
apt-get() { printf 'image\n'; printf '%s\n' "$@"; }
install_live_apt_packages() { printf 'live\n'; printf '%s\n' "$@"; }
live_host=$1
shift
''' + function + ' "$@"'
                for mode, label, options in (("true", "live", live_options),
                                             ("false", "image", image_options)):
                    result = subprocess.run(
                        ["bash", "-c", shell, "bash", mode, *packages],
                        text=True, capture_output=True, check=False, timeout=15,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout.splitlines(), [label, *options, *packages])

    def test_invalid_arguments_are_rejected_before_installation(self):
        for name in ("python", "ruby", "zstd", "rlang", "sqlpackage", "rust"):
            with self.subTest(installer=name):
                result = subprocess.run(
                    ["bash", str(BUILD / f"install-{name}.sh"), "--invalid"],
                    text=True, capture_output=True, check=False, timeout=15,
                )
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn("Usage:", result.stderr)

    def test_live_python_preserves_system_pip_configuration(self):
        script = (BUILD / "install-python.sh").read_text(encoding="utf-8")
        self.assertIn('if [[ "$live_host" != true ]] && ! is_ubuntu22; then', script)

    def test_live_installers_do_not_prepend_user_writable_paths(self):
        for name, path in (("python", "$HOME/.local/bin"), ("rust", "$HOME/.cargo/bin")):
            with self.subTest(installer=name):
                script = (BUILD / f"install-{name}.sh").read_text(encoding="utf-8")
                guarded = (
                    'if [[ "$live_host" != true ]]; then\n'
                    f"    prepend_etc_environment_path '{path}'\n"
                    'fi'
                )
                self.assertIn(guarded, script)

    def test_scoped_repositories_use_live_apt_helpers(self):
        for name, package in (("rlang", "r-base"), ("sqlpackage", "libssl1.1")):
            with self.subTest(installer=name):
                script = (BUILD / f"install-{name}.sh").read_text(encoding="utf-8")
                self.assertIn('update_live_apt_cache "${apt_sources[@]}"', script)
                self.assertIn('install_live_apt_packages "${apt_sources[@]}"', script)
                self.assertIn(f"-- {package}", script)


if __name__ == "__main__":
    unittest.main()
