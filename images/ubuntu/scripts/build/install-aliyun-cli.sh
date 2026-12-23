#!/bin/bash -e
################################################################################
##  File:  install-aliyun-cli.sh
##  Desc:  Install Alibaba Cloud CLI
##  Supply chain security: Alibaba Cloud CLI - checksum validation
################################################################################

# Source the helpers for use with the script
source "$HELPER_SCRIPTS/os.sh"
source "$HELPER_SCRIPTS/install.sh"
source "$HELPER_SCRIPTS/build-toolcache.sh"
source "$HELPER_SCRIPTS/live-apt-sources.sh"
prepare_build_toolcache "$HELPER_SCRIPTS"

installer_stage=$(create_build_toolcache_stage)
trap 'rm -rf -- "$installer_stage"' EXIT

# Install Alibaba Cloud CLI

download_url=$(resolve_github_release_asset_url "aliyun/aliyun-cli" "contains(\"aliyun-cli-linux\") and endswith(\"amd64.tgz\")" "latest")
hash_url="https://github.com/aliyun/aliyun-cli/releases/latest/download/SHASUMS256.txt"

archive_path=$(download_with_retry "$download_url" "$installer_stage/aliyun.tgz")

# Supply chain security - Alibaba Cloud CLI
external_hash=$(get_checksum_from_url "$hash_url" "aliyun-cli-linux.*amd64.tgz" "SHA256")

use_checksum_comparison "$archive_path" "$external_hash"

tar --no-same-owner --no-same-permissions -xzf "$archive_path" -C "$installer_stage"
validate_build_toolcache_stage "$HELPER_SCRIPTS" "$installer_stage"
publish_provisioning_binary "$installer_stage/aliyun" aliyun

PATH="$PROVISIONING_BIN:$PATH" invoke_tests "CLI.Tools" "Aliyun CLI"
