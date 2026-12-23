#!/usr/bin/python3
"""Repair only the modes of explicitly allowed root-managed directories.

This does not inspect or repair directory contents. Run the existing tree
validation after repair before trusting or executing anything in those trees.
"""

import argparse
from contextlib import contextmanager
import json
import os
import re
import stat
import sys
import uuid

if sys.platform.startswith("linux"):
    import fcntl


ALLOWED_PATHS = frozenset((
    "/opt", "/usr/share", "/usr/local/bin",
))
STATE_DIR = "/var/lib/protected-directory-repair"
TARGET_MODE = 0o755
ACL_NAMES = {"system.posix_acl_access", "system.posix_acl_default"}
RECORD_VERSION = 1


def read_mount_points():
    """Include bind mounts, which need not have a different device ID."""
    with open("/proc/self/mountinfo", encoding="utf-8") as mounts:
        result = set()
        for line in mounts:
            fields = line.split()
            if len(fields) < 5:
                raise ValueError("Invalid mountinfo entry")
            result.add(re.sub(r"\\([0-7]{3})", lambda match: chr(int(match[1], 8)), fields[4]))
    return result


def check_mounts(path):
    for mount in read_mount_points():
        if mount != "/" and (path == mount or path.startswith(mount + "/")):
            raise ValueError(f"Mount on protected path: {mount}")


def inspect_directory(fd, path, allow_writable=False):
    info = os.fstat(fd)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0:
        raise ValueError(f"Directory is not root owned: {path}")
    if not allow_writable and info.st_mode & 0o022:
        raise ValueError(f"Writable ancestor: {path}")
    if ACL_NAMES.intersection(os.listxattr(fd)):
        raise ValueError(f"ACL on protected directory: {path}")
    return info


def same_identity(info, entry):
    return (info.st_dev == entry["device"] and info.st_ino == entry["inode"]
            and info.st_uid == entry["uid"] and info.st_gid == entry["gid"])


@contextmanager
def open_directory(path, allow_final_writable=False, permitted_ancestors=None):
    """Open every component without following links, using directory FDs.

    Permitted ancestors are used only for dry-run inspection or rollback
    inspection. An unsafe ancestor never permits a rollback write below it.
    """
    if not path.startswith("/") or os.path.normpath(path) != path or path.startswith("//"):
        raise ValueError(f"Expected a normalized absolute path: {path}")
    check_mounts(path)
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    fd = os.open("/", flags)
    unsafe_ancestor = False
    try:
        inspect_directory(fd, "/")
        current = ""
        parts = path.split("/")[1:] if path != "/" else []
        for index, component in enumerate(parts):
            current += "/" + component
            child = os.open(component, flags, dir_fd=fd)
            os.close(fd)
            fd = child
            final = index == len(parts) - 1
            permitted = permitted_ancestors is not None and current in permitted_ancestors
            info = inspect_directory(fd, current, allow_writable=(final and allow_final_writable) or permitted)
            if not final and info.st_mode & 0o022:
                if not permitted:
                    raise ValueError(f"Writable ancestor: {current}")
                entry = permitted_ancestors[current]
                if entry is not None and (not same_identity(info, entry)
                                          or stat.S_IMODE(info.st_mode) != entry["mode"]):
                    raise ValueError(f"Changed rollback ancestor: {current}")
                unsafe_ancestor = True
        yield fd, unsafe_ancestor
    finally:
        os.close(fd)


def validate_paths(paths):
    if not paths or len(paths) != len(set(paths)):
        raise ValueError("Specify at least one unique --path")
    for path in paths:
        if path not in ALLOWED_PATHS:
            raise ValueError(f"Path is not allowlisted: {path}")
    return sorted(paths, key=lambda path: (path.count("/"), path))


def entry_for(path, info):
    if info.st_uid != 0 or info.st_gid != 0:
        raise ValueError(f"Directory must be owned by root:root: {path}")
    mode = stat.S_IMODE(info.st_mode)
    # Never broaden a private directory or remove special bits implicitly.
    if mode not in (0o755, 0o775, 0o777):
        raise ValueError(f"Unexpected directory mode {mode:04o}: {path}")
    return {"path": path, "device": info.st_dev, "inode": info.st_ino,
            "uid": info.st_uid, "gid": info.st_gid, "mode": mode}


@contextmanager
def open_state(create=False):
    parent, name = os.path.split(STATE_DIR)
    with open_directory(parent) as (parent_fd, _):
        if create:
            try:
                os.mkdir(name, mode=0o700, dir_fd=parent_fd)
                os.fsync(parent_fd)
            except FileExistsError:
                # A concurrent creator may have created it. Validate it after opening.
                pass
        with open_directory(STATE_DIR) as (fd, _):
            if stat.S_IMODE(os.fstat(fd).st_mode) != 0o700:
                raise ValueError(f"State directory must have mode 0700: {STATE_DIR}")
            # Serialize apply and rollback, including journal replacement.
            fcntl.flock(fd, fcntl.LOCK_EX)
            try:
                yield fd
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)


def save_record(fd, name, entries):
    temp_name = "." + uuid.uuid4().hex + ".tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
    temp_fd = os.open(temp_name, flags, 0o600, dir_fd=fd)
    try:
        with os.fdopen(temp_fd, "w", encoding="utf-8") as stream:
            json.dump({"version": RECORD_VERSION, "entries": entries}, stream, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, name, src_dir_fd=fd, dst_dir_fd=fd)
        os.fsync(fd)
    finally:
        try:
            os.unlink(temp_name, dir_fd=fd)
        except FileNotFoundError:
            # The temporary record may already have been renamed.
            pass


