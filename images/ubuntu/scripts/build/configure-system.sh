#!/bin/bash -e
################################################################################
##  File: configure-system.sh
##  Desc: Post deployment system configuration actions
################################################################################

validate_post_generation() {
    local directory=$1 invalid required
    [[ -d "$directory" && ! -L "$directory" ]] || {
        echo "Invalid post-generation directory: $directory" >&2
        return 1
    }
    invalid=$(find -P "$directory" \( ! -type d ! -type f -o -type f -links +1 \) -print -quit) || return 1
    if [[ -n "$invalid" ]]; then
        echo "Unsafe post-generation entry: $invalid" >&2
        return 1
    fi
    for required in cleanup-logs.sh environment-variables.sh systemd-linger.sh; do
        if [[ ! -f "$directory/$required" ]]; then
            echo "Missing post-generation script: $directory/$required" >&2
            return 1
        fi
    done
}

validate_protected_directory() {
    local directory=$1 unsafe
    [[ -d "$directory" && ! -L "$directory" ]] || {
        echo "Invalid protected directory: $directory" >&2
        return 1
    }
    unsafe=$(find -P "$directory" -maxdepth 0 \( ! -uid "$EUID" -o -perm -020 -o -perm -002 \) -print) || return 1
    if [[ -n "$unsafe" ]]; then
        echo "Protected directory has unsafe ownership or permissions: $directory" >&2
        return 1
    fi
}

stage_post_generation() (
    local source=$1 destination=$2 temporary= unsafe
    if [[ "$source" == "$destination" || "$source" == "/" || "$destination" == "/" ]]; then
        echo "Invalid post-generation paths" >&2
        return 1
    fi
    if [[ -e "$destination" || -L "$destination" ]]; then
        validate_post_generation "$destination" || return 1
        unsafe=$(find -P "$destination" \( ! -uid "$EUID" -o -perm -020 -o -perm -002 \) -print -quit) || return 1
        if [[ -n "$unsafe" ]]; then
            echo "Unsafe existing post-generation entry: $unsafe" >&2
            return 1
        fi
    fi
    if [[ ! -e "$source" && ! -L "$source" ]]; then
        validate_post_generation "$destination" || return 1
        return 0
    fi
    validate_post_generation "$source" || return 1
    # Copy into a private directory before changing permissions or replacing
    # the destination. A source symlink is copied as a link and then rejected.
    temporary=$(mktemp -d "${destination%/*}/.post-generation.XXXXXXXX") || return 1
    cleanup_stage() {
        if [[ -d "$temporary/previous" && ! -e "$destination" && ! -L "$destination" ]]; then
            mv "$temporary/previous" "$destination" || {
                echo "Could not restore $destination from $temporary/previous" >&2
                return 1
            }
        fi
        rm -rf "$temporary"
    }
    trap cleanup_stage EXIT
    cp -a "$source" "$temporary/incoming" || return 1
    validate_post_generation "$temporary/incoming" || return 1
    if [[ -d "$destination" ]]; then
        cp -a "$destination" "$temporary/new" || return 1
        cp -a "$temporary/incoming/." "$temporary/new/" || return 1
    else
        mv "$temporary/incoming" "$temporary/new" || return 1
    fi
    validate_post_generation "$temporary/new" || return 1
    # No other users can access the temporary directory.
    find -P "$temporary/new" \( -type d -o -type f \) -exec chown root:root {} + || return 1
    find -P "$temporary/new" \( -type d -o -type f \) -exec chmod u-s,g-s,go-w {} + || return 1
    if [[ -d "$destination" ]]; then
        mv "$destination" "$temporary/previous" || return 1
    fi
    mv "$temporary/new" "$destination" || return 1
    rm -rf "$source" || return 1
)

