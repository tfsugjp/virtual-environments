"""Exercise private LLDB installation with local package fixtures."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


BUILD = Path(__file__).resolve().parents[2] / "images/ubuntu/scripts/build"


@unittest.skipUnless(os.name == "posix" and all(shutil.which(cmd) for cmd in
                                                ("bash", "dpkg", "dpkg-deb")),
                     "requires Bash and Debian package tools")
class ClangLldbIsolationTests(unittest.TestCase):
    def test_private_lldb_uses_matching_packages_and_reuses_the_tree(self):
        for major in ("20", "22"):
            with self.subTest(major=major):
                self.exercise_private_lldb(major)

    def exercise_private_lldb(self, major):
        source = (BUILD / "install-clang.sh").read_text(encoding="utf-8")
        body = source.split("install_private_lldb() (\n", 1)[1].split("\n)\n", 1)[0]
        version = f"1:{major}.1.8-2ubuntu8"
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            packages = root / "packages"
            packages.mkdir()
            prefix = root / "prefix"
            (prefix / "bin").mkdir(parents=True)
            for name in (f"lldb-{major}", f"python3-lldb-{major}", f"liblldb-{major}"):
                package = root / name
                (package / "DEBIAN").mkdir(parents=True)
                (package / "DEBIAN/control").write_text(
                    f"Package: {name}\nVersion: {version}\nArchitecture: all\n"
                    "Maintainer: Test <test@example.invalid>\nDescription: Fixture\n",
                    encoding="utf-8",
                )
                if name == f"lldb-{major}":
                    binary = package / f"usr/lib/llvm-{major}/bin/lldb"
                    binary.parent.mkdir(parents=True)
                    binary.write_text(f"#!/bin/sh\necho lldb version {major}\n", encoding="utf-8")
                    binary.chmod(0o755)
                    doc = package / f"usr/share/doc/lldb-{major}"
                    doc.mkdir(parents=True)
                    (doc / "changelog.Debian.gz").symlink_to(f"../libllvm{major}/changelog.Debian.gz")
                if name == f"python3-lldb-{major}":
                    module = package / f"usr/lib/llvm-{major}/lib/python3.14/site-packages/lldb"
                    module.mkdir(parents=True)
                    if major == "22":
                        (module / "native").mkdir()
                        (module / "_lldb.cpython-314-test.so").write_bytes(b"fixture")
                        (module / "native/_lldb.cpython-314-test.so").symlink_to("../../../../liblldb.so")
                    (module / "__init__.py").write_text(
                        "from pathlib import Path\n"
                        "native = Path(__file__).parent / 'native'\n"
                        "assert not native.exists() or (native / '_lldb.cpython-314-test.so').is_file()\n"
                        "class SBDebugger:\n"
                        "    @staticmethod\n"
                        "    def GetVersionString():\n"
                        f"        return 'lldb version {major}'\n", encoding="utf-8",
                    )
                subprocess.run(["dpkg-deb", "--build", str(package), str(packages / f"{name}.deb")],
                               check=True, capture_output=True)
            shell = """
set -e
PROVISIONING_PREFIX="$TEST_ROOT/prefix"
HELPER_SCRIPTS="$TEST_ROOT/helpers"
dpkg-query() {
    if [[ ${!#} == "lldb-$TEST_MAJOR" ]]; then return 1; fi
    printf '%s' "$TEST_PACKAGE_VERSION"
}
apt-get() {
    printf 'download\\n' >> "$TEST_ROOT/downloads"
    cp "$TEST_ROOT"/packages/*.deb .
}
create_build_toolcache_stage() { mktemp -d "$TEST_ROOT/stage.XXXXXXXX"; }
validate_build_toolcache_stage() { :; }
publish_provisioning_tree() { mv "$2" "$PROVISIONING_PREFIX/$3"; }
link_provisioning_tool() { ln -sfn "$1" "$PROVISIONING_PREFIX/bin/$2"; }
install_private_lldb() (
""" + body + """
)
install_private_lldb "$TEST_MAJOR"
install_private_lldb "$TEST_MAJOR"
"""
            result = subprocess.run(["bash", "-c", shell], env=dict(
                os.environ, TEST_ROOT=temp, TEST_MAJOR=major, TEST_PACKAGE_VERSION=version),
                                    text=True, capture_output=True, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((root / "downloads").read_text(encoding="utf-8"), "download\n")
            self.assertTrue((prefix / f"bin/lldb-{major}").is_symlink())
            self.assertEqual((prefix / f"lldb-{major}/.package-version").read_text(encoding="utf-8").strip(), version)
            self.assertFalse((prefix / f"lldb-{major}/usr/share/doc").exists())
            if major == "22":
                native = next((prefix / f"lldb-{major}").rglob("native/_lldb.cpython-314-test.so"))
                self.assertEqual(os.readlink(native), "../_lldb.cpython-314-test.so")


if __name__ == "__main__":
    unittest.main()
