#!/bin/bash -e
################################################################################
##  File:  install-codeql-bundle.sh
##  Desc:  Install CodeQL CLI Bundle to the toolcache.
################################################################################

# Source the helpers for use with the script
source "$HELPER_SCRIPTS/build-toolcache.sh"
prepare_build_toolcache "$HELPER_SCRIPTS"
source "$HELPER_SCRIPTS/install.sh"
build_stage=$(create_build_toolcache_stage)
trap 'rm -rf -- "$build_stage"' EXIT

# Retrieve the latest major version of the CodeQL Action to use in the base URL for downloading the bundle.
releases=$(curl -fsSL "https://api.github.com/repos/github/codeql-action/releases")

# Get the release tags starting with v[0-9] and sort them in descending order, then take the first major version.
codeql_action_latest_major_version=$(echo "$releases" |
    jq -r '.[].tag_name' |
    grep -E '^v[0-9]' |
    sed -E 's/^v([0-9]+).*/\1/' |
    sort -nr |
    head -n 1)
if [ -z "$codeql_action_latest_major_version" ]; then
  echo "Error: Unable to find the latest major version of the CodeQL Action."
  exit 1
fi

# Retrieve the CLI version of the latest CodeQL bundle.
base_url="$(curl -fsSL https://raw.githubusercontent.com/github/codeql-action/v"$codeql_action_latest_major_version"/src/defaults.json)"
bundle_version="$(echo "$base_url" | jq -r '.cliVersion')"
if [[ ! "$bundle_version" =~ ^[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?$ ]]; then
  echo "Invalid CodeQL bundle version: $bundle_version" >&2
  exit 1
fi
bundle_tag_name="codeql-bundle-v$bundle_version"

echo "Downloading CodeQL bundle $bundle_version..."
# Note that this is the all-platforms CodeQL bundle, to support scenarios where customers run
# different operating systems within containers.
codeql_toolcache_path="$AGENT_TOOLSDIRECTORY/CodeQL/$bundle_version/x64"
if [[ -f "$codeql_toolcache_path.complete" && -d "$codeql_toolcache_path" ]]; then
  exit 0
fi
codeql_archive=$(download_with_retry "https://github.com/github/codeql-action/releases/download/$bundle_tag_name/codeql-bundle-linux64.tar.gz" "$build_stage/archive")
mkdir "$build_stage/payload"

echo "Unpacking the downloaded CodeQL bundle archive..."
tar -xzf "$codeql_archive" --no-same-owner --no-same-permissions -C "$build_stage/payload"
publish_build_toolcache_entry "$HELPER_SCRIPTS" "$build_stage/payload" "$codeql_toolcache_path"

# Touch a file to indicate to the CodeQL Action that this bundle shipped with the toolcache. This is
# to support overriding the CodeQL version specified in defaults.json on GitHub Enterprise.
touch "$codeql_toolcache_path/pinned-version"

# Touch a file to indicate to the toolcache that setting up CodeQL is complete.
touch "$codeql_toolcache_path.complete"