def record_name(record):
    parent, name = os.path.split(record)
    if parent != STATE_DIR or not re.fullmatch(r"[0-9a-f]{32}\.json", name):
        raise ValueError(f"Expected a record in {STATE_DIR}")
    return name


def load_record(fd, name):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
    record_fd = os.open(name, flags, dir_fd=fd)
    with os.fdopen(record_fd, "r", encoding="utf-8") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > 65536):
            raise ValueError("Record is not a protected regular file")
        document = json.load(stream)
    if not isinstance(document, dict) or document.get("version") != RECORD_VERSION:
        raise ValueError("Invalid repair record version")
    entries = document.get("entries")
    if not isinstance(entries, list) or not entries:
        raise ValueError("Invalid repair record entries")
    for entry in entries:
        if (not isinstance(entry, dict) or set(entry) != {"path", "device", "inode", "uid", "gid", "mode"}
                or not isinstance(entry["path"], str) or entry["path"] not in ALLOWED_PATHS
                or any(type(entry[key]) is not int or entry[key] < 0
                       for key in ("device", "inode", "uid", "gid", "mode"))
                or entry["uid"] != 0 or entry["gid"] != 0 or entry["mode"] not in (0o775, 0o777)):
            raise ValueError("Invalid repair record entry")
    validate_paths([entry["path"] for entry in entries])
    return entries


def change_mode(fd, mode):
    os.fchmod(fd, mode)
    os.fsync(fd)


def restore_entries(entries):
    """Restore in reverse order and refuse changed identities or modes."""
    permitted = {entry["path"]: entry for entry in entries}
    restored = []
    errors = []
    for entry in reversed(entries):
        path = entry["path"]
        try:
            with open_directory(path, allow_final_writable=True, permitted_ancestors=permitted) as (fd, unsafe):
                info = os.fstat(fd)
                if not same_identity(info, entry):
                    raise ValueError(f"Directory identity changed: {path}")
                mode = stat.S_IMODE(info.st_mode)
                if mode == entry["mode"]:
                    continue
                if mode != TARGET_MODE or unsafe:
                    raise ValueError(f"Unsafe or changed directory during rollback: {path}")
                change_mode(fd, entry["mode"])
                if stat.S_IMODE(os.fstat(fd).st_mode) != entry["mode"]:
                    raise ValueError(f"Could not restore mode: {path}")
                restored.append(path)
        except (OSError, ValueError) as error:
            errors.append(str(error))
    if errors:
        raise ValueError("Rollback incomplete: " + "; ".join(errors))
    return restored


def dry_run(paths):
    permitted = {path: None for path in paths}
    results = []
    for path in paths:
        with open_directory(path, allow_final_writable=True, permitted_ancestors=permitted) as (fd, _):
            entry = entry_for(path, os.fstat(fd))
            results.append({"path": path, "mode": f'{entry["mode"]:04o}',
                            "change": entry["mode"] != TARGET_MODE})
    return {"action": "dry-run", "directories": results}


def apply(paths):
    entries = []
    changed = []
    record = None
    with open_state(create=True) as state_fd:
        name = uuid.uuid4().hex + ".json"
        try:
            for path in paths:
                # A writable allowlisted ancestor must already have been repaired.
                with open_directory(path, allow_final_writable=True) as (fd, _):
                    entry = entry_for(path, os.fstat(fd))
                    if entry["mode"] == TARGET_MODE:
                        continue
                    entries.append(entry)
                    # Persist original metadata before the corresponding chmod.
                    save_record(state_fd, name, entries)
                    record = STATE_DIR + "/" + name
                    change_mode(fd, TARGET_MODE)
                    if stat.S_IMODE(os.fstat(fd).st_mode) != TARGET_MODE:
                        raise ValueError(f"Could not set mode: {path}")
                    changed.append(path)
        except (OSError, ValueError, KeyboardInterrupt) as error:
            try:
                restore_entries(entries)
            except (OSError, ValueError) as rollback_error:
                raise ValueError(f"{error}; {rollback_error}; recovery record: {STATE_DIR}/{name}") from error
            raise ValueError(f"Repair failed and prior changes were restored: {error}") from error
    return {"action": "apply", "changed": changed, "record": record}


def rollback(record):
    name = record_name(record)
    with open_state() as state_fd:
        entries = load_record(state_fd, name)
        restored = restore_entries(entries)
    return {"action": "rollback", "restored": restored, "record": record}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--dry-run", action="store_true", help="Inspect without changing anything (default)")
    actions.add_argument("--apply", action="store_true", help="Repair allowed directory modes")
    actions.add_argument("--rollback", metavar="RECORD", help="Restore modes from a protected record")
    parser.add_argument("--path", action="append", default=[], help="Exact allowlisted directory; repeat as needed")
    args = parser.parse_args(argv)
    try:
        if not sys.platform.startswith("linux"):
            raise ValueError("This helper requires Linux")
        if (args.apply or args.rollback) and os.geteuid() != 0:
            raise ValueError("Apply and rollback require root")
        if args.rollback:
            if args.path:
                raise ValueError("--path cannot be combined with --rollback")
            result = rollback(args.rollback)
        else:
            paths = validate_paths(args.path)
            result = apply(paths) if args.apply else dry_run(paths)
        print(json.dumps(result, sort_keys=True))
        return 0
    except (OSError, ValueError) as error:
        print(f"Directory repair failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
