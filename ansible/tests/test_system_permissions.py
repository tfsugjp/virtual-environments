"""Exercise system configuration functions without changing the host."""
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[2] / "images/ubuntu/scripts/build/configure-system.sh"
ROOT = SCRIPT.parents[4]
RUBY_SCRIPT = SCRIPT.with_name("install-ruby.sh")
ENVIRONMENT_SCRIPT = SCRIPT.with_name("configure-environment.sh")
OPT_CHECK = ROOT / "images/ubuntu/scripts/helpers/check-opt-permissions.sh"


class SystemPermissions(unittest.TestCase):
    def setUp(self):
        previous_umask = os.umask(0o022)
        self.addCleanup(os.umask, previous_umask)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def run_function(self, body, *args, env=None):
        return subprocess.run(
            ["bash", "-c", 'source "$1"; shift; ' + body, "--", str(SCRIPT), *map(str, args)],
            text=True, capture_output=True, env={**os.environ, **(env or {})},
        )

    def make_stage(self, path, content="original"):
        path.mkdir(parents=True)
        for name in ("cleanup-logs.sh", "environment-variables.sh", "systemd-linger.sh"):
            (path / name).write_text(content)

    def stage(self, source, destination, extra=""):
        # The fixture lives under the writable system temporary directory.
        # Trust only its private root for these isolated staging tests.
        shell = r"""
validate_protected_parent() {
    [[ "$1" == "$FIXTURE_ROOT/"* ]] && validate_protected_directory "$FIXTURE_ROOT"
}
native_stage_move() {
    if [[ "$(uname -s)" == Darwin && "$1" == -T ]]; then
        shift
    fi
    command mv "$@"
}
mv() { native_stage_move "$@"; }
"""
        return self.run_function(shell + extra + '\nstage_post_generation "$1" "$2"',
                                 source, destination, env={"FIXTURE_ROOT": str(self.root)})

    def make_legacy_stage(self, path):
        self.make_stage(path, "untrusted legacy")
        path.chmod(0o777)
        for entry in path.iterdir():
            entry.chmod(0o777)

    def stage_legacy(self, source, destination, extra=""):
        # Permit only the disposable fixture pair in place of the production pair.
        pair = r'''
is_legacy_post_generation_pair() {
    [[ "$1" == "$FIXTURE_ROOT/source" && "$2" == "$FIXTURE_ROOT/dest" ]]
}
'''
        return self.stage(source, destination, pair + extra)

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux directory and mount semantics required")
    def test_exact_legacy_stage_is_replaced_without_using_its_contents(self):
        source, dest = self.root / "source", self.root / "dest"
        self.make_stage(source, "trusted replacement")
        self.make_legacy_stage(dest)
        result = self.stage_legacy(source, dest)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(source.exists())
        self.assertEqual((dest / "cleanup-logs.sh").read_text(), "trusted replacement")
        self.assertEqual(list(self.root.glob(".post-generation.*")), [])

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux directory and mount semantics required")
    def test_legacy_stage_rejects_extra_link_and_unexpected_modes(self):
        source, dest = self.root / "source", self.root / "dest"
        self.make_stage(source, "trusted replacement")
        self.make_legacy_stage(dest)
        outside = self.root / "outside"
        outside.write_text("untouched")
        extra = dest / "unrelated"
        extra.write_text("keep")
        self.assertNotEqual(self.stage_legacy(source, dest).returncode, 0)
        self.assertEqual(extra.read_text(), "keep")
        extra.unlink()
        entry = dest / "cleanup-logs.sh"
        entry.unlink()
        entry.symlink_to(outside)
        self.assertNotEqual(self.stage_legacy(source, dest).returncode, 0)
        self.assertTrue(entry.is_symlink())
        entry.unlink()
        os.link(outside, entry)
        self.assertNotEqual(self.stage_legacy(source, dest).returncode, 0)
        entry.unlink()
        entry.write_text("legacy")
        entry.chmod(0o666)
        self.assertNotEqual(self.stage_legacy(source, dest).returncode, 0)
        self.assertEqual(outside.read_text(), "untouched")
        self.assertTrue(source.exists())
        self.assertEqual(list(self.root.glob(".post-generation.*")), [])

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux directory and mount semantics required")
    def test_legacy_stage_rolls_back_unchanged_if_publication_fails(self):
        source, dest = self.root / "source", self.root / "dest"
        self.make_stage(source, "trusted replacement")
        self.make_legacy_stage(dest)
        failure = r'''
mv() {
    if [[ "$1" == -T && "$2" == -n && "$4" == */new ]]; then return 1; fi
    native_stage_move "$@"
}
'''
        result = self.stage_legacy(source, dest, failure)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(stat.S_IMODE(dest.stat().st_mode), 0o777)
        self.assertEqual((dest / "cleanup-logs.sh").read_text(), "untrusted legacy")
        self.assertTrue(source.exists())
        self.assertEqual(list(self.root.glob(".post-generation.*")), [])

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux directory and mount semantics required")
    def test_legacy_stage_retains_unexpected_entries_after_publication(self):
        source, dest = self.root / "source", self.root / "dest"
        self.make_stage(source, "trusted replacement")
        self.make_legacy_stage(dest)
        race = r'''
mv() {
    native_stage_move "$@" || return 1
    if [[ "$1" == -T && "$2" == -n && "$4" == */new ]]; then
        printf '%s' keep > "${4%/new}/previous/unrelated"
    fi
}
'''
        result = self.stage_legacy(source, dest, race)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((dest / "cleanup-logs.sh").read_text(), "trusted replacement")
        stages = list(self.root.glob(".post-generation.*"))
        self.assertEqual(len(stages), 1)
        self.assertEqual((stages[0] / "previous/unrelated").read_text(), "keep")
        self.assertEqual(stat.S_IMODE((stages[0] / "previous").stat().st_mode), 0o700)

    def test_stage_moves_then_reuses_and_updates_destination(self):
        source, dest = self.root / "source", self.root / "dest"
        self.make_stage(source)
        first = self.stage(source, dest)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertFalse(source.exists())
        second = self.stage(source, dest)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.make_stage(source, "updated")
        third = self.stage(source, dest)
        self.assertEqual(third.returncode, 0, third.stderr)
        self.assertFalse(source.exists())
        self.assertEqual((dest / "cleanup-logs.sh").read_text(), "updated")

    def test_stage_rejects_missing_and_unsafe_destinations(self):
        source, dest = self.root / "source", self.root / "dest"
        self.assertNotEqual(self.stage(source, dest).returncode, 0)
        self.make_stage(source)
        outside = self.root / "outside"
        outside.mkdir()
        dest.symlink_to(outside, target_is_directory=True)
        self.assertNotEqual(self.stage(source, dest).returncode, 0)
        self.assertTrue(source.is_dir())
        self.assertEqual(list(outside.iterdir()), [])

    def test_stage_rejects_writable_or_linked_source_without_promoting_it(self):
        source, dest = self.root / "source", self.root / "dest"
        self.make_stage(source)
        self.make_stage(dest, "previous")
        script = source / "cleanup-logs.sh"
        for mode in (0o666, 0o775, 0o4755):
            with self.subTest(mode=oct(mode)):
                script.chmod(mode)
                self.assertNotEqual(self.stage(source, dest).returncode, 0)
                self.assertEqual((dest / script.name).read_text(), "previous")
                self.assertTrue(source.is_dir())
        script.chmod(0o644)
        alias = source / "alias"
        alias.symlink_to(script)
        self.assertNotEqual(self.stage(source, dest).returncode, 0)
        alias.unlink()
        os.link(script, alias)
        self.assertNotEqual(self.stage(source, dest).returncode, 0)
        self.assertEqual((dest / script.name).read_text(), "previous")

    def test_stage_rejects_unsafe_existing_tree_on_rerun(self):
        source, dest = self.root / "source", self.root / "dest"
        self.make_stage(dest)
        nested = dest / "nested"
        nested.mkdir()
        nested.chmod(0o777)
        self.assertNotEqual(self.stage(source, dest).returncode, 0)
        self.assertEqual(stat.S_IMODE(nested.stat().st_mode), 0o777)

    def test_stage_restores_previous_tree_when_publication_fails(self):
        source, dest = self.root / "source", self.root / "dest"
        self.make_stage(source, "updated")
        self.make_stage(dest, "previous")
        failure = r"""
mv() {
    if [[ "$1" == -T && "$2" == -n && "$4" == */new ]]; then
        return 1
    fi
    native_stage_move "$@"
}
"""
        self.assertNotEqual(self.stage(source, dest, failure).returncode, 0)
        self.assertEqual((dest / "cleanup-logs.sh").read_text(), "previous")
        self.assertEqual((source / "cleanup-logs.sh").read_text(), "updated")
        self.assertEqual(list(self.root.glob(".post-generation.*")), [])

    def test_protected_parent_rejects_writable_or_linked_ancestors(self):
        if not sys.platform.startswith("linux"):
            self.skipTest("Linux protected path semantics are required")
        # A temporary directory cannot be trusted through its writable /tmp
        # ancestor, even when the immediate directory itself is private.
        self.assertNotEqual(self.run_function('validate_protected_parent "$1"', self.root / "file").returncode, 0)
        link = self.root / "link"
        link.symlink_to(self.root, target_is_directory=True)
        self.assertNotEqual(self.run_function('validate_protected_parent "$1"', link / "file").returncode, 0)
        self.assertNotEqual(self.run_function('validate_protected_parent "$1"', "/usr/../tmp/file").returncode, 0)

    def test_helper_is_verified_before_root_sources_it(self):
        script = SCRIPT.read_text()
        verification = script.index('validate_protected_file "$HELPER_SCRIPT_FOLDER/$helper"')
        for helper in ("etc-environment.sh", "os.sh", "build-toolcache.sh"):
            self.assertLess(verification, script.index('source "$HELPER_SCRIPT_FOLDER/' + helper + '"'))
        self.assertIn("check-build-toolcache.py sync-runner-toolcache.py", script[:verification])

    def test_protected_paths_reject_writable_directories(self):
        directory = self.root / "protected"
        directory.mkdir()
        directory.chmod(0o755)
        check = lambda: self.run_function('validate_protected_directory "$1"', directory)
        self.assertEqual(check().returncode, 0)
        directory.chmod(0o775)
        self.assertNotEqual(check().returncode, 0)
        directory.chmod(0o757)
        self.assertNotEqual(check().returncode, 0)

    def test_opt_preflight_rejects_unsafe_paths_without_modifying_them(self):
        directory = self.root / "opt"
        directory.mkdir(mode=0o755)
        directory.chmod(0o755)
        # Redirect the absolute stat command in a fixture copy so owner
        # lookups can be tested without root or GNU stat on the host.
        helper = self.root / "check-opt-permissions.sh"
        content = OPT_CHECK.read_text()
        self.assertEqual(content.count("/usr/bin/stat -c"), 1)
        helper.write_text(content.replace("/usr/bin/stat -c", "stat -c"))
        check = r"""
stat() {
    /usr/bin/python3 -c 'import os, stat, sys; print(sys.argv[2], format(stat.S_IMODE(os.lstat(sys.argv[1]).st_mode), "o"))' "${@: -1}" "$MOCK_OWNER"
}
source "$1"
validate_opt_directory "$2"
"""

        def run(path, owner="0"):
            return subprocess.run(
                ["bash", "-c", check, "--", str(helper), str(path)],
                env={**os.environ, "MOCK_OWNER": owner}, text=True, capture_output=True,
            )

        self.assertEqual(run(directory).returncode, 0)
        self.assertNotEqual(run(directory, "1000").returncode, 0)
        for mode in (0o775, 0o757, 0o777):
            with self.subTest(mode=oct(mode)):
                directory.chmod(mode)
                result = run(directory)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(stat.S_IMODE(directory.stat().st_mode), mode)
        directory.chmod(0o755)
        link = self.root / "opt-link"
        link.symlink_to(directory, target_is_directory=True)
        self.assertNotEqual(run(link).returncode, 0)
        self.assertNotEqual(run(self.root / "missing").returncode, 0)
        self.assertEqual(stat.S_IMODE(directory.stat().st_mode), 0o755)

    def test_opt_preflight_precedes_system_changes(self):
        script = ENVIRONMENT_SCRIPT.read_text()
        source = script.index('source "$HELPER_SCRIPTS/check-opt-permissions.sh"')
        check = script.index("validate_system_directories || exit 1")
        self.assertLess(source, check)
        self.assertLess(check, script.index("source $HELPER_SCRIPTS/os.sh"))
        self.assertLess(check, script.index('prepare_build_toolcache "$HELPER_SCRIPTS"'))
        self.assertLess(check, script.index('set_etc_environment_variable "ImageVersion"'))
        self.assertNotIn("validate_opt_directory() {", script)
        helper = OPT_CHECK.read_text()
        self.assertEqual(helper.count("validate_opt_directory() {"), 1)
        for path in ("/opt", "/usr", "/usr/share"):
            self.assertIn("validate_opt_directory " + path, helper)
        for command in ("chmod ", "chown ", "mkdir ", "rm ", "touch "):
            self.assertNotIn(command, helper)
        path = ROOT / "ansible/ubuntu2404/roles/system_base/tasks/main.yml"
        base = path.read_text()
        common = path.with_name("require_protected_opt.yml")
        preflight = common.read_text()
        inspect = preflight.index("- name: Inspect the system tools directory without following links")
        require = preflight.index("- name: Require a protected system tools directory", inspect)
        self.assertIn("path: /opt", preflight[inspect:require])
        self.assertIn("follow: false", preflight[inspect:require])
        for field in ("isdir", "islnk", "uid", "wgrp", "woth"):
            self.assertIn("_system_opt.stat." + field, preflight[require:])
        self.assertIn("ansible.builtin.assert:", preflight[require:])
        verify_bin = preflight.index("--provisioning-bin")
        create_bin = preflight.index("- name: Create protected provisioning directories")
        use_path = preflight.index("_protected_path:")
        self.assertLess(verify_bin, create_bin)
        self.assertLess(create_bin, use_path)
        self.assertIn("/opt/runner-provisioning/bin", preflight[create_bin:use_path])
        self.assertIn("/opt/runner-provisioning/bin", preflight[use_path:])
        self.assertNotIn("/usr/local/bin", preflight[use_path:])
        self.assertLess(base.index("import_tasks: require_protected_opt.yml"),
                        base.index("- name: Create required directories"))
        for release, relative in (
            ("ubuntu2404", "../roles/system_base/tasks/require_protected_opt.yml"),
            ("ubuntu2604", "../../ubuntu2404/roles/system_base/tasks/require_protected_opt.yml"),
        ):
            with self.subTest(release=release):
                playbook = ROOT / f"ansible/{release}/playbooks/{release}.yml"
                tasks = playbook.read_text().split("  pre_tasks:", 1)[1]
                self.assertTrue(tasks.lstrip().startswith("- name: Optionally repair allowlisted system directory modes"))
                repair = tasks.index("- name: Optionally repair allowlisted system directory modes")
                guard = tasks.index("- name: Verify the system tools directory")
                self.assertLess(repair, guard)
                self.assertIn("import_tasks: " + relative, tasks.split("- name: Verify SSH connectivity", 1)[0])
                self.assertEqual((playbook.parent / relative).resolve(), common.resolve())

    def test_needrestart_setting_is_added_only_once(self):
        config = self.root / "needrestart.conf"
        config.write_text("# qr(^runner-provisioner) => 0,\n$nrconf{override_rc} = {\n};\n")
        sed = """
sed() {
    if [[ "$(uname -s)" == Darwin ]]; then
        /usr/bin/sed -i '' "${@:2}"
    else
        command sed "$@"
    fi
}
ensure_needrestart_setting "$1"
"""
        first = self.run_function(sed, config)
        self.assertEqual(first.returncode, 0, first.stderr)
        content = config.read_text()
        self.assertEqual(content.count("    qr(^runner-provisioner) => 0,"), 1)
        second = self.run_function(sed, config)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(config.read_text(), content)
        config.write_text("unexpected configuration\n")
        self.assertNotEqual(self.run_function(sed, config).returncode, 0)

    def test_ruby_directory_rejects_links_without_changing_internal_links(self):
        real = self.root / "real"
        real.mkdir()
        internal = real / "internal"
        internal.symlink_to(self.root / "missing")

        def ensure(path):
            return subprocess.run(
                ["bash", "-c", 'source "$1"; ensure_ruby_directory "$2"', "--",
                 str(RUBY_SCRIPT), str(path)],
                text=True, capture_output=True,
            )

        self.assertEqual(ensure(real).returncode, 0)
        self.assertTrue(internal.is_symlink())
        link = self.root / "version"
        link.symlink_to(real, target_is_directory=True)
        self.assertNotEqual(ensure(link).returncode, 0)
        link.unlink()
        link.symlink_to(self.root / "missing")
        self.assertNotEqual(ensure(link).returncode, 0)
        self.assertTrue(link.is_symlink())
        fresh = self.root / "fresh"
        self.assertEqual(ensure(fresh).returncode, 0)
        self.assertTrue(fresh.is_dir())
        regular = self.root / "file"
        regular.write_text("unchanged")
        self.assertNotEqual(ensure(regular).returncode, 0)
        self.assertEqual(regular.read_text(), "unchanged")

    def test_packer_upload_is_private_and_staged_before_use(self):
        for release in ("24_04", "26_04"):
            for arch in ("", "-arm64"):
                with self.subTest(release=release, arch=arch):
                    path = ROOT / f"images/ubuntu/templates/build.ubuntu-{release}{arch}.pkr.hcl"
                    content = path.read_text()
                    upload = content.index('mkdir -m 0700 -- /var/tmp/runner-image-upload')
                    files = content.index('provisioner "file"')
                    stage = content.index('script          = "${path.root}/../scripts/helpers/stage-image-generation.py"')
                    cleanup = content.index('rm -rf -- /var/tmp/runner-image-upload')
                    self.assertLess(upload, files)
                    self.assertLess(files, stage)
                    self.assertLess(stage, cleanup)
                    self.assertIn("sudo /usr/bin/python3 -I", content[files:stage])
                    self.assertIn("${var.image_folder}", content[files:stage])

    def test_packer_checks_opt_before_any_provisioner(self):
        for release in ("24_04", "26_04"):
            for arch in ("", "-arm64"):
                with self.subTest(release=release, arch=arch):
                    path = ROOT / f"images/ubuntu/templates/build.ubuntu-{release}{arch}.pkr.hcl"
                    blocks = path.read_text().split('provisioner "')
                    self.assertTrue(blocks[1].startswith('shell"'))
                    self.assertIn("scripts/helpers/check-opt-permissions.sh", blocks[1])
                    self.assertIn("sudo /usr/bin/env PATH=/usr/sbin:/usr/bin:/sbin:/bin /usr/bin/bash", blocks[1])
                    self.assertNotIn("inline", blocks[1])
                    self.assertTrue(blocks[2].startswith('shell"'))
                    self.assertIn("scripts/helpers/check-build-toolcache.py", blocks[2])
                    self.assertIn("--provisioning-bin", blocks[2])
                    self.assertTrue(blocks[3].startswith('shell"'))
                    self.assertIn("scripts/helpers/check-build-toolcache.py", blocks[3])
                    self.assertIn("/opt/hostedtoolcache", blocks[3])
                    self.assertLess(path.read_text().index("check-build-toolcache.py"),
                                    path.read_text().index('provisioner "file"'))

    def test_ansible_protected_image_directory_and_private_reports(self):
        roles = ROOT / "ansible/ubuntu2404/roles"
        base = (roles / "system_base/tasks/main.yml").read_text()
        validation = (roles / "validation/tasks/validation_run.yml").read_text()
        base_task = base.split("- name: Create required directories", 1)[1].split("\n- name:", 1)[0]
        validation_task = validation.split("- name: Ensure image folder exists (validation)", 1)[1].split("\n- name:", 1)[0]
        for task in (base_task, validation_task):
            for value in ("follow: false", "owner: root", "group: root", "mode: '0755'"):
                self.assertIn(value, task)
        self.assertIn("{{ image_folder }}", base_task)
        self.assertIn("{{ image_folder }}", validation_task)
        temporary = validation.index("- name: Create a private validation output directory")
        generate = validation.index("- name: Generate software report", temporary)
        run_tests = validation.index("- name: Run all tests", generate)
        copy = validation.index("- name: Copy reports into the protected image folder", run_tests)
        cleanup = validation.index("  always:", copy)
        remove = validation.index("- name: Remove the private validation output directory", cleanup)
        self.assertLess(temporary, generate)
        self.assertLess(generate, run_tests)
        self.assertLess(run_tests, copy)
        self.assertLess(copy, cleanup)
        self.assertIn("ansible.builtin.tempfile:", validation[temporary:generate])
        self.assertIn("path: /var/tmp", validation[temporary:generate])
        for part in (validation[generate:run_tests], validation[run_tests:copy]):
            self.assertIn("-OutputDirectory", part)
            self.assertIn("{{ _validation_output.path }}", part)
        for value in ("remote_src: true", "owner: root", "group: root", "mode: '0644'"):
            self.assertIn(value, validation[copy:cleanup])
        self.assertIn("state: absent", validation[remove:].split("\n- name:", 1)[0])

    def test_ansible_ruby_version_path_is_inspected_without_following_links(self):
        path = ROOT / "ansible/ubuntu2404/roles/development_tools/tasks/ruby_install_one.yml"
        content = path.read_text()
        inspect = content.index("- name: Inspect the Ruby version path without following links")
        reject = content.index("- name: Reject unsafe Ruby version paths", inspect)
        marker = content.index("- name: Inspect the existing Ruby completion marker", reject)
        create = content.index("- name: Create private Ruby staging directory", marker)
        download = content.index("- name: Download Ruby archive to private staging", create)
        verify = content.index("- name: Verify the extracted Ruby tree", download)
        publish = content.index("- name: Publish the Ruby installation", verify)
        self.assertIn("follow: false", content[inspect:reject])
        self.assertIn("islnk", content[reject:create])
        self.assertIn("isdir", content[reject:create])
        self.assertIn("ansible.builtin.fail:", content[reject:create])
        self.assertIn("follow: false", content[reject:create])
        self.assertIn("path: /opt", content[create:download])
        self.assertIn("check-build-toolcache.py", content[verify:publish])
        self.assertIn("/usr/bin/mv", content[publish:])

    def test_ruby_parents_are_inspected_in_order(self):
        roles = ROOT / "ansible/ubuntu2404/roles/development_tools/tasks"
        content = (roles / "ruby.yml").read_text()
        root = content.index("- name: Inspect the toolcache root without following links")
        root_check = content.index("- name: Reject unsafe toolcache roots", root)
        ruby = content.index("- name: Inspect the Ruby toolcache directory without following links", root_check)
        ruby_check = content.index("- name: Reject unsafe Ruby toolcache directories", ruby)
        create = content.index("- name: Ensure Ruby toolcache directory exists", ruby_check)
        for start, end, path in ((root, root_check, "{{ agent_tools_directory }}"),
                                (ruby, ruby_check, "{{ ruby_toolcache_dir }}")):
            self.assertIn("follow: false", content[start:end])
            self.assertIn(path, content[start:end])
        self.assertIn("islnk", content[root_check:ruby])
        self.assertIn("isdir", content[root_check:ruby])
        self.assertIn("islnk", content[ruby_check:create])
        self.assertIn("isdir", content[ruby_check:create])
        self.assertIn("follow: false", content[create:].split("\n- name:", 1)[0])
        script = RUBY_SCRIPT.read_text()
        prepare = script.index('prepare_build_toolcache "$HELPER_SCRIPTS"')
        cache_root = script.index('ensure_ruby_directory "$AGENT_TOOLSDIRECTORY"')
        ruby_root = script.index('ensure_ruby_directory "$ruby_path"', cache_root)
        version = script.index('publish_build_toolcache_entry "$HELPER_SCRIPTS"', ruby_root)
        self.assertLess(prepare, cache_root)
        self.assertLess(cache_root, ruby_root)
        self.assertLess(ruby_root, version)

    def test_stage_rejects_writable_existing_destination(self):
        source, dest = self.root / "source", self.root / "dest"
        self.make_stage(source, "updated")
        self.make_stage(dest, "original")
        (dest / "cleanup-logs.sh").chmod(0o666)
        result = self.stage(source, dest)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Unprotected post-generation entry", result.stderr)
        self.assertTrue(source.exists())
        self.assertEqual((dest / "cleanup-logs.sh").read_text(), "original")

    def test_stage_rejects_links_and_incomplete_directories(self):
        source, dest = self.root / "source", self.root / "dest"
        self.make_stage(source)
        outside = self.root / "outside"
        outside.write_text("unchanged")
        (source / "extra").symlink_to(outside)
        self.assertNotEqual(self.stage(source, dest).returncode, 0)
        (source / "extra").unlink()
        os.link(outside, source / "extra")
        self.assertNotEqual(self.stage(source, dest).returncode, 0)
        (source / "extra").unlink()
        (source / "systemd-linger.sh").unlink()
        self.assertNotEqual(self.stage(source, dest).returncode, 0)
        self.assertFalse(dest.exists())

    def group_result(self, members="", primary="", alias="", absent="", groups="1001 1002"):
        log = self.root / "usermod"
        stub = r"""
getent() {
    if [[ "$1" == group && "$2" == runner-toolcache ]]; then
        printf 'runner-toolcache:x:1234:%s\n' "$MEMBERS"
    elif [[ "$1" == group && $# == 1 ]]; then
        printf 'runner-toolcache:x:1234:%s\n%s' "$MEMBERS" "$ALIAS"
    elif [[ "$1" == passwd && $# == 1 ]]; then
        printf 'root:x:0:0::/:/bin/bash\n%s' "$PRIMARY"
    elif [[ "$1" == passwd ]]; then
        [[ "$2" != "$ABSENT" ]] || return 2
        printf '%s:x:1001:1001::/:/bin/bash\n' "$2"
    else
        return 1
    fi
}
id() { printf '%s\n' "$GROUPS_RESULT"; }
usermod() { printf '%s\n' "$*" >> "$LOG"; }
configure_toolcache_group
"""
        result = self.run_function(stub, env={
            "MEMBERS": members, "PRIMARY": primary, "ALIAS": alias,
            "ABSENT": absent, "LOG": str(log), "GROUPS_RESULT": groups,
        })
        return result, log

    def test_group_adds_only_existing_approved_users(self):
        result, log = self.group_result(absent="agent")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "1234")
        self.assertIn("agent does not exist", result.stderr)
        self.assertEqual(log.read_text().splitlines(), ["-a -G runner-toolcache gha-runner"])

    def test_group_rejects_unexpected_members_and_gid_aliases(self):
        for args in (
            {"members": "other"},
            {"primary": "other:x:1002:1234::/:/bin/bash\n"},
            {"alias": "other:x:1234:\n"},
        ):
            with self.subTest(args=args):
                result, log = self.group_result(**args)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(log.exists())

    def test_group_membership_is_not_reapplied(self):
        result, log = self.group_result(members="gha-runner,agent", groups="1001 1234")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "1234")
        self.assertFalse(log.exists())

    def sync_user_result(self, *, entry="runner-toolcache-sync:x:998:1234::/nonexistent:/usr/sbin/nologin",
                         groups="1234", aliases="", existing=True):
        log = self.root / "useradd"
        stub = r"""
getent() {
    case "$1:$2" in
        group:runner-toolcache) printf 'runner-toolcache:x:1234:\n' ;;
        passwd:runner-toolcache-sync)
            [[ "$EXISTING" == yes || -f "$LOG" ]] || return 2
            printf '%s\n' "$ENTRY" ;;
        passwd:) printf 'root:x:0:0::/root:/bin/bash\n%s\n%s' "$ENTRY" "$ALIASES" ;;
        *) return 1 ;;
    esac
}
id() { printf '%s\n' "$GROUPS_RESULT"; }
useradd() { printf '%s\n' "$*" > "$LOG"; }
configure_toolcache_sync_user
"""
        result = self.run_function(stub, env={
            "ENTRY": entry, "GROUPS_RESULT": groups, "ALIASES": aliases,
            "EXISTING": "yes" if existing else "no", "LOG": str(log),
        })
        return result, log

    def test_sync_account_is_dedicated_and_reused(self):
        first, log = self.sync_user_result(existing=False)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(log.read_text().strip(), "--system --no-create-home --home-dir /nonexistent "
                         "--shell /usr/sbin/nologin --gid runner-toolcache runner-toolcache-sync")
        log.unlink()
        second, log = self.sync_user_result()
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertFalse(log.exists())

    def test_sync_account_rejects_privileged_or_aliased_identity(self):
        cases = (
            {"entry": "runner-toolcache-sync:x:0:1234::/nonexistent:/usr/sbin/nologin"},
            {"entry": "runner-toolcache-sync:x:1001:1234::/nonexistent:/usr/sbin/nologin"},
            {"entry": "runner-toolcache-sync:x:998:0::/nonexistent:/usr/sbin/nologin"},
            {"entry": "runner-toolcache-sync:x:998:1234::/home/sync:/usr/sbin/nologin"},
            {"entry": "runner-toolcache-sync:x:998:1234::/nonexistent:/bin/bash"},
            {"groups": "1234 27"},
            {"aliases": "other:x:998:1001::/:/bin/bash\n"},
        )
        for case in cases:
            with self.subTest(case=case):
                result, log = self.sync_user_result(**case)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(log.exists())

    def test_runner_cache_permissions_are_separate_and_sync_runs_unprivileged(self):
        script = SCRIPT.read_text()
        main = script.split('# Allow isolated tests to source the functions', 1)[1]
        group = main.index('toolcache_gid=$(configure_toolcache_group)')
        user = main.index('configure_toolcache_sync_user', group)
        cache = main.index('prepare_runner_toolcache "$toolcache_gid"', user)
        sync = main.index('/usr/sbin/runuser -u runner-toolcache-sync -- /usr/bin/python3', cache)
        self.assertLess(group, user)
        self.assertLess(user, cache)
        self.assertLess(cache, sync)
        self.assertIn('sync-runner-toolcache.py" /opt/hostedtoolcache /opt/runner-toolcache', main[sync:])
        prepare = script.split('prepare_runner_toolcache() {', 1)[1].split('ensure_needrestart_setting() {', 1)[0]
        self.assertIn('install -d -o root -g "$gid" -m 2770', prepare)
        self.assertIn('os.lstat(path)', prepare)
        self.assertIn('stat.S_IMODE(info.st_mode) != 0o2770', prepare)
        self.assertIn('system.posix_acl_default', prepare)
        self.assertNotIn('chmod', prepare)
        self.assertNotIn('chown', prepare)

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux POSIX ACL inspection is required")
    def test_runner_cache_rejects_unsafe_existing_directory_without_modifying_it(self):
        # Permit only this disposable path in the fixture's allowlist and
        # simulate root ownership without changing the real helper.
        cache = self.root / "runner-toolcache"
        cache.mkdir()
        cache.chmod(0o2770)
        outside = self.root / "outside"
        outside.write_text("unchanged")
        (cache / "untrusted").symlink_to(outside)
        fixture = self.root / "configure-system.sh"
        script = SCRIPT.read_text()
        self.assertEqual(script.count("/opt/runner-toolcache|"), 1)
        script = script.replace("/opt/runner-toolcache|", '"$FIXTURE_CACHE"|', 1)
        self.assertIn("info.st_uid != 0 or info.st_gid != gid", script)
        script = script.replace("info.st_uid != 0 or info.st_gid != gid",
                                f"info.st_uid != {os.getuid()} or info.st_gid != gid")
        fixture.write_text(script)

        def check(path):
            return subprocess.run(
                ["bash", "-c", 'source "$1"; prepare_runner_toolcache "$2" "$FIXTURE_CACHE"', "--",
                 str(fixture), str(cache.stat().st_gid)],
                text=True, capture_output=True, env={**os.environ, "FIXTURE_CACHE": str(path)},
            )

        self.assertEqual(check(cache).returncode, 0)
        self.assertEqual(check(cache).returncode, 0)
        cache.chmod(0o2777)
        self.assertNotEqual(check(cache).returncode, 0)
        self.assertEqual(stat.S_IMODE(cache.stat().st_mode), 0o2777)
        alias = self.root / "alias"
        alias.symlink_to(cache, target_is_directory=True)
        self.assertNotEqual(check(alias).returncode, 0)
        self.assertTrue(alias.is_symlink())
        self.assertEqual(outside.read_text(), "unchanged")

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux stat and mv semantics are required")
    def test_vcpkg_pointer_accepts_only_managed_snapshot_paths(self):
        # Redirect all writes in this function to the fixture. Snapshot
        # targets remain literal paths so the production validation is tested.
        script = SCRIPT.read_text()
        for original in ("pointer=/opt/runner-vcpkg-current",
                         "mktemp -d /opt/.vcpkg-pointer.XXXXXXXX",
                         '$(stat -c \'%u\' -- "$pointer") != 0'):
            self.assertEqual(script.count(original), 1)
        script = script.replace("pointer=/opt/runner-vcpkg-current", 'pointer="$FIXTURE_POINTER"')
        script = script.replace("mktemp -d /opt/.vcpkg-pointer.XXXXXXXX",
                                'mktemp -d "$FIXTURE_BASE/.vcpkg-pointer.XXXXXXXX"')
        script = script.replace('$(stat -c \'%u\' -- "$pointer") != 0',
                                f'$(stat -c \'%u\' -- "$pointer") != {os.getuid()}')
        fixture = self.root / "configure-system.sh"
        fixture.write_text(script)
        pointer = self.root / "current"

        def select(target):
            return subprocess.run(
                ["bash", "-c", 'source "$1"; set_runner_vcpkg_pointer "$2"', "--",
                 str(fixture), target], text=True, capture_output=True,
                env={**os.environ, "FIXTURE_BASE": str(self.root), "FIXTURE_POINTER": str(pointer)},
            )

        first = "/opt/runner-vcpkg/" + "a" * 64
        second = "/opt/runner-vcpkg/" + "b" * 64
        self.assertEqual(select(first).returncode, 0)
        self.assertEqual(os.readlink(pointer), first)
        self.assertEqual(select(first).returncode, 0)
        self.assertEqual(select(second).returncode, 0)
        self.assertEqual(os.readlink(pointer), second)
        self.assertNotEqual(select("/opt/runner-vcpkg/../outside").returncode, 0)
        pointer.unlink()
        pointer.symlink_to(self.root / "outside")
        self.assertNotEqual(select(first).returncode, 0)
        pointer.unlink()
        pointer.write_text("unmanaged")
        self.assertNotEqual(select(first).returncode, 0)
        self.assertEqual(pointer.read_text(), "unmanaged")
        self.assertEqual(list(self.root.glob(".vcpkg-pointer.*")), [])


if __name__ == "__main__":
    unittest.main()
