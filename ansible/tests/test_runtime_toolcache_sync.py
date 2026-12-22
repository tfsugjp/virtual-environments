"""Exercise the runtime synchronizer using private temporary directories."""

import importlib.util
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest import mock


SCRIPT = Path(__file__).resolve().parents[2] / "images/ubuntu/scripts/helpers/sync-runner-toolcache.py"
SPEC = importlib.util.spec_from_file_location("runtime_toolcache_sync", SCRIPT)
SYNC = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(SYNC)


class LinuxDirectoryModes:
    """Emulate Linux directory special bits on macOS, which strips them."""

    def __init__(self, runtime):
        self.bits = {SYNC.identity(runtime.stat()): stat.S_ISGID}

    def __getattr__(self, name):
        return getattr(os, name)

    def mkdir(self, path, mode=0o777, *, dir_fd=None):
        os.mkdir(path, mode, dir_fd=dir_fd)
        info = os.stat(path, dir_fd=dir_fd, follow_symlinks=False)
        self.bits[SYNC.identity(info)] = mode & (stat.S_ISGID | stat.S_ISVTX)

    def fstat(self, fd):
        info = os.fstat(fd)
        bits = self.bits.get(SYNC.identity(info), 0) if stat.S_ISDIR(info.st_mode) else 0
        if bits:
            return os.stat_result((info.st_mode | bits, *info[1:]))
        return info

    def directory_mode(self, path):
        info = path.stat()
        return info.st_mode | self.bits.get(SYNC.identity(info), 0)


