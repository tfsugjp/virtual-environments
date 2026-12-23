#!/usr/bin/python3
"""Verify and extract as a dedicated user, then install as the service user."""

import hashlib
import os
import posixpath
import re
import shutil
import stat
import sys
import tarfile
import tempfile


def archive_path(name):
    if not name or name.startswith("/") or "\\" in name:
        raise ValueError("absolute or invalid archive path")
    if ".." in name.split("/"):
        raise ValueError("parent traversal in archive path")
    normalized = posixpath.normpath(name)
    if normalized == ".." or normalized.startswith("../"):
        raise ValueError("archive path escapes destination")
    return normalized


def check_link(name, target, symbolic):
    if not target or target.startswith("/") or "\\" in target:
        raise ValueError("absolute or invalid archive link")
    parent = posixpath.dirname(name) if symbolic else ""
    resolved = posixpath.normpath(posixpath.join(parent, target))
    if resolved == ".." or resolved.startswith("../"):
        raise ValueError("archive link escapes destination")


def validate_resolved_links(root, links):
    """Require every complete link chain to resolve inside the destination."""
    root = os.path.realpath(root, strict=True)
    for name in links:
        resolved = os.path.realpath(os.path.join(root, name), strict=True)
        if os.path.commonpath([root, resolved]) != root:
            raise ValueError("resolved archive link escapes destination")


def validate_members(members):
    seen = set()
    for member in members:
        name = archive_path(member.name)
        if name in seen:
            raise ValueError("duplicate archive path")
        seen.add(name)
        if not (member.isfile() or member.isdir() or member.issym() or member.islnk()):
            raise ValueError("special archive entry")
        if member.mode & 0o6000:
            raise ValueError("set-id archive entry")
        if member.issym() or member.islnk():
            check_link(name, member.linkname, member.issym())


def readable_filter(member, destination):
    filtered = tarfile.data_filter(member, destination)
    if filtered is None:
        return None
    if filtered.isdir():
        return filtered.replace(mode=0o750)
    if filtered.isfile():
        return filtered.replace(mode=0o750 if filtered.mode & 0o111 else 0o640)
    return filtered


def owned_directory(path):
    info = os.lstat(path)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid():
        raise ValueError("destination must be a directory owned by the current user")


def extract_verified(source, destination, expected):
    if os.geteuid() == 0:
        raise ValueError("extraction must run as the dedicated non-root user")
    if not re.fullmatch(r"[0-9a-fA-F]{64}", expected):
        raise ValueError("invalid SHA-256")
    owned_directory(destination)
    if not hasattr(tarfile, "data_filter"):
        raise ValueError("Python tarfile data filter is required")

    with open(source, "rb") as archive:
        digest = hashlib.file_digest(archive, "sha256").hexdigest()
        if digest != expected.lower():
            raise ValueError("archive SHA-256 mismatch")
        archive.seek(0)
        with tarfile.open(fileobj=archive, mode="r:gz") as tar:
            members = tar.getmembers()
            validate_members(members)
            tar.extractall(path=destination, members=members, filter=readable_filter)
            validate_resolved_links(destination, [archive_path(m.name) for m in members if m.issym()])


def copy_directory(source_fd, destination, relative="", links=None):
    """Copy without following source links or existing destination links."""
    if links is None:
        links = []
    with os.scandir(source_fd) as entries:
        for entry in entries:
            target = os.path.join(destination, entry.name)
            member = posixpath.join(relative, entry.name)
            info = os.stat(entry.name, dir_fd=source_fd, follow_symlinks=False)
            if stat.S_ISDIR(info.st_mode):
                try:
                    os.mkdir(target, 0o750)
                except FileExistsError:
                    # The check below verifies ownership and rejects unsafe existing paths.
                    pass
                owned_directory(target)
                child = os.open(entry.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=source_fd)
                try:
                    copy_directory(child, target, member, links)
                finally:
                    os.close(child)
            elif stat.S_ISLNK(info.st_mode):
                link = os.readlink(entry.name, dir_fd=source_fd)
                check_link(member, link, True)
                fd, temporary = tempfile.mkstemp(dir=destination)
                os.close(fd)
                os.unlink(temporary)
                try:
                    os.symlink(link, temporary)
                    os.replace(temporary, target)
                    links.append(member)
                finally:
                    if os.path.lexists(temporary):
                        os.unlink(temporary)
            elif stat.S_ISREG(info.st_mode):
                source = os.open(entry.name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=source_fd)
                try:
                    if not stat.S_ISREG(os.fstat(source).st_mode):
                        raise ValueError("source is not a regular file")
                    fd, temporary = tempfile.mkstemp(dir=destination)
                    try:
                        with os.fdopen(fd, "wb") as output, os.fdopen(os.dup(source), "rb") as input_file:
                            shutil.copyfileobj(input_file, output)
                            os.fchmod(output.fileno(), info.st_mode & 0o777)
                        os.replace(temporary, target)
                    finally:
                        if os.path.lexists(temporary):
                            os.unlink(temporary)
                finally:
                    os.close(source)
            else:
                raise ValueError("unexpected file in extracted payload")


def install_payload(source, destination):
    if os.geteuid() == 0:
        raise ValueError("installation must run as the service user")
    owned_directory(destination)
    source_fd = os.open(source, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        links = []
        copy_directory(source_fd, destination, links=links)
        validate_resolved_links(destination, links)
    finally:
        os.close(source_fd)


if __name__ == "__main__":
    try:
        if len(sys.argv) == 5 and sys.argv[1] == "extract":
            extract_verified(*sys.argv[2:])
        elif len(sys.argv) == 4 and sys.argv[1] == "install":
            install_payload(*sys.argv[2:])
        else:
            raise ValueError("expected extract ARCHIVE DESTINATION SHA256 or install SOURCE DESTINATION")
    except (OSError, ValueError, tarfile.TarError) as error:
        sys.exit(str(error))
