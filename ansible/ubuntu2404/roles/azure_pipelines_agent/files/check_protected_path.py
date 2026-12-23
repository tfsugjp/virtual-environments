#!/usr/bin/python3
"""Reject symlinks and writable or non-root-owned directory ancestors."""

import os
import stat
import sys


def check_protected_path(path):
    if not path.startswith("/") or path != os.path.normpath(path):
        raise ValueError("path must be absolute and normalized")

    current = "/"
    for part in [""] + path.split("/")[1:]:
        if part:
            current = os.path.join(current, part)
        try:
            info = os.lstat(current)
        except FileNotFoundError:
            return
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise ValueError(f"unsafe protected directory: {current}")


def check_root_group():
    import grp
    import pwd

    group = grp.getgrgid(0)
    if any(pwd.getpwnam(name).pw_uid != 0 for name in group.gr_mem):
        raise ValueError("root group contains non-root members")
    if any(user.pw_gid == 0 and user.pw_uid != 0 for user in pwd.getpwall()):
        raise ValueError("root group is a primary group for a non-root user")


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["--root-group"]:
            check_root_group()
        elif len(sys.argv) == 2:
            check_protected_path(sys.argv[1])
        else:
            raise ValueError("expected one directory path or --root-group")
    except (OSError, ValueError, KeyError) as error:
        sys.exit(str(error))
