#!/bin/bash -e
################################################################################
##  File: build-toolcache.sh
##  Desc: Prepare the root-owned cache and private installer staging directories
################################################################################

prepare_build_toolcache() {
    local helpers=$1
    if [[ "$EUID" -ne 0 ]]; then
        echo "Build toolcache setup requires root." >&2
        return 1
    fi
    export PATH=/usr/sbin:/usr/bin:/sbin:/bin
    source "$helpers/check-opt-permissions.sh"
    validate_system_directories || return 1
    /usr/bin/python3 -I "$helpers/check-build-toolcache.py" --local-bin || return 1
    /usr/bin/python3 -I "$helpers/check-build-toolcache.py" /opt/hostedtoolcache || return 1
    if [[ ! -e /opt/hostedtoolcache ]]; then
        install -d -o root -g root -m 0755 -- /opt/hostedtoolcache || return 1
    fi
    # Never inherit the runner-writable cache from /etc/environment.
    export AGENT_TOOLSDIRECTORY=/opt/hostedtoolcache
    export RUNNER_TOOL_CACHE=/opt/hostedtoolcache
    umask 022
}

validate_local_node_tools() {
    local helpers=$1 name path target attributes owner mode
    source "$helpers/check-opt-permissions.sh"
    validate_opt_directory /usr/local || return 1
    validate_opt_directory /usr/local/bin || return 1
    validate_opt_directory /usr/local/lib || return 1
    for path in /usr/local/lib/node_modules /usr/local/n; do
        if [[ -L "$path" || -e "$path" ]]; then
            validate_build_toolcache_stage "$helpers" "$path" || return 1
        fi
    done
    for name in node npm yarn; do
        path="/usr/local/bin/$name"
        if [[ -L "$path" ]]; then
            attributes=$(stat -c '%u' -- "$path") || return 1
            if [[ "$attributes" != 0 ]]; then
                echo "Unprotected Node tool link: $path" >&2
                return 1
            fi
            target=$(readlink -- "$path") || return 1
            if [[ "$target" != ../lib/node_modules/* || "$target" == */../* || "$target" == */./* || "$target" == */.. ]]; then
                echo "Unexpected Node tool link: $path" >&2
                return 1
            fi
            if [[ ! -f "/usr/local/bin/$target" ]]; then
                echo "Missing Node tool target: $path" >&2
                return 1
            fi
        elif [[ -e "$path" ]]; then
            if [[ ! -f "$path" ]]; then
                echo "Invalid Node tool: $path" >&2
                return 1
            fi
            attributes=$(stat -c '%u %a' -- "$path") || return 1
            read -r owner mode <<< "$attributes"
            if [[ "$owner" != 0 || ! "$mode" =~ ^[0-7]+$ ]] || (( (8#$mode & 06022) != 0 )); then
                echo "Unprotected Node tool: $path" >&2
                return 1
            fi
        fi
    done
}

validate_build_toolcache_stage() {
    local helpers=$1 directory=$2
    /usr/bin/python3 -I "$helpers/check-build-toolcache.py" "$directory"
}

create_build_toolcache_stage() {
    # /opt is checked by prepare_build_toolcache before creating this directory.
    mktemp -d /opt/.build-toolcache.XXXXXXXX
}

publish_build_toolcache_entry() {
    local helpers=$1 source=$2 destination=$3 resolved
    validate_build_toolcache_stage "$helpers" "$source" || return 1
    case "$destination" in
        /opt/hostedtoolcache/*) ;;
        *) echo "Invalid build cache destination: $destination" >&2; return 1 ;;
    esac
    resolved=$(realpath -m -- "$destination") || return 1
    if [[ "$resolved" != "$destination" || -e "$destination" || -L "$destination" ]]; then
        echo "Refusing to replace or follow a build cache entry: $destination" >&2
        return 1
    fi
    mkdir -p -- "${destination%/*}" || return 1
    mv -T -- "$source" "$destination"
}

replace_build_tree() (
    local helpers=$1 source=$2 destination=$3 backup device_source device_destination moved=false
    case "$destination" in
        /opt/actionarchivecache|/usr/local/share/vcpkg) ;;
        *) echo "Unexpected protected tree: $destination" >&2; return 1 ;;
    esac
    [[ "$source" != "$destination" && "$source" != "$destination/"* && "$destination" != "$source/"* ]] || return 1
    validate_build_toolcache_stage "$helpers" "$source" || return 1
    validate_build_toolcache_stage "$helpers" "$destination" || return 1
    [[ -d "$source" && ! -L "$source" ]] || return 1
    device_source=$(stat -c '%d' -- "$source") || return 1
    device_destination=$(stat -c '%d' -- "${destination%/*}") || return 1
    [[ "$device_source" == "$device_destination" ]] || {
        echo "Staging and destination must be on the same filesystem." >&2
        return 1
    }
    backup="${source%/*}/.previous-tree"
    [[ ! -e "$backup" && ! -L "$backup" ]] || return 1
    restore_tree() {
        if [[ "$moved" == true && ! -e "$destination" && ! -L "$destination" ]]; then
            mv -T -- "$backup" "$destination" || {
                echo "Could not restore $destination from $backup" >&2
                return 1
            }
        fi
    }
    trap restore_tree EXIT
    if [[ -d "$destination" ]]; then
        mv -T -- "$destination" "$backup" || return 1
        moved=true
    fi
    mv -T -n -- "$source" "$destination" || return 1
    [[ ! -e "$source" ]] || {
        echo "Destination already exists: $destination" >&2
        return 1
    }
    moved=false
    if [[ -d "$backup" ]]; then
        rm -rf -- "$backup"
    fi
)
