#!/bin/bash -e
################################################################################
##  File:  install-ninja.sh
##  Desc:  Install ninja-build
################################################################################

# Source the helpers for use with the script
source "$HELPER_SCRIPTS/build-toolcache.sh"
prepare_build_toolcache "$HELPER_SCRIPTS"
source "$HELPER_SCRIPTS/install.sh"
source "$HELPER_SCRIPTS/os.sh"

if is_x64; then
  ninja_asset_name="ninja-linux.zip"
elif is_arm64; then
  ninja_asset_name="ninja-linux-aarch64.zip"
else
  echo "Unsupported architecture"
  exit 1
fi

# Install ninja
download_url=$(resolve_github_release_asset_url "ninja-build/ninja" "endswith(\"${ninja_asset_name}\")" "latest")
stage=$(create_build_toolcache_stage)
trap 'rm -rf -- "$stage"' EXIT
ninja_binary_path=$(download_with_retry "$download_url" "$stage/archive.zip")

# Publish only the expected binary from private staging.
unzip -p "$ninja_binary_path" ninja > "$stage/ninja"
[[ -s "$stage/ninja" ]] || { echo "Missing ninja binary." >&2; exit 1; }
publish_provisioning_file "$HELPER_SCRIPTS" "$stage/ninja" ninja

invoke_tests "Tools" "Ninja"
