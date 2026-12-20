"""Exercise system configuration functions without changing the host."""
import os
from pathlib import Path
import stat
import struct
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
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def run_function(self, body, *args, env=None):
        return subprocess.run(
            ["bash", "-c", 'source "$1"; shift; ' + body, "--", str(SCRIPT), *map(str, args)],
            text=True, capture_output=True, env={**os.environ, **(env or {})},
        )

    def apply_permissions(self, cache):
        return self.run_function(
            'apply_toolcache_permissions "$1" "$2" "$3"',
            cache, os.getuid(), os.getgid(),
        )

    def make_stage(self, path, content="original"):
        path.mkdir(parents=True)
        for name in ("cleanup-logs.sh", "environment-variables.sh", "systemd-linger.sh"):
            (path / name).write_text(content)

    def stage(self, source, destination):
        # Never run chown as root against fixture paths, even when tests run as root.
        return self.run_function(
            'chown() { return 0; }; export -f chown; stage_post_generation "$1" "$2"',
            source, destination,
            env={"PATH": str(self.root / "bin") + os.pathsep + os.environ["PATH"]},
        )

    def fake_chown(self):
        bindir = self.root / "bin"
        bindir.mkdir()
        path = bindir / "chown"
        path.write_text("#!/bin/sh\nexit 0\n")
        path.chmod(0o755)

    def test_toolcache_preserves_symlinks_and_executable_bits(self):
        cache = self.root / "cache"
        ruby = cache / "Ruby" / "3.4"
        ruby.mkdir(parents=True)
        executable = ruby / "ruby"
        executable.write_text("binary")
        executable.chmod(0o4757)
        data = ruby / "data"
        data.write_text("data")
        data.chmod(0o666)
        outside = self.root / "outside"
        outside.write_text("outside")
        outside.chmod(0o600)
        (ruby / "external").symlink_to(outside)
        (cache / "external-directory").symlink_to(self.root, target_is_directory=True)
        result = self.apply_permissions(cache)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(stat.S_IMODE(executable.stat().st_mode), 0o775)
        self.assertEqual(stat.S_IMODE(data.stat().st_mode), 0o664)
        self.assertEqual(stat.S_IMODE(outside.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(ruby.stat().st_mode) & 0o1030, 0o1030)
        if sys.platform.startswith("linux"):
            self.assertEqual(stat.S_IMODE(ruby.stat().st_mode) & 0o2000, 0o2000)
            self.assertEqual(stat.S_IMODE(cache.stat().st_mode) & 0o2030, 0o2030)
        second = self.apply_permissions(cache)
        self.assertEqual(second.returncode, 0, second.stderr)

    def test_internal_hardlinks_are_allowed(self):
        cache = self.root / "cache"
        cache.mkdir()
        first = cache / "first"
        first.write_text("value")
        first.chmod(0o666)
        os.link(first, cache / "second")
        result = self.apply_permissions(cache)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(stat.S_IMODE(first.stat().st_mode), 0o664)

    def test_external_hardlinks_are_rejected_before_changes(self):
        cache = self.root / "cache"
        cache.mkdir()
        outside = self.root / "outside"
        outside.write_text("value")
        outside.chmod(0o666)
        os.link(outside, cache / "link")
        before = stat.S_IMODE(cache.stat().st_mode)
        result = self.apply_permissions(cache)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("hard links", result.stderr)
        self.assertEqual(stat.S_IMODE(outside.stat().st_mode), 0o666)
        self.assertEqual(stat.S_IMODE(cache.stat().st_mode), before)

    def test_cache_must_not_be_a_symlink_or_file(self):
        real = self.root / "real"
        real.mkdir()
        link = self.root / "link"
        link.symlink_to(real, target_is_directory=True)
        self.assertNotEqual(self.apply_permissions(link).returncode, 0)
        file = self.root / "file"
        file.write_text("value")
        self.assertNotEqual(self.apply_permissions(file).returncode, 0)

    def test_extended_access_and_default_acls_are_rejected_before_changes(self):
        cache = self.root / "cache"
        cache.mkdir()
        data = cache / "data"
        data.write_text("data")
        script = SCRIPT.read_text().split("<<'PYTHON'\n", 1)[1].split("\nPYTHON\n", 1)[0]
        # Inject Linux xattr results so this check also runs on non-Linux hosts.
        harness = """
import os, sys
target, cache, attribute, code = sys.argv[1:]
inode = os.stat(target).st_ino
os.listxattr = lambda fd: [attribute] if os.fstat(fd).st_ino == inode else []
sys.platform = "linux"
sys.argv = ["-", cache, str(os.getuid()), str(os.getgid())]
exec(compile(code, "toolcache-permissions", "exec"))
"""
        original = stat.S_IMODE(data.stat().st_mode)
        for target, attribute in ((cache, "system.posix_acl_default"),
                                  (data, "system.posix_acl_access")):
            with self.subTest(attribute=attribute):
                result = subprocess.run(
                    [sys.executable, "-c", harness, str(target), str(cache), attribute, script],
                    text=True, capture_output=True,
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Extended ACL", result.stderr)
                self.assertEqual(stat.S_IMODE(data.stat().st_mode), original)

    @unittest.skipUnless(sys.platform.startswith("linux") and hasattr(os, "setxattr"),
                         "Linux POSIX ACLs are required")
    def test_real_posix_acls_are_rejected(self):
        cache = self.root / "cache"
        cache.mkdir()
        data = cache / "data"
        data.write_text("data")
        undefined = 0xffffffff
        entries = [(1, 7, undefined), (2, 4, 12345), (4, 5, undefined),
                   (16, 5, undefined), (32, 0, undefined)]
        acl = struct.pack("<I", 2) + b"".join(struct.pack("<HHI", *entry) for entry in entries)
        for target, name in ((cache, "system.posix_acl_default"), (data, "system.posix_acl_access")):
            with self.subTest(name=name):
                try:
                    os.setxattr(target, name, acl)
                except OSError as error:
                    self.skipTest(f"Filesystem does not support POSIX ACLs: {error}")
                result = self.apply_permissions(cache)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Extended ACL", result.stderr)
                os.removexattr(target, name)

    def test_stage_moves_then_reuses_and_updates_destination(self):
        self.fake_chown()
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
        self.fake_chown()
        source, dest = self.root / "source", self.root / "dest"
        self.assertNotEqual(self.stage(source, dest).returncode, 0)
        self.make_stage(source)
        outside = self.root / "outside"
        outside.mkdir()
        dest.symlink_to(outside, target_is_directory=True)
        self.assertNotEqual(self.stage(source, dest).returncode, 0)
        self.assertTrue(source.is_dir())
        self.assertEqual(list(outside.iterdir()), [])

    def test_protected_paths_reject_writable_directories(self):
        directory = self.root / "protected"
        directory.mkdir()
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
        # Stub the owner lookup so the test does not need root privileges.
        check = r"""
stat() {
    /usr/bin/python3 -c 'import os, stat, sys; print(sys.argv[2], format(stat.S_IMODE(os.lstat(sys.argv[1]).st_mode), "o"))' "${@: -1}" "$MOCK_OWNER"
}
source "$1"
validate_opt_directory "$2"
"""

        def run(path, owner="0"):
            return subprocess.run(
                ["bash", "-c", check, "--", str(OPT_CHECK), str(path)],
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
        check = script.index("validate_opt_directory /opt || exit 1")
        self.assertLess(source, check)
        self.assertLess(check, script.index("source $HELPER_SCRIPTS/os.sh"))
        self.assertLess(check, script.index('mkdir -p -m 0755 "$AGENT_TOOLSDIRECTORY"'))
        self.assertNotIn("validate_opt_directory() {", script)
        helper = OPT_CHECK.read_text()
        self.assertEqual(helper.count("validate_opt_directory() {"), 1)
        self.assertIn("validate_opt_directory /opt", helper)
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
        self.assertLess(base.index("import_tasks: require_protected_opt.yml"),
                        base.index("- name: Create required directories"))
        for release, relative in (
            ("ubuntu2404", "../roles/system_base/tasks/require_protected_opt.yml"),
            ("ubuntu2604", "../../ubuntu2404/roles/system_base/tasks/require_protected_opt.yml"),
        ):
            with self.subTest(release=release):
                playbook = ROOT / f"ansible/{release}/playbooks/{release}.yml"
                tasks = playbook.read_text().split("  pre_tasks:", 1)[1]
                self.assertTrue(tasks.lstrip().startswith("- name: Verify the system tools directory"))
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

    def test_packer_upload_directory_is_private_to_build_user(self):
        for release in ("24_04", "26_04"):
            for arch in ("", "-arm64"):
                with self.subTest(release=release, arch=arch):
                    path = ROOT / f"images/ubuntu/templates/build.ubuntu-{release}{arch}.pkr.hcl"
                    content = path.read_text()
                    initial = content.split('provisioner "file"', 1)[0]
                    inline = next(line for line in initial.splitlines() if "inline" in line)
                    self.assertIn("$SUDO_USER", inline)
                    self.assertIn("test ! -L", inline)
                    self.assertIn("install -d -m 0755", inline)
                    self.assertIn("-o", inline)
                    self.assertIn("-g root", inline)
                    self.assertIn("${var.image_folder}", inline)
                    self.assertNotIn("777", inline)

    def test_packer_checks_opt_before_any_provisioner(self):
        for release in ("24_04", "26_04"):
            for arch in ("", "-arm64"):
                with self.subTest(release=release, arch=arch):
                    path = ROOT / f"images/ubuntu/templates/build.ubuntu-{release}{arch}.pkr.hcl"
                    blocks = path.read_text().split('provisioner "', 2)
                    self.assertTrue(blocks[1].startswith('shell"'))
                    self.assertIn("scripts/helpers/check-opt-permissions.sh", blocks[1])
                    self.assertIn("sudo sh -c", blocks[1])
                    self.assertNotIn("inline", blocks[1])
                    self.assertIn("install -d -m 0755", blocks[2].split('provisioner "', 1)[0])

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
        create = content.index("- name: Create Ruby version directory", reject)
        download = content.index("- name: Download Ruby toolcache archive", create)
        self.assertIn("follow: false", content[inspect:reject])
        self.assertIn("islnk", content[reject:create])
        self.assertIn("isdir", content[reject:create])
        self.assertIn("ansible.builtin.fail:", content[reject:create])
        self.assertIn("follow: false", content[create:download])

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
        cache_root = script.index('ensure_ruby_directory "$AGENT_TOOLSDIRECTORY"')
        ruby_root = script.index('ensure_ruby_directory "$ruby_path"', cache_root)
        version = script.index('ensure_ruby_directory "$ruby_version_path"', ruby_root)
        self.assertLess(cache_root, ruby_root)
        self.assertLess(ruby_root, version)

    def test_stage_rejects_writable_existing_destination(self):
        self.fake_chown()
        source, dest = self.root / "source", self.root / "dest"
        self.make_stage(source, "updated")
        self.make_stage(dest, "original")
        (dest / "cleanup-logs.sh").chmod(0o666)
        result = self.stage(source, dest)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Unsafe existing", result.stderr)
        self.assertTrue(source.exists())
        self.assertEqual((dest / "cleanup-logs.sh").read_text(), "original")

    def test_stage_rejects_links_and_incomplete_directories(self):
        self.fake_chown()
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

    def group_result(self, members="", primary="", alias="", absent=""):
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
id() { printf '1001 1002\n'; }
usermod() { printf '%s\n' "$*" >> "$LOG"; }
configure_toolcache_group
"""
        result = self.run_function(stub, env={
            "MEMBERS": members, "PRIMARY": primary, "ALIAS": alias,
            "ABSENT": absent, "LOG": str(log),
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


if __name__ == "__main__":
    unittest.main()
