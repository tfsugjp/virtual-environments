#!/bin/bash -e
################################################################################
##  File:  install-google-chrome.sh
##  Desc:  Install google-chrome, chromedriver and chromium
################################################################################

# Source the helpers for use with the script
source $HELPER_SCRIPTS/install.sh
source $HELPER_SCRIPTS/etc-environment.sh

live_host=false
if [[ $# -gt 1 || (${1:-} != "" && ${1:-} != --live-host) ]]; then
    echo "Usage: $0 [--live-host]" >&2
    exit 2
fi
if [[ ${1:-} == --live-host ]]; then
    live_host=true
    source "$HELPER_SCRIPTS/live-apt-sources.sh"
    prepare_live_apt_sources
fi

get_chromium_revision() {
    local chrome_revision=$1

    # Take the first part of the revision variable to search not only for a specific version,
    # but also for similar ones, so that we can get a previous one if the required revision is not found
    chrome_revision_prefix=${chrome_revision:0:${#chrome_revision}/2+1}
    SEARCH_URL="https://www.googleapis.com/storage/v1/b/chromium-browser-snapshots/o?delimiter=/&prefix=Linux_x64"
    # Revision can include a hash instead of a number. Need to filter it out https://github.com/actions/runner-images/issues/5256
    revisions_available=$(curl -s $SEARCH_URL/${chrome_revision_prefix} | jq -r '.prefixes[]' | grep -E "Linux_x64\/[0-9]+\/"| cut -d "/" -f 2 | sort --version-sort)

    # If required Chromium revision is not found in the list
    # we should have to decrement the revision number until we find one.
    # This is mentioned in the documentation we use for this installation:
    # https://www.chromium.org/getting-involved/download-chromium
    latest_valid_revision=$(echo $revisions_available | cut -f 1 -d " ")
    for revision in $revisions_available; do
        if [ "$chrome_revision" -lt "$revision" ]; then
          break
        fi

        latest_valid_revision=$revision
    done

    echo $latest_valid_revision
}

# Download and install Google Chrome
CHROME_DEB_URL="https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb"
if ! $live_host || [[ $(dpkg-query -W -f='${Status}' google-chrome-stable 2>/dev/null || true) != "install ok installed" ]]; then
    if $live_host; then
        # The package's post-install scripts can create a Google source and
        # cron job. Never let them replace an existing host configuration.
        shopt -s nullglob
        chrome_config=(/etc/apt/sources.list.d/google-chrome* /etc/cron.daily/google-chrome /etc/default/google-chrome)
        shopt -u nullglob
        [[ ${#chrome_config[@]} -eq 0 ]] || {
            echo "Existing Chrome configuration requires manual installation" >&2
            exit 1
        }
    fi
    chrome_deb_path=$(download_with_retry "$CHROME_DEB_URL")
    if $live_host; then
        install_live_apt_packages -- "$chrome_deb_path"
    else
        apt-get install "$chrome_deb_path" -f
    fi
fi
set_etc_environment_variable "CHROME_BIN" "/usr/bin/google-chrome"

# Remove Google Chrome repo. The glob covers the legacy .list and the deb822 .sources layouts.
# Keep /etc/default/google-chrome: its repo_add_once="false" is what stops the repo coming back.
if ! $live_host; then
    rm -f /etc/cron.daily/google-chrome /etc/apt/sources.list.d/google-chrome*
fi

# Parse Google Chrome version
full_chrome_version=$(google-chrome --product-version)
chrome_version=${full_chrome_version%.*}
echo "Chrome version is $full_chrome_version"

# Get chrome versions information
CHROME_PLATFORM="linux64"
CHROME_VERSIONS_URL="https://googlechromelabs.github.io/chrome-for-testing/latest-patch-versions-per-build-with-downloads.json"
chrome_versions_json=$(curl -fsSL "${CHROME_VERSIONS_URL}")

# Download and unpack the latest release of chromedriver
chromedriver_version=$(echo "${chrome_versions_json}" | jq -r '.builds["'"$chrome_version"'"].version')
chromedriver_url=$(echo "${chrome_versions_json}" | jq -r '.builds["'"$chrome_version"'"].downloads.chromedriver[] | select(.platform=="'"${CHROME_PLATFORM}"'").url')
CHROMEDRIVER_DIR="/usr/local/share/chromedriver-linux64"
chromedriver_bin="$CHROMEDRIVER_DIR/chromedriver"

echo "Installing chromedriver version $chromedriver_version"
if $live_host && [[ -e $CHROMEDRIVER_DIR || -L $CHROMEDRIVER_DIR ]]; then
    validate_download_path "$chromedriver_bin" file
    [[ -x $chromedriver_bin ]] || { echo "Incomplete Chrome driver installation" >&2; exit 1; }
    installed_driver_version=$("$chromedriver_bin" --version | awk '{print $2}')
    [[ ${installed_driver_version%%.*} == "${full_chrome_version%%.*}" ]] || {
        echo "Existing Chrome driver does not match the browser" >&2
        exit 1
    }
else
    driver_archive_path=$(download_with_retry "$chromedriver_url")
    if $live_host; then
        publish_live_zip "$driver_archive_path" "$CHROMEDRIVER_DIR" chromedriver-linux64 chromedriver
    else
        unzip -qq "$driver_archive_path" -d /usr/local/share
        chmod +x $chromedriver_bin
    fi
fi
if $live_host; then
    ensure_live_tool_link "$chromedriver_bin" /usr/bin/chromedriver
else
    ln -s "$chromedriver_bin" /usr/bin/
fi
set_etc_environment_variable "CHROMEWEBDRIVER" "${CHROMEDRIVER_DIR}"

# Workaround for https://github.com/actions/runner-images/issues/14475
if $live_host; then
    install_live_apt_packages -- libxtst6
else
    apt-get install libxtst6
fi

# Download and unpack Chromium
chrome_revision=$(echo "${chrome_versions_json}" | jq -r '.builds["'"$chrome_version"'"].revision')
chromium_revision=$(get_chromium_revision $chrome_revision)
chromium_url="https://www.googleapis.com/download/storage/v1/b/chromium-browser-snapshots/o/Linux_x64%2F${chromium_revision}%2Fchrome-linux.zip?alt=media"
CHROMIUM_DIR="/usr/local/share/chromium"
chromium_bin="${CHROMIUM_DIR}/chrome-linux/chrome"

echo "Installing chromium revision $chromium_revision"
if $live_host && [[ -e $CHROMIUM_DIR || -L $CHROMIUM_DIR ]]; then
    validate_download_path "$chromium_bin" file
    [[ -x $chromium_bin ]] || { echo "Incomplete Chromium installation" >&2; exit 1; }
    installed_chromium_version=$("$chromium_bin" --version)
    [[ $installed_chromium_version == *" ${full_chrome_version%%.*}."* ]] || {
        echo "Existing Chromium does not match the browser major version" >&2
        exit 1
    }
else
    chromium_archive_path=$(download_with_retry "$chromium_url")
    if $live_host; then
        publish_live_zip "$chromium_archive_path" "$CHROMIUM_DIR" "" chrome-linux/chrome
    else
        mkdir $CHROMIUM_DIR
        unzip -qq "$chromium_archive_path" -d $CHROMIUM_DIR
    fi
fi
if $live_host; then
    ensure_live_tool_link "$chromium_bin" /usr/bin/chromium
    ensure_live_tool_link "$chromium_bin" /usr/bin/chromium-browser
else
    ln -s $chromium_bin /usr/bin/chromium
    ln -s $chromium_bin /usr/bin/chromium-browser
fi

invoke_tests "Browsers" "Chrome"
invoke_tests "Browsers" "Chromium"