class RuntimeToolcacheSync(unittest.TestCase):
    def setUp(self):
        old_umask = os.umask(0o022)
        self.addCleanup(os.umask, old_umask)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.source = self.root / "protected"
        self.runtime = self.root / "runtime"
        self.source.mkdir(mode=0o755)
        self.runtime.mkdir(mode=0o2770)
        self.runtime.chmod(0o2770)
        self.fs = LinuxDirectoryModes(self.runtime) if sys.platform == "darwin" else os

    def directory_mode(self, path):
        return self.fs.directory_mode(path) if sys.platform == "darwin" else path.stat().st_mode

    def sync(self, layout="toolcache", identity_file=None, source=None, runtime=None):
        # Fixtures belong to the test user. Production requires root ownership.
        with mock.patch.object(SYNC, "os", self.fs):
            return SYNC.sync_tree(str(source or self.source), str(runtime or self.runtime),
                                  os.geteuid(), os.geteuid(), layout, identity_file)

    def version(self, tool="Node", version="20.1.0"):
        version_dir = self.source / tool / version
        binary = version_dir / "x64" / "bin" / "tool"
        binary.parent.mkdir(parents=True)
        binary.write_text("protected")
        (version_dir / "x64.complete").touch()
        return binary

    def test_publishes_versions_without_linking_source(self):
        binary = self.version()
        binary.chmod(0o4755)
        os.link(binary, binary.with_name("tool-copy"))
        binary.with_name("tool-link").symlink_to("tool")
        binary.with_name("script").write_text(f"#!{self.source}/Node/20.1.0/x64/bin/tool\n"
                                              f"{self.source}/unchanged\n")
        binary.with_name("script").chmod(0o755)

        counts = self.sync()
        copied = self.runtime / binary.relative_to(self.source)
        self.assertEqual(counts, {"published": 1, "existing": 0})
        self.assertEqual(copied.read_text(), "protected")
        self.assertNotEqual(SYNC.identity(copied.stat()), SYNC.identity(binary.stat()))
        self.assertNotEqual(SYNC.identity(copied.stat()), SYNC.identity(copied.with_name("tool-copy").stat()))
        self.assertEqual(stat.S_IMODE(copied.stat().st_mode), 0o775)
        self.assertEqual(os.readlink(copied.with_name("tool-link")), "tool")
        self.assertEqual(copied.with_name("script").read_text(),
                         f"#!{self.runtime}/Node/20.1.0/x64/bin/tool\n{self.source}/unchanged\n")
        self.assertTrue(self.directory_mode(copied.parent) & stat.S_ISGID)
        self.assertEqual(copied.parent.stat().st_gid, self.runtime.stat().st_gid)
        self.assertEqual(copied.parent.stat().st_mode & 0o070, 0o070)

    def test_existing_version_is_skipped_as_a_unit(self):
        binary = self.version()
        old = self.runtime / "Node" / "20.1.0"
        (old / "x64" / "bin").mkdir(parents=True)
        (old / "x64" / "bin" / "tool").write_text("runner version")
        (old / "x64.complete").touch()
        old.chmod(0o755)
        (binary.parent / "new-file").write_text("must not be merged")
        self.version(version="22.0.0")

        counts = self.sync()
        self.assertEqual(counts, {"published": 1, "existing": 1})
        self.assertEqual((old / "x64" / "bin" / "tool").read_text(), "runner version")
        self.assertFalse((old / "x64" / "bin" / "new-file").exists())
        self.assertEqual(stat.S_IMODE(old.stat().st_mode), 0o755)
        self.assertTrue((self.runtime / "Node" / "22.0.0" / "x64.complete").is_file())
        self.assertEqual(self.sync(), {"published": 0, "existing": 2})

    def test_incomplete_existing_version_fails_without_merging(self):
        self.version()
        version = self.runtime / "Node" / "20.1.0"
        (version / "x64").mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, "incomplete or conflicting"):
            self.sync()
        self.assertEqual(list((version / "x64").iterdir()), [])
        self.assertFalse((version / "x64.complete").exists())
        self.assertFalse(list(self.runtime.glob(".runner-sync-*")))

    def test_incomplete_source_and_unsafe_source_fail_before_publication(self):
        binary = self.version()
        (binary.parents[2] / "x64.complete").unlink()
        with self.assertRaisesRegex(ValueError, "Incomplete protected tool version"):
            self.sync()
        self.assertFalse((self.runtime / "Node" / "20.1.0").exists())
        (binary.parents[2] / "x64.complete").touch()
        binary.chmod(0o664)
        with self.assertRaisesRegex(ValueError, "Writable protected source"):
            self.sync()
        self.assertEqual(list(self.runtime.iterdir()), [])

    def test_rejects_source_symlinks_that_escape(self):
        link = self.source / "unsafe"
        for target in ("../outside", str(self.root / "outside")):
            with self.subTest(target=target):
                link.symlink_to(target)
                try:
                    with self.assertRaisesRegex(ValueError, "source symlink|Source symlink"):
                        self.sync(layout="snapshot")
                    self.assertEqual(list(self.runtime.iterdir()), [])
                finally:
                    link.unlink()

    def test_only_packaged_java_link_may_point_outside_cache(self):
        java = self.source / "Java_Temurin-Hotspot_jdk" / "21.0.5-11"
        java.mkdir(parents=True)
        target = "/usr/lib/jvm/temurin-21-jdk-amd64"
        (java / "x64").symlink_to(target, target_is_directory=True)
        (java / "x64.complete").touch()
        with mock.patch.object(SYNC, "validate_jdk_target") as validate:
            self.sync()
            validate.assert_called_with(target, os.geteuid())
        self.assertEqual(os.readlink(self.runtime / (java / "x64").relative_to(self.source)), target)
        self.assertEqual(self.sync_with_mock_jdk(), {"published": 0, "existing": 1})
        (java / "x64").unlink()
        (java / "x64").symlink_to("/etc")
        with self.assertRaisesRegex(ValueError, "Absolute source symlink"):
            self.sync()

    def test_private_java_link_requires_exact_version_and_validated_tree(self):
        version = "11.0.33-100000001"
        java = self.source / "Java_Temurin-Hotspot_jdk" / version
        java.mkdir(parents=True)
        target = f"/opt/runner-provisioning/jdk-11-{version}"
        (java / "x64").symlink_to(target, target_is_directory=True)
        (java / "x64.complete").touch()
        with mock.patch.object(SYNC, "validate_jdk_target") as ancestors, \
                mock.patch.object(SYNC, "validate_private_jdk_tree") as tree:
            self.assertEqual(self.sync(), {"published": 1, "existing": 0})
            ancestors.assert_called_with(target, os.geteuid())
            tree.assert_called_with(target)
            self.assertEqual(os.readlink(self.runtime / "Java_Temurin-Hotspot_jdk" / version / "x64"), target)
            tree.side_effect = ValueError("unsafe JDK tree")
            with self.assertRaisesRegex(ValueError, "unsafe JDK tree"):
                self.sync()

        path = f"Java_Temurin-Hotspot_jdk/{version}/x64"
        for name, destination, layout in (
            (path, target.replace("jdk-11-", "jdk-17-"), "toolcache"),
            (path, target.replace("100000001", "100000002"), "toolcache"),
            (path, target + "/../other", "toolcache"),
            (path, target.replace("/opt/runner-provisioning/", "/tmp/"), "toolcache"),
            (path, target, "snapshot"),
            (path.replace("/x64", "/other"), target, "toolcache"),
        ):
            with self.subTest(name=name, destination=destination, layout=layout):
                with self.assertRaisesRegex(ValueError, "Absolute source symlink"):
                    SYNC.map_link(destination, str(Path(name).parent), name, os.geteuid(), str(self.source), layout)

    def test_repeated_version_compares_relocated_arch_link(self):
        version = self.source / "Node" / "20.1.0"
        (version / "actual-x64").mkdir(parents=True)
        (version / "x64").symlink_to(version / "actual-x64", target_is_directory=True)
        (version / "x64.complete").touch()
        self.assertEqual(self.sync(), {"published": 1, "existing": 0})
        self.assertEqual(os.readlink(self.runtime / "Node" / "20.1.0" / "x64"), "actual-x64")
        self.assertEqual(self.sync(), {"published": 0, "existing": 1})

    def sync_with_mock_jdk(self):
        with mock.patch.object(SYNC, "validate_jdk_target"):
            return self.sync()

    def test_runtime_symlinks_are_not_followed(self):
        self.version()
        outside = self.root / "outside"
        outside.mkdir()
        sentinel = outside / "sentinel"
        sentinel.write_text("untouched")
        (self.runtime / "Node").symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "not a directory"):
            self.sync()
        self.assertEqual(list(outside.iterdir()), [sentinel])
        self.assertEqual(sentinel.read_text(), "untouched")
        self.assertFalse(list(self.runtime.glob(".runner-sync-*")))

    def test_rejects_source_hardlink_in_runtime_marker(self):
        self.version()
        src = self.source / "Node" / "20.1.0"
        dst = self.runtime / "Node" / "20.1.0"
        (dst / "x64").mkdir(parents=True)
        os.link(src / "x64.complete", dst / "x64.complete")
        with self.assertRaisesRegex(ValueError, "incomplete or conflicting"):
            self.sync()

    def test_rejects_linked_ancestors_and_overlapping_paths(self):
        alias = self.root / "alias"
        alias.symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(OSError):
            self.sync(runtime=alias / "runtime")
        with self.assertRaisesRegex(ValueError, "must be separate"):
            self.sync(runtime=self.source)
        with self.assertRaisesRegex(ValueError, "must be separate"):
            self.sync(runtime=self.source / "nested")

    def test_rejects_unsafe_runtime_directory(self):
        self.version()
        self.runtime.chmod(0o2777)
        with self.assertRaisesRegex(ValueError, "expected owner and mode"):
            self.sync()
        self.assertEqual(list(self.runtime.iterdir()), [])

    def test_replaced_directory_is_not_followed(self):
        self.version()
        (self.runtime / "Node").mkdir()
        outside = self.root / "outside"
        outside.mkdir()
        real_open = os.open
        switched = False

        def replace_before_open(path, flags, *args, **kwargs):
            nonlocal switched
            if path == "Node" and kwargs.get("dir_fd") is not None and not switched:
                if SYNC.identity(os.fstat(kwargs["dir_fd"])) == SYNC.identity(self.runtime.stat()):
                    (self.runtime / "Node").rename(self.runtime / "saved")
                    (self.runtime / "Node").symlink_to(outside, target_is_directory=True)
                    switched = True
            return real_open(path, flags, *args, **kwargs)

        with mock.patch.object(SYNC.os, "open", side_effect=replace_before_open):
            with self.assertRaises(OSError):
                self.sync()
        self.assertTrue(switched)
        self.assertEqual(list(outside.iterdir()), [])

    def test_ruby_directories_are_sticky(self):
        self.version(tool="Ruby", version="4.0.0")
        self.sync()
        for directory in (self.runtime / "Ruby", self.runtime / "Ruby" / "4.0.0"):
            self.assertTrue(self.directory_mode(directory) & stat.S_ISVTX)

    def test_snapshot_fingerprint_reuses_and_preserves_versions(self):
        source_file = self.source / "bin" / "tool"
        source_file.parent.mkdir()
        source_file.write_text("first")
        first = Path(self.sync(layout="snapshot"))
        self.assertEqual(first.parent, self.runtime)
        self.assertEqual((first / "bin" / "tool").read_text(), "first")
        (first / "bin" / "tool").write_text("runner changes")
        self.assertEqual(Path(self.sync(layout="snapshot")), first)
        self.assertEqual((first / "bin" / "tool").read_text(), "runner changes")
        source_file.write_text("second release")
        second = Path(self.sync(layout="snapshot"))
        self.assertNotEqual(first, second)
        self.assertEqual((second / "bin" / "tool").read_text(), "second release")
        self.assertEqual((first / "bin" / "tool").read_text(), "runner changes")

    def test_snapshot_ignores_timestamps_but_detects_same_size_content_changes(self):
        source_file = self.source / "tool"
        source_file.write_text("first")
        first = Path(self.sync(layout="snapshot"))
        original = source_file.stat()
        os.utime(source_file, ns=(original.st_atime_ns, original.st_mtime_ns + 2_000_000_000))
        self.assertEqual(Path(self.sync(layout="snapshot")), first)

        touched = source_file.stat()
        source_file.write_text("other")
        os.utime(source_file, ns=(touched.st_atime_ns, touched.st_mtime_ns))
        second = Path(self.sync(layout="snapshot"))
        self.assertNotEqual(second, first)
        self.assertEqual((first / "tool").read_text(), "first")
        self.assertEqual((second / "tool").read_text(), "other")

    def test_snapshot_rejects_content_changed_during_copy(self):
        source_file = self.source / "tool"
        source_file.write_text("first")
        original = source_file.stat()
        copy_directory = SYNC.copy_directory

        def copy_then_change(*args, **kwargs):
            copy_directory(*args, **kwargs)
            source_file.write_text("other")
            os.utime(source_file, ns=(original.st_atime_ns, original.st_mtime_ns))

        with mock.patch.object(SYNC, "copy_directory", side_effect=copy_then_change):
            with self.assertRaisesRegex(ValueError, "changed during snapshot copy"):
                self.sync(layout="snapshot")
        self.assertEqual(list(self.runtime.iterdir()), [])

    def test_snapshot_fingerprint_does_not_follow_replaced_file(self):
        source_file = self.source / "tool"
        source_file.write_text("first")
        outside = self.root / "outside"
        outside.write_text("private")
        real_open = os.open

        def replace_before_open(path, flags, *args, **kwargs):
            if path == "tool" and kwargs.get("dir_fd") is not None:
                source_file.unlink()
                source_file.symlink_to(outside)
            return real_open(path, flags, *args, **kwargs)

        with mock.patch.object(SYNC.os, "open", side_effect=replace_before_open):
            with self.assertRaises(OSError):
                self.sync(layout="snapshot")
        self.assertEqual(outside.read_text(), "private")
        self.assertEqual(list(self.runtime.iterdir()), [])

    def test_identity_file_and_toolcache_keep_metadata_fingerprints(self):
        (self.source / ".build-id").write_text("a" * 64 + "\n")
        (self.source / "tool").write_text("first")
        with mock.patch.object(SYNC, "fingerprint_file", side_effect=AssertionError("unexpected content read")):
            self.assertEqual(Path(self.sync(layout="snapshot", identity_file=".build-id")).name, "a" * 64)
        (self.source / ".build-id").unlink()
        (self.source / "tool").unlink()
        self.version()
        with mock.patch.object(SYNC, "fingerprint_file", side_effect=AssertionError("unexpected content read")):
            self.assertEqual(self.sync(), {"published": 1, "existing": 0})

    def test_snapshot_maps_internal_absolute_links(self):
        target = self.source / "bin" / "tool"
        target.parent.mkdir()
        target.write_text("tool")
        (self.source / "link").symlink_to(target)
        result = Path(self.sync(layout="snapshot"))
        self.assertEqual(os.readlink(result / "link"), "bin/tool")
        self.assertEqual((result / "link").read_text(), "tool")

    def test_snapshot_identity_and_incomplete_marker(self):
        build_id = "a" * 64
        (self.source / ".build-id").write_text(build_id + "\n")
        (self.source / "tool").write_text("first")
        result = Path(self.sync(layout="snapshot", identity_file=".build-id"))
        self.assertEqual(result.name, build_id)
        (result / SYNC.SNAPSHOT_MARKER).unlink()
        with self.assertRaisesRegex(ValueError, "Incomplete runtime snapshot"):
            self.sync(layout="snapshot", identity_file=".build-id")
        self.assertEqual((result / "tool").read_text(), "first")

    def test_rejects_invalid_identity_file(self):
        (self.source / ".build-id").write_text("a" * 64 + "\nextra")
        with self.assertRaisesRegex(ValueError, "Identity file"):
            self.sync(layout="snapshot", identity_file=".build-id")
        self.assertEqual(list(self.runtime.iterdir()), [])

    def test_snapshot_publication_does_not_replace_competing_entry(self):
        (self.source / "tool").write_text("protected")
        rename = SYNC.rename_noreplace
        competing = None

        def race(source_fd, source, destination_fd, name):
            nonlocal competing
            competing = self.runtime / name
            competing.mkdir()
            (competing / "sentinel").write_text("preserved")
            return rename(source_fd, source, destination_fd, name)

        with mock.patch.object(SYNC, "rename_noreplace", side_effect=race):
            with self.assertRaisesRegex(ValueError, "Incomplete runtime snapshot"):
                self.sync(layout="snapshot")
        self.assertEqual((competing / "sentinel").read_text(), "preserved")
        self.assertFalse(list(self.runtime.glob(".runner-sync-*")))

    def test_failed_copy_removes_only_private_staging(self):
        (self.source / "tool").write_text("protected")
        (self.runtime / "sentinel").write_text("preserved")
        with mock.patch.object(SYNC, "copy_file", side_effect=OSError("copy failed")):
            with self.assertRaisesRegex(OSError, "copy failed"):
                self.sync(layout="snapshot")
        self.assertEqual((self.runtime / "sentinel").read_text(), "preserved")
        self.assertEqual([p.name for p in self.runtime.iterdir()], ["sentinel"])

    def test_abandoned_stage_requires_inspection_and_is_preserved(self):
        self.version()
        abandoned = self.runtime / (".runner-sync-" + "a" * 32)
        abandoned.mkdir()
        (abandoned / "sentinel").write_text("preserved")
        with self.assertRaisesRegex(ValueError, "requires inspection"):
            self.sync()
        self.assertEqual((abandoned / "sentinel").read_text(), "preserved")
        self.assertFalse((self.runtime / "Node").exists())

    def test_cli_refuses_root(self):
        with mock.patch.object(SYNC.sys, "argv", [str(SCRIPT), str(self.source), str(self.runtime)]):
            with mock.patch.object(SYNC.os, "geteuid", return_value=0):
                with mock.patch.object(SYNC, "sync_tree") as sync_tree:
                    self.assertEqual(SYNC.main(), 1)
                    sync_tree.assert_not_called()
