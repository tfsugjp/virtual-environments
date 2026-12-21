#!/usr/bin/python3
"""Check the privileged build cache without changing existing entries."""

import collections
import os
import re
import stat
import sys


def check_owner_and_mode(path, info):
    if info.st_uid != 0 or info.st_mode & 0o022:
        raise ValueError(f"Not owned by root or writable by group/others: {path}")
    if stat.S_ISREG(info.st_mode) and info.st_mode & (stat.S_ISUID | stat.S_ISGID):
        raise ValueError(f"Set-ID file in build toolcache: {path}")


def check_directory(path, info):
    if not stat.S_ISDIR(info.st_mode):
        raise ValueError(f"Not a directory or is a symlink: {path}")
    check_owner_and_mode(path, info)
    if "system.posix_acl_default" in os.listxattr(path, follow_symlinks=False):
        raise ValueError(f"Default ACL on protected directory: {path}")


def check_mounts(root):
    # Bind mounts can share st_dev with their source, so also inspect mountinfo.
    with open("/proc/self/mountinfo", encoding="utf-8") as mounts:
        for line in mounts:
            mount = re.sub(r"[\\]([0-7]{3})", lambda match: chr(int(match[1], 8)), line.split()[4])
            if mount == root or mount.startswith(root + "/"):
                raise ValueError(f"Mount in build toolcache: {mount}")


def check_protected_file(path):
    ancestor = "/"
    for component in path.split("/")[1:-1]:
        check_directory(ancestor, os.lstat(ancestor))
        ancestor = os.path.join(ancestor, component)
    check_directory(ancestor, os.lstat(ancestor))
    info = os.lstat(path)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError(f"Not a protected regular file: {path}")
    check_owner_and_mode(path, info)
    check_mounts(path)


def resolve_protected_path(path):
    """Resolve a path without traversing an unprotected component."""
    if not os.path.isabs(path):
        raise ValueError(f"Expected an absolute protected path: {path}")
    check_directory("/", os.lstat("/"))
    pending = collections.deque(path.split("/")[1:])
    parts = []
    links = 0
    while pending:
        part = pending.popleft()
        if part in ("", "."):
            continue
        if part == "..":
            if parts:
                parts.pop()
            continue
        current = "/" + "/".join((*parts, part))
        info = os.lstat(current)
        if stat.S_ISLNK(info.st_mode):
            if info.st_uid != 0 or info.st_nlink != 1:
                raise ValueError(f"Unprotected symbolic link: {current}")
            links += 1
            if links > 40:
                raise ValueError(f"Too many symbolic links: {path}")
            target = os.readlink(current)
            if os.path.isabs(target):
                parts.clear()
            pending.extendleft(reversed(target.split("/")))
            continue
        if stat.S_ISDIR(info.st_mode):
            check_directory(current, info)
        elif stat.S_ISREG(info.st_mode) and not pending:
            check_owner_and_mode(current, info)
            if info.st_nlink != 1:
                raise ValueError(f"Hard-linked executable: {current}")
        else:
            raise ValueError(f"Invalid protected path component: {current}")
        parts.append(part)
    resolved = "/" + "/".join(parts)
    return resolved, os.lstat(resolved)


def check_local_bin(directory="/usr/local/bin"):
    """Validate every entry reachable through the privileged local-bin PATH."""
    resolved, info = resolve_protected_path(directory)
    if resolved != directory or not stat.S_ISDIR(info.st_mode):
        raise ValueError(f"Local bin must be an unlinked protected directory: {directory}")
    with os.scandir(directory) as entries:
        for entry in entries:
            is_link = entry.is_symlink()
            _, target = resolve_protected_path(entry.path)
            if is_link and not stat.S_ISREG(target.st_mode):
                raise ValueError(f"Local bin link must resolve to a regular file: {entry.path}")


def check_link(root, name, target, entries, allow_jdk_link):
    allow_internal_absolute = (root in ("/usr/local/.ghcup", "/usr/local/aws-cli",
                                       "/usr/local/aws-sam-cli", "/usr/share/miniconda",
                                       "/usr/local/lib/android", "/usr/local/lib/android/sdk")
                               or re.fullmatch(r"/usr/lib/jvm/temurin-[0-9]+-jdk-(amd64|arm64)", root))
    if os.path.isabs(target):
        if allow_internal_absolute and (target == root or target.startswith(root + "/")):
            parts = []
            pending = collections.deque(target[len(root):].split("/"))
        else:
            return check_external_link(root, name, target, allow_jdk_link)
    else:
        parts = name.split("/")[:-1]
        pending = collections.deque(target.split("/"))
    links = 0
    while pending:
        part = pending.popleft()
        if part in ("", "."):
            continue
        if part == "..":
            if not parts:
                raise ValueError(f"Link escapes build toolcache: {root}/{name}")
            parts.pop()
            continue
        parts.append(part)
        entry = entries.get("/".join(parts))
        if entry is None:
            raise ValueError(f"Dangling link in build toolcache: {root}/{name}")
        kind, link = entry
        if kind == "link":
            links += 1
            if links > 40:
                raise ValueError(f"Link loop in build toolcache: {root}/{name}")
            parts.pop()
            if os.path.isabs(link):
                if not allow_internal_absolute or not (link == root or link.startswith(root + "/")):
                    raise ValueError(f"Absolute link in build toolcache: {root}/{name}")
                parts.clear()
                link = link[len(root):]
            pending.extendleft(reversed(link.split("/")))
        elif kind != "directory" and pending:
            raise ValueError(f"Link traverses a file in build toolcache: {root}/{name}")


