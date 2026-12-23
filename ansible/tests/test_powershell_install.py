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
        self.payload = self.root / "powershell-payload.tar"
        self.make_archive()
        with tarfile.open(self.payload, "w") as archive:
            for name in ("opt/microsoft", "opt/microsoft/powershell", "opt/microsoft/powershell/7"):
                entry = tarfile.TarInfo(name)
                entry.type = tarfile.DIRTYPE
                entry.mode = 0o755
                archive.addfile(entry)
            entry = tarfile.TarInfo("opt/microsoft/powershell/7/pwsh")
            entry.mode = 0o755
            entry.size = 1
            archive.addfile(entry, io.BytesIO(b"x"))

        script = INSTALLER.read_text(encoding="utf-8")
        for original, replacement in (
            ("pwsh_opt_root=/opt", f"pwsh_opt_root={shlex.quote(str(self.opt))}"),
            ("pwsh_install_dir=/opt/microsoft/powershell/7", f"pwsh_install_dir={shlex.quote(str(self.install))}"),
            ("pwsh_link=/usr/bin/pwsh", f"pwsh_link={shlex.quote(str(self.link))}"),
            ("local bin=/opt/runner-provisioning/bin link=/opt/runner-provisioning/bin/pwsh",
             f"local bin={shlex.quote(str(self.root / 'provisioning/bin'))} "
             f"link={shlex.quote(str(self.root / 'provisioning/bin/pwsh'))}"),
            ('"$EUID" -ne 0', f'"$EUID" -ne {os.geteuid()}'),
            ("export PATH=/usr/sbin:/usr/bin:/sbin:/bin", 'export PATH="$STUBS:/usr/sbin:/usr/bin:/sbin:/bin"'),
            ('"$attributes" != "0 1"', '"$attributes" != "$TEST_UID 1"'),
            ("/usr/bin/python3 -I", f"{shlex.quote(sys.executable)} -I"),
            ("info.st_uid != 0 or info.st_gid != 0",
             "info.st_uid != os.getuid() or info.st_gid != os.getgid()"),
        ):
            self.assertGreater(script.count(original), 0)
            script = script.replace(original, replacement)
        # Exercise the Linux-only security checks within the temporary directory.
        # The production code always checks from / and uses the real mount table.
        start = script.index("remove_unowned_apt_pwsh_links()")
        end = script.index("\nvalidate_pwsh_deb()", start)
        cleanup = script[start:end]
        for original, replacement in (
            ("ROOT_UID = 0", f"ROOT_UID = {os.getuid()}"),
            ('os.open("/", flags)', f"os.open({str(self.root)!r}, flags)"),
            ('check_directory(fd, "/")\n    current = ""\n    for component in path.split("/")[1:]:',
             f"check_directory(fd, {str(self.root)!r})\n    current = {str(self.root)!r}"
             f"\n    for component in os.path.relpath(path, {str(self.root)!r}).split('/'):"),
            ('"/proc/self/mountinfo"', repr(str(self.root / "mountinfo"))),
            ("os.listxattr(fd)", '(["system.posix_acl_default"] if os.environ.get("TEST_DEFAULT_ACL") else [])'),
            ('"/usr/bin/dpkg-query"', repr(str(self.stubs / "dpkg-query"))),
            ('env={"LC_ALL": "C", "PATH": "/usr/sbin:/usr/bin:/sbin:/bin"}',
             'env={**os.environ, "LC_ALL": "C"}'),
            ("/lib64/libcrypto.so.10", str(self.root / "lib64/libcrypto.so.10")),
            ("/lib64/libssl.so.10", str(self.root / "lib64/libssl.so.10")),
        ):
            self.assertIn(original, cleanup)
            cleanup = cleanup.replace(original, replacement)
        script = script[:start] + cleanup + script[end:]
        # Other installer checks also read Linux mount and ACL metadata.
        script = script.replace('"/proc/self/mountinfo"', repr(str(self.root / "mountinfo")))
        script = script.replace("os.listxattr(fd)", "[]")
        (self.root / "mountinfo").write_text("1 0 0:1 / / rw - rootfs rootfs rw\n", encoding="utf-8")
        # The paths above are rewritten only in the test copy.
        self.script = self.root / "install-powershell.sh"
        self.script.write_text(script, encoding="utf-8")
        self.write("install.sh", """
            get_toolset_value() { echo 7.6; }
            resolve_github_release_asset_url() {
                echo download >> "$CALL_LOG"
                if [[ "$2" == *".deb"* ]]; then
                    echo https://github.com/PowerShell/PowerShell/releases/download/v7.6.0/powershell_7.6.0-1.deb_amd64.deb
                else
                    echo "https://github.com/PowerShell/PowerShell/releases/download/v7.6.0/powershell-7.6.0-linux-$ARCH.tar.gz"
                fi
            }
            get_github_api_json() {
                local digest
                digest=$(sha256sum "$ARCHIVE")
                digest=${digest%% *}
                [[ -z "$BAD_DIGEST" ]] || digest=invalid
                printf '{"assets":[{"browser_download_url":"https://github.com/PowerShell/PowerShell/releases/download/v7.6.0/powershell-7.6.0-linux-%s.tar.gz","digest":"sha256:%s"},{"browser_download_url":"https://github.com/PowerShell/PowerShell/releases/download/v7.6.0/powershell_7.6.0-1.deb_amd64.deb","digest":"sha256:%s"}]}' "$ARCH" "$digest" "$digest"
            }
            download_with_retry() { cp "$ARCHIVE" "$2"; printf '%s\\n' "$2"; }
        """)
        self.write("os.sh", """
            is_x64() { [[ "$ARCH" == x64 ]]; }
            is_arm64() { [[ "$ARCH" == arm64 ]]; }
            is_ubuntu24() { [[ "$RELEASE" == 24 ]]; }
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
            if path == "--provisioning-bin":
                sys.exit(0)
            if os.environ.get("FAIL_CHECK") and path.endswith(os.environ["FAIL_CHECK"]):
                sys.exit("unsafe tree")
            parent = os.path.dirname(path)
            root = os.environ["TEST_ROOT"]
            while parent.startswith(root + "/"):
                if os.path.lexists(parent):
                    info = os.lstat(parent)
                    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
                        sys.exit("unsafe ancestor: " + parent)
                parent = os.path.dirname(parent)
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
        self.python("rm", """
            import os, subprocess, sys
            arguments = [arg for arg in sys.argv[1:] if arg != "--one-file-system"]
            root = os.environ["TEST_ROOT"] + "/"
            if any(not arg.startswith("-") and not arg.startswith(root) for arg in arguments):
                sys.exit("Refusing to remove outside the test directory")
            sys.exit(subprocess.run(["/bin/rm", *arguments]).returncode)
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
            if "--search" in sys.argv and sys.argv[-1].endswith(("/libcrypto.so.1.0.0", "/libssl.so.1.0.0")):
                path = sys.argv[-1]
                if os.environ.get("LINK_QUERY_ERROR"):
                    print("dpkg database unavailable", file=sys.stderr)
                    sys.exit(1)
                if os.environ.get("OWNED_LINK") == os.path.basename(path):
                    print("powershell: " + path)
                    sys.exit(0)
                print("dpkg-query: no path found matching pattern " + path, file=sys.stderr)
                sys.exit(1)
            if "-W" in sys.argv:
                if os.path.isfile(os.environ["APT_STATE"]):
                    print("install ok installed\\t" + open(os.environ["APT_STATE"]).read(), end="")
                    sys.exit(0)
                if not os.environ.get("APT_VERSION"):
                    sys.exit(1)
                print(os.environ.get("APT_STATUS", "install ok installed") + "\\t" + os.environ["APT_VERSION"], end="")
                sys.exit(0)
            if os.environ.get("OWNED_POWERSHELL") and "--search" in sys.argv:
                print("powershell: " + sys.argv[-1])
                sys.exit(0)
            sys.exit(0 if os.environ.get("PACKAGE_OWNED") == sys.argv[-1] else 1)
        """)
        self.python("apt-links.py", """
            import os
            from pathlib import Path
            root = Path(os.environ["TEST_ROOT"])
            install = Path(os.environ["APT_INSTALL_DIR"])
            case = os.environ.get("APT_LINK_CASE")
            crypto = install / "libcrypto.so.1.0.0"
            ssl = install / "libssl.so.1.0.0"
            if not case:
                raise SystemExit(0)
            if case == "file":
                crypto.write_text("keep")
                crypto.chmod(0o666)
            elif case == "safe-file":
                crypto.write_text("keep")
            elif case == "other":
                crypto.symlink_to(root / "unexpected")
            else:
                crypto.symlink_to(root / "lib64/libcrypto.so.10")
            ssl.symlink_to(root / "lib64/libssl.so.10")
            if case == "hardlink":
                os.link(crypto, install / "extra-link", follow_symlinks=False)
            if case == "parent-write":
                install.parent.chmod(0o777)
            if case == "parent-link":
                parent = install.parent
                moved = parent.with_name("moved")
                parent.rename(moved)
                parent.symlink_to(moved, target_is_directory=True)
        """)
        self.python("dpkg", """
            import sys
            _, flag, left, operation, right = sys.argv
            assert flag == "--compare-versions"
            left = tuple(map(int, left.split(".")))
            right = tuple(map(int, right.split(".")))
            sys.exit(0 if {"gt": left > right, "lt": left < right}[operation] else 1)
        """)
        self.python("dpkg-deb", """
            import os, shutil, sys
            if sys.argv[1] == "--fsys-tarfile":
                with open(os.environ["PAYLOAD_TAR"], "rb") as source:
                    shutil.copyfileobj(source, sys.stdout.buffer)
            else:
                assert sys.argv[1] == "-f"
                print({"Package": "powershell", "Architecture": "amd64", "Version": "7.6.0-1.deb"}[sys.argv[3]])
        """)
        self.write("apt-get", """
            [[ "$DEBIAN_FRONTEND" == noninteractive ]] || exit 1
            echo "apt-get $*" >> "$CALL_LOG"
            if [[ "$*" == *"--no-remove"* ]]; then
                [[ "$NEEDRESTART_MODE" == l ]] || exit 1
                if [[ "$1" == -s ]]; then
                    printf '%s\\n' "${APT_SIMULATION:-Inst powershell (7.6.0-1.deb repository)}"
                    exit 0
                fi
                version=7.6.0-1.deb
                for argument in "$@"; do
                    if [[ "$argument" == powershell=*-*.deb ]]; then
                        version=${argument#powershell=}
                    fi
                done
                printf '%s' "$version" > "$APT_STATE"
            fi
            mkdir -p "$APT_INSTALL_DIR"
            printf '#!/bin/sh\\nprintf "PowerShell 7.6.0\\\\n"\\n' > "$APT_INSTALL_DIR/pwsh"
            chmod 0755 "$APT_INSTALL_DIR/pwsh"
            if [[ ! -L "$APT_LINK" ]]; then ln -sT -- "$APT_INSTALL_DIR/pwsh" "$APT_LINK"; fi
            "$TEST_PYTHON" "$STUBS/apt-links.py"
            [[ -z "$APT_FAIL_AFTER_LINKS" ]] || exit 1
        """)
        (self.stubs / "apt-get").chmod(0o755)

    def write(self, name, body):
        (self.stubs / name).write_text(textwrap.dedent(body), encoding="utf-8")

    def python(self, name, body):
        path = self.stubs / name
        path.write_text(f"#!{sys.executable}\n" + textwrap.dedent(body), encoding="utf-8")
        path.chmod(0o755)

    def make_archive(self, link_target=None, version="7.6.0"):
        with tarfile.open(self.archive, "w:gz") as archive:
            entry = tarfile.TarInfo("pwsh")
            if link_target:
                entry.type = tarfile.SYMTYPE
                entry.linkname = str(link_target)
                archive.addfile(entry)
            else:
                content = f"#!/bin/sh\nprintf 'PowerShell {version}\\n'\n".encode()
                entry.size = len(content)
                entry.mode = 0o644
                archive.addfile(entry, io.BytesIO(content))

    def run_installer(self, args=(), **settings):
        env = os.environ.copy()
        env.update({
            "HELPER_SCRIPTS": str(self.stubs), "STUBS": str(self.stubs),
            "TEST_ROOT": str(self.root), "TEST_PYTHON": sys.executable, "TEST_UID": str(os.getuid()),
            "CALL_LOG": str(self.log), "ARCHIVE": str(self.archive), "ARCH": "x64", "RELEASE": "26",
            "PAYLOAD_TAR": str(self.payload),
            "APT_INSTALL_DIR": str(self.install), "APT_LINK": str(self.link),
            "APT_STATE": str(self.root / "apt-state"),
            "PATH": str(self.stubs) + os.pathsep + env["PATH"],
        })
        env.update(settings)
        return subprocess.run(["bash", "-e", str(self.script), *args], env=env, text=True,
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
        self.assertEqual(self.calls().splitlines().count("download"), 1)

    def test_matching_tar_install_repairs_missing_link_without_download(self):
        self.assert_success(self.run_installer())
        self.link.unlink()
        self.assert_success(self.run_installer())
        self.assertEqual(self.link.readlink(), self.executable)
        self.assertEqual(self.calls().splitlines().count("download"), 1)

    def test_different_tar_version_is_replaced(self):
        self.assert_success(self.run_installer())
        self.executable.write_text("#!/bin/sh\nprintf 'PowerShell 7.5.0\\n'\n", encoding="utf-8")
        self.assert_success(self.run_installer())
        self.assertEqual(self.calls().splitlines().count("download"), 2)

    def test_unreadable_tar_version_stops_without_replacing(self):
        self.assert_success(self.run_installer())
        self.executable.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        self.assertNotEqual(self.run_installer().returncode, 0)
        self.assertEqual(self.calls().splitlines().count("download"), 1)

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

    def test_live_tar_rebuilds_unsafe_tree_without_running_old_content(self):
        self.create_install_directory()
        self.executable.write_text("#!/bin/sh\nprintf 'ran-old\\n' >> \"$CALL_LOG\"\nexit 0\n", encoding="utf-8")
        self.executable.chmod(0o777)
        self.install.chmod(0o777)
        self.install.parent.chmod(0o777)
        self.install.parent.parent.chmod(0o777)
        unrelated = self.install.parent.parent / "unrelated"
        unrelated.write_text("keep", encoding="utf-8")
        self.assert_success(self.run_installer(args=("--live-host",)))
        self.assertNotIn("ran-old", self.calls())
        self.assertEqual(unrelated.read_text(encoding="utf-8"), "keep")
        for directory in (self.install.parent.parent, self.install.parent, self.install):
            self.assertEqual(directory.stat().st_mode & 0o777, 0o755)
        self.assertEqual((self.root / "provisioning/bin/pwsh").readlink(), self.executable)

    def test_live_recovery_rejects_bad_digest_before_changing_permissions(self):
        self.create_install_directory()
        self.install.parent.chmod(0o777)
        self.executable.write_text("keep", encoding="utf-8")
        result = self.run_installer(args=("--live-host",), BAD_DIGEST="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.install.parent.stat().st_mode & 0o777, 0o777)
        self.assertEqual(self.executable.read_text(encoding="utf-8"), "keep")

    def test_live_ubuntu24_recovers_unsafe_tree_with_verified_package(self):
        self.create_install_directory()
        self.executable.write_text("#!/bin/sh\nprintf 'ran-old\\n' >> \"$CALL_LOG\"\nexit 0\n", encoding="utf-8")
        self.executable.chmod(0o777)
        self.install.parent.chmod(0o777)
        self.install.parent.parent.chmod(0o777)
        self.link.symlink_to(self.executable)
        self.assert_success(self.run_installer(args=("--live-host",), RELEASE="24",
                                               APT_VERSION="7.7.1-1.deb", OWNED_POWERSHELL="1"))
        self.assertNotIn("ran-old", self.calls())
        self.assertIn("--allow-downgrades", self.calls())
        self.assertEqual(self.install.parent.stat().st_mode & 0o777, 0o755)
        self.assertEqual((self.root / "provisioning/bin/pwsh").readlink(), self.executable)
        self.assertEqual(list(self.opt.glob(".powershell-recovery.*")), [])

    def test_live_ubuntu24_recovery_rejects_other_package_changes(self):
        self.create_install_directory()
        self.install.chmod(0o777)
        self.executable.write_text("keep", encoding="utf-8")
        result = self.run_installer(args=("--live-host",), RELEASE="24",
                                    APT_VERSION="7.7.1-1.deb", OWNED_POWERSHELL="1",
                                    APT_SIMULATION="Inst libicu (1.0 repository)")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("apt-get install", self.calls())
        self.assertEqual(self.executable.read_text(encoding="utf-8"), "keep")
        self.assertEqual(list(self.opt.glob(".powershell-recovery.*")), [])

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
        self.assertIn("apt-get install -y -- powershell=7.6*", self.calls())

    def test_ubuntu24_removes_only_postinst_links_after_install_and_reruns(self):
        result = self.run_installer(args=("--live-host",), RELEASE="24", APT_LINK_CASE="normal")
        self.assert_success(result)
        for name in ("libcrypto.so.1.0.0", "libssl.so.1.0.0"):
            self.assertFalse(os.path.lexists(self.install / name))
        self.assertIn("check " + str(self.install), self.calls())
        before = self.calls().count("apt-get install")
        self.assert_success(self.run_installer(args=("--live-host",), RELEASE="24", APT_LINK_CASE="normal"))
        self.assertEqual(self.calls().count("apt-get install"), before)

    def test_ubuntu24_verified_recovery_removes_postinst_links(self):
        self.create_install_directory()
        self.executable.write_text("unsafe", encoding="utf-8")
        self.executable.chmod(0o777)
        result = self.run_installer(args=("--live-host",), RELEASE="24", APT_LINK_CASE="normal",
                                    APT_VERSION="7.7.1-1.deb", OWNED_POWERSHELL="1")
        self.assert_success(result)
        self.assertIn("download", self.calls())
        for name in ("libcrypto.so.1.0.0", "libssl.so.1.0.0"):
            self.assertFalse(os.path.lexists(self.install / name))

    def test_ubuntu24_nonlive_install_cleans_postinst_links(self):
        self.assert_success(self.run_installer(RELEASE="24", APT_LINK_CASE="normal"))
        for name in ("libcrypto.so.1.0.0", "libssl.so.1.0.0"):
            self.assertFalse(os.path.lexists(self.install / name))

    def test_ubuntu24_failed_apt_does_not_clean_links(self):
        result = self.run_installer(args=("--live-host",), RELEASE="24", APT_LINK_CASE="normal",
                                    APT_FAIL_AFTER_LINKS="1")
        self.assertNotEqual(result.returncode, 0)
        for name in ("libcrypto.so.1.0.0", "libssl.so.1.0.0"):
            self.assertTrue((self.install / name).is_symlink())

    def test_ubuntu24_does_not_remove_owned_or_unexpected_entries(self):
        for case, settings in (("normal", {"OWNED_LINK": "libcrypto.so.1.0.0"}),
                               ("file", {}), ("other", {}), ("hardlink", {}), ("normal", {})):
            with self.subTest(case=case, settings=settings):
                if self.opt.exists():
                    shutil.rmtree(self.opt)
                self.opt.mkdir(mode=0o755)
                self.link.unlink(missing_ok=True)
                (self.root / "apt-state").unlink(missing_ok=True)
                target = self.root / "lib64/libcrypto.so.10"
                if case == "normal" and not settings:
                    target.parent.mkdir(exist_ok=True)
                    target.write_text("target", encoding="utf-8")
                result = self.run_installer(args=("--live-host",), RELEASE="24", APT_LINK_CASE=case, **settings)
                self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertTrue(os.path.lexists(self.install / "libcrypto.so.1.0.0"))
                if target.exists():
                    self.assertEqual(target.read_text(encoding="utf-8"), "target")

    def test_ubuntu24_keeps_protected_regular_file(self):
        self.assert_success(self.run_installer(args=("--live-host",), RELEASE="24", APT_LINK_CASE="safe-file"))
        self.assertEqual((self.install / "libcrypto.so.1.0.0").read_text(encoding="utf-8"), "keep")

    def test_ubuntu24_fails_closed_on_link_ownership_query_error(self):
        result = self.run_installer(args=("--live-host",), RELEASE="24", APT_LINK_CASE="normal",
                                    LINK_QUERY_ERROR="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Failed to determine package ownership", result.stderr)
        self.assertEqual(self.calls().count("check " + str(self.install)), 2)
        for name in ("libcrypto.so.1.0.0", "libssl.so.1.0.0"):
            self.assertTrue((self.install / name).is_symlink())

    def test_ubuntu24_rejects_unsafe_ancestors_before_link_removal(self):
        for case, settings in (("parent-write", {}), ("parent-link", {}),
                               ("normal", {"TEST_DEFAULT_ACL": "1"}), ("normal", {"TEST_MOUNT": "1"})):
            with self.subTest(case=case, settings=settings):
                if self.opt.exists():
                    shutil.rmtree(self.opt)
                self.opt.mkdir(mode=0o755)
                self.link.unlink(missing_ok=True)
                (self.root / "apt-state").unlink(missing_ok=True)
                mount = str(self.install / "nested").replace(" ", r"\040")
                (self.root / "mountinfo").write_text(
                    f"1 0 0:1 / / rw - rootfs rootfs rw\n2 1 0:1 / {mount} rw - rootfs rootfs rw\n"
                    if "TEST_MOUNT" in settings else "1 0 0:1 / / rw - rootfs rootfs rw\n",
                    encoding="utf-8")
                result = self.run_installer(args=("--live-host",), RELEASE="24", APT_LINK_CASE=case, **settings)
                self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertTrue((self.install / "libcrypto.so.1.0.0").is_symlink())

    def test_ubuntu24_allows_separate_ancestor_mount(self):
        mount = str(self.opt).replace(" ", r"\040")
        (self.root / "mountinfo").write_text(
            f"1 0 0:1 / / rw - rootfs rootfs rw\n2 1 0:2 / {mount} rw - rootfs rootfs rw\n",
            encoding="utf-8")
        self.assert_success(self.run_installer(args=("--live-host",), RELEASE="24", APT_LINK_CASE="normal"))

    def test_x64_ubuntu24_reuses_matching_package(self):
        self.create_install_directory()
        self.executable.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        self.executable.chmod(0o755)
        self.link.symlink_to(self.executable)
        self.assert_success(self.run_installer(RELEASE="24", APT_VERSION="7.6.1-1.deb"))
        self.assertNotIn("apt-get", self.calls())

    def test_x64_ubuntu24_rejects_unsafe_tree_and_conflicting_link(self):
        self.create_install_directory()
        self.executable.write_text("keep", encoding="utf-8")
        self.install.chmod(0o777)
        self.assertNotEqual(self.run_installer(RELEASE="24", APT_VERSION="7.6.1-1.deb").returncode, 0)
        self.install.chmod(0o755)
        self.link.symlink_to(self.root / "other")
        self.assertNotEqual(self.run_installer(RELEASE="24", APT_VERSION="7.6.1-1.deb").returncode, 0)
        self.assertNotIn("apt-get", self.calls())
        self.assertEqual(self.executable.read_text(encoding="utf-8"), "keep")

    def test_x64_ubuntu24_repairs_missing_link_or_reinstalls_missing_executable(self):
        self.create_install_directory()
        self.executable.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        self.executable.chmod(0o755)
        self.assert_success(self.run_installer(RELEASE="24", APT_VERSION="7.6.1-1.deb"))
        self.assertEqual(self.link.readlink(), self.executable)
        self.assertNotIn("apt-get", self.calls())
        self.executable.unlink()
        self.assert_success(self.run_installer(RELEASE="24", APT_VERSION="7.6.1-1.deb"))
        self.assertIn("apt-get install -y --reinstall -- powershell=7.6*", self.calls())

    def test_x64_ubuntu24_installs_when_version_or_status_differs(self):
        for settings in ({"APT_VERSION": "7.60.0-1"},
                         {"APT_VERSION": "7.6.1-1", "APT_STATUS": "deinstall ok config-files"}):
            with self.subTest(settings=settings):
                self.assert_success(self.run_installer(RELEASE="24", **settings))
        self.assertEqual(self.calls().count("apt-get install"), 2)

    def test_x64_ubuntu24_query_failure_stops_before_install(self):
        self.assertNotEqual(self.run_installer(RELEASE="24", QUERY_ERROR="1").returncode, 0)
        self.assertNotIn("apt-get", self.calls())

    def set_installed_tar_version(self, version):
        self.create_install_directory()
        self.executable.write_text(f"#!/bin/sh\nprintf 'PowerShell {version}\\n'\n", encoding="utf-8")
        self.executable.chmod(0o755)
        self.link.symlink_to(self.executable)

    def test_live_tar_keeps_matching_and_refuses_newer_numeric_versions(self):
        self.set_installed_tar_version("7.6.12")
        self.assert_success(self.run_installer(args=("--live-host",)))
        for version in ("7.10.0", "7.60.0", "8.0.0"):
            with self.subTest(version=version):
                self.executable.write_text(f"#!/bin/sh\nprintf 'PowerShell {version}\\n'\n", encoding="utf-8")
                result = self.run_installer(args=("--live-host",))
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("refusing to downgrade", result.stderr)
                self.assertNotIn("download", self.calls())
                self.assertIn(version, self.executable.read_text(encoding="utf-8"))

    def test_live_tar_upgrades_older_with_rollback_and_rejects_wrong_archive(self):
        self.set_installed_tar_version("7.5.9")
        result = self.run_installer(args=("--live-host",), FAIL_PUBLISH="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("7.5.9", self.executable.read_text(encoding="utf-8"))
        self.assertEqual(list(self.opt.glob(".powershell.*")), [])
        self.make_archive(version="7.7.0")
        result = self.run_installer(args=("--live-host",))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("7.5.9", self.executable.read_text(encoding="utf-8"))
        self.make_archive()
        self.assert_success(self.run_installer(args=("--live-host",)))
        self.assertIn("7.6.0", self.executable.read_text(encoding="utf-8"))

    def test_live_apt_refuses_newer_or_unrecognized_versions(self):
        for version in ("7.10.1-1.deb", "7.60.0-1.deb", "7.6.0-preview.1-1.deb"):
            with self.subTest(version=version):
                result = self.run_installer(args=("--live-host",), RELEASE="24", APT_VERSION=version)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("apt-get", self.calls())

    def test_live_apt_preserves_held_or_incomplete_packages(self):
        for status in ("hold ok installed", "install reinstreq half-installed"):
            with self.subTest(status=status):
                result = self.run_installer(args=("--live-host",), RELEASE="24",
                                            APT_VERSION="7.5.9-1.deb", APT_STATUS=status)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("apt-get", self.calls())

    def test_live_apt_only_changes_powershell(self):
        for action in ("Inst libicu (1.0 repository)", "Conf libicu (1.0 repository)",
                       "Remv libicu [1.0]", "Purg libicu [1.0]"):
            with self.subTest(action=action):
                self.log.unlink(missing_ok=True)
                result = self.run_installer(args=("--live-host",), RELEASE="24",
                                            APT_VERSION="7.5.9-1.deb", APT_SIMULATION=action)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Refusing PowerShell installation", result.stderr)
                self.assertIn("apt-get -s", self.calls())
                self.assertNotIn("apt-get install", self.calls())
                self.assertFalse((self.root / "apt-state").exists())

        self.log.unlink(missing_ok=True)
        self.assert_success(self.run_installer(args=("--live-host",), RELEASE="24",
                                               APT_VERSION="7.5.9-1.deb",
                                               APT_SIMULATION="Inst powershell [7.5.9-1.deb] (7.6.0-1.deb repository)\nConf powershell (7.6.0-1.deb repository)"))
        self.assertIn("apt-get -s", self.calls())
        self.assertIn("apt-get install -y --no-remove", self.calls())
        self.assertIn("powershell=7.6.*", self.calls())

    def test_live_apt_rejects_unexpected_simulated_candidate(self):
        result = self.run_installer(args=("--live-host",), RELEASE="24", APT_VERSION="7.5.9-1.deb",
                                    APT_SIMULATION="Inst powershell [7.5.9-1.deb] (7.7.0-1.deb repository)")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Simulated PowerShell does not match", result.stderr)
        self.assertNotIn("apt-get install", self.calls())

    def test_live_apt_keeps_matching_series(self):
        self.create_install_directory()
        self.executable.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        self.executable.chmod(0o755)
        self.assert_success(self.run_installer(args=("--live-host",), RELEASE="24", APT_VERSION="7.6.12-1.deb"))
        self.assertNotIn("apt-get", self.calls())

    def test_live_ubuntu24_downgrades_only_reviewed_powershell_package(self):
        simulation = ("Inst powershell [7.7.1-1.deb] (7.6.10-1.deb repository)\n"
                      "Conf powershell (7.6.10-1.deb repository)")
        self.assert_success(self.run_installer(args=("--live-host",), RELEASE="24",
                                               APT_VERSION="7.7.1-1.deb", APT_SIMULATION=simulation))
        calls = self.calls()
        self.assertIn("apt-get -s install --no-remove", calls)
        self.assertIn("--allow-downgrades", calls)
        self.assertIn("apt-get install -y --no-remove", calls)
        self.assertIn("powershell=7.6.10-1.deb", calls)
        self.assertEqual((self.root / "apt-state").read_text(), "7.6.10-1.deb")
        self.assert_success(self.run_installer(args=("--live-host",), RELEASE="24"))
        self.assertEqual(
            [line for line in self.calls().splitlines() if line.startswith("apt-get ")],
            [line for line in calls.splitlines() if line.startswith("apt-get ")],
        )
        self.assertNotIn("download", self.calls())

    def test_live_downgrade_rejects_unapproved_or_unverified_changes(self):
        cases = (
            {"APT_VERSION": "7.7.1-1.deb", "APT_STATUS": "hold ok installed"},
            {"APT_VERSION": "7.8.0-1.deb"},
            {"APT_VERSION": "7.7.1-1.deb", "RELEASE": "22"},
            {"APT_VERSION": "7.7.1-1.deb", "APT_SIMULATION": "Conf powershell (7.6.10-1.deb repository)"},
            {"APT_VERSION": "7.7.1-1.deb", "APT_SIMULATION": "Inst powershell [7.7.1-1.deb] (7.6.10-1.deb repository)\nInst libicu (1.0 repository)"},
            {"APT_VERSION": "7.7.1-1.deb", "APT_SIMULATION": "Inst powershell [7.7.1-1.deb] (7.7.0-1.deb repository)"},
        )
        for settings in cases:
            with self.subTest(settings=settings):
                self.log.unlink(missing_ok=True)
                result = self.run_installer(args=("--live-host",), **{"RELEASE": "24", **settings})
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("apt-get install", self.calls())
                self.assertFalse((self.root / "apt-state").exists())


if __name__ == "__main__":
    unittest.main()
