"""Check that live Git installers preserve host configuration."""

import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import unittest


BUILD = Path(__file__).resolve().parents[2] / "images/ubuntu/scripts/build"


def isolated_git_installer(root):
    """Redirect absolute Git calls after the installer clears its environment."""
    git = shutil.which("git")
    if not git:
        raise unittest.SkipTest("requires Git")
    wrapper = root / "isolated-git"
    values = (
        f"HOME={root}",
        f"GIT_CONFIG_SYSTEM={root / 'gitconfig'}",
        f"GIT_CONFIG_GLOBAL={root / 'global-gitconfig'}",
        "PATH=/usr/bin:/bin",
    )
    arguments = " ".join(shlex.quote(value) for value in values)
    wrapper.write_text(
        f'#!/bin/sh\nexec /usr/bin/env -i {arguments} {shlex.quote(git)} "$@"\n',
        encoding="utf-8",
    )
    wrapper.chmod(0o755)
    script = (BUILD / "install-git.sh").read_text(encoding="utf-8")
    script = script.replace("/usr/bin/git", shlex.quote(str(wrapper)))
    copy = root / "install-git.sh"
    copy.write_text(script, encoding="utf-8")
    return copy


@unittest.skipUnless(os.name == "posix" and shutil.which("bash"), "requires Bash on Linux")
class GitLiveInstallers(unittest.TestCase):
    def test_live_git_removes_only_wildcards_in_isolated_configs(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            helpers = root / "helpers"
            helpers.mkdir()
            (helpers / "install.sh").write_text(
                "update_live_apt_cache() { :; }\n"
                "install_live_apt_packages() { :; }\n"
                "invoke_tests() { :; }\n",
                encoding="utf-8",
            )
            contents = "[safe]\n directory = *\n directory = /tmp/*\n directory = /trusted/project\n"
            configs = (root / "gitconfig", root / "global-gitconfig")
            for config in configs:
                config.write_text(contents, encoding="utf-8")
            copy = isolated_git_installer(root)
            env = dict(os.environ, HELPER_SCRIPTS=str(helpers), SUDO_USER="")
            env.pop("BASH_ENV", None)
            for _ in range(2):
                subprocess.run(["bash", "-e", str(copy), "--live-host"], env=env,
                               check=True, capture_output=True, text=True)
            for config in configs:
                result = config.read_text(encoding="utf-8")
                self.assertNotIn("directory = *", result)
                self.assertNotIn("directory = /tmp/*", result)
                self.assertIn("directory = /trusted/project", result)

    def test_live_paths_use_package_helper_without_editing_host_configuration(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            helpers = root / "helpers"
            helpers.mkdir()
            (root / "opt").mkdir()
            (helpers / "os.sh").write_text('is_x64() { return 0; }\nis_arm64() { return 1; }\n')
            (helpers / "install.sh").write_text("""
update_live_apt_cache() { echo update >> "$CALL_LOG"; }
install_live_apt_packages() {
    echo "install $*" >> "$CALL_LOG"
    if [[ ${2:-} == git-lfs ]]; then
        [[ $GIT_CONFIG_SYSTEM == "$TEST_ROOT"/opt/.git-lfs.*/gitconfig && -f $GIT_CONFIG_SYSTEM ]] || return 1
        [[ $GIT_CONFIG_GLOBAL == /dev/null ]] || return 1
    fi
    if [[ ${2:-} == */gh.deb ]]; then printf '#!/bin/sh\\nexit 0\\n' > "$TEST_GH"; chmod +x "$TEST_GH"; fi
}
invoke_tests() { echo "test $*" >> "$CALL_LOG"; }
validate_download_path() { :; }
resolve_github_release_asset_url() { echo https://example.invalid/package; }
download_with_retry() { echo package > "$2"; echo "$2"; }
get_checksum_from_url() { echo checksum; }
use_checksum_comparison() { echo checksum >> "$CALL_LOG"; }
""")
            shell_env = root / "bash-env"
            shell_env.write_text("""
dpkg-query() { printf 'not installed'; }
forbidden_command() { echo "unexpected $*" >> "$CALL_LOG"; return 1; }
apt-get() { forbidden_command apt-get "$@"; }
add-apt-repository() { forbidden_command add-apt-repository "$@"; }
ssh-keyscan() { forbidden_command ssh-keyscan "$@"; }
curl() { forbidden_command curl "$@"; }
""")
            log = root / "calls"
            gh = root / "gh"
            env = dict(os.environ, HELPER_SCRIPTS=str(helpers), BASH_ENV=str(shell_env),
                       CALL_LOG=str(log), TEST_GH=str(gh), TEST_ROOT=str(root), SUDO_USER="")
            git_copy = isolated_git_installer(root)
            for name, expected in (("git", "install -- git git-ftp"),
                                   ("git-lfs", "install -- git-lfs"),
                                   ("github-cli", None)):
                with self.subTest(name=name):
                    log.write_text("")
                    script = (BUILD / f"install-{name}.sh").read_text(encoding="utf-8")
                    script = script.replace("/opt/.github-cli.", str(root / "opt/.github-cli."))
                    script = script.replace("/opt/.git-lfs.", str(root / "opt/.git-lfs."))
                    script = script.replace("/usr/bin/gh", str(gh))
                    script = script.replace("/etc/gitconfig", str(root / "gitconfig"))
                    script = script.replace("/etc/ssh/ssh_known_hosts", str(root / "known_hosts"))
                    if name == "git":
                        copy = git_copy
                    else:
                        copy = root / f"install-{name}.sh"
                        copy.write_text(script, encoding="utf-8")
                    result = subprocess.run(["bash", "-e", str(copy), "--live-host"], env=env,
                                            capture_output=True, text=True, check=False)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    calls = log.read_text().splitlines()
                    self.assertFalse(any("unexpected" in call for call in calls), calls)
                    if expected:
                        self.assertIn("update", calls)
                        self.assertIn(expected, calls)
                    else:
                        self.assertIn("checksum", calls)
                        self.assertTrue(any(call.startswith("install -- ") for call in calls))
                    self.assertFalse((root / "gitconfig").exists())
                    self.assertFalse((root / "global-gitconfig").exists())
                    self.assertFalse((root / "known_hosts").exists())


if __name__ == "__main__":
    unittest.main()
