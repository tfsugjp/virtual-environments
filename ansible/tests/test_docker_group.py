"""Regression checks for Docker group stability during Ubuntu provisioning."""

import configparser
import os
from pathlib import Path
import re
import shlex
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


@unittest.skipUnless(shutil.which("bash"), "Bash is unavailable")
class DockerSocketPermissions(unittest.TestCase):
    def setUp(self):
        # Keep Unix socket paths short on both macOS and Linux.
        temp = tempfile.TemporaryDirectory(prefix="dg-", dir="/tmp")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.socket = self.root / "docker.sock"
        self.config = self.root / "tmpfiles" / "docker.conf"
        self.dropin_dir = self.root / "systemd" / "docker.service.d"
        self.dropin = self.dropin_dir / "90-tfsugjp-socket-permissions.conf"
        self.config.parent.mkdir()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.calls = self.root / "calls"
        self.active = self.root / "active"
        self.socket_marker = self.root / "socket-marker"
        self.env = {
            **os.environ,
            "PATH": str(self.bin) + os.pathsep + os.environ.get("PATH", ""),
            "CALLS": str(self.calls),
            "SOCKET_PATH": str(self.socket),
            "SOCKET_MARKER": str(self.socket_marker),
            "ACTIVE_STATE": str(self.active),
            "CONFIG_PATH": str(self.config),
        }
        self.stub("getent", '[ "$1" = group ] && [ "$2" = docker ]')
        self.stub("groupadd", 'echo "Unexpected groupadd" >&2; exit 42')
        self.stub("sudo", 'exec "$@"')
        self.stub("sleep", ":")
        self.stub("systemctl", """
echo "systemctl $*" >> "$CALLS"
case "$1" in
    is-active) [ -f "$ACTIVE_STATE" ] ;;
    start)
        : > "$SOCKET_PATH"
        : > "$SOCKET_MARKER"
        touch "$ACTIVE_STATE"
        ;;
    *) exit 0 ;;
esac
""")
        self.stub("systemd-tmpfiles", """
echo "tmpfiles $*" >> "$CALLS"
[ "$1" = --create ] && [ "$2" = "$CONFIG_PATH" ] || exit 64
python3 -c '
import os, stat
from pathlib import Path
path = os.environ["SOCKET_PATH"]
rule = Path(os.environ["CONFIG_PATH"]).read_text().strip().split()
assert rule == ["z", path, "0660", "-", "docker", "-", "-"]
assert Path(os.environ["SOCKET_MARKER"]).is_file()
assert stat.S_ISREG(os.lstat(path).st_mode)
if stat.S_IMODE(os.lstat(path).st_mode) != 0o660:
    os.chmod(path, 0o660)
'
""")

    def stub(self, name, body):
        path = self.bin / name
        path.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
        path.chmod(0o755)

    def run_block(self):
        script = INSTALLER.read_text(encoding="utf-8")
        match = re.search(
            r"(?ms)^# Preserve the Docker group ID.*?(?=^docker info$)", script
        )
        self.assertIsNotNone(match, "Docker socket configuration block is missing")
        block = match[0]
        # The sandbox may prohibit binding Unix sockets. A marker distinguishes
        # the simulated socket from an ordinary conflicting file.
        self.assertIn("[[ -S /run/docker.sock && ! -L /run/docker.sock ]]", block)
        block = block.replace(
            "[[ -S /run/docker.sock && ! -L /run/docker.sock ]]",
            '[[ -f "$SOCKET_MARKER" && -f /run/docker.sock && ! -L /run/docker.sock ]]',
        )
        # No system paths are accessed by the extracted block.
        for original, replacement in (
            ("/run/docker.sock", str(self.socket)),
            ("/etc/tmpfiles.d/docker.conf", str(self.config)),
            ("/etc/systemd/system/docker.service.d", str(self.dropin_dir)),
            ("/usr/bin/systemd-tmpfiles", str(self.bin / "systemd-tmpfiles")),
        ):
            block = block.replace(original, replacement)
        return subprocess.run(
            ["bash", "-e", "-c", block], env=self.env, text=True,
            capture_output=True, timeout=15,
        )

    def run_hook(self):
        content = self.dropin.read_text(encoding="utf-8")
        command = next(line for line in content.splitlines() if line.startswith("ExecStartPost="))
        self.assertTrue(command.startswith("ExecStartPost=-"))
        arguments = shlex.split(command.removeprefix("ExecStartPost=-"))
        # Substitute the socket type check for the isolated fixture.
        self.assertIn(f"-S {self.socket}", arguments[2])
        arguments[2] = arguments[2].replace(f"-S {self.socket}", f"-f {self.socket}")
        return subprocess.run(
            arguments, env=self.env,
            text=True, capture_output=True, timeout=15,
        )

    def test_start_then_apply_and_repeat_without_rewriting_config(self):
        result = self.run_block()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(self.socket_marker.is_file())
        self.assertTrue(self.socket.is_file())
        self.assertEqual(self.socket.stat().st_mode & 0o777, 0o660)
        self.assertEqual(self.config.read_text().strip(), f"z {self.socket} 0660 - docker - -")
        calls = self.calls.read_text().splitlines()
        self.assertLess(calls.index("systemctl start docker.service"),
                        calls.index(f"tmpfiles --create {self.config}"))
        config_stat, dropin_stat = self.config.stat(), self.dropin.stat()
        result = self.run_block()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.config.stat().st_mtime_ns, config_stat.st_mtime_ns)
        self.assertEqual(self.dropin.stat().st_mtime_ns, dropin_stat.st_mtime_ns)
        self.assertEqual(self.calls.read_text().count("systemctl start docker.service"), 1)
        hook = self.run_hook()
        self.assertEqual(hook.returncode, 0, hook.stdout + hook.stderr)
        self.assertEqual(self.socket.stat().st_mode & 0o777, 0o660)

    def test_migrate_only_known_legacy_configuration(self):
        self.config.write_text(f"L {self.socket} - - - - root docker 0770\n")
        result = self.run_block()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.config.read_text().strip(), f"z {self.socket} 0660 - docker - -")

    def test_unexpected_configs_are_preserved(self):
        for path in (self.config, self.dropin):
            with self.subTest(path=path):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("administrator configuration\n")
                result = self.run_block()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Refusing to overwrite", result.stderr)
                self.assertEqual(path.read_text(), "administrator configuration\n")
                path.unlink()
                self.assertFalse(self.active.exists())

    def test_configuration_symlinks_are_never_followed(self):
        target = self.root / "target"
        target.write_text("keep")
        for path in (self.config, self.dropin):
            with self.subTest(path=path):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.symlink_to(target)
                result = self.run_block()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("unexpected configuration path", result.stderr)
                self.assertTrue(path.is_symlink())
                self.assertEqual(target.read_text(), "keep")
                path.unlink()
                self.assertFalse(self.active.exists())

    def test_missing_socket_after_start_fails_without_applying_rules(self):
        self.active.touch()
        result = self.run_block()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("did not create the expected socket", result.stderr)
        self.assertNotIn("tmpfiles --create", self.calls.read_text())

    def test_socket_symlinks_and_regular_files_are_never_modified(self):
        target = self.root / "target"
        for kind in ("dangling link", "link", "file"):
            with self.subTest(kind=kind):
                if kind == "file":
                    self.socket.write_text("keep")
                else:
                    if kind == "link":
                        target.write_text("keep")
                    self.socket.symlink_to(target)
                result = self.run_block()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Refusing to modify", result.stderr)
                self.assertFalse(self.config.exists())
                self.assertFalse(self.active.exists())
                if kind == "file":
                    self.assertEqual(self.socket.read_text(), "keep")
                else:
                    self.assertTrue(self.socket.is_symlink())
                self.socket.unlink()

    def test_start_hook_skips_missing_and_symlink_paths(self):
        result = self.run_block()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.socket.unlink()
        self.calls.unlink()
        result = self.run_hook()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("skipping permission adjustment", result.stderr)
        target = self.root / "other.sock"
        target.write_text("keep")
        self.socket.symlink_to(target)
        result = self.run_hook()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(self.socket.is_symlink())
        self.assertEqual(target.read_text(), "keep")
        self.assertFalse(self.calls.exists())


if __name__ == "__main__":
    unittest.main()
