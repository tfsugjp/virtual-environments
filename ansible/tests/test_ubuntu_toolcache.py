"""Check that Ubuntu installers and validation receive the toolcache path."""
import unittest
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[2]
ROLES = ROOT / "ansible/ubuntu2404/roles"


def read_yaml(path):
    return yaml.safe_load(path.read_text())


def iter_tasks(tasks):
    for task in tasks:
        yield task
        for section in ("block", "rescue", "always"):
            yield from iter_tasks(task.get(section, []))


def task_command_text(task):
    parts = [str(task.get("loop", ""))]
    for action in ("ansible.builtin.shell", "ansible.builtin.command"):
        command = task.get(action, "")
        if isinstance(command, dict):
            parts.extend((str(command.get("cmd", "")), str(command.get("argv", ""))))
        else:
            parts.append(str(command))
    return " ".join(parts)


class UbuntuToolcache(unittest.TestCase):
    def test_build_and_runtime_directories_are_separate(self):
        script = (ROOT / "images/ubuntu/scripts/build/configure-environment.sh").read_text()
        for variable in ("AGENT_TOOLSDIRECTORY", "RUNNER_TOOL_CACHE"):
            self.assertIn(f'set_etc_environment_variable "{variable}" "/opt/runner-toolcache"', script)
        for target in ("ubuntu2404", "ubuntu2604"):
            with self.subTest(target=target):
                variables = read_yaml(ROOT / f"ansible/{target}/group_vars/ubuntu.yml")
                self.assertEqual(variables["agent_tools_directory"], "/opt/hostedtoolcache")
                play = read_yaml(ROOT / f"ansible/{target}/playbooks/{target}.yml")[0]
                environment = play["environment"]
                if isinstance(environment, str):
                    self.assertIn("'AGENT_TOOLSDIRECTORY': agent_tools_directory", environment)
                    self.assertIn("'RUNNER_TOOL_CACHE': agent_tools_directory", environment)
                    self.assertIn("NEEDRESTART_MODE", environment)
                    self.assertIn("live_host_provisioning", environment)
                else:
                    self.assertEqual(environment["AGENT_TOOLSDIRECTORY"], "{{ agent_tools_directory }}")
                    self.assertEqual(environment["RUNNER_TOOL_CACHE"], "{{ agent_tools_directory }}")

    def test_preflight_runs_before_provisioning(self):
        preflight = read_yaml(ROLES / "system_base/tasks/require_protected_opt.yml")
        names = [task["name"] for task in preflight]
        self.assertLess(names.index("Require a protected system tools directory"),
                        names.index("Verify the build toolcache before any changes"))
        self.assertLess(names.index("Require protected system directories"),
                        names.index("Verify the build toolcache before any changes"))
        for task in preflight:
            if task["name"].startswith("Verify "):
                self.assertIn("ansible.builtin.script", task)
                self.assertEqual(task["ansible.builtin.script"]["executable"], "/usr/bin/python3 -I")
                self.assertFalse(task["changed_when"])
        for target in ("ubuntu2404", "ubuntu2604"):
            play = read_yaml(ROOT / f"ansible/{target}/playbooks/{target}.yml")[0]
            repair, guard = play["pre_tasks"][:2]
            self.assertIn("repair_protected_directory_modes.yml", repair["ansible.builtin.import_tasks"])
            self.assertEqual(repair["when"], ["live_host_provisioning | default(false) | bool",
                                              "repair_protected_directory_modes | default(false) | bool"])
            self.assertIn("always", repair["tags"])
            self.assertIn("require_protected_opt.yml", guard["ansible.builtin.import_tasks"])
            self.assertIn("always", guard["tags"])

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
            protected_environments = [
                task["ansible.builtin.set_fact"]["_validation_build_environment"]
                for task in iter_tasks(tasks)
                if "_validation_build_environment" in task.get("ansible.builtin.set_fact", {})
                and isinstance(task["ansible.builtin.set_fact"]["_validation_build_environment"], dict)
            ]
            found = set()
            for task in iter_tasks(tasks):
                command = task_command_text(task)
                matches = {name for name in names if name in command}
                if matches:
                    with self.subTest(path=path, scripts=sorted(matches)):
                        environment = task.get("environment", {})
                        if isinstance(environment, str):
                            self.assertIn("_validation_build_environment | combine", environment)
                            self.assertEqual(len(protected_environments), 1)
                            environment = protected_environments[0]
                        self.assertEqual(environment.get("AGENT_TOOLSDIRECTORY"), "{{ agent_tools_directory }}")
                    found.update(matches)
            self.assertEqual(found, names, path)

    def test_ruby_cache_is_not_group_writable(self):
        tasks = read_yaml(ROLES / "development_tools/tasks/ruby.yml")
        directory = next(task for task in tasks if task["name"] == "Ensure Ruby toolcache directory exists")
        self.assertEqual(directory["ansible.builtin.file"]["owner"], "root")
        self.assertEqual(directory["ansible.builtin.file"]["mode"], "0755")
