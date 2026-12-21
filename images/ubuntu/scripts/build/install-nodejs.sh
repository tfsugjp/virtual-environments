#!/bin/bash -e
################################################################################
##  File:  install-nodejs.sh
##  Desc:  Install Node.js LTS and related tooling (Gulp, Grunt)
################################################################################

set -e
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

node_modules_text=$(get_toolset_value '.node_modules[].name')
mapfile -t node_modules <<< "$node_modules_text"
has_vercel=false
for module in "${node_modules[@]}"; do
    [[ "$module" =~ ^(@[a-z0-9._-]+/)?[a-z0-9][a-z0-9._-]*$ ]] || {
        echo "Invalid Node package name: $module" >&2; exit 1;
    }
    if [[ "$module" == vercel ]]; then has_vercel=true; fi
done

# Keep the legacy alias stable when npm replaces the Vercel package.
publish_now_alias() {
    local alias="$PROVISIONING_BIN/now" target
    if [[ -L "$alias" ]]; then
        target=$(realpath -e -- "$alias")
        [[ "$target" == "$PROVISIONING_PREFIX/lib/node_modules/vercel/"* ]] || {
            echo "Refusing to replace an unmanaged now link: $alias" >&2; return 1;
        }
    elif [[ -e "$alias" ]]; then
        [[ -f "$alias" ]] && grep -Fxq '# Managed by runner provisioning.' "$alias" || {
            echo "Refusing to replace an unmanaged now executable: $alias" >&2; return 1;
        }
    fi
    printf '#!/bin/sh\n# Managed by runner provisioning.\nexec "%s/vercel" "$@"\n' "$PROVISIONING_BIN" > "$node_stage/now"
    publish_provisioning_file "$HELPER_SCRIPTS" "$node_stage/now" now
}
if $has_vercel && [[ -e "$PROVISIONING_BIN/now" || -L "$PROVISIONING_BIN/now" ]]; then
    publish_now_alias
fi

env -i HOME=/root PATH="$PROVISIONING_BIN:/usr/sbin:/usr/bin:/sbin:/bin" \
    "$PROVISIONING_BIN/node" "$PROVISIONING_BIN/npm" install --global --prefix "$PROVISIONING_PREFIX" "${node_modules[@]}"
validate_local_node_tools "$HELPER_SCRIPTS"

if $has_vercel; then
    [[ -x "$PROVISIONING_BIN/vercel" ]] || { echo "Vercel CLI was not installed" >&2; exit 1; }
    publish_now_alias
fi

PATH="$PROVISIONING_BIN:$PATH" invoke_tests "Node" "Node.js"
