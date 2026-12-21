"""Check that live Docker provisioning preserves existing host configuration."""

import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
INSTALLER = ROOT / "images/ubuntu/scripts/build/install-docker.sh"


class LiveDockerConfiguration(unittest.TestCase):
    def test_live_mode_keeps_host_configuration_and_service_operations_in_image_mode(self):
        script = INSTALLER.read_text(encoding="utf-8")
        self.assertIn('--live-host) live_host=true', script)
        repository = script[script.index('if [[ "$live_host" == false ]]; then'):
                            script.index('install_live_docker_packages()')]
        self.assertIn('curl -fsSL', repository)
        self.assertIn('rm', script[script.index('# Cleanup custom repositories'):])
        self.assertIn('> $REPO_PATH', repository)
        self.assertIn('apt-get update', repository)

        services = script[script.index('if [[ "$live_host" == true ]]; then\n    if ! getent group docker'):
                          script.index('# Download amazon-ecr-credential-helper')]
        live, image = services.split('\nelse\n', 1)
        for operation in ('systemctl', 'systemd-tmpfiles', 'docker pull', 'docker info',
                          '/etc/tmpfiles.d/docker.conf', '/etc/systemd/system'):
            with self.subTest(operation=operation):
                self.assertNotIn(operation, live)
                self.assertIn(operation, image)
        cleanup = script[script.index('# Cleanup custom repositories') - 45:]
        self.assertIn('if [[ "$live_host" == false ]]; then', cleanup)


@unittest.skipUnless(os.name == "posix" and shutil.which("bash"), "POSIX Bash is unavailable")
class LiveDockerPackages(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.calls = self.root / "calls"
        self.stub("dpkg-query", '''
case " $INSTALLED " in
  *" $3 "*) printf installed ;;
  *) exit 1 ;;
esac
''')
        self.stub("apt-cache", '''
printf 'example | 5:28.0.4-1~ubuntu.24.04~noble | repository noble/stable\n'
''')
        self.stub("apt-get", '''
printf '%s | %s | %s\n' "$*" "${DEBIAN_FRONTEND:-}" "${NEEDRESTART_MODE:-}" >> "$CALLS"
case "$1" in
  update) exit 0 ;;
  -s) printf '%s\n' "$SIMULATION" ;;
  -y) exit 0 ;;
  *) exit 64 ;;
esac
''')

    def stub(self, name, content):
        path = self.bin / name
        path.write_text("#!/bin/sh\n" + content, encoding="utf-8")
        path.chmod(0o755)

    def run_install(self, installed="", simulation="Inst docker-ce (28.0.4 repository)"):
        script = INSTALLER.read_text(encoding="utf-8")
        match = re.search(r"(?ms)^install_live_docker_packages\(\) \{\n.*?^\}\n", script)
        self.assertIsNotNone(match)
        prelude = '''
set -e
components="containerd.io docker-ce"
os_codename=noble
get_toolset_value() {
  case "$1" in
    *containerd.io*) echo latest ;;
    *docker-ce*) echo 28.0.4 ;;
    *) return 1 ;;
  esac
}
'''
        env = {**os.environ, "PATH": str(self.bin) + os.pathsep + os.environ["PATH"],
               "CALLS": str(self.calls), "INSTALLED": installed, "SIMULATION": simulation}
        return subprocess.run(["bash", "-c", prelude + match[0] + "install_live_docker_packages"],
                              env=env, text=True, capture_output=True, timeout=15)

    def test_installed_packages_do_not_trigger_apt(self):
        result = self.run_install("containerd.io docker-ce")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.calls.exists())

    def test_only_missing_packages_are_installed_noninteractively(self):
        result = self.run_install("containerd.io")
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.calls.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(calls), 3)
        self.assertTrue(calls[0].startswith("update |"))
        self.assertIn("-s --no-install-recommends --no-upgrade --no-remove install", calls[1])
        self.assertIn("docker-ce=5:28.0.4-1~ubuntu.24.04~noble", calls[2])
        self.assertIn("--force-confold", calls[2])
        self.assertNotIn("containerd.io", calls[2])
        for call in calls:
            self.assertIn("noninteractive | l", call)

    def test_upgrades_and_removals_are_refused(self):
        for simulation in ("Inst containerd.io [1.0] (2.0 repository)", "Remv docker.io [1.0]"):
            with self.subTest(simulation=simulation):
                self.calls.unlink(missing_ok=True)
                result = self.run_install("containerd.io", simulation)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Refusing Docker installation", result.stderr)
                self.assertNotIn("-y ", self.calls.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
