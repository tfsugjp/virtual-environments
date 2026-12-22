"""Exercise protected directory repair against isolated Linux fixtures."""

import importlib.util
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest.mock

import yaml


HELPER = (Path(__file__).resolve().parents[2]
          / "images/ubuntu/scripts/helpers/repair-protected-directories.py")
SPEC = importlib.util.spec_from_file_location("protected_directory_repair", HELPER)
REPAIR = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(REPAIR)


class ProtectedDirectoryRepairPlaybooks(unittest.TestCase):
    def test_only_official_system_directories_are_allowlisted(self):
        self.assertEqual(REPAIR.ALLOWED_PATHS, {"/opt", "/usr/share", "/usr/local/bin"})
        for path in ("/opt/hostedtoolcache", "/imagegeneration"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                REPAIR.validate_paths([path])

    def test_opt_in_repair_precedes_unchanged_guards_in_both_playbooks(self):
        ansible = Path(__file__).resolve().parents[1]
        common = ansible / "ubuntu2404/roles/system_base/tasks/repair_protected_directory_modes.yml"
        guard = common.with_name("require_protected_opt.yml")
        for release in ("ubuntu2404", "ubuntu2604"):
            with self.subTest(release=release):
                playbook = ansible / release / f"playbooks/{release}.yml"
                pre_tasks = yaml.safe_load(playbook.read_text(encoding="utf-8"))[0]["pre_tasks"]
                repair_task, guard_task = pre_tasks[:2]
                self.assertEqual((playbook.parent / repair_task["ansible.builtin.import_tasks"]).resolve(),
                                 common.resolve())
                self.assertEqual(repair_task["when"], ["live_host_provisioning | default(false) | bool",
                                                       "repair_protected_directory_modes | default(false) | bool"])
                self.assertIn("always", repair_task["tags"])
                self.assertEqual((playbook.parent / guard_task["ansible.builtin.import_tasks"]).resolve(),
                                 guard.resolve())
                self.assertIn("always", guard_task["tags"])

        tasks = yaml.safe_load(common.read_text(encoding="utf-8"))
        self.assertIn("ansible.builtin.assert", tasks[0])
        repair = tasks[1]
        command = repair["ansible.builtin.script"]["cmd"]
        self.assertIn("'--dry-run' if ansible_check_mode else '--apply'", command)
        self.assertIn("--path /opt --path /usr/share --path /usr/local/bin", command)
        self.assertNotIn("/opt/hostedtoolcache", command)
        self.assertNotIn("/imagegeneration", command)
        self.assertTrue(repair["become"])
        self.assertFalse(repair["check_mode"])
        self.assertIn("selectattr('change')", repair["changed_when"])
        self.assertIn(".changed", repair["changed_when"])
        self.assertIn(".record", tasks[2]["ansible.builtin.debug"]["msg"])


class FixtureOS:
    """Simulate root ownership and ACLs without requiring root on the test host."""

    def __init__(self):
        self.acls = {}
        self.owners = {}
        self.groups = {}

    def __getattr__(self, name):
        return getattr(os, name)

    def fstat(self, fd):
        info = os.fstat(fd)
        values = list(info)
        path = os.readlink(f"/proc/self/fd/{fd}")
        values[4] = self.owners.get(path, 0)
        values[5] = self.groups.get(path, 0)
        return os.stat_result(values)

    def listxattr(self, fd):
        return self.acls.get(os.readlink(f"/proc/self/fd/{fd}"), [])


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux directory FD and ACL checks")
class ProtectedDirectoryRepair(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.opt = self.root / "opt"
        self.cache = self.opt / "cache"
        self.share = self.root / "share"
        self.opt.mkdir(mode=0o755)
        self.cache.mkdir(mode=0o755)
        self.share.mkdir(mode=0o755)
        for path in (self.opt, self.cache, self.share):
            path.chmod(0o777)
        self.state = self.root / "state"
        self.fs = FixtureOS()
        allowed = frozenset(map(str, (self.opt, self.cache, self.share)))
        for patcher in (
            unittest.mock.patch.object(REPAIR, "os", self.fs),
            unittest.mock.patch.object(REPAIR, "ALLOWED_PATHS", allowed),
            unittest.mock.patch.object(REPAIR, "STATE_DIR", str(self.state)),
            unittest.mock.patch.object(REPAIR, "read_mount_points", return_value={"/"}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

        # The private fixture is under the system temporary directory, which
        # is normally writable. Simulate only that ancestor as protected.
        inspect = REPAIR.inspect_directory
        temp_parent = str(self.root.parent)

        def inspect_fixture(fd, path, allow_writable=False):
            info = inspect(fd, path, allow_writable=allow_writable or path == temp_parent)
            if path == temp_parent:
                values = list(info)
                values[0] &= ~0o022
                return os.stat_result(values)
            return info

        patcher = unittest.mock.patch.object(REPAIR, "inspect_directory", side_effect=inspect_fixture)
        patcher.start()
        self.addCleanup(patcher.stop)

    def mode(self, path):
        return stat.S_IMODE(path.stat().st_mode)

    def paths(self, *paths):
        return REPAIR.validate_paths(list(map(str, paths)))

    def test_dry_run_and_exact_allowlist(self):
        result = REPAIR.dry_run(self.paths(self.cache, self.opt))
        self.assertEqual([item["path"] for item in result["directories"]], [str(self.opt), str(self.cache)])
        self.assertTrue(all(item["change"] for item in result["directories"]))
        self.assertFalse(self.state.exists())
        self.assertEqual(self.mode(self.opt), 0o777)
        for paths in ([], [str(self.opt), str(self.opt)], [str(self.opt / ".." / "share")], ["/etc"]):
            with self.subTest(paths=paths), self.assertRaises(ValueError):
                REPAIR.validate_paths(paths)

    def test_apply_noop_and_idempotent_rollback_preserve_contents(self):
        child = self.cache / "unchanged"
        child.write_text("fixture", encoding="utf-8")
        child.chmod(0o666)
        result = REPAIR.apply(self.paths(self.cache, self.opt))
        self.assertEqual(result["changed"], [str(self.opt), str(self.cache)])
        self.assertEqual(self.mode(self.opt), 0o755)
        self.assertEqual(self.mode(self.cache), 0o755)
        self.assertEqual(self.mode(child), 0o666)
        self.assertEqual(child.read_text(encoding="utf-8"), "fixture")
        self.assertEqual(self.mode(self.state), 0o700)
        self.assertEqual(self.mode(Path(result["record"])), 0o600)
        second = REPAIR.apply(self.paths(self.opt, self.cache))
        self.assertEqual(second["changed"], [])
        self.assertIsNone(second["record"])
        restored = REPAIR.rollback(result["record"])
        self.assertEqual(restored["restored"], [str(self.cache), str(self.opt)])
        self.assertEqual(self.mode(self.opt), 0o777)
        self.assertEqual(self.mode(self.cache), 0o777)
        self.assertEqual(REPAIR.rollback(result["record"])["restored"], [])

    def test_writable_unselected_ancestor_and_symlinks_are_rejected(self):
        with self.assertRaises(ValueError):
            REPAIR.apply(self.paths(self.cache))
        self.assertEqual(self.mode(self.cache), 0o777)
        self.opt.chmod(0o755)
        self.cache.rmdir()
        self.cache.symlink_to(self.share, target_is_directory=True)
        with self.assertRaises((ValueError, OSError)):
            REPAIR.apply(self.paths(self.cache))
        self.assertEqual(self.mode(self.share), 0o777)

    def test_acl_nonroot_owner_or_group_mount_and_unexpected_modes_are_rejected(self):
        self.fs.acls[str(self.share)] = ["system.posix_acl_default"]
        with self.assertRaises(ValueError):
            REPAIR.dry_run(self.paths(self.share))
        self.fs.acls.clear()
        self.fs.owners[str(self.share)] = 1000
        with self.assertRaises(ValueError):
            REPAIR.dry_run(self.paths(self.share))
        self.fs.owners.clear()
        self.fs.groups[str(self.share)] = 1000
        with self.assertRaisesRegex(ValueError, "root:root"):
            REPAIR.dry_run(self.paths(self.share))
        with self.assertRaisesRegex(ValueError, "root:root"):
            REPAIR.apply(self.paths(self.share))
        self.fs.groups.clear()
        with unittest.mock.patch.object(REPAIR, "read_mount_points", return_value={"/", str(self.share)}):
            with self.assertRaises(ValueError):
                REPAIR.dry_run(self.paths(self.share))
        self.share.chmod(0o700)
        with self.assertRaises(ValueError):
            REPAIR.dry_run(self.paths(self.share))
        self.assertEqual(self.mode(self.share), 0o700)

    def test_failure_restores_previously_changed_directory(self):
        change_mode = REPAIR.change_mode

        def fail_cache(fd, mode):
            if os.readlink(f"/proc/self/fd/{fd}") == str(self.cache) and mode == 0o755:
                raise OSError("simulated chmod failure")
            change_mode(fd, mode)

        with unittest.mock.patch.object(REPAIR, "change_mode", side_effect=fail_cache):
            with self.assertRaisesRegex(ValueError, "prior changes were restored"):
                REPAIR.apply(self.paths(self.opt, self.cache))
        self.assertEqual(self.mode(self.opt), 0o777)
        self.assertEqual(self.mode(self.cache), 0o777)
        self.assertEqual(len(list(self.state.glob("*.json"))), 1)

    def test_rollback_refuses_replaced_directory_and_untrusted_record(self):
        result = REPAIR.apply(self.paths(self.share))
        self.share.rename(self.root / "old-share")
        self.share.mkdir(mode=0o755)
        with self.assertRaisesRegex(ValueError, "identity changed"):
            REPAIR.rollback(result["record"])
        self.assertEqual(self.mode(self.share), 0o755)
        with self.assertRaises(ValueError):
            REPAIR.rollback(str(self.root / "untrusted.json"))
        record = Path(result["record"])
        record.write_text(json.dumps({"version": 1, "entries": [{"path": []}]}), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Invalid repair record entry"):
            REPAIR.rollback(str(record))

    def test_rollback_refuses_widened_record_permissions(self):
        result = REPAIR.apply(self.paths(self.share))
        Path(result["record"]).chmod(0o644)
        with self.assertRaisesRegex(ValueError, "protected regular file"):
            REPAIR.rollback(result["record"])
        self.assertEqual(self.mode(self.share), 0o755)


if __name__ == "__main__":
    unittest.main()