configure_toolcache_group() {
    local group=runner-toolcache entry gid members member user user_entry user_groups passwd_entries group_entries group_name group_gid status
    local -a group_members
    if entry=$(getent group "$group"); then
        :
    else
        status=$?
        if [[ "$status" != 2 ]]; then
            echo "Cannot query group $group" >&2
            return 1
        fi
        groupadd --system "$group" || return 1
        entry=$(getent group "$group") || return 1
    fi
    IFS=: read -r _ _ gid members <<< "$entry"
    if [[ ! "$gid" =~ ^[0-9]+$ ]]; then
        echo "Invalid group record for $group" >&2
        return 1
    fi
    # Reject unexpected supplementary and primary members before granting access.
    IFS=, read -r -a group_members <<< "$members"
    for member in "${group_members[@]}"; do
        case "$member" in
            ""|root|gha-runner|agent) ;;
            *) echo "Unexpected member of $group: $member" >&2; return 1 ;;
        esac
    done
    group_entries=$(getent group) || return 1
    while IFS=: read -r group_name _ group_gid _; do
        if [[ "$group_gid" == "$gid" && "$group_name" != "$group" ]]; then
            echo "Group ID $gid is also used by $group_name" >&2
            return 1
        fi
    done <<< "$group_entries"
    passwd_entries=$(getent passwd) || return 1
    while IFS=: read -r member _ _ primary_gid _; do
        if [[ "$primary_gid" == "$gid" ]]; then
            case "$member" in
                root|gha-runner|agent) ;;
                *) echo "Unexpected primary member of $group: $member" >&2; return 1 ;;
            esac
        fi
    done <<< "$passwd_entries"
    for user in gha-runner agent; do
        if user_entry=$(getent passwd "$user"); then
            user_groups=$(id -G "$user") || return 1
        else
            status=$?
            if [[ "$status" != 2 ]]; then
                echo "Cannot query user $user" >&2
                return 1
            fi
            echo "Warning: $user does not exist; rerun after creating the account." >&2
            continue
        fi
        if [[ " $user_groups " != *" $gid "* ]]; then
            usermod -a -G "$group" "$user" || return 1
        fi
    done
    printf '%s\n' "$gid"
}

apply_toolcache_permissions() {
    local directory=$1 uid=$2 gid=$3
    # Open entries relative to directory descriptors to avoid following symlinks.
    /usr/bin/python3 - "$directory" "$uid" "$gid" <<'PYTHON'
import os
import re
import stat
import sys

root, uid, gid = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
root_stat = os.stat(root, follow_symlinks=False)
if not stat.S_ISDIR(root_stat.st_mode):
    raise SystemExit(f"Tool cache must be a directory, not a symlink: {root}")

# Do not change mounted filesystems beneath the cache, including bind mounts.
mountinfo = "/proc/self/mountinfo"
if os.path.isfile(mountinfo):
    prefix = os.path.realpath(root).rstrip("/") + "/"
    with open(mountinfo, encoding="utf-8") as mounts:
        for line in mounts:
            mount = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), line.split()[4])
            if mount.startswith(prefix):
                raise SystemExit(f"Nested mount in tool cache: {mount}")

def onerror(error):
    raise error

def check_acl(fd, path):
    # chmod can widen the mask of a named POSIX ACL. Reject extended ACLs
    # before changing any ownership or permissions.
    if sys.platform.startswith("linux"):
        names = os.listxattr(fd)
        if any(name.startswith("system.") and "acl" in name for name in names):
            raise SystemExit(f"Extended ACL in tool cache: {path}")

def set_permissions(fd, directory, ruby=False):
    check_acl(fd, "opened tool cache entry")
    info = os.fstat(fd)
    mode = stat.S_IMODE(info.st_mode)
    mode &= ~(stat.S_ISUID | stat.S_ISGID | stat.S_IWOTH)
    mode |= stat.S_IRGRP | stat.S_IWGRP
    if directory:
        mode |= stat.S_IXGRP | stat.S_ISGID
        if ruby:
            # Ruby 4 requires sticky directories in the tool cache.
            mode |= stat.S_ISVTX
    elif mode & 0o111:
        mode |= stat.S_IXGRP
    if (info.st_uid, info.st_gid) != (uid, gid):
        os.fchown(fd, uid, gid)
    if stat.S_IMODE(os.fstat(fd).st_mode) != mode:
        os.fchmod(fd, mode)

# Hard links are safe to update only when all their names are inside the cache.
links = {}
for path, dirs, files, fd in os.fwalk(root, topdown=True, onerror=onerror, follow_symlinks=False):
    current = os.fstat(fd)
    if current.st_dev != root_stat.st_dev:
        raise SystemExit(f"Unexpected filesystem in tool cache: {path}")
    check_acl(fd, path)
    for name in list(dirs) + files:
        info = os.stat(name, dir_fd=fd, follow_symlinks=False)
        if stat.S_ISLNK(info.st_mode):
            continue
        if info.st_dev != root_stat.st_dev:
            raise SystemExit(f"Unexpected filesystem in tool cache: {path}/{name}")
        if stat.S_ISDIR(info.st_mode):
            continue
        if not stat.S_ISREG(info.st_mode):
            raise SystemExit(f"Unsafe tool cache entry: {path}/{name}")
        child = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        try:
            actual = os.fstat(child)
            if (actual.st_dev, actual.st_ino) != (info.st_dev, info.st_ino):
                raise SystemExit(f"Tool cache entry changed: {path}/{name}")
            check_acl(child, f"{path}/{name}")
        finally:
            os.close(child)
        if info.st_nlink > 1:
            key = (info.st_dev, info.st_ino)
            count, expected = links.get(key, (0, info.st_nlink))
            if expected != info.st_nlink:
                raise SystemExit(f"Tool cache link count changed: {path}/{name}")
            links[key] = (count + 1, expected)
