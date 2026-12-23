"""Exercise managed-tree reset using isolated Linux directories."""

import contextlib
import ctypes
import errno
import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
from types import SimpleNamespace
import unittest.mock


HELPER = (Path(__file__).resolve().parents[2]
          / "images/ubuntu/scripts/helpers/reset-managed-provisioning.py")
SPEC = importlib.util.spec_from_file_location("reset_managed_provisioning", HELPER)
RESET = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(RESET)
PRODUCTION_PATHS = RESET.ALLOWED_PATHS
REMOVE_IN_CHILD = RESET.remove_in_child
CHECK_ANCESTOR = RESET.check_ancestor


def require_landlock(test):
    """Skip live sandbox checks when the kernel does not expose Landlock."""
    if ctypes.sizeof(ctypes.c_void_p) != 8 or os.uname().machine not in ("x86_64", "aarch64"):
        test.skipTest("Landlock syscall numbers require 64-bit x86_64 or aarch64")
    libc = ctypes.CDLL(None, use_errno=True)
    libc.syscall.restype = ctypes.c_long
    abi = libc.syscall(ctypes.c_long(444), ctypes.c_void_p(), ctypes.c_size_t(0), ctypes.c_uint(1))
    if abi < 1:
        test.skipTest("Landlock is unavailable to this process")


