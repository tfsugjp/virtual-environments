"""Check that Ubuntu installers and validation receive the toolcache path."""
import re
import unittest
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[2]
ROLES = ROOT / "ansible/ubuntu2404/roles"


def read_yaml(path):
    return yaml.safe_load(path.read_text())


class UbuntuToolcache(unittest.TestCase):
    def test_directory_matches_upstream_configuration(self):
        script = (ROOT / "images/ubuntu/scripts/build/configure-environment.sh").read_text()
        match = re.search(r"^AGENT_TOOLSDIRECTORY=(/\S+)$", script, re.MULTILINE)
        self.assertIsNotNone(match)
        for target in ("ubuntu2404", "ubuntu2604"):
            with self.subTest(target=target):
                variables = read_yaml(ROOT / f"ansible/{target}/group_vars/ubuntu.yml")
                self.assertEqual(variables["agent_tools_directory"], match[1])

    def test_installers_and_validation_receive_directory(self):
        expected = {
            "development_tools/tasks/main.yml": {
                "install-awf.sh", "install-ruby.sh", "install-java-tools.sh",
                "install-pypy.sh", "install-codeql-bundle.sh", "install-copilot-cli.sh",
            },
            "toolset_configuration/tasks/main.yml": {"Install-Toolset.ps1", "Configure-Toolset.ps1"},
            "validation/tasks/validation_run.yml": {
                "Generate-SoftwareReport.ps1", "RunAll-Tests.ps1", "post-build-validation.sh",
            },
        }
        for path, names in expected.items():
            tasks = read_yaml(ROLES / path)
            found = set()
            for task in tasks:
                command = str(task.get("ansible.builtin.shell", ""))
                command += str(task.get("ansible.builtin.command", ""))
                command += str(task.get("loop", ""))
                matches = {name for name in names if name in command}
                if matches:
                    with self.subTest(path=path, scripts=sorted(matches)):
                        self.assertEqual(task.get("environment", {}).get("AGENT_TOOLSDIRECTORY"),
                                         "{{ agent_tools_directory }}")
                    found.update(matches)
            self.assertEqual(found, names, path)
