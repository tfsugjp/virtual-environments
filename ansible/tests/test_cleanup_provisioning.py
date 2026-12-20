"""Check shared Ubuntu cleanup and validation configuration without touching the host."""

import configparser
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
ROLES = ROOT / "ansible/ubuntu2404/roles"
CLEANUP = ROOT / "images/ubuntu/scripts/build/cleanup.sh"


def task_block(path, name):
    contents = path.read_text(encoding="utf-8")
    match = re.search(
        rf"(?ms)^- name: {re.escape(name)}\n(.*?)(?=^- name:|\Z)", contents
    )
    if not match:
        raise AssertionError(f"Missing task {name} in {path}")
    return match[1]


def cleanup_function(name):
    script = CLEANUP.read_text(encoding="utf-8")
    match = re.search(rf"(?ms)^{re.escape(name)}\(\) \{{\n.*?^\}}", script)
    if not match:
        raise AssertionError(f"Missing function {name} in {CLEANUP}")
    return match[0]


@unittest.skipUnless(shutil.which("bash") and shutil.which("find"), "Bash and find are required")
class TemporaryCleanup(unittest.TestCase):
    def test_cleanup_preserves_runtime_and_hidden_entries_on_reruns(self):
        script = CLEANUP.read_text(encoding="utf-8")
        # Run only the isolated function with a temporary directory, never the
        # host cleanup script, which also removes logs and package caches.
        function = cleanup_function("cleanup_temporary_files")
        self.assertNotIn("/tmp", function)
        self.assertNotIn("-delete", function)
        self.assertIn('find "$temporary_directory"', function)
        self.assertIn('-exec rm -rf -- {} +', function)
        self.assertIn("cleanup_temporary_files /tmp", script)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "temporary files"
            root.mkdir()
            outside = Path(directory) / "outside"
            outside.write_text("keep", encoding="utf-8")
            for name in ("snap-private-tmp", "systemd-private-example", ".hidden", "ordinary"):
                (root / name).mkdir()
                (root / name / "contents").write_text("contents", encoding="utf-8")
            (root / "ordinary file").write_text("remove", encoding="utf-8")
            (root / "link").symlink_to(outside)

            for _ in range(2):
                result = subprocess.run(
                    ["bash", "-e", "-c", function + '\ncleanup_temporary_files "$1"\n',
                     "cleanup-test", os.fspath(root)],
                    text=True,
                    capture_output=True,
                    timeout=15,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

            for name in ("snap-private-tmp", "systemd-private-example", ".hidden"):
                self.assertTrue((root / name / "contents").is_file(), name)
            for name in ("ordinary", "ordinary file", "link"):
                self.assertFalse((root / name).exists(), name)
                self.assertFalse((root / name).is_symlink(), name)
            self.assertEqual(outside.read_text(encoding="utf-8"), "keep")


@unittest.skipUnless(
    os.name == "posix" and shutil.which("bash") and Path("/usr/bin/python3").is_file(),
    "Bash and /usr/bin/python3 are required",
)
class SnapPrivateDirectory(unittest.TestCase):
    def ensure_directory(self, parent, uid=None):
        # Execute only the isolated function against a temporary fixture.
        function = cleanup_function("ensure_snap_private_tmp")
        return subprocess.run(
            ["bash", "-e", "-c", function + '\nensure_snap_private_tmp "$1" "$2" "$3"\n',
             "snap-test", os.fspath(parent), str(os.geteuid() if uid is None else uid), str(os.getegid())],
            text=True, capture_output=True, timeout=15,
        )

    def assert_secure_directory(self, path):
        info = path.lstat()
        self.assertTrue(stat.S_ISDIR(info.st_mode))
        self.assertEqual(info.st_uid, os.geteuid())
        self.assertEqual(info.st_gid, os.getegid())
        self.assertEqual(stat.S_IMODE(info.st_mode), 0o700)

    def test_create_and_repair_existing_directory(self):
        self.assertIn("ensure_snap_private_tmp /tmp 0 0", CLEANUP.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "snap-private-tmp"
            result = self.ensure_directory(directory)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assert_secure_directory(path)
            (path / "keep").write_text("keep", encoding="utf-8")
            path.chmod(0o755)
            result = self.ensure_directory(directory)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assert_secure_directory(path)
            self.assertEqual((path / "keep").read_text(encoding="utf-8"), "keep")

    def test_conflicting_entries_are_rejected_without_following_links(self):
        with tempfile.TemporaryDirectory() as directory:
            parent = Path(directory)
            target = parent / "outside"
            target.mkdir(mode=0o755)
            target.chmod(0o755)
            path = parent / "snap-private-tmp"
            path.symlink_to(target, target_is_directory=True)
            self.assertNotEqual(self.ensure_directory(parent).returncode, 0)
            self.assertTrue(path.is_symlink())
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o755)
            path.unlink()
            path.write_text("keep", encoding="utf-8")
            self.assertNotEqual(self.ensure_directory(parent).returncode, 0)
            self.assertEqual(path.read_text(encoding="utf-8"), "keep")
            path.unlink()
            path.mkdir(mode=0o755)
            path.chmod(0o755)
            self.assertNotEqual(self.ensure_directory(parent, os.geteuid() + 1).returncode, 0)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o755)

    def test_concurrent_creation_is_idempotent(self):
        with tempfile.TemporaryDirectory() as directory:
            with ThreadPoolExecutor(max_workers=8) as executor:
                results = list(executor.map(self.ensure_directory, [directory] * 8))
            for result in results:
                self.assertEqual(result.returncode, 0, result.stderr)
            self.assert_secure_directory(Path(directory) / "snap-private-tmp")


