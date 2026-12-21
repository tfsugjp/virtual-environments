"""Check the Rust report's live and image environment selection."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
MODULE = ROOT / "images/ubuntu/scripts/docs-gen/SoftwareReport.Rust.psm1"
PWSH = shutil.which("pwsh")


@unittest.skipUnless(os.name == "posix" and PWSH, "POSIX PowerShell is unavailable")
class RustReportEnvironment(unittest.TestCase):
    def initialize(self, live, module=MODULE):
        env = {**os.environ, "RUST_REPORT_MODULE": str(module),
               "PATH": "/tmp/untrusted-bin:/usr/local/bin:/usr/bin:/bin",
               "RUSTUP_HOME": "/tmp/untrusted-rustup", "CARGO_HOME": "/tmp/untrusted-cargo"}
        if live is None:
            env.pop("LIVE_HOST_PROVISIONING", None)
        else:
            env["LIVE_HOST_PROVISIONING"] = live
        command = r'''
$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest
Import-Module $env:RUST_REPORT_MODULE -Force
Initialize-RustEnvironment
@{ path = $env:PATH; rustup = $env:RUSTUP_HOME; cargo = $env:CARGO_HOME } | ConvertTo-Json -Compress
'''
        result = subprocess.run(
            [PWSH, "-NoProfile", "-NonInteractive", "-Command", command],
            env=env, text=True, capture_output=True, timeout=30, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_live_uses_only_protected_rust_and_system_paths(self):
        values = self.initialize("true")
        self.assertEqual(values["path"], "/opt/runner-provisioning/bin:/usr/sbin:/usr/bin:/sbin:/bin")
        self.assertEqual(values["rustup"], "/opt/runner-provisioning/rustup")
        self.assertEqual(values["cargo"], "/opt/runner-provisioning/cargo")

    def test_image_mode_uses_protected_prefix_or_legacy_fallback(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            prefix = root / "provisioning"
            module = root / "SoftwareReport.Rust.psm1"
            module.write_text(
                MODULE.read_text(encoding="utf-8").replace("/opt/runner-provisioning", str(prefix)),
                encoding="utf-8",
            )
            self.check_legacy_image(module)
            (prefix / "bin").mkdir(parents=True)
            (prefix / "bin/rustup").touch()
            values = self.initialize("false", module)
            self.assertEqual(values["path"], f"{prefix}/bin:/usr/sbin:/usr/bin:/sbin:/bin")
            self.assertEqual(values["rustup"], str(prefix / "rustup"))
            self.assertEqual(values["cargo"], str(prefix / "cargo"))

    def check_legacy_image(self, module):
        for live in (None, "false"):
            with self.subTest(live=live):
                values = self.initialize(live, module)
                self.assertTrue(values["path"].startswith("/etc/skel/.cargo/bin:/etc/skel/.rustup/bin:"))
                self.assertEqual(values["rustup"], "/etc/skel/.rustup")
                self.assertEqual(values["cargo"], "/etc/skel/.cargo")


if __name__ == "__main__":
    unittest.main()
