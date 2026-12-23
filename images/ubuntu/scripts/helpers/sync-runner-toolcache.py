#!/usr/bin/env python3
"""Publish protected tool caches or versioned snapshots for unprivileged runners."""

import argparse
import ctypes
import hashlib
import importlib.util
import os
import posixpath
import re
import secrets
import shutil
import stat
import sys
from contextlib import contextmanager


DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
SNAPSHOT_MARKER = ".runner-sync-complete"
JAVA_VERSION = r"[0-9]+[.][0-9]+[.][0-9]+(?:-[0-9A-Za-z]+(?:[.][0-9A-Za-z]+)*)?"


def identity(info):
    return info.st_dev, info.st_ino


def has_extended_acl(fd):
    return sys.platform.startswith("linux") and any(
        name in ("system.posix_acl_access", "system.posix_acl_default") for name in os.listxattr(fd)
    )


def open_absolute_directory(path):
    """Open every component without following symlinks."""
    if not os.path.isabs(path) or path == "/" or os.path.normpath(path) != path:
        raise ValueError(f"Expected a normalized absolute directory path: {path}")
    fd = os.open("/", DIRECTORY_FLAGS)
    try:
        for component in path.split("/")[1:]:
            child = os.open(component, DIRECTORY_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = child
        return fd
    except BaseException:
        os.close(fd)
        raise


def check_source(info, path, uid, device):
    if info.st_uid != uid or info.st_dev != device:
        raise ValueError(f"Untrusted source ownership or filesystem: {path}")
    if not stat.S_ISLNK(info.st_mode) and info.st_mode & 0o022:
        raise ValueError(f"Writable protected source: {path}")


def validate_jdk_target(target, uid):
    """Check the system JDK path without following any symlinks."""
    fd = os.open("/", DIRECTORY_FLAGS)
    try:
        for component in target.split("/")[1:]:
            child = os.open(component, DIRECTORY_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = child
            info = os.fstat(fd)
            if info.st_uid != uid or info.st_mode & 0o022:
                raise ValueError(f"Unprotected JDK directory: {target}")
    finally:
        os.close(fd)


def validate_private_jdk_tree(target):
    """Apply the same protected-tree checks used when publishing the JDK."""
    checker_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "check-build-toolcache.py")
    spec = importlib.util.spec_from_file_location("protected_build_toolcache", checker_path)
    checker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(checker)
    checker.check_build_toolcache(target, allow_jdk_link=False)


def map_link(target, parent, path, uid, source_root, layout):
    if posixpath.isabs(target):
        normalized = posixpath.normpath(target)
        if normalized == source_root or normalized.startswith(source_root + "/"):
            target = posixpath.relpath(normalized, posixpath.join(source_root, parent))
        else:
            cache = re.fullmatch(r"Java_Temurin-Hotspot_jdk/([0-9]+)\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?/x64", path)
            jdk = re.fullmatch(r"/usr/lib/jvm/temurin-([0-9]+)-jdk-(amd64|arm64)", target)
            if layout == "toolcache" and cache and jdk and cache[1] == jdk[1]:
                validate_jdk_target(target, uid)
                return target
            private_cache = re.fullmatch(r"Java_Temurin-Hotspot_jdk/(" + JAVA_VERSION + r")/(x64|arm64)", path)
            private_jdk = re.fullmatch(r"/opt/runner-provisioning/jdk-([0-9]+)-(" + JAVA_VERSION + r")", target)
            if (layout == "toolcache" and private_cache and private_jdk
                    and private_jdk[1] == private_cache[1].split(".", 1)[0]
                    and private_jdk[2] == private_cache[1]):
                validate_jdk_target(target, uid)
                validate_private_jdk_tree(target)
                return target
            raise ValueError(f"Absolute source symlink: {path}")
    resolved = posixpath.normpath(posixpath.join(parent, target))
    if resolved == ".." or resolved.startswith("../"):
        raise ValueError(f"Source symlink escapes the cache: {path}")
    return target


def fingerprint_file(parent, name, info, uid, device, digest):
    """Hash a protected file without following links or accepting a changing file."""
    source = os.open(name, FILE_FLAGS, dir_fd=parent)
    try:
        opened = os.fstat(source)
        check_source(opened, name, uid, device)
        expected = (info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_mode)
        if (identity(opened) != identity(info) or not stat.S_ISREG(opened.st_mode)
                or (opened.st_size, opened.st_mtime_ns, opened.st_ctime_ns, opened.st_mode) != expected):
            raise ValueError(f"Source file changed: {name}")
        digest.update(f"{opened.st_size}\0".encode())
        size = 0
        while True:
            block = os.read(source, 1024 * 1024)
            if not block:
                break
            size += len(block)
            digest.update(block)
        after = os.fstat(source)
        if (size != opened.st_size
                or (after.st_size, after.st_mtime_ns, after.st_ctime_ns, after.st_mode) != expected):
            raise ValueError(f"Source file changed while fingerprinting: {name}")
    finally:
        os.close(source)


def inspect_source(fd, parts, uid, device, files, digest, source_root, layout, contents=False):
    """Validate and fingerprint the protected tree without following links."""
    check_source(os.fstat(fd), "/".join(parts) or ".", uid, device)
    for name in sorted(os.listdir(fd)):
        path = "/".join((*parts, name))
        if not parts and layout == "snapshot" and name == SNAPSHOT_MARKER:
            raise ValueError(f"Reserved source entry: {path}")
        info = os.stat(name, dir_fd=fd, follow_symlinks=False)
        check_source(info, path, uid, device)
        digest.update(os.fsencode(path) + b"\0" + str(info.st_mode).encode() + b"\0")
        if stat.S_ISDIR(info.st_mode):
            child = os.open(name, DIRECTORY_FLAGS, dir_fd=fd)
            try:
                if identity(os.fstat(child)) != identity(info):
                    raise ValueError(f"Source directory changed: {path}")
                inspect_source(child, (*parts, name), uid, device, files, digest, source_root, layout, contents)
            finally:
                os.close(child)
        elif stat.S_ISREG(info.st_mode):
            files.add(identity(info))
            if contents:
                fingerprint_file(fd, name, info, uid, device, digest)
            else:
                digest.update(f"{info.st_size}:{info.st_mtime_ns}\0".encode())
        elif stat.S_ISLNK(info.st_mode):
            target = os.readlink(name, dir_fd=fd)
            map_link(target, "/".join(parts), path, uid, source_root, layout)
            digest.update(os.fsencode(target) + b"\0")
        else:
            raise ValueError(f"Unsupported source entry: {path}")


def rename_noreplace(source_fd, source, destination_fd, destination):
    """Publish a directory atomically without replacing any existing entry."""
    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform.startswith("linux"):
        function, flag = getattr(libc, "renameat2", None), 1  # RENAME_NOREPLACE
    elif sys.platform == "darwin":
        function, flag = getattr(libc, "renameatx_np", None), 4  # RENAME_EXCL
    else:
        function, flag = None, 0
    if function is None:
        raise OSError("Atomic no-replace directory publication is unavailable")
    function.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    function.restype = ctypes.c_int
    if function(source_fd, os.fsencode(source), destination_fd, os.fsencode(destination), flag) != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), destination)


