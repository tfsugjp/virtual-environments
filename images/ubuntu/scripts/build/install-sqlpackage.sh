#!/bin/bash -e
################################################################################
##  File:  install-sqlpackage.sh
##  Desc:  Install SqlPackage CLI to DacFx (https://docs.microsoft.com/sql/tools/sqlpackage/sqlpackage-download#get-sqlpackage-net-core-for-linux)
################################################################################

# Source the helpers for use with the script
set -e
live_host=false
case "$#:${1-}" in
    0:) ;;
    1:--live-host) live_host=true ;;
    *) echo "Usage: $0 [--live-host]" >&2; exit 2 ;;
esac

export PATH=/usr/sbin:/usr/bin:/sbin:/bin
source "$HELPER_SCRIPTS/build-toolcache.sh"
prepare_build_toolcache "$HELPER_SCRIPTS"
source "$HELPER_SCRIPTS/install.sh"
source "$HELPER_SCRIPTS/os.sh"

# Install libssl1.1 dependency
if is_ubuntu22; then
    (
        validate_download_path /var/tmp directory
        apt_stage=$(mktemp -d /var/tmp/runner-sqlpackage.XXXXXXXX)
        trap 'rm -rf -- "$apt_stage"' EXIT
        chmod 0755 "$apt_stage"
        printf '%s\n' "deb https://archive.ubuntu.com/ubuntu/ focal-security main" > "$apt_stage/focal.list"
        apt_sources=(-o "Dir::Etc::sourcelist=$apt_stage/focal.list" -o Dir::Etc::sourceparts=/etc/apt/sources.list.d)
        if [[ "$live_host" == true ]]; then
            update_live_apt_cache "${apt_sources[@]}"
            install_live_apt_packages "${apt_sources[@]}" -o APT::Install-Recommends=false -- libssl1.1
        else
            apt_options=("${apt_sources[@]}" -o APT::Get::AllowUnauthenticated=false -o Acquire::AllowInsecureRepositories=false)
            apt-get "${apt_options[@]}" update --quiet
            apt-get "${apt_options[@]}" install --no-install-recommends libssl1.1
        fi
    )
fi

# Install SqlPackage
stage=$(create_build_toolcache_stage)
trap 'rm -rf -- "$stage"' EXIT
archive_path=$(download_with_retry "https://aka.ms/sqlpackage-linux" "$stage/sqlpackage.zip")
mkdir "$stage/payload"
unzip -qq "$archive_path" -d "$stage/payload"
chmod +x "$stage/payload/sqlpackage"
validate_build_toolcache_stage "$HELPER_SCRIPTS" "$stage/payload"
publish_provisioning_tree "$HELPER_SCRIPTS" "$stage/payload" sqlpackage
link_provisioning_tool "$PROVISIONING_PREFIX/sqlpackage/sqlpackage" sqlpackage

PATH="$PROVISIONING_BIN:$PATH" invoke_tests "Tools" "SqlPackage"
