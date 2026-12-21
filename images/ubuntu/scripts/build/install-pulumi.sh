#!/bin/bash -e
################################################################################
##  File:  install-pulumi.sh
##  Desc:  Install Pulumi
##  Supply chain security: Pulumi - checksum validation
################################################################################

# Source the helpers for use with the script
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
source "$HELPER_SCRIPTS/build-toolcache.sh"
prepare_build_toolcache "$HELPER_SCRIPTS"
source "$HELPER_SCRIPTS/install.sh"
source "$HELPER_SCRIPTS/os.sh"

if is_x64; then
  pulumi_arch="x64"
elif is_arm64; then
  pulumi_arch="arm64"
else
  echo "Unsupported architecture"
  exit 1
fi

# Download Pulumi
version=$(curl -fsSL "https://www.pulumi.com/latest-version")
[[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "Invalid Pulumi version" >&2; exit 1; }
stage=$(create_build_toolcache_stage)
trap 'rm -rf -- "$stage"' EXIT
download_url="https://get.pulumi.com/releases/sdk/pulumi-v${version}-linux-${pulumi_arch}.tar.gz"
archive_path=$(download_with_retry "$download_url" "$stage/pulumi.tar.gz")

# Supply chain security - Pulumi
external_hash=$(get_checksum_from_url "https://github.com/pulumi/pulumi/releases/download/v${version}/SHA512SUMS" "linux-${pulumi_arch}.tar.gz" "SHA512")
use_checksum_comparison "$archive_path" "$external_hash" "512"

# Unzipping Pulumi
mkdir "$stage/payload"
tar --no-same-owner --no-same-permissions --strip-components=1 -xf "$archive_path" -C "$stage/payload"
validate_build_toolcache_stage "$HELPER_SCRIPTS" "$stage/payload"
for executable in "$stage/payload"/*; do
  name=${executable##*/}
  [[ -f "$executable" && ! -L "$executable" && "$name" =~ ^pulumi([a-zA-Z0-9._+-]*|-[a-zA-Z0-9._+-]+)$ ]] || {
    echo "Unexpected Pulumi archive entry: $name" >&2; exit 1;
  }
  publish_provisioning_file "$HELPER_SCRIPTS" "$executable" "$name"
done

PATH="$PROVISIONING_BIN:$PATH" invoke_tests "Tools" "Pulumi"
