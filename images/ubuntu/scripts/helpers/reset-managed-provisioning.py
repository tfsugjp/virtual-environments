#!/usr/bin/python3
"""Inspect or remove an explicitly selected provisioning tree.

Removal requires an explicit confirmation from the maintenance controller.
Child symlinks are removed as links and are never followed.
"""

import argparse
from contextlib import contextmanager
import ctypes
from datetime import datetime, timezone
import errno
import json
import os
import re
import signal
import stat
import sys
import uuid


ALLOWED_PATHS = frozenset((
    "/opt/hostedtoolcache",
    "/opt/actionarchivecache",
    "/imagegeneration",
    "/usr/local/.ghcup",
    "/usr/local/share/vcpkg",
    "/usr/local/lib/android",
))
STATE_DIR = "/var/lib/runner-provisioning-reset"
CONFIRMATION = "RESET-MANAGED-PROVISIONING"
ACL_NAMES = {"system.posix_acl_access", "system.posix_acl_default"}
MAX_DEPTH = 128

# Linux Landlock ABI 1. The supported 64-bit architectures use these syscall
# numbers. Restrict only removal operations, leaving directory reads available.
LANDLOCK_CREATE_RULESET = 444
LANDLOCK_ADD_RULE = 445
LANDLOCK_RESTRICT_SELF = 446
LANDLOCK_CREATE_RULESET_VERSION = 1
LANDLOCK_RULE_PATH_BENEATH = 1
LANDLOCK_ACCESS_FS_REMOVE_DIR = 1 << 4
LANDLOCK_ACCESS_FS_REMOVE_FILE = 1 << 5
PR_SET_NO_NEW_PRIVS = 38


class RulesetAttr(ctypes.Structure):
    _fields_ = [("handled_access_fs", ctypes.c_uint64)]


class PathBeneathAttr(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("allowed_access", ctypes.c_uint64), ("parent_fd", ctypes.c_int32)]


def confine_removals(tree_fd):
    """Allow removals only beneath the opened tree in the calling process.

    Directory descriptors alone are insufficient because an unprivileged user
    can move a descendant after it has been opened. Landlock checks the current
    hierarchy when unlink/rmdir is performed. Fail closed if it is unavailable.
    """
    if (not sys.platform.startswith("linux") or ctypes.sizeof(ctypes.c_void_p) != 8
            or os.uname().machine not in ("x86_64", "aarch64")):
        raise ValueError("Landlock removal requires 64-bit Linux x86_64 or aarch64")
    libc = ctypes.CDLL(None, use_errno=True)
    libc.syscall.restype = ctypes.c_long

    def syscall(number, *args):
        result = libc.syscall(ctypes.c_long(number), *args)
        if result < 0:
            error = ctypes.get_errno()
            raise OSError(error, f"Landlock syscall {number}: {os.strerror(error)}")
        return result

    abi = syscall(LANDLOCK_CREATE_RULESET, ctypes.c_void_p(), ctypes.c_size_t(0),
                  ctypes.c_uint(LANDLOCK_CREATE_RULESET_VERSION))
    if abi < 1:
        raise ValueError("Landlock ABI 1 or newer is required")
    access = LANDLOCK_ACCESS_FS_REMOVE_DIR | LANDLOCK_ACCESS_FS_REMOVE_FILE
    ruleset = RulesetAttr(access)
    ruleset_fd = syscall(LANDLOCK_CREATE_RULESET, ctypes.byref(ruleset),
                         ctypes.c_size_t(ctypes.sizeof(ruleset)), ctypes.c_uint(0))
    try:
        rule = PathBeneathAttr(access, tree_fd)
        syscall(LANDLOCK_ADD_RULE, ctypes.c_int(ruleset_fd),
                ctypes.c_int(LANDLOCK_RULE_PATH_BENEATH), ctypes.byref(rule), ctypes.c_uint(0))
        if libc.prctl(ctypes.c_int(PR_SET_NO_NEW_PRIVS), ctypes.c_ulong(1),
                      ctypes.c_ulong(0), ctypes.c_ulong(0), ctypes.c_ulong(0)) != 0:
            error = ctypes.get_errno()
            raise OSError(error, f"Cannot set no_new_privs: {os.strerror(error)}")
        syscall(LANDLOCK_RESTRICT_SELF, ctypes.c_int(ruleset_fd), ctypes.c_uint(0))
    finally:
        os.close(ruleset_fd)


def close_child_fds(tree_fd):
    """Close inherited descriptors, including writable standard streams."""
    for name in os.listdir("/proc/self/fd"):
        fd = int(name)
        if fd == tree_fd:
            continue
        try:
            os.close(fd)
        except OSError as error:
            # The directory descriptor used by listdir has already closed.
            if error.errno != errno.EBADF:
                raise


