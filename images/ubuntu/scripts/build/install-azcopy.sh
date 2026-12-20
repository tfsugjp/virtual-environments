#!/bin/bash -e
################################################################################
##  File:  install-azcopy.sh
##  Desc:  Install AzCopy
################################################################################

# Verify system destinations before downloading or modifying anything.
if [[ "$EUID" -ne 0 ]]; then
  echo "AzCopy installation requires root." >&2
  exit 1
fi
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
umask 022
unset TAR_OPTIONS GZIP
source "$HELPER_SCRIPTS/check-opt-permissions.sh"
for directory in / /opt /usr /usr/local /usr/local/bin; do
  validate_opt_directory "$directory"
done
source "$HELPER_SCRIPTS/install.sh"
source "$HELPER_SCRIPTS/os.sh"

azcopy=/usr/local/bin/azcopy
azcopy_alias=/usr/local/bin/azcopy10
if [[ -L "$azcopy" || -e "$azcopy" ]]; then
  if [[ -L "$azcopy" || ! -f "$azcopy" ]]; then
    echo "Refusing conflicting AzCopy destination: $azcopy" >&2
    exit 1
  fi
  attributes=$(/usr/bin/stat -c '%u %a %h' -- "$azcopy")
  read -r owner mode links <<< "$attributes"
  if [[ "$owner" != 0 || "$links" != 1 || ! "$mode" =~ ^[0-7]+$ ]] || (( (8#$mode & 06022) != 0 )); then
    echo "Refusing unprotected AzCopy destination: $azcopy" >&2
    exit 1
  fi
fi
if [[ -L "$azcopy_alias" ]]; then
  attributes=$(/usr/bin/stat -c '%u %h' -- "$azcopy_alias")
  if [[ "$attributes" != "0 1" || "$(readlink -- "$azcopy_alias")" != "$azcopy" ]]; then
    echo "Refusing conflicting AzCopy alias: $azcopy_alias" >&2
    exit 1
  fi
elif [[ -e "$azcopy_alias" ]]; then
  echo "Refusing conflicting AzCopy alias: $azcopy_alias" >&2
  exit 1
fi

if is_x64; then
  azcopy_download_url="https://aka.ms/downloadazcopy-v10-linux"
elif is_arm64; then
  azcopy_download_url="https://aka.ms/downloadazcopy-v10-linux-arm64"
else
  echo "Unsupported architecture"
  exit 1
fi

# Download and extract only in a root-private directory.
installer_stage=$(mktemp -d /opt/.azcopy.XXXXXXXX)
trap 'rm -rf -- "$installer_stage"' EXIT
export TMPDIR="$installer_stage"
archive_path=$(download_with_retry "$azcopy_download_url" "$installer_stage/azcopy.tar.gz")
mkdir "$installer_stage/payload"
tar --no-same-owner --no-same-permissions -xzf "$archive_path" --strip-components=1 -C "$installer_stage/payload"
/usr/bin/python3 -I "$HELPER_SCRIPTS/check-build-toolcache.py" "$installer_stage/payload"
if [[ -L "$installer_stage/payload/azcopy" || ! -f "$installer_stage/payload/azcopy" ]]; then
  echo "AzCopy archive does not contain a regular executable." >&2
  exit 1
fi
install -m 0755 -T -- "$installer_stage/payload/azcopy" "$azcopy"

# Create azcopy 10 alias for backward compatibility
if [[ ! -L "$azcopy_alias" ]]; then
  ln -sT -- "$azcopy" "$azcopy_alias"
fi

PATH="$PATH:/usr/local/bin" bash "$HELPER_SCRIPTS/invoke-tests.sh" Tools azcopy
