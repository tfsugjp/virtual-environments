"""Exercise Node CLI aliases with an isolated npm fixture."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
INSTALLER = ROOT / "images/ubuntu/scripts/build/install-nodejs.sh"


@unittest.skipUnless(os.name == "posix" and shutil.which("bash"), "POSIX Bash is unavailable")
class NodeInstaller(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.helpers = self.root / "helpers"
        self.helpers.mkdir()
        self.prefix = self.root / "prefix"
        (self.helpers / "build-toolcache.sh").write_text(r'''
prepare_build_toolcache() {
    export PROVISIONING_PREFIX="$TEST_ROOT/prefix" PROVISIONING_BIN="$TEST_ROOT/prefix/bin"
    mkdir -p "$PROVISIONING_BIN"
}
validate_local_node_tools() {
    local entry
    for entry in "$PROVISIONING_BIN/"*; do
        [[ ! -L "$entry" || -e "$entry" ]] || return 1
    done
}
create_build_toolcache_stage() { mktemp -d "$TEST_ROOT/stage.XXXXXXXX"; }
curl() { cp "$TEST_ROOT/n-fixture" "$4"; }
publish_provisioning_file() {
    cp "$2" "$PROVISIONING_BIN/.publish"
    chmod 0755 "$PROVISIONING_BIN/.publish"
    mv -T "$PROVISIONING_BIN/.publish" "$PROVISIONING_BIN/$3"
}
''', encoding="utf-8")
        (self.helpers / "install.sh").write_text(r'''
get_toolset_value() {
    case "$1" in
        .node.default) echo 24 ;;
        '.node_modules[].name') printf '%s\n' "$TEST_MODULES" ;;
        *) return 1 ;;
    esac
}
invoke_tests() { :; }
''', encoding="utf-8")
        (self.root / "n-fixture").write_text(r'''#!/bin/bash
mkdir -p "$N_PREFIX/bin"
if [[ ! -e "$N_PREFIX/bin/node" ]]; then
    printf '#!/bin/sh\nexec /bin/bash "$@"\n' > "$N_PREFIX/bin/node"
    cp "$TEST_ROOT/npm-fixture" "$N_PREFIX/bin/npm"
    chmod 0755 "$N_PREFIX/bin/node" "$N_PREFIX/bin/npm"
fi
''', encoding="utf-8")
        (self.root / "npm-fixture").write_text(r'''
set -e
prefix=
previous=
vercel=false
for arg in "$@"; do
    if [[ "$previous" == --prefix ]]; then prefix=$arg; fi
    if [[ "$arg" == vercel ]]; then vercel=true; fi
    previous=$arg
done
[[ "$prefix" == */prefix ]] || exit 2
printf '%s\n' "$@" > "$prefix/npm-arguments"
if $vercel && [[ ! -e "$prefix/skip-vercel" ]]; then
    # Model npm replacing a package whose CLI path changes between versions.
    [[ ! -L "$prefix/bin/now" ]] || exit 44
    target="$prefix/lib/node_modules/vercel"
    mkdir -p "$target"
    if [[ -d "$target/v1" ]]; then
        rm -rf -- "$target/v1"
        version=v2
    else
        version=v1
    fi
    mkdir -p "$target/$version"
    printf '#!/bin/sh\necho %s\n' "$version" > "$target/$version/cli"
    chmod 0755 "$target/$version/cli"
    ln -sfn "../lib/node_modules/vercel/$version/cli" "$prefix/bin/vercel"
fi
''', encoding="utf-8")

    def run_installer(self, modules):
        return subprocess.run(
            ["bash", str(INSTALLER)],
            env={**os.environ, "HELPER_SCRIPTS": str(self.helpers),
                 "TEST_ROOT": str(self.root), "TEST_MODULES": modules},
            text=True, capture_output=True, timeout=30, check=False,
        )

    def test_without_vercel_does_not_create_alias(self):
        result = self.run_installer("n\nyarn")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.prefix / "bin/now").exists())
        self.assertEqual((self.prefix / "npm-arguments").read_text().splitlines(),
                         ["install", "--global", "--prefix", str(self.prefix), "n", "yarn"])

    def test_legacy_alias_survives_npm_replacing_its_target(self):
        result = self.run_installer("n\nvercel")
        self.assertEqual(result.returncode, 0, result.stderr)
        alias = self.prefix / "bin/now"
        self.assertEqual(subprocess.check_output([str(alias)], text=True).strip(), "v1")
        alias.unlink()
        alias.symlink_to(self.prefix / "lib/node_modules/vercel/v1/cli")
        result = self.run_installer("n\nvercel")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(alias.is_symlink())
        self.assertEqual(subprocess.check_output([str(alias)], text=True).strip(), "v2")
        self.assertEqual(list(self.root.glob("stage.*")), [])

    def test_missing_vercel_and_unmanaged_alias_fail(self):
        self.prefix.mkdir()
        (self.prefix / "skip-vercel").touch()
        result = self.run_installer("vercel")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Vercel CLI was not installed", result.stderr)
        (self.prefix / "bin/now").write_text("unmanaged\n", encoding="utf-8")
        result = self.run_installer("vercel")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unmanaged now executable", result.stderr)
        self.assertEqual((self.prefix / "bin/now").read_text(), "unmanaged\n")

    def test_rejects_invalid_package_names(self):
        result = self.run_installer("--prefix=/tmp/unexpected")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Invalid Node package name", result.stderr)
        self.assertFalse((self.prefix / "npm-arguments").exists())


if __name__ == "__main__":
    unittest.main()
