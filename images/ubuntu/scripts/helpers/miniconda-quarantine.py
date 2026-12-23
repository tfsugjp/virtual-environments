#!/usr/bin/python3
"""Quarantine only a recorded Miniconda package cache before validating the prefix."""

from contextlib import contextmanager
import ctypes
import fcntl
import hashlib
import hmac
import importlib.util
import json
import os
import re
import stat
import struct
import subprocess
import sys
import uuid


BASE = "/opt/runner-provisioning"
ROOT_UID = 0
STATE = ".miniconda-state"
PREFIX = "miniconda"
CACHE = "pkgs"
FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


class MovedValidationError(ValueError):
    """The rename finished, but its resulting tree could not be validated."""


def load_protection():
    directory = os.path.dirname(os.path.abspath(__file__))
    path = os.path.join(directory, "repair-protected-directories.py")
    checker = os.path.join(directory, "check-build-toolcache.py")
    for protected in (__file__, path):
        subprocess.run(["/usr/bin/python3", "-I", "-B", checker, "--protected-file", protected], check=True)
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("protected_directories", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def fingerprint(info):
    return dict(zip(("device", "inode", "mode", "uid", "gid", "nlink", "size", "mtime_ns", "ctime_ns", "rdev"),
                    (info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid, info.st_nlink,
                     info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_rdev)))


FIELDS = ("device", "inode", "mode", "uid", "gid", "nlink", "size", "mtime_ns", "ctime_ns", "rdev")


def add_row(digest, relative, info, link):
    fields = ",".join(str(info[field]) for field in FIELDS).encode("ascii")
    for value in (relative, fields, link):
        digest.update(struct.pack(">Q", len(value)))
        digest.update(value)


def display_info(info):
    return {"dev": info["device"], "inode": info["inode"], "ctime_ns": info["ctime_ns"],
            "uid": info["uid"], "gid": info["gid"], "mode": oct(info["mode"])}


def identity(pair):
    return hashlib.sha256(json.dumps(pair, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def rename_no_replace(source_fd, source, destination_fd, destination):
    libc = ctypes.CDLL(None, use_errno=True)
    try:
        rename = libc.renameat2
    except AttributeError as error:
        raise ValueError("renameat2 is required") from error
    rename.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    rename.restype = ctypes.c_int
    if rename(source_fd, os.fsencode(source), destination_fd, os.fsencode(destination), 1):
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))


def exists(fd, name):
    try:
        os.stat(name, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return False
    return True


def read_record(fd, name):
    if not exists(fd, name):
        return None
    record = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=fd)
    with os.fdopen(record, encoding="utf-8") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != ROOT_UID or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > 8192):
            raise ValueError("Unsafe Miniconda record: " + name)
        data = json.load(stream)
    if not isinstance(data, dict) or data.get("version") != 1:
        raise ValueError("Invalid Miniconda record: " + name)
    return data


def write_record(fd, name, data):
    temporary = "." + uuid.uuid4().hex + ".tmp"
    record = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                     0o600, dir_fd=fd)
    try:
        with os.fdopen(record, "w", encoding="utf-8") as stream:
            json.dump({"version": 1, **data}, stream, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, name, src_dir_fd=fd, dst_dir_fd=fd)
        os.fsync(fd)
    finally:
        try:
            os.unlink(temporary, dir_fd=fd)
        except FileNotFoundError:
            # The temporary file has normally been moved into place by os.replace.
            pass


