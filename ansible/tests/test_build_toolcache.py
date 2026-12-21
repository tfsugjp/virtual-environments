"""Exercise the protected build cache and upload staging with isolated fixtures."""
import importlib.util
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock


HELPERS = Path(__file__).resolve().parents[2] / "images/ubuntu/scripts/helpers"


def load_helper(filename):
    spec = importlib.util.spec_from_file_location(filename.replace("-", "_"), HELPERS / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


CHECKER = load_helper("check-build-toolcache.py")
STAGE = load_helper("stage-image-generation.py") if sys.platform.startswith("linux") else None


class OwnedStat:
    """Simulate root ownership without needing root or changing the host."""

    def __init__(self, info, uid=0, mode=None):
        self.info = info
        self.st_uid = uid
        self.st_mode = info.st_mode if mode is None else mode

    def __getattr__(self, name):
        return getattr(self.info, name)


class OwnedEntry:
    def __init__(self, entry, fs):
        self.entry = entry
        self.fs = fs
        self.path = entry.path

    def stat(self, *, follow_symlinks):
        info = self.entry.stat(follow_symlinks=follow_symlinks)
        return OwnedStat(info, self.fs.owners.get(self.path, 0), self.fs.modes.get(self.path))

    def is_symlink(self):
        return self.entry.is_symlink()


class OwnedScandir:
    def __init__(self, path, fs):
        self.iterator = os.scandir(path)
        self.fs = fs

    def __enter__(self):
        return (OwnedEntry(entry, self.fs) for entry in self.iterator)

    def __exit__(self, *_):
        self.iterator.close()


class FixtureOS:
    """Use real file types and modes, with synthetic ownership and ACLs.

    Temporary directory ancestors are not protected on the host. Simulate
    protected ancestors only, keeping fixture entries and symlinks real.
    """

    def __init__(self, root):
        self.root = root
        self.owners = {}
        self.modes = {}
        self.acls = {}
        self.nlinks = {}

    def __getattr__(self, name):
        return getattr(os, name)

    def lstat(self, path):
        path = str(path)
        info = os.lstat(path)
        mode = self.modes.get(path)
        if mode is None and not (path == self.root or path.startswith(self.root + "/")):
            if stat.S_ISDIR(info.st_mode):
                mode = stat.S_IFDIR | 0o755
        owned = OwnedStat(info, self.owners.get(path, 0), mode)
        if path in self.nlinks:
            owned.st_nlink = self.nlinks[path]
        return owned

    def scandir(self, path):
        return OwnedScandir(path, self)

    def listxattr(self, path, *, follow_symlinks):
        return self.acls.get(str(path), [])


class BuildToolcache(unittest.TestCase):
    def setUp(self):
        # Match protected build outputs even when the test runner uses umask 002.
        previous_umask = os.umask(0o022)
        self.addCleanup(os.umask, previous_umask)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.cache = self.base / "hostedtoolcache"
        self.cache.mkdir(mode=0o755)
        self.cache.chmod(0o755)
        self.fs = FixtureOS(str(self.cache))
        os_patch = mock.patch.object(CHECKER, "os", self.fs)
        os_patch.start()
        self.addCleanup(os_patch.stop)
        mount_patch = mock.patch.object(CHECKER, "check_mounts")
        mount_patch.start()
        self.addCleanup(mount_patch.stop)

    def check(self, path=None):
        CHECKER.check_build_toolcache(str(self.cache if path is None else path))

    def test_protected_tree_accepts_internal_links_and_is_read_only(self):
        directory = self.cache / "Ruby" / "3.4.1" / "x64"
        directory.mkdir(parents=True)
        executable = directory / "ruby"
        executable.write_text("ruby")
        executable.chmod(0o755)
        os.link(executable, directory / "hardlink")
        (directory / "relative").symlink_to("ruby")
        (directory / "nested").symlink_to("relative")
        (self.cache / "Ruby" / "current").symlink_to("3.4.1/x64")
        for _ in range(2):
            self.check()
        self.assertEqual(stat.S_IMODE(executable.stat().st_mode), 0o755)
        self.assertTrue((directory / "relative").is_symlink())

    def test_root_and_ancestors_must_be_protected_directories(self):
        for mode in (0o775, 0o757, 0o777):
            with self.subTest(mode=oct(mode)):
                self.cache.chmod(mode)
                with self.assertRaisesRegex(ValueError, "writable"):
                    self.check()
                self.assertEqual(stat.S_IMODE(self.cache.stat().st_mode), mode)
        self.cache.chmod(0o755)
        self.fs.owners[str(self.cache)] = 1001
        with self.assertRaisesRegex(ValueError, "owned by root"):
            self.check()
        self.fs.owners.clear()
        self.fs.modes[str(self.base)] = stat.S_IFDIR | 0o777
        with self.assertRaisesRegex(ValueError, "writable"):
            self.check()
        self.fs.modes.clear()
        link = self.base / "alias"
        link.symlink_to(self.cache, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "symlink"):
            self.check(link)
        file = self.base / "file"
        file.write_text("not a directory")
        with self.assertRaisesRegex(ValueError, "directory"):
            self.check(file)
        self.check(self.base / "missing")
        for path in ("relative", "/", str(self.cache) + "/../hostedtoolcache"):
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, "normalized"):
                self.check(path)

    def test_missing_ancestors_are_allowed_only_below_protected_directories(self):
        missing = self.cache / "missing" / "nested" / "cache"
        self.check(missing)

        for mode in (0o775, 0o757, 0o777):
            with self.subTest(mode=oct(mode)):
                self.cache.chmod(mode)
                with self.assertRaisesRegex(ValueError, "writable"):
                    self.check(missing)
        self.cache.chmod(0o755)
        self.fs.owners[str(self.cache)] = 1001
        with self.assertRaisesRegex(ValueError, "owned by root"):
            self.check(missing)
        self.fs.owners.clear()
        self.fs.acls[str(self.cache)] = ["system.posix_acl_default"]
        with self.assertRaisesRegex(ValueError, "Default ACL"):
            self.check(missing)
        self.fs.acls.clear()

        alias = self.base / "alias"
        for target in (self.cache, self.base / "missing"):
            with self.subTest(target=target):
                alias.symlink_to(target, target_is_directory=True)
                try:
                    with self.assertRaisesRegex(ValueError, "symlink"):
                        self.check(alias / "missing" / "cache")
                finally:
                    alias.unlink()

    def test_local_bin_resolves_protected_links_and_rejects_unsafe_entries(self):
        directory = self.cache / "bin"
        directory.mkdir()
        library = self.cache / "lib"
        library.mkdir()
        executable = library / "tool"
        executable.write_text("tool")
        executable.chmod(0o755)
        link = directory / "tool"
        link.symlink_to("../lib/tool")
        self.assertEqual(CHECKER.resolve_protected_path(str(link))[0], str(executable))
        CHECKER.check_local_bin(str(directory))
        # A protected absolute link is resolved just like /bin -> /usr/bin.
        alias = self.cache / "bin-alias"
        alias.symlink_to(directory, target_is_directory=True)
        self.assertEqual(CHECKER.resolve_protected_path(str(alias))[0], str(directory))
        with self.assertRaisesRegex(ValueError, "unlinked"):
            CHECKER.check_local_bin(str(alias))
        executable.chmod(0o775)
        with self.assertRaisesRegex(ValueError, "writable"):
            CHECKER.check_local_bin(str(directory))
        executable.chmod(0o755)
        self.fs.owners[str(link)] = 1001
        with self.assertRaisesRegex(ValueError, "symbolic link"):
            CHECKER.check_local_bin(str(directory))
        self.fs.owners.clear()
        self.fs.nlinks[str(link)] = 2
        with self.assertRaisesRegex(ValueError, "symbolic link"):
            CHECKER.check_local_bin(str(directory))
        self.fs.nlinks.clear()
        link.unlink()
        link.symlink_to(library, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "regular file"):
            CHECKER.check_local_bin(str(directory))
        link.unlink()
        link.symlink_to("loop")
        (directory / "loop").symlink_to("tool")
        with self.assertRaisesRegex(ValueError, "Too many symbolic links"):
            CHECKER.check_local_bin(str(directory))
        with self.assertRaisesRegex(ValueError, "absolute"):
            CHECKER.resolve_protected_path("relative")

    def test_local_bin_rejects_hardlinks_and_unprotected_ancestors(self):
        directory = self.cache / "bin"
        directory.mkdir()
        executable = directory / "tool"
        executable.write_text("tool")
        executable.chmod(0o755)
        os.link(executable, self.cache / "external")
        with self.assertRaisesRegex(ValueError, "Hard-linked"):
            CHECKER.check_local_bin(str(directory))
        (self.cache / "external").unlink()
        self.fs.modes[str(self.cache)] = stat.S_IFDIR | 0o777
        with self.assertRaisesRegex(ValueError, "writable"):
            CHECKER.check_local_bin(str(directory))
        self.fs.modes.clear()
        self.fs.owners[str(self.cache)] = 1001
        with self.assertRaisesRegex(ValueError, "owned by root"):
            CHECKER.check_local_bin(str(directory))

    def test_provisioning_bin_rejects_shared_and_unprotected_targets(self):
        directory = self.cache / "bin"
        directory.mkdir()
        library = self.cache / "lib"
        library.mkdir()
        tool = library / "tool"
        tool.write_text("tool")
        tool.chmod(0o755)
        link = directory / "tool"
        link.symlink_to("../lib/tool")
        CHECKER.check_provisioning_bin(str(directory))

        for target in ("/usr/local/bin/tool", "/usr/local/sbin/tool"):
            with self.subTest(target=target):
                link.unlink()
                link.symlink_to(target)
                with self.assertRaisesRegex(ValueError, "shared executable directory"):
                    CHECKER.check_provisioning_bin(str(directory))
        link.unlink()
        link.symlink_to("../lib/tool")
        tool.chmod(0o775)
        with self.assertRaisesRegex(ValueError, "writable"):
            CHECKER.check_provisioning_bin(str(directory))
        tool.chmod(0o755)
        self.fs.owners[str(link)] = 1001
        with self.assertRaisesRegex(ValueError, "symbolic link"):
            CHECKER.check_provisioning_bin(str(directory))

    def test_missing_provisioning_bin_requires_protected_ancestors(self):
        missing = self.cache / "missing" / "bin"
        CHECKER.check_provisioning_bin(str(missing))
        self.fs.modes[str(self.cache)] = stat.S_IFDIR | 0o777
        with self.assertRaisesRegex(ValueError, "writable"):
            CHECKER.check_provisioning_bin(str(missing))
        self.fs.modes.clear()
        alias = self.cache / "missing"
        alias.symlink_to(self.base / "does-not-exist", target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "symlink"):
            CHECKER.check_provisioning_bin(str(missing))
        with self.assertRaisesRegex(ValueError, "normalized"):
            CHECKER.check_provisioning_bin(str(self.cache) + "/../bin")

    def test_writable_set_id_and_unowned_entries_are_rejected(self):
        data = self.cache / "tool"
        data.write_text("tool")
        for mode in (0o664, 0o666, 0o4755, 0o2755):
            with self.subTest(mode=oct(mode)):
                # Some filesystems strip set-ID bits for unprivileged users.
                # Inject the requested mode for a portable metadata check.
                self.fs.modes[str(data)] = stat.S_IFREG | mode
                before = data.stat().st_mode
                with self.assertRaises(ValueError):
                    self.check()
                self.assertEqual(data.stat().st_mode, before)
        self.fs.modes.clear()
        data.chmod(0o755)
        self.fs.owners[str(data)] = 1001
        with self.assertRaisesRegex(ValueError, "owned by root"):
            self.check()
        self.fs.owners.clear()
        directory = self.cache / "dir"
        directory.mkdir()
        self.fs.owners[str(directory)] = 1001
        with self.assertRaisesRegex(ValueError, "owned by root"):
            self.check()
        self.fs.owners.clear()
        link = self.cache / "link"
        link.symlink_to("tool")
        self.fs.owners[str(link)] = 1001
        with self.assertRaisesRegex(ValueError, "Unsafe link"):
            self.check()

    def test_links_cannot_escape_loop_dangle_or_traverse_files(self):
        (self.cache / "file").write_text("file")
        link = self.cache / "link"
        for target in ("../outside", str(self.base / "outside"), "missing", "link", "file/child"):
            with self.subTest(target=target):
                link.symlink_to(target)
                with self.assertRaises(ValueError):
                    self.check()
                link.unlink()
        (self.cache / "dir").mkdir()
        (self.cache / "dir" / "escape").symlink_to("../../outside")
        link.symlink_to("dir/escape")
        with self.assertRaises(ValueError):
            self.check()

    def test_external_hardlinks_and_default_acls_are_rejected_without_changes(self):
        outside = self.base / "outside"
        outside.write_text("unchanged")
        outside.chmod(0o644)
        os.link(outside, self.cache / "linked")
        with self.assertRaisesRegex(ValueError, "Hardlink"):
            self.check()
        self.assertEqual(outside.read_text(), "unchanged")
        self.assertEqual(stat.S_IMODE(outside.stat().st_mode), 0o644)
        (self.cache / "linked").unlink()
        self.fs.acls[str(self.cache)] = ["system.posix_acl_default"]
        with self.assertRaisesRegex(ValueError, "Default ACL"):
            self.check()
        self.fs.acls.clear()
        directory = self.cache / "dir"
        directory.mkdir()
        self.fs.acls[str(directory)] = ["system.posix_acl_default"]
        with self.assertRaisesRegex(ValueError, "Default ACL"):
            self.check()

    def test_jdk_link_exception_requires_exact_version_and_protected_target(self):
        name = "Java_Temurin-Hotspot_jdk/21.0.7/x64"
        target = "/usr/lib/jvm/temurin-21-jdk-amd64"
        with mock.patch.object(CHECKER, "check_build_toolcache") as check_target:
            with mock.patch.object(os.path, "lexists", return_value=True):
                CHECKER.check_link(str(self.cache), name, target, {}, True)
                check_target.assert_called_once_with(target, allow_jdk_link=False)
                for wrong in ("/usr/lib/jvm/temurin-17-jdk-amd64", "/tmp/jdk", "/usr/lib/jvm/temurin-21-jdk-x64"):
                    with self.subTest(target=wrong), self.assertRaisesRegex(ValueError, "Absolute link"):
                        CHECKER.check_link(str(self.cache), name, wrong, {}, True)
                with self.assertRaisesRegex(ValueError, "Absolute link"):
                    CHECKER.check_link(str(self.cache), name, target, {}, False)
            with mock.patch.object(os.path, "lexists", return_value=False):
                with self.assertRaisesRegex(ValueError, "Missing JDK target"):
                    CHECKER.check_link(str(self.cache), name, target, {}, True)
            check_target.side_effect = ValueError("unsafe JDK")
            with self.assertRaisesRegex(ValueError, "unsafe JDK"):
                CHECKER.check_link(str(self.cache), name, target, {}, True)

    def test_jdk_cacerts_exception_checks_only_the_exact_protected_file(self):
        jdk = "/usr/lib/jvm/temurin-21-jdk-amd64"
        target = "/etc/ssl/certs/adoptium/cacerts"
        with mock.patch.object(CHECKER, "check_protected_file") as check_file:
            CHECKER.check_link(jdk, "lib/security/cacerts", target, {}, False)
            check_file.assert_called_once_with(target)
            for root, name, dest in (
                (jdk, "lib/security/other", target),
                (jdk, "lib/security/cacerts", "/tmp/cacerts"),
                ("/opt/hostedtoolcache", "lib/security/cacerts", target),
            ):
                with self.subTest(root=root, name=name, dest=dest), self.assertRaisesRegex(ValueError, "Absolute link"):
                    CHECKER.check_link(root, name, dest, {}, False)
            check_file.side_effect = ValueError("unsafe certificate store")
            with self.assertRaisesRegex(ValueError, "unsafe certificate store"):
                CHECKER.check_link(jdk, "lib/security/cacerts", target, {}, False)

    def test_absolute_internal_links_stay_within_the_exact_protected_root(self):
        roots = ("/usr/local/.ghcup", "/usr/local/aws-cli", "/usr/local/aws-sam-cli",
                 "/usr/share/miniconda", "/usr/lib/jvm/temurin-21-jdk-amd64")
        for root in roots:
            entries = {
                "bin": ("directory", None),
                "bin/tool": ("file", None),
                "bin/link": ("link", root + "/bin/tool"),
                "bin/loop": ("link", root + "/bin/loop"),
                "bin/escape": ("link", "/tmp/untrusted"),
            }
            for target in (root, root + "/bin/tool", root + "/bin/link"):
                with self.subTest(root=root, target=target):
                    CHECKER.check_link(root, "bin/start", target, entries, True)
            for target in (root + "-other/bin/tool", root + "/../untrusted",
                           root + "/bin/loop", root + "/bin/escape"):
                with self.subTest(root=root, target=target), self.assertRaises(ValueError):
                    CHECKER.check_link(root, "bin/start", target, entries, True)
        with self.assertRaisesRegex(ValueError, "Absolute link"):
            CHECKER.check_link("/opt/hostedtoolcache", "bin/start",
                               "/opt/hostedtoolcache/bin/tool", entries, True)

    def test_staged_provisioning_tree_validates_links_against_final_location(self):
        destination = "/opt/runner-provisioning/swift"
        (self.cache / "bin").mkdir()
        tool = self.cache / "bin" / "swift"
        tool.write_text("swift")
        tool.chmod(0o755)
        link = self.cache / "bin" / "swift-link"
        link.symlink_to(destination + "/bin/swift")
        CHECKER.check_build_toolcache(str(self.cache), logical_root=destination)
        with self.assertRaisesRegex(ValueError, "Absolute link"):
            self.check()
        link.unlink()
        for target in (destination + "/../other", "/usr/local/bin/swift", destination + "-other/bin/swift"):
            with self.subTest(target=target):
                link.symlink_to(target)
                try:
                    with self.assertRaises(ValueError):
                        CHECKER.check_build_toolcache(str(self.cache), logical_root=destination)
                finally:
                    link.unlink()

    def test_provisioning_tree_names_are_limited_to_managed_destinations(self):
        root = "/opt/runner-provisioning/"
        for name in ("swift", "lib/lein", "mssql-tools", "cmake-3.31.2", "julia1.11.7",
                     "powershell-modules", "powershell-az-modules", "lldb-13", "lldb-22", "lldb-29"):
            with self.subTest(name=name):
                self.assertTrue(CHECKER.is_provisioning_tree(root + name))
        for name in ("", "../other", "swift/../other", "swift/child", "bin", "cmake-latest", "julia",
                     "powershell-modules/child", "powershell-az-modules-other", "lldb-12", "lldb-30",
                     "lldb-022", "lldb-22/child"):
            with self.subTest(name=name):
                self.assertFalse(CHECKER.is_provisioning_tree(root + name))

    def test_browser_sandbox_setuid_is_limited_to_exact_tree_paths(self):
        info = mock.Mock(st_uid=0, st_mode=stat.S_IFREG | 0o4755)
        path = "/opt/runner-provisioning/chrome/chrome-sandbox"
        CHECKER.check_owner_and_mode(path, info, allow_browser_sandbox=True)
        for candidate, allow in ((path, False), (path + "-other", True),
                                 ("/opt/runner-provisioning/edge/msedge", True)):
            with self.subTest(path=candidate, allow=allow), self.assertRaisesRegex(ValueError, "Set-ID"):
                CHECKER.check_owner_and_mode(candidate, info, allow_browser_sandbox=allow)
        info.st_mode = stat.S_IFREG | 0o4775
        with self.assertRaisesRegex(ValueError, "writable"):
            CHECKER.check_owner_and_mode(path, info, allow_browser_sandbox=True)

    def test_private_jdk_link_must_match_the_exact_cache_version(self):
        cache = "Java_Temurin-Hotspot_jdk/21.0.8-9.0.LTS/arm64"
        target = "/opt/runner-provisioning/jdk-21-21.0.8-9.0.LTS"
        with mock.patch.object(CHECKER, "check_build_toolcache") as check_tree:
            with mock.patch.object(os.path, "lexists", return_value=True):
                CHECKER.check_link(str(self.cache), cache, target, {}, True)
                check_tree.assert_called_once_with(target, allow_jdk_link=False)
                for name, dest, allow in ((cache, target + "1", True),
                                          (cache, target.replace("jdk-21-", "jdk-17-"), True),
                                          (cache, target, False)):
                    with self.subTest(name=name, dest=dest, allow=allow), self.assertRaisesRegex(ValueError, "Absolute link"):
                        CHECKER.check_link(str(self.cache), name, dest, {}, allow)
            with mock.patch.object(os.path, "lexists", return_value=False):
                with self.assertRaisesRegex(ValueError, "Missing JDK target"):
                    CHECKER.check_link(str(self.cache), cache, target, {}, True)

    def test_pipx_python_links_require_a_protected_distribution_interpreter(self):
        root = "/opt/runner-provisioning/pipx"
        entries = {"bin": ("directory", None), "bin/python": ("link", "/usr/bin/python3")}
        info = mock.Mock(st_mode=stat.S_IFREG | 0o755)
        with mock.patch.object(CHECKER, "resolve_protected_path", return_value=("/usr/bin/python3.12", info)):
            with mock.patch.object(CHECKER, "check_mounts") as check_mounts:
                CHECKER.check_link(root, "bin/python", "/usr/bin/python3", {}, True)
                CHECKER.check_link(root, "bin/python-link", "python", entries, True)
                self.assertEqual(check_mounts.call_count, 2)
        for dest in ("/usr/local/bin/python3", "/usr/bin/bash", "/tmp/python3"):
            with self.subTest(dest=dest), self.assertRaisesRegex(ValueError, "Absolute link"):
                CHECKER.check_link(root, "bin/python", dest, {}, True)

    def test_go_targets_require_an_exact_versioned_cache_location(self):
        root = "/opt/hostedtoolcache/go/1.24.0-rc.1/arm64"
        for name in ("go", "gofmt"):
            self.assertEqual(CHECKER.go_toolcache_root(f"{root}/bin/{name}"), root)
        for path in (f"{root}/bin/other", f"{root}/../bin/go", "/usr/local/bin/go",
                     "/opt/hostedtoolcache/go/latest/x64/bin/go"):
            with self.subTest(path=path):
                self.assertIsNone(CHECKER.go_toolcache_root(path))

    def test_external_protected_file_must_be_regular_owned_and_unlinked(self):
        target = self.cache / "cacerts"
        target.write_text("certificates")
        target.chmod(0o644)
        CHECKER.check_protected_file(str(target))
        target.chmod(0o664)
        with self.assertRaisesRegex(ValueError, "writable"):
            CHECKER.check_protected_file(str(target))
        target.chmod(0o644)
        self.fs.owners[str(target)] = 1001
        with self.assertRaisesRegex(ValueError, "owned by root"):
            CHECKER.check_protected_file(str(target))
        self.fs.owners.clear()
        os.link(target, self.cache / "second")
        with self.assertRaisesRegex(ValueError, "regular file"):
            CHECKER.check_protected_file(str(target))
        (self.cache / "second").unlink()
        alias = self.cache / "alias"
        alias.symlink_to(target)
        with self.assertRaisesRegex(ValueError, "regular file"):
            CHECKER.check_protected_file(str(alias))

    def test_mountinfo_rejects_bind_mounts_and_decodes_escaped_paths(self):
        # Test the real mount parser independently of the fixture filesystem.
        root = "/opt/hostedtoolcache"
        for mount in (root, root + "/Ruby", r"/opt/hostedtoolcach\145"):
            with self.subTest(mount=mount):
                line = f"10 9 0:1 / {mount} rw - ext4 /dev/root rw\n"
                with mock.patch("builtins.open", mock.mock_open(read_data=line)):
                    with self.assertRaisesRegex(ValueError, "Mount"):
                        # The setUp patch replaces this function, so invoke the original.
                        mount_check(root)
        line = "10 9 0:1 / /opt/hostedtoolcache-other rw - ext4 /dev/root rw\n"
        with mock.patch("builtins.open", mock.mock_open(read_data=line)):
            mount_check(root)


