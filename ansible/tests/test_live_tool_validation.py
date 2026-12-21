"""Regression checks for isolated Ubuntu tool-validation fixtures."""

from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "images/ubuntu/scripts/tests/Tools.Tests.ps1"
VALIDATION = ROOT / "ansible/ubuntu2404/roles/validation/tasks/validation_run.yml"


class LiveToolValidation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tools = TOOLS.read_text(encoding="utf-8-sig")
        cls.ninja = cls.tools.split('Describe "Ninja" {', 1)[1].split('Describe "AWF"', 1)[0]
        cls.network = cls.tools.split('It "podman networking" {', 1)[1].split(
            'It "pasta AppArmor profile', 1
        )[0]

    def test_ninja_uses_a_new_directory_and_cleans_only_that_directory(self):
        ninja = self.ninja
        self.assertNotIn("/tmp/ninjaproject", self.tools)
        self.assertIn("[System.IO.Path]::GetTempPath()", ninja)
        self.assertIn("[guid]::NewGuid()", ninja)
        self.assertIn("New-Item -Path $projectPath -ItemType Directory -ErrorAction Stop", ninja)
        self.assertNotIn("-Force", ninja.split("finally", 1)[0])
        self.assertLess(ninja.index("New-Item"), ninja.index("$created = $true"))
        self.assertIn("& cmake -G Ninja -S $projectPath -B $projectPath", ninja)
        self.assertIn("$LASTEXITCODE | Should -Be 0", ninja)
        self.assertIn("(Join-Path $projectPath 'build.ninja') | Should -Exist", ninja)
        cleanup = ninja.split("finally", 1)[1]
        self.assertIn("if ($created)", cleanup)
        self.assertIn("Remove-Item -LiteralPath $projectPath -Recurse -Force -ErrorAction Stop", cleanup)
        self.assertEqual(ninja.count("Remove-Item"), 1)

    def test_live_network_validation_is_read_only(self):
        live = self.network.split("        $networkToken =", 1)[0]
        self.assertIn("if ($env:LIVE_HOST_PROVISIONING -eq 'true')", live)
        self.assertIn("& podman network ls", live)
        self.assertIn("$LASTEXITCODE | Should -Be 0", live)
        self.assertIn("return", live)
        self.assertNotIn("network create", live)
        self.assertNotIn("network rm", live)
        self.assertIn("'LIVE_HOST_PROVISIONING': 'true'", VALIDATION.read_text(encoding="utf-8-sig"))

    def test_image_network_cleanup_checks_ownership_and_never_forces_removal(self):
        network = self.network
        self.assertIn("[guid]::NewGuid()", network)
        self.assertIn('"runner-test-$networkToken"', network)
        self.assertIn('--label "runner-validation=$networkToken"', network)
        self.assertLess(network.index("network create"), network.index("$created = $true"))
        cleanup = network.split("finally", 1)[1]
        self.assertIn("if ($created)", cleanup)
        self.assertIn("& podman network inspect $networkName", cleanup)
        self.assertIn("$networks[0].name -ne $networkName", cleanup)
        self.assertIn("$networks[0].labels.'runner-validation' -ne $networkToken", cleanup)
        self.assertLess(cleanup.index("leaving it untouched"), cleanup.index("network rm"))
        self.assertEqual(network.count("network rm"), 1)
        self.assertIn("& podman network rm $networkName", cleanup)
        self.assertNotIn("--force", cleanup)
        self.assertNotIn("test-net", network)

    def test_docker_privilege_escalation_uses_the_distro_executable(self):
        docker = self.tools.split('Describe "Docker" {', 1)[1].split('Describe "Ansible"', 1)[0]
        self.assertNotIn("sudo docker", docker)
        self.assertEqual(docker.count("sudo /usr/bin/docker version"), 6)

    def test_live_validation_avoids_untrusted_homebrew_and_nvm_scripts(self):
        self.assertIn('Describe "Homebrew" -Skip:($env:LIVE_HOST_PROVISIONING -eq \'true\')', self.tools)
        nvm = self.tools.split('Describe "nvm" {', 1)[1].split('Describe "Python"', 1)[0]
        self.assertNotIn("/etc/skel", nvm)
        self.assertIn("NVM_DIR=/opt/runner-provisioning/nvm", nvm)
        self.assertIn("/usr/bin/env -i", nvm)
        self.assertIn('/bin/bash --noprofile --norc -c', nvm)
        self.assertIn('$LASTEXITCODE | Should -Be 0', nvm)


if __name__ == "__main__":
    unittest.main()
