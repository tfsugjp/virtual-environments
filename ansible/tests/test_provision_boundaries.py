"""Check provisioning order and privilege boundaries for Ubuntu builds."""

import unittest
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[2]
ROLES = ROOT / "ansible/ubuntu2404/roles"
TEMPLATES = ROOT / "images/ubuntu/templates"


class ProvisionBoundaries(unittest.TestCase):
    def test_packer_stages_uploads_before_privileged_execution(self):
        for release in ("24_04", "24_04-arm64", "26_04", "26_04-arm64"):
            with self.subTest(release=release):
                template = (TEMPLATES / f"build.ubuntu-{release}.pkr.hcl").read_text()
                opt = template.index("check-opt-permissions.sh")
                cache = template.index("/opt/hostedtoolcache\"", opt)
                ghcup = template.index("/usr/local/.ghcup\"", cache)
                vcpkg = template.index("/usr/local/share/vcpkg\"", ghcup)
                mkdir = template.index("mkdir -m 0700", vcpkg)
                uploads = template.index('destination = "/var/tmp/runner-image-upload/helpers"', mkdir)
                stage = template.index("stage-image-generation.py", uploads)
                install = template.index("configure-apt-mock.sh", stage)
                self.assertLess(opt, cache)
                self.assertLess(cache, ghcup)
                self.assertLess(ghcup, vcpkg)
                self.assertLess(vcpkg, mkdir)
                self.assertLess(uploads, stage)
                self.assertLess(stage, install)
                for directory in ("helpers", "installers", "post-gen", "tests",
                                  "docs-gen", "docs-gen/software-report-base"):
                    self.assertIn(f"/var/tmp/runner-image-upload/{directory}", template[mkdir:uploads])
                self.assertIn('source      = "${path.root}/../scripts/helpers/"', template)
                self.assertIn('source      = "${path.root}/../scripts/build/"', template)
                self.assertIn("AGENT_TOOLSDIRECTORY=/opt/hostedtoolcache "
                              "RUNNER_TOOL_CACHE=/opt/hostedtoolcache", template)
                self.assertIn("export PATH=/usr/sbin:/usr/bin:/sbin:/bin:/usr/local/sbin:/usr/local/bin", template)
                self.assertIn("execute_command = \"/usr/bin/sudo /usr/bin/bash '{{ .Path }}'\"", template)

    def test_ruby_install_uses_private_staging(self):
        tasks = yaml.safe_load((ROLES / "development_tools/tasks/ruby_install_one.yml").read_text())
        install = next(task for task in tasks if task["name"] == "Install Ruby into the protected toolcache")
        block = install["block"]
        names = [task["name"] for task in block]
        self.assertEqual(block[0]["ansible.builtin.tempfile"]["path"], "/opt")
        self.assertLess(names.index("Download Ruby archive to private staging"),
                        names.index("Extract Ruby archive into private staging"))
        self.assertLess(names.index("Verify the extracted Ruby tree"), names.index("Publish the Ruby installation"))
        self.assertIn("Remove private Ruby staging", install["always"][0]["name"])
        self.assertNotIn("/tmp/", str(block))

    def test_runner_environment_requires_explicit_opt_in(self):
        defaults = yaml.safe_load((ROLES / "container_tools/defaults/main.yml").read_text())
        self.assertTrue(defaults["container_tools_configure_runner_toolcache"])
        self.assertFalse(defaults["container_tools_restart_services"])
        tasks = yaml.safe_load((ROLES / "container_tools/tasks/runner_toolcache.yml").read_text())
        by_name = {task["name"]: task for task in tasks}
        gate = by_name["Require an installed runner service"]
        self.assertIn("ansible_facts.services", str(gate))
        identity = by_name["Require the expected runner identity and a safe working directory"]
        self.assertIn("User=gha-runner", str(identity))
        dropin = by_name["Configure the runner service runtime cache"]
        self.assertIn("RUNNER_TOOL_CACHE=/opt/runner-toolcache", dropin["ansible.builtin.copy"]["content"])
        env = by_name["Set runtime cache variables in the runner environment"]
        self.assertEqual(env["become_user"], "gha-runner")
        self.assertTrue(env["no_log"])
        self.assertEqual(env["notify"], "Restart GitHub Actions runner after toolcache changes")

    def test_validation_uses_only_canonical_tool_paths(self):
        tasks = yaml.safe_load((ROLES / "validation/tasks/validation_run.yml").read_text())
        by_name = {task["name"]: task for task in tasks}
        environment = by_name["Set the protected validation environment"]["ansible.builtin.set_fact"]["_validation_build_environment"]
        self.assertEqual(environment["ANDROID_SDK_ROOT"], "/usr/local/lib/android/sdk")
        self.assertEqual(environment["VCPKG_ROOT"], "/usr/local/share/vcpkg")
        self.assertEqual(environment["GIT_CONFIG_VALUE_0"], environment["VCPKG_ROOT"])
        self.assertIn("/usr/local/share/vcpkg:", environment["PATH"])
        for name in ("Generate software report", "Run all tests",
                     "Configure system settings", "Post-build validation"):
            task = by_name.get(name)
            if task is None:
                task = next(t for t in by_name["Generate and collect validation outputs"]["block"]
                            if t["name"] == name)
            self.assertIn("_validation_build_environment", task["environment"])
        for release in ("24_04", "24_04-arm64", "26_04", "26_04-arm64"):
            with self.subTest(release=release):
                template = (TEMPLATES / f"build.ubuntu-{release}.pkr.hcl").read_text()
                report_start = template.index("Generate-SoftwareReport")
                report = template[template.rindex('provisioner "shell" {', 0, report_start):report_start]
                self.assertIn('"ANDROID_SDK_ROOT=/usr/local/lib/android/sdk"', report)
                self.assertIn('"VCPKG_ROOT=/usr/local/share/vcpkg"', report)
                self.assertIn('"GIT_CONFIG_VALUE_0=/usr/local/share/vcpkg"', report)
                self.assertIn("unset ANDROID_NDK", report)
                self.assertIn("--local-bin", template[:template.index("mkdir -m 0700")])

    def test_runner_runtime_environment_is_allowlisted_and_unprivileged(self):
        validation = yaml.safe_load((ROLES / "validation/tasks/validation_run.yml").read_text())
        include = next(task for task in validation
                       if task["name"] == "Configure the selected runner's runtime environment")
        self.assertIn("_runner_environment is defined", include["when"])
        tasks = yaml.safe_load((ROLES / "validation/tasks/runner_runtime_environment.yml").read_text())
        by_name = {task["name"]: task for task in tasks}
        self.assertTrue(by_name["Read system environment without logging secrets"]["no_log"])
        self.assertEqual(by_name["Read existing runner environment without logging secrets"]["become_user"], "gha-runner")
        update = by_name["Set managed runtime settings in the runner environment"]
        self.assertEqual(update["become_user"], "gha-runner")
        self.assertTrue(update["no_log"])
        self.assertEqual(update["notify"], "Restart GitHub Actions runner after toolcache changes")
        self.assertIn("Validate previously managed runner environment values", by_name)
