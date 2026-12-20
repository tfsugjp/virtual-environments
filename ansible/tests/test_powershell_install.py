"""Exercise the Ubuntu PowerShell tarball installer without modifying the host."""

import io
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tarfile
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
INSTALLER = ROOT / "images/ubuntu/scripts/build/install-powershell.sh"


@unittest.skipUnless(shutil.which("bash") and shutil.which("tar"), "Bash and tar are required")
class PowerShellInstall(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="pwsh install ")
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.install = self.root / "opt" / "powershell" / "7"
        self.executable = self.install / "pwsh"
        self.link = self.root / "bin" / "pwsh"
        self.link.parent.mkdir()
        self.stubs = self.root / "stubs"
        self.stubs.mkdir()
        self.log = self.root / "calls"
        self.archive = self.root / "powershell.tar.gz"
        with tarfile.open(self.archive, "w:gz") as archive:
            data = b"#!/bin/sh\nexit 0\n"
            entry = tarfile.TarInfo("pwsh")
            entry.size = len(data)
            entry.mode = 0o644
            archive.addfile(entry, io.BytesIO(data))

        # Rewrite only the fixed installation paths so all real file operations
        # remain in the temporary directory.
        script = INSTALLER.read_text(encoding="utf-8")
        for original, replacement in (
            ("pwsh_install_dir=/opt/microsoft/powershell/7", f"pwsh_install_dir={shlex.quote(str(self.install))}"),
            ("pwsh_link=/usr/bin/pwsh", f"pwsh_link={shlex.quote(str(self.link))}"),
        ):
            self.assertEqual(script.count(original), 1)
            script = script.replace(original, replacement)
        self.script = self.root / "install-powershell.sh"
        self.script.write_text(script, encoding="utf-8")
        (self.stubs / "install.sh").write_text(
            'get_toolset_value() { echo 7.6; }\n'
            'resolve_github_release_asset_url() { echo download >> "$CALL_LOG"; echo fixture; }\n'
            'download_with_retry() { printf "%s\\n" "$ARCHIVE"; }\n',
            encoding="utf-8",
        )
        (self.stubs / "os.sh").write_text(
            'is_x64() { [[ "$ARCH" == x64 ]]; }\n'
            'is_arm64() { [[ "$ARCH" == arm64 ]]; }\n'
            'is_ubuntu26() { [[ "$RELEASE" == 26 ]]; }\n',
            encoding="utf-8",
        )
        self.stub("dpkg-query", """
echo "query $*" >> "$CALL_LOG"
if [[ "$QUERY_ERROR" == 1 ]]; then exit 2; fi
if [[ -n "$PACKAGE_OWNED" && "$2" == "$PACKAGE_OWNED" ]]; then exit 0; fi
exit 1
""")
        self.stub("sudo", """
echo "sudo $*" >> "$CALL_LOG"
if [[ "$1" == ln ]]; then
    [[ "$2" == -sT && "$3" == -- ]] || exit 2
    [[ ! -e "$5" && ! -L "$5" ]] || exit 1
    /bin/ln -s "$4" "$5"
else
    "$@"
fi
""")
        self.stub("apt-get", 'echo "apt-get $*" >> "$CALL_LOG"')

    def stub(self, name, body):
        path = self.stubs / name
        path.write_text("#!/bin/bash\n" + body + "\n", encoding="utf-8")
        path.chmod(0o755)

    def run_installer(self, **settings):
        environment = os.environ.copy()
        environment.update({
            "HELPER_SCRIPTS": str(self.stubs),
            "PATH": str(self.stubs) + os.pathsep + environment["PATH"],
            "CALL_LOG": str(self.log),
            "ARCHIVE": str(self.archive),
            "ARCH": "x64",
            "RELEASE": "26",
            "PACKAGE_OWNED": "",
            "QUERY_ERROR": "",
        })
        environment.update(settings)
        return subprocess.run(
            ["bash", str(self.script)], env=environment, text=True,
            capture_output=True, timeout=15, check=False,
        )

    def calls(self):
        return self.log.read_text(encoding="utf-8") if self.log.exists() else ""

    def assert_success(self, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_missing_link_is_created_and_rerun_keeps_it(self):
        self.assert_success(self.run_installer())
        self.assertEqual(self.link.readlink(), self.executable)
        self.assertTrue(os.access(self.executable, os.X_OK))
        self.log.unlink()
        self.assert_success(self.run_installer())
        self.assertEqual(self.link.readlink(), self.executable)
        self.assertNotIn("sudo ln", self.calls())

    def test_existing_relative_link_is_preserved(self):
        self.install.mkdir(parents=True)
        self.executable.write_text("existing", encoding="utf-8")
        target = os.path.relpath(self.executable, self.link.parent)
        self.link.symlink_to(target)
        self.assert_success(self.run_installer(ARCH="arm64", RELEASE="24"))
        self.assertEqual(os.readlink(self.link), target)
        self.assertNotIn("sudo ln", self.calls())

    def test_correct_dangling_absolute_link_is_preserved(self):
        self.link.symlink_to(self.executable)
        self.assert_success(self.run_installer())
        self.assertEqual(self.link.readlink(), self.executable)
        self.assertNotIn("sudo ln", self.calls())

    def test_conflicting_paths_fail_before_download_or_install(self):
        for kind in ("file", "link", "dangling link", "directory"):
            with self.subTest(kind=kind):
                if kind == "file":
                    self.link.write_text("keep", encoding="utf-8")
                elif kind == "directory":
                    self.link.mkdir()
                else:
                    target = self.root / ("missing" if kind == "dangling link" else "other")
                    if kind == "link":
                        target.write_text("keep", encoding="utf-8")
                    self.link.symlink_to(target)
                result = self.run_installer()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Refusing to replace", result.stderr)
                self.assertNotIn("download", self.calls())
                self.assertNotIn("sudo", self.calls())
                if kind == "file":
                    self.assertEqual(self.link.read_text(encoding="utf-8"), "keep")
                if kind == "directory":
                    self.link.rmdir()
                else:
                    self.link.unlink()
                if self.log.exists():
                    self.log.unlink()

    def test_package_owned_paths_and_query_errors_fail_before_download(self):
        for owned in (str(self.link), str(self.install), str(self.install) + "/*"):
            with self.subTest(owned=owned):
                result = self.run_installer(PACKAGE_OWNED=owned)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("package-owned", result.stderr)
                self.assertNotIn("download", self.calls())
                self.assertNotIn("sudo", self.calls())
                self.log.unlink()
        result = self.run_installer(QUERY_ERROR="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Failed to check", result.stderr)
        self.assertNotIn("download", self.calls())

    def test_x64_ubuntu24_uses_apt(self):
        self.assert_success(self.run_installer(RELEASE="24"))
        self.assertIn("apt-get install powershell=7.6*", self.calls())
        self.assertNotIn("sudo", self.calls())
        self.assertNotIn("query", self.calls())


if __name__ == "__main__":
    unittest.main()