if any(count != expected for count, expected in links.values()):
    raise SystemExit("Tool cache contains hard links to files outside the cache")

for path, dirs, files, fd in os.fwalk(root, topdown=True, onerror=onerror, follow_symlinks=False):
    current = os.fstat(fd)
    if current.st_dev != root_stat.st_dev:
        raise SystemExit(f"Unexpected filesystem in tool cache: {path}")
    for name in list(dirs) + files:
        info = os.stat(name, dir_fd=fd, follow_symlinks=False)
        if stat.S_ISLNK(info.st_mode):
            if name in dirs:
                dirs.remove(name)
            continue
        if info.st_dev != root_stat.st_dev:
            raise SystemExit(f"Unexpected filesystem in tool cache: {path}/{name}")
        if stat.S_ISDIR(info.st_mode):
            continue
        key = (info.st_dev, info.st_ino)
        expected = links.get(key, (1, 1))[1]
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != expected:
            raise SystemExit(f"Unsafe tool cache entry: {path}/{name}")
        child = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        try:
            actual = os.fstat(child)
            if (actual.st_dev, actual.st_ino, actual.st_nlink) != (info.st_dev, info.st_ino, expected):
                raise SystemExit(f"Tool cache entry changed: {path}/{name}")
            set_permissions(child, False)
        finally:
            os.close(child)
    relative = os.path.relpath(path, root)
    set_permissions(fd, True, relative.split(os.sep)[0] == "Ruby")
PYTHON
}

ensure_needrestart_setting() {
    local config=$1
    if ! grep -Eq '^[[:space:]]*qr\(\^runner-provisioner\)[[:space:]]*=>[[:space:]]*0,' "$config"; then
        if ! grep -Eq '^[[:space:]]*};' "$config"; then
            echo "Cannot locate the needrestart configuration block: $config" >&2
            return 1
        fi
        sed -i '/^[[:space:]]*};/i\
    qr(^runner-provisioner) => 0,
' "$config"
    fi
}

# Allow isolated tests to source the functions without configuring the host.
if [[ "${BASH_SOURCE[0]}" != "$0" ]]; then
    return
fi

if [[ "$EUID" -ne 0 ]]; then
    echo "System configuration requires root." >&2
    exit 1
fi

HELPER_SCRIPT_FOLDER="${HELPER_SCRIPT_FOLDER:-${HELPER_SCRIPTS:-}}"
if [[ -z "$HELPER_SCRIPT_FOLDER" ]]; then
    echo "HELPER_SCRIPT_FOLDER or HELPER_SCRIPTS must be set" >&2
    exit 1
fi
source "$HELPER_SCRIPT_FOLDER/etc-environment.sh"
source "$HELPER_SCRIPT_FOLDER/os.sh"

validate_protected_directory /opt
stage_post_generation /imagegeneration/post-generation /opt/post-generation
toolcache_gid=$(configure_toolcache_group)
apply_toolcache_permissions /opt/hostedtoolcache 0 "$toolcache_gid"

chmod 755 $IMAGE_FOLDER

# Remove quotes around PATH
ENVPATH=$(grep 'PATH=' /etc/environment | head -n 1 | sed -z 's/^PATH=*//')
ENVPATH=${ENVPATH#"\""}
ENVPATH=${ENVPATH%"\""}
replace_etc_environment_variable "PATH" "${ENVPATH}"
echo "Updated /etc/environment: $(cat /etc/environment)"

# Clean yarn and npm cache
if yarn --version > /dev/null; then
    yarn cache clean
fi

if npm --version; then
    npm cache clean --force
fi

if is_ubuntu24; then
# Prevent needrestart from restarting the provisioner service.
# Currently only happens on Ubuntu 24.04, so make it conditional for the time being
# as configuration is too different between Ubuntu versions.
    ensure_needrestart_setting /etc/needrestart/needrestart.conf
fi
