#!/bin/bash -e
################################################################################
##  File:  install-oras-cli.sh
##  Desc:  Install ORAS CLI
##  Supply chain security: ORAS CLI - checksum validation
################################################################################

# Source the helpers for use with the script
source "$HELPER_SCRIPTS/build-toolcache.sh"
prepare_build_toolcache "$HELPER_SCRIPTS"
source "$HELPER_SCRIPTS/install.sh"

# Determine latest ORAS CLI version
download_url=$(resolve_github_release_asset_url "oras-project/oras" "endswith(\"linux_amd64.tar.gz\")" "latest")

# Download ORAS CLI
stage=$(create_build_toolcache_stage)
trap 'rm -rf -- "$stage"' EXIT
archive_path=$(download_with_retry "$download_url" "$stage/archive.tar.gz")

# Supply chain security - ORAS CLI
hash_url=$(resolve_github_release_asset_url "oras-project/oras" "endswith(\"checksums.txt\")" "latest")
external_hash=$(get_checksum_from_url "${hash_url}" "linux_amd64.tar.gz$" "SHA256")
use_checksum_comparison "$archive_path" "${external_hash}"

# Unzip ORAS CLI
tar --no-same-owner --no-same-permissions -xzf "$archive_path" -C "$stage" oras
publish_provisioning_file "$HELPER_SCRIPTS" "$stage/oras" oras

invoke_tests "CLI.Tools" "Oras CLI"
