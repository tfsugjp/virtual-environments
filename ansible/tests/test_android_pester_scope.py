"""Run Android.Tests.ps1 with a temporary SDK under Pester 5 when available."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
ANDROID_TEST = ROOT / "images/ubuntu/scripts/tests/Android.Tests.ps1"


@unittest.skipUnless(os.name == "posix" and shutil.which("pwsh"), "PowerShell is unavailable")
class AndroidPesterScope(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        available = subprocess.run(
            ["pwsh", "-NoProfile", "-NonInteractive", "-Command",
             "if (Get-Module -ListAvailable Pester | Where-Object { $_.Version.Major -eq 5 }) { exit 0 }; exit 1"],
            capture_output=True, text=True, timeout=30, check=False,
        )
        if available.returncode:
            raise unittest.SkipTest("Pester 5 is unavailable")

    def test_package_cases_keep_the_sdk_root_and_check_missing_ndk(self):
        with tempfile.TemporaryDirectory() as temporary:
            sdk = Path(temporary) / "Android SDK"
            manager = sdk / "cmdline-tools/latest/bin/sdkmanager"
            manager.parent.mkdir(parents=True)
            manager.write_text(
                "#!/bin/sh\n"
                'if [ "$1" = --version ]; then echo 12.0; exit 0; fi\n'
                'case "$2" in\n'
                "  --list) printf 'platforms;android-34\\nbuild-tools;34.0.0\\n' ;;\n"
                "  *) exit 1 ;;\n"
                "esac\n", encoding="utf-8",
            )
            manager.chmod(0o755)
            for directory in (
                "platforms/android-34", "build-tools/34.0.0", "ndk/27.2.123456",
                "ndk/29.1.123456", "platform-tools", "extras/android/m2repository",
                "add-ons/addon-google-34", "cmake/3.31.5",
            ):
                (sdk / directory).mkdir(parents=True, exist_ok=True)

            runner = r'''
$ErrorActionPreference = "Stop"
$pester = Get-Module -ListAvailable Pester | Where-Object { $_.Version.Major -eq 5 } |
    Sort-Object Version -Descending | Select-Object -First 1
Import-Module $pester.Path
function global:Test-IsArm64 { return $false }
function global:Get-ToolsetContent {
    return @{ android = @{
        platform_min_version = "34"
        build_tools_min_version = "34.0.0"
        ndk = @{ versions = @("27", "29") }
        extra_list = @("android;m2repository")
        addon_list = @("addon-google-34")
        additional_tools = @("cmake;3.31.5")
    } }
}
$result = Invoke-Pester -Path $env:ANDROID_TEST_FILE -PassThru -Output None
@{ total = $result.TotalCount; failed = $result.FailedCount; containers = $result.FailedContainersCount } |
    ConvertTo-Json -Compress
'''
            env = {**os.environ, "ANDROID_SDK_ROOT": str(sdk), "ANDROID_TEST_FILE": str(ANDROID_TEST)}

            def counts():
                result = subprocess.run(
                    ["pwsh", "-NoProfile", "-NonInteractive", "-Command", runner],
                    env=env, text=True, capture_output=True, timeout=90, check=False,
                )
                self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
                return json.loads(result.stdout.splitlines()[-1])

            self.assertEqual(counts(), {"total": 9, "failed": 0, "containers": 0})
            (sdk / "ndk/29.1.123456").rmdir()
            self.assertEqual(counts(), {"total": 9, "failed": 1, "containers": 0})


if __name__ == "__main__":
    unittest.main()
