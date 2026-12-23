#!/bin/bash -e
################################################################################
##  File: build-toolcache.sh
##  Desc: Prepare the root-owned cache and private installer staging directories
################################################################################

prepare_build_toolcache() {
    local helpers=$1 directory
    if [[ "$EUID" -ne 0 ]]; then
        echo "Build toolcache setup requires root." >&2
        return 1
    fi
    export PATH=/usr/sbin:/usr/bin:/sbin:/bin
    source "$helpers/check-opt-permissions.sh"
    validate_system_directories || return 1
    # The shared /usr/local/bin may contain unrelated runner-managed tools.
    # Never include it in the privileged PATH or validate it as a unit.
    export PROVISIONING_PREFIX=/opt/runner-provisioning
    export PROVISIONING_BIN="$PROVISIONING_PREFIX/bin"
    validate_provisioning_bin "$helpers" || return 1
    for directory in "$PROVISIONING_PREFIX/lib" "$PROVISIONING_PREFIX/n"; do
        /usr/bin/python3 -I "$helpers/check-build-toolcache.py" "$directory" || return 1
    done
    for directory in "$PROVISIONING_PREFIX" "$PROVISIONING_BIN" "$PROVISIONING_PREFIX/lib"; do
        if [[ ! -e "$directory" ]]; then
            /usr/bin/install -d -o root -g root -m 0755 -- "$directory" || return 1
        fi
    done
    validate_provisioning_bin "$helpers" || return 1
    /usr/bin/python3 -I "$helpers/check-build-toolcache.py" /opt/hostedtoolcache || return 1
    if [[ ! -e /opt/hostedtoolcache ]]; then
        install -d -o root -g root -m 0755 -- /opt/hostedtoolcache || return 1
    fi
    # Never inherit the runner-writable cache from /etc/environment.
    export AGENT_TOOLSDIRECTORY=/opt/hostedtoolcache
    export RUNNER_TOOL_CACHE=/opt/hostedtoolcache
    if [[ ${IMAGE_BUILD_PROVISIONING_PATH:-false} == true ]]; then
        # Image builds use the validated, private apt wrappers.
        export PATH="$PROVISIONING_BIN:/usr/sbin:/usr/bin:/sbin:/bin"
    else
        export PATH="/usr/sbin:/usr/bin:/sbin:/bin:$PROVISIONING_BIN"
    fi
    umask 022
}

validate_provisioning_bin() {
    local helpers=$1
    /usr/bin/python3 -I "$helpers/check-build-toolcache.py" --provisioning-bin
}

publish_provisioning_file() (
    local helpers=$1 source=$2 name=$3 mode=${4:-0755}
    local bin=/opt/runner-provisioning/bin temporary
    if [[ "$EUID" -ne 0 || ! "$name" =~ ^[A-Za-z0-9][A-Za-z0-9._+-]*$ ||
          ( "$mode" != 0755 && "$mode" != 0644 ) ]]; then
        echo "Invalid provisioning file destination or mode." >&2
        return 1
    fi
    validate_provisioning_bin "$helpers" || return 1
    [[ -d "$bin" ]] || { echo "Provisioning bin is not initialized." >&2; return 1; }
    /usr/bin/python3 -I "$helpers/check-build-toolcache.py" --protected-file "$source" || return 1
    # Rename into the protected directory without following an existing link.
    temporary=$(/usr/bin/mktemp "$bin/.publish.XXXXXXXX") || return 1
    trap '/usr/bin/rm -f -- "$temporary"' EXIT
    /usr/bin/install -o root -g root -m "$mode" -- "$source" "$temporary" || return 1
    /usr/bin/mv -T -- "$temporary" "$bin/$name" || return 1
    validate_provisioning_bin "$helpers"
)

