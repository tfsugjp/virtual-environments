#!/bin/bash -e
################################################################################
##  File:  install-azure-cli.sh
##  Desc:  Install Azure CLI in the protected provisioning prefix
################################################################################

source "$HELPER_SCRIPTS/install.sh"
source "$HELPER_SCRIPTS/build-toolcache.sh"
prepare_build_toolcache "$HELPER_SCRIPTS"

if [[ $# -gt 1 || (${1:-} != "" && ${1:-} != --live-host) ]]; then
    echo "Usage: $0 [--live-host]" >&2
    exit 2
fi

# The distribution package can point into the old shared /opt/az tree.
# Install the official PyPI distribution in a new, isolated virtual environment.
install_live_apt_packages -- python3-venv
azure_root="$PROVISIONING_PREFIX/azure-cli"
validate_build_toolcache_stage "$HELPER_SCRIPTS" "$azure_root"
if [[ ! -d "$azure_root" ]]; then
    /usr/bin/python3 -I -m venv --copies "$azure_root"
fi
PIP_CONFIG_FILE=/dev/null "$azure_root/bin/python3" -I -m pip --isolated install \
    --disable-pip-version-check --no-cache-dir --index-url https://pypi.org/simple azure-cli
validate_build_toolcache_stage "$HELPER_SCRIPTS" "$azure_root"
link_provisioning_tool "$(realpath -e -- "$azure_root/bin/az")" az

PATH="$PROVISIONING_BIN:$PATH" invoke_tests "CLI.Tools" "Azure CLI"
