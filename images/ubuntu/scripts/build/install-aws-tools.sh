#!/bin/bash -e
################################################################################
##  File:  install-aws-tools.sh
##  Desc:  Install the AWS CLI, Session Manager plugin for the AWS CLI, and AWS SAM CLI
##  Supply chain security: AWS SAM CLI - checksum validation
################################################################################

# Source the helpers for use with the script
source "$HELPER_SCRIPTS/os.sh"
source "$HELPER_SCRIPTS/install.sh"
source "$HELPER_SCRIPTS/check-opt-permissions.sh"

if [[ "$EUID" -ne 0 ]]; then
  echo "AWS installation requires root." >&2
  exit 1
fi
umask 022

# Do not reuse a writable installation or execute from a shared temporary directory.
validate_opt_directory /opt
validate_opt_directory /usr/local/bin
/usr/bin/python3 -I "$HELPER_SCRIPTS/check-build-toolcache.py" /usr/local/aws-cli
/usr/bin/python3 -I "$HELPER_SCRIPTS/check-build-toolcache.py" /usr/local/aws-sam-cli

validate_aws_link() {
  local link=$1 prefix=$2 target
  if [[ ! -e "$link" && ! -L "$link" ]]; then
    return 0
  fi
  if [[ ! -L "$link" || $(stat -c '%u' -- "$link") != 0 ]]; then
    echo "Unsafe AWS executable link: $link" >&2
    return 1
  fi
  target=$(realpath -e -- "$link") || return 1
  if [[ "$target" != "$prefix/"* ]]; then
    echo "Unexpected AWS executable link target: $link" >&2
    return 1
  fi
}

validate_aws_link /usr/local/bin/aws /usr/local/aws-cli
validate_aws_link /usr/local/bin/aws_completer /usr/local/aws-cli
validate_aws_link /usr/local/bin/sam /usr/local/aws-sam-cli

installer_stage=$(mktemp -d /opt/.aws-tools.XXXXXXXX)
trap 'rm -rf -- "$installer_stage"' EXIT
mkdir -m 0700 -- "$installer_stage/cli" "$installer_stage/sam"

if is_x64; then
  cli_suffix="x86_64"
  smplugin_arch="64bit"
  sam_cli_suffix="x86_64"
elif is_arm64; then
  cli_suffix="aarch64"
  smplugin_arch="arm64"
  sam_cli_suffix="arm64"
else
  echo "Unsupported architecture"
  exit 1
fi

awscliv2_archive_path=$(download_with_retry "https://awscli.amazonaws.com/awscli-exe-linux-${cli_suffix}.zip" "$installer_stage/aws-cli.zip")
unzip -qq "$awscliv2_archive_path" -d "$installer_stage/cli"
/usr/bin/python3 -I "$HELPER_SCRIPTS/check-build-toolcache.py" "$installer_stage"
cli_update=()
if [[ -d /usr/local/aws-cli ]]; then
  cli_update=(--update)
fi
"$installer_stage/cli/aws/install" -i /usr/local/aws-cli -b /usr/local/bin "${cli_update[@]}"
/usr/bin/python3 -I "$HELPER_SCRIPTS/check-build-toolcache.py" /usr/local/aws-cli

smplugin_deb_path=$(download_with_retry "https://s3.amazonaws.com/session-manager-downloads/plugin/latest/ubuntu_${smplugin_arch}/session-manager-plugin.deb" "$installer_stage/session-manager-plugin.deb")
apt-get install "$smplugin_deb_path"

# Download the latest aws sam cli release
aws_sam_cli_archive_name="aws-sam-cli-linux-${sam_cli_suffix}.zip"
sam_cli_download_url=$(resolve_github_release_asset_url "aws/aws-sam-cli" "endswith(\"$aws_sam_cli_archive_name\")" "latest")
aws_sam_cli_archive_path=$(download_with_retry "$sam_cli_download_url" "$installer_stage/aws-sam-cli.zip")

# Supply chain security - AWS SAM CLI
aws_sam_cli_hash=$(get_checksum_from_github_release "aws/aws-sam-cli" "${aws_sam_cli_archive_name}.. " "latest" "SHA256")
use_checksum_comparison "$aws_sam_cli_archive_path" "$aws_sam_cli_hash"

# Install the latest aws sam cli release
unzip -qq "$aws_sam_cli_archive_path" -d "$installer_stage/sam"
/usr/bin/python3 -I "$HELPER_SCRIPTS/check-build-toolcache.py" "$installer_stage"
sam_update=()
if [[ -d /usr/local/aws-sam-cli ]]; then
  sam_update=(--update)
fi
"$installer_stage/sam/install" "${sam_update[@]}"
/usr/bin/python3 -I "$HELPER_SCRIPTS/check-build-toolcache.py" /usr/local/aws-sam-cli

invoke_tests "CLI.Tools" "AWS"
