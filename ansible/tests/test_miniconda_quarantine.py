"""Exercise Miniconda quarantine transactions without modifying a provisioned prefix."""

from contextlib import contextmanager, redirect_stdout
import importlib.util
import hashlib
import io
import json
import os
from pathlib import Path
import runpy
import stat
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock


HELPERS = Path(__file__).resolve().parents[2] / "images/ubuntu/scripts/helpers"
MODULE = HELPERS / "miniconda-quarantine.py"


def load_module():
    spec = importlib.util.spec_from_file_location("miniconda_quarantine", MODULE)
    module = importlib.util.module_from_spec(spec)
    previous = sys.dont_write_bytecode
    try:
        sys.dont_write_bytecode = True
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    return module


class TestProtection:
    """Model protected directories for portable transaction tests."""

    def __init__(self):
        self.mounts = set()

    def read_mount_points(self):
        return self.mounts

    @staticmethod
    def inspect_directory(fd, path):
        info = os.fstat(fd)
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise ValueError("Unsafe directory: " + path)
        return info

    @contextmanager
    def open_directory(self, path):
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            self.inspect_directory(fd, path)
            yield fd, False
        finally:
            os.close(fd)


@unittest.skipUnless(os.name == "posix", "requires POSIX directory descriptors")
class MinicondaQuarantineTests(unittest.TestCase):
    def setUp(self):
        self.module = load_module()
        previous_umask = os.umask(0o022)
        self.addCleanup(os.umask, previous_umask)
        if not hasattr(os, "listxattr"):
            # The production helper runs on Linux. Model an ACL-free filesystem on macOS.
            xattr_patch = mock.patch.object(os, "listxattr", return_value=[], create=True)
            xattr_patch.start()
            self.addCleanup(xattr_patch.stop)
        uid_patch = mock.patch.object(self.module, "ROOT_UID", os.getuid())
        uid_patch.start()
        self.addCleanup(uid_patch.stop)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name) / "base"
        self.base.mkdir(mode=0o755)
        self.base.chmod(0o755)
        self.protection = TestProtection()
        self.transaction = self.module.MinicondaTransaction(str(self.base), self.protection)
        self.base_fd = os.open(self.base, self.module.FLAGS)
        self.addCleanup(os.close, self.base_fd)
        if not sys.platform.startswith("linux"):
            def rename(source_fd, source, destination_fd, destination):
                if self.module.exists(destination_fd, destination):
                    raise FileExistsError(destination)
                os.rename(source, destination, src_dir_fd=source_fd, dst_dir_fd=destination_fd)
            rename_patch = mock.patch.object(self.module, "rename_no_replace", rename)
            rename_patch.start()
            self.addCleanup(rename_patch.stop)
        self.bootstraps = 0

    @property
    def prefix(self):
        return self.base / "miniconda"

    @property
    def cache(self):
        return self.prefix / "pkgs"

    @property
    def state(self):
        return self.base / ".miniconda-state"

    def make_prefix(self, cache=True):
        self.prefix.mkdir(mode=0o755)
        (self.prefix / "bin").mkdir(mode=0o755)
        executable = self.prefix / "bin/conda"
        executable.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        executable.chmod(0o755)
        if cache:
            self.cache.mkdir(mode=0o755)
            (self.cache / "dangling").symlink_to("missing")

    def bootstrap(self, installer, lock_fd):
        self.assertEqual(installer, "fixture")
        self.assert_locked(lock_fd)
        self.bootstraps += 1
        self.make_prefix()

    def assert_locked(self, lock_fd):
        self.assertTrue(stat.S_ISDIR(os.fstat(lock_fd).st_mode))
        code = (
            "import fcntl, os, sys\n"
            "fd = os.open(sys.argv[1], os.O_RDONLY | os.O_DIRECTORY)\n"
            "try: fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
            "except BlockingIOError: sys.exit(0)\n"
            "sys.exit(1)\n"
        )
        result = subprocess.run([sys.executable, "-B", "-c", code, str(self.state)], check=False)
        self.assertEqual(result.returncode, 0, "transaction lock was not held")

    def check(self, lock_fd):
        self.assert_locked(lock_fd)
        return self.prefix.is_dir() and not self.cache.exists()

    def ensure(self, installer=None, bootstrap=None, check=None):
        with self.transaction.state(self.base_fd) as state_fd:
            self.transaction.ensure(self.base_fd, state_fd, installer, bootstrap or self.bootstrap,
                                    check or self.check, state_fd)

    def authorize(self):
        pair = self.transaction.pair(self.base_fd)
        with self.transaction.state(self.base_fd) as state_fd:
            self.transaction.authorize(self.base_fd, state_fd, *self.arguments(pair))
        return self.module.identity(pair)

    @staticmethod
    def arguments(pair):
        return (pair["snapshot"]["prefix_all"], pair["snapshot"]["pkgs"],
                str(pair["cache"]["device"]), str(pair["cache"]["inode"]))

    def record(self):
        return json.loads((self.state / "transaction.json").read_text(encoding="utf-8"))

    def test_fresh_quarantine_is_retained_and_reused(self):
        self.ensure("fixture")
        record = self.record()
        self.assertEqual(record["phase"], "complete")
        quarantine = self.state / "quarantine" / record["token"]
        self.assertTrue((quarantine / "dangling").is_symlink())
        self.assertFalse(self.cache.exists())
        self.assertEqual(stat.S_IMODE((self.state / "quarantine").stat().st_mode), 0o700)
        # A safe change to the prefix must be checked, without moving anything again.
        (self.prefix / "new-file").write_text("safe", encoding="utf-8")
        self.ensure()
        self.assertEqual(self.bootstraps, 1)
        self.assertTrue((quarantine / "dangling").is_symlink())
        self.assertEqual(self.record()["token"], record["token"])

    def test_fresh_without_cache(self):
        def bootstrap(_, lock_fd):
            self.assert_locked(lock_fd)
            self.make_prefix(cache=False)
        self.ensure("fixture", bootstrap=bootstrap)
        self.assertIsNone(self.record()["after"]["cache"])
        self.ensure()

    def test_adoption_requires_explicit_current_protected_record(self):
        self.make_prefix()
        original = self.transaction.pair(self.base_fd)
        with self.assertRaises(ValueError):
            self.ensure()
        with self.transaction.state(self.base_fd) as state_fd:
            with self.assertRaises(ValueError):
                self.transaction.authorize(self.base_fd, state_fd, "0" * 64, *self.arguments(original)[1:])
        digest = self.authorize()
        self.assertEqual(digest, self.module.identity(original))
        self.ensure()
        self.assertEqual(self.record()["kind"], "adopted")
        self.assertEqual(self.bootstraps, 0)
        self.assertTrue((self.state / "quarantine" / self.record()["token"] / "dangling").is_symlink())

    def test_changed_identity_and_unsafe_record_fail_closed(self):
        self.make_prefix()
        self.authorize()
        (self.cache / "changed").write_text("keep", encoding="utf-8")
        self.cache.chmod(0o700)
        with self.assertRaises(ValueError):
            self.ensure()
        self.assertTrue((self.cache / "changed").exists())
        record = self.state / "adoption.json"
        record.chmod(0o644)
        with self.assertRaises(ValueError):
            self.ensure()
        record.unlink()
        record.symlink_to(self.prefix / "bin/conda")
        with self.assertRaises(OSError):
            self.ensure()
        self.assertTrue(self.cache.is_dir())

    def test_nested_changes_in_prefix_and_cache_invalidate_adoption(self):
        self.make_prefix()
        nested = self.cache / "nested"
        nested.mkdir()
        file = nested / "package"
        file.write_text("data", encoding="utf-8")
        self.authorize()
        file.chmod(0o600)
        with self.assertRaises(ValueError):
            self.ensure()
        self.assertTrue(file.exists())
        self.assertFalse((self.state / "transaction.json").exists())

    def test_nested_prefix_change_invalidates_adoption(self):
        self.make_prefix()
        self.authorize()
        (self.prefix / "bin/conda").chmod(0o644)
        with self.assertRaises(ValueError):
            self.ensure()
        self.assertTrue(self.cache.is_dir())

    def test_scan_does_not_follow_links_and_rejects_directory_changes(self):
        self.make_prefix()
        outside = Path(self.temp.name) / "outside"
        outside.mkdir()
        (self.cache / "external").symlink_to(outside, target_is_directory=True)
        before = self.transaction.pair(self.base_fd)
        (outside / "new").write_text("external", encoding="utf-8")
        self.assertEqual(self.transaction.pair(self.base_fd), before)
        original_listdir = os.listdir
        cache_inode = self.cache.stat().st_ino

        def change_directory(fd):
            names = original_listdir(fd)
            if os.fstat(fd).st_ino == cache_inode:
                self.cache.chmod(0o700)
            return names

        with mock.patch.object(self.module.os, "listdir", side_effect=change_directory), self.assertRaises(ValueError):
            self.transaction.pair(self.base_fd)

    def test_scan_rejects_unsafe_nested_modes(self):
        self.make_prefix()
        nested = self.cache / "nested"
        nested.mkdir()
        file = nested / "package"
        file.write_text("keep", encoding="utf-8")
        for target, mode in ((nested, 0o777), (file, 0o666)):
            with self.subTest(target=target.name, mode=oct(mode)):
                original = stat.S_IMODE(target.stat().st_mode)
                target.chmod(mode)
                try:
                    with self.assertRaises(ValueError):
                        self.transaction.pair(self.base_fd)
                finally:
                    target.chmod(original)

    def test_scan_rejects_nested_foreign_uid_link_count_and_set_id(self):
        self.make_prefix()
        file = self.cache / "package"
        file.write_text("keep", encoding="utf-8")
        original_stat = os.stat
        fields = ("st_dev", "st_ino", "st_mode", "st_uid", "st_gid", "st_nlink", "st_size",
                  "st_mtime_ns", "st_ctime_ns", "st_rdev")

        for name, field, mask in (("package", "st_uid", 1), ("dangling", "st_uid", 1),
                                  ("dangling", "st_nlink", 1), ("package", "st_mode", stat.S_ISUID),
                                  ("package", "st_mode", stat.S_ISGID)):
            def changed_stat(path, *args, **kwargs):
                info = original_stat(path, *args, **kwargs)
                if path == name and kwargs.get("follow_symlinks") is False:
                    values = {key: getattr(info, key) for key in fields}
                    values[field] = values[field] | mask if field == "st_mode" else values[field] + mask
                    return SimpleNamespace(**values)
                return info

            with self.subTest(name=name, field=field, mask=mask), \
                 mock.patch.object(self.module.os, "stat", side_effect=changed_stat), self.assertRaises(ValueError):
                self.transaction.pair(self.base_fd)

    def test_scan_rejects_default_acl_on_nested_directory(self):
        self.make_prefix()
        nested = self.cache / "nested"
        nested.mkdir()
        inode = nested.stat().st_ino
        listxattr = os.listxattr

        def attributes(fd):
            if os.fstat(fd).st_ino == inode:
                return ["system.posix_acl_default"]
            return listxattr(fd)

        with mock.patch.object(self.module.os, "listxattr", side_effect=attributes), self.assertRaises(ValueError):
            self.transaction.pair(self.base_fd)

    def test_scan_hardlinks_are_confined_to_each_side_of_cache_boundary(self):
        self.make_prefix()
        file = self.cache / "package"
        file.write_text("keep", encoding="utf-8")
        internal = self.cache / "linked"
        os.link(file, internal)
        self.transaction.pair(self.base_fd)
        outside = Path(self.temp.name) / "outside"
        os.link(file, outside)
        with self.assertRaises(ValueError):
            self.transaction.pair(self.base_fd)
        outside.unlink()
        cross = self.prefix / "bin" / "cross"
        os.link(file, cross)
        with self.assertRaises(ValueError):
            self.transaction.pair(self.base_fd)
        cross.unlink()
        self.authorize()
        self.ensure()
        quarantine = self.state / "quarantine" / self.record()["token"]
        self.assertEqual((quarantine / "package").stat().st_ino, (quarantine / "linked").stat().st_ino)

    def test_unsafe_cache_change_is_restored_without_executing(self):
        self.make_prefix()
        file = self.cache / "package"
        file.write_text("keep", encoding="utf-8")
        self.authorize()
        rename = self.module.rename_no_replace

        def race(source_fd, source, destination_fd, destination):
            if source == self.module.CACHE:
                file.chmod(0o666)
            return rename(source_fd, source, destination_fd, destination)

        with mock.patch.object(self.module, "rename_no_replace", side_effect=race), self.assertRaises(ValueError):
            self.ensure(check=lambda _: False)
        self.assertEqual(stat.S_IMODE(file.stat().st_mode), 0o666)
        self.assertEqual(self.record()["phase"], "review-required")
        self.assertEqual(self.record()["review"]["reason"], "cache-scan-unavailable")
        with self.assertRaises(ValueError):
            self.ensure(check=lambda _: self.fail("unsafe data must not be executed"))

    def test_authorization_rejects_wrong_hashes_and_cache_identity(self):
        self.make_prefix()
        arguments = self.arguments(self.transaction.pair(self.base_fd))
        with self.transaction.state(self.base_fd) as state_fd:
            for index, value in enumerate(("0" * 64, "0" * 64, "0", "0")):
                candidate = list(arguments)
                candidate[index] = value
                with self.subTest(index=index), self.assertRaises(ValueError):
                    self.transaction.authorize(self.base_fd, state_fd, *candidate)
        self.assertFalse((self.state / "adoption.json").exists())

    def test_metadata_framing_matches_investigation(self):
        rows = [
            (b"", (1, 2, stat.S_IFDIR | 0o755, 0, 0, 4, 4096, 10, 20, 0), b""),
            (b"bin", (1, 3, stat.S_IFDIR | 0o755, 0, 0, 2, 4096, 11, 21, 0), b""),
            (b"bin/tool", (1, 4, stat.S_IFREG | 0o755, 0, 0, 1, 42, 12, 22, 0), b""),
            (b"bin/tool-link", (1, 5, stat.S_IFLNK | 0o777, 0, 0, 1, 4, 13, 23, 0), b"tool"),
            (b"pkgs", (1, 6, stat.S_IFDIR | 0o755, 0, 0, 2, 4096, 14, 24, 0), b""),
            (b"pkgs/pkg", (1, 7, stat.S_IFREG | 0o644, 0, 0, 1, 7, 15, 25, 0), b""),
        ]
        all_rows, without_cache, cache = (hashlib.sha256() for _ in range(3))
        for rel, fields, link in rows:
            info = dict(zip(self.module.FIELDS, fields))
            self.module.add_row(all_rows, rel, info, link)
            self.module.add_row(cache if rel == b"pkgs" or rel.startswith(b"pkgs/") else without_cache,
                                rel, info, link)
        self.assertEqual(all_rows.hexdigest(), "7d82e6c55db0747864998035cd1210233cea6e3a7e72360306cdbff736a0f145")
        self.assertEqual(without_cache.hexdigest(), "6acf329129d3cb05c4a9412eaca835b6001036e51c1d3bc409f04553770dd66b")
        self.assertEqual(cache.hexdigest(), "abdefb7835c70b6d8066152e6666a10a8b807b14539b2ec206048dac24530953")

    def test_unsafe_paths_and_mounts_are_never_moved(self):
        self.make_prefix()
        external = Path(self.temp.name) / "external"
        self.cache.rename(external)
        self.cache.symlink_to(external, target_is_directory=True)
        with self.assertRaises((OSError, ValueError)):
            self.authorize()
        self.assertTrue((external / "dangling").is_symlink())
        self.cache.unlink()
        external.rename(self.cache)
        self.protection.mounts.add(str(self.cache / "bind"))
        with self.assertRaises(ValueError):
            self.authorize()
        self.protection.mounts.clear()
        self.prefix.chmod(0o777)
        with self.assertRaises(ValueError):
            self.authorize()
        self.assertTrue(self.cache.is_dir())

    def test_validation_failure_restores_exact_cache_without_deleting(self):
        self.make_prefix()
        inode = self.cache.stat().st_ino
        self.authorize()
        with self.assertRaises(ValueError):
            self.ensure(check=lambda _: False)
        # The initial check also fails, then the post-move check triggers restoration.
        self.assertEqual(self.cache.stat().st_ino, inode)
        self.assertTrue((self.cache / "dangling").is_symlink())
        self.assertEqual(self.record()["phase"], "restored")
        with self.assertRaises(ValueError):
            self.ensure()

    def test_checker_exception_restores_exact_cache(self):
        def failed_check(_):
            raise OSError("checker unavailable")
        with self.assertRaises(ValueError):
            self.ensure("fixture", check=failed_check)
        self.assertTrue((self.cache / "dangling").is_symlink())
        self.assertEqual(self.record()["phase"], "restored")

    def test_unrecorded_rename_after_crash_is_not_reversed(self):
        self.make_prefix()
        self.authorize()
        before = self.transaction.pair(self.base_fd)
        token = "1" * 32
        with self.transaction.state(self.base_fd) as state_fd:
            self.module.write_record(state_fd, "transaction.json",
                                     {"kind": "adopted", "phase": "prepared", "token": token, "before": before})
            with self.transaction.quarantine(state_fd) as quarantine_fd:
                self.transaction.move(self.base_fd, quarantine_fd, token, before)
        with self.assertRaises((OSError, ValueError)):
            self.ensure()
        self.assertFalse(self.cache.exists())
        self.assertTrue((self.state / "quarantine" / token / "dangling").is_symlink())

    def test_move_resumes_after_sync_or_record_failure(self):
        for failure in ("sync", "record"):
            with self.subTest(failure=failure):
                if failure == "record":
                    # Use a separate fixture for each interrupted transaction.
                    self.base = Path(self.temp.name) / "second"
                    self.base.mkdir(mode=0o755)
                    self.base_fd = os.open(self.base, self.module.FLAGS)
                    self.addCleanup(os.close, self.base_fd)
                    self.transaction = self.module.MinicondaTransaction(str(self.base), self.protection)
                self.make_prefix()
                self.authorize()
                write_record = self.module.write_record

                def interrupted_record(fd, name, data):
                    if data.get("phase") == "quarantined":
                        raise OSError("record failure")
                    return write_record(fd, name, data)

                patch = (mock.patch.object(self.transaction, "sync_move", side_effect=OSError("sync failure"))
                         if failure == "sync" else mock.patch.object(self.module, "write_record",
                                                                    side_effect=interrupted_record))
                with patch, self.assertRaises(OSError):
                    self.ensure()
                record = self.record()
                self.assertEqual(record["phase"], "moving")
                self.assertFalse(self.cache.exists())
                self.assertTrue((self.state / "quarantine" / record["token"] / "dangling").is_symlink())
                self.ensure()
                self.assertEqual(self.record()["phase"], "complete")

    def test_restore_resumes_after_sync_or_record_failure(self):
        for failure in ("sync", "record"):
            with self.subTest(failure=failure):
                if failure == "record":
                    self.base = Path(self.temp.name) / "second"
                    self.base.mkdir(mode=0o755)
                    self.base_fd = os.open(self.base, self.module.FLAGS)
                    self.addCleanup(os.close, self.base_fd)
                    self.transaction = self.module.MinicondaTransaction(str(self.base), self.protection)
                self.make_prefix()
                self.authorize()
                sync_move = self.transaction.sync_move
                write_record = self.module.write_record

                def interrupted_sync(base_fd, quarantine_fd):
                    if self.cache.is_dir():
                        raise OSError("restore sync failure")
                    return sync_move(base_fd, quarantine_fd)

                def interrupted_record(fd, name, data):
                    if data.get("phase") == "restored":
                        raise OSError("restore record failure")
                    return write_record(fd, name, data)

                patch = (mock.patch.object(self.transaction, "sync_move", side_effect=interrupted_sync)
                         if failure == "sync" else mock.patch.object(self.module, "write_record",
                                                                    side_effect=interrupted_record))
                with patch, self.assertRaises(OSError):
                    self.ensure(check=lambda _: False)
                self.assertEqual(self.record()["phase"], "restoring")
                self.assertTrue((self.cache / "dangling").is_symlink())
                with self.assertRaises(ValueError):
                    self.ensure()
                self.assertEqual(self.record()["phase"], "restored")
                self.assertTrue((self.cache / "dangling").is_symlink())

    def test_changed_nested_quarantine_during_interruption_is_restored_for_review(self):
        self.make_prefix()
        nested = self.cache / "nested"
        nested.mkdir()
        file = nested / "package"
        file.write_text("keep", encoding="utf-8")
        self.authorize()
        with mock.patch.object(self.transaction, "sync_move", side_effect=OSError("sync")), self.assertRaises(OSError):
            self.ensure()
        quarantine = self.state / "quarantine" / self.record()["token"]
        (quarantine / "nested/package").chmod(0o600)
        with self.assertRaises(ValueError):
            self.ensure()
        self.assertTrue((self.cache / "nested/package").is_file())
        self.assertFalse(quarantine.exists())
        self.assertEqual(self.record()["phase"], "review-required")
        self.assertEqual(self.record()["review"]["reason"], "cache-contents-changed")
        with self.assertRaises(ValueError):
            self.ensure(check=lambda _: self.fail("review data must not be checked or executed"))

    def prepare_rename_race(self):
        self.make_prefix()
        nested = self.cache / "nested"
        nested.mkdir()
        (nested / "package").write_text("keep", encoding="utf-8")
        self.authorize()
        rename = self.module.rename_no_replace

        def race(source_fd, source, destination_fd, destination):
            if source == self.module.CACHE:
                (self.cache / "nested/package").chmod(0o600)
            return rename(source_fd, source, destination_fd, destination)

        return race

    def test_rename_race_restores_changed_cache_and_requires_review(self):
        race = self.prepare_rename_race()
        checked = []

        def check(_):
            checked.append(self.cache.exists())
            return False

        with mock.patch.object(self.module, "rename_no_replace", side_effect=race), self.assertRaises(ValueError):
            self.ensure(check=check)
        self.assertEqual(checked, [True])
        self.assertEqual((self.cache / "nested/package").read_text(encoding="utf-8"), "keep")
        self.assertEqual(self.record()["phase"], "review-required")
        self.assertEqual(self.record()["review"]["reason"], "cache-contents-changed")
        with self.assertRaises(ValueError):
            self.ensure(check=lambda _: self.fail("review data must not be checked or executed"))

    def test_review_intent_and_restore_interruptions_resume_safely(self):
        for failure in ("intent", "sync", "record"):
            with self.subTest(failure=failure):
                if failure != "intent":
                    self.base = Path(self.temp.name) / failure
                    self.base.mkdir(mode=0o755)
                    self.base_fd = os.open(self.base, self.module.FLAGS)
                    self.addCleanup(os.close, self.base_fd)
                    self.transaction = self.module.MinicondaTransaction(str(self.base), self.protection)
                race = self.prepare_rename_race()
                write_record = self.module.write_record
                sync_move = self.transaction.sync_move

                def interrupted_record(fd, name, data):
                    if ((failure == "intent" and data.get("phase") == "review-restoring")
                            or (failure == "record" and data.get("phase") == "review-required")):
                        raise OSError("journal failure")
                    return write_record(fd, name, data)

                def interrupted_sync(base_fd, quarantine_fd):
                    if failure == "sync" and self.cache.is_dir():
                        raise OSError("restore sync failure")
                    return sync_move(base_fd, quarantine_fd)

                with mock.patch.object(self.module, "rename_no_replace", side_effect=race), \
                     mock.patch.object(self.module, "write_record", side_effect=interrupted_record), \
                     mock.patch.object(self.transaction, "sync_move", side_effect=interrupted_sync), \
                     self.assertRaises(OSError):
                    self.ensure(check=lambda _: False)
                record = self.record()
                quarantine = self.state / "quarantine" / record["token"]
                if failure == "intent":
                    self.assertEqual(record["phase"], "moving")
                    self.assertTrue((quarantine / "nested/package").is_file())
                    self.assertFalse(self.cache.exists())
                else:
                    self.assertEqual(record["phase"], "review-restoring")
                    self.assertTrue((self.cache / "nested/package").is_file())
                    self.assertFalse(quarantine.exists())
                with self.assertRaises(ValueError):
                    self.ensure(check=lambda _: self.fail("review data must not be checked or executed"))
                self.assertEqual(self.record()["phase"], "review-required")
                self.assertTrue((self.cache / "nested/package").is_file())

    def test_review_never_overwrites_original_or_moves_a_different_directory(self):
        self.make_prefix()
        self.authorize()
        rename = self.module.rename_no_replace

        def race(source_fd, source, destination_fd, destination):
            result = rename(source_fd, source, destination_fd, destination)
            if source == self.module.CACHE:
                self.cache.mkdir()
                (self.cache / "original").write_text("keep", encoding="utf-8")
            return result

        with mock.patch.object(self.module, "rename_no_replace", side_effect=race), self.assertRaises(ValueError):
            self.ensure(check=lambda _: False)
        record = self.record()
        self.assertEqual(record["phase"], "review-required")
        self.assertEqual(record["reason"], "location-prefix-or-identity-mismatch")
        self.assertTrue((self.cache / "original").is_file())
        self.assertTrue((self.state / "quarantine" / record["token"] / "dangling").is_symlink())

    def test_review_rejects_replaced_quarantine_root(self):
        self.make_prefix()
        self.authorize()
        with mock.patch.object(self.transaction, "sync_move", side_effect=OSError("sync")), self.assertRaises(OSError):
            self.ensure(check=lambda _: False)
        record = self.record()
        quarantine = self.state / "quarantine" / record["token"]
        held = quarantine.with_name("held")
        quarantine.rename(held)
        quarantine.mkdir()
        (quarantine / "replacement").write_text("keep", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.ensure(check=lambda _: self.fail("untrusted data must not be checked"))
        self.assertEqual(self.record()["phase"], "review-required")
        self.assertTrue((held / "dangling").is_symlink())
        self.assertTrue((quarantine / "replacement").is_file())
        self.assertFalse(self.cache.exists())

    def test_review_restores_cache_with_changed_root_metadata(self):
        self.make_prefix()
        self.authorize()
        rename = self.module.rename_no_replace

        def race(source_fd, source, destination_fd, destination):
            if source == self.module.CACHE:
                (self.cache / "new-entry").mkdir()
            return rename(source_fd, source, destination_fd, destination)

        with mock.patch.object(self.module, "rename_no_replace", side_effect=race), self.assertRaises(ValueError):
            self.ensure(check=lambda _: False)
        self.assertEqual(self.record()["phase"], "review-required")
        self.assertTrue((self.cache / "new-entry").is_dir())

    def test_review_restore_rejects_mount_after_intent(self):
        race = self.prepare_rename_race()
        with mock.patch.object(self.module, "rename_no_replace", side_effect=race), \
             mock.patch.object(self.transaction, "review_restore", side_effect=OSError("interrupted")), \
             self.assertRaises(OSError):
            self.ensure(check=lambda _: False)
        record = self.record()
        quarantine = self.state / "quarantine" / record["token"]
        self.protection.mounts.add(str(quarantine / "nested" / "bind"))
        with self.assertRaises(ValueError):
            self.ensure(check=lambda _: self.fail("untrusted data must not be checked"))
        self.assertEqual(self.record()["phase"], "review-restoring")
        self.assertTrue((quarantine / "nested/package").is_file())
        self.assertFalse(self.cache.exists())
        self.protection.mounts.clear()
        with self.assertRaises(ValueError):
            self.ensure(check=lambda _: self.fail("review data must not be checked"))
        self.assertEqual(self.record()["phase"], "review-required")
        self.assertTrue((self.cache / "nested/package").is_file())

    def test_changed_cache_during_quarantined_or_restoring_requires_review(self):
        for phase in ("quarantined", "restoring", "after-restore"):
            with self.subTest(phase=phase):
                if phase != "quarantined":
                    self.base = Path(self.temp.name) / phase
                    self.base.mkdir(mode=0o755)
                    self.base_fd = os.open(self.base, self.module.FLAGS)
                    self.addCleanup(os.close, self.base_fd)
                    self.transaction = self.module.MinicondaTransaction(str(self.base), self.protection)
                self.make_prefix()
                nested = self.cache / "nested"
                nested.mkdir()
                (nested / "package").write_text("keep", encoding="utf-8")
                self.authorize()
                write_record = self.module.write_record
                sync_move = self.transaction.sync_move

                def interrupted_record(fd, name, data):
                    result = write_record(fd, name, data)
                    if data.get("phase") == phase:
                        raise OSError("interrupted journal")
                    return result

                def interrupted_sync(base_fd, quarantine_fd):
                    if phase == "after-restore" and self.cache.is_dir():
                        raise OSError("interrupted restore sync")
                    return sync_move(base_fd, quarantine_fd)

                with mock.patch.object(self.module, "write_record", side_effect=interrupted_record), \
                     mock.patch.object(self.transaction, "sync_move", side_effect=interrupted_sync), \
                     self.assertRaises(OSError):
                    self.ensure(check=lambda _: False)
                record = self.record()
                self.assertEqual(record["phase"], "quarantined" if phase == "quarantined" else "restoring")
                cache = (self.cache if phase == "after-restore" else
                         self.state / "quarantine" / record["token"])
                (cache / "nested/package").chmod(0o600)
                with self.assertRaises(ValueError):
                    self.ensure(check=lambda _: self.fail("changed data must not be checked or executed"))
                self.assertEqual(self.record()["phase"], "review-required")
                self.assertEqual(self.record()["review"]["reason"], "cache-contents-changed")
                self.assertEqual((self.cache / "nested/package").read_text(encoding="utf-8"), "keep")

    def test_review_stops_if_unrelated_prefix_changed(self):
        self.make_prefix()
        self.authorize()
        rename = self.module.rename_no_replace

        def race(source_fd, source, destination_fd, destination):
            if source == self.module.CACHE:
                (self.prefix / "bin/conda").chmod(0o644)
            return rename(source_fd, source, destination_fd, destination)

        with mock.patch.object(self.module, "rename_no_replace", side_effect=race), self.assertRaises(ValueError):
            self.ensure(check=lambda _: False)
        record = self.record()
        self.assertEqual(record["phase"], "review-required")
        self.assertFalse(self.cache.exists())
        self.assertTrue((self.state / "quarantine" / record["token"] / "dangling").is_symlink())

    def test_interrupted_bootstrap_and_changed_quarantine_require_review(self):
        def failed_bootstrap(_, lock_fd):
            self.make_prefix()
            raise ValueError("interrupted")
        with self.assertRaises(ValueError):
            self.ensure("fixture", bootstrap=failed_bootstrap)
        self.assertTrue(self.cache.is_dir())
        with self.assertRaises(ValueError):
            self.ensure("fixture")
        self.assertEqual(self.record()["phase"], "bootstrap")

    def test_changed_quarantine_is_not_restored_or_removed(self):
        self.ensure("fixture")
        record = self.record()
        quarantine = self.state / "quarantine" / record["token"]
        (quarantine / "changed").write_text("keep", encoding="utf-8")
        quarantine.chmod(0o700)
        with self.assertRaises(ValueError):
            self.ensure()
        self.assertTrue((quarantine / "changed").exists())
        self.assertFalse(self.cache.exists())

    def test_identity_output_includes_read_only_metadata(self):
        self.make_prefix()
        before = self.transaction.pair(self.base_fd)
        output = io.StringIO()
        with mock.patch.object(self.module, "BASE", str(self.base)), \
             mock.patch.object(self.module, "load_protection", return_value=self.protection), \
             mock.patch.object(self.module.os, "geteuid", return_value=0), \
             mock.patch.object(self.module.os, "umask", return_value=0), \
             mock.patch.object(sys, "argv", ["miniconda-quarantine.py", "identity"]), redirect_stdout(output):
            self.module.main()
        metadata = {name: self.module.display_info(before[name]) for name in ("prefix", "cache")}
        self.assertEqual(json.loads(output.getvalue()),
                         {"identity": self.module.identity(before), "pair": before, "metadata": metadata})
        self.assertFalse(self.state.exists())

    @unittest.skipUnless(sys.platform.startswith("linux") and os.geteuid() == 0 and Path("/root").is_dir(),
                         "requires Linux root and a protected /root")
    def test_real_checker_accepts_only_after_quarantine(self):
        protection = SimpleNamespace(**runpy.run_path(str(HELPERS / "repair-protected-directories.py")))
        with tempfile.TemporaryDirectory(dir="/root") as temp:
            base = Path(temp)
            prefix = base / "miniconda"
            prefix.mkdir(mode=0o755)
            cache = prefix / "pkgs"
            cache.mkdir(mode=0o755)
            (cache / "dangling").symlink_to("missing")
            (prefix / "conda").write_text("protected", encoding="utf-8")
            (prefix / "conda").chmod(0o644)
            checker = ["/usr/bin/python3", "-I", "-B", str(HELPERS / "check-build-toolcache.py"), str(prefix)]

            def check(lock_fd):
                return subprocess.run(checker, pass_fds=(lock_fd,), capture_output=True, check=False).returncode == 0

            self.assertNotEqual(subprocess.run(checker, capture_output=True, check=False).returncode, 0)
            transaction = self.module.MinicondaTransaction(str(base), protection)
            with protection.open_directory(str(base)) as (base_fd, _):
                with transaction.state(base_fd) as state_fd:
                    pair = transaction.pair(base_fd)
                    transaction.authorize(base_fd, state_fd, *self.arguments(pair))
                    transaction.ensure(base_fd, state_fd, None, lambda *_: self.fail("unexpected bootstrap"),
                                       check, state_fd)
            self.assertEqual(subprocess.run(checker, capture_output=True, check=False).returncode, 0)


if __name__ == "__main__":
    unittest.main()
