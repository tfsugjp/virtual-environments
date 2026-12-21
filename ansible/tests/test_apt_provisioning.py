"""Exercise APT provisioning with temporary files and stub commands only."""

import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / "images/ubuntu/scripts/build"
DEVELOPMENT_TASKS = ROOT / "ansible/ubuntu2404/roles/development_tools/tasks/main.yml"


def executable(path, content):
    path.write_text(content, encoding="utf-8")
    path.chmod(0o755)


@unittest.skipUnless(shutil.which("bash"), "Bash is unavailable")
class AptWrapperTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.wrappers = self.root / "wrappers"
        self.real = self.root / "real"
        self.bin = self.root / "bin"
        self.tmp = self.root / "tmp"
        self.helpers = self.root / "helpers"
        for directory in (self.wrappers, self.real, self.bin, self.tmp, self.helpers):
            directory.mkdir()
        self.calls = self.root / "calls"
        self.count = self.root / "count"
        self.sleeps = self.root / "sleeps"

        real_command = r"""#!/bin/sh
count=0
if [ -f "$COUNT_FILE" ]; then count=$(cat "$COUNT_FILE"); fi
count=$((count + 1))
printf '%s' "$count" > "$COUNT_FILE"
printf '%s\n' "$0 $*" >> "$CALLS_FILE"
case "$TEST_MODE" in
    transient)
        if [ "$count" -eq 1 ]; then
            echo 'Could not get lock /var/lib/dpkg/lock' >&2
            exit 100
        fi
        ;;
    exhausted)
        echo 'Temporary failure in name resolution' >&2
        exit 100
        ;;
    permanent)
        echo 'Unable to locate package' >&2
        exit 47
        ;;
    warning)
        echo 'Temporary failure in name resolution' >&2
        ;;
    partial_once)
        if [ "$count" -eq 1 ]; then
            echo 'W: Failed to fetch mirror: Temporary failure resolving host' >&2
        fi
        ;;
    partial_always)
        echo 'W: Some index files failed to download. They have been ignored.' >&2
        ;;
    ordinary_warning)
        echo 'W: Target Packages is configured multiple times' >&2
        ;;
    missing_index)
        echo 'E: Failed to fetch mirror: 404 Not Found' >&2
        exit 47
        ;;
esac
echo 'apt output'
"""
        for tool in ("apt", "apt-get", "apt-key"):
            executable(self.real / tool, real_command)
        executable(
            self.bin / "sleep",
            '#!/bin/sh\nprintf "%s\\n" "$*" >> "$SLEEPS_FILE"\n',
        )
        # Keep publication entirely inside the fixture while exercising the
        # generated APT wrappers and their retry behavior.
        (self.helpers / "build-toolcache.sh").write_text(
            """prepare_build_toolcache() { :; }
create_build_toolcache_stage() { mktemp -d "$TMPDIR/stage.XXXXXX"; }
publish_provisioning_binary() {
    cp -- "$1" "$WRAPPERS/$2"
    chmod 0755 "$WRAPPERS/$2"
}
""",
            encoding="utf-8",
        )
        script = (BUILD / "configure-apt-mock.sh").read_text(encoding="utf-8")
        script = re.sub(
            r"/usr/bin/(apt-get|apt-key|apt)\b",
            lambda match: str(self.real / match[1]),
            script,
        )
        generator = self.root / "configure-apt-mock.sh"
        generator.write_text(script, encoding="utf-8")
        self.env = {
            **os.environ,
            "PATH": str(self.bin) + os.pathsep + os.environ.get("PATH", ""),
            "TMPDIR": str(self.tmp),
            "HELPER_SCRIPTS": str(self.helpers),
            "WRAPPERS": str(self.wrappers),
            "COUNT_FILE": str(self.count),
            "CALLS_FILE": str(self.calls),
            "SLEEPS_FILE": str(self.sleeps),
        }
        result = subprocess.run(
            ["bash", str(generator)], env=self.env, text=True, capture_output=True, timeout=15
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def run_wrapper(self, mode, tool="apt-get", arguments=None):
        if arguments is None:
            arguments = ["install", "package with spaces"]
        return subprocess.run(
            [str(self.wrappers / tool), *arguments],
            env={**self.env, "TEST_MODE": mode},
            text=True,
            capture_output=True,
            timeout=30,
        )

    def test_transient_failure_retries_then_succeeds(self):
        result = self.run_wrapper("transient")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.count.read_text(), "2")
        self.assertEqual(self.sleeps.read_text().splitlines(), ["5"])
        self.assertIn("Could not get lock", result.stderr)
        self.assertIn("apt output", result.stdout)
        self.assertEqual(list(self.tmp.iterdir()), [])

    def test_nontransient_failure_preserves_exit_status(self):
        for tool in ("apt", "apt-get", "apt-key"):
            with self.subTest(tool=tool):
                result = self.run_wrapper("permanent", tool)
                self.assertEqual(result.returncode, 47, result.stdout + result.stderr)
                self.assertIn("Unable to locate package", result.stderr)
                self.assertFalse(self.sleeps.exists())
                self.assertEqual(list(self.tmp.iterdir()), [])

    def test_retries_are_bounded_and_preserve_final_failure(self):
        result = self.run_wrapper("exhausted")
        self.assertEqual(result.returncode, 100, result.stdout + result.stderr)
        self.assertEqual(self.count.read_text(), "30")
        self.assertEqual(len(self.sleeps.read_text().splitlines()), 29)
        self.assertEqual(list(self.tmp.iterdir()), [])

    def test_install_success_with_transient_warning_is_not_retried(self):
        result = self.run_wrapper("warning", arguments=["install", "update"])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.count.read_text(), "1")
        self.assertFalse(self.sleeps.exists())
        self.assertEqual(list(self.tmp.iterdir()), [])

    def test_partial_update_retries_and_can_succeed(self):
        result = self.run_wrapper(
            "partial_once", tool="apt", arguments=["-o", "Debug::Example=1", "update"]
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.count.read_text(), "2")
        self.assertEqual(self.sleeps.read_text().splitlines(), ["5"])
        self.assertIn("Failed to fetch", result.stderr)
        self.assertEqual(list(self.tmp.iterdir()), [])

    def test_partial_update_fails_after_the_retry_limit(self):
        result = self.run_wrapper("partial_always", arguments=["update"])
        self.assertEqual(result.returncode, 100, result.stdout + result.stderr)
        self.assertEqual(self.count.read_text(), "30")
        self.assertEqual(len(self.sleeps.read_text().splitlines()), 29)
        self.assertEqual(list(self.tmp.iterdir()), [])

    def test_nontransient_update_failure_is_not_retried(self):
        result = self.run_wrapper("missing_index", arguments=["update"])
        self.assertEqual(result.returncode, 47, result.stdout + result.stderr)
        self.assertEqual(self.count.read_text(), "1")
        self.assertFalse(self.sleeps.exists())
        self.assertEqual(list(self.tmp.iterdir()), [])

    def test_ordinary_update_warning_remains_successful(self):
        result = self.run_wrapper("ordinary_warning", arguments=["update"])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.count.read_text(), "1")
        self.assertFalse(self.sleeps.exists())
        self.assertEqual(list(self.tmp.iterdir()), [])


