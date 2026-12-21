#!/bin/bash -e
################################################################################
##  File:  install-terraform.sh
##  Desc:  Install terraform
################################################################################

source "$HELPER_SCRIPTS/build-toolcache.sh"
prepare_build_toolcache "$HELPER_SCRIPTS"
source "$HELPER_SCRIPTS/install.sh"
source "$HELPER_SCRIPTS/os.sh"

if is_x64; then
  terraform_arch="amd64"
elif is_arm64; then
  terraform_arch="arm64"
else
  echo "Unsupported architecture"
  exit 1
fi

# Install Terraform
download_url=$(curl -fsSL https://api.releases.hashicorp.com/v1/releases/terraform/latest | jq -r ".builds[] | select((.arch==\"$terraform_arch\") and (.os==\"linux\")).url")
stage=$(create_build_toolcache_stage)
trap 'rm -rf -- "$stage"' EXIT
archive_path=$(download_with_retry "$download_url" "$stage/archive.zip")
unzip -p "$archive_path" terraform > "$stage/terraform"
[[ -s "$stage/terraform" ]] || { echo "Missing terraform binary." >&2; exit 1; }
publish_provisioning_file "$HELPER_SCRIPTS" "$stage/terraform" terraform

invoke_tests "Tools" "Terraform"