def remove_private_tree(fd, name):
    """Remove only entries under the synchronizer's private staging directory."""
    child = os.open(name, DIRECTORY_FLAGS, dir_fd=fd)
    try:
        for entry in os.listdir(child):
            info = os.stat(entry, dir_fd=child, follow_symlinks=False)
            if stat.S_ISDIR(info.st_mode):
                remove_private_tree(child, entry)
            else:
                os.unlink(entry, dir_fd=child)
    finally:
        os.close(child)
    os.rmdir(name, dir_fd=fd)


@contextmanager
def private_stage(destination, gid):
    # An interrupted copy can leave a private staging tree. Do not remove or
    # reuse it because the runtime directory is controlled by runner users.
    for entry in os.listdir(destination):
        if re.fullmatch(r"\.runner-sync-[0-9a-f]{32}", entry):
            raise ValueError(f"Existing synchronization stage requires inspection: {entry}")
    name = ".runner-sync-" + secrets.token_hex(16)
    os.mkdir(name, 0o2700, dir_fd=destination)
    fd = os.open(name, DIRECTORY_FLAGS, dir_fd=destination)
    info = os.fstat(fd)
    if (info.st_uid != os.geteuid() or info.st_gid != gid
            or stat.S_IMODE(info.st_mode) != 0o2700 or has_extended_acl(fd)):
        os.close(fd)
        raise ValueError("Runtime staging directory is not private")
    try:
        yield fd
    finally:
        # The private descriptor is the only location in which removal is allowed.
        for entry in os.listdir(fd):
            entry_info = os.stat(entry, dir_fd=fd, follow_symlinks=False)
            if stat.S_ISDIR(entry_info.st_mode):
                remove_private_tree(fd, entry)
            else:
                os.unlink(entry, dir_fd=fd)
        current = os.stat(name, dir_fd=destination, follow_symlinks=False)
        os.close(fd)
        if identity(current) != identity(info):
            raise ValueError("Runtime staging directory changed")
        os.rmdir(name, dir_fd=destination)