@unittest.skipUnless(shutil.which("bash") and shutil.which("sed"), "Bash and sed are required")
class AptSourcesTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.apt = self.root / "etc/apt"
        self.cloud = self.root / "etc/cloud"
        self.helpers = self.root / "helpers"
        self.bin = self.root / "bin"
        self.tmp = self.root / "tmp"
        for directory in (
            self.apt / "sources.list.d",
            self.apt / "apt.conf.d",
            self.cloud / "templates",
            self.helpers,
            self.bin,
            self.tmp,
        ):
            directory.mkdir(parents=True)
        self.calls = self.root / "apt-calls"
        self.sources = self.apt / "sources.list.d/ubuntu.sources"
        self.mirrors = self.apt / "apt-mirrors.txt"
        (self.helpers / "os.sh").write_text(
            'is_ubuntu22() { [ "$RELEASE" = 22 ]; }\n', encoding="utf-8"
        )
        executable(
            self.bin / "apt-get",
            '#!/bin/sh\nprintf "%s\\n" "$*" >> "$CALLS_FILE"\nexit "$APT_RESULT"\n',
        )
        # Translate GNU sed's in-place option so the same fixture also runs
        # with BSD sed. All writes remain inside this temporary directory.
        executable(
            self.bin / "sed",
            r"""#!/bin/sh
[ "$1" = -i ] && [ "$2" = -E ] && [ "$#" -eq 4 ] || exit 64
case "$4" in "$FIXTURE_ROOT"/*) ;; *) exit 64 ;; esac
temporary=$(mktemp "$4.XXXXXX") || exit 1
if "$REAL_SED" -E "$3" "$4" > "$temporary"; then
    cat "$temporary" > "$4"
    rm -f "$temporary"
else
    status=$?
    rm -f "$temporary"
    exit "$status"
fi
""",
        )
        script = (BUILD / "configure-apt-sources.sh").read_text(encoding="utf-8")
        script = script.replace("/etc/apt", str(self.apt)).replace("/etc/cloud", str(self.cloud))
        self.script = self.root / "configure-apt-sources.sh"
        self.script.write_text(script, encoding="utf-8")
        self.env = {
            **os.environ,
            "PATH": str(self.bin) + os.pathsep + os.environ.get("PATH", ""),
            "HELPER_SCRIPTS": str(self.helpers),
            "TMPDIR": str(self.tmp),
            "FIXTURE_ROOT": str(self.root),
            "REAL_SED": shutil.which("sed"),
            "CALLS_FILE": str(self.calls),
            "APT_RESULT": "0",
            "APT_SNAPSHOT_TIMESTAMP": "",
            "RELEASE": "24",
        }

    def run_script(self, **environment):
        return subprocess.run(
            ["bash", "-e", str(self.script)],
            env={**self.env, **environment},
            text=True,
            capture_output=True,
            timeout=15,
        )

    def check_cloud_rerun(self, uri):
        self.sources.write_text(f"Types: deb\nURIs: {uri}\n", encoding="utf-8")
        (self.apt / "sources.list.d/extra.list").write_text("extra source\n", encoding="utf-8")
        first = self.run_script()
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        mirrors = self.mirrors.read_text(encoding="utf-8")
        sources = self.sources.read_text(encoding="utf-8")
        self.assertIn(f"{uri.rstrip('/')}/\tpriority:1\n", mirrors)
        self.assertIn(f"mirror+file:{self.mirrors}", sources)
        self.assertEqual(self.mirrors.stat().st_mode & 0o777, 0o644)
        second = self.run_script()
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        self.assertEqual(self.mirrors.read_text(encoding="utf-8"), mirrors)
        self.assertEqual(self.sources.read_text(encoding="utf-8"), sources)
        self.assertEqual(self.calls.read_text().splitlines(), ["update", "update"])
        self.assertEqual(list(self.tmp.iterdir()), [])

    def test_azure_priority_survives_reruns(self):
        self.check_cloud_rerun("http://azure.archive.ubuntu.com/ubuntu/")

    def test_aws_priority_survives_reruns(self):
        self.check_cloud_rerun("http://us-east-2.ec2.archive.ubuntu.com/ubuntu")

    def test_unknown_previous_priority_is_not_reused(self):
        self.sources.write_text(f"URIs: mirror+file:{self.mirrors}\n", encoding="utf-8")
        self.mirrors.write_text("http://untrusted.invalid/ubuntu/ priority:1\n", encoding="utf-8")
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        mirrors = self.mirrors.read_text(encoding="utf-8")
        self.assertNotIn("priority:1", mirrors)
        self.assertNotIn("untrusted", mirrors)
        self.assertEqual(len(mirrors.splitlines()), 2)

    def test_ubuntu22_source_list_is_rewritten(self):
        source_list = self.apt / "sources.list"
        source_list.write_text(
            "deb http://us-east-2.ec2.archive.ubuntu.com/ubuntu jammy main\n",
            encoding="utf-8",
        )
        result = self.run_script(RELEASE="22")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(f"mirror+file:{self.mirrors}", source_list.read_text())
        self.assertIn("priority:1", self.mirrors.read_text())
        self.assertTrue((self.cloud / "templates/sources.list.ubuntu.tmpl").is_file())

    def test_update_failure_propagates(self):
        self.sources.write_text("URIs: http://archive.ubuntu.com/ubuntu/\n", encoding="utf-8")
        result = self.run_script(APT_RESULT="23")
        self.assertEqual(result.returncode, 23, result.stdout + result.stderr)
        self.assertEqual(self.calls.read_text().splitlines(), ["update"])

    def test_missing_source_fails_before_writing_mirrors(self):
        result = self.run_script()
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.mirrors.exists())
        self.assertFalse(self.calls.exists())


