#!/bin/bash -e
################################################################################
##  File:  install-google-chrome.sh
##  Desc:  Install Chrome, ChromeDriver and Chromium in the protected prefix
################################################################################

source "$HELPER_SCRIPTS/install.sh"
source "$HELPER_SCRIPTS/etc-environment.sh"
source "$HELPER_SCRIPTS/build-toolcache.sh"
source "$HELPER_SCRIPTS/live-apt-sources.sh"
source "$HELPER_SCRIPTS/os.sh"
prepare_build_toolcache "$HELPER_SCRIPTS"
if [[ $# -gt 1 || (${1:-} != "" && ${1:-} != --live-host) ]]; then
    echo "Usage: $0 [--live-host]" >&2
    exit 2
fi
is_x64 || { echo "Chrome is available only on x64" >&2; exit 1; }

prepare_live_apt_sources
installer_stage=$(create_build_toolcache_stage)
trap 'cleanup_live_apt_sources; rm -rf -- "$installer_stage"' EXIT
add_live_apt_source google-chrome https://dl.google.com/linux/chrome/deb/ stable \
    https://dl.google.com/linux/linux_signing_key.pub
update_live_apt_cache
(
    cd "$installer_stage"
    apt-get download google-chrome-stable
)
shopt -s nullglob
packages=("$installer_stage"/google-chrome-stable_*.deb)
(( ${#packages[@]} == 1 )) || { echo "Expected one Chrome package" >&2; exit 1; }
package=${packages[0]}
dependencies=$(dpkg-deb -f "$package" Depends)
plan=$(apt-get -s --no-upgrade --no-remove satisfy "$dependencies")
if grep -Eq '^(Remv|Purg|Inst [^ ]+ \[)' <<< "$plan"; then
    echo "Chrome dependencies would change an existing package" >&2
    exit 1
fi
DEBIAN_FRONTEND=noninteractive apt-get -y --no-upgrade --no-remove satisfy "$dependencies"
install_live_apt_packages -- libxtst6
mkdir "$installer_stage/extracted"
dpkg-deb -x "$package" "$installer_stage/extracted"
mv -T -- "$installer_stage/extracted/opt/google/chrome" "$installer_stage/payload"
publish_provisioning_tree "$HELPER_SCRIPTS" "$installer_stage/payload" chrome
link_provisioning_tool "$(realpath -e -- "$PROVISIONING_PREFIX/chrome/google-chrome")" google-chrome
set_etc_environment_variable CHROME_BIN "$PROVISIONING_PREFIX/chrome/google-chrome"

full_chrome_version=$(dpkg-deb -f "$package" Version)
full_chrome_version=${full_chrome_version%%-*}
[[ $full_chrome_version =~ ^[0-9]+(\.[0-9]+){3}$ ]] || { echo "Invalid Chrome version" >&2; exit 1; }
chrome_version=${full_chrome_version%.*}
versions=$(download_with_retry https://googlechromelabs.github.io/chrome-for-testing/latest-patch-versions-per-build-with-downloads.json "$installer_stage/versions.json")
driver_url=$(jq -er --arg build "$chrome_version" \
    '.builds[$build].downloads.chromedriver[] | select(.platform == "linux64").url' "$versions")
[[ $driver_url == https://storage.googleapis.com/chrome-for-testing-public/* ]] || {
    echo "Invalid ChromeDriver URL" >&2; exit 1;
}
driver_archive=$(download_with_retry "$driver_url" "$installer_stage/driver.zip")
mkdir "$installer_stage/driver"
unzip -qq "$driver_archive" -d "$installer_stage/driver"
mv -T -- "$installer_stage/driver/chromedriver-linux64" "$installer_stage/driver-payload"
publish_provisioning_tree "$HELPER_SCRIPTS" "$installer_stage/driver-payload" chromedriver
link_provisioning_tool "$PROVISIONING_PREFIX/chromedriver/chromedriver" chromedriver
set_etc_environment_variable CHROMEWEBDRIVER "$PROVISIONING_PREFIX/chromedriver"

revision=$(jq -er --arg build "$chrome_version" '.builds[$build].revision' "$versions")
[[ $revision =~ ^[0-9]+$ ]] || { echo "Invalid Chromium revision" >&2; exit 1; }
revision_prefix=${revision:0:${#revision}/2+1}
revisions=$(curl -fsSL "https://www.googleapis.com/storage/v1/b/chromium-browser-snapshots/o?delimiter=/&prefix=Linux_x64/${revision_prefix}")
chromium_revision=$(jq -r '.prefixes[] | select(test("^Linux_x64/[0-9]+/$")) | split("/")[1]' <<< "$revisions" |
    awk -v max="$revision" '$1 <= max { print }' | sort -n | tail -n1)
[[ $chromium_revision =~ ^[0-9]+$ ]] || { echo "No Chromium snapshot found" >&2; exit 1; }
chromium_url="https://www.googleapis.com/download/storage/v1/b/chromium-browser-snapshots/o/Linux_x64%2F${chromium_revision}%2Fchrome-linux.zip?alt=media"
chromium_archive=$(download_with_retry "$chromium_url" "$installer_stage/chromium.zip")
mkdir "$installer_stage/chromium-payload"
unzip -qq "$chromium_archive" -d "$installer_stage/chromium-payload"
publish_provisioning_tree "$HELPER_SCRIPTS" "$installer_stage/chromium-payload" chromium
link_provisioning_tool "$PROVISIONING_PREFIX/chromium/chrome-linux/chrome" chromium
link_provisioning_tool "$PROVISIONING_PREFIX/chromium/chrome-linux/chrome" chromium-browser

PATH="$PROVISIONING_BIN:$PATH" invoke_tests "Browsers" "Chrome"
PATH="$PROVISIONING_BIN:$PATH" invoke_tests "Browsers" "Chromium"
