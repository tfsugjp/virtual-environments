#!/bin/bash -e
################################################################################
##  File:  install-github-cli.sh
##  Desc:  Install GitHub CLI
##         Must be run as non-root user after homebrew
##  Supply chain security: GitHub CLI - checksum validation
################################################################################

live_host=false
case "$#:${1-}" in
  0:) ;;
  1:--live-host) live_host=true ;;
  *) echo "Usage: $0 [--live-host]" >&2; exit 2 ;;
esac

if [[ $live_host == true ]]; then
  export PATH=/usr/sbin:/usr/bin:/sbin:/bin
fi
source "$HELPER_SCRIPTS/install.sh"
source "$HELPER_SCRIPTS/os.sh"

if is_x64; then
  gh_cli_arch="amd64"
elif is_arm64; then
  gh_cli_arch="arm64"
else
  echo "Unsupported architecture"
  exit 1
fi

if [[ $live_host == true ]]; then
  # Keep an installed package and its configuration unchanged.
  if [[ $(dpkg-query -W -f='${Status}' gh 2>/dev/null || true) == 'install ok installed' ]]; then
    validate_download_path /usr/bin/gh file
    [[ -x /usr/bin/gh ]] || { echo "Missing installed GitHub CLI" >&2; exit 1; }
  else
    validate_download_path /opt directory
    installer_stage=$(mktemp -d /opt/.github-cli.XXXXXXXX)
    trap 'rm -rf -- "$installer_stage"' EXIT
    gh_cli_url=$(resolve_github_release_asset_url "cli/cli" "contains(\"linux\") and contains(\"$gh_cli_arch\") and endswith(\".deb\")" latest)
    gh_cli_deb_path=$(download_with_retry "$gh_cli_url" "$installer_stage/gh.deb")
    hash_url=$(resolve_github_release_asset_url "cli/cli" 'endswith("checksums.txt")' latest)
    external_hash=$(get_checksum_from_url "$hash_url" "linux_${gh_cli_arch}.deb" SHA256)
    use_checksum_comparison "$gh_cli_deb_path" "$external_hash"
    install_live_apt_packages -- "$gh_cli_deb_path"
    validate_download_path /usr/bin/gh file
    [[ -x /usr/bin/gh ]] || { echo "GitHub CLI installation failed" >&2; exit 1; }
  fi
  invoke_tests "CLI.Tools" "GitHub CLI"
  exit 0
fi

# Download GitHub CLI
gh_cli_url=$(resolve_github_release_asset_url "cli/cli" "contains(\"linux\") and contains(\"$gh_cli_arch\") and endswith(\".deb\")" "latest")
gh_cli_deb_path=$(download_with_retry "$gh_cli_url")

# Supply chain security - GitHub CLI
hash_url=$(resolve_github_release_asset_url "cli/cli" "endswith(\"checksums.txt\")" "latest")
external_hash=$(get_checksum_from_url "$hash_url" "linux_${gh_cli_arch}.deb" "SHA256")
use_checksum_comparison "$gh_cli_deb_path" "$external_hash"

# Install GitHub CLI
apt-get install "$gh_cli_deb_path"

invoke_tests "CLI.Tools" "GitHub CLI"
