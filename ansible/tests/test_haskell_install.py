"""Exercise Haskell install boundary checks without installing anything."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[2] / "images/ubuntu/scripts/build/install-haskell.sh"


@unittest.skipUnless(shutil.which("bash"), "Bash is required")
class HaskellInstallTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def run_check(self, function, path, attributes="0 755", *args, **extra_env):
        # Supply synthetic ownership and modes without requiring root in tests.
        command = 'source "$1"; stat() { printf "%s\\n" "$TEST_STAT"; }; "$2" "$3" "${@:4}"'
        env = os.environ.copy()
        env.update(TEST_STAT=attributes, **extra_env)
        return subprocess.run(
            ["bash", "-c", command, "_", str(SCRIPT), function, str(path), *map(str, args)],
            env=env, text=True, capture_output=True, check=False,
        )

    def test_directory_requires_root_and_no_group_or_other_write(self):
        directory = self.root / "directory"
        directory.mkdir()
        link = self.root / "link"
        link.symlink_to(directory, target_is_directory=True)
        self.assertEqual(self.run_check("validate_protected_directory", directory).returncode, 0)
        for attributes in ("0 775", "0 757", "1001 755", "0 invalid"):
            with self.subTest(attributes=attributes):
                self.assertNotEqual(
                    self.run_check("validate_protected_directory", directory, attributes).returncode, 0
                )
        self.assertNotEqual(self.run_check("validate_protected_directory", link).returncode, 0)

    def test_file_rejects_links_write_permissions_and_setid(self):
        file = self.root / "file"
        file.touch()
        link = self.root / "link"
        link.symlink_to(file)
        self.assertEqual(self.run_check("validate_protected_file", file, "0 644 1").returncode, 0)
        for attributes in ("0 666 1", "1001 644 1", "0 644 2", "0 4755 1", "0 2755 1"):
            with self.subTest(attributes=attributes):
                self.assertNotEqual(
                    self.run_check("validate_protected_file", file, attributes).returncode, 0
                )
        self.assertNotEqual(self.run_check("validate_protected_file", link, "0 644 1").returncode, 0)
        self.assertEqual(self.run_check("validate_protected_file", self.root / "missing").returncode, 0)

    def test_skeleton_link_must_be_root_owned_and_point_to_expected_tree(self):
        link = self.root / "skeleton"
        target = self.root / "ghcup"
        self.assertEqual(
            self.run_check("validate_ghcup_skeleton_link", link, "0 1", target).returncode, 0
        )
        link.symlink_to(target)
        self.assertEqual(
            self.run_check("validate_ghcup_skeleton_link", link, "0 1", target).returncode, 0
        )
        self.assertNotEqual(
            self.run_check("validate_ghcup_skeleton_link", link, "1001 1", target).returncode, 0
        )
        self.assertNotEqual(
            self.run_check("validate_ghcup_skeleton_link", link, "0 1", self.root / "other").returncode, 0
        )
        self.assertNotEqual(
            self.run_check("validate_ghcup_skeleton_link", link, "0 2", target).returncode, 0
        )

    @unittest.skipUnless(Path("/usr/bin/python3").exists(), "System Python is required")
    def test_tree_validation_failure_is_propagated(self):
        helper = self.root / "check-build-toolcache.py"
        helper.write_text(
            "import os, sys\n"
            "with open(os.environ['CHECK_LOG'], 'w') as log: log.write(sys.argv[1])\n"
            "sys.exit(int(os.environ['CHECK_EXIT']))\n",
            encoding="utf-8",
        )
        log = self.root / "log"
        target = self.root / "ghcup"
        result = self.run_check(
            "validate_ghcup_tree", target, HELPER_SCRIPTS=str(self.root), CHECK_LOG=str(log), CHECK_EXIT="1"
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(log.read_text(encoding="utf-8"), str(target))


if __name__ == "__main__":
    unittest.main()
