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
/usr/bin/bash "$node_stage/n" "$default_version"
validate_local_node_tools "$HELPER_SCRIPTS"
mkdir "$node_stage/bin"
ln -s -- /usr/local/bin/node "$node_stage/bin/node"
ln -s -- /usr/local/bin/npm "$node_stage/bin/npm"

node_modules=$(get_toolset_value '.node_modules[].name')
env -i HOME=/root PATH="$node_stage/bin:/usr/sbin:/usr/bin:/sbin:/bin" \
    /usr/local/bin/node /usr/local/bin/npm install -g $node_modules
validate_local_node_tools "$HELPER_SCRIPTS"

echo "Creating the symlink for [now] command to vercel CLI"
if [[ -L /usr/local/bin/now ]]; then
    if [[ $(stat -c '%u' -- /usr/local/bin/now) != 0 || $(readlink -- /usr/local/bin/now) != /usr/local/bin/vercel ]]; then
        echo "Unexpected now symlink" >&2
        exit 1
    fi
elif [[ -e /usr/local/bin/now ]]; then
    echo "Refusing to replace /usr/local/bin/now" >&2
    exit 1
else
    ln -s /usr/local/bin/vercel /usr/local/bin/now
fi

PATH="$node_stage/bin:$PATH" invoke_tests "Node" "Node.js"
