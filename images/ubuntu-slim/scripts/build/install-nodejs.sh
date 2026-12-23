#!/bin/bash -e
################################################################################
##  File:  install-nodejs.sh
##  Desc:  Install Node.js LTS and related tooling (Gulp, Grunt)
################################################################################

# Source the helpers for use with the script
source "$HELPER_SCRIPTS/protected-tools.sh"
prepare_slim_provisioning
source $HELPER_SCRIPTS/install.sh

# Install default Node.js
default_version=$(get_toolset_value '.node.default')

# Pin the upstream script and verify its bytes before running it as root.
NODE_INSTALLER_COMMIT=443f75e6bb425f1a2d6e36c4b2032e6e9b6e1e99
NODE_INSTALLER_SHA256=237cd162702378f121786691965575098b40e11f80425c81b27c64ca662ae813
verify_node_installer() {
    local digest
    digest=$(/usr/bin/sha256sum -- "$1") || return 1
    [[ "${digest%% *}" == "$NODE_INSTALLER_SHA256" ]] || {
        echo "Node installer SHA-256 mismatch" >&2
        return 1
    }
}

node_stage=$(mktemp -d /opt/.slim-node.XXXXXXXX)
[[ "$node_stage" == /opt/.slim-node.* ]] || { echo "Invalid Node staging directory" >&2; exit 1; }
trap 'rm -rf -- "$node_stage"' EXIT
/usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin /usr/bin/curl --disable \
    --proto '=https' --proto-redir '=https' -fsSL \
    "https://raw.githubusercontent.com/tj/n/$NODE_INSTALLER_COMMIT/bin/n" -o "$node_stage/n"
verify_node_installer "$node_stage/n"
/usr/bin/env -i HOME=/root PATH=/usr/sbin:/usr/bin:/sbin:/bin N_PREFIX=/opt/runner-provisioning \
    /usr/bin/bash --noprofile --norc "$node_stage/n" "$default_version"
validate_slim_protected_tree /opt/runner-provisioning

# Install node modules
node_modules_text=$(get_toolset_value '.node_modules[].name')
if [[ -n "$node_modules_text" ]]; then
    mapfile -t node_modules <<< "$node_modules_text"
    for module in "${node_modules[@]}"; do
        [[ "$module" =~ ^(@[a-z0-9._-]+/)?[a-z0-9][a-z0-9._-]*$ ]] || {
            echo "Invalid Node package name: $module" >&2; exit 1;
        }
    done
    /usr/bin/env -i HOME=/root PATH=/opt/runner-provisioning/bin:/usr/sbin:/usr/bin:/sbin:/bin \
        /opt/runner-provisioning/bin/node /opt/runner-provisioning/bin/npm \
        install --global --prefix /opt/runner-provisioning "${node_modules[@]}"
    validate_slim_protected_tree /opt/runner-provisioning
else
    echo "No node modules to install"
fi
