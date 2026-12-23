"""Verify the privilege boundary of the vcpkg wrapper without running vcpkg."""
import importlib.util
import os
from pathlib import Path
import stat
import unittest
from unittest import mock


WRAPPER = Path(__file__).resolve().parents[2] / "images/ubuntu/scripts/helpers/vcpkg-wrapper.py"
SPEC = importlib.util.spec_from_file_location("vcpkg_wrapper", WRAPPER)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class Executed(Exception):
    pass


class VcpkgWrapper(unittest.TestCase):
    def test_root_rejects_commands_that_can_execute_user_ports(self):
        with mock.patch.object(MODULE.os, "geteuid", return_value=0), \
                mock.patch.object(MODULE.os, "execve") as execute, \
                mock.patch.object(MODULE.os, "chdir") as chdir:
            for args in (["install"], ["version", "--overlay-ports=/tmp/ports"], []):
                with self.subTest(args=args), self.assertRaises(ValueError):
                    MODULE.main(args)
            execute.assert_not_called()
            chdir.assert_not_called()

    def test_root_runs_only_the_protected_snapshot_with_a_clean_environment(self):
        with mock.patch.object(MODULE.os, "geteuid", return_value=0), \
                mock.patch.object(MODULE, "validate_root_snapshot") as validate, \
                mock.patch.object(MODULE.os, "chdir") as chdir, \
                mock.patch.object(MODULE.os, "execve", side_effect=Executed) as execute:
            with self.assertRaises(Executed):
                MODULE.main(["version"])
            chdir.assert_called_once_with("/")
            validate.assert_called_once_with()
            binary, args, environment = execute.call_args.args
            self.assertEqual(binary, "/usr/local/share/vcpkg/vcpkg")
            self.assertEqual(args, [binary, "version"])
            self.assertEqual(environment["VCPKG_ROOT"], "/usr/local/share/vcpkg")
            self.assertEqual(environment["VCPKG_INSTALLATION_ROOT"], "/usr/local/share/vcpkg")
            self.assertEqual(environment["PATH"], "/usr/sbin:/usr/bin:/sbin:/bin")

    def test_root_snapshot_rejects_links_and_writable_executables(self):
        directory = mock.Mock(st_mode=stat.S_IFDIR | 0o755, st_uid=0)
        executable = mock.Mock(st_mode=stat.S_IFREG | 0o755, st_uid=0, st_nlink=1)
        with mock.patch.object(MODULE.os, "lstat", side_effect=lambda path: (
                executable if Path(path) == MODULE.SNAPSHOT / "vcpkg" else directory)):
            MODULE.validate_root_snapshot()
            for mode in (stat.S_IFLNK | 0o777, stat.S_IFREG | 0o775, stat.S_IFREG | 0o4755):
                with self.subTest(mode=oct(mode)):
                    executable.st_mode = mode
                    with self.assertRaises(ValueError):
                        MODULE.validate_root_snapshot()

    def test_nonroot_uses_the_runtime_copy(self):
        with mock.patch.object(MODULE.os, "geteuid", return_value=1001), \
                mock.patch.dict(os.environ, {"PATH": "/usr/bin", "VCPKG_ROOT": "/old"}, clear=True), \
                mock.patch.object(MODULE.os, "execve", side_effect=Executed) as execute:
            with self.assertRaises(Executed):
                MODULE.main(["install", "zlib"])
            binary, args, environment = execute.call_args.args
            self.assertEqual(binary, "/opt/runner-vcpkg-current/vcpkg")
            self.assertEqual(args, [binary, "install", "zlib"])
            self.assertEqual(environment["VCPKG_ROOT"], "/opt/runner-vcpkg-current")
            self.assertEqual(environment["VCPKG_INSTALLATION_ROOT"], "/opt/runner-vcpkg-current")
            self.assertTrue(environment["PATH"].startswith("/opt/runner-vcpkg-current:"))