def remove_in_child(tree_fd, expected_mount):
    """Remove contents in a confined child, leaving the root for the parent."""
    pid = os.fork()
    if pid == 0:
        exit_code = 72
        try:
            close_child_fds(tree_fd)
            confine_removals(tree_fd)
            exit_code = 73
            remove_contents(tree_fd, expected_mount)
            exit_code = 0
        finally:
            # Always terminate the child without unwinding into the parent code.
            os._exit(exit_code)
    try:
        _, status = os.waitpid(pid, 0)
    except BaseException:
        # Do not leave a destructive child running after an interrupted parent.
        try:
            waited, _ = os.waitpid(pid, os.WNOHANG)
        except ChildProcessError:
            waited = pid
        if not waited:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                # The child has already exited and can be reaped below.
                pass
            os.waitpid(pid, 0)
        raise
    exit_code = os.waitstatus_to_exitcode(status)
    if exit_code == 72:
        raise ValueError("Landlock confinement or descriptor isolation failed; no removal attempted")
    if exit_code != 0:
        raise ValueError(f"Confined removal failed with status {exit_code}")


def validate_path(path):
    """Accept only exact paths, without normalization of caller input."""
    if path not in ALLOWED_PATHS:
        raise ValueError(f"Path is not allowlisted: {path}")
    return path


def mount_points():
    """Read mountinfo to include bind mounts on the same device."""
    result = set()
    with open("/proc/self/mountinfo", encoding="utf-8") as mounts:
        for line in mounts:
            fields = line.split()
            if len(fields) < 6:
                raise ValueError("Invalid mountinfo entry")
            result.add(re.sub(r"\\([0-7]{3})", lambda match: chr(int(match[1], 8)), fields[4]))
    return result


def reject_tree_mounts(path):
    for mount in mount_points():
        if mount == path or mount.startswith(path + "/"):
            raise ValueError(f"Mount in managed tree: {mount}")


def mount_id(fd):
    # Device IDs alone cannot distinguish a bind mount from its source.
    with open(f"/proc/self/fdinfo/{fd}", encoding="utf-8") as info:
        for line in info:
            if line.startswith("mnt_id:"):
                return int(line.split(":", 1)[1].strip())
    raise ValueError("Cannot determine directory mount identity")


def identity(info):
    return info.st_dev, info.st_ino


def check_ancestor(fd, path):
    info = os.fstat(fd)
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_gid != 0
            or info.st_mode & 0o022 or ACL_NAMES.intersection(os.listxattr(fd))):
        raise ValueError(f"Unprotected ancestor: {path}")


@contextmanager
def open_parent(path):
    """Open protected ancestors without following any symbolic links."""
    parent, name = os.path.split(path)
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    fd = os.open("/", flags)
    try:
        check_ancestor(fd, "/")
        current = ""
        for component in parent.split("/")[1:]:
            if not component:
                continue
            current += "/" + component
            try:
                child = os.open(component, flags, dir_fd=fd)
            except FileNotFoundError:
                yield None, name
                return
            os.close(fd)
            fd = child
            check_ancestor(fd, current)
        yield fd, name
    finally:
        os.close(fd)


def open_child(parent, name, expected, expected_mount):
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    child = os.open(name, flags, dir_fd=parent)
    try:
        actual = os.fstat(child)
        if identity(actual) != identity(expected) or actual.st_dev != expected.st_dev:
            raise ValueError(f"Directory changed during inspection: {name}")
        if mount_id(child) != expected_mount:
            raise ValueError(f"Directory crosses a mount boundary: {name}")
        return child
    except BaseException:
        os.close(child)
        raise


def scan_tree(fd, expected_mount, depth=0):
    """Inspect entries without following links and reject special files."""
    if depth > MAX_DEPTH:
        raise ValueError("Managed tree exceeds the maximum directory depth")
    counts = {"directories": 1, "files": 0, "links": 0, "bytes": 0}
    with os.scandir(fd) as entries:
        for entry in entries:
            info = os.stat(entry.name, dir_fd=fd, follow_symlinks=False)
            if stat.S_ISDIR(info.st_mode):
                child = open_child(fd, entry.name, info, expected_mount)
                try:
                    nested = scan_tree(child, expected_mount, depth + 1)
                finally:
                    os.close(child)
                for key in counts:
                    counts[key] += nested[key]
            elif stat.S_ISREG(info.st_mode):
                if info.st_dev != os.fstat(fd).st_dev:
                    raise ValueError(f"File crosses a filesystem boundary: {entry.name}")
                counts["files"] += 1
                counts["bytes"] += info.st_size
            elif stat.S_ISLNK(info.st_mode):
                counts["links"] += 1
            else:
                raise ValueError(f"Unsupported file in managed tree: {entry.name}")
    return counts


def remove_contents(fd, expected_mount, depth=0):
    """Remove through directory descriptors, checking every mount again."""
    if depth > MAX_DEPTH:
        raise ValueError("Managed tree exceeds the maximum directory depth")
    # Snapshot names before modifying the directory iterator.
    for name in os.listdir(fd):
        info = os.stat(name, dir_fd=fd, follow_symlinks=False)
        if stat.S_ISDIR(info.st_mode):
            child = open_child(fd, name, info, expected_mount)
            try:
                remove_contents(child, expected_mount, depth + 1)
            finally:
                os.close(child)
            current = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if identity(current) != identity(info) or not stat.S_ISDIR(current.st_mode):
                raise ValueError(f"Directory changed during removal: {name}")
            os.rmdir(name, dir_fd=fd)
        elif stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode):
            os.unlink(name, dir_fd=fd)
        else:
            raise ValueError(f"Unsupported file in managed tree: {name}")


