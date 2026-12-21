"""Check provisioning order and privilege boundaries for Ubuntu builds."""

import ast
import re
import unittest
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[2]
ROLES = ROOT / "ansible/ubuntu2404/roles"
TEMPLATES = ROOT / "images/ubuntu/templates"


class ProvisionBoundaries(unittest.TestCase):
    def test_live_installer_flags_are_scoped_to_supported_scripts(self):
        tasks = yaml.safe_load((ROLES / "development_tools/tasks/main.yml").read_text())
        by_name = {task["name"]: task for task in tasks}
        required = {
            "batch 1 - Cloud & Container": {"install-azure-cli.sh", "install-container-tools.sh",
                                           "install-kubernetes-tools.sh"},
            "batch 2 - Compilers": {"install-clang.sh", "install-swift.sh", "install-gcc-compilers.sh",
                                    "install-gfortran.sh"},
            "batch 3 - Languages - Part 1": {"install-java-tools.sh", "install-rust.sh", "install-php.sh"},
            "batch 4 - Languages - Part 2": {"install-nvm.sh", "install-python.sh", "install-pypy.sh"},
            "batch 6 - Web & Browsers": {"install-apache.sh", "install-nginx.sh", "install-google-chrome.sh",
                                        "install-microsoft-edge.sh"},
            "batch 8 - Misc Tools": {"install-git.sh", "install-git-lfs.sh", "install-github-cli.sh",
                                     "install-dotnetcore-sdk.sh", "install-zstd.sh", "configure-dpkg.sh"},
        }
        for batch, expected in required.items():
            with self.subTest(batch=batch):
                task = by_name["Install development tools (" + batch + ")"]
                command = task["ansible.builtin.shell"]
                self.assertIn("live_host_provisioning | default(false) | bool", command)
                self.assertIn("'--live-host'", command)
                match = re.search(r"\(item \| basename\) in (\[[^\]]+\])", command)
                self.assertIsNotNone(match)
                flagged = set(ast.literal_eval(match[1]))
                installed = {item.rsplit('/', 1)[-1] for item in task["loop"]}
                self.assertTrue(expected <= flagged <= installed)

        ruby = by_name["Install Ruby (runner-images script)"]["ansible.builtin.shell"]
        self.assertIn("install-ruby.sh", ruby)
        self.assertIn("'--live-host' if (live_host_provisioning | default(false) | bool)", ruby)
        databases = by_name["Install development tools (batch 5 - Databases)"]["ansible.builtin.shell"]
        self.assertIn("'--live-host' if (live_host_provisioning | default(false) | bool)", databases)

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
                self.assertIn("export IMAGE_BUILD_PROVISIONING_PATH=true PATH=/opt/runner-provisioning/bin:/usr/sbin:/usr/bin:/sbin:/bin", template)
                self.assertNotIn("/usr/local/sbin:/usr/local/bin", template)
                self.assertIn("/usr/bin/sudo /usr/bin/env PATH=/usr/sbin:/usr/bin:/sbin:/bin /usr/bin/bash", template)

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
        self.assertEqual(environment["HELPER_SCRIPTS"], "{{ helper_script_folder }}")
        self.assertEqual(environment["ANDROID_SDK_ROOT"], "/usr/local/lib/android/sdk")
        self.assertEqual(environment["VCPKG_ROOT"], "/usr/local/share/vcpkg")
        self.assertEqual(environment["GIT_CONFIG_VALUE_0"], environment["VCPKG_ROOT"])
        self.assertIn("/usr/local/share/vcpkg:", environment["PATH"])
        self.assertIn("/opt/runner-provisioning/bin", environment["PATH"].split(":"))
        self.assertNotIn("/usr/local/bin", environment["PATH"].split(":"))
        self.assertNotIn("/usr/local/sbin", environment["PATH"].split(":"))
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
                self.assertIn("--provisioning-bin", template[:template.index("mkdir -m 0700")])
                self.assertIn("/opt/runner-provisioning/bin", report)
                self.assertNotIn("/usr/local/bin", report)

    def test_runner_runtime_environment_is_allowlisted_and_unprivileged(self):
        validation = yaml.safe_load((ROLES / "validation/tasks/validation_run.yml").read_text())
        include = next(task for task in validation
                       if task["name"] == "Configure the selected runner's runtime environment")
        self.assertIn("_runner_environment is defined", include["when"])
        tasks = yaml.safe_load((ROLES / "validation/tasks/runner_runtime_environment.yml").read_text())
        by_name = {task["name"]: task for task in tasks}
        self.assertTrue(by_name["Read system environment without logging secrets"]["no_log"])
        self.assertEqual(by_name["Read existing runner environment without logging secrets"]["become_user"], "{{ _runtime_service_user }}")
        update = by_name["Set managed runtime settings in the runner environment"]
        self.assertEqual(update["become_user"], "{{ _runtime_service_user }}")
        self.assertTrue(update["no_log"])
        self.assertEqual(update["notify"], "Restart GitHub Actions runner after toolcache changes")
        self.assertIn("Validate previously managed runner environment values", by_name)
        path_update = by_name["Prepend the protected provisioning tools to the runner PATH"]
        self.assertEqual(path_update["become_user"], "{{ _runtime_service_user }}")
        self.assertTrue(path_update["no_log"])
        self.assertIn("_runtime_effective_path", path_update["ansible.builtin.lineinfile"]["line"])
        self.assertIn("reject('equalto', '/opt/runner-provisioning/bin')",
                      str(by_name["Record the updated runner PATH"]))
        self.assertIn("_runtime_runner_paths", str(by_name["Preserve the existing runner PATH or inherit the system PATH"]))
        self.assertIn("_runtime_service_path", str(by_name["Preserve the existing runner PATH or inherit the system PATH"]))
        self.assertEqual(by_name["Read the runner service PATH file without logging it"]["become_user"], "{{ _runtime_service_user }}")
        path_file = by_name["Keep the runner service PATH file consistent"]
        self.assertTrue(path_file["no_log"])
        self.assertEqual(path_file["become_user"], "{{ _runtime_service_user }}")
        self.assertIn("_runtime_effective_path", path_file["ansible.builtin.copy"]["content"])
        self.assertIn("/opt/runner-actionarchivecache/[0-9a-f]{64}",
                      str(by_name["Validate vcpkg and action cache runtime settings"]))
        self.assertNotIn("_runtime_canonical_tools", str(tasks))
        live = next(t for t in validation if t["name"] == "Configure each live runner's runtime environment")
        self.assertIn("actions[.]runner|vsts[.]agent", live["loop"])
        self.assertIn("azpagent", live["vars"]["_runtime_service_user"])

    def test_live_apt_tasks_use_the_guarded_installer(self):
        for file, name in (
            ("powershell/tasks/main.yml", "Install missing vital APT packages on a live host"),
            ("development_tools/tasks/main.yml", "Ensure python-is-python3 on a live host"),
            ("development_tools/tasks/main.yml", "Install missing common APT packages on a live host"),
        ):
            with self.subTest(task=name):
                tasks = yaml.safe_load((ROLES / file).read_text())
                task = next(t for t in tasks if t["name"] == name)
                self.assertIn("install_live_apt_packages", task["ansible.builtin.shell"])
                self.assertIn("/install.sh", task["ansible.builtin.shell"])
                self.assertIn("live_host_provisioning", task["when"])
                self.assertEqual(task["args"]["executable"], "/bin/bash")
        toolset = yaml.safe_load((ROLES / "toolset_configuration/tasks/main.yml").read_text())
        powershell = yaml.safe_load((ROLES / "powershell/tasks/main.yml").read_text())
        for tasks, name in ((powershell, "Install PowerShell modules"),
                            (toolset, "Install toolset"), (toolset, "Configure toolset")):
            with self.subTest(task=name):
                task = next(t for t in tasks if t["name"] == name)
                flag = task["environment"]["LIVE_HOST_PROVISIONING"]
                self.assertIn("live_host_provisioning | default(false) | bool", flag)
                self.assertIn("ternary('true', 'false')", flag)

    def test_live_validation_uses_verified_private_powershell_modules(self):
        tasks = yaml.safe_load((ROLES / "validation/tasks/validation_run.yml").read_text())
        by_name = {task["name"]: task for task in tasks}
        verify = by_name["Verify protected PowerShell module trees for live validation"]
        self.assertIn("live_host_provisioning", verify["when"])
        self.assertEqual(verify["loop"], [
            "/opt/runner-provisioning/powershell-az-modules",
            "/opt/runner-provisioning/powershell-modules",
            "/opt/microsoft/powershell/7/Modules",
        ])
        environment = by_name["Use protected PowerShell modules for live validation"]
        self.assertIn("live_host_provisioning", environment["when"])
        self.assertTrue(environment["no_log"])
        self.assertIn("LIVE_HOST_PROVISIONING", str(environment))
        self.assertIn(":".join(verify["loop"]), str(environment))
        verify_bin = by_name["Verify the protected provisioning bin for live validation"]
        self.assertIn("--provisioning-bin", verify_bin["ansible.builtin.command"]["argv"])
        self.assertIn("live_host_provisioning", verify_bin["when"])
        live_path = "/usr/local/share/vcpkg:/opt/runner-provisioning/bin:/usr/local/.ghcup/bin:/usr/sbin:/usr/bin:/sbin:/bin"
        self.assertIn(live_path, str(environment))
        self.assertLess(tasks.index(verify_bin), tasks.index(environment))
        outputs = by_name["Generate and collect validation outputs"]["block"]
        for task in (next(t for t in outputs if t["name"] == "Generate software report"),
                     next(t for t in outputs if t["name"] == "Run all tests"),
                     by_name["Post-build validation"]):
            self.assertIn("_validation_build_environment", task["environment"])

    def test_validation_uses_verified_haskell_tools(self):
        tasks = yaml.safe_load((ROLES / "validation/tasks/validation_run.yml").read_text())
        by_name = {task["name"]: task for task in tasks}
        verify = by_name["Verify the protected Haskell installation for validation"]
        self.assertIn("/usr/local/.ghcup", verify["ansible.builtin.command"]["argv"])
        self.assertIn("check-build-toolcache.py", str(verify))
        required = by_name["Require the protected Haskell executables"]
        self.assertEqual(required["loop"], ["ghcup", "cabal", "ghc"])
        environment = by_name["Set the protected validation environment"]["ansible.builtin.set_fact"]
        self.assertIn("/usr/local/.ghcup/bin", environment["_validation_build_environment"]["PATH"].split(":"))
        self.assertEqual(environment["_validation_build_environment"]["GHCUP_INSTALL_BASE_PREFIX"], "/usr/local")
        self.assertLess(tasks.index(verify), tasks.index(by_name["Set the protected validation environment"]))

    def test_live_runner_preserves_existing_powershell_module_paths(self):
        tasks = yaml.safe_load((ROLES / "validation/tasks/runner_runtime_environment.yml").read_text())
        by_name = {task["name"]: task for task in tasks}
        select = by_name["Select existing PowerShell module paths for live runners"]
        self.assertTrue(select["no_log"])
        self.assertIn("_runtime_existing_environment", str(select))
        update = by_name["Set the live runner's PowerShell module path"]
        self.assertTrue(update["no_log"])
        self.assertEqual(update["become_user"], "{{ _runtime_service_user }}")
        self.assertIn("_runtime_effective_module_path", update["ansible.builtin.lineinfile"]["line"])
        original = by_name["Preserve the existing live PowerShell module path"]
        self.assertIn("/opt/runner-provisioning/powershell-az-modules", str(original))
        self.assertIn("/opt/runner-provisioning/powershell-modules", str(original))
        self.assertIn("_runtime_original_module_path.split(':')", str(by_name["Record the protected live PowerShell module path"]))