class ResetAllowlist(unittest.TestCase):
    def test_only_exact_managed_paths_are_allowed(self):
        self.assertEqual(PRODUCTION_PATHS, {
            "/opt/hostedtoolcache", "/opt/actionarchivecache", "/imagegeneration",
            "/usr/local/.ghcup", "/usr/local/share/vcpkg", "/usr/local/lib/android",
        })
        for path in PRODUCTION_PATHS:
            self.assertEqual(RESET.validate_path(path), path)
        for path in ("/", "/usr/local/bin", "/opt", "/opt/hostedtoolcache/",
                     "/opt/hostedtoolcache/../actionarchivecache", "imagegeneration"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                RESET.validate_path(path)


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux directory FD and mount checks")
class ManagedTreeReset(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.tree = self.root / "managed"
        self.tree.mkdir()
        self.state = self.root / "journal"
        self.outside = self.root / "outside"
        self.outside.mkdir()
        for patcher in (
            unittest.mock.patch.object(RESET, "ALLOWED_PATHS", frozenset((str(self.tree),))),
            unittest.mock.patch.object(RESET, "STATE_DIR", str(self.state)),
            unittest.mock.patch.object(RESET, "mount_points", return_value={"/"}),
            unittest.mock.patch.object(RESET.os, "geteuid", return_value=0),
            # Exercise the traversal and journal without changing the test
            # process's sandbox or relying on the kernel's LSM configuration.
            unittest.mock.patch.object(RESET, "remove_in_child", side_effect=RESET.remove_contents),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

        # Temporary directories may be owned by a non-root test user and /tmp
        # is writable. Keep the real no-follow and mode checks for the fixture.
        def fixture_ancestor(fd, path):
            info = os.fstat(fd)
            if not stat.S_ISDIR(info.st_mode):
                raise ValueError(f"Not a directory: {path}")
            if path != str(self.root.parent) and info.st_mode & 0o022:
                raise ValueError(f"Writable ancestor: {path}")

        patcher = unittest.mock.patch.object(RESET, "check_ancestor", side_effect=fixture_ancestor)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_inspect_is_read_only_and_remove_records_metadata(self):
        (self.tree / "nested").mkdir()
        (self.tree / "nested" / "file").write_bytes(b"example")
        (self.tree / "link").symlink_to(self.outside, target_is_directory=True)
        (self.outside / "keep").write_text("unchanged", encoding="utf-8")
        result = RESET.inspect(str(self.tree))
        self.assertTrue(result["exists"])
        self.assertEqual(result["counts"], {"directories": 2, "files": 1, "links": 1, "bytes": 7})
        self.assertFalse(self.state.exists())

        removed = RESET.remove(str(self.tree))
        self.assertTrue(removed["removed"])
        self.assertFalse(self.tree.exists())
        self.assertEqual((self.outside / "keep").read_text(encoding="utf-8"), "unchanged")
        record = Path(removed["record"])
        self.assertEqual(stat.S_IMODE(self.state.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(record.stat().st_mode), 0o600)
        journal = json.loads(record.read_text(encoding="utf-8"))
        self.assertEqual(journal["status"], "removed")
        self.assertEqual(journal["path"], str(self.tree))
        self.assertEqual(journal["counts"], result["counts"])
        self.assertEqual(journal["metadata"], result["metadata"])
        self.assertEqual(RESET.inspect(str(self.tree)),
                         {"action": "inspect", "path": str(self.tree), "exists": False})
        self.assertEqual(RESET.remove(str(self.tree)),
                         {"action": "remove", "path": str(self.tree), "removed": False, "record": None})
        self.assertEqual(len(list(self.state.glob("*.json"))), 1)

    def test_confirmation_and_root_are_required(self):
        for args in (["--path", str(self.tree), "--remove"],
                     ["--path", str(self.tree), "--confirm", RESET.CONFIRMATION]):
            with self.subTest(args=args), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(RESET.main(args), 1)
                self.assertTrue(self.tree.exists())
        with unittest.mock.patch.object(RESET.os, "geteuid", return_value=1000):
            with self.assertRaisesRegex(ValueError, "requires root"):
                RESET.remove(str(self.tree))
        self.assertFalse(self.state.exists())

    def test_tree_and_ancestor_symlinks_are_rejected(self):
        self.tree.rmdir()
        self.tree.symlink_to(self.outside, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "symlink"):
            RESET.inspect(str(self.tree))
        with self.assertRaises((ValueError, OSError)):
            RESET.remove(str(self.tree))
        self.assertTrue(self.outside.exists())

        self.tree.unlink()
        self.tree.mkdir()
        nested = self.tree / "managed"
        nested.mkdir()
        with unittest.mock.patch.object(RESET, "ALLOWED_PATHS", frozenset((str(nested),))):
            self.tree.rename(self.root / "old")
            self.tree.symlink_to(self.root / "old", target_is_directory=True)
            with self.assertRaises(OSError):
                RESET.inspect(str(nested))

    def test_mounts_and_special_files_are_rejected_before_removal(self):
        (self.tree / "keep").write_text("unchanged", encoding="utf-8")
        with unittest.mock.patch.object(RESET, "mount_points", return_value={"/", str(self.tree / "mount")}):
            with self.assertRaisesRegex(ValueError, "Mount in managed tree"):
                RESET.remove(str(self.tree))
        os.mkfifo(self.tree / "pipe")
        with self.assertRaisesRegex(ValueError, "Unsupported file"):
            RESET.remove(str(self.tree))
        self.assertTrue((self.tree / "keep").exists())
        self.assertFalse(self.state.exists())

    def test_directory_mount_identity_is_checked_at_open(self):
        child = self.tree / "nested"
        child.mkdir()
        original_mount_id = RESET.mount_id

        def changed_mount(fd):
            path = os.readlink(f"/proc/self/fd/{fd}")
            return -1 if path == str(child) else original_mount_id(fd)

        with unittest.mock.patch.object(RESET, "mount_id", side_effect=changed_mount):
            with self.assertRaisesRegex(ValueError, "mount boundary"):
                RESET.remove(str(self.tree))
        self.assertTrue(child.exists())
        self.assertFalse(self.state.exists())

    def test_open_child_refuses_a_replaced_directory(self):
        child = self.tree / "nested"
        child.mkdir()
        original = child.stat()
        child.rename(self.tree / "old")
        child.mkdir()
        fd = os.open(self.tree, os.O_RDONLY | os.O_DIRECTORY)
        try:
            with self.assertRaisesRegex(ValueError, "changed"):
                RESET.open_child(fd, "nested", original, RESET.mount_id(fd))
            child.rmdir()
            child.symlink_to(self.outside, target_is_directory=True)
            with self.assertRaises(OSError):
                RESET.open_child(fd, "nested", original, RESET.mount_id(fd))
        finally:
            os.close(fd)

    def test_failure_leaves_a_recovery_record(self):
        with unittest.mock.patch.object(RESET, "remove_in_child", side_effect=OSError("simulated failure")):
            with self.assertRaisesRegex(ValueError, "recovery record"):
                RESET.remove(str(self.tree))
        records = list(self.state.glob("*.json"))
        self.assertEqual(len(records), 1)
        journal = json.loads(records[0].read_text(encoding="utf-8"))
        self.assertEqual(journal["status"], "failed")
        self.assertIn("simulated failure", journal["error"])
        self.assertTrue(self.tree.exists())

    def test_confinement_failure_never_falls_back_to_unrestricted_removal(self):
        (self.tree / "keep").write_text("unchanged", encoding="utf-8")
        with unittest.mock.patch.object(RESET, "remove_in_child", side_effect=ValueError("Landlock unavailable")):
            with self.assertRaisesRegex(ValueError, "recovery record"):
                RESET.remove(str(self.tree))
        self.assertTrue((self.tree / "keep").exists())
        record = json.loads(next(self.state.glob("*.json")).read_text(encoding="utf-8"))
        self.assertEqual(record["status"], "failed")

    def test_landlock_setup_uses_only_remove_rights(self):
        libc = unittest.mock.Mock()
        results = iter((1, 45, 0, 0))
        calls = []

        def syscall(number, *args):
            calls.append((number.value, args))
            return next(results)

        libc.syscall.side_effect = syscall
        libc.prctl.return_value = 0
        with unittest.mock.patch.object(RESET.ctypes, "CDLL", return_value=libc), \
                unittest.mock.patch.object(RESET.os, "uname", return_value=SimpleNamespace(machine="x86_64")), \
                unittest.mock.patch.object(RESET.os, "close") as close:
            RESET.confine_removals(123)
        self.assertEqual([number for number, _ in calls], [444, 444, 445, 446])
        access = RESET.LANDLOCK_ACCESS_FS_REMOVE_DIR | RESET.LANDLOCK_ACCESS_FS_REMOVE_FILE
        self.assertEqual(calls[1][1][0]._obj.handled_access_fs, access)
        self.assertEqual(calls[2][1][2]._obj.allowed_access, access)
        self.assertEqual(calls[2][1][2]._obj.parent_fd, 123)
        libc.prctl.assert_called_once()
        close.assert_called_once_with(45)

    def test_landlock_unavailable_fails_closed(self):
        libc = unittest.mock.Mock()

        def unavailable(*args):
            ctypes.set_errno(errno.ENOSYS)
            return -1

        libc.syscall.side_effect = unavailable
        with unittest.mock.patch.object(RESET.ctypes, "CDLL", return_value=libc), \
                unittest.mock.patch.object(RESET.os, "uname", return_value=SimpleNamespace(machine="x86_64")):
            with self.assertRaises(OSError) as error:
                RESET.confine_removals(123)
        self.assertEqual(error.exception.errno, errno.ENOSYS)
        libc.prctl.assert_not_called()

    def test_child_closes_all_inherited_descriptors_except_tree(self):
        with unittest.mock.patch.object(RESET.os, "listdir", return_value=["0", "1", "2", "7", "8"]), \
                unittest.mock.patch.object(RESET.os, "close") as close:
            RESET.close_child_fds(7)
        self.assertEqual([call.args[0] for call in close.call_args_list], [0, 1, 2, 8])

    def test_landlock_removes_only_contents_of_the_selected_tree(self):
        require_landlock(self)
        (self.tree / "nested").mkdir()
        (self.tree / "nested" / "file").write_text("data", encoding="utf-8")
        (self.tree / "link").symlink_to(self.outside, target_is_directory=True)
        (self.outside / "keep").write_text("unchanged", encoding="utf-8")
        fd = os.open(self.tree, os.O_RDONLY | os.O_DIRECTORY)
        try:
            REMOVE_IN_CHILD(fd, RESET.mount_id(fd))
        finally:
            os.close(fd)
        self.assertEqual(list(self.tree.iterdir()), [])
        self.assertTrue((self.outside / "keep").exists())

    def test_landlock_denies_unlink_through_a_moved_descendant_fd(self):
        require_landlock(self)
        descendant = self.tree / "nested"
        descendant.mkdir()
        (descendant / "keep").write_text("unchanged", encoding="utf-8")
        tree_fd = os.open(self.tree, os.O_RDONLY | os.O_DIRECTORY)
        descendant_fd = os.open(descendant, os.O_RDONLY | os.O_DIRECTORY)
        ready_read, ready_write = os.pipe()
        go_read, go_write = os.pipe()
        pid = os.fork()
        if pid == 0:
            try:
                os.close(ready_read)
                os.close(go_write)
                RESET.confine_removals(tree_fd)
                os.write(ready_write, b"R")
                if os.read(go_read, 1) != b"G":
                    os._exit(2)
                try:
                    os.unlink("keep", dir_fd=descendant_fd)
                except OSError as error:
                    os._exit(0 if error.errno in (errno.EACCES, errno.EPERM) else 3)
                os._exit(4)
            finally:
                # Terminate the child if setup or the probe raises.
                os._exit(5)
        os.close(ready_write)
        os.close(go_read)
        try:
            self.assertEqual(os.read(ready_read, 1), b"R")
            descendant.rename(self.outside / "moved")
            os.write(go_write, b"G")
        finally:
            os.close(ready_read)
            os.close(go_write)
            os.close(tree_fd)
            os.close(descendant_fd)
            _, status = os.waitpid(pid, 0)
        self.assertEqual(os.waitstatus_to_exitcode(status), 0)
        self.assertTrue((self.outside / "moved" / "keep").exists())

    def test_existing_journal_symlink_is_rejected(self):
        self.state.symlink_to(self.outside, target_is_directory=True)
        with self.assertRaises(OSError):
            RESET.remove(str(self.tree))
        self.assertTrue(self.tree.exists())
        self.assertEqual(list(self.outside.iterdir()), [])

    def test_ancestor_requires_root_ownership_protection_and_no_acl(self):
        info = unittest.mock.Mock(st_mode=stat.S_IFDIR | 0o755, st_uid=0, st_gid=0)
        with unittest.mock.patch.object(RESET.os, "fstat", return_value=info), \
                unittest.mock.patch.object(RESET.os, "listxattr", return_value=[]) as xattrs:
            CHECK_ANCESTOR(42, "/fixture")
            info.st_uid = 1000
            with self.assertRaisesRegex(ValueError, "Unprotected ancestor"):
                CHECK_ANCESTOR(42, "/fixture")
            info.st_uid = 0
            info.st_mode = stat.S_IFDIR | 0o777
            with self.assertRaisesRegex(ValueError, "Unprotected ancestor"):
                CHECK_ANCESTOR(42, "/fixture")
            info.st_mode = stat.S_IFDIR | 0o755
            xattrs.return_value = ["system.posix_acl_default"]
            with self.assertRaisesRegex(ValueError, "Unprotected ancestor"):
                CHECK_ANCESTOR(42, "/fixture")


if __name__ == "__main__":
    unittest.main()
