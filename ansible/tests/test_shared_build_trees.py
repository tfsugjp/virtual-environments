"""Check that shared build tools are staged and validated before publication."""
from pathlib import Path
import subprocess
import unittest


BUILD = Path(__file__).resolve().parents[2] / "images/ubuntu/scripts/build"


class SharedBuildTrees(unittest.TestCase):
    def test_shell_syntax(self):
        for name in ("install-vcpkg.sh", "install-actions-cache.sh"):
            with self.subTest(name=name):
                result = subprocess.run(["bash", "-n", str(BUILD / name)],
                                        text=True, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_vcpkg_validates_before_execution_and_publication(self):
        script = (BUILD / "install-vcpkg.sh").read_text()
        target_check = script.index('validate_build_toolcache_stage "$HELPER_SCRIPTS" "$VCPKG_INSTALLATION_ROOT"')
        stage = script.index('build_stage=$(mktemp -d ')
        clone = script.index('/usr/bin/git ')
        check_payload = 'validate_build_toolcache_stage "$HELPER_SCRIPTS" "$build_stage/payload"'
        first_check = script.index(check_payload)
        bootstrap = script.index('/bin/bash ./bootstrap-vcpkg.sh')
        final_check = script.index(check_payload, first_check + len(check_payload))
        publish = script.index('replace_build_tree "$HELPER_SCRIPTS"')
        self.assertLess(target_check, stage)
        self.assertLess(stage, clone)
        self.assertLess(clone, first_check)
        self.assertLess(first_check, bootstrap)
        self.assertLess(bootstrap, final_check)
        self.assertLess(final_check, publish)
        self.assertIn('/usr/bin/env -i', script)
        self.assertNotIn('integrate install', script)

    def test_action_archives_are_extracted_privately(self):
        script = (BUILD / "install-actions-cache.sh").read_text()
        target_check = script.index('validate_build_toolcache_stage "$HELPER_SCRIPTS" "$ACTION_ARCHIVE_CACHE_DIR"')
        stage = script.index('build_stage=$(create_build_toolcache_stage)')
        download = script.index('download_with_retry "$download_url" "$build_stage/archive"')
        extract = script.index('tar -xzf "$archive_path"')
        check = script.index('validate_build_toolcache_stage "$HELPER_SCRIPTS" "$build_stage/payload"')
        publish = script.index('replace_build_tree "$HELPER_SCRIPTS"')
        self.assertLess(target_check, stage)
        self.assertLess(stage, download)
        self.assertLess(download, extract)
        self.assertLess(extract, check)
        self.assertLess(check, publish)
        self.assertIn('--no-same-owner', script)
        self.assertIn('--no-same-permissions', script)

    def test_no_world_writable_trees_and_recovery_is_retained(self):
        for name in ("install-vcpkg.sh", "install-actions-cache.sh"):
            with self.subTest(name=name):
                script = (BUILD / name).read_text()
                self.assertNotRegex(script, r"chmod\s+[^\n]*(?:0?777|a\+w)")
                self.assertNotIn('/opt/runner-toolcache', script)
                self.assertIn('.previous-tree', script)
                self.assertRegex(script, r'if \[\[ .*\.previous-tree[\s\S]*?return[\s\S]*?fi\s+rm -rf')
