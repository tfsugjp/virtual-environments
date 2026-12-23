"""Check the NVM installer contract without changing host profiles."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


BUILD = Path(__file__).resolve().parents[2] / "images/ubuntu/scripts/build"


@unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("bash"), "requires Bash on Linux")
class NvmStagingTests(unittest.TestCase):
    def test_custom_nvm_dir_exists_before_upstream_installer_runs(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            helpers = root / "helpers"
            helpers.mkdir()
            (root / "prefix").mkdir()
            bin_dir = root / "bin"
            bin_dir.mkdir()
            jq = bin_dir / "jq"
            jq.write_text("#!/bin/sh\nprintf 'v0.42.0\\n'\n", encoding="utf-8")
            jq.chmod(0o755)
            (helpers / "build-toolcache.sh").write_text("""
prepare_build_toolcache() { export PROVISIONING_PREFIX="$TEST_ROOT/prefix"; }
create_build_toolcache_stage() { mktemp -d "$TEST_ROOT/stage.XXXXXXXX"; }
validate_build_toolcache_stage() { :; }
publish_provisioning_tree() { mv "$2" "$PROVISIONING_PREFIX/$3"; }
""", encoding="utf-8")
            (helpers / "install.sh").write_text("""
get_github_api_json() { printf '{"tag_name":"v0.42.0"}\\n'; }
download_with_retry() { cp "$HELPER_SCRIPTS/upstream.sh" "$2"; printf '%s\\n' "$2"; }
""", encoding="utf-8")
            (helpers / "upstream.sh").write_text("""#!/bin/bash -e
# Upstream rejects an absent custom NVM_DIR.
[[ -d $NVM_DIR ]] || { echo "custom NVM_DIR does not exist" >&2; exit 1; }
[[ $METHOD == script && $PROFILE == /dev/null && $NVM_INSTALL_VERSION == v0.42.0 ]]
[[ $HOME == "${NVM_DIR%/nvm}/home" && -d $HOME ]]
[[ $(stat -c '%a' "$NVM_DIR") == 755 ]]
[[ -z ${UNTRUSTED_TEST_VAR+x} ]]
printf 'fixture nvm\\n' > "$NVM_DIR/nvm.sh"
printf 'fixture exec\\n' > "$NVM_DIR/nvm-exec"
chmod 0755 "$NVM_DIR/nvm-exec"
""", encoding="utf-8")
            script = (BUILD / "install-nvm.sh").read_text(encoding="utf-8")
            # Stop before the host profile section and use only fixture helpers.
            script = script.split("# User shells keep their own Node installations.", 1)[0]
            script = script.replace("export PATH=/usr/sbin:/usr/bin:/sbin:/bin",
                                    'export PATH="$TEST_ROOT/bin:/usr/sbin:/usr/bin:/sbin:/bin"')
            copy = root / "install-nvm.sh"
            copy.write_text(script, encoding="utf-8")
            env = dict(os.environ, TEST_ROOT=temp, HELPER_SCRIPTS=str(helpers), UNTRUSTED_TEST_VAR="set")
            for attempt in range(2):
                with self.subTest(attempt=attempt):
                    result = subprocess.run(["bash", "-e", str(copy), "--live-host"], env=env,
                                            text=True, capture_output=True, check=False)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertTrue((root / "prefix/nvm/nvm.sh").is_file())
                    self.assertEqual((root / "prefix/nvm").stat().st_mode & 0o777, 0o755)
                    self.assertFalse(list(root.glob("stage.*")))


if __name__ == "__main__":
    unittest.main()