publish_provisioning_binary() {
    [[ -n ${HELPER_SCRIPTS:-} && $# -eq 2 ]] || return 1
    publish_provisioning_file "$HELPER_SCRIPTS" "$1" "$2" 0755
}

link_provisioning_tool() (
    local target=$1 name=$2 bin=/opt/runner-provisioning/bin temporary
    if [[ "$EUID" -ne 0 || -z ${HELPER_SCRIPTS:-} || $# -ne 2 ||
          ! "$name" =~ ^[A-Za-z0-9][A-Za-z0-9._+-]*$ || "$target" == "$bin/$name" ]]; then
        echo "Invalid provisioning link destination." >&2
        return 1
    fi
    validate_provisioning_bin "$HELPER_SCRIPTS" || return 1
    [[ -d "$bin" ]] || { echo "Provisioning bin is not initialized." >&2; return 1; }
    /usr/bin/python3 -I "$HELPER_SCRIPTS/check-build-toolcache.py" --provisioning-target "$target" || return 1
    temporary=$(/usr/bin/mktemp -d /opt/runner-provisioning/.link.XXXXXXXX) || return 1
    trap '/usr/bin/rm -f -- "$temporary/link"; /usr/bin/rmdir -- "$temporary"' EXIT
    /usr/bin/ln -s -- "$target" "$temporary/link" || return 1
    /usr/bin/mv -T -- "$temporary/link" "$bin/$name" || return 1
    validate_provisioning_bin "$HELPER_SCRIPTS"
)

publish_provisioning_tree() (
    local helpers=$1 source=$2 name=$3 prefix=/opt/runner-provisioning
    local destination="$prefix/$name" stage recovery= old_moved=false published=false
    if [[ "$EUID" -ne 0 || ! "$source" =~ ^/opt/[.][A-Za-z0-9._-]+/[A-Za-z0-9][A-Za-z0-9._-]*$ ]]; then
        echo "Invalid provisioning tree stage." >&2
        return 1
    fi
    case "$name" in
        swift|sbt|sqlpackage|pipx|rustup|cargo|azure-cli|azcliextensions|google-cloud-sdk|aws-cli|aws-sam-cli|miniconda|lib/lein|mssql-tools|chromedriver|chromium|edge-driver|gecko-driver|chrome|edge|firefox|nvm|maven|gradle|ant|dotnet|dotnet-tools|powershell-modules|powershell-az-modules) ;;
        *) [[ "$name" =~ ^(cmake-|julia)[0-9]+([.][0-9]+)+$ || "$name" =~ ^jdk-[0-9]+-[0-9]+[.][0-9]+[.][0-9]+(-[A-Za-z0-9.]+)?$ || "$name" =~ ^lldb-(1[3-9]|2[0-9])$ ]] || {
            echo "Unexpected provisioning tree: $name" >&2; return 1;
        } ;;
    esac
    stage=${source%/*}
    validate_provisioning_bin "$helpers" || return 1
    [[ -d "$source" && ! -L "$source" && ! -L "$stage" &&
       $(/usr/bin/stat -c '%u:%a' -- "$stage") == 0:700 ]] || {
        echo "Provisioning stage must be a private root-owned directory." >&2; return 1;
    }
    /usr/bin/python3 -I "$helpers/check-build-toolcache.py" --staged-tree "$source" "$destination" || return 1
    /usr/bin/python3 -I "$helpers/check-build-toolcache.py" "$destination" || return 1
    [[ $(/usr/bin/stat -c '%d' -- "$source") == $(/usr/bin/stat -c '%d' -- "${destination%/*}") ]] || {
        echo "Provisioning tree and destination must share a filesystem." >&2; return 1;
    }
    recovery=$(/usr/bin/mktemp -d "$prefix/.previous.XXXXXXXX") || return 1
    restore_provisioning_tree() {
        local status=$?
        if (( status != 0 )); then
            if [[ "$published" == true && -e "$destination" ]]; then
                /usr/bin/mv -T -- "$destination" "$recovery/failed" || {
                    echo "Could not retain failed tree at $recovery" >&2; return 1;
                }
            fi
            if [[ "$old_moved" == true ]]; then
                /usr/bin/mv -T -- "$recovery/tree" "$destination" || {
                    echo "Could not restore provisioning tree from $recovery" >&2; return 1;
                }
            fi
        fi
        /usr/bin/rm -rf -- "$recovery" || return 1
        return "$status"
    }
    trap restore_provisioning_tree EXIT
    if [[ -d "$destination" ]]; then
        /usr/bin/mv -T -- "$destination" "$recovery/tree" || return 1
        old_moved=true
    fi
    /usr/bin/mv -T -n -- "$source" "$destination" || return 1
    [[ ! -e "$source" ]] || { echo "Provisioning destination already exists." >&2; return 1; }
    published=true
    /usr/bin/python3 -I "$helpers/check-build-toolcache.py" "$destination" || return 1
)

validate_local_node_tools() {
    local helpers=$1 path
    validate_provisioning_bin "$helpers" || return 1
    # Node and its package-manager scripts load modules outside bin.
    for path in /opt/runner-provisioning/lib/node_modules /opt/runner-provisioning/n; do
        validate_build_toolcache_stage "$helpers" "$path" || return 1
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
