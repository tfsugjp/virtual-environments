"""Regression checks for Unix image provisioning trust boundaries."""

import base64
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
SSH_SCRIPTS = (
    "images/ubuntu/scripts/build/install-git.sh",
    "images/ubuntu-slim/scripts/build/install-git.sh",
    "images/macos/scripts/build/configure-ssh.sh",
)
AZURE_FINGERPRINT = "SHA256:ohD8VZEXGWo6Ez8GSEJQ9WpafgLFsOfLOtGGQCQo6Og"


class UnixImageSecurityTests(unittest.TestCase):
    def test_pinned_github_key_and_azure_fingerprint(self):
        for path in SSH_SCRIPTS:
            with self.subTest(path=path):
                script = (ROOT / path).read_text(encoding="utf-8")
                line = next(line for line in script.splitlines()
                            if "'github.com ssh-ed25519 " in line)
                key = line.split("ssh-ed25519 ", 1)[1].split("'")[0]
                digest = hashlib.sha256(base64.b64decode(key)).digest()
                fingerprint = base64.b64encode(digest).decode().rstrip("=")
                self.assertEqual(fingerprint, "+DiY3wvvV6TuJJhbpZisF/zLDA0zPMSvHdkr4UvCOqU")
                self.assertIn(AZURE_FINGERPRINT, script)
                self.assertIn('[[ "$fingerprint" ==', script)
                self.assertIn('[[ -n "$azure_key" ]]', script)

    def test_no_global_git_trust_or_broad_permission_changes(self):
        paths = (
            "images/ubuntu/scripts/build/install-git.sh",
            "images/ubuntu-slim/scripts/build/install-git.sh",
            "images/macos/scripts/build/install-git.sh",
            "images/macos/scripts/build/configure-ssh.sh",
            "images/ubuntu-slim/scripts/build/configure-system.sh",
            "images/ubuntu-slim/scripts/build/install-nodejs.sh",
        )
        for path in paths:
            with self.subTest(path=path):
                script = (ROOT / path).read_text(encoding="utf-8")
                self.assertNotIn("directory = *", script)
                self.assertNotIn('safe.directory "*"', script)
                self.assertNotRegex(script, r"chmod\s+(-R\s+)?777")
                self.assertNotRegex(script, r"chmod\s+-R\s+[^\n]*\s/(opt|usr/share|usr/local/bin)(?:\s|$)")

    def test_heroku_apt_uses_only_verified_key(self):
        script = (ROOT / "images/ubuntu/scripts/build/install-heroku.sh").read_text(encoding="utf-8")
        self.assertNotIn("trusted=yes", script)
        self.assertIn("signed-by=%s", script)
        self.assertIn("EAB29D16009525636E0A6605868C56076B935C6E", script)
        self.assertIn('[[ "$fingerprint" == "$HEROKU_FINGERPRINT" ]]', script)
        self.assertIn('gpg --batch --with-colons --show-keys "$key_file"', script)
        self.assertIn("if (count != 1) exit 1", script)

    def test_protected_slim_and_macos_paths(self):
        helper = (ROOT / "images/ubuntu-slim/scripts/helpers/protected-tools.sh").read_text(encoding="utf-8")
        self.assertIn("validate_slim_protected_tree", helper)
        self.assertIn("-perm /022", helper)
        self.assertIn("! -user root", helper)
        self.assertIn("/opt/runner-provisioning/bin", helper)
        for path in ("configure-environment.sh", "install-actions-cache.sh", "install-nodejs.sh"):
            script = (ROOT / "images/ubuntu-slim/scripts/build" / path).read_text(encoding="utf-8")
            self.assertIn("prepare_slim_provisioning", script)
            self.assertNotRegex(script, r"chmod\s+-R")
        environment = (ROOT / "images/ubuntu-slim/scripts/build/configure-environment.sh").read_text(encoding="utf-8")
        self.assertIn("AGENT_TOOLSDIRECTORY=/opt/runner-toolcache", environment)
        self.assertIn("0:1777", environment)
        node = (ROOT / "images/ubuntu-slim/scripts/build/install-nodejs.sh").read_text(encoding="utf-8")
        self.assertIn("N_PREFIX=/opt/runner-provisioning", node)
        self.assertNotIn("/usr/local/bin/npm", node)
        vcpkg = (ROOT / "images/macos/scripts/build/install-vcpkg.sh").read_text(encoding="utf-8")
        self.assertNotRegex(vcpkg, r"chmod\s+-R")
        self.assertIn("/opt/runner-provisioning", vcpkg)
        self.assertIn("buildtrees downloads packages installed", vcpkg)

    @unittest.skipUnless(os.name == "posix" and shutil.which("bash") and shutil.which("git"),
                         "requires Bash and Git")
    def test_git_wildcards_are_removed_without_changing_explicit_entries(self):
        paths = ("images/ubuntu/scripts/build/install-git.sh",
                 "images/ubuntu-slim/scripts/build/install-git.sh",
                 "images/macos/scripts/build/install-git.sh")
        with tempfile.TemporaryDirectory() as temp:
            system = Path(temp) / "system"
            global_config = Path(temp) / "global"
            contents = ("[safe]\n\tdirectory = *\n\tdirectory = /tmp/*\n"
                        "\tdirectory = /trusted/project\n")
            environment = dict(os.environ, GIT_CONFIG_SYSTEM=str(system), GIT_CONFIG_GLOBAL=str(global_config))
            for name in ("GIT_CONFIG", "GIT_CONFIG_NOSYSTEM", "GIT_CONFIG_COUNT"):
                environment.pop(name, None)
            for path in paths:
                with self.subTest(path=path):
                    script = (ROOT / path).read_text(encoding="utf-8")
                    start = script.index("remove_git_safe_wildcard() {")
                    end = script.index("\n}\n", start) + len("\n}\n")
                    fragment = ('set -e\n' + script[start:end] +
                                'remove_git_safe_wildcard --system "$1"\n'
                                'remove_git_safe_wildcard --global "$1"\n')
                    system.write_text(contents, encoding="utf-8")
                    global_config.write_text(contents, encoding="utf-8")
                    for _ in range(2):
                        subprocess.run(["bash", "-c", fragment, "test", shutil.which("git")],
                                       env=environment, check=True, capture_output=True, text=True)
                    for config in (system, global_config):
                        result = config.read_text(encoding="utf-8")
                        self.assertNotIn("directory = *", result)
                        self.assertNotIn("directory = /tmp/*", result)
                        self.assertIn("directory = /trusted/project", result)
            self.assertIn("runuser -u", (ROOT / paths[0]).read_text(encoding="utf-8"))

    @unittest.skipUnless(os.name == "posix" and shutil.which("bash") and shutil.which("awk"),
                         "requires Bash and awk")
    def test_heroku_rejects_mismatched_or_multiple_primary_keys(self):
        script = (ROOT / "images/ubuntu/scripts/build/install-heroku.sh").read_text(encoding="utf-8")
        start = script.index("key_info=")
        end = script.index("keyring=$(mktemp", start)
        fingerprint = "EAB29D16009525636E0A6605868C56076B935C6E"
        fragment = ('set -e -o pipefail\n'
                    'gpg() { printf "%s\n" "$MOCK_GPG_OUTPUT"; }\n'
                    f'HEROKU_FINGERPRINT={fingerprint}\nkey_file=unused\n' + script[start:end])
        good = "pub:::::::::\nfpr:::::::::" + fingerprint + ":\n"
        for key_info, expected in ((good, 0), (good.replace(fingerprint, "BAD"), 1),
                                   (good + "pub:::::::::\nfpr:::::::::OTHER:\n", 1)):
            with self.subTest(key_info=key_info):
                result = subprocess.run(["bash", "-c", fragment], env=dict(os.environ, MOCK_GPG_OUTPUT=key_info),
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode == 0, expected == 0)

    @unittest.skipUnless(os.name == "posix" and shutil.which("bash")
                         and Path("/usr/bin/sha256sum").is_file(), "requires Bash and sha256sum")
    def test_slim_node_installer_rejects_modified_payload(self):
        script = (ROOT / "images/ubuntu-slim/scripts/build/install-nodejs.sh").read_text(encoding="utf-8")
        self.assertIn("NODE_INSTALLER_COMMIT=443f75e6bb425f1a2d6e36c4b2032e6e9b6e1e99", script)
        self.assertIn("NODE_INSTALLER_SHA256=237cd162702378f121786691965575098b40e11f80425c81b27c64ca662ae813",
                      script)
        self.assertLess(script.index('verify_node_installer "$node_stage/n"'),
                        script.index("/usr/bin/bash --noprofile --norc"))
        self.assertIn("/usr/bin/env -i HOME=/root PATH=/usr/sbin:/usr/bin:/sbin:/bin N_PREFIX=", script)
        start = script.index("verify_node_installer() {")
        end = script.index("\n}\n", start) + len("\n}\n")
        fragment = ('set -e\n' + script[start:end] +
                    'NODE_INSTALLER_SHA256=$1\nverify_node_installer "$2"\n')
        with tempfile.TemporaryDirectory() as temp:
            payload = Path(temp) / "installer"
            payload.write_bytes(b"approved installer")
            expected = hashlib.sha256(payload.read_bytes()).hexdigest()
            subprocess.run(["bash", "-c", fragment, "test", expected, str(payload)],
                           check=True, capture_output=True)
            payload.write_bytes(b"modified installer")
            result = subprocess.run(["bash", "-c", fragment, "test", expected, str(payload)],
                                    capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("SHA-256 mismatch", result.stderr)

    @unittest.skipUnless(os.name == "posix" and shutil.which("bash") and shutil.which("ssh-keygen"),
                         "requires Bash and OpenSSH")
    def test_ssh_registration_rejects_unverified_keys_and_is_idempotent(self):
        real_keygen = shutil.which("ssh-keygen")
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            key_path = directory / "fixture"
            subprocess.run([real_keygen, "-q", "-t", "rsa", "-b", "2048", "-N", "", "-f", str(key_path)],
                           check=True, capture_output=True)
            key = key_path.with_suffix(".pub").read_text(encoding="utf-8").split()[1]
            tools = directory / "bin"
            tools.mkdir()
            (tools / "ssh-keyscan").write_text(
                '#!/bin/sh\nprintf "%s\\n" "ssh.dev.azure.com ssh-rsa $TEST_KEY"\n', encoding="utf-8")
            (tools / "ssh-keygen").write_text(
                '#!/bin/sh\nif [ "$1" = "-l" ]; then\n'
                '  cat >/dev/null\n  printf "2048 %s test (RSA)\\n" "$MOCK_FINGERPRINT"\n'
                'else\n  exec "$REAL_KEYGEN" "$@"\nfi\n', encoding="utf-8")
            for tool in tools.iterdir():
                tool.chmod(0o755)
            environment = dict(os.environ, PATH=str(tools) + os.pathsep + os.environ["PATH"],
                               REAL_KEYGEN=real_keygen, TEST_KEY=key)
            for path in SSH_SCRIPTS:
                with self.subTest(path=path):
                    script = (ROOT / path).read_text(encoding="utf-8")
                    start = script.index("# Pin GitHub's published Ed25519 key")
                    end = script.index("trap - EXIT", start) + len("trap - EXIT")
                    fragment = 'set -e -o pipefail\nknown_hosts="$1"\n' + script[start:end] + "\n"
                    known_hosts = directory / "known_hosts"
                    original = f"other.example ssh-rsa {key}\n"
                    known_hosts.write_text(original, encoding="utf-8")
                    environment["MOCK_FINGERPRINT"] = "SHA256:untrusted"
                    result = subprocess.run(["bash", "-c", fragment, "test", str(known_hosts)],
                                            env=environment, capture_output=True, text=True)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(known_hosts.read_text(encoding="utf-8"), original)
                    environment["MOCK_FINGERPRINT"] = AZURE_FINGERPRINT
                    for _ in range(2):
                        subprocess.run(["bash", "-c", fragment, "test", str(known_hosts)],
                                       env=environment, check=True, capture_output=True, text=True)
                    contents = known_hosts.read_text(encoding="utf-8")
                    self.assertIn(original, contents)
                    self.assertEqual(contents.count("github.com ssh-ed25519 "), 1)
                    self.assertEqual(contents.count("ssh.dev.azure.com ssh-rsa "), 1)

                    shared = f"github.com,other.example ssh-rsa {key}\n"
                    known_hosts.write_text(shared, encoding="utf-8")
                    result = subprocess.run(["bash", "-c", fragment, "test", str(known_hosts)],
                                            env=environment, capture_output=True, text=True)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(known_hosts.read_text(encoding="utf-8"), shared)


if __name__ == "__main__":
    unittest.main()