class MinicondaTransaction:
    def __init__(self, base, protection):
        self.base = base
        self.protection = protection

    def no_mounts(self, path):
        for mount in self.protection.read_mount_points():
            if mount == path or mount.startswith(path + "/"):
                raise ValueError("Mount in Miniconda path: " + mount)

    @contextmanager
    def directory(self, parent, name, path, private=False):
        fd = os.open(name, FLAGS, dir_fd=parent)
        try:
            info = self.protection.inspect_directory(fd, path)
            current = os.stat(name, dir_fd=parent, follow_symlinks=False)
            if (info.st_dev, info.st_ino) != (current.st_dev, current.st_ino):
                raise ValueError("Changed Miniconda directory: " + path)
            if private and stat.S_IMODE(info.st_mode) != 0o700:
                raise ValueError("Miniconda state must have mode 0700: " + path)
            yield fd
        finally:
            os.close(fd)

    @contextmanager
    def state(self, base_fd):
        path = self.base + "/" + STATE
        self.no_mounts(path)
        try:
            os.mkdir(STATE, 0o700, dir_fd=base_fd)
            os.fsync(base_fd)
        except FileExistsError:
            # The existing directory is validated below before it is used.
            pass
        with self.directory(base_fd, STATE, path, private=True) as fd:
            fcntl.flock(fd, fcntl.LOCK_EX)
            try:
                self.no_mounts(path)
                yield fd
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)

    @contextmanager
    def quarantine(self, state_fd):
        name = "quarantine"
        path = self.base + "/" + STATE + "/" + name
        try:
            os.mkdir(name, 0o700, dir_fd=state_fd)
            os.fsync(state_fd)
        except FileExistsError:
            # The existing directory is validated below before it is used.
            pass
        with self.directory(state_fd, name, path, private=True) as fd:
            yield fd

    def scan(self, root_fd, path, relative=b"", overrides=None, skip_cache=False):
        """Hash a no-follow, parent-first metadata walk. Never open file contents."""
        self.no_mounts(path)
        hashes = {name: hashlib.sha256() for name in ("prefix_all", "prefix_without_pkgs", "pkgs")}
        root = fingerprint(os.fstat(root_fd))
        device = root["device"]
        overrides = overrides or {}
        hardlinks = {}

        def directory_acl(fd):
            if "system.posix_acl_default" in os.listxattr(fd):
                raise ValueError("Default ACL on Miniconda directory: " + path)

        def row(rel, info, link=b""):
            if info["device"] != device:
                raise ValueError("Filesystem boundary in Miniconda tree: " + path)
            mode = info["mode"]
            in_cache = rel == b"pkgs" or rel.startswith(b"pkgs/")
            if stat.S_ISLNK(mode):
                if info["uid"] != ROOT_UID or info["nlink"] != 1:
                    raise ValueError("Unsafe Miniconda symlink: " + path)
            elif stat.S_ISDIR(mode) or stat.S_ISREG(mode):
                if info["uid"] != ROOT_UID or mode & 0o022:
                    raise ValueError("Unsafe Miniconda ownership or mode: " + path)
                if stat.S_ISREG(mode):
                    if mode & (stat.S_ISUID | stat.S_ISGID):
                        raise ValueError("Set-ID file in Miniconda tree: " + path)
                    if info["nlink"] > 1:
                        key = (info["device"], info["inode"])
                        previous = hardlinks.get(key)
                        if previous is None:
                            hardlinks[key] = (1, info, in_cache)
                        else:
                            count, expected, category = previous
                            if expected != info or category != in_cache:
                                raise ValueError("Changed or cross-boundary Miniconda hardlink: " + path)
                            hardlinks[key] = (count + 1, expected, category)
            else:
                raise ValueError("Unsupported Miniconda entry: " + path)
            info = overrides.get(rel, info)
            add_row(hashes["prefix_all"], rel, info, link)
            add_row(hashes["pkgs" if in_cache else "prefix_without_pkgs"], rel, info, link)

        def entries(fd):
            return iter(sorted(os.listdir(fd), key=os.fsencode))

        row(relative, root)
        directory_acl(root_fd)
        stack = [(root_fd, relative, root, entries(root_fd), None)]
        try:
            while stack:
                fd, rel, initial, names, parent_name = stack[-1]
                name = next(names, None)
                if name is None:
                    if fingerprint(os.fstat(fd)) != initial:
                        raise ValueError("Miniconda directory changed during scan: " + path)
                    stack.pop()
                    if parent_name is not None:
                        parent_fd, child_name = parent_name
                        os.close(fd)
                        if fingerprint(os.stat(child_name, dir_fd=parent_fd, follow_symlinks=False)) != initial:
                            raise ValueError("Miniconda directory changed during scan: " + path)
                    continue
                if skip_cache and not rel and name == CACHE:
                    continue
                child = (rel + b"/" if rel else b"") + os.fsencode(name)
                info = os.stat(name, dir_fd=fd, follow_symlinks=False)
                current = fingerprint(info)
                if stat.S_ISDIR(info.st_mode):
                    child_fd = os.open(name, FLAGS, dir_fd=fd)
                    try:
                        if fingerprint(os.fstat(child_fd)) != current:
                            raise ValueError("Miniconda directory changed during scan: " + path)
                        row(child, current)
                        directory_acl(child_fd)
                        child_names = entries(child_fd)
                    except BaseException:
                        os.close(child_fd)
                        raise
                    stack.append((child_fd, child, current, child_names, (fd, name)))
                else:
                    link = os.fsencode(os.readlink(name, dir_fd=fd)) if stat.S_ISLNK(info.st_mode) else b""
                    row(child, current, link)
                    if fingerprint(os.stat(name, dir_fd=fd, follow_symlinks=False)) != current:
                        raise ValueError("Miniconda entry changed during scan: " + path)
        finally:
            for fd, _, _, _, parent_name in reversed(stack):
                if parent_name is not None:
                    os.close(fd)
        if any(count != info["nlink"] for count, info, _ in hardlinks.values()):
            raise ValueError("Hardlink to a file outside the Miniconda tree: " + path)
        self.no_mounts(path)
        return root, {name: digest.hexdigest() for name, digest in hashes.items()}

    def prefix_pair(self, base_fd, require_cache):
        path = self.base + "/" + PREFIX
        self.no_mounts(path)
        with self.directory(base_fd, PREFIX, path) as prefix:
            prefix_info, hashes = self.scan(prefix, path)
            if fingerprint(os.stat(PREFIX, dir_fd=base_fd, follow_symlinks=False)) != prefix_info:
                raise ValueError("Miniconda prefix changed during scan")
            if exists(prefix, CACHE):
                with self.directory(prefix, CACHE, path + "/" + CACHE) as cache:
                    cache_info = fingerprint(os.fstat(cache))
                if cache_info["device"] != prefix_info["device"]:
                    raise ValueError("Miniconda cache must share the prefix filesystem")
            else:
                cache_info = None
            if prefix_info["device"] != os.fstat(base_fd).st_dev or (require_cache and cache_info is None):
                raise ValueError("Miniconda prefix or cache is unavailable on the provisioning filesystem")
            if fingerprint(os.fstat(prefix)) != prefix_info:
                raise ValueError("Miniconda prefix changed during scan")
            return {"prefix": prefix_info, "cache": cache_info, "snapshot": hashes}

    def pair(self, base_fd):
        return self.prefix_pair(base_fd, require_cache=True)

    def bootstrap_pair(self, base_fd):
        return self.prefix_pair(base_fd, require_cache=False)

    def authorize(self, base_fd, state_fd, prefix_all, pkgs, device, inode):
        pair = self.pair(base_fd)
        if (not re.fullmatch(r"[0-9a-f]{64}", prefix_all) or not re.fullmatch(r"[0-9a-f]{64}", pkgs)
                or not re.fullmatch(r"[0-9]+", device) or not re.fullmatch(r"[0-9]+", inode)
                or not hmac.compare_digest(pair["snapshot"]["prefix_all"], prefix_all)
                or not hmac.compare_digest(pair["snapshot"]["pkgs"], pkgs)
                or pair["cache"]["device"] != int(device) or pair["cache"]["inode"] != int(inode)):
            raise ValueError("Miniconda adoption identity does not match")
        if read_record(state_fd, "transaction.json") or read_record(state_fd, "adoption.json"):
            raise ValueError("Miniconda adoption or transaction already recorded")
        write_record(state_fd, "adoption.json", {"identity": identity(pair), "pair": pair})

    @staticmethod
    def verify_root_change(old, new, prefix=False, restoring=False):
        allowed = {"ctime_ns"}
        if prefix:
            allowed.update(("mtime_ns", "size", "nlink"))
            links = (old["nlink"], old["nlink"] + (1 if restoring else -1))
            if new["nlink"] not in links or (new["size"] < old["size"] if restoring else new["size"] > old["size"]):
                raise ValueError("Miniconda directory changed unexpectedly")
        if any(new[field] != old[field] for field in FIELDS if field not in allowed):
            raise ValueError("Miniconda directory changed unexpectedly")

    def locations(self, base_fd, quarantine_fd, token):
        path = self.base + "/" + PREFIX
        self.no_mounts(path)
        with self.directory(base_fd, PREFIX, path) as prefix:
            return exists(prefix, CACHE), exists(quarantine_fd, token)

    def sync_move(self, base_fd, quarantine_fd):
        path = self.base + "/" + PREFIX
        with self.directory(base_fd, PREFIX, path) as prefix:
            os.fsync(prefix)
            os.fsync(quarantine_fd)

    def verify_moved(self, base_fd, quarantine_fd, token, before, expected=None):
        if self.locations(base_fd, quarantine_fd, token) != (False, True):
            raise ValueError("Ambiguous Miniconda quarantine location")
        path = self.base + "/" + PREFIX
        with self.directory(base_fd, PREFIX, path) as prefix:
            p, hashes = self.scan(prefix, path, overrides={b"": before["prefix"]})
            if hashes["prefix_all"] != before["snapshot"]["prefix_without_pkgs"]:
                raise ValueError("Miniconda prefix changed during quarantine")
            if fingerprint(os.stat(PREFIX, dir_fd=base_fd, follow_symlinks=False)) != p:
                raise ValueError("Miniconda prefix changed during quarantine")
        cache_path = self.base + "/" + STATE + "/quarantine/" + token
        with self.directory(quarantine_fd, token, cache_path) as cache:
            c, hashes = self.scan(cache, cache_path, relative=b"pkgs", overrides={b"pkgs": before["cache"]})
            if hashes["pkgs"] != before["snapshot"]["pkgs"]:
                raise ValueError("Miniconda quarantine contents changed")
            if fingerprint(os.stat(token, dir_fd=quarantine_fd, follow_symlinks=False)) != c:
                raise ValueError("Miniconda quarantine changed during scan")
        self.verify_root_change(before["prefix"], p, prefix=True)
        self.verify_root_change(before["cache"], c)
        actual = {"prefix": p, "cache": c}
        if expected is not None and actual != expected:
            raise ValueError("Miniconda transaction identity changed")
        return actual

    def validate_move(self, base_fd, quarantine_fd, token, before, expected=None):
        try:
            return self.verify_moved(base_fd, quarantine_fd, token, before, expected)
        except (OSError, ValueError) as error:
            raise MovedValidationError("Quarantined Miniconda failed validation") from error

    def move(self, base_fd, quarantine_fd, token, before):
        locations = self.locations(base_fd, quarantine_fd, token)
        if locations == (False, True):
            after = self.validate_move(base_fd, quarantine_fd, token, before)
            self.sync_move(base_fd, quarantine_fd)
            return after
        if locations != (True, False) or self.pair(base_fd) != before:
            raise ValueError("Miniconda identity changed before quarantine")
        path = self.base + "/" + PREFIX
        with self.directory(base_fd, PREFIX, path) as prefix:
            with self.directory(prefix, CACHE, path + "/" + CACHE) as cache:
                if (fingerprint(os.fstat(prefix)) != before["prefix"]
                        or fingerprint(os.fstat(cache)) != before["cache"]
                        or fingerprint(os.stat(CACHE, dir_fd=prefix, follow_symlinks=False)) != before["cache"]):
                    raise ValueError("Miniconda identity changed before quarantine")
                rename_no_replace(prefix, CACHE, quarantine_fd, token)
        self.sync_move(base_fd, quarantine_fd)
        return self.validate_move(base_fd, quarantine_fd, token, before)

    @staticmethod
    def same_directory(old, new):
        return all(old[field] == new[field] for field in ("device", "inode", "mode", "uid", "gid", "rdev"))

    def review_identity(self, base_fd, quarantine_fd, token, before, recorded=None):
        """Locate the same protected directory without trusting or executing its contents."""
        locations = self.locations(base_fd, quarantine_fd, token)
        if locations not in ((False, True), (True, False)):
            raise ValueError("Ambiguous Miniconda review location")
        path = self.base + "/" + PREFIX
        with self.directory(base_fd, PREFIX, path) as prefix:
            p, hashes = self.scan(prefix, path, overrides={b"": before["prefix"]}, skip_cache=True)
            self.verify_root_change(before["prefix"], p, prefix=True)
            if hashes["prefix_all"] != before["snapshot"]["prefix_without_pkgs"]:
                raise ValueError("Unrelated Miniconda prefix contents changed")
            if fingerprint(os.stat(PREFIX, dir_fd=base_fd, follow_symlinks=False)) != p:
                raise ValueError("Miniconda prefix changed during review")
            if locations == (True, False):
                with self.directory(prefix, CACHE, path + "/" + CACHE) as cache:
                    c = fingerprint(os.fstat(cache))
                    if fingerprint(os.stat(CACHE, dir_fd=prefix, follow_symlinks=False)) != c:
                        raise ValueError("Miniconda cache changed during review")
            else:
                cache_path = self.base + "/" + STATE + "/quarantine/" + token
                with self.directory(quarantine_fd, token, cache_path) as cache:
                    c = fingerprint(os.fstat(cache))
                    if fingerprint(os.stat(token, dir_fd=quarantine_fd, follow_symlinks=False)) != c:
                        raise ValueError("Miniconda quarantine changed during review")
        if (self.locations(base_fd, quarantine_fd, token) != locations
                or not self.same_directory(before["cache"], c)
                or (recorded is not None and not self.same_directory(recorded, c))):
            raise ValueError("Miniconda cache directory identity changed")
        return locations, c

    def review_restore(self, base_fd, state_fd, quarantine_fd, record):
        token, before = record["token"], record["before"]
        locations, current = self.review_identity(base_fd, quarantine_fd, token, before, record["review"]["cache"])
        if locations == (False, True):
            path = self.base + "/" + PREFIX
            cache_path = self.base + "/" + STATE + "/quarantine/" + token
            self.no_mounts(cache_path)
            with self.directory(base_fd, PREFIX, path) as prefix:
                with self.directory(quarantine_fd, token, cache_path) as cache:
                    if (exists(prefix, CACHE)
                            or not self.same_directory(current, fingerprint(os.fstat(cache)))
                            or not self.same_directory(current, fingerprint(os.stat(
                                token, dir_fd=quarantine_fd, follow_symlinks=False)))):
                        raise ValueError("Miniconda review location changed")
                    rename_no_replace(quarantine_fd, token, prefix, CACHE)
        self.sync_move(base_fd, quarantine_fd)
        locations, _ = self.review_identity(base_fd, quarantine_fd, token, before, record["review"]["cache"])
        if locations != (True, False):
            raise ValueError("Miniconda review restore did not complete")
        write_record(state_fd, "transaction.json", {**record, "phase": "review-required"})

    def begin_review(self, base_fd, state_fd, quarantine_fd, record, allow_original=False):
        token, before = record["token"], record["before"]
        try:
            locations, cache = self.review_identity(base_fd, quarantine_fd, token, before)
            if locations != (False, True) and not (allow_original and locations == (True, False)):
                raise ValueError("Miniconda cache is not in quarantine")
        except (OSError, ValueError) as error:
            write_record(state_fd, "transaction.json",
                         {**record, "phase": "review-required", "reason": "location-prefix-or-identity-mismatch"})
            raise ValueError("Miniconda requires review; data retained") from error
        observed = None
        try:
            if locations == (False, True):
                cache_path = self.base + "/" + STATE + "/quarantine/" + token
                with self.directory(quarantine_fd, token, cache_path) as fd:
                    _, hashes = self.scan(fd, cache_path, relative=b"pkgs", overrides={b"pkgs": before["cache"]})
                    observed = hashes["pkgs"]
            else:
                prefix_path = self.base + "/" + PREFIX
                with self.directory(base_fd, PREFIX, prefix_path) as prefix:
                    with self.directory(prefix, CACHE, prefix_path + "/" + CACHE) as fd:
                        _, hashes = self.scan(fd, prefix_path + "/" + CACHE, relative=b"pkgs",
                                              overrides={b"pkgs": before["cache"]})
                        observed = hashes["pkgs"]
        except (OSError, ValueError):
            # A failed scan still requires restoring the cache for review.
            pass
        reason = ("cache-scan-unavailable" if observed is None else
                  "cache-contents-changed" if observed != before["snapshot"]["pkgs"] else
                  "cache-root-metadata-changed")
        record = {**record, "phase": "review-restoring",
                  "review": {"cache": cache, "observed_pkgs": observed, "reason": reason}}
        write_record(state_fd, "transaction.json", record)
        self.review_restore(base_fd, state_fd, quarantine_fd, record)
        raise ValueError("Miniconda cache restored; review required")

    def restore(self, base_fd, quarantine_fd, token, before, after):
        locations = self.locations(base_fd, quarantine_fd, token)
        path = self.base + "/" + PREFIX
        if locations == (False, True):
            self.validate_move(base_fd, quarantine_fd, token, before, after)
            with self.directory(base_fd, PREFIX, path) as prefix:
                rename_no_replace(quarantine_fd, token, prefix, CACHE)
        elif locations != (True, False):
            raise ValueError("Ambiguous Miniconda restore location")
        self.sync_move(base_fd, quarantine_fd)
        try:
            actual = self.pair(base_fd)
            self.verify_root_change(after["prefix"], actual["prefix"], prefix=True, restoring=True)
            self.verify_root_change(after["cache"], actual["cache"])
            with self.directory(base_fd, PREFIX, path) as prefix:
                _, hashes = self.scan(prefix, path, overrides={b"": before["prefix"], b"pkgs": before["cache"]})
            if hashes != before["snapshot"]:
                raise ValueError("Miniconda contents changed during restore")
        except (OSError, ValueError) as error:
            raise MovedValidationError("Restored Miniconda failed validation") from error

    def finish_restore(self, base_fd, state_fd, quarantine_fd, record):
        try:
            self.restore(base_fd, quarantine_fd, record["token"], record["before"], record["after"])
        except MovedValidationError:
            self.begin_review(base_fd, state_fd, quarantine_fd, record, allow_original=True)
            raise
        write_record(state_fd, "transaction.json", {**record, "phase": "restored"})

    def ensure(self, base_fd, state_fd, installer, bootstrap, check, lock_fd):
        record = read_record(state_fd, "transaction.json")
        if record is None:
            if not exists(base_fd, PREFIX):
                if not installer or read_record(state_fd, "adoption.json"):
                    raise ValueError("A fresh Miniconda installation requires an installer")
                record = {"kind": "fresh", "phase": "bootstrap", "token": uuid.uuid4().hex}
                write_record(state_fd, "transaction.json", record)
            else:
                self.no_mounts(self.base + "/" + PREFIX)
                with self.directory(base_fd, PREFIX, self.base + "/" + PREFIX):
                    pass
                if check(lock_fd):
                    return
                adoption = read_record(state_fd, "adoption.json")
                if not adoption:
                    raise ValueError("Existing Miniconda requires explicit recorded adoption")
                pair = self.pair(base_fd)
                requested = adoption.get("identity")
                if (not isinstance(requested, str) or adoption.get("pair") != pair
                        or not hmac.compare_digest(identity(pair), requested)):
                    raise ValueError("Miniconda adoption record does not match")
                record = {"kind": "adopted", "phase": "prepared", "token": uuid.uuid4().hex, "before": pair}
                write_record(state_fd, "transaction.json", record)
        token = record.get("token", "")
        if (not isinstance(token, str) or not re.fullmatch(r"[0-9a-f]{32}", token)
                or record.get("kind") not in ("fresh", "adopted")):
            raise ValueError("Invalid Miniconda transaction")
        phase = record.get("phase")
        if phase == "bootstrap":
            if exists(base_fd, PREFIX) or not installer:
                raise ValueError("Interrupted Miniconda bootstrap requires manual review")
            bootstrap(installer, lock_fd)
            before = self.bootstrap_pair(base_fd)
            phase = "prepared" if before["cache"] is not None else "no-cache"
            record = {**record, "phase": phase, "before": before}
            write_record(state_fd, "transaction.json", record)
        with self.quarantine(state_fd) as quarantine_fd:
            if os.fstat(quarantine_fd).st_dev != os.fstat(base_fd).st_dev:
                raise ValueError("Miniconda quarantine must share the prefix filesystem")
            if phase == "prepared":
                if self.pair(base_fd) != record["before"] or exists(quarantine_fd, token):
                    raise ValueError("Miniconda identity changed before move intent")
                record = {**record, "phase": "moving"}
                write_record(state_fd, "transaction.json", record)
                phase = "moving"
            if phase == "moving":
                try:
                    after = self.move(base_fd, quarantine_fd, token, record["before"])
                except MovedValidationError:
                    self.begin_review(base_fd, state_fd, quarantine_fd, record)
                    raise
                record = {**record, "phase": "quarantined", "after": after}
                write_record(state_fd, "transaction.json", record)
                phase = "quarantined"
            if phase == "no-cache":
                if self.bootstrap_pair(base_fd) != record["before"] or exists(quarantine_fd, token):
                    raise ValueError("Miniconda identity changed without a cache")
                if not check(lock_fd):
                    raise ValueError("Miniconda prefix failed validation; data retained")
                write_record(state_fd, "transaction.json",
                             {**record, "phase": "complete", "after": record["before"]})
                return
            if phase == "complete":
                expected = record["after"]["cache"]
                if expected is None:
                    if exists(quarantine_fd, token):
                        raise ValueError("Unexpected Miniconda quarantine")
                else:
                    path = self.base + "/" + STATE + "/quarantine/" + token
                    with self.directory(quarantine_fd, token, path) as cache:
                        if fingerprint(os.fstat(cache)) != expected:
                            raise ValueError("Miniconda quarantine identity changed")
                        _, hashes = self.scan(cache, path, relative=b"pkgs",
                                              overrides={b"pkgs": record["before"]["cache"]})
                        if hashes["pkgs"] != record["before"]["snapshot"]["pkgs"]:
                            raise ValueError("Miniconda quarantine contents changed")
                self.no_mounts(self.base + "/" + PREFIX)
                with self.directory(base_fd, PREFIX, self.base + "/" + PREFIX):
                    if not check(lock_fd):
                        raise ValueError("Miniconda prefix failed validation; data retained")
                return
            if phase == "quarantined":
                try:
                    self.validate_move(base_fd, quarantine_fd, token, record["before"], record["after"])
                except MovedValidationError:
                    self.begin_review(base_fd, state_fd, quarantine_fd, record)
                    raise
                try:
                    valid = check(lock_fd)
                except Exception as error:
                    record = {**record, "phase": "restoring"}
                    write_record(state_fd, "transaction.json", record)
                    self.finish_restore(base_fd, state_fd, quarantine_fd, record)
                    raise ValueError("Miniconda validation failed; cache restored") from error
                if valid:
                    write_record(state_fd, "transaction.json", {**record, "phase": "complete"})
                    return
                record = {**record, "phase": "restoring"}
                write_record(state_fd, "transaction.json", record)
                self.finish_restore(base_fd, state_fd, quarantine_fd, record)
                raise ValueError("Miniconda prefix failed validation; data retained")
            if phase == "restoring":
                self.finish_restore(base_fd, state_fd, quarantine_fd, record)
                raise ValueError("Miniconda validation failed; cache restored")
            if phase == "review-restoring":
                self.review_restore(base_fd, state_fd, quarantine_fd, record)
                raise ValueError("Miniconda cache restored; review required")
            raise ValueError("Miniconda transaction requires manual review: " + str(phase))


