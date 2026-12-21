#!/bin/bash -e
################################################################################
##  File:  install-microsoft-edge.sh
##  Desc:  Install Microsoft Edge and WebDriver in the protected prefix
################################################################################

source "$HELPER_SCRIPTS/install.sh"
source "$HELPER_SCRIPTS/etc-environment.sh"
source "$HELPER_SCRIPTS/build-toolcache.sh"
source "$HELPER_SCRIPTS/live-apt-sources.sh"
prepare_build_toolcache "$HELPER_SCRIPTS"
if [[ $# -gt 1 || (${1:-} != "" && ${1:-} != --live-host) ]]; then
    echo "Usage: $0 [--live-host]" >&2
    exit 2
fi
[[ $(dpkg --print-architecture) == amd64 ]] || { echo "Edge is available only on amd64" >&2; exit 1; }

prepare_live_apt_sources
installer_stage=$(create_build_toolcache_stage)
trap 'cleanup_live_apt_sources; rm -rf -- "$installer_stage"' EXIT
add_live_apt_source microsoft-edge https://packages.microsoft.com/repos/edge stable \
    https://packages.microsoft.com/keys/microsoft.asc
update_live_apt_cache
(
    cd "$installer_stage"
    apt-get download microsoft-edge-stable
)
shopt -s nullglob
packages=("$installer_stage"/microsoft-edge-stable_*.deb)
(( ${#packages[@]} == 1 )) || { echo "Expected one Edge package" >&2; exit 1; }
package=${packages[0]}
dependencies=$(dpkg-deb -f "$package" Depends)
plan=$(apt-get -s --no-upgrade --no-remove satisfy "$dependencies")
if grep -Eq '^(Remv|Purg|Inst [^ ]+ \[)' <<< "$plan"; then
    echo "Edge dependencies would change an existing package" >&2
    exit 1
fi
DEBIAN_FRONTEND=noninteractive apt-get -y --no-upgrade --no-remove satisfy "$dependencies"
mkdir "$installer_stage/extracted"
dpkg-deb -x "$package" "$installer_stage/extracted"
mv -T -- "$installer_stage/extracted/opt/microsoft/msedge" "$installer_stage/payload"
publish_provisioning_tree "$HELPER_SCRIPTS" "$installer_stage/payload" edge
link_provisioning_tool "$(realpath -e -- "$PROVISIONING_PREFIX/edge/microsoft-edge")" microsoft-edge

edge_version=$(dpkg-deb -f "$package" Version)
edge_version=${edge_version%%-*}
[[ $edge_version =~ ^[0-9]+(\.[0-9]+){3}$ ]] || { echo "Invalid Edge version" >&2; exit 1; }
edge_major=${edge_version%%.*}
driver_version=$(curl -fsSL "https://msedgedriver.microsoft.com/LATEST_RELEASE_${edge_major}_LINUX" | iconv -f utf-16 -t utf-8 | tr -d '\r')
[[ $driver_version =~ ^[0-9]+(\.[0-9]+){3}$ && ${driver_version%%.*} == "$edge_major" ]] || {
    echo "Invalid Edge driver version" >&2
    exit 1
}
driver_archive=$(download_with_retry "https://msedgedriver.microsoft.com/${driver_version}/edgedriver_linux64.zip" "$installer_stage/driver.zip")
mkdir "$installer_stage/driver-payload"
unzip -qq "$driver_archive" -d "$installer_stage/driver-payload"
chmod 0755 "$installer_stage/driver-payload/msedgedriver"
publish_provisioning_tree "$HELPER_SCRIPTS" "$installer_stage/driver-payload" edge-driver
link_provisioning_tool "$PROVISIONING_PREFIX/edge-driver/msedgedriver" msedgedriver
set_etc_environment_variable EDGEWEBDRIVER "$PROVISIONING_PREFIX/edge-driver"

PATH="$PROVISIONING_BIN:$PATH" invoke_tests "Browsers" "Edge"
