"""Check the live-host safeguards shared by both Ubuntu playbooks."""
import configparser
from pathlib import Path
import unittest


ANSIBLE = Path(__file__).resolve().parents[1]
POST_INSTALL = ANSIBLE / "ubuntu2404/roles/post_install/tasks/main.yml"


def task(text, name):
    """Return a single task without requiring a YAML parser."""
    return text.split("- name: " + name, 1)[1].split("\n- name:", 1)[0]


class LiveProvisioning(unittest.TestCase):
    def test_play_environment_exposes_live_mode_only_for_live_hosts(self):
        for release in ("ubuntu2404", "ubuntu2604"):
            with self.subTest(release=release):
                play = (ANSIBLE / release / f"playbooks/{release}.yml").read_text()
                self.assertIn("'LIVE_HOST_PROVISIONING': 'true'", play)
                self.assertIn("'NEEDRESTART_MODE': 'l'", play)
                self.assertIn("if (live_host_provisioning | default(false) | bool) else {}", play)

    def test_live_provisioning_preserves_system_limits_and_apt_sources(self):
        roles = ANSIBLE / "ubuntu2404/roles"
        base = (roles / "system_base/tasks/main.yml").read_text()
        limits = task(base, "Configure system limits")
        self.assertIn("when: not (live_host_provisioning | default(false) | bool)", limits)
        repos = (roles / "microsoft_repos/tasks/main.yml").read_text()
        sources = task(repos, "Configure APT sources")
        settings = task(repos, "Configure APT settings")
        live = task(repos, "Refresh the live APT cache without changing sources")
        self.assertIn("configure-apt-sources.sh", sources)
        self.assertIn("when: not (live_host_provisioning | default(false) | bool)", sources)
        self.assertIn("configure-apt.sh --live-host", live)
        self.assertIn("when: live_host_provisioning | default(false) | bool", live)
        self.assertIn("configure-apt.sh", settings)
        self.assertIn("when: not (live_host_provisioning | default(false) | bool)", settings)

    def test_live_host_preserves_logs_and_only_reboots_when_required(self):
        tasks = POST_INSTALL.read_text()
        inspect = task(tasks, "Inspect the reboot requirement on a live host")
        reboot = task(tasks, "Reboot system")
        cleanup = task(tasks, "Run cleanup")
        self.assertIn("path: /run/reboot-required", inspect)
        self.assertIn("register: live_host_reboot_required", inspect)
        self.assertIn("when: live_host_provisioning | default(false) | bool", inspect)
        self.assertIn("ansible.builtin.reboot:", reboot)
        self.assertIn("not (live_host_provisioning | default(false) | bool) or", reboot)
        self.assertIn("live_host_reboot_required.stat.exists | default(false)", reboot)
        self.assertIn("not (live_host_defer_reboot | default(false) | bool)", reboot)
        deferred = task(tasks, "Report the deferred live host reboot")
        self.assertIn("live_host_defer_reboot | default(false) | bool", deferred)
        self.assertIn("live_host_reboot_required.stat.exists | default(false)", deferred)
        self.assertIn("ansible.builtin.shell:", cleanup)
        self.assertIn("when: not (live_host_provisioning | default(false) | bool)", cleanup)
        self.assertLess(tasks.index("- name: Inspect the reboot"), tasks.index("- name: Reboot system"))

    def test_reboot_deferral_requires_live_provisioning(self):
        preflight = (POST_INSTALL.parents[2] / "system_base/tasks/require_protected_opt.yml").read_text()
        gate = task(preflight, "Require live provisioning when deferring a reboot")
        self.assertIn("not (live_host_defer_reboot | default(false) | bool) or", gate)
        self.assertIn("live_host_provisioning | default(false) | bool", gate)

    def test_both_releases_use_the_same_post_install_role(self):
        for release in ("ubuntu2404", "ubuntu2604"):
            with self.subTest(release=release):
                directory = ANSIBLE / release
                config = configparser.ConfigParser(interpolation=None)
                config.read(directory / "ansible.cfg")
                roles = directory / config["defaults"]["roles_path"]
                self.assertEqual((roles / "post_install/tasks/main.yml").resolve(), POST_INSTALL.resolve())
                playbook = (directory / f"playbooks/{release}.yml").read_text()
                self.assertRegex(playbook, r"(?m)^    - role: post_install\s*$")


if __name__ == "__main__":
    unittest.main()
