#!/bin/bash -e
################################################################################
##  File:  install-packer.sh
##  Desc:  Install packer
################################################################################

# Source the helpers for use with the script
source "$HELPER_SCRIPTS/build-toolcache.sh"
prepare_build_toolcache "$HELPER_SCRIPTS"
source "$HELPER_SCRIPTS/install.sh"
source "$HELPER_SCRIPTS/os.sh"

if is_x64; then
  packer_arch="amd64"
elif is_arm64; then
  packer_arch="arm64"
else
  echo "Unsupported architecture"
  exit 1
fi

# Install Packer
download_url=$(curl -fsSL https://api.releases.hashicorp.com/v1/releases/packer/latest | jq -r ".builds[] | select((.arch==\"$packer_arch\") and (.os==\"linux\")).url")
stage=$(create_build_toolcache_stage)
trap 'rm -rf -- "$stage"' EXIT
archive_path=$(download_with_retry "$download_url" "$stage/archive.zip")
unzip -p "$archive_path" packer > "$stage/packer"
[[ -s "$stage/packer" ]] || { echo "Missing packer binary." >&2; exit 1; }
publish_provisioning_file "$HELPER_SCRIPTS" "$stage/packer" packer

invoke_tests "Tools" "Packer"
