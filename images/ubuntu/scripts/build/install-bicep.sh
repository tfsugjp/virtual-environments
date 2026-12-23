#!/bin/bash -e
################################################################################
##  File:  install-bicep.sh
##  Desc:  Install bicep cli
################################################################################

# Source the helpers for use with the script
source "$HELPER_SCRIPTS/install.sh"
source "$HELPER_SCRIPTS/build-toolcache.sh"
source "$HELPER_SCRIPTS/live-apt-sources.sh"
prepare_build_toolcache "$HELPER_SCRIPTS"

# Install Bicep CLI
installer_stage=$(create_build_toolcache_stage)
trap 'rm -rf -- "$installer_stage"' EXIT
download_url=$(resolve_github_release_asset_url "Azure/bicep" "endswith(\"bicep-linux-x64\")" "latest")
bicep_binary_path=$(download_with_retry "${download_url}" "$installer_stage/bicep")

# Mark it as executable
publish_provisioning_binary "$bicep_binary_path" bicep

PATH="$PROVISIONING_BIN:$PATH" invoke_tests "Tools" "Bicep"
