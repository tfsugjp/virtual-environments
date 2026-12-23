#!/bin/bash
################################################################################
##  File: protected-tools.sh
##  Desc: Validate the directories used by privileged image provisioning
################################################################################

ensure_slim_protected_directory() {
    local directory=$1 owner mode
    case "$directory" in
        /opt|/opt/runner-provisioning|/opt/runner-provisioning/bin|/opt/runner-provisioning/lib|/opt/hostedtoolcache|/opt/actionarchivecache) ;;
        *) echo "Unexpected protected directory: $directory" >&2; return 1 ;;
    esac
    [[ "$EUID" == 0 ]] || { echo "Provisioning requires root" >&2; return 1; }
    [[ ! -L "$directory" ]] || { echo "Refusing a symlink: $directory" >&2; return 1; }
    if [[ ! -e "$directory" ]]; then
        /usr/bin/install -d -o root -g root -m 0755 -- "$directory" || return 1
    fi
    [[ -d "$directory" ]] || { echo "Not a directory: $directory" >&2; return 1; }
    owner=$(/usr/bin/stat -c '%u' -- "$directory") || return 1
    mode=$(/usr/bin/stat -c '%a' -- "$directory") || return 1
    [[ "$owner" == 0 && "$mode" =~ ^[0-7]+$ ]] && (( (8#$mode & 022) == 0 )) || {
        echo "Unsafe protected directory: $directory" >&2; return 1;
    }
}

validate_slim_protected_tree() {
    local directory=$1 unsafe link target
    case "$directory" in
        /opt/runner-provisioning|/opt/actionarchivecache) ;;
        *) [[ "$directory" =~ ^/opt/\.slim-action-cache\.[A-Za-z0-9]+/payload$ ]] || {
            echo "Unexpected protected tree: $directory" >&2; return 1;
        } ;;
    esac
    [[ -d "$directory" && ! -L "$directory" ]] || return 1
    unsafe=$(/usr/bin/find -P "$directory" \( -type f -o -type d \) \( ! -user root -o -perm /022 \) -print -quit) || return 1
    [[ -z "$unsafe" ]] || { echo "Unsafe protected entry: $unsafe" >&2; return 1; }
    unsafe=$(/usr/bin/find -P "$directory" ! -type f ! -type d ! -type l -print -quit) || return 1
    [[ -z "$unsafe" ]] || { echo "Unexpected protected entry: $unsafe" >&2; return 1; }
    while IFS= read -r -d '' link; do
        target=$(/usr/bin/readlink -e -- "$link") || return 1
        [[ "$target" == "$directory/"* && "$(/usr/bin/stat -c '%u' -- "$link")" == 0 ]] || {
            echo "Unsafe protected link: $link" >&2; return 1;
        }
    done < <(/usr/bin/find -P "$directory" -type l -print0)
}

prepare_slim_provisioning() {
    local directory
    export PATH=/usr/sbin:/usr/bin:/sbin:/bin
    umask 022
    for directory in /opt /opt/runner-provisioning /opt/runner-provisioning/bin /opt/runner-provisioning/lib; do
        ensure_slim_protected_directory "$directory" || return 1
    done
    validate_slim_protected_tree /opt/runner-provisioning
}
