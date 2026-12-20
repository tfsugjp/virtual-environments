"""Exercise PowerShell installation boundaries without changing the host."""

import io
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import textwrap
import unittest


INSTALLER = Path(__file__).resolve().parents[2] / "images/ubuntu/scripts/build/install-powershell.sh"


@unittest.skipUnless(shutil.which("bash") and shutil.which("tar"), "Bash and tar are required")
class PowerShellInstall(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="pwsh install ")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.opt = self.root / "opt"
        self.opt.mkdir(mode=0o755)
        self.install = self.opt / "microsoft/powershell/7"
        self.executable = self.install / "pwsh"
        self.link = self.root / "bin/pwsh"
        self.link.parent.mkdir()
        self.stubs = self.root / "stubs"
        self.stubs.mkdir()
        self.log = self.root / "calls"
        self.archive = self.root / "powershell.tar.gz"
        self.make_archive()

        script = INSTALLER.read_text(encoding="utf-8")
        for original, replacement in (
            ("pwsh_opt_root=/opt", f"pwsh_opt_root={shlex.quote(str(self.opt))}"),
            ("pwsh_install_dir=/opt/microsoft/powershell/7", f"pwsh_install_dir={shlex.quote(str(self.install))}"),
            ("pwsh_link=/usr/bin/pwsh", f"pwsh_link={shlex.quote(str(self.link))}"),
            ('"$EUID" -ne 0', f'"$EUID" -ne {os.geteuid()}'),
            ("export PATH=/usr/sbin:/usr/bin:/sbin:/bin", 'export PATH="$STUBS:/usr/sbin:/usr/bin:/sbin:/bin"'),
            ('"$attributes" != "0 1"', '"$attributes" != "$TEST_UID 1"'),
            ("/usr/bin/python3 -I", f"{shlex.quote(sys.executable)} -I"),
        ):
            self.assertGreater(script.count(original), 0)
            script = script.replace(original, replacement)
        # The paths above are rewritten only in the test copy.
        self.script = self.root / "install-powershell.sh"
        self.script.write_text(script, encoding="utf-8")
        self.write("install.sh", """
            get_toolset_value() { echo 7.6; }
            resolve_github_release_asset_url() { echo download >> "$CALL_LOG"; echo fixture; }
            download_with_retry() { cp "$ARCHIVE" "$2"; printf '%s\\n' "$2"; }
        """)
        self.write("os.sh", """
            is_x64() { [[ "$ARCH" == x64 ]]; }
            is_arm64() { [[ "$ARCH" == arm64 ]]; }
            is_ubuntu26() { [[ "$RELEASE" == 26 ]]; }
        """)
        self.write("check-opt-permissions.sh", """
            validate_opt_directory() {
                if [[ "$1" == "$TEST_ROOT/"* ]]; then
                    "$TEST_PYTHON" "$STUBS/check-dir.py" "$1"
                fi
            }
        """)
        self.python("check-dir.py", """
            import os, stat, sys
            path = sys.argv[1]
            info = os.lstat(path)
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
                sys.exit("unsafe directory")
        """)
        self.python("check-build-toolcache.py", """
            import os, stat, sys
            path = sys.argv[1]
            with open(os.environ["CALL_LOG"], "a") as log:
                log.write("check " + path + "\\n")
            if os.environ.get("FAIL_CHECK") and path.endswith(os.environ["FAIL_CHECK"]):
                sys.exit("unsafe tree")
            for directory, dirs, files in os.walk(path, followlinks=False):
                for item in [directory] + [os.path.join(directory, n) for n in dirs + files]:
                    info = os.lstat(item)
                    if (info.st_uid != os.getuid() or info.st_mode & 0o022
                            or stat.S_ISLNK(info.st_mode)
                            or (stat.S_ISREG(info.st_mode) and info.st_nlink != 1)):
                        sys.exit("unsafe tree: " + item)
        """)
        self.python("stat", """
            import os, sys
            fmt, _, path = sys.argv[2:]
            info = os.lstat(path)
            print({"%u %h": f"{info.st_uid} {info.st_nlink}", "%d": str(info.st_dev)}[fmt])
        """)
        self.python("realpath", """
            import os, sys
            relative = sys.argv[2].split("=", 1)[1]
            print(os.path.relpath(sys.argv[3], relative))
        """)
        self.python("mv", """
            import os, sys
            source, target = sys.argv[-2:]
            if os.environ.get("FAIL_PUBLISH") and source.endswith("/payload"):
                sys.exit(1)
            if "-n" not in sys.argv or not os.path.lexists(target):
                os.replace(source, target)
        """)
        self.python("install", """
            import os, sys
            os.makedirs(sys.argv[-1], mode=0o755, exist_ok=True)
        """)
        self.python("ln", """
            import os, sys
            os.symlink(sys.argv[-2], sys.argv[-1])
        """)
        self.python("dpkg-query", """
            import os, sys
            if os.environ.get("QUERY_ERROR"):
                sys.exit(2)
            sys.exit(0 if os.environ.get("PACKAGE_OWNED") == sys.argv[-1] else 1)
        """)
        self.write("apt-get", 'echo "apt-get $*" >> "$CALL_LOG"')
        (self.stubs / "apt-get").chmod(0o755)

    def write(self, name, body):
        (self.stubs / name).write_text(textwrap.dedent(body), encoding="utf-8")

    def python(self, name, body):
        path = self.stubs / name
        path.write_text(f"#!{sys.executable}\n" + textwrap.dedent(body), encoding="utf-8")
        path.chmod(0o755)

    def make_archive(self, link_target=None):
        with tarfile.open(self.archive, "w:gz") as archive:
            entry = tarfile.TarInfo("pwsh")
            if link_target:
                entry.type = tarfile.SYMTYPE
                entry.linkname = str(link_target)
                archive.addfile(entry)
            else:
                content = b"#!/bin/sh\nexit 0\n"
                entry.size = len(content)
                entry.mode = 0o644
                archive.addfile(entry, io.BytesIO(content))

    def run_installer(self, **settings):
        env = os.environ.copy()
        env.update({
            "HELPER_SCRIPTS": str(self.stubs), "STUBS": str(self.stubs),
            "TEST_ROOT": str(self.root), "TEST_PYTHON": sys.executable, "TEST_UID": str(os.getuid()),
            "CALL_LOG": str(self.log), "ARCHIVE": str(self.archive), "ARCH": "x64", "RELEASE": "26",
            "PATH": str(self.stubs) + os.pathsep + env["PATH"],
        })
        env.update(settings)
        return subprocess.run(["bash", "-e", str(self.script)], env=env, text=True,
                              capture_output=True, timeout=15, check=False)

    def calls(self):
        return self.log.read_text(encoding="utf-8") if self.log.exists() else ""

    def create_install_directory(self):
        self.install.mkdir(parents=True)
        for directory in (self.install.parent.parent, self.install.parent, self.install):
            directory.chmod(0o755)

    def assert_success(self, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(list(self.opt.glob(".powershell.*")), [])

    def test_install_and_rerun_preserve_canonical_link(self):
        self.assert_success(self.run_installer())
        self.assertEqual(self.link.readlink(), self.executable)
        self.assertTrue(os.access(self.executable, os.X_OK))
        self.assert_success(self.run_installer())
        self.assertEqual(self.link.readlink(), self.executable)

    def test_canonical_relative_link_is_preserved(self):
        self.create_install_directory()
        target = os.path.relpath(self.executable, self.link.parent)
        self.link.symlink_to(target)
        self.assert_success(self.run_installer(ARCH="arm64", RELEASE="24"))
        self.assertEqual(os.readlink(self.link), target)

    def test_conflicting_links_and_files_fail_before_download(self):
        self.link.symlink_to(self.root / "other")
        result = self.run_installer()
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("download", self.calls())
        self.link.unlink()
        self.link.write_text("keep", encoding="utf-8")
        self.assertNotEqual(self.run_installer().returncode, 0)
        self.assertEqual(self.link.read_text(encoding="utf-8"), "keep")

    def test_unsafe_ancestor_and_existing_tree_fail_before_download(self):
        self.create_install_directory()
        self.executable.write_text("keep", encoding="utf-8")
        self.opt.chmod(0o777)
        self.assertNotEqual(self.run_installer().returncode, 0)
        self.opt.chmod(0o755)
        self.executable.chmod(0o666)
        self.assertNotEqual(self.run_installer().returncode, 0)
        self.assertNotIn("download", self.calls())
        self.assertEqual(self.executable.read_text(encoding="utf-8"), "keep")

    def test_archive_link_is_rejected_before_publish(self):
        outside = self.root / "outside"
        outside.write_text("keep", encoding="utf-8")
        self.make_archive(outside)
        self.assertNotEqual(self.run_installer().returncode, 0)
        self.assertFalse(self.install.exists())
        self.assertEqual(outside.read_text(encoding="utf-8"), "keep")
        self.assertEqual(list(self.opt.glob(".powershell.*")), [])

    def test_publish_failure_restores_previous_installation(self):
        self.create_install_directory()
        self.executable.write_text("previous", encoding="utf-8")
        self.assertNotEqual(self.run_installer(FAIL_PUBLISH="1").returncode, 0)
        self.assertEqual(self.executable.read_text(encoding="utf-8"), "previous")
        self.assertEqual(list(self.opt.glob(".powershell.*")), [])

    def test_package_owned_or_query_failure_prevents_download(self):
        for settings in ({"PACKAGE_OWNED": str(self.link)}, {"QUERY_ERROR": "1"}):
            with self.subTest(settings=settings):
                self.assertNotEqual(self.run_installer(**settings).returncode, 0)
                self.assertNotIn("download", self.calls())

    def test_x64_ubuntu24_uses_apt(self):
        self.assert_success(self.run_installer(RELEASE="24"))
        self.assertIn("apt-get install powershell=7.6*", self.calls())


if __name__ == "__main__":
    unittest.main()