mount_check = CHECKER.check_mounts


@unittest.skipUnless(sys.platform.startswith("linux"), "Publication uses GNU coreutils")
class BuildCachePublication(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.cache = self.base / "hostedtoolcache"
        self.cache.mkdir()
        self.stage = self.base / "stage"
        self.stage.mkdir()
        (self.stage / "tool").write_text("original")
        self.script = self.base / "build-toolcache.sh"
        contents = (HELPERS / "build-toolcache.sh").read_text()
        self.assertEqual(contents.count("/opt/hostedtoolcache/*"), 1)
        # Keep every publication inside the fixture even when tests run as root.
        contents = contents.replace("/opt/hostedtoolcache/*", '"${FIXTURE_CACHE}"/*')
        self.script.write_text(contents)

    def publish(self, destination, valid=True):
        shell = r"""
source "$1"
validate_build_toolcache_stage() { [[ "$VALID_STAGE" == yes ]]; }
publish_build_toolcache_entry helpers "$2" "$3"
"""
        return subprocess.run(
            ["bash", "-c", shell, "--", str(self.script), str(self.stage), str(destination)],
            text=True, capture_output=True,
            env={**os.environ, "FIXTURE_CACHE": str(self.cache), "VALID_STAGE": "yes" if valid else "no"},
        )

    def test_publish_never_replaces_existing_entries(self):
        target = self.cache / "Ruby" / "3.4.1"
        first = self.publish(target)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertFalse(self.stage.exists())
        self.stage.mkdir()
        (self.stage / "tool").write_text("replacement")
        second = self.publish(target)
        self.assertNotEqual(second.returncode, 0)
        self.assertEqual((target / "tool").read_text(), "original")
        self.assertEqual((self.stage / "tool").read_text(), "replacement")

    def test_rejects_invalid_stage_and_linked_destination_parent(self):
        target = self.cache / "Ruby" / "3.4.1"
        self.assertNotEqual(self.publish(target, valid=False).returncode, 0)
        self.assertFalse(target.exists())
        outside = self.base / "outside"
        outside.mkdir()
        (self.cache / "Ruby").symlink_to(outside, target_is_directory=True)
        self.assertNotEqual(self.publish(target).returncode, 0)
        self.assertEqual(list(outside.iterdir()), [])
        self.assertNotEqual(self.publish(outside / "entry").returncode, 0)
        self.assertTrue(self.stage.exists())


@unittest.skipUnless(sys.platform.startswith("linux"), "Downloads use Linux path and coreutils semantics")
class ProtectedDownloads(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.calls = self.base / "calls"
        self.helper = HELPERS / "install.sh"

    def validate(self, path, kind="file"):
        return subprocess.run(
            ["bash", "-c", 'source "$1"; validate_download_path "$2" "$3"', "--",
             str(self.helper), str(path), kind], text=True, capture_output=True,
        )

    def download(self, destination="", mode="success", name="archive"):
        shell = r"""
source "$1"
curl() {
    printf 'attempt\n' >> "$CALLS"
    [[ "$1" == -q && "$2" == -4sSLo && "$4" == -w ]] || return 64
    if [[ "$CURL_MODE" == fail || ( "$CURL_MODE" == retry && $(wc -l < "$CALLS") -eq 1 ) ]]; then
        return 22
    fi
    printf 'downloaded' > "$3"
    printf '200'
}
sleep() { :; }
mktemp() {
    if [[ "$*" == "-d /tmp/runner-download.XXXXXXXX" ]]; then
        command mktemp -d "$FIXTURE_DIR/runner-download.XXXXXXXX"
    else
        command mktemp "$@"
    fi
}
download_with_retry "$2" "$3"
"""
        return subprocess.run(
            ["bash", "-c", shell, "--", str(self.helper), name, str(destination)],
            text=True, capture_output=True,
            env={**os.environ, "CALLS": str(self.calls), "CURL_MODE": mode, "FIXTURE_DIR": str(self.base)},
        )

    def test_paths_require_private_parents_and_safe_existing_files(self):
        self.assertEqual(self.validate("/tmp", "directory").returncode, 0)
        self.assertNotEqual(self.validate(Path("/tmp") / (self.base.name + "-file")).returncode, 0)
        target = self.base / "archive"
        self.assertEqual(self.validate(target).returncode, 0)
        target.write_text("original")
        target.chmod(0o644)
        self.assertEqual(self.validate(target).returncode, 0)
        target.chmod(0o666)
        self.assertNotEqual(self.validate(target).returncode, 0)
        target.chmod(0o644)
        alias = self.base / "alias"
        alias.symlink_to(target)
        self.assertNotEqual(self.validate(alias).returncode, 0)
        alias.unlink()
        os.link(target, alias)
        self.assertNotEqual(self.validate(target).returncode, 0)
        self.base.chmod(0o777)
        try:
            self.assertNotEqual(self.validate(self.base / "new").returncode, 0)
        finally:
            self.base.chmod(0o700)
        self.assertEqual(target.read_text(), "original")
        self.assertNotEqual(self.validate(str(self.base) + "/../archive").returncode, 0)

    def test_retries_and_publishes_only_after_success(self):
        target = self.base / "archive"
        target.write_text("original")
        target.chmod(0o644)
        result = self.download(target, mode="retry")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), str(target))
        self.assertEqual(target.read_text(), "downloaded")
        self.assertEqual(self.calls.read_text().splitlines(), ["attempt", "attempt"])
        self.assertEqual(list(self.base.glob(".runner-download.*")), [])
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o644)

    def test_failed_download_cleans_staging_and_preserves_existing_file(self):
        target = self.base / "archive"
        target.write_text("original")
        target.chmod(0o644)
        result = self.download(target, mode="fail")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(len(self.calls.read_text().splitlines()), 20)
        self.assertEqual(target.read_text(), "original")
        self.assertEqual(list(self.base.glob(".runner-download.*")), [])
        result = self.download(mode="fail")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(list(self.base.glob("runner-download.*")), [])

    def test_default_download_is_private_and_invalid_paths_do_not_download(self):
        result = self.download()
        self.assertEqual(result.returncode, 0, result.stderr)
        target = Path(result.stdout.strip())
        self.assertEqual(target.parent.parent, self.base)
        self.assertTrue(target.parent.name.startswith("runner-download."))
        self.assertEqual(stat.S_IMODE(target.parent.stat().st_mode), 0o700)
        self.assertEqual(target.read_text(), "downloaded")
        self.calls.unlink()
        alias = self.base / "alias"
        alias.symlink_to(target)
        self.assertNotEqual(self.download(alias).returncode, 0)
        self.assertNotEqual(self.download(name="").returncode, 0)
        self.assertFalse(self.calls.exists())


