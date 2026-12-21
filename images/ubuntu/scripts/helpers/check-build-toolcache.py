#!/usr/bin/python3
"""Check the privileged build cache without changing existing entries."""

import collections
import os
import re
import stat
import sys


SHARED_LOCAL_BINS = ("/usr/local/bin", "/usr/local/sbin")
PROVISIONING_ROOT = "/opt/runner-provisioning"
PROVISIONING_TREES = {"swift", "sbt", "sqlpackage", "pipx", "rustup", "cargo", "azure-cli",
                      "azcliextensions", "google-cloud-sdk", "aws-cli", "aws-sam-cli", "miniconda", "lib/lein",
                      "mssql-tools", "chromedriver", "chromium", "edge-driver", "gecko-driver", "chrome", "edge", "firefox",
                      "nvm", "maven", "gradle", "ant", "dotnet", "dotnet-tools", "powershell-modules",
                      "powershell-az-modules"}
BROWSER_SANDBOXES = {PROVISIONING_ROOT + "/chrome/chrome-sandbox", PROVISIONING_ROOT + "/edge/msedge-sandbox"}
JAVA_VERSION = r"[0-9]+[.][0-9]+[.][0-9]+(?:-[0-9A-Za-z]+(?:[.][0-9A-Za-z]+)*)?"


def go_toolcache_root(path):
    """Recognize only the Go compiler and formatter in a versioned cache."""
    match = re.fullmatch(r"(/opt/hostedtoolcache/go/[0-9]+[.][0-9]+[.][0-9]+"
                         r"(?:-[0-9A-Za-z]+(?:[.][0-9A-Za-z]+)*)?/(?:x64|arm64))/bin/(?:go|gofmt)", path)
    return match[1] if match else None


def provisioning_jdk_version(path):
    """Return the exact cache version for a consistently named private JDK."""
    match = re.fullmatch(re.escape(PROVISIONING_ROOT) + r"/jdk-([0-9]+)-(" + JAVA_VERSION + r")", path)
    if match and match[1] == match[2].split(".", 1)[0]:
        return match[2]
    return None


def is_provisioning_tree(path):
    if not path.startswith(PROVISIONING_ROOT + "/") or os.path.normpath(path) != path:
        return False
    name = path[len(PROVISIONING_ROOT) + 1:]
    return (name in PROVISIONING_TREES or bool(provisioning_jdk_version(path))
            or bool(re.fullmatch(r"lldb-(?:1[3-9]|2[0-9])", name))
            or bool(re.fullmatch(r"(?:cmake-|julia)[0-9]+(?:[.][0-9]+)+", name)))


def check_owner_and_mode(path, info, allow_browser_sandbox=False):
    if info.st_uid != 0 or info.st_mode & 0o022:
        raise ValueError(f"Not owned by root or writable by group/others: {path}")
    if (stat.S_ISREG(info.st_mode) and info.st_mode & (stat.S_ISUID | stat.S_ISGID)
            and not (allow_browser_sandbox and path in BROWSER_SANDBOXES and stat.S_IMODE(info.st_mode) == 0o4755)):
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
    if (not os.path.isabs(path) or path.startswith("//") or path == "/"
            or os.path.normpath(path) != path):
        raise ValueError(f"Expected a normalized absolute protected file: {path}")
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


def check_provisioning_target(path):
    """Allow links only to protected regular executables in the private prefix."""
    go_root = go_toolcache_root(path)
    if not (path.startswith("/opt/runner-provisioning/") or path == "/opt/microsoft/powershell/7/pwsh" or go_root):
        raise ValueError(f"Provisioning target is outside the private prefix: {path}")
    if go_root:
        check_build_toolcache(go_root)
    check_protected_file(path)
    if not os.stat(path, follow_symlinks=False).st_mode & 0o111:
        raise ValueError(f"Provisioning target is not executable: {path}")


def resolve_protected_path(path, forbidden_roots=()):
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
        if any(current == root or current.startswith(root + "/") for root in forbidden_roots):
            raise ValueError(f"Protected path traverses a shared executable directory: {current}")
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


def check_provisioning_bin(directory="/opt/runner-provisioning/bin"):
    """Validate the private executable search path, including every link target.

    A missing directory is safe only when all existing ancestors are protected
    real directories. This permits the caller to create it without following
    an existing or dangling symlink.
    """
    if (not os.path.isabs(directory) or directory.startswith("//") or directory == "/"
            or os.path.normpath(directory) != directory):
        raise ValueError(f"Expected a normalized absolute provisioning bin: {directory}")
    current = "/"
    check_directory(current, os.lstat(current))
    for component in directory.split("/")[1:]:
        current = os.path.join(current, component)
        try:
            info = os.lstat(current)
        except FileNotFoundError:
            return
        check_directory(current, info)
    check_mounts(directory)
    with os.scandir(directory) as entries:
        checked_go_roots = set()
        for entry in entries:
            resolved, target = resolve_protected_path(entry.path, SHARED_LOCAL_BINS)
            if not stat.S_ISREG(target.st_mode):
                raise ValueError(f"Provisioning bin entry must resolve to a regular file: {entry.path}")
            go_root = go_toolcache_root(resolved)
            if go_root and go_root not in checked_go_roots:
                check_build_toolcache(go_root)
                checked_go_roots.add(go_root)


