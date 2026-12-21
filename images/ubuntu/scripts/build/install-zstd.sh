#!/bin/bash -e
################################################################################
##  File:  install-zstd.sh
##  Desc:  Install zstd
##  Supply chain security: zstd - checksum validation
################################################################################

set -e
live_host=false
case "$#:${1-}" in
    0:) ;;
    1:--live-host) live_host=true ;;
    *) echo "Usage: $0 [--live-host]" >&2; exit 2 ;;
esac

# Verify destinations before downloading, building, or installing.
if [[ "$EUID" -ne 0 ]]; then
    echo "zstd installation requires root." >&2
    exit 1
fi
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
umask 022
unset TAR_OPTIONS GZIP MAKEFLAGS MFLAGS MAKEFILES CDPATH
source "$HELPER_SCRIPTS/build-toolcache.sh"
prepare_build_toolcache "$HELPER_SCRIPTS"
source "$HELPER_SCRIPTS/install.sh"

install_zstd_packages() {
    if [[ "$live_host" == true ]]; then
        install_live_apt_packages -- "$@"
    else
        apt-get -y install "$@"
    fi
}

# Build only in a root-private directory on the protected filesystem.
installer_stage=$(mktemp -d /opt/.zstd.XXXXXXXX)
trap 'rm -rf -- "$installer_stage"' EXIT
export TMPDIR="$installer_stage"

# Download zstd
zstd_release=$(get_github_api_json "repos/facebook/zstd/releases/latest")
release_tag=$(printf '%s\n' "$zstd_release" | jq -er '.tag_name | select(type == "string")')
if [[ ! "$release_tag" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    echo "Invalid zstd release tag: $release_tag" >&2
    exit 1
fi
release_name="zstd-${release_tag#v}"
download_url="https://github.com/facebook/zstd/releases/download/${release_tag}/${release_name}.tar.gz"
archive_path=$(download_with_retry "${download_url}" "$installer_stage/zstd.tar.gz")

# Supply chain security - zstd
checksum_path=$(download_with_retry "${download_url}.sha256" "$installer_stage/zstd.sha256")
external_hash=$(awk -v file="${release_name}.tar.gz" '$2 == file || $2 == "*" file { print $1 }' "$checksum_path")
if [[ ! "$external_hash" =~ ^[[:xdigit:]]{64}$ ]]; then
    echo "Invalid zstd SHA256 checksum." >&2
    exit 1
fi
use_checksum_comparison "$archive_path" "$external_hash"

# Install zstd
install_zstd_packages liblz4-dev
mkdir "$installer_stage/source"
tar --no-same-owner --no-same-permissions -xzf "$archive_path" -C "$installer_stage/source"
/usr/bin/python3 -I "$HELPER_SCRIPTS/check-build-toolcache.py" "$installer_stage/source"
source_dir="$installer_stage/source/$release_name"
if [[ ! -f "$source_dir/Makefile" || ! -f "$source_dir/contrib/pzstd/Makefile" ]]; then
    echo "Incomplete zstd source archive." >&2
    exit 1
fi

make -C "$source_dir/contrib/pzstd" -j "$(nproc)" all
make -C "$source_dir" -j "$(nproc)" zstd-release

for copyprocess in zstd zstdless zstdgrep; do
    publish_provisioning_file "$HELPER_SCRIPTS" "$source_dir/programs/$copyprocess" "$copyprocess"
done

publish_provisioning_file "$HELPER_SCRIPTS" "$source_dir/contrib/pzstd/pzstd" pzstd

for symlink in zstdcat zstdmt unzstd; do
    link_provisioning_tool "$PROVISIONING_BIN/zstd" "$symlink"
done

PATH="$PROVISIONING_BIN:$PATH" bash "$HELPER_SCRIPTS/invoke-tests.sh" Tools Zstd
