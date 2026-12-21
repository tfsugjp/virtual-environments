"""Check that live installers preserve host-wide configuration and service state."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / "images/ubuntu/scripts/build"
INSTALL_HELPER = ROOT / "images/ubuntu/scripts/helpers/install.sh"
SCRIPTS = (
    "install-mysql.sh", "install-postgresql.sh", "install-apache.sh",
    "install-nginx.sh", "install-ms-repos.sh", "configure-apt.sh",
    "configure-environment.sh",
)


@unittest.skipUnless(os.name == "posix", "Bash behavior requires a POSIX host")
class LiveInstallerSafety(unittest.TestCase):
    def test_invalid_arguments_fail_before_any_changes(self):
        for name in SCRIPTS:
            with self.subTest(script=name):
                result = subprocess.run(
                    ["bash", str(BUILD / name), "--invalid"],
                    capture_output=True, text=True, check=False,
                )
                self.assertEqual(result.returncode, 2)
                self.assertIn("Usage:", result.stderr)

    def test_live_installers_do_not_stop_disable_or_upgrade(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            bin_dir = root / "bin"
            helpers = root / "helpers"
            bin_dir.mkdir()
            helpers.mkdir()
            (helpers / "os.sh").write_text("")
            (helpers / "install.sh").write_text(
                'source "$REAL_INSTALL_HELPER"\n'
                "get_toolset_value() { echo 16; }\n"
                "invoke_tests() { :; }\n"
            )
            stub = (
                '#!/bin/sh\n'
                'name=$(basename "$0")\n'
                'printf "%s" "$name" >> "$CALL_LOG"\n'
                'for arg do printf " <%s>" "$arg" >> "$CALL_LOG"; done\n'
                'printf "\\n" >> "$CALL_LOG"\n'
                'if [ "$name" = dpkg-query ]; then printf "install ok installed\\n"; fi\n'
                'if [ "$name" = apt-get ] && [ "$1" = -s ]; then\n'
                '  [ "${APT_FAIL:-0}" = 0 ] || exit 1\n'
                '  printf "%s\\n" "${APT_PLAN:-Inst new-package (1.0 Test [amd64])}"\n'
                'fi\n'
            )
            for command in (
                "apt-get", "systemctl", "debconf-set-selections", "invoke_tests",
                "dpkg-query", "dpkg", "wget", "gpg", "grep",
            ):
                path = bin_dir / command
                path.write_text(stub)
                path.chmod(0o755)
            log = root / "calls"
            env = dict(os.environ, HELPER_SCRIPTS=str(helpers), CALL_LOG=str(log),
                       REAL_INSTALL_HELPER=str(INSTALL_HELPER))
            env["PATH"] = str(bin_dir) + os.pathsep + os.environ["PATH"]
            expected = {
                "install-mysql.sh": "mysql-server",
                "install-postgresql.sh": "postgresql-16",
                "install-apache.sh": "apache2",
                "install-nginx.sh": "nginx",
                "install-ms-repos.sh": "software-properties-common",
                "configure-apt.sh": "jq",
            }
            for name, package in expected.items():
                with self.subTest(script=name):
                    log.write_text("")
                    result = subprocess.run(
                        ["bash", str(BUILD / name), "--live-host"], env=env,
                        capture_output=True, text=True, check=False,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    calls = log.read_text().splitlines()
                    self.assertTrue(any(
                        call.startswith("apt-get ") and "<install>" in call
                        and "<-y>" in call and "<--no-upgrade>" in call
                        and "<--no-remove>" in call and f"<{package}>" in call
                        for call in calls
                    ), calls)
                    self.assertTrue(any(call.startswith("apt-get <-s>") for call in calls), calls)
                    self.assertFalse(any(
                        call.startswith(("systemctl ", "debconf-set-selections ", "dpkg "))
                        or (call.startswith("apt-get ") and any(
                            action in call for action in ("<upgrade>", "<dist-upgrade>", "<purge>")
                        ))
                        for call in calls
                    ), calls)

    def test_apt_plan_rejects_changes_and_respects_wrapper(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            log = root / "calls"
            apt = root / "apt-get"
            apt.write_text(
                '#!/bin/sh\n'
                'printf "%s\\n" "$*|$LC_ALL|$DEBIAN_FRONTEND|$NEEDRESTART_MODE" >> "$CALL_LOG"\n'
                'if [ "$1" = -s ]; then\n'
                '  [ "${APT_FAIL:-0}" = 0 ] || exit 1\n'
                '  printf "%s\\n" "$APT_PLAN"\n'
                'fi\n'
            )
            apt.chmod(0o755)
            env = dict(os.environ, CALL_LOG=str(log))
            env["PATH"] = str(root) + os.pathsep + os.environ["PATH"]
            command = [
                "bash", "-c",
                'source "$1"; apt-get() { command apt-get "$@"; }; '
                'install_live_apt_packages -o APT::Install-Recommends=false -- example-package',
                "--", str(INSTALL_HELPER),
            ]
            for plan in (
                "Remv existing [1.0]",
                "Purg existing [1.0]",
                "Inst existing:amd64 [1.0] (2.0 Test [amd64])",
            ):
                with self.subTest(plan=plan):
                    log.write_text("")
                    result = subprocess.run(command, env=dict(env, APT_PLAN=plan),
                                            capture_output=True, text=True, check=False)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertNotIn("-y ", log.read_text())
                    self.assertIn("Refusing to change", result.stderr)
            for fail in ("0", "1"):
                with self.subTest(simulation_failure=fail):
                    log.write_text("")
                    result = subprocess.run(
                        command, env=dict(env, APT_PLAN="Inst new-package (1.0 Test [amd64])",
                                          APT_FAIL=fail),
                        capture_output=True, text=True, check=False,
                    )
                    calls = log.read_text()
                    self.assertIn("-s --no-upgrade --no-remove -o APT::Install-Recommends=false", calls)
                    self.assertIn("|C|noninteractive|l", calls)
                    if fail == "0":
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertIn("-y --no-upgrade --no-remove -o APT::Install-Recommends=false", calls)
                    else:
                        self.assertNotEqual(result.returncode, 0)
                        self.assertNotIn("-y ", calls)

    def test_postgresql_policy_is_scoped_and_exclusive(self):
        script = (BUILD / "install-postgresql.sh").read_text()
        policy = script.split("<<'POLICY'\n", 1)[1].split("\nPOLICY", 1)[0]
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "policy"
            path.write_text(policy + "\n")
            for service, action, expected in (
                ("postgresql", "start", 101),
                ("postgresql@16-main.service", "restart", 101),
                ("nginx", "start", 0),
                ("postgresql", "stop", 0),
            ):
                with self.subTest(service=service, action=action):
                    result = subprocess.run(["sh", str(path), service, action], check=False)
                    self.assertEqual(result.returncode, expected)
        for guard in ("/usr/sbin/policy-rc.d", "/etc/postgresql", "/var/lib/postgresql",
                      "list-unit-files", "list-units", "pgrep -x postgres",
                      "ln -T --", "trap cleanup_pg_policy EXIT", "systemctl disable postgresql.service"):
            self.assertIn(guard, script)

    def test_live_environment_skips_host_boot_and_timer_configuration(self):
        script = (BUILD / "configure-environment.sh").read_text()
        boot_start = script.index('# https://github.com/actions/runner-images/issues/15108')
        boot_guard = script.rindex('if [[ "$live_host" != true ]]; then', 0, boot_start)
        boot_end = script.index("update-grub\nfi", boot_start)
        self.assertLess(boot_guard, boot_start)
        for setting in ("sysctl_conf=", "rootflags=", "update-grub"):
            self.assertIn(setting, script[boot_start:boot_end + len("update-grub")])
        timer_start = script.index("# Disable motd updates metadata")
        timer_guard = script.rindex('if [[ "$live_host" != true ]]; then', 0, timer_start)
        self.assertLess(timer_guard, timer_start)
        for setting in ("systemctl mask fwupd-refresh.timer", "systemctl mask tmp.mount",
                        "/etc/tmpfiles.d/tmp.conf", "dpkg-reconfigure man-db"):
            self.assertIn(setting, script[timer_start:])
        for variable in ("AGENT_TOOLSDIRECTORY", "RUNNER_TOOL_CACHE"):
            self.assertIn(
                f'set_etc_environment_variable "{variable}" "/opt/runner-toolcache"',
                script[:boot_guard],
            )
