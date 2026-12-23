#!/bin/bash -e
################################################################################
##  File:       install-actions-cache.sh
##  Desc:       Download latest release from https://github.com/actions/action-versions
##  Maintainer: #actions-runtime and @TingluoHuang
################################################################################

# Source the helpers for use with the script
source "$HELPER_SCRIPTS/protected-tools.sh"
prepare_slim_provisioning
source $HELPER_SCRIPTS/install.sh
source $HELPER_SCRIPTS/etc-environment.sh

# Prepare directory and env variable for ACTIONS_RUNNER_ACTION_ARCHIVE_CACHE
ACTION_ARCHIVE_CACHE_DIR=/opt/actionarchivecache
ensure_slim_protected_directory "$ACTION_ARCHIVE_CACHE_DIR"
validate_slim_protected_tree "$ACTION_ARCHIVE_CACHE_DIR"
echo "Setting up ACTIONS_RUNNER_ACTION_ARCHIVE_CACHE variable to ${ACTION_ARCHIVE_CACHE_DIR}"
set_etc_environment_variable "ACTIONS_RUNNER_ACTION_ARCHIVE_CACHE" "${ACTION_ARCHIVE_CACHE_DIR}"

# Download latest release from github.com/actions/action-versions and untar to /opt/actionarchivecache
download_url=$(resolve_github_release_asset_url "actions/action-versions" "endswith(\"action-versions.tar.gz\")" "latest")
stage=$(mktemp -d /opt/.slim-action-cache.XXXXXXXX)
[[ "$stage" == /opt/.slim-action-cache.* ]] || { echo "Invalid action cache stage" >&2; exit 1; }
cleanup_action_stage() {
    if [[ -d "$stage/previous" && ! -e "$ACTION_ARCHIVE_CACHE_DIR" ]]; then
        mv -T -- "$stage/previous" "$ACTION_ARCHIVE_CACHE_DIR" || {
            echo "Retaining action cache recovery at $stage" >&2; return 1;
        }
    fi
    rm -rf -- "$stage"
}
trap cleanup_action_stage EXIT
mkdir "$stage/payload"
archive_path=$(download_with_retry "$download_url" "$stage/archive")
tar -xzf "$archive_path" --no-same-owner --no-same-permissions -C "$stage/payload"
validate_slim_protected_tree "$stage/payload"
mv -T -- "$ACTION_ARCHIVE_CACHE_DIR" "$stage/previous"
mv -T -- "$stage/payload" "$ACTION_ARCHIVE_CACHE_DIR"
