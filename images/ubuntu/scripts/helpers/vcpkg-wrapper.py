#!/usr/bin/python3 -I
# Installed by the vcpkg build script.
"""Use the protected snapshot for root and the writable copy for other users."""

import os
from pathlib import Path
import stat
import sys


SNAPSHOT = Path("/usr/local/share/vcpkg")
RUNTIME = Path("/opt/runner-vcpkg-current")
SYSTEM_PATH = "/usr/sbin:/usr/bin:/sbin:/bin"


def validate_root_snapshot():
    """Check the executable and every ancestor before a privileged version query."""
    binary = SNAPSHOT / "vcpkg"
    for directory in reversed(binary.parents):
        info = os.lstat(directory)
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise ValueError(f"Unprotected vcpkg directory: {directory}")
    info = os.lstat(binary)
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
            or info.st_mode & (0o022 | stat.S_ISUID | stat.S_ISGID) or not info.st_mode & 0o111):
        raise ValueError(f"Unprotected vcpkg executable: {binary}")


def main(args):
    if os.geteuid() == 0:
        # Arbitrary install arguments can load user-provided ports or manifests.
        if args not in (["version"], ["--version"]):
            raise ValueError("Root may only query the protected vcpkg version")
        validate_root_snapshot()
        os.chdir("/")
        root = SNAPSHOT
        env = {"PATH": SYSTEM_PATH, "HOME": "/root", "VCPKG_DISABLE_METRICS": "1"}
    else:
        root = RUNTIME
        env = os.environ.copy()
        env["PATH"] = str(root) + os.pathsep + env.get("PATH", SYSTEM_PATH)

    env["VCPKG_ROOT"] = str(root)
    env["VCPKG_INSTALLATION_ROOT"] = str(root)
    binary = str(root / "vcpkg")
    os.execve(binary, [binary, *args], env)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (OSError, ValueError) as error:
        sys.exit(f"vcpkg wrapper: {error}")
