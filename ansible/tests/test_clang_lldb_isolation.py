"""Exercise private LLDB installation with local package fixtures."""

import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest


BUILD = Path(__file__).resolve().parents[2] / "images/ubuntu/scripts/build"


def has_protected_root():
    if not sys.platform.startswith("linux") or os.geteuid() != 0:
        return False
    try:
        for path in (Path("/"), Path("/root")):
            info = path.lstat()
            if (not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022
                    or "system.posix_acl_default" in os.listxattr(path)):
                return False
    except OSError:
        return False
    return True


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
        for layout in ("extra-module", "dist-link", "site-link", "library-link", "dist-init",
                       "extra-dist", "llvm-link", "dist-regular", "argdumper-link", "global-link"):
            with self.subTest(layout=layout):
                self.exercise_private_lldb("16", "t64", layout=layout)

    def test_private_lldb_rejects_internal_module_symlink(self):
        self.exercise_private_lldb("20", layout="extra-link")

    def test_private_lldb_rejects_changed_installed_links(self):
        for layout in ("installed-native", "installed-argdumper", "installed-global"):
            with self.subTest(layout=layout):
                self.exercise_private_lldb("16", "t64", layout=layout)

    @unittest.skipUnless(has_protected_root(), "requires Linux root and a protected /root")
    def test_private_lldb_with_real_staged_tree_checker(self):
        self.exercise_private_lldb("16", "t64", real_checker=True)

    def test_private_lldb_rejects_invalid_python_verification(self):
        for validation in ("failure", "wrong-major", "wrong-path", "embedded", "duplicate", "malformed"):
            with self.subTest(validation=validation):
                self.exercise_private_lldb("20", validation=validation)

    def exercise_private_lldb(self, major, library="old", status="install ok installed",
                              layout="normal", validation="success", real_checker=False):
        source = (BUILD / "install-clang.sh").read_text(encoding="utf-8")
        body = source.split("install_private_lldb() (\n", 1)[1].split("\n)\n", 1)[0]
        release = {"16": "16.0.6", "17": "17.0.6", "18": "18.1.3"}.get(major, f"{major}.1.8")
        version = f"1:{release}-2ubuntu8"
        library_name = f"liblldb-{major}" + ("t64" if library == "t64" else "")
        dual_layout = major in ("16", "17", "18")
        architecture = subprocess.check_output(["dpkg", "--print-architecture"], text=True).strip()
        multiarch = {"amd64": "x86_64-linux-gnu", "arm64": "aarch64-linux-gnu"}.get(architecture)
        if dual_layout and not multiarch:
            self.skipTest("requires amd64 or arm64")
        with tempfile.TemporaryDirectory(dir="/root" if real_checker else None) as temp:
            root = Path(temp)
            packages = root / "packages"
            packages.mkdir()
            prefix = root / "prefix"
            (prefix / "bin").mkdir(parents=True)
            if real_checker:
                prefix.chmod(0o755)
                (prefix / "bin").chmod(0o755)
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
                    if dual_layout:
                        argdumper = binary.parent / "lldb-argdumper"
                        argdumper.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
                        argdumper.chmod(0o755)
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
                        llvm_target = f"../../../../../{multiarch}/libLLVM-{release}.so.1"
                        (dist / f"libLLVM-{major}.so.1").symlink_to(
                            "wrong" if layout == "llvm-link" else llvm_target)
                        (dist / f"libLLVM-{release}.so.1").symlink_to(llvm_target)
                        if layout == "extra-dist":
                            (dist / ".unexpected").write_text("keep", encoding="utf-8")
                        if layout == "dist-regular":
                            (dist / "_lldb.so").unlink()
                            (dist / "_lldb.so").write_text("keep", encoding="utf-8")
                        (module / f"_lldb.cpython-312-{multiarch}.so").symlink_to(
                            "wrong" if layout == "site-link" else "../../../liblldb.so")
                        (module / "lldb-argdumper").symlink_to(
                            "wrong" if layout == "argdumper-link" else "../../../../bin/lldb-argdumper")
                        global_link = package / "usr/lib/python3/dist-packages/lldb"
                        global_link.parent.mkdir(parents=True)
                        global_link.symlink_to(
                            "wrong" if layout == "global-link" else
                            f"../../llvm-{major}/lib/python3/dist-packages/lldb")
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
                if real_checker:
                    # The real checker requires protected modes regardless of the caller's umask.
                    for directory, dirs, files in os.walk(package, followlinks=False):
                        for path in (Path(directory), *(Path(directory) / n for n in dirs + files)):
                            if not path.is_symlink():
                                mode = 0o755 if path.is_dir() or path.stat().st_mode & 0o111 else 0o644
                                path.chmod(mode)
                subprocess.run(["dpkg-deb", "--build", str(package), str(packages / f"{name}.deb")],
                               check=True, capture_output=True)
            shell = """
set -e
umask 022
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
validate_build_toolcache_stage() {
    if [[ $TEST_REAL_CHECKER == 1 && ( -e $2 || -L $2 ) ]]; then
        /usr/bin/python3 -I "$TEST_CHECKER" "$2" || return 1
    fi
}
publish_provisioning_tree() {
    if [[ $TEST_REAL_CHECKER == 1 ]]; then
        /usr/bin/python3 -I "$TEST_CHECKER" --staged-tree "$2" "/opt/runner-provisioning/$3" || return 1
    fi
    mv "$2" "$PROVISIONING_PREFIX/$3"
}
link_provisioning_tool() { ln -sfn "$1" "$PROVISIONING_PREFIX/bin/$2"; }
install_private_lldb() (
""" + body + """
)
install_private_lldb "$TEST_MAJOR"
site="$PROVISIONING_PREFIX/lldb-$TEST_MAJOR/usr/lib/llvm-$TEST_MAJOR/lib/python3.12/site-packages/lldb"
global="$PROVISIONING_PREFIX/lldb-$TEST_MAJOR/usr/lib/python3/dist-packages/lldb"
case "$TEST_LAYOUT" in
    installed-native) ln -sfn wrong "$site"/_lldb.cpython-*.so ;;
    installed-argdumper) ln -sfn wrong "$site/lldb-argdumper" ;;
    installed-global) ln -sfn wrong "$global" ;;
esac
install_private_lldb "$TEST_MAJOR"
"""
            result = subprocess.run(["bash", "-c", shell], env=dict(
                os.environ, TEST_ROOT=temp, TEST_MAJOR=major, TEST_PACKAGE_VERSION=version,
                TEST_LIBRARY=library, TEST_STATUS=status, TEST_LAYOUT=layout, TEST_POISON="must-not-reach-lldb",
                TEST_REAL_CHECKER=str(int(real_checker)),
                TEST_CHECKER=str(BUILD.parent / "helpers/check-build-toolcache.py")),
                                    text=True, capture_output=True, check=False)
            if layout.startswith("installed-"):
                self.assertNotEqual(result.returncode, 0)
                self.assertTrue((prefix / f"lldb-{major}").exists())
                self.assertEqual((root / "downloads").read_text(encoding="utf-8"), "download\n")
                return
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