def make_directory(parent, name, gid, ruby=False):
    mode = 0o3770 if ruby else 0o2770
    os.mkdir(name, mode, dir_fd=parent)
    fd = os.open(name, DIRECTORY_FLAGS, dir_fd=parent)
    info = os.fstat(fd)
    if (info.st_uid != os.geteuid() or info.st_gid != gid
            or stat.S_IMODE(info.st_mode) != mode or has_extended_acl(fd)):
        os.close(fd)
        raise ValueError(f"Runtime directory did not inherit its group: {name}")
    return fd


def copy_file(source, name, info, destination, uid, device, source_root, runtime_root, layout):
    source_file = os.open(name, FILE_FLAGS, dir_fd=source)
    try:
        opened = os.fstat(source_file)
        check_source(opened, name, uid, device)
        if identity(opened) != identity(info) or not stat.S_ISREG(opened.st_mode):
            raise ValueError(f"Source file changed: {name}")
        output = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         0o660, dir_fd=destination)
        try:
            with os.fdopen(os.dup(source_file), "rb") as reader, os.fdopen(os.dup(output), "wb") as writer:
                if layout == "toolcache":
                    first = reader.readline(4097)
                    # Relocate only a shebang interpreter rooted in the protected cache.
                    match = re.match(rb"^(#![ \t]*)([^ \t\r\n]+)(.*)$", first, re.DOTALL)
                    prefix = os.fsencode(source_root) + b"/"
                    if match and match[2].startswith(prefix):
                        first = match[1] + os.fsencode(runtime_root) + b"/" + match[2][len(prefix):] + match[3]
                    writer.write(first)
                shutil.copyfileobj(reader, writer)
            after = os.fstat(source_file)
            if (after.st_size, after.st_mtime_ns) != (opened.st_size, opened.st_mtime_ns):
                raise ValueError(f"Source file changed during copy: {name}")
            mode = 0o660 | (stat.S_IMODE(opened.st_mode) & 0o555)
            if opened.st_mode & 0o111:
                mode |= 0o010
            os.fchmod(output, mode)
        finally:
            os.close(output)
    finally:
        os.close(source_file)


def copy_directory(source, destination, parts, uid, device, gid, source_root, runtime_root, layout):
    """Copy into a private, newly created tree. Never traverse runtime entries."""
    names = sorted(os.listdir(source), key=lambda name: (name.endswith(".complete"), name))
    for name in names:
        path = "/".join((*parts, name))
        info = os.stat(name, dir_fd=source, follow_symlinks=False)
        check_source(info, path, uid, device)
        if stat.S_ISDIR(info.st_mode):
            src_child = os.open(name, DIRECTORY_FLAGS, dir_fd=source)
            try:
                if identity(os.fstat(src_child)) != identity(info):
                    raise ValueError(f"Source directory changed: {path}")
                ruby = layout == "toolcache" and (parts[0] if parts else name) == "Ruby"
                dst_child = make_directory(destination, name, gid, ruby)
                try:
                    copy_directory(src_child, dst_child, (*parts, name), uid, device, gid,
                                   source_root, runtime_root, layout)
                finally:
                    os.close(dst_child)
            finally:
                os.close(src_child)
        elif stat.S_ISREG(info.st_mode):
            copy_file(source, name, info, destination, uid, device, source_root, runtime_root, layout)
        elif stat.S_ISLNK(info.st_mode):
            target = map_link(os.readlink(name, dir_fd=source), "/".join(parts), path,
                              uid, source_root, layout)
            os.symlink(target, name, dir_fd=destination)
        else:
            raise ValueError(f"Unsupported source entry: {path}")