class UbuntuCleanupConfiguration(unittest.TestCase):
    def test_image_data_receives_helpers(self):
        task = task_block(ROLES / "microsoft_repos/tasks/main.yml", "Configure image data")
        self.assertIn('HELPER_SCRIPTS: "{{ helper_script_folder }}"', task)

    def test_cleanup_uses_safe_temp(self):
        path = ROLES / "post_install/tasks/main.yml"
        cleanup = task_block(path, "Run cleanup")
        self.assertRegex(cleanup, r"(?m)^    TMPDIR: /var/tmp$")

    def test_missing_report_diagnostics_support_posix_shell(self):
        task = task_block(ROLES / "validation/tasks/validation_run.yml", "List image folder when report is missing")
        self.assertIn("ansible.builtin.shell: |", task)
        self.assertRegex(task, r"(?m)^    set -eu$")
        self.assertNotIn("pipefail", task)

    def test_report_rechecks_are_unconditional(self):
        path = ROLES / "validation/tasks/validation_run.yml"
        for name, extension, register in (
            ("Re-check software report exists after normalization", "md", "report_md_check"),
            ("Re-check JSON report exists after normalization", "json", "report_json_check"),
        ):
            with self.subTest(extension=extension):
                task = task_block(path, name)
                self.assertIn("ansible.builtin.stat:", task)
                self.assertIn(f"software-report.{extension}", task)
                self.assertIn(f"register: {register}", task)
                self.assertNotRegex(task, r"(?m)^  (?:when|until):")

    def test_both_playbooks_use_shared_roles(self):
        for release in ("ubuntu2404", "ubuntu2604"):
            with self.subTest(release=release):
                directory = ROOT / "ansible" / release
                config = configparser.ConfigParser(interpolation=None)
                config.read(directory / "ansible.cfg", encoding="utf-8")
                self.assertEqual((directory / config["defaults"]["roles_path"]).resolve(), ROLES)
                playbook = (directory / "playbooks" / f"{release}.yml").read_text(encoding="utf-8")
                for role in ("microsoft_repos", "post_install", "validation"):
                    self.assertRegex(playbook, rf"(?m)^\s+- role: {role}\s*$")


if __name__ == "__main__":
    unittest.main()
