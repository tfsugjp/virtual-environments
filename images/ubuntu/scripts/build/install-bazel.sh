#!/bin/bash -e
################################################################################
##  File:  install-bazel.sh
##  Desc:  Install Bazel and Bazelisk (A user-friendly launcher for Bazel)
################################################################################

# Source the helpers for use with the script
source "$HELPER_SCRIPTS/install.sh"
source "$HELPER_SCRIPTS/etc-environment.sh"
source "$HELPER_SCRIPTS/build-toolcache.sh"
prepare_build_toolcache "$HELPER_SCRIPTS"
validate_local_node_tools "$HELPER_SCRIPTS"
export PATH="$PROVISIONING_BIN:$PATH"

# Install bazelisk
"$PROVISIONING_BIN/node" "$PROVISIONING_BIN/npm" install -g --prefix "$PROVISIONING_PREFIX" @bazel/bazelisk
validate_local_node_tools "$HELPER_SCRIPTS"

# Run bazelisk once to install the Bazel binary.
"$PROVISIONING_BIN/bazel" version

# Get the installed Bazel version from bazelisk
BAZEL_VERSION=$("$PROVISIONING_BIN/bazel" --version | awk '{print $2}')

# Set USE_BAZEL_FALLBACK_VERSION so that users without .bazelversion
# get the preinstalled version instead of downloading latest
set_etc_environment_variable "USE_BAZEL_FALLBACK_VERSION" "silent:${BAZEL_VERSION}"

invoke_tests "Tools" "Bazel"