def stat_optional(parent, name):
    try:
        return os.stat(name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return None


def check_version_markers(source, destination, path, source_files, uid, source_root):
    markers = [name for name in os.listdir(source) if name.endswith(".complete")]
    if not markers:
        raise ValueError(f"Incomplete protected tool version: {path}")
    for marker in markers:
        source_marker = os.stat(marker, dir_fd=source, follow_symlinks=False)
        arch = marker[:-len(".complete")]
        source_arch = stat_optional(source, arch) if arch else None
        if (not stat.S_ISREG(source_marker.st_mode) or source_arch is None
                or not (stat.S_ISDIR(source_arch.st_mode) or stat.S_ISLNK(source_arch.st_mode))):
            raise ValueError(f"Invalid protected completion marker: {path}/{marker}")
        if destination is not None:
            dest_marker = stat_optional(destination, marker)
            dest_arch = stat_optional(destination, arch)
            if (dest_marker is None or not stat.S_ISREG(dest_marker.st_mode)
                    or identity(dest_marker) in source_files or dest_arch is None
                    or stat.S_IFMT(dest_arch.st_mode) != stat.S_IFMT(source_arch.st_mode)):
                raise ValueError(f"Existing runtime version is incomplete or conflicting: {path}")
            if stat.S_ISLNK(source_arch.st_mode):
                target = map_link(os.readlink(arch, dir_fd=source), path, f"{path}/{arch}",
                                  uid, source_root, "toolcache")
                if target != os.readlink(arch, dir_fd=destination):
                    raise ValueError(f"Existing runtime version has a conflicting link: {path}")


def verify_source_root(source_root, source):
    current = open_absolute_directory(source_root)
    try:
        if identity(os.fstat(current)) != identity(os.fstat(source)):
            raise ValueError("Protected source was replaced during synchronization")
    finally:
        os.close(current)


def validate_toolcache(source, source_root, uid, source_files):
    """Reject incomplete source versions before creating any runtime entries."""
    for tool in sorted(os.listdir(source)):
        info = os.stat(tool, dir_fd=source, follow_symlinks=False)
        if not stat.S_ISDIR(info.st_mode):
            raise ValueError(f"Invalid protected tool directory: {tool}")
        tool_fd = os.open(tool, DIRECTORY_FLAGS, dir_fd=source)
        try:
            if identity(os.fstat(tool_fd)) != identity(info):
                raise ValueError(f"Source tool directory changed: {tool}")
            for version in sorted(os.listdir(tool_fd)):
                info = os.stat(version, dir_fd=tool_fd, follow_symlinks=False)
                if not stat.S_ISDIR(info.st_mode):
                    raise ValueError(f"Invalid protected tool version: {tool}/{version}")
                version_fd = os.open(version, DIRECTORY_FLAGS, dir_fd=tool_fd)
                try:
                    if identity(os.fstat(version_fd)) != identity(info):
                        raise ValueError(f"Source tool version changed: {tool}/{version}")
                    check_version_markers(version_fd, None, f"{tool}/{version}", source_files, uid, source_root)
                finally:
                    os.close(version_fd)
        finally:
            os.close(tool_fd)


def sync_toolcache(source, destination, stage, source_root, runtime_root, uid, device, gid, source_files):
    counts = {"published": 0, "existing": 0}
    for tool in sorted(os.listdir(source)):
        tool_info = os.stat(tool, dir_fd=source, follow_symlinks=False)
        if not stat.S_ISDIR(tool_info.st_mode):
            raise ValueError(f"Invalid protected tool directory: {tool}")
        src_tool = os.open(tool, DIRECTORY_FLAGS, dir_fd=source)
        try:
            if identity(os.fstat(src_tool)) != identity(tool_info):
                raise ValueError(f"Source tool directory changed: {tool}")
            existing_tool = stat_optional(destination, tool)
            if existing_tool is None:
                dst_tool = make_directory(destination, tool, gid, tool == "Ruby")
            else:
                if not stat.S_ISDIR(existing_tool.st_mode):
                    raise ValueError(f"Runtime tool is not a directory: {tool}")
                dst_tool = os.open(tool, DIRECTORY_FLAGS, dir_fd=destination)
                if identity(os.fstat(dst_tool)) != identity(existing_tool):
                    os.close(dst_tool)
                    raise ValueError(f"Runtime tool directory changed: {tool}")
            try:
                if os.fstat(dst_tool).st_dev != os.fstat(destination).st_dev:
                    raise ValueError(f"Runtime tool crosses a filesystem: {tool}")
                for version in sorted(os.listdir(src_tool)):
                    version_info = os.stat(version, dir_fd=src_tool, follow_symlinks=False)
                    if not stat.S_ISDIR(version_info.st_mode):
                        raise ValueError(f"Invalid protected tool version: {tool}/{version}")
                    src_version = os.open(version, DIRECTORY_FLAGS, dir_fd=src_tool)
                    try:
                        if identity(os.fstat(src_version)) != identity(version_info):
                            raise ValueError(f"Source tool version changed: {tool}/{version}")
                        path = f"{tool}/{version}"
                        check_version_markers(src_version, None, path, source_files, uid, source_root)
                        existing = stat_optional(dst_tool, version)
                        if existing is not None:
                            if not stat.S_ISDIR(existing.st_mode):
                                raise ValueError(f"Runtime version is not a directory: {path}")
                            dst_version = os.open(version, DIRECTORY_FLAGS, dir_fd=dst_tool)
                            try:
                                if identity(os.fstat(dst_version)) != identity(existing):
                                    raise ValueError(f"Runtime version changed: {path}")
                                check_version_markers(src_version, dst_version, path, source_files, uid, source_root)
                            finally:
                                os.close(dst_version)
                            counts["existing"] += 1
                            continue
                        before = hashlib.sha256()
                        inspect_source(src_version, (tool, version), uid, device, set(), before,
                                       source_root, "toolcache")
                        payload = make_directory(stage, "payload", gid, tool == "Ruby")
                        try:
                            copy_directory(src_version, payload, (tool, version), uid, device, gid,
                                           source_root, runtime_root, "toolcache")
                        finally:
                            os.close(payload)
                        after = hashlib.sha256()
                        inspect_source(src_version, (tool, version), uid, device, set(), after,
                                       source_root, "toolcache")
                        current_tool, current_version = stat_optional(source, tool), stat_optional(src_tool, version)
                        if (before.digest() != after.digest() or current_tool is None or current_version is None
                                or identity(current_tool) != identity(os.fstat(src_tool))
                                or identity(current_version) != identity(os.fstat(src_version))):
                            raise ValueError(f"Protected tool version changed during copy: {path}")
                        verify_source_root(source_root, source)
                        # A competing publication fails without replacing its entry.
                        rename_noreplace(stage, "payload", dst_tool, version)
                        counts["published"] += 1
                    finally:
                        os.close(src_version)
            finally:
                os.close(dst_tool)
        finally:
            os.close(src_tool)
    verify_source_root(source_root, source)
    return counts


def read_identity_file(source, name, uid, device):
    if not re.fullmatch(r"[A-Za-z0-9._-]+", name) or name in (".", ".."):
        raise ValueError("Identity file must be a name in the protected source root")
    fd = os.open(name, FILE_FLAGS, dir_fd=source)
    try:
        info = os.fstat(fd)
        check_source(info, name, uid, device)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("Identity file must be a protected regular file")
        if info.st_size not in (64, 65):
            raise ValueError("Identity file must contain a lowercase SHA-256 identifier")
        value = os.read(fd, 66)
        if not re.fullmatch(rb"[0-9a-f]{64}\n?", value):
            raise ValueError("Identity file must contain a lowercase SHA-256 identifier")
        return value.decode("ascii").rstrip("\n")
    finally:
        os.close(fd)


def verify_snapshot(destination, name, expected, source_files):
    info = stat_optional(destination, name)
    if info is None:
        return False
    if not stat.S_ISDIR(info.st_mode):
        raise ValueError(f"Runtime snapshot is not a directory: {name}")
    fd = os.open(name, DIRECTORY_FLAGS, dir_fd=destination)
    try:
        if identity(os.fstat(fd)) != identity(info):
            raise ValueError(f"Runtime snapshot changed: {name}")
        try:
            marker = os.open(SNAPSHOT_MARKER, FILE_FLAGS, dir_fd=fd)
        except FileNotFoundError as error:
            raise ValueError(f"Incomplete runtime snapshot: {name}") from error
        try:
            marker_info = os.fstat(marker)
            if not stat.S_ISREG(marker_info.st_mode) or identity(marker_info) in source_files:
                raise ValueError(f"Invalid runtime snapshot marker: {name}")
            if os.read(marker, 66) != (expected + "\n").encode():
                raise ValueError(f"Incomplete or conflicting runtime snapshot: {name}")
        finally:
            os.close(marker)
    finally:
        os.close(fd)
    return True


def sync_snapshot(source, destination, stage, source_root, runtime_root, uid, device, gid,
                  source_files, digest, identity_file):
    snapshot_id = read_identity_file(source, identity_file, uid, device) if identity_file else digest
    if verify_snapshot(destination, snapshot_id, snapshot_id, source_files):
        verify_source_root(source_root, source)
        return os.path.join(runtime_root, snapshot_id)
    payload = make_directory(stage, "payload", gid)
    try:
        copy_directory(source, payload, (), uid, device, gid, source_root, runtime_root, "snapshot")
        marker = os.open(SNAPSHOT_MARKER, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         0o660, dir_fd=payload)
        try:
            os.write(marker, (snapshot_id + "\n").encode())
        finally:
            os.close(marker)
    finally:
        os.close(payload)
    # Check again before publishing in case a protected source changed during copying.
    new_digest = hashlib.sha256()
    inspect_source(source, (), uid, device, set(), new_digest, source_root, "snapshot",
                   contents=not identity_file)
    if new_digest.hexdigest() != digest:
        raise ValueError("Protected source changed during snapshot copy")
    if identity_file and read_identity_file(source, identity_file, uid, device) != snapshot_id:
        raise ValueError("Protected identity changed during snapshot copy")
    verify_source_root(source_root, source)
    try:
        rename_noreplace(stage, "payload", destination, snapshot_id)
    except FileExistsError:
        if not verify_snapshot(destination, snapshot_id, snapshot_id, source_files):
            raise
    return os.path.join(runtime_root, snapshot_id)


def sync_tree(source, destination, source_uid=0, destination_uid=0, layout="toolcache", identity_file=None):
    if layout not in ("toolcache", "snapshot") or (identity_file and layout != "snapshot"):
        raise ValueError("Invalid synchronization layout or identity file")
    if os.path.commonpath((source, destination)) in (source, destination):
        raise ValueError("Source and runtime directories must be separate")
    source_fd = open_absolute_directory(source)
    try:
        destination_fd = open_absolute_directory(destination)
        try:
            src_info, dst_info = os.fstat(source_fd), os.fstat(destination_fd)
            if identity(src_info) == identity(dst_info):
                raise ValueError("Source and runtime directories must be separate")
            if dst_info.st_uid != destination_uid or stat.S_IMODE(dst_info.st_mode) != 0o2770:
                raise ValueError("Runtime directory must have the expected owner and mode 2770")
            if has_extended_acl(destination_fd):
                raise ValueError("Runtime directory must not have an extended ACL")
            files, digest = set(), hashlib.sha256()
            # Snapshot identity follows the installed contents. Installers can
            # touch files without changing their contents on every invocation.
            inspect_source(source_fd, (), source_uid, src_info.st_dev, files, digest, source, layout,
                           contents=layout == "snapshot" and not identity_file)
            if layout == "toolcache":
                validate_toolcache(source_fd, source, source_uid, files)
            old_umask = os.umask(0o007)
            try:
                with private_stage(destination_fd, dst_info.st_gid) as stage:
                    if layout == "toolcache":
                        return sync_toolcache(source_fd, destination_fd, stage, source, destination,
                                              source_uid, src_info.st_dev, dst_info.st_gid, files)
                    return sync_snapshot(source_fd, destination_fd, stage, source, destination,
                                         source_uid, src_info.st_dev, dst_info.st_gid, files,
                                         digest.hexdigest(), identity_file)
            finally:
                os.umask(old_umask)
        finally:
            os.close(destination_fd)
    finally:
        os.close(source_fd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source")
    parser.add_argument("destination")
    parser.add_argument("--layout", choices=("toolcache", "snapshot"), default="toolcache")
    parser.add_argument("--identity-file")
    args = parser.parse_args()
    if os.geteuid() == 0:
        print("Tool-cache synchronization must run as an unprivileged account.", file=sys.stderr)
        return 1
    try:
        result = sync_tree(args.source, args.destination, layout=args.layout, identity_file=args.identity_file)
    except (OSError, ValueError, UnicodeError) as error:
        print(f"Tool-cache synchronization failed: {error}", file=sys.stderr)
        return 1
    if args.layout == "snapshot":
        print(result)
    else:
        print("Tool-cache synchronization complete: " + ", ".join(f"{k}={v}" for k, v in result.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
