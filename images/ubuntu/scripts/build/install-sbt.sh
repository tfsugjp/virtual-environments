#!/bin/bash -e
################################################################################
##  File:  install-sbt.sh
##  Desc:  Install sbt
################################################################################

export PATH=/usr/sbin:/usr/bin:/sbin:/bin
source "$HELPER_SCRIPTS/build-toolcache.sh"
prepare_build_toolcache "$HELPER_SCRIPTS"
source "$HELPER_SCRIPTS/install.sh"

# Install the latest sbt 1.x release.
# sbt 2.x requires JDK 17 or above, while the default JDK on Ubuntu 22.04 is JDK 11.
# See https://github.com/actions/runner-images/issues/14236
download_url=$(resolve_github_release_asset_url "sbt/sbt" "endswith(\".tgz\")" "^1\\..+" "false" "true")
stage=$(create_build_toolcache_stage)
trap 'rm -rf -- "$stage"' EXIT
archive_path=$(download_with_retry "$download_url" "$stage/sbt.tgz")
mkdir "$stage/payload"
tar --no-same-owner --no-same-permissions --strip-components=1 -xzf "$archive_path" -C "$stage/payload"
validate_build_toolcache_stage "$HELPER_SCRIPTS" "$stage/payload"
publish_provisioning_tree "$HELPER_SCRIPTS" "$stage/payload" sbt
link_provisioning_tool "$PROVISIONING_PREFIX/sbt/bin/sbt" sbt

PATH="$PROVISIONING_BIN:$PATH" invoke_tests "Tools" "Sbt"
