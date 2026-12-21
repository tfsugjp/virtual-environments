#!/bin/bash -e
################################################################################
##  File:  install-oc-cli.sh
##  Desc:  Install the OC CLI
################################################################################

# Source the helpers for use with the script
source "$HELPER_SCRIPTS/build-toolcache.sh"
prepare_build_toolcache "$HELPER_SCRIPTS"
source "$HELPER_SCRIPTS/os.sh"
source "$HELPER_SCRIPTS/install.sh"

if is_x64; then
  download_url="https://mirror.openshift.com/pub/openshift-v4/clients/ocp/latest/openshift-client-linux.tar.gz"
elif is_arm64; then
  download_url="https://mirror.openshift.com/pub/openshift-v4/clients/ocp/latest/openshift-client-linux-arm64.tar.gz"
else
  echo "Unsupported architecture"
  exit 1
fi

stage=$(create_build_toolcache_stage)
trap 'rm -rf -- "$stage"' EXIT
archive_path=$(download_with_retry "$download_url" "$stage/archive.tar.gz")

tar --no-same-owner --no-same-permissions -xzf "$archive_path" -C "$stage" oc
publish_provisioning_file "$HELPER_SCRIPTS" "$stage/oc" oc

invoke_tests "CLI.Tools" "OC CLI"
