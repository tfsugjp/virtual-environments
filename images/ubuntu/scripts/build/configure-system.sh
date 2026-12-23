#!/bin/bash -e
################################################################################
##  File: configure-system.sh
##  Desc: Post deployment system configuration actions
################################################################################

# Privileged commands must never search a runner-controlled path.
export PATH=/usr/sbin:/usr/bin:/sbin:/bin

validate_protected_parent() {
    # Open each ancestor without following links. A writable ancestor can
    # replace an otherwise protected file between inspection and use.
    /usr/bin/python3 -I - "$1" "$EUID" <<'PYTHON'
import os
import stat
import sys

path, owner = sys.argv[1], int(sys.argv[2])
if not os.path.isabs(path) or path.startswith("//") or path == "/" or os.path.normpath(path) != path:
    sys.exit(f"Expected a normalized absolute path: {path}")
flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
fd = os.open("/", flags)
try:
    for component in ["", *path.split("/")[1:-1]]:
        if component:
            child = os.open(component, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        info = os.fstat(fd)
        if not stat.S_ISDIR(info.st_mode) or info.st_uid not in (0, owner) or info.st_mode & 0o022:
            sys.exit(f"Unprotected ancestor of {path}: {component or '/'}")
        if sys.platform.startswith("linux") and "system.posix_acl_default" in os.listxattr(fd):
            sys.exit(f"Default ACL on protected ancestor of {path}: {component or '/'}")
finally:
    os.close(fd)
PYTHON
}

validate_protected_file() {
    local path=$1 attributes owner mode links
    validate_protected_parent "$path" || return 1
    if [[ ! -f "$path" || -L "$path" ]]; then
        echo "Invalid protected file: $path" >&2
        return 1
    fi
    attributes=$(stat -c '%u %a %h' -- "$path") || return 1
    read -r owner mode links <<< "$attributes"
    if [[ "$owner" != "$EUID" || ! "$mode" =~ ^[0-7]+$ || "$links" != 1 ]] ||
       (( (8#$mode & 06022) != 0 )); then
        echo "Unsafe protected file: $path" >&2
        return 1
    fi
}

validate_post_generation() {
    local directory=$1
    validate_protected_parent "$directory" || return 1
    [[ -d "$directory" && ! -L "$directory" ]] || {
        echo "Invalid post-generation directory: $directory" >&2
        return 1
    }
    /usr/bin/python3 -I - "$directory" "$EUID" <<'PYTHON'
import os
import re
import stat
import sys

root, owner = sys.argv[1], int(sys.argv[2])
flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
required = {"cleanup-logs.sh", "environment-variables.sh", "systemd-linger.sh"}
if sys.platform.startswith("linux"):
    with open("/proc/self/mountinfo", encoding="utf-8") as mounts:
        for line in mounts:
            mount = re.sub(r"[\\]([0-7]{3})", lambda match: chr(int(match[1], 8)), line.split()[4])
            if mount == root or mount.startswith(root + "/"):
                sys.exit(f"Mount in post-generation tree: {mount}")

def inspect(fd, path, device):
    info = os.fstat(fd)
    if info.st_uid != owner or info.st_mode & 0o022 or info.st_dev != device:
        sys.exit(f"Unprotected post-generation directory: {path}")
    if sys.platform.startswith("linux") and "system.posix_acl_default" in os.listxattr(fd):
        sys.exit(f"Default ACL on post-generation directory: {path}")
    names = set(os.listdir(fd))
    for name in names:
        entry = os.stat(name, dir_fd=fd, follow_symlinks=False)
        child_path = os.path.join(path, name)
        if entry.st_uid != owner or entry.st_dev != device or entry.st_mode & 0o022:
            sys.exit(f"Unprotected post-generation entry: {child_path}")
        if path == root and name in required and not stat.S_ISREG(entry.st_mode):
            sys.exit(f"Required post-generation entry is not a file: {child_path}")
        if stat.S_ISDIR(entry.st_mode):
            child = os.open(name, flags, dir_fd=fd)
            try:
                opened = os.fstat(child)
                if (opened.st_dev, opened.st_ino) != (entry.st_dev, entry.st_ino):
                    sys.exit(f"Post-generation directory changed: {child_path}")
                inspect(child, child_path, device)
            finally:
                os.close(child)
        elif not stat.S_ISREG(entry.st_mode) or entry.st_nlink != 1 or entry.st_mode & 0o6000:
            sys.exit(f"Unsafe post-generation entry: {child_path}")
    return names

fd = os.open(root, flags)
try:
    names = inspect(fd, root, os.fstat(fd).st_dev)
    if not required <= names:
        sys.exit(f"Missing post-generation scripts: {sorted(required - names)}")
finally:
    os.close(fd)
PYTHON
}

is_legacy_post_generation_pair() {
    [[ $1 == /imagegeneration/post-generation && $2 == /opt/post-generation ]]
}

validate_legacy_post_generation() {
    local directory=$1 action=$2
    validate_protected_parent "$directory" || return 1
    /usr/bin/python3 -I - "$directory" "$EUID" "$action" <<'PYTHON'
import os
import re
import stat
import sys

path, owner, action = sys.argv[1], int(sys.argv[2]), sys.argv[3]
group = 0 if owner == 0 else os.getegid()
required = {"cleanup-logs.sh", "environment-variables.sh", "systemd-linger.sh"}
acl_names = {"system.posix_acl_access", "system.posix_acl_default"}
if action not in ("inspect", "dispose"):
    sys.exit("Invalid legacy post-generation action")
if action == "dispose":
    parent = os.path.dirname(path)
    parent_info = os.lstat(parent)
    if (os.path.basename(path) != "previous" or not re.fullmatch(r"\.post-generation\.[A-Za-z0-9]{8}", os.path.basename(parent))
            or not stat.S_ISDIR(parent_info.st_mode) or parent_info.st_uid != owner
            or stat.S_IMODE(parent_info.st_mode) != 0o700):
        sys.exit("Legacy disposal requires a private post-generation stage")
with open("/proc/self/mountinfo", encoding="utf-8") as mounts:
    for line in mounts:
        fields = line.split()
        if len(fields) < 5:
            sys.exit("Invalid mount information")
        mount = re.sub(r"\\([0-7]{3})", lambda match: chr(int(match[1], 8)), fields[4])
        if mount == path or mount.startswith(path + "/"):
            sys.exit("Mount in legacy post-generation directory")

fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
try:
    info = os.fstat(fd)
    if (info.st_uid != owner or info.st_gid != group or stat.S_IMODE(info.st_mode) != 0o777
            or acl_names.intersection(os.listxattr(fd))):
        sys.exit("Unexpected legacy post-generation directory metadata")
    # Revoke directory writes only after it has been renamed into private staging.
    # No legacy file is opened, read, executed, or given additional permissions.
    if action == "dispose":
        os.fchmod(fd, 0o700)
    if set(os.listdir(fd)) != required:
        sys.exit("Unexpected legacy post-generation entries")
    entries = {}
    for name in required:
        entry = os.stat(name, dir_fd=fd, follow_symlinks=False)
        xattrs = os.listxattr(f"/proc/self/fd/{fd}/{name}", follow_symlinks=False)
        if (not stat.S_ISREG(entry.st_mode) or entry.st_uid != owner or entry.st_gid != group
                or entry.st_dev != info.st_dev or entry.st_nlink != 1
                or stat.S_IMODE(entry.st_mode) != 0o777 or acl_names.intersection(xattrs)):
            sys.exit(f"Unexpected legacy post-generation entry: {name}")
        entries[name] = (entry.st_dev, entry.st_ino)
    if action == "dispose":
        for name, identity in entries.items():
            entry = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if (entry.st_dev, entry.st_ino) != identity or entry.st_nlink != 1:
                sys.exit(f"Legacy post-generation entry changed: {name}")
            os.unlink(name, dir_fd=fd)
finally:
    os.close(fd)
if action == "dispose":
    current = os.lstat(path)
    if (current.st_dev, current.st_ino) != (info.st_dev, info.st_ino):
        sys.exit("Legacy post-generation directory changed")
    os.rmdir(path)
PYTHON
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
    local source=$1 destination=$2 temporary= published=false legacy=false
    if [[ "$source" == "$destination" || "$source" == "$destination/"* ||
          "$destination" == "$source/"* || "$source" == "/" || "$destination" == "/" ]]; then
        echo "Invalid post-generation paths" >&2
        return 1
    fi
    validate_protected_parent "$source" || return 1
    validate_protected_parent "$destination" || return 1
    if [[ -e "$destination" || -L "$destination" ]]; then
        if is_legacy_post_generation_pair "$source" "$destination" &&
           [[ -d "$destination" && ! -L "$destination" && $(stat -c '%a' -- "$destination") == 777 ]]; then
            validate_legacy_post_generation "$destination" inspect || return 1
            legacy=true
        else
            validate_post_generation "$destination" || return 1
        fi
    fi
    if [[ ! -e "$source" && ! -L "$source" ]]; then
        validate_post_generation "$destination" || return 1
        return 0
    fi
    validate_post_generation "$source" || return 1
    # Only copy a verified, protected source into a private staging directory.
    temporary=$(mktemp -d "${destination%/*}/.post-generation.XXXXXXXX") || return 1
    cleanup_stage() {
        if [[ "$published" != true && ( -e "$temporary/previous" || -L "$temporary/previous" ) ]]; then
            if [[ -e "$destination" || -L "$destination" ]] ||
               ! mv -T -n -- "$temporary/previous" "$destination" ||
               [[ -e "$temporary/previous" ]]; then
                echo "Could not restore $destination; retained $temporary/previous" >&2
                return 1
            fi
        elif [[ "$legacy" == true && ( -e "$temporary/previous" || -L "$temporary/previous" ) ]]; then
            if ! validate_legacy_post_generation "$temporary/previous" dispose; then
                echo "Could not safely dispose legacy directory; retained $temporary/previous" >&2
                return 1
            fi
        fi
        rm -rf -- "$temporary"
    }
    trap 'stage_status=$?; cleanup_stage || stage_status=1; exit "$stage_status"' EXIT
    cp -a "$source" "$temporary/incoming" || return 1
    validate_post_generation "$temporary/incoming" || return 1
    if [[ -d "$destination" && "$legacy" != true ]]; then
        cp -a "$destination" "$temporary/new" || return 1
        cp -a "$temporary/incoming/." "$temporary/new/" || return 1
    else
        mv "$temporary/incoming" "$temporary/new" || return 1
    fi
    validate_post_generation "$temporary/new" || return 1
    # Do not promote arbitrary input by recursively changing ownership.
    if [[ -d "$destination" ]]; then
        mv -T -- "$destination" "$temporary/previous" || return 1
    fi
    mv -T -n -- "$temporary/new" "$destination" || return 1
    if [[ -e "$temporary/new" || -L "$temporary/new" ]]; then
        echo "Post-generation destination already exists: $destination" >&2
        return 1
    fi
    published=true
    rm -rf -- "$source" || return 1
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
    if [[ ! "$gid" =~ ^[0-9]+$ || "$gid" -eq 0 || "$gid" -eq 65534 ]]; then
        echo "Invalid group record for $group" >&2
        return 1
    fi
    # Reject unexpected supplementary and primary members before granting access.
    IFS=, read -r -a group_members <<< "$members"
    for member in "${group_members[@]}"; do
        case "$member" in
            ""|root|gha-runner|agent|runner-toolcache-sync) ;;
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
                root|gha-runner|agent|runner-toolcache-sync) ;;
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

configure_toolcache_sync_user() {
    local group=runner-toolcache user=runner-toolcache-sync gid entry uid primary home shell groups passwd_entries name other_uid
    gid=$(getent group "$group" | cut -d: -f3) || return 1
    if [[ ! "$gid" =~ ^[0-9]+$ || "$gid" -eq 0 || "$gid" -eq 65534 ]]; then
        echo "Invalid group ID for $group" >&2
        return 1
    fi
    if entry=$(getent passwd "$user"); then
        :
    else
        local status=$?
        if [[ "$status" -ne 2 ]]; then
            echo "Cannot query user $user" >&2
            return 1
        fi
        useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin --gid "$group" "$user" || return 1
        entry=$(getent passwd "$user") || return 1
    fi
    IFS=: read -r name _ uid primary _ home shell <<< "$entry"
    if [[ "$name" != "$user" || ! "$uid" =~ ^[0-9]+$ || "$uid" -eq 0 || "$uid" -ge 1000 ||
          "$primary" != "$gid" || "$home" != /nonexistent || "$shell" != /usr/sbin/nologin ]]; then
        echo "Unsafe account configuration for $user" >&2
        return 1
    fi
    groups=$(id -G "$user") || return 1
    if [[ "$groups" != "$gid" ]]; then
        echo "Unexpected supplementary groups for $user" >&2
        return 1
    fi
    passwd_entries=$(getent passwd) || return 1
    while IFS=: read -r name _ other_uid _; do
        if [[ "$other_uid" == "$uid" && "$name" != "$user" ]]; then
            echo "User ID $uid is also used by $name" >&2
            return 1
        fi
    done <<< "$passwd_entries"
}

prepare_runner_toolcache() {
    local gid=$1 directory=${2:-/opt/runner-toolcache}
    case "$directory" in
        /opt/runner-toolcache|/opt/runner-actionarchivecache|/opt/runner-android-sdk|/opt/runner-vcpkg) ;;
        *) echo "Unexpected runner cache directory: $directory" >&2; return 1 ;;
    esac
    if [[ -L "$directory" ]]; then
        echo "Refusing a linked runner cache: $directory" >&2
        return 1
    elif [[ ! -e "$directory" ]]; then
        install -d -o root -g "$gid" -m 2770 -- "$directory" || return 1
    fi
    # Only inspect the directory itself. Its contents are controlled by runners.
    /usr/bin/python3 -I - "$directory" "$gid" <<'PYTHON'
import os
import stat
import sys

path, gid = sys.argv[1], int(sys.argv[2])
info = os.lstat(path)
if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_gid != gid or stat.S_IMODE(info.st_mode) != 0o2770:
    sys.exit(f"Unsafe runner toolcache directory: {path}")
if any(name in ("system.posix_acl_access", "system.posix_acl_default") for name in os.listxattr(path, follow_symlinks=False)):
    sys.exit(f"Unexpected ACL on runner toolcache directory: {path}")
PYTHON
}

set_runner_vcpkg_pointer() (
    local target=$1 pointer=/opt/runner-vcpkg-current previous stage
    if [[ ! "$target" =~ ^/opt/runner-vcpkg/[0-9a-f]{64}$ ]]; then
        echo "Unexpected vcpkg snapshot path: $target" >&2
        return 1
    fi
    # Read only the link itself. Its target is controlled by the runner group.
    if [[ -L "$pointer" ]]; then
        previous=$(readlink -- "$pointer") || return 1
        if [[ $(stat -c '%u' -- "$pointer") != 0 || ! "$previous" =~ ^/opt/runner-vcpkg/[0-9a-f]{64}$ ]]; then
            echo "Unexpected vcpkg pointer: $pointer" >&2
            return 1
        fi
    elif [[ -e "$pointer" ]]; then
        echo "Refusing to replace a non-symlink: $pointer" >&2
        return 1
    fi
    stage=$(mktemp -d /opt/.vcpkg-pointer.XXXXXXXX) || return 1
    trap 'rm -rf -- "$stage"' EXIT
    ln -s -- "$target" "$stage/current" || return 1
    mv -T -- "$stage/current" "$pointer"
)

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
# The caller must protect this installer and its parent before invoking it.
# Verify helpers before sourcing or executing them as root.
for helper in etc-environment.sh os.sh build-toolcache.sh check-opt-permissions.sh \
              check-build-toolcache.py sync-runner-toolcache.py; do
    validate_protected_file "$HELPER_SCRIPT_FOLDER/$helper" || exit 1
done
source "$HELPER_SCRIPT_FOLDER/etc-environment.sh"
source "$HELPER_SCRIPT_FOLDER/os.sh"

validate_protected_directory /opt
validate_protected_directory /usr
validate_protected_directory /usr/share
source "$HELPER_SCRIPT_FOLDER/build-toolcache.sh"
prepare_build_toolcache "$HELPER_SCRIPT_FOLDER"
validate_build_toolcache_stage "$HELPER_SCRIPT_FOLDER" "$IMAGE_FOLDER"
[[ -d "$IMAGE_FOLDER" && ! -L "$IMAGE_FOLDER" ]]
if [[ "$IMAGE_FOLDER" != /imagegeneration ]]; then
    validate_build_toolcache_stage "$HELPER_SCRIPT_FOLDER" /imagegeneration/post-generation
fi
validate_local_node_tools "$HELPER_SCRIPT_FOLDER"
stage_post_generation /imagegeneration/post-generation /opt/post-generation
toolcache_gid=$(configure_toolcache_group)
configure_toolcache_sync_user
prepare_runner_toolcache "$toolcache_gid"
/usr/sbin/runuser -u runner-toolcache-sync -- /usr/bin/python3 -I \
    "$HELPER_SCRIPT_FOLDER/sync-runner-toolcache.py" /opt/hostedtoolcache /opt/runner-toolcache

if [[ -L /opt/actionarchivecache || -e /opt/actionarchivecache ]]; then
    validate_build_toolcache_stage "$HELPER_SCRIPT_FOLDER" /opt/actionarchivecache
    prepare_runner_toolcache "$toolcache_gid" /opt/runner-actionarchivecache
    action_runtime=$(/usr/sbin/runuser -u runner-toolcache-sync -- /usr/bin/python3 -I \
        "$HELPER_SCRIPT_FOLDER/sync-runner-toolcache.py" /opt/actionarchivecache /opt/runner-actionarchivecache --layout snapshot)
    if [[ ! "$action_runtime" =~ ^/opt/runner-actionarchivecache/[0-9a-f]{64}$ ]]; then
        echo "Unexpected action cache snapshot: $action_runtime" >&2
        exit 1
    fi
    set_etc_environment_variable "ACTIONS_RUNNER_ACTION_ARCHIVE_CACHE" "$action_runtime"
fi

validate_build_toolcache_stage "$HELPER_SCRIPT_FOLDER" /usr/local/lib/android
if [[ -d /usr/local/lib/android/sdk ]]; then
    validate_build_toolcache_stage "$HELPER_SCRIPT_FOLDER" /usr/local/lib/android/sdk
    android_ndk=$(get_etc_environment_variable ANDROID_NDK)
    android_ndk_latest=$(get_etc_environment_variable ANDROID_NDK_LATEST_HOME)
    android_ndk_pattern='^(/usr/local/lib/android/sdk|/opt/runner-android-sdk/[0-9a-f]{64})/ndk/([0-9]+(\.[0-9]+)*)$'
    if [[ ! "$android_ndk" =~ $android_ndk_pattern ]]; then
        echo "Unexpected Android NDK path: $android_ndk" >&2
        exit 1
    fi
    android_ndk_version=${BASH_REMATCH[2]}
    if [[ ! "$android_ndk_latest" =~ $android_ndk_pattern ]]; then
        echo "Unexpected Android NDK path: $android_ndk_latest" >&2
        exit 1
    fi
    android_ndk_latest_version=${BASH_REMATCH[2]}
    prepare_runner_toolcache "$toolcache_gid" /opt/runner-android-sdk
    android_runtime=$(/usr/sbin/runuser -u runner-toolcache-sync -- /usr/bin/python3 -I \
        "$HELPER_SCRIPT_FOLDER/sync-runner-toolcache.py" /usr/local/lib/android/sdk /opt/runner-android-sdk --layout snapshot)
    if [[ ! "$android_runtime" =~ ^/opt/runner-android-sdk/[0-9a-f]{64}$ ]]; then
        echo "Unexpected Android runtime snapshot: $android_runtime" >&2
        exit 1
    fi
    set_etc_environment_variable "ANDROID_SDK_ROOT" "$android_runtime"
    set_etc_environment_variable "ANDROID_HOME" "$android_runtime"
    for name in ANDROID_NDK ANDROID_NDK_HOME ANDROID_NDK_ROOT; do
        set_etc_environment_variable "$name" "$android_runtime/ndk/$android_ndk_version"
    done
    set_etc_environment_variable "ANDROID_NDK_LATEST_HOME" "$android_runtime/ndk/$android_ndk_latest_version"
fi

validate_build_toolcache_stage "$HELPER_SCRIPT_FOLDER" /usr/local/share/vcpkg
if [[ -d /usr/local/share/vcpkg ]]; then
    vcpkg_identity_file=/usr/local/share/vcpkg/.vcpkg-build-id
    if [[ -L "$vcpkg_identity_file" || ! -f "$vcpkg_identity_file" ]]; then
        echo "Missing protected vcpkg build identity." >&2
        exit 1
    fi
    vcpkg_id=$(< "$vcpkg_identity_file")
    if [[ ! "$vcpkg_id" =~ ^[0-9a-f]{64}$ ]]; then
        echo "Invalid protected vcpkg build identity." >&2
        exit 1
    fi
    prepare_runner_toolcache "$toolcache_gid" /opt/runner-vcpkg
    vcpkg_runtime=$(/usr/sbin/runuser -u runner-toolcache-sync -- /usr/bin/python3 -I \
        "$HELPER_SCRIPT_FOLDER/sync-runner-toolcache.py" /usr/local/share/vcpkg /opt/runner-vcpkg \
        --layout snapshot --identity-file .vcpkg-build-id)
    if [[ "$vcpkg_runtime" != "/opt/runner-vcpkg/$vcpkg_id" ]]; then
        echo "Unexpected vcpkg runtime snapshot: $vcpkg_runtime" >&2
        exit 1
    fi
    set_runner_vcpkg_pointer "$vcpkg_runtime"
    set_etc_environment_variable "VCPKG_INSTALLATION_ROOT" "/opt/runner-vcpkg-current"
    set_etc_environment_variable "VCPKG_ROOT" "/opt/runner-vcpkg-current"
fi

chmod 755 -- "$IMAGE_FOLDER"

# Remove quotes around PATH
ENVPATH=$(grep '^PATH=' /etc/environment | head -n 1 | sed -z 's/^PATH=*//')
ENVPATH=${ENVPATH#"\""}
ENVPATH=${ENVPATH%"\""}
replace_etc_environment_variable "PATH" "${ENVPATH}"
echo "Updated PATH in /etc/environment."

# The local Node installation was validated above. Discard inherited settings.
node_path="/usr/sbin:/usr/bin:/sbin:/bin:$PROVISIONING_BIN"
if [[ -x "$PROVISIONING_BIN/yarn" ]]; then
    env -i HOME=/root PATH="$node_path" "$PROVISIONING_BIN/node" "$PROVISIONING_BIN/yarn" --cwd / cache clean
fi
if [[ -x "$PROVISIONING_BIN/npm" ]]; then
    env -i HOME=/root PATH="$node_path" "$PROVISIONING_BIN/node" "$PROVISIONING_BIN/npm" --prefix / cache clean --force
fi

if is_ubuntu24; then
# Prevent needrestart from restarting the provisioner service.
# Currently only happens on Ubuntu 24.04, so make it conditional for the time being
# as configuration is too different between Ubuntu versions.
    ensure_needrestart_setting /etc/needrestart/needrestart.conf
fi
