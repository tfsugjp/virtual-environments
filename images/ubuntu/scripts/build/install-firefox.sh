#!/bin/bash -e
################################################################################
##  File:  install-firefox.sh
##  Desc:  Install Firefox and GeckoDriver in the protected prefix
################################################################################

source "$HELPER_SCRIPTS/install.sh"
source "$HELPER_SCRIPTS/etc-environment.sh"
source "$HELPER_SCRIPTS/os.sh"
source "$HELPER_SCRIPTS/build-toolcache.sh"
prepare_build_toolcache "$HELPER_SCRIPTS"
update_live_apt_cache
if apt-cache show libgtk-3-0t64 2>/dev/null | grep -q '^Package:'; then
    gtk_package=libgtk-3-0t64
    audio_package=libasound2t64
else
    gtk_package=libgtk-3-0
    audio_package=libasound2
fi
install_live_apt_packages -- "$gtk_package" "$audio_package" libdbus-glib-1-2 libxtst6 libx11-xcb1

if is_x64; then
    firefox_arch=linux64
    driver_arch=linux64
    archive_arch=linux-x86_64
elif is_arm64; then
    firefox_arch=linux64-aarch64
    driver_arch=linux-aarch64
    archive_arch=linux-aarch64
else
    echo "Unsupported architecture" >&2
    exit 1
fi

installer_stage=$(create_build_toolcache_stage)
trap 'rm -rf -- "$installer_stage"' EXIT
firefox_url="https://download.mozilla.org/?product=firefox-latest-ssl&os=$firefox_arch&lang=en-US"
firefox_effective=$(curl --proto '=https' --proto-redir '=https' -fsSL -o "$installer_stage/firefox.tar" -w '%{url_effective}' "$firefox_url")
if [[ ! $firefox_effective =~ /releases/([0-9]+\.[0-9]+(\.[0-9]+)?)/${archive_arch}/en-US/(firefox-[0-9.]+\.tar\.(xz|bz2))$ ]]; then
    echo "Unexpected Firefox download URL: $firefox_effective" >&2
    exit 1
fi
firefox_version=${BASH_REMATCH[1]}
firefox_archive=${BASH_REMATCH[3]}
firefox_hash=$(get_checksum_from_url "https://archive.mozilla.org/pub/firefox/releases/$firefox_version/SHA512SUMS" \
    "$archive_arch/en-US/$firefox_archive" SHA512)
use_checksum_comparison "$installer_stage/firefox.tar" "$firefox_hash" 512
mkdir "$installer_stage/extracted"
tar --no-same-owner --no-same-permissions -xf "$installer_stage/firefox.tar" -C "$installer_stage/extracted"
mkdir -p "$installer_stage/extracted/firefox/browser/defaults/preferences"
printf 'pref("intl.locale.requested","en_US");\n' > "$installer_stage/extracted/firefox/browser/defaults/preferences/runner-locale.js"
mv -T -- "$installer_stage/extracted/firefox" "$installer_stage/payload"
publish_provisioning_tree "$HELPER_SCRIPTS" "$installer_stage/payload" firefox
link_provisioning_tool "$PROVISIONING_PREFIX/firefox/firefox" firefox

driver_url=$(resolve_github_release_asset_url mozilla/geckodriver "test(\"${driver_arch}.tar.gz$\")" latest)
driver_archive=$(download_with_retry "$driver_url" "$installer_stage/gecko.tar.gz")
mkdir "$installer_stage/driver-payload"
tar --no-same-owner --no-same-permissions -xzf "$driver_archive" -C "$installer_stage/driver-payload"
chmod 0755 "$installer_stage/driver-payload/geckodriver"
publish_provisioning_tree "$HELPER_SCRIPTS" "$installer_stage/driver-payload" gecko-driver
link_provisioning_tool "$PROVISIONING_PREFIX/gecko-driver/geckodriver" geckodriver
set_etc_environment_variable GECKOWEBDRIVER "$PROVISIONING_PREFIX/gecko-driver"

PATH="$PROVISIONING_BIN:$PATH" invoke_tests "Browsers" "Firefox"