def main():
    if os.geteuid() != 0:
        raise ValueError("Miniconda maintenance requires root")
    os.umask(0o077)
    if len(sys.argv) < 2 or sys.argv[1] not in ("identity", "authorize", "ensure"):
        raise ValueError("Expected identity, authorize PREFIX_ALL PKGS DEV INODE, or ensure INSTALLER|-")
    action = sys.argv[1]
    if ((action == "identity" and len(sys.argv) != 2)
            or (action == "authorize" and len(sys.argv) != 6)
            or (action == "ensure" and len(sys.argv) != 3)):
        raise ValueError("Invalid Miniconda arguments")
    protection = load_protection()
    transaction = MinicondaTransaction(BASE, protection)
    with protection.open_directory(BASE) as (base_fd, _):
        if action == "identity":
            pair = transaction.pair(base_fd)
            metadata = {name: display_info(pair[name]) for name in ("prefix", "cache")}
            print(json.dumps({"identity": identity(pair), "pair": pair, "metadata": metadata}, sort_keys=True))
            return
        with transaction.state(base_fd) as state_fd:
            if action == "authorize":
                transaction.authorize(base_fd, state_fd, *sys.argv[2:])
                return
            installer = sys.argv[2]
            installer = None if installer == "-" else installer
            checker = os.path.join(os.path.dirname(os.path.abspath(__file__)), "check-build-toolcache.py")
            prefix = BASE + "/" + PREFIX

            def check(lock_fd):
                return subprocess.run(["/usr/bin/python3", "-I", checker, prefix],
                                      pass_fds=(lock_fd,), check=False).returncode == 0

            def bootstrap(path, lock_fd):
                subprocess.run(["/usr/bin/python3", "-I", checker, "--protected-file", path],
                               pass_fds=(lock_fd,), check=True)
                subprocess.run(["/usr/bin/bash", path, "-b", "-p", prefix], pass_fds=(lock_fd,),
                               env={"HOME": "/root", "CONDA_ALWAYS_COPY": "true",
                                    "PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8"},
                               umask=0o022, check=True)

            transaction.ensure(base_fd, state_fd, installer, bootstrap, check, state_fd)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        sys.exit("Miniconda maintenance failed: " + str(error))
