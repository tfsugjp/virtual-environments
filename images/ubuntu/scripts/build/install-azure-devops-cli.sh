#!/bin/bash -e
################################################################################
##  File:  install-azure-devops-cli.sh
##  Desc:  Install the Azure DevOps CLI extension
################################################################################

source "$HELPER_SCRIPTS/install.sh"
source "$HELPER_SCRIPTS/build-toolcache.sh"
source "$HELPER_SCRIPTS/etc-environment.sh"
prepare_build_toolcache "$HELPER_SCRIPTS"

export AZURE_EXTENSION_DIR="$PROVISIONING_PREFIX/azcliextensions"
validate_build_toolcache_stage "$HELPER_SCRIPTS" "$AZURE_EXTENSION_DIR"
install -d -m 0755 -- "$AZURE_EXTENSION_DIR"
HOME=/root PATH="$PROVISIONING_BIN:/usr/sbin:/usr/bin:/sbin:/bin" \
    "$PROVISIONING_BIN/az" extension add --name azure-devops --upgrade --yes
validate_build_toolcache_stage "$HELPER_SCRIPTS" "$AZURE_EXTENSION_DIR"
set_etc_environment_variable "AZURE_EXTENSION_DIR" "$AZURE_EXTENSION_DIR"

PATH="$PROVISIONING_BIN:$PATH" invoke_tests "CLI.Tools" "Azure DevOps CLI"
