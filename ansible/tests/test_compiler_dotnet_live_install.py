"""Check live installer boundaries without installing packages or SDKs."""

import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest


BUILD = Path(__file__).resolve().parents[2] / "images/ubuntu/scripts/build"
BASH = shutil.which("bash")
PWSH = shutil.which("pwsh")


def function_source(source, name):
    match = re.search(rf"^{re.escape(name)}\(\) \{{\n.*?^\}}", source, re.MULTILINE | re.DOTALL)
    if not match:
        raise AssertionError(f"Missing function {name}")
    return match.group()


class LiveInstallerBoundaries(unittest.TestCase):
    @unittest.skipUnless(BASH, "Bash is required")
    def test_package_wrappers_select_guard_only_for_live_hosts(self):
        cases = {
            "install-php.sh": ("install_php_packages", "php8.3", True),
            "install-dotnetcore-sdk.sh": ("install_dotnet_packages", "libicu74", True),
            "install-gcc-compilers.sh": ("install_compiler_packages", "g++-12", False),
            "install-gfortran.sh": ("install_compiler_packages", "gfortran", False),
            "install-clang.sh": ("install_compiler_packages", "clang-18", False),
        }
        for filename, (name, package, no_recommends) in cases.items():
            source = (BUILD / filename).read_text(encoding="utf-8")
            function = function_source(source, name)
            for live in (False, True):
                with self.subTest(filename=filename, live=live):
                    script = (
                        'install_live_apt_packages() { printf "live:%s\\n" "$@"; }\n'
                        'function apt-get { printf "image:%s\\n" "$@"; }\n'
                        f"live_host={str(live).lower()}\n{function}\n"
                        f'{name} "$1"\n'
                    )
                    result = subprocess.run([BASH, "-e", "-c", script, "test", package],
                                            text=True, capture_output=True, check=True)
                    if live:
                        expected = ["live:--", f"live:{package}"]
                        if no_recommends:
                            expected[:0] = ["live:-o", "live:APT::Install-Recommends=false"]
                    else:
                        expected = ["image:install", f"image:{package}"]
                        if no_recommends:
                            expected.insert(1, "image:--no-install-recommends")
                    self.assertEqual(result.stdout.splitlines(), expected)

    def test_sdk_metadata_requires_official_unique_sha512_asset(self):
        source = (BUILD / "install-dotnetcore-sdk.sh").read_text(encoding="utf-8")
        marker = '/usr/bin/python3 -I - "$stage" "$sdk" "$dotnet_arch" <<' + "'PYTHON'\n"
        code = source.split(marker, 1)[1].split("\nPYTHON", 1)[0]
        url = "https://builds.dotnet.microsoft.com/dotnet/Sdk/8.0.100/dotnet-sdk-8.0.100-linux-x64.tar.gz"
        asset = {"rid": "linux-x64", "url": url, "hash": "a" * 128}
        with tempfile.TemporaryDirectory() as directory:
            metadata = Path(directory) / "releases-8.0.json"

            def resolve(assets):
                data = {"releases": [{"sdk": {"version": "8.0.100", "files": assets}}]}
                metadata.write_text(json.dumps(data), encoding="utf-8")
                return subprocess.run([sys.executable, "-I", "-c", code, directory, "8.0.100", "x64"],
                                      text=True, capture_output=True, check=False)

            valid = resolve([asset])
            self.assertEqual(valid.returncode, 0, valid.stderr)
            self.assertEqual(valid.stdout.strip(), f"{url} {'a' * 128}")
            for invalid in (
                {**asset, "url": url.replace("builds.dotnet.microsoft.com", "example.com")},
                {**asset, "hash": "a" * 64},
                {**asset, "rid": "linux-arm64"},
                {**asset, "url": url + "?redirect=1"},
            ):
                with self.subTest(invalid=invalid):
                    self.assertNotEqual(resolve([invalid]).returncode, 0)
            self.assertNotEqual(resolve([asset, {**asset, "hash": "b" * 128}]).returncode, 0)

    def test_sdk_archive_rejects_unsafe_links_traversal_and_setid(self):
        source = (BUILD / "install-dotnetcore-sdk.sh").read_text(encoding="utf-8")
        marker = '/usr/bin/python3 -I - "$archive" "$stage/dotnet" <<' + "'PYTHON'\n"
        code = source.split(marker, 1)[1].split("\nPYTHON", 1)[0]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sdk.tar.gz"
            destination = Path(directory) / "dotnet"
            destination.mkdir()
            for name, kind, mode, expected in (
                ("./", tarfile.DIRTYPE, 0o755, True),
                ("./dotnet", tarfile.REGTYPE, 0o755, True),
                ("../dotnet", tarfile.REGTYPE, 0o755, False),
                ("/dotnet", tarfile.REGTYPE, 0o755, False),
                ("dotnet", tarfile.SYMTYPE, 0o777, False),
                ("dotnet", tarfile.LNKTYPE, 0o755, False),
                ("dotnet", tarfile.REGTYPE, 0o4755, False),
            ):
                with self.subTest(name=name, kind=kind, mode=mode):
                    with tarfile.open(path, "w:gz") as archive:
                        item = tarfile.TarInfo(name)
                        item.type, item.mode = kind, mode
                        if kind in (tarfile.SYMTYPE, tarfile.LNKTYPE):
                            item.linkname = "/outside"
                        elif kind == tarfile.REGTYPE:
                            item.size = 1
                        archive.addfile(item, io.BytesIO(b"x") if kind == tarfile.REGTYPE else None)
                    result = subprocess.run([sys.executable, "-I", "-c", code, str(path), str(destination)],
                                            text=True, capture_output=True, check=False)
                    self.assertEqual(result.returncode == 0, expected, result.stderr)

    def test_sdk_archive_allows_only_confined_links(self):
        source = (BUILD / "install-dotnetcore-sdk.sh").read_text(encoding="utf-8")
        marker = '/usr/bin/python3 -I - "$archive" "$stage/dotnet" <<' + "'PYTHON'\n"
        code = source.split(marker, 1)[1].split("\nPYTHON", 1)[0]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive = root / "sdk.tar.gz"
            destination = root / "dotnet"
            destination.mkdir()

            def validate(items):
                with tarfile.open(archive, "w:gz") as stream:
                    for name, kind, target in items:
                        item = tarfile.TarInfo(name)
                        item.type = kind
                        if kind == tarfile.SYMTYPE:
                            item.linkname = target
                        elif kind == tarfile.REGTYPE:
                            item.size = 1
                        stream.addfile(item, io.BytesIO(b"x") if item.size else None)
                return subprocess.run([sys.executable, "-I", "-c", code, str(archive), str(destination)],
                                      text=True, capture_output=True, check=False)

            base = [("./sdk/es/resource.dll", tarfile.REGTYPE, ""),
                    ("./sdk/Roslyn/es/resource.dll", tarfile.SYMTYPE, "../../es/resource.dll"),
                    ("./sdk/format", tarfile.SYMTYPE, "Roslyn")]
            result = validate(base)
            self.assertEqual(result.returncode, 0, result.stderr)
            for extra in (
                [("./sdk/escape", tarfile.SYMTYPE, "../../outside")],
                [("./sdk/escape", tarfile.SYMTYPE, "/etc/passwd")],
                [("./sdk/dangling", tarfile.SYMTYPE, "missing")],
                [("./sdk/a", tarfile.SYMTYPE, "b"), ("./sdk/b", tarfile.SYMTYPE, "a")],
                [("./sdk/escape", tarfile.SYMTYPE, "later/../outside"),
                 ("./sdk/later", tarfile.SYMTYPE, ".."), ("./sdk/outside", tarfile.REGTYPE, "")],
                [("./sdk/format/child", tarfile.REGTYPE, "")],
                [("./sdk/hard", tarfile.LNKTYPE, "sdk/es/resource.dll")],
            ):
                with self.subTest(extra=extra):
                    self.assertNotEqual(validate(base + extra).returncode, 0)
            (destination / "sdk/es").mkdir(parents=True)
            existing = destination / "sdk/es/resource.dll"
            existing.write_bytes(b"old")
            outside = root / "outside"
            outside.write_bytes(b"unchanged")
            (destination / "sdk/format").symlink_to(outside)
            result = validate(base)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(existing.exists())
            self.assertFalse((destination / "sdk/format").is_symlink())
            self.assertEqual(outside.read_bytes(), b"unchanged")
            shutil.rmtree(destination / "sdk")
            (destination / "sdk").symlink_to(root, target_is_directory=True)
            self.assertNotEqual(validate(base).returncode, 0)

    @unittest.skipUnless(PWSH and os.name == "posix" and Path("/bin/bash").exists(), "Linux PowerShell is required")
    def test_live_go_publishes_only_validated_tools(self):
        source = (BUILD / "Configure-Toolset.ps1").read_text(encoding="utf-8")
        function = re.search(r"function Publish-LiveGoTools \{.*?\n\}", source, re.DOTALL).group()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "build-toolcache.sh").write_text(
                'link_provisioning_tool() { printf "%s %s\\n" "$1" "$2" >> "$GO_LOG"; }\n',
                encoding="utf-8",
            )
            script = (
                'function Assert-ProtectedModuleTree { param($Path) '
                'if ($env:REJECT_TREE) { throw "rejected" } }\n'
                + function + '\nPublish-LiveGoTools -ToolPath $env:GO_PATH\n'
            )
            env = {**os.environ, "HELPER_SCRIPTS": directory, "GO_LOG": str(root / "calls"),
                   "GO_PATH": "/opt/hostedtoolcache/go/1.2.3/x64"}
            command = [PWSH, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script]
            result = subprocess.run(command, env=env, text=True, capture_output=True, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((root / "calls").read_text(encoding="utf-8").splitlines(), [
                "/opt/hostedtoolcache/go/1.2.3/x64/bin/go go",
                "/opt/hostedtoolcache/go/1.2.3/x64/bin/gofmt gofmt",
            ])
            (root / "calls").unlink()
            for extra in ({"GO_PATH": "/tmp/go"}, {"REJECT_TREE": "1"}):
                result = subprocess.run(command, env={**env, **extra}, text=True, capture_output=True, check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse((root / "calls").exists())


if __name__ == "__main__":
    unittest.main()
