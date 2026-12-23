#!/bin/bash -e
################################################################################
##  File:  install-leiningen.sh
##  Desc:  Install Leiningen
################################################################################

# Source the helpers for use with the script
source "$HELPER_SCRIPTS/etc-environment.sh"
source "$HELPER_SCRIPTS/install.sh"
source "$HELPER_SCRIPTS/build-toolcache.sh"
source "$HELPER_SCRIPTS/live-apt-sources.sh"
prepare_build_toolcache "$HELPER_SCRIPTS"
export PATH="$PROVISIONING_BIN:$PATH"

installer_stage=$(create_build_toolcache_stage)
trap 'rm -rf -- "$installer_stage"' EXIT
LEIN_BIN="$PROVISIONING_BIN/lein"
download_with_retry https://raw.githubusercontent.com/technomancy/leiningen/stable/bin/lein "$installer_stage/lein" >/dev/null
install_live_tool_binary "$installer_stage/lein" "$LEIN_BIN"

# Run lein to trigger self-install
export LEIN_HOME="$PROVISIONING_PREFIX/lib/lein"
validate_build_toolcache_stage "$HELPER_SCRIPTS" "$LEIN_HOME"
install -d -m 0755 -- "$LEIN_HOME"
"$LEIN_BIN"
validate_build_toolcache_stage "$HELPER_SCRIPTS" "$LEIN_HOME"

LEIN_JAR=$(find "$LEIN_HOME" -name "leiningen-*-standalone.jar" -print -quit)
set_etc_environment_variable "LEIN_JAR" "${LEIN_JAR}"
set_etc_environment_variable "LEIN_HOME" "${LEIN_HOME}"

invoke_tests "Tools" "Leiningen"
