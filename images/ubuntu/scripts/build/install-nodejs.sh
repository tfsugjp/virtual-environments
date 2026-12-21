#!/bin/bash -e
################################################################################
##  File:  install-nodejs.sh
##  Desc:  Install Node.js LTS and related tooling (Gulp, Grunt)
################################################################################

export PATH=/usr/sbin:/usr/bin:/sbin:/bin
source "$HELPER_SCRIPTS/build-toolcache.sh"
prepare_build_toolcache "$HELPER_SCRIPTS"
validate_local_node_tools "$HELPER_SCRIPTS"
source "$HELPER_SCRIPTS/install.sh"
node_stage=$(create_build_toolcache_stage)
trap 'rm -rf -- "$node_stage"' EXIT
default_version=$(get_toolset_value '.node.default')
curl -fsSL https://raw.githubusercontent.com/tj/n/master/bin/n -o "$node_stage/n"
N_PREFIX="$PROVISIONING_PREFIX" /usr/bin/bash "$node_stage/n" "$default_version"
validate_local_node_tools "$HELPER_SCRIPTS"

node_modules=$(get_toolset_value '.node_modules[].name')
env -i HOME=/root PATH="$PROVISIONING_BIN:/usr/sbin:/usr/bin:/sbin:/bin" \
    "$PROVISIONING_BIN/node" "$PROVISIONING_BIN/npm" install --global --prefix "$PROVISIONING_PREFIX" $node_modules
validate_local_node_tools "$HELPER_SCRIPTS"

echo "Creating the symlink for [now] command to vercel CLI"
link_provisioning_tool "$(realpath -e -- "$PROVISIONING_BIN/vercel")" now

PATH="$PROVISIONING_BIN:$PATH" invoke_tests "Node" "Node.js"
