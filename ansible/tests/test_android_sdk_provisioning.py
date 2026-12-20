"""Check the Android build and runner SDK privilege boundaries."""

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / "images/ubuntu/scripts/build"
REPORTS = ROOT / "images/ubuntu/scripts/docs-gen"
TESTS = ROOT / "images/ubuntu/scripts/tests"


class AndroidSdkProvisioning(unittest.TestCase):
    def test_sdk_install_uses_protected_staging_and_checks_existing_tree(self):
        script = (BUILD / "install-android-sdk.sh").read_text()
        validate = script.index('validate_build_toolcache_stage "$HELPER_SCRIPTS" "$ANDROID_ROOT"')
        stage = script.index('installer_stage=$(mktemp -d "$ANDROID_ROOT/')
        cleanup = script.index('trap \'rm -rf -- "$installer_stage"\' EXIT')
        download = script.index('archive_path=$(download_with_retry')
        extract = script.index('unzip -qq "$archive_path"')
        publish = script.index('mv -T -- "$ANDROID_SDK_ROOT" "$ANDROID_BUILD_SDK_ROOT"')
        self.assertLess(validate, stage)
        self.assertLess(stage, cleanup)
        self.assertLess(cleanup, download)
        self.assertLess(download, extract)
        self.assertLess(extract, publish)
        self.assertNotIn('chmod -R a+rwx', script)
        self.assertIn('"$SDKMANAGER" --sdk_root="$ANDROID_SDK_ROOT" "$@"', script)

    def test_command_line_tools_use_a_versioned_directory_and_managed_link(self):
        script = (BUILD / "install-android-sdk.sh").read_text()
        self.assertIn('version_dir="$cmdline_tools_dir/$cmdline_tools_version"', script)
        self.assertIn('$(readlink -- "$cmdline_tools_dir/latest") =~ ^[0-9]+$', script)
        self.assertIn('ln -s -- "$cmdline_tools_version" "$installer_stage/latest-link"', script)
        self.assertIn('mv -T -- "$installer_stage/latest-link" "$cmdline_tools_dir/latest"', script)

    def test_runtime_environment_is_set_after_unprivileged_sync(self):
        script = (BUILD / "configure-system.sh").read_text()
        sync = script.index('/usr/local/lib/android/sdk /opt/runner-android-sdk')
        for name in ("ANDROID_SDK_ROOT", "ANDROID_HOME", "ANDROID_NDK_LATEST_HOME"):
            self.assertGreater(script.index(f'set_etc_environment_variable "{name}"', sync), sync)
        self.assertIn('for name in ANDROID_NDK ANDROID_NDK_HOME ANDROID_NDK_ROOT', script[sync:])
        self.assertIn('set_etc_environment_variable "$name"', script[sync:])

    def test_report_and_tests_use_configured_sdk_without_writing_into_it(self):
        report = (REPORTS / "SoftwareReport.Android.psm1").read_text()
        tests = (TESTS / "Android.Tests.ps1").read_text()
        generator = (REPORTS / "Generate-SoftwareReport.ps1").read_text()
        for script in (report, tests):
            self.assertIn('$env:ANDROID_SDK_ROOT', script)
            self.assertIn('--sdk_root=', script)
        self.assertNotIn('packages-list.txt', tests)
        self.assertNotIn('Invoke-Expression', report)
        self.assertNotIn('sudo chown -R', generator)


if __name__ == "__main__":
    unittest.main()
