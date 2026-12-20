"""Regression checks for Docker group stability during Ubuntu provisioning."""

import configparser
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
INSTALLER = ROOT / "images/ubuntu/scripts/build/install-docker.sh"
ROLE = ROOT / "ansible/ubuntu2404/roles/container_tools/tasks/main.yml"


class DockerGroupConfiguration(unittest.TestCase):
    def test_both_playbooks_use_the_shared_role(self):
        for release in ("ubuntu2404", "ubuntu2604"):
            with self.subTest(release=release):
                directory = ROOT / "ansible" / release
                config = configparser.ConfigParser(interpolation=None)
                config.read(directory / "ansible.cfg", encoding="utf-8")
                roles_path = directory / config["defaults"]["roles_path"]
                self.assertEqual(
                    (roles_path / "container_tools/tasks/main.yml").resolve(),
                    ROLE.resolve(),
                )
                playbook = (directory / "playbooks" / f"{release}.yml").read_text(
                    encoding="utf-8"
                )
                self.assertRegex(playbook, r"(?m)^\s+- role: container_tools\s*$")

    def test_socket_permissions_are_applied_only_after_socket_check(self):
        tasks = ROLE.read_text(encoding="utf-8")

        def task(name):
            match = re.search(
                rf"(?ms)^- name: {re.escape(name)}\n(.*?)(?=^- name:|\Z)",
                tasks,
            )
            self.assertIsNotNone(match, name)
            return match[1]

        inspect = task("Inspect the Docker socket")
        require = task("Require a Docker socket before changing its permissions")
        permission = task("Ensure the Docker socket is accessible to the Docker group")
        self.assertIn("ansible.builtin.stat:", inspect)
        self.assertIn("path: /var/run/docker.sock", inspect)
        self.assertIn("follow: true", inspect)
        self.assertIn("ansible.builtin.assert:", require)
        self.assertIn("_docker_socket.stat.issock | default(false)", require)
        self.assertIn("ansible.builtin.file:", permission)
        self.assertIn("path: /var/run/docker.sock", permission)
        self.assertIn("state: file", permission)
        self.assertIn("group: docker", permission)
        self.assertIn("mode: '0660'", permission)
        self.assertLess(tasks.index(inspect), tasks.index(require))
        self.assertLess(tasks.index(require), tasks.index(permission))


@unittest.skipUnless(shutil.which("bash"), "Bash is unavailable")
class DockerGroupInstaller(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.state = self.root / "group"
        self.calls = self.root / "calls"
        self.write_stub(
            "getent",
            """#!/bin/sh
printf '%s\\n' "getent $*" >> "$CALLS"
[ "$#" -eq 2 ] && [ "$1" = group ] && [ "$2" = docker ] || exit 64
[ -f "$GROUP_STATE" ] || exit 2
cat "$GROUP_STATE"
""",
        )
        self.write_stub(
            "groupadd",
            """#!/bin/sh
printf '%s\\n' "groupadd $*" >> "$CALLS"
[ "$#" -eq 2 ] && [ "$1" = --system ] && [ "$2" = docker ] || exit 64
[ "${FAIL_GROUPADD:-0}" = 0 ] || exit 42
[ ! -f "$GROUP_STATE" ] || exit 9
printf '%s\\n' 'docker:x:987:' > "$GROUP_STATE"
""",
        )

    def write_stub(self, name, content):
        path = self.bin / name
        path.write_text(content, encoding="utf-8")
        path.chmod(0o755)

    def run_group_block(self, repeats=1, fail=False):
        script = INSTALLER.read_text(encoding="utf-8")
        match = re.search(
            r"(?ms)^if ! getent group docker >/dev/null; then\n.*?^fi[ \t]*$",
            script,
        )
        self.assertIsNotNone(match, "Docker group preservation block is missing")
        self.assertNotRegex(script, r"(?m)^\s*groupmod\b")
        env = {
            **os.environ,
            "PATH": str(self.bin) + os.pathsep + os.environ.get("PATH", ""),
            "GROUP_STATE": str(self.state),
            "CALLS": str(self.calls),
            "FAIL_GROUPADD": "1" if fail else "0",
        }
        return subprocess.run(
            ["bash", "-e", "-c", (match[0] + "\n") * repeats + "echo completed"],
            env=env,
            text=True,
            capture_output=True,
            timeout=15,
        )

    def test_existing_group_is_preserved_on_reruns(self):
        self.state.write_text("docker:x:111:\n", encoding="utf-8")
        result = self.run_group_block(repeats=2)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.state.read_text(encoding="utf-8"), "docker:x:111:\n")
        self.assertEqual(self.calls.read_text().splitlines(), ["getent group docker"] * 2)

    def test_missing_group_is_created_once(self):
        result = self.run_group_block(repeats=2)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.state.read_text(encoding="utf-8"), "docker:x:987:\n")
        self.assertEqual(
            self.calls.read_text().splitlines(),
            ["getent group docker", "groupadd --system docker", "getent group docker"],
        )

    def test_group_creation_failure_stops_installation(self):
        result = self.run_group_block(fail=True)
        self.assertEqual(result.returncode, 42, result.stdout + result.stderr)
        self.assertNotIn("completed", result.stdout)
        self.assertFalse(self.state.exists())


if __name__ == "__main__":
    unittest.main()