class StagingOS:
    """Keep filesystem operations in the fixture and simulate privileged chown."""

    def __init__(self):
        self.chowns = []
        self.euid = 0

    def __getattr__(self, name):
        return getattr(os, name)

    def geteuid(self):
        return self.euid

    def fchown(self, fd, uid, gid):
        self.chowns.append((uid, gid))


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux staging uses mountinfo and renameat2")
class ImageGenerationStaging(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.source = self.base / "upload"
        self.destination = self.base / "published"
        self.source.mkdir()
        (self.source / "scripts").mkdir()
        self.script = self.source / "scripts" / "install.sh"
        self.script.write_text("#!/bin/sh\nexit 0\n")
        self.script.chmod(0o775)
        self.fs = StagingOS()
        os_patch = mock.patch.object(STAGE, "os", self.fs)
        os_patch.start()
        self.addCleanup(os_patch.stop)
        # The fixture is under a writable temp directory. Only relax the
        # ancestor check for this isolated destination.
        open_directory = STAGE.open_directory

        def open_fixture(path, protected=False):
            if protected:
                self.assertEqual(path, str(self.base))
            return open_directory(path, protected=False)

        directory_patch = mock.patch.object(STAGE, "open_directory", side_effect=open_fixture)
        directory_patch.start()
        self.addCleanup(directory_patch.stop)

    def stage(self):
        STAGE.stage_image_generation(str(self.source), str(self.destination))

    def test_stages_private_copy_and_refuses_replacement(self):
        self.stage()
        installed = self.destination / "scripts" / "install.sh"
        self.assertEqual(installed.read_text(), self.script.read_text())
        self.assertEqual(stat.S_IMODE(installed.stat().st_mode), 0o755)
        self.assertTrue(self.fs.chowns)
        self.assertTrue(all(pair == (0, 0) for pair in self.fs.chowns))
        self.script.write_text("updated")
        with self.assertRaisesRegex(ValueError, "already exists"):
            self.stage()
        self.assertNotEqual(installed.read_text(), "updated")
        self.assertEqual(list(self.base.glob(".image-generation-*")), [])

    def test_rejects_links_and_cleans_up_failed_stage(self):
        outside = self.base / "outside"
        outside.write_text("unchanged")
        link = self.source / "bad"
        link.symlink_to(outside)
        with self.assertRaisesRegex(ValueError, "Links and special"):
            self.stage()
        link.unlink()
        os.link(outside, link)
        with self.assertRaisesRegex(ValueError, "Links and special"):
            self.stage()
        self.assertEqual(outside.read_text(), "unchanged")
        self.assertFalse(self.destination.exists())
        self.assertEqual(list(self.base.glob(".image-generation-*")), [])

    def test_rejects_source_changes_during_copy(self):
        copyfileobj = STAGE.shutil.copyfileobj

        def modify_source(reader, writer):
            copyfileobj(reader, writer)
            with self.script.open("a") as changed:
                changed.write("# changed\n")

        with mock.patch.object(STAGE.shutil, "copyfileobj", side_effect=modify_source):
            with self.assertRaisesRegex(ValueError, "changed during copy"):
                self.stage()
        self.assertFalse(self.destination.exists())
        self.assertEqual(list(self.base.glob(".image-generation-*")), [])

    def test_rejects_nonroot_and_mounted_uploads(self):
        self.fs.euid = 1001
        with self.assertRaisesRegex(ValueError, "requires root"):
            self.stage()
        self.fs.euid = 0
        with mock.patch.object(STAGE, "check_upload_mounts", side_effect=ValueError("Mount")):
            with self.assertRaisesRegex(ValueError, "Mount"):
                self.stage()
        self.assertFalse(self.destination.exists())

    def test_rejects_symlinked_source_and_invalid_destination(self):
        alias = self.base / "alias"
        alias.symlink_to(self.source, target_is_directory=True)
        with self.assertRaises(OSError):
            STAGE.stage_image_generation(str(alias), str(self.destination))
        for destination in (str(self.source / "nested"), str(self.base), "relative", "/"):
            with self.subTest(destination=destination), self.assertRaises(ValueError):
                STAGE.stage_image_generation(str(self.source), destination)


if __name__ == "__main__":
    unittest.main()
