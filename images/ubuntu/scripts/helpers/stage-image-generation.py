#!/usr/bin/python3
"""Stage an uploaded image-generation tree into a new root-owned directory."""

import ctypes
import errno
import os
import re
import secrets
import shutil
import stat
import sys

DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
FILE = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK


def identity(info):
    return info.st_dev, info.st_ino


def snapshot(info):
    return identity(info), info.st_uid, info.st_mode, info.st_nlink, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def open_directory(path, protected=False):
    if not os.path.isabs(path) or path == "/" or os.path.normpath(path) != path:
        raise ValueError(f"Expected a normalized absolute directory: {path}")
    fd = os.open("/", DIRECTORY)
    try:
        for component in path.split("/")[1:]:
            if protected:
                info = os.fstat(fd)
                if info.st_uid != 0 or info.st_mode & 0o022:
                    raise ValueError(f"Unprotected destination ancestor: {path}")
            child = os.open(component, DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = child
        if protected:
            info = os.fstat(fd)
            if info.st_uid != 0 or info.st_mode & 0o022:
                raise ValueError(f"Unprotected destination directory: {path}")
        return fd
    except BaseException:
        os.close(fd)
        raise


def check_upload_mounts(source):
    with open("/proc/self/mountinfo", encoding="utf-8") as mounts:
        for line in mounts:
            mount = re.sub(r"[\\]([0-7]{3})", lambda match: chr(int(match[1], 8)), line.split()[4])
            if mount == source or mount.startswith(source + "/"):
                raise ValueError(f"Mount in upload directory: {mount}")


def copy_directory(source, destination, uid, device):
    initial = os.fstat(source)
    names = sorted(os.listdir(source))
    for name in names:
        info = os.stat(name, dir_fd=source, follow_symlinks=False)
        if info.st_uid != uid or info.st_dev != device:
            raise ValueError(f"Unexpected upload ownership or filesystem: {name}")
        if stat.S_ISDIR(info.st_mode):
            child = os.open(name, DIRECTORY, dir_fd=source)
            try:
                if snapshot(os.fstat(child)) != snapshot(info):
                    raise ValueError(f"Upload directory changed: {name}")
                os.mkdir(name, 0o700, dir_fd=destination)
                output = os.open(name, DIRECTORY, dir_fd=destination)
                try:
                    os.fchown(output, 0, 0)
                    copy_directory(child, output, uid, device)
                    os.fchmod(output, 0o755)
                finally:
                    os.close(output)
            finally:
                os.close(child)
        elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
            child = os.open(name, FILE, dir_fd=source)
            try:
                if snapshot(os.fstat(child)) != snapshot(info):
                    raise ValueError(f"Upload file changed: {name}")
                output = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                                 0o600, dir_fd=destination)
                try:
                    os.fchown(output, 0, 0)
                    with os.fdopen(os.dup(child), "rb") as reader, os.fdopen(os.dup(output), "wb") as writer:
                        shutil.copyfileobj(reader, writer)
                    if snapshot(os.fstat(child)) != snapshot(info):
                        raise ValueError(f"Upload file changed during copy: {name}")
                    os.fchmod(output, 0o755 if info.st_mode & 0o111 else 0o644)
                finally:
                    os.close(output)
            finally:
                os.close(child)
        else:
            raise ValueError(f"Links and special upload entries are not allowed: {name}")
        if snapshot(os.stat(name, dir_fd=source, follow_symlinks=False)) != snapshot(info):
            raise ValueError(f"Upload entry changed during copy: {name}")
    if snapshot(os.fstat(source)) != snapshot(initial) or sorted(os.listdir(source)) != names:
        raise ValueError("Upload directory changed during copy")


def publish_directory(parent, source_name, destination_name):
    # Linux renameat2 provides an atomic no-replace publication.
    libc = ctypes.CDLL(None, use_errno=True)
    try:
        rename = libc.renameat2
    except AttributeError as error:
        raise OSError(errno.ENOSYS, "renameat2 is required") from error
    rename.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    rename.restype = ctypes.c_int
    if rename(parent, os.fsencode(source_name), parent, os.fsencode(destination_name), 1) != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), destination_name)


def stage_image_generation(source, destination):
    if os.geteuid() != 0:
        raise ValueError("Staging requires root")
    if not os.path.isabs(destination) or os.path.normpath(destination) != destination or destination == "/":
        raise ValueError(f"Expected a normalized absolute destination: {destination}")
    if os.path.commonpath((source, destination)) in (source, destination):
        raise ValueError("Source and destination must be separate")
    parent_path, name = os.path.split(destination)
    # Destination ancestors are root-controlled. The upload is never modified.
    parent = os.open("/", DIRECTORY) if parent_path == "/" else open_directory(parent_path, protected=True)
    try:
        try:
            os.stat(name, dir_fd=parent, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            raise ValueError(f"Destination already exists: {destination}")
        upload = open_directory(source)
        try:
            check_upload_mounts(source)
            info = os.fstat(upload)
            stage = ".image-generation-" + secrets.token_hex(16)
            os.mkdir(stage, 0o700, dir_fd=parent)
            try:
                output = os.open(stage, DIRECTORY, dir_fd=parent)
                try:
                    os.fchown(output, 0, 0)
                    copy_directory(upload, output, info.st_uid, info.st_dev)
                    os.fchmod(output, 0o755)
                finally:
                    os.close(output)
                publish_directory(parent, stage, name)
                stage = None
            finally:
                if stage is not None:
                    shutil.rmtree(stage, dir_fd=parent)
        finally:
            os.close(upload)
    finally:
        os.close(parent)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("Usage: stage-image-generation.py SOURCE DESTINATION")
    try:
        stage_image_generation(sys.argv[1], sys.argv[2])
    except (OSError, ValueError) as error:
        sys.exit(f"Cannot stage image generation: {error}")