def metadata(info):
    return {"device": info.st_dev, "inode": info.st_ino, "uid": info.st_uid,
            "gid": info.st_gid, "mode": f"{stat.S_IMODE(info.st_mode):04o}"}


@contextmanager
def open_tree(path):
    """Yield the parent and tree descriptors, or None for an absent tree."""
    validate_path(path)
    reject_tree_mounts(path)
    with open_parent(path) as (parent, name):
        if parent is None:
            yield None, name, None, None
            return
        try:
            info = os.stat(name, dir_fd=parent, follow_symlinks=False)
        except FileNotFoundError:
            yield parent, name, None, None
            return
        if not stat.S_ISDIR(info.st_mode):
            raise ValueError(f"Managed path is not a directory or is a symlink: {path}")
        child = open_child(parent, name, info, mount_id(parent))
        try:
            yield parent, name, child, info
        finally:
            os.close(child)


def inspect(path):
    with open_tree(path) as (_, _, fd, info):
        if fd is None:
            return {"action": "inspect", "path": path, "exists": False}
        return {"action": "inspect", "path": path, "exists": True,
                "metadata": metadata(info), "counts": scan_tree(fd, mount_id(fd))}


@contextmanager
def open_state():
    """Create a root-private journal directory without following links."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    with open_parent(STATE_DIR) as (parent, name):
        if parent is None:
            raise ValueError("Journal parent is missing")
        try:
            os.mkdir(name, 0o700, dir_fd=parent)
            os.fsync(parent)
        except FileExistsError:
            # A concurrent creator may have created it. Validate it after opening.
            pass
        fd = os.open(name, flags, dir_fd=parent)
        try:
            check_ancestor(fd, STATE_DIR)
            if stat.S_IMODE(os.fstat(fd).st_mode) != 0o700:
                raise ValueError("Journal directory must have mode 0700")
            yield fd
        finally:
            os.close(fd)


def write_record(state, name, document):
    temporary = "." + uuid.uuid4().hex + ".tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
    fd = os.open(temporary, flags, 0o600, dir_fd=state)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(document, stream, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, name, src_dir_fd=state, dst_dir_fd=state)
        os.fsync(state)
    finally:
        try:
            os.unlink(temporary, dir_fd=state)
        except FileNotFoundError:
            # The temporary record may already have been renamed.
            pass


def remove(path):
    if os.geteuid() != 0:
        raise ValueError("Removal requires root")
    with open_tree(path) as (parent, name, fd, info):
        if fd is None:
            return {"action": "remove", "path": path, "removed": False, "record": None}
        expected_mount = mount_id(fd)
        counts = scan_tree(fd, expected_mount)
        document = {"version": 1, "path": path, "metadata": metadata(info), "counts": counts,
                    "started_at": datetime.now(timezone.utc).isoformat(), "status": "removing"}
        record = uuid.uuid4().hex + ".json"
        with open_state() as state:
            # Record the original metadata before any unlink operation.
            write_record(state, record, document)
            try:
                current = os.stat(name, dir_fd=parent, follow_symlinks=False)
                if identity(current) != identity(info) or not stat.S_ISDIR(current.st_mode):
                    raise ValueError(f"Managed directory changed: {path}")
                # A moved descendant must not let the root process remove
                # entries outside this tree. Only the confined child unlinks.
                remove_in_child(fd, expected_mount)
                current = os.stat(name, dir_fd=parent, follow_symlinks=False)
                if identity(current) != identity(info) or not stat.S_ISDIR(current.st_mode):
                    raise ValueError(f"Managed directory changed: {path}")
                os.rmdir(name, dir_fd=parent)
                os.fsync(parent)
            except (OSError, ValueError) as error:
                document["status"] = "failed"
                document["error"] = str(error)
                write_record(state, record, document)
                raise ValueError(f"Removal failed; recovery record: {STATE_DIR}/{record}: {error}") from error
            document["status"] = "removed"
            write_record(state, record, document)
        return {"action": "remove", "path": path, "removed": True,
                "record": f"{STATE_DIR}/{record}"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--path", required=True, help="Exact managed directory path")
    parser.add_argument("--remove", action="store_true", help="Remove the selected managed tree")
    parser.add_argument("--confirm", help="Required confirmation for removal")
    args = parser.parse_args(argv)
    try:
        if not sys.platform.startswith("linux"):
            raise ValueError("This helper requires Linux")
        validate_path(args.path)
        if args.remove and args.confirm != CONFIRMATION:
            raise ValueError(f"Removal requires --confirm {CONFIRMATION}")
        if not args.remove and args.confirm is not None:
            raise ValueError("--confirm requires --remove")
        result = remove(args.path) if args.remove else inspect(args.path)
        print(json.dumps(result, sort_keys=True))
        return 0
    except (OSError, ValueError) as error:
        print(f"Managed provisioning reset failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
