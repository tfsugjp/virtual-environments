#!/bin/bash -e
################################################################################
##  File: configure-system.sh
##  Desc: Post deployment system configuration actions
################################################################################

# Privileged commands must never search a runner-controlled path.
export PATH=/usr/sbin:/usr/bin:/sbin:/bin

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
ENVPATH=$(grep 'PATH=' /etc/environment | head -n 1 | sed -z 's/^PATH=*//')
ENVPATH=${ENVPATH#"\""}
ENVPATH=${ENVPATH%"\""}
replace_etc_environment_variable "PATH" "${ENVPATH}"
echo "Updated PATH in /etc/environment."

# The local Node installation was validated above. Discard inherited settings.
node_path=/usr/sbin:/usr/bin:/sbin:/bin
if [[ -x /usr/local/bin/yarn ]]; then
    env -i HOME=/root PATH="$node_path" /usr/local/bin/node /usr/local/bin/yarn --cwd / cache clean
fi
if [[ -x /usr/local/bin/npm ]]; then
    env -i HOME=/root PATH="$node_path" /usr/local/bin/node /usr/local/bin/npm --prefix / cache clean --force
fi

if is_ubuntu24; then
# Prevent needrestart from restarting the provisioner service.
# Currently only happens on Ubuntu 24.04, so make it conditional for the time being
# as configuration is too different between Ubuntu versions.
    ensure_needrestart_setting /etc/needrestart/needrestart.conf
fi
