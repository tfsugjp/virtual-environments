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
        self.assertIn("ansible.builtin.shell:", cleanup)
        self.assertIn("when: not (live_host_provisioning | default(false) | bool)", cleanup)
        self.assertLess(tasks.index("- name: Inspect the reboot"), tasks.index("- name: Reboot system"))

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