class CommonAptConfiguration(unittest.TestCase):
    def test_netcat_mapping_and_system_path(self):
        tasks = DEVELOPMENT_TASKS.read_text(encoding="utf-8")
        match = re.search(
            r"(?ms)^- name: Install common APT packages\n(.*?)(?=^- name:|\Z)", tasks
        )
        self.assertIsNotNone(match)
        task = match[1]
        self.assertIn("map('regex_replace', '^netcat$', 'netcat-openbsd') | unique | list", task)
        self.assertEqual(
            re.sub("^netcat$", "netcat-openbsd", "netcat"), "netcat-openbsd"
        )
        self.assertEqual(
            re.sub("^netcat$", "netcat-openbsd", "netcat-traditional"),
            "netcat-traditional",
        )
        path = re.search(r"(?m)^    PATH: (.*)$", task)
        self.assertIsNotNone(path)
        directories = path[1].split(":")
        self.assertNotIn("/usr/local/bin", directories)
        self.assertNotIn("/usr/local/sbin", directories)
        self.assertLess(directories.index("/usr/bin"), directories.index("/opt/runner-provisioning/bin"))


@unittest.skipUnless(shutil.which("bash"), "Bash is unavailable")
class PackerCommonAptTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.helpers = self.root / "helpers"
        self.helpers.mkdir()
        shutil.copyfile(ROOT / "images/ubuntu/scripts/helpers/install.sh", self.helpers / "install.sh")
        with (self.helpers / "install.sh").open("a", encoding="utf-8") as helpers:
            helpers.write('\ninvoke_tests() { "$STUBS/invoke_tests" "$@"; }\n')
        self.calls = self.root / "apt-calls"
        self.validation = self.root / "validation"
        self.toolset = self.root / "toolset.json"
        executable(
            self.bin / "jq",
            r"""#!/usr/bin/env python3
import json
import sys

flag, query, filename = sys.argv[1:]
if flag != "-r" or query not in (".apt.common_packages[]", ".apt.cmd_packages[]"):
    sys.exit(64)
with open(filename, encoding="utf-8") as stream:
    toolset = json.load(stream)
for package in toolset["apt"][query.split(".")[2][:-2]]:
    print(package)
""",
        )
        executable(
            self.bin / "apt-get",
            r"""#!/bin/sh
[ "$#" -eq 3 ] || exit 64
printf '%s\t%s\t%s\n' "$1" "$2" "$3" >> "$APT_CALLS"
[ "$APT_FAIL" = 0 ] || exit "$APT_FAIL"
""",
        )
        executable(
            self.bin / "invoke_tests",
            '#!/bin/sh\nprintf "%s\\n" "$*" > "$VALIDATION_FILE"\n',
        )
        self.env = {
            **os.environ,
            "PATH": str(self.bin) + os.pathsep + os.environ.get("PATH", ""),
            "HELPER_SCRIPTS": str(self.helpers),
            "STUBS": str(self.bin),
            "INSTALLER_SCRIPT_FOLDER": str(self.root),
            "APT_CALLS": str(self.calls),
            "VALIDATION_FILE": str(self.validation),
            "APT_FAIL": "0",
        }

    def run_installer(self, toolset, **environment):
        shutil.copyfile(toolset, self.toolset)
        return subprocess.run(
            ["bash", "-e", str(BUILD / "install-apt-common.sh")],
            env={**self.env, **environment},
            text=True,
            capture_output=True,
            timeout=30,
        )

    def test_packer_installs_resolvable_netcat_for_both_releases(self):
        import json

        for release in ("2404", "2604"):
            with self.subTest(release=release):
                template = (
                    ROOT / "images/ubuntu/templates"
                    / f"build.ubuntu-{release[:2]}_{release[2:]}.pkr.hcl"
                )
                self.assertIn(
                    "/scripts/build/install-apt-common.sh",
                    template.read_text(encoding="utf-8"),
                )
                toolset = ROOT / f"images/ubuntu/toolsets/toolset-{release}.json"
                packages = json.loads(toolset.read_text(encoding="utf-8"))["apt"]
                expected = packages["common_packages"] + packages["cmd_packages"]
                self.assertIn("netcat", expected)
                result = self.run_installer(toolset)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                actual = self.calls.read_text(encoding="utf-8").splitlines()
                self.assertEqual(
                    actual,
                    [
                        "install\t--no-install-recommends\t"
                        + ("netcat-openbsd" if package == "netcat" else package)
                        for package in expected
                    ],
                )
                self.assertEqual(self.validation.read_text().strip(), "Apt")
                self.calls.unlink()
                self.validation.unlink()

    def test_only_exact_netcat_name_is_mapped(self):
        import json

        fixture = self.root / "fixture.json"
        fixture.write_text(
            json.dumps(
                {"apt": {"common_packages": ["curl", "netcat"], "cmd_packages": ["netcat-traditional", "git"]}}
            ),
            encoding="utf-8",
        )
        result = self.run_installer(fixture)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(
            self.calls.read_text(encoding="utf-8").splitlines(),
            [
                "install\t--no-install-recommends\tcurl",
                "install\t--no-install-recommends\tnetcat-openbsd",
                "install\t--no-install-recommends\tnetcat-traditional",
                "install\t--no-install-recommends\tgit",
            ],
        )

    def test_failed_install_stops_before_validation(self):
        toolset = ROOT / "images/ubuntu/toolsets/toolset-2404.json"
        result = self.run_installer(toolset, APT_FAIL="29")
        self.assertEqual(result.returncode, 29, result.stdout + result.stderr)
        self.assertEqual(len(self.calls.read_text().splitlines()), 1)
        self.assertFalse(self.validation.exists())


if __name__ == "__main__":
    unittest.main()
