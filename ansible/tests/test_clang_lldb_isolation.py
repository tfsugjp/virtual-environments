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

    def test_private_lldb_uses_the_installed_library_name(self):
        for major, library, status in (("16", "t64", "install ok installed"),
                                       ("17", "t64", "install ok installed"),
                                       ("18", "old", "hold ok installed")):
            with self.subTest(major=major, library=library):
                self.exercise_private_lldb(major, library, status)

    def test_private_lldb_rejects_ambiguous_missing_or_failed_library_queries(self):
        for library in ("both", "none", "error", "fatal", "partial", "invalid-version"):
            with self.subTest(library=library):
                self.exercise_private_lldb("16", library)

    def test_private_lldb_rejects_unexpected_dual_layouts(self):
        for layout in ("extra-module", "dist-link", "site-link", "library-link", "dist-init"):
            with self.subTest(layout=layout):
                self.exercise_private_lldb("16", "t64", layout=layout)

    def test_private_lldb_rejects_internal_module_symlink(self):
        self.exercise_private_lldb("20", layout="extra-link")

    def test_private_lldb_rejects_invalid_python_verification(self):
        for validation in ("failure", "wrong-major", "wrong-path", "embedded", "duplicate", "malformed"):
            with self.subTest(validation=validation):
                self.exercise_private_lldb("20", validation=validation)

    def exercise_private_lldb(self, major, library="old", status="install ok installed",
                              layout="normal", validation="success"):
        source = (BUILD / "install-clang.sh").read_text(encoding="utf-8")
        body = source.split("install_private_lldb() (\n", 1)[1].split("\n)\n", 1)[0]
        version = f"1:{major}.1.8-2ubuntu8"
        library_name = f"liblldb-{major}" + ("t64" if library == "t64" else "")
        dual_layout = major in ("16", "17", "18")
        architecture = subprocess.check_output(["dpkg", "--print-architecture"], text=True).strip()
        multiarch = {"amd64": "x86_64-linux-gnu", "arm64": "aarch64-linux-gnu"}.get(architecture)
        if dual_layout and not multiarch:
            self.skipTest("requires amd64 or arm64")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            packages = root / "packages"
            packages.mkdir()
            prefix = root / "prefix"
            (prefix / "bin").mkdir(parents=True)
            for name in (f"lldb-{major}", f"python3-lldb-{major}", library_name):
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
                    binary.write_text(
                        "#!/bin/sh\n"
                        f'if [ "$1" = --version ]; then echo "lldb version {major}.0.1"; exit 0; fi\n'
                        '[ "$1" = --no-lldbinit ] && [ "$2" = --batch ] && [ "$3" = -o ] &&\n'
                        '  [ "$HOME" = /nonexistent ] && [ "$XDG_CACHE_HOME" = /nonexistent ] &&\n'
                        '  [ "$PYTHONNOUSERSITE" = 1 ] &&\n'
                        '  [ "$PYTHONDONTWRITEBYTECODE" = 1 ] && [ -z "$TEST_POISON" ] || exit 1\n'
                        'case "$4" in "script "*) ;; *) exit 1 ;; esac\n'
                        f'if [ "{validation}" = wrong-path ]; then export LLDB_EXPECTED_PYTHON=/wrong/path; fi\n'
                        'output=$(python3 -B -c "${4#script }") || exit $?\n'
                        f'case "{validation}" in\n'
                        '  failure) echo "$output"; exit 1 ;;\n'
                        '  wrong-major) echo "lldb version 999.1.0" ;;\n'
                        '  embedded) echo "prefix $output" ;;\n'
                        '  duplicate) echo "$output"; echo "$output" ;;\n'
                        '  malformed) echo "lldb version invalid" ;;\n'
                        '  *) echo "(lldb) script import lldb"; echo "$output" ;;\n'
                        "esac\n", encoding="utf-8",
                    )
                    binary.chmod(0o755)
                    doc = package / f"usr/share/doc/lldb-{major}"
                    doc.mkdir(parents=True)
                    (doc / "changelog.Debian.gz").symlink_to(f"../libllvm{major}/changelog.Debian.gz")
                if name == f"python3-lldb-{major}":
                    base = package / f"usr/lib/llvm-{major}/lib"
                    python_version = "3.12" if dual_layout else "3.14"
                    module = base / f"python{python_version}/site-packages/lldb"
                    module.mkdir(parents=True)
                    if layout == "extra-link":
                        alias = base / "python3.13/site-packages/lldb"
                        alias.parent.mkdir(parents=True)
                        alias.symlink_to("../../python3.14/site-packages/lldb", target_is_directory=True)
                    if dual_layout:
                        dist = base / "python3/dist-packages/lldb"
                        dist.mkdir(parents=True)
                        (dist / "_lldb.so").symlink_to(
                            "wrong" if layout == "dist-link" else
                            f"../../../../../{multiarch}/liblldb-{major}.so.1")
                        (module / f"_lldb.cpython-312-{multiarch}.so").symlink_to(
                            "wrong" if layout == "site-link" else "../../../liblldb.so")
                        if layout == "extra-module":
                            (base / "python3.13/site-packages/lldb").mkdir(parents=True)
                        if layout == "dist-init":
                            (dist / "__init__.py").write_text("", encoding="utf-8")
                    if major == "22":
                        (module / "native").mkdir()
                        (module / "_lldb.cpython-314-test.so").write_bytes(b"fixture")
                        (module / "native/_lldb.cpython-314-test.so").symlink_to("../../../../liblldb.so")
                    (module / "__init__.py").write_text(
                        "from pathlib import Path\n"
                        + (f"assert (Path(__file__).parent / '_lldb.cpython-312-{multiarch}.so').is_file()\n"
                           if dual_layout else "") +
                        "native = Path(__file__).parent / 'native'\n"
                        "assert not native.exists() or (native / '_lldb.cpython-314-test.so').is_file()\n"
                        "class SBDebugger:\n"
                        "    @staticmethod\n"
                        "    def GetVersionString():\n"
                        f"        return 'lldb version {major}.0.1'\n", encoding="utf-8",
                    )
                if name == library_name and dual_layout:
                    lib = package / f"usr/lib/{multiarch}/liblldb-{major}.so.1"
                    lib.parent.mkdir(parents=True)
                    lib.write_bytes(b"fixture")
                    link = package / f"usr/lib/llvm-{major}/lib/liblldb.so.1"
                    link.parent.mkdir(parents=True)
                    link.symlink_to("wrong" if layout == "library-link" else
                                    f"../../{multiarch}/liblldb-{major}.so.1")
                subprocess.run(["dpkg-deb", "--build", str(package), str(packages / f"{name}.deb")],
                               check=True, capture_output=True)
            shell = """
set -e
PROVISIONING_PREFIX="$TEST_ROOT/prefix"
HELPER_SCRIPTS="$TEST_ROOT/helpers"
dpkg-query() {
    local name=${!#} kind
    if [[ $name == "lldb-$TEST_MAJOR" ]]; then return 1; fi
    case "$name" in
        "liblldb-$TEST_MAJOR") kind=old ;;
        "liblldb-${TEST_MAJOR}t64") kind=t64 ;;
        *) echo "unexpected query: $name" >&2; return 2 ;;
    esac
    if [[ $TEST_LIBRARY == error && $kind == t64 ]]; then
        echo "dpkg database unavailable" >&2
        return 1
    fi
    if [[ $TEST_LIBRARY == fatal && $kind == t64 ]]; then
        echo "dpkg database unavailable" >&2
        return 2
    fi
    if [[ $TEST_LIBRARY == both || $TEST_LIBRARY == "$kind" ||
          ( $kind == old && ( $TEST_LIBRARY == partial || $TEST_LIBRARY == invalid-version ) ) ]]; then
        if [[ $TEST_LIBRARY == partial ]]; then
            printf 'install ok unpacked\\t%s\\n' "$TEST_PACKAGE_VERSION"
        elif [[ $TEST_LIBRARY == invalid-version ]]; then
            printf 'install ok installed\\tinvalid\\n'
        else
            printf '%s\\t%s\\n' "$TEST_STATUS" "$TEST_PACKAGE_VERSION"
        fi
        return 0
    fi
    if [[ $TEST_LIBRARY == t64 && $kind == old ]]; then
        printf 'unknown ok not-installed\\t\\n'
        return 0
    fi
    echo "dpkg-query: no packages found matching $name" >&2
    return 1
}
apt-get() {
    printf '%s\\n' "$@" > "$TEST_ROOT/apt-args"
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
                os.environ, TEST_ROOT=temp, TEST_MAJOR=major, TEST_PACKAGE_VERSION=version,
                TEST_LIBRARY=library, TEST_STATUS=status, TEST_POISON="must-not-reach-lldb"),
                                    text=True, capture_output=True, check=False)
            if layout != "normal":
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse((prefix / f"lldb-{major}").exists())
                return
            if validation != "success":
                self.assertNotEqual(result.returncode, 0)
                self.assertTrue((root / "downloads").exists())
                self.assertIn("LLDB Python", result.stderr)
                if validation == "wrong-path":
                    self.assertIn("LLDB Python verification failed", result.stderr)
                    self.assertIn("AssertionError", result.stderr)
                return
            if library not in ("old", "t64"):
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse((root / "downloads").exists())
                return
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((root / "downloads").read_text(encoding="utf-8"), "download\n")
            apt_args = (root / "apt-args").read_text(encoding="utf-8").splitlines()
            self.assertIn(f"{library_name}={version}", apt_args)
            other_name = f"liblldb-{major}" + ("" if library == "t64" else "t64")
            self.assertNotIn(f"{other_name}={version}", apt_args)
            self.assertTrue((prefix / f"bin/lldb-{major}").is_symlink())
            self.assertEqual((prefix / f"lldb-{major}/.package-version").read_text(encoding="utf-8").strip(), version)
            self.assertFalse((prefix / f"lldb-{major}/usr/share/doc").exists())
            if dual_layout:
                native = next((prefix / f"lldb-{major}").rglob(f"_lldb.cpython-312-{multiarch}.so"))
                self.assertEqual(os.readlink(native), "../../../liblldb.so.1")
                self.assertTrue(native.is_file())
            if major == "22":
                native = next((prefix / f"lldb-{major}").rglob("native/_lldb.cpython-314-test.so"))
                self.assertEqual(os.readlink(native), "../_lldb.cpython-314-test.so")


if __name__ == "__main__":
    unittest.main()
