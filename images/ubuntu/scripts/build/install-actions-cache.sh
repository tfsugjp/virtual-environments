#!/bin/bash -e
################################################################################
##  File:       install-actions-cache.sh
##  Desc:       Download latest release from https://github.com/actions/action-versions
##  Maintainer: #actions-runtime and @TingluoHuang
################################################################################

if (( EUID != 0 )); then
    echo "Action archive cache installation requires root." >&2
    exit 1
fi

export PATH=/usr/sbin:/usr/bin:/sbin:/bin:/usr/local/sbin:/usr/local/bin
export HOME=/root
export PSModulePath=/usr/local/share/powershell/Modules:/usr/share/powershell/Modules:/opt/microsoft/powershell/7/Modules
export AGENT_TOOLSDIRECTORY=/opt/hostedtoolcache RUNNER_TOOL_CACHE=/opt/hostedtoolcache
unset BASH_ENV ENV CDPATH CURL_HOME XDG_CONFIG_HOME XDG_CACHE_HOME XDG_DATA_HOME XDG_STATE_HOME
unset LD_PRELOAD LD_LIBRARY_PATH PYTHONPATH PYTHONHOME CURL_CA_BUNDLE SSL_CERT_FILE SSL_CERT_DIR
umask 022

source "$HELPER_SCRIPTS/build-toolcache.sh"
source "$HELPER_SCRIPTS/install.sh"
source "$HELPER_SCRIPTS/etc-environment.sh"

# Prepare directory and env variable for ACTIONS_RUNNER_ACTION_ARCHIVE_CACHE
ACTION_ARCHIVE_CACHE_DIR=/opt/actionarchivecache
validate_build_toolcache_stage "$HELPER_SCRIPTS" "$ACTION_ARCHIVE_CACHE_DIR"

# The runner only needs to read these archives. Stage updates privately on /opt.
build_stage=$(create_build_toolcache_stage)
cleanup_actions_cache_stage() {
    if [[ -e "$build_stage/.previous-tree" || -L "$build_stage/.previous-tree" ]]; then
        echo "Retaining the action cache recovery tree: $build_stage" >&2
        return
    fi
    rm -rf -- "$build_stage"
}
trap cleanup_actions_cache_stage EXIT
mkdir "$build_stage/tmp" "$build_stage/payload"
export TMPDIR="$build_stage/tmp"

# Download latest release from github.com/actions/action-versions and untar to /opt/actionarchivecache
download_url=$(resolve_github_release_asset_url "actions/action-versions" "endswith(\"action-versions.tar.gz\")" "latest")
archive_path=$(download_with_retry "$download_url" "$build_stage/archive")
tar -xzf "$archive_path" --no-same-owner --no-same-permissions -C "$build_stage/payload"
validate_build_toolcache_stage "$HELPER_SCRIPTS" "$build_stage/payload"
replace_build_tree "$HELPER_SCRIPTS" "$build_stage/payload" "$ACTION_ARCHIVE_CACHE_DIR"

echo "Setting up ACTIONS_RUNNER_ACTION_ARCHIVE_CACHE variable to ${ACTION_ARCHIVE_CACHE_DIR}"
set_etc_environment_variable "ACTIONS_RUNNER_ACTION_ARCHIVE_CACHE" "${ACTION_ARCHIVE_CACHE_DIR}"
export ACTIONS_RUNNER_ACTION_ARCHIVE_CACHE="$ACTION_ARCHIVE_CACHE_DIR"

invoke_tests "ActionArchiveCache"