def check_link(root, name, target, entries, allow_jdk_link):
    allow_internal_absolute = (is_provisioning_tree(root) or root in (PROVISIONING_ROOT + "/lib", PROVISIONING_ROOT + "/n",
                                       "/usr/local/.ghcup", "/usr/local/aws-cli",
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
            link_name = "/".join(parts)
            parts.pop()
            if os.path.isabs(link):
                if not allow_internal_absolute or not (link == root or link.startswith(root + "/")):
                    return check_external_link(root, link_name, link, allow_jdk_link)
                parts.clear()
                link = link[len(root):]
            pending.extendleft(reversed(link.split("/")))
        elif kind != "directory" and pending:
            raise ValueError(f"Link traverses a file in build toolcache: {root}/{name}")


def check_external_link(root, name, target, allow_jdk_link):
    if os.path.isabs(target):
        # Python virtual environments use the distribution interpreter by absolute link.
        if (root == PROVISIONING_ROOT + "/pipx"
                and re.fullmatch(r"(?:.*/)?bin/python(?:3(?:[.][0-9]+)?)?", name)
                and re.fullmatch(r"/usr/bin/python3(?:[.][0-9]+)?", target)):
            resolved, info = resolve_protected_path(target)
            if (not re.fullmatch(r"/usr/bin/python3(?:[.][0-9]+)?", resolved)
                    or not stat.S_ISREG(info.st_mode) or not info.st_mode & 0o111):
                raise ValueError(f"Unsafe Python interpreter: {target}")
            check_mounts(resolved)
            return
        if (re.fullmatch(r"/usr/lib/jvm/temurin-[0-9]+-jdk-(amd64|arm64)", root)
                and name == "lib/security/cacerts" and target == "/etc/ssl/certs/adoptium/cacerts"):
            check_protected_file(target)
            return
        # Java's cache entry must refer to the matching protected JDK version.
        cache = re.fullmatch(r"Java_Temurin-Hotspot_jdk/(" + JAVA_VERSION + r")/(x64|arm64)", name)
        jdk = re.fullmatch(r"/usr/lib/jvm/temurin-([0-9]+)-jdk-(?:amd64|arm64)", target)
        private_version = provisioning_jdk_version(target)
        if (allow_jdk_link and cache and private_version == cache[1]):
            if not os.path.lexists(target):
                raise ValueError(f"Missing JDK target for build toolcache link: {target}")
            check_build_toolcache(target, allow_jdk_link=False)
            return
        if allow_jdk_link and cache and jdk and cache[1].split(".", 1)[0] == jdk[1]:
            check_build_toolcache(target, allow_jdk_link=False)
            if not os.path.lexists(target):
                raise ValueError(f"Missing JDK target for build toolcache link: {target}")
            return
        raise ValueError(f"Absolute link in build toolcache: {root}/{name}")


def check_build_toolcache(root, allow_jdk_link=True, logical_root=None):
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
                    check_owner_and_mode(os.path.join(logical_root or root, name), info, allow_browser_sandbox=True)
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
        # A staged tree may contain absolute links to its eventual location.
        # Validate these against the staged entries, without following old files.
        check_link(logical_root or root, name, target, entries, allow_jdk_link)


if __name__ == "__main__":
    if (len(sys.argv) not in (2, 3, 4)
            or (len(sys.argv) == 3 and sys.argv[1] not in ("--protected-file", "--provisioning-target"))
            or (len(sys.argv) == 4 and sys.argv[1] != "--staged-tree")):
        sys.exit("Usage: check-build-toolcache.py ABSOLUTE_CACHE_PATH|--provisioning-bin|--local-bin|"
                 "--protected-file PATH|--provisioning-target PATH|--staged-tree SOURCE DESTINATION")
    try:
        if sys.argv[1] == "--staged-tree" and len(sys.argv) == 4:
            if not is_provisioning_tree(sys.argv[3]):
                raise ValueError(f"Unexpected provisioning tree: {sys.argv[3]}")
            check_build_toolcache(sys.argv[2], logical_root=sys.argv[3])
        elif sys.argv[1] == "--protected-file" and len(sys.argv) == 3:
            check_protected_file(sys.argv[2])
        elif sys.argv[1] == "--provisioning-target" and len(sys.argv) == 3:
            check_provisioning_target(sys.argv[2])
        elif sys.argv[1] == "--provisioning-bin":
            check_provisioning_bin()
        elif sys.argv[1] == "--local-bin":
            check_local_bin()
        else:
            check_build_toolcache(sys.argv[1])
    except (OSError, ValueError) as error:
        sys.exit(f"Unsafe protected path: {error}")