def check_external_link(root, name, target, allow_jdk_link):
    if os.path.isabs(target):
        if (re.fullmatch(r"/usr/lib/jvm/temurin-[0-9]+-jdk-(amd64|arm64)", root)
                and name == "lib/security/cacerts" and target == "/etc/ssl/certs/adoptium/cacerts"):
            check_protected_file(target)
            return
        # Java's cache entry refers to the packaged JDK. Validate that exact
        # system directory independently before allowing the link.
        cache = re.fullmatch(r"Java_Temurin-Hotspot_jdk/([0-9]+)\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?/x64", name)
        jdk = re.fullmatch(r"/usr/lib/jvm/temurin-([0-9]+)-jdk-(?:amd64|arm64)", target)
        if allow_jdk_link and cache and jdk and cache[1] == jdk[1]:
            check_build_toolcache(target, allow_jdk_link=False)
            if not os.path.lexists(target):
                raise ValueError(f"Missing JDK target for build toolcache link: {target}")
            return
        raise ValueError(f"Absolute link in build toolcache: {root}/{name}")


def check_build_toolcache(root, allow_jdk_link=True):
    if not os.path.isabs(root) or root.startswith("//") or root == "/" or os.path.normpath(root) != root:
        raise ValueError(f"Expected a normalized absolute cache path: {root}")

    # Check every ancestor without following symlinks before inspecting the cache.
    ancestor = "/"
    for component in root.split("/")[1:-1]:
        try:
            info = os.lstat(ancestor)
        except FileNotFoundError:
            # The already checked parent is protected, so this subtree has
            # not been created. Never treat an existing symlink as missing.
            return
        check_directory(ancestor, info)
        ancestor = os.path.join(ancestor, component)
    try:
        info = os.lstat(ancestor)
    except FileNotFoundError:
        return
    check_directory(ancestor, info)
    try:
        root_info = os.lstat(root)
    except FileNotFoundError:
        return
    check_directory(root, root_info)
    check_mounts(root)

    entries = {}
    links = []
    hardlinks = {}
    pending = [root]
    while pending:
        directory = pending.pop()
        with os.scandir(directory) as children:
            for child in children:
                path = child.path
                name = os.path.relpath(path, root)
                info = child.stat(follow_symlinks=False)
                if info.st_dev != root_info.st_dev:
                    raise ValueError(f"Unexpected filesystem in build toolcache: {path}")
                if stat.S_ISLNK(info.st_mode):
                    if info.st_uid != 0 or info.st_nlink != 1:
                        raise ValueError(f"Unsafe link in build toolcache: {path}")
                    target = os.readlink(path)
                    entries[name] = ("link", target)
                    links.append((name, target))
                elif stat.S_ISDIR(info.st_mode):
                    check_directory(path, info)
                    entries[name] = ("directory", None)
                    pending.append(path)
                elif stat.S_ISREG(info.st_mode):
                    check_owner_and_mode(path, info)
                    entries[name] = ("file", None)
                    if info.st_nlink > 1:
                        key = (info.st_dev, info.st_ino)
                        count, expected = hardlinks.get(key, (0, info.st_nlink))
                        if expected != info.st_nlink:
                            raise ValueError(f"Hardlink count changed: {path}")
                        hardlinks[key] = (count + 1, expected)
                else:
                    raise ValueError(f"Unsupported entry in build toolcache: {path}")
    if any(count != expected for count, expected in hardlinks.values()):
        raise ValueError("Hardlink to a file outside the build toolcache")
    for name, target in links:
        check_link(root, name, target, entries, allow_jdk_link)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: check-build-toolcache.py ABSOLUTE_CACHE_PATH|--local-bin")
    try:
        if sys.argv[1] == "--local-bin":
            check_local_bin()
        else:
            check_build_toolcache(sys.argv[1])
    except (OSError, ValueError) as error:
        sys.exit(f"Unsafe protected path: {error}")
