#!/bin/bash -e
################################################################################
##  File:  install-selenium.sh
##  Desc:  Install selenium server
################################################################################

# Source the helpers for use with the script
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
source "$HELPER_SCRIPTS/build-toolcache.sh"
prepare_build_toolcache "$HELPER_SCRIPTS"
source "$HELPER_SCRIPTS/install.sh"
source "$HELPER_SCRIPTS/etc-environment.sh"

selenium_major_version=$(get_toolset_value '.selenium.version')

# Download Selenium server
selenium_download_url=$(resolve_github_release_asset_url "SeleniumHQ/selenium" "contains(\"selenium-server-\") and endswith(\".jar\")" "$selenium_major_version\.+" "" "true")
stage=$(create_build_toolcache_stage)
trap 'rm -rf -- "$stage"' EXIT
selenium_jar_path=$(download_with_retry "$selenium_download_url" "$stage/selenium-server.jar")
publish_provisioning_file "$HELPER_SCRIPTS" "$selenium_jar_path" selenium-server.jar 0644

# Create an empty file to retrieve selenium version
selenium_full_version=${selenium_download_url##*selenium-server-}
selenium_full_version=${selenium_full_version%.jar}
[[ "$selenium_full_version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "Invalid Selenium version" >&2; exit 1; }
touch "$stage/version"
publish_provisioning_file "$HELPER_SCRIPTS" "$stage/version" "selenium-server-$selenium_full_version" 0644

# Add SELENIUM_JAR_PATH environment variable
set_etc_environment_variable "SELENIUM_JAR_PATH" "$PROVISIONING_BIN/selenium-server.jar"

invoke_tests "Tools" "Selenium"
