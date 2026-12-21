"""Exercise CodeQL permission normalization with isolated Linux fixtures."""
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[2] / "images/ubuntu/scripts/build/install-codeql-bundle.sh"


@unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("bash"), "Linux and Bash required")
class CodeqlPermissions(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.tree = self.root / "codeql"
        self.tree.mkdir(mode=0o700)

    def normalize(self, tree=None, reject=False):
        # The real validator checks root ownership and protected ancestors.
        # Stub it here so the permission walker can run without root privileges.
        command = r'''
source "$1"
HELPER_SCRIPTS=unused
validate_build_toolcache_stage() {
    [[ "$2" == "$EXPECTED_TREE" && "$REJECT" == false ]]
}
normalize_codeql_permissions "$EXPECTED_TREE"
'''
        return subprocess.run(
            ["bash", "-c", command, "--", str(SCRIPT)], capture_output=True, text=True,
            env={**os.environ, "EXPECTED_TREE": str(tree or self.tree), "REJECT": str(reject).lower()},
        )

    @staticmethod
    def mode(path):
        return stat.S_IMODE(path.stat().st_mode)

    def test_normalizes_read_and_traverse_without_adding_write(self):
        directory = self.tree / "queries"
        directory.mkdir(mode=0o700)
        query = directory / "query.qlx"
        query.write_text("query")
        query.chmod(0o600)
        executable = self.tree / "codeql"
        executable.write_text("executable")
        executable.chmod(0o700)
        result = self.normalize()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.mode(self.tree), 0o755)
        self.assertEqual(self.mode(directory), 0o755)
        self.assertEqual(self.mode(query), 0o644)
        self.assertEqual(self.mode(executable), 0o755)
        self.assertEqual(self.normalize().returncode, 0)

    def test_does_not_follow_file_or_directory_links(self):
        outside = self.root / "outside"
        outside.mkdir(mode=0o700)
        target = outside / "private"
        target.write_text("private")
        target.chmod(0o600)
        (self.tree / "file-link").symlink_to(target)
        (self.tree / "dir-link").symlink_to(outside, target_is_directory=True)
        result = self.normalize()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.mode(outside), 0o700)
        self.assertEqual(self.mode(target), 0o600)

    def test_validation_failure_leaves_tree_unchanged(self):
        query = self.tree / "query.qlx"
        query.write_text("query")
        query.chmod(0o600)
        self.assertNotEqual(self.normalize(reject=True).returncode, 0)
        self.assertEqual(self.mode(self.tree), 0o700)
        self.assertEqual(self.mode(query), 0o600)

    def test_rejects_writable_tree_and_symlink_root(self):
        self.tree.chmod(0o777)
        self.assertNotEqual(self.normalize().returncode, 0)
        self.assertEqual(self.mode(self.tree), 0o777)
        link = self.root / "link"
        link.symlink_to(self.tree, target_is_directory=True)
        self.assertNotEqual(self.normalize(link).returncode, 0)

    def test_new_and_existing_entries_use_the_normalizer(self):
        script = SCRIPT.read_text()
        self.assertIn('normalize_codeql_permissions "$codeql_toolcache_path"', script)
        self.assertIn('normalize_codeql_permissions "$build_stage/payload"', script)
        self.assertLess(script.index('normalize_codeql_permissions "$build_stage/payload"'),
                        script.index('publish_build_toolcache_entry "$HELPER_SCRIPTS"'))


if __name__ == "__main__":
    unittest.main()
