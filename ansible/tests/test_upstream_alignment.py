"""Offline checks against the actual Packer inputs in this checkout."""
import json
import re
import subprocess
import unittest
from pathlib import Path

import yaml
from jinja2 import Environment, StrictUndefined


ROOT = Path(__file__).resolve().parents[2]
ANSIBLE = ROOT / "ansible"
ENV = Environment(undefined=StrictUndefined)
ENV.filters["basename"] = lambda path: Path(path).name


def read_yaml(path):
    return yaml.safe_load(path.read_text())


class UpstreamAlignment(unittest.TestCase):
    def test_manifest_is_the_packer_input(self):
        for os, version, template in (
            ("windows", "2025", "windows-2025"),
            ("ubuntu", "2404", "ubuntu-24_04"),
            ("ubuntu", "2604", "ubuntu-26_04"),
        ):
            with self.subTest(target=template):
                project = ANSIBLE / (os + version)
                base = ROOT / "images" / os
                variables = read_yaml(project / f"group_vars/toolset_{version}.yml")
                src = ENV.from_string(variables["_toolset_source_path"]).render(
                    playbook_dir=str(project / "playbooks"))
                packer = (base / f"templates/build.{template}.pkr.hcl").read_text()
                if os == "windows":
                    # Packer copies the directory, then moves the selected file.
                    self.assertIn('${path.root}/../toolsets"', packer)
                    normalized = packer.replace(chr(92) * 2, "/")
                    match = re.search(r"Move-Item '\$\{var.image_folder\}/(toolsets/[^']+\.json)'", normalized)
                else:
                    match = re.search(r'\$\{path.root\}/\.\./(toolsets/[^"]+\.json)', packer)
                self.assertIsNotNone(match)
                self.assertEqual(Path(src).resolve(), base / match[1])
                self.assertTrue(json.loads(Path(src).read_text())["kotlin"]["version"])

    def test_ubuntu_release_specific_installers(self):
        roles = ANSIBLE / "ubuntu2404/roles"
        tasks = read_yaml(roles / "development_tools/tasks/main.yml")
        for version in ("24.04", "26.04"):
            packer = (ROOT / "images/ubuntu/templates" /
                      f"build.ubuntu-{version.replace('.', '_')}.pkr.hcl").read_text()
            for script in ("install-julia.sh", "install-pulumi.sh", "install-miniconda.sh"):
                with self.subTest(version=version, script=script):
                    task, = [t for t in tasks if any(str(i).endswith("/" + script)
                             for i in t.get("loop", []))]
                    enabled = ENV.compile_expression(task.get("when", "true"))(
                        ubuntu_release=version, item="/installers/" + script)
                    self.assertEqual(enabled, f"/scripts/build/{script}\"" in packer)

    def test_transformed_on_premises_shell_scripts(self):
        tasks = read_yaml(ANSIBLE / "ubuntu2404/roles/system_base/tasks/main.yml")
        for name in ("configure-environment.sh", "configure-apt-sources.sh"):
            with self.subTest(name=name):
                script = (ROOT / "images/ubuntu/scripts/build" / name).read_text()
                for task in tasks:
                    op = task.get("ansible.builtin.replace", {})
                    if op.get("path", "").endswith("/" + name):
                        script = re.sub(op["regexp"], op["replace"], script, flags=re.MULTILINE)
                subprocess.run(["bash", "-n"], input=script, text=True, check=True)
                if name == "configure-environment.sh":
                    self.assertNotRegex(script, r"sed -i [^\n]*/etc/waagent\.conf")
                else:
                    for line in script.splitlines():
                        if "cp -f" in line and "/etc/cloud/templates/" in line:
                            self.assertIn("if [[ -d /etc/cloud/templates ]]", line)
