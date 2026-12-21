#!/bin/bash -e
################################################################################
##  File:  install-microsoft-edge.sh
##  Desc:  Install Microsoft Edge and WebDriver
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

REPO_URL="https://packages.microsoft.com/repos/edge"
GPG_KEY="/usr/share/keyrings/microsoft-edge.gpg"
REPO_PATH="/etc/apt/sources.list.d/microsoft-edge.list"

if $live_host; then
    if [[ $(dpkg-query -W -f='${Status}' microsoft-edge-stable 2>/dev/null || true) != "install ok installed" ]]; then
        add_live_apt_source microsoft-edge "$REPO_URL" stable https://packages.microsoft.com/keys/microsoft.asc
        apt-get update
        install_live_apt_packages -o APT::Install-Recommends=false -- microsoft-edge-stable
    fi
else
    wget -qO- https://packages.microsoft.com/keys/microsoft.asc | gpg --dearmor > $GPG_KEY
    # Specify an arch as Microsoft repository supports armhf and arm64 as well
    echo "deb [arch=amd64 signed-by=$GPG_KEY] $REPO_URL stable main" > $REPO_PATH
    apt-get update
    apt-get install --no-install-recommends microsoft-edge-stable
    rm $GPG_KEY
    rm -f /etc/apt/sources.list.d/*edge*
    echo "microsoft-edge $REPO_URL" >> $HELPER_SCRIPTS/apt-sources.txt
fi

# Install Microsoft Edge Webdriver

EDGEDRIVER_DIR="/usr/local/share/edge_driver"
edgedriver_bin="$EDGEDRIVER_DIR/msedgedriver"

if ! $live_host; then
    mkdir -p $EDGEDRIVER_DIR
fi

edge_version=$(microsoft-edge --version | cut -d' ' -f 3)
edge_version_major=$(echo $edge_version | cut -d'.' -f 1)

if $live_host && [[ -e $EDGEDRIVER_DIR || -L $EDGEDRIVER_DIR ]]; then
    validate_download_path "$edgedriver_bin" file
    [[ -x $edgedriver_bin ]] || { echo "Incomplete Edge driver installation" >&2; exit 1; }
    installed_driver_version=$("$edgedriver_bin" --version | awk '{print $4}')
    [[ ${installed_driver_version%%.*} == "$edge_version_major" ]] || {
        echo "Existing Edge driver does not match the browser" >&2
        exit 1
    }
    ensure_live_tool_link "$edgedriver_bin" /usr/bin/msedgedriver
    set_etc_environment_variable "EDGEWEBDRIVER" "$EDGEDRIVER_DIR"
    invoke_tests "Browsers" "Edge"
    exit 0
fi

edgedriver_version_url="https://msedgedriver.microsoft.com/LATEST_RELEASE_${edge_version_major}_LINUX"
# Convert a resulting file to normal UTF-8
edgedriver_latest_version=$(curl -fsSL "$edgedriver_version_url" | iconv -f utf-16 -t utf-8 | tr -d '\r')

edgedriver_url="https://msedgedriver.microsoft.com/${edgedriver_latest_version}/edgedriver_linux64.zip"
edgedriver_archive_path=$(download_with_retry "$edgedriver_url")

if $live_host; then
    publish_live_zip "$edgedriver_archive_path" "$EDGEDRIVER_DIR" "" msedgedriver
    ensure_live_tool_link "$edgedriver_bin" /usr/bin/msedgedriver
else
    unzip -qq "$edgedriver_archive_path" -d "$EDGEDRIVER_DIR"
    chmod +x $edgedriver_bin
    ln -s $edgedriver_bin /usr/bin
fi

set_etc_environment_variable "EDGEWEBDRIVER" "${EDGEDRIVER_DIR}"

invoke_tests "Browsers" "Edge"
