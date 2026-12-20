#!/bin/bash -e
################################################################################
##  File:  install-android-sdk.sh
##  Desc:  Install Android SDK and tools
################################################################################

# Source the helpers for use with the script
source "$HELPER_SCRIPTS/os.sh"
source "$HELPER_SCRIPTS/install.sh"
source "$HELPER_SCRIPTS/etc-environment.sh"
source "$HELPER_SCRIPTS/build-toolcache.sh"

if [[ "$EUID" -ne 0 ]]; then
    echo "Android SDK installation requires root." >&2
    exit 1
fi
export PATH=/usr/sbin:/usr/bin:/sbin:/bin:/usr/local/sbin:/usr/local/bin
umask 022

# The build SDK is never writable by runners. Validate existing installations
# before running sdkmanager or modifying any files in them.
ANDROID_ROOT=/usr/local/lib/android
ANDROID_BUILD_SDK_ROOT="$ANDROID_ROOT/sdk"
validate_build_toolcache_stage "$HELPER_SCRIPTS" "$ANDROID_ROOT"
if [[ ! -e "$ANDROID_ROOT" ]]; then
    install -d -o root -g root -m 0755 -- "$ANDROID_ROOT"
fi
installer_stage=$(mktemp -d "$ANDROID_ROOT/.sdk-install.XXXXXXXX")
trap 'rm -rf -- "$installer_stage"' EXIT
mkdir -m 0700 -- "$installer_stage/home" "$installer_stage/tmp" "$installer_stage/android-user" "$installer_stage/extracted"

run_sdkmanager() {
    HOME="$installer_stage/home" TMPDIR="$installer_stage/tmp" ANDROID_USER_HOME="$installer_stage/android-user" \
        "$SDKMANAGER" --sdk_root="$ANDROID_SDK_ROOT" "$@"
}

add_filtered_installation_components() {
    local minimum_version=$1
    shift
    local tools_array=("$@")
    local item item_version

    for item in "${tools_array[@]}"; do
        # Take the last version number that appears after the last '-' or ';'
        item_version=$(echo "$item" | grep -oE '[-;][0-9.]+' | grep -oE '[0-9.]+')

        # Semver 'comparison'. Add item to components array, if item's version is greater than or equal to minimum version
        if [[ "$(printf '%s\n' "$minimum_version" "$item_version" | sort -V | head -n1)" == "$minimum_version" ]]; then
            components+=("$item")
        fi
    done
}

get_full_ndk_version() {
    local major_version=$1
    local ndk_version

    ndk_version=$(run_sdkmanager --list | grep "ndk;${major_version}\." | awk '{gsub("ndk;", ""); print $1}' | sort -V | tail -n1)
    if [[ ! "$ndk_version" =~ ^[0-9]+(\.[0-9]+)*$ ]]; then
        echo "Could not resolve Android NDK version: $major_version" >&2
        return 1
    fi
    echo "$ndk_version"
}

# Build a new SDK in private staging. Existing protected installations can
# receive additional packages after the full tree has been checked.
if [[ -e "$ANDROID_BUILD_SDK_ROOT" ]]; then
    sdk_work_root="$ANDROID_BUILD_SDK_ROOT"
else
    sdk_work_root="$installer_stage/sdk"
    mkdir -m 0755 -- "$sdk_work_root"
fi
reload_etc_environment
export PATH=/usr/sbin:/usr/bin:/sbin:/bin:/usr/local/sbin:/usr/local/bin
export ANDROID_SDK_ROOT="$sdk_work_root" ANDROID_HOME="$sdk_work_root"
unset ANDROID_NDK ANDROID_NDK_HOME ANDROID_NDK_ROOT ANDROID_NDK_LATEST_HOME

# Download the latest command line tools so that we can accept all of the licenses.
# See https://developer.android.com/studio/#command-tools
cmdline_tools_package=$(get_toolset_value '.android."cmdline-tools"')
if [[ "$cmdline_tools_package" == "latest" ]]; then
    REPOSITORY_XML_URL="https://dl.google.com/android/repository/repository2-1.xml"
    repository_xml_file=$(download_with_retry "$REPOSITORY_XML_URL" "$installer_stage/repository.xml")
    cmdline_tools_package=$(
        yq -p=xml \
        '.sdk-repository.remotePackage[] | select(."+@path" == "cmdline-tools;latest" and .channelRef."+@ref" == "channel-0").archives.archive[].complete.url | select(contains("commandlinetools-linux"))' \
        "${repository_xml_file}"
    )

    if [[ -z $cmdline_tools_package ]]; then
        echo "Failed to parse latest command-line tools version"
        exit 1
    fi
fi

if [[ ! "$cmdline_tools_package" =~ ^commandlinetools-linux-([0-9]+)_latest\.zip$ ]]; then
    echo "Unexpected Android command-line tools package: $cmdline_tools_package" >&2
    exit 1
fi
cmdline_tools_version=${BASH_REMATCH[1]}
cmdline_tools_dir="$ANDROID_SDK_ROOT/cmdline-tools"
mkdir -p -- "$cmdline_tools_dir"
version_dir="$cmdline_tools_dir/$cmdline_tools_version"
if [[ -e "$cmdline_tools_dir/latest" || -L "$cmdline_tools_dir/latest" ]]; then
    if [[ ! -L "$cmdline_tools_dir/latest" || ! $(readlink -- "$cmdline_tools_dir/latest") =~ ^[0-9]+$ ]]; then
        echo "Unexpected Android command-line tools latest entry." >&2
        exit 1
    fi
fi
if [[ ! -e "$version_dir" && ! -L "$version_dir" ]]; then
    archive_path=$(download_with_retry "https://dl.google.com/android/repository/${cmdline_tools_package}" "$installer_stage/cmdline-tools.zip")
    unzip -qq "$archive_path" -d "$installer_stage/extracted"
    validate_build_toolcache_stage "$HELPER_SCRIPTS" "$installer_stage/extracted/cmdline-tools"
    mv -T -- "$installer_stage/extracted/cmdline-tools" "$version_dir"
fi
if [[ ! -d "$version_dir" || -L "$version_dir" || ! -x "$version_dir/bin/sdkmanager" ]]; then
    echo "Invalid Android command-line tools directory: $version_dir" >&2
    exit 1
fi
ln -s -- "$cmdline_tools_version" "$installer_stage/latest-link"
mv -T -- "$installer_stage/latest-link" "$cmdline_tools_dir/latest"
SDKMANAGER="$cmdline_tools_dir/latest/bin/sdkmanager"

# Check sdk manager installation
if run_sdkmanager --list 1>/dev/null; then
    echo "Android SDK manager was installed"
else
    echo "Android SDK manager was not installed"
    exit 1
fi

# Get toolset values and prepare environment variables
minimum_build_tool_version=$(get_toolset_value '.android.build_tools_min_version')
minimum_platform_version=$(get_toolset_value '.android.platform_min_version')
android_ndk_major_default=$(get_toolset_value '.android.ndk.default')
android_ndk_major_versions=($(get_toolset_value '.android.ndk.versions[]'))
android_ndk_major_latest=(${android_ndk_major_versions[-1]})

ndk_default_full_version=$(get_full_ndk_version $android_ndk_major_default)
ndk_latest_full_version=$(get_full_ndk_version $android_ndk_major_latest)
# Prepare components for installation
extras=$(get_toolset_value '.android.extra_list[] | "extras;" + .')
addons=$(get_toolset_value '.android.addon_list[] | "add-ons;" + .')
additional=$(get_toolset_value '.android.additional_tools[]')
components=()
for component_list in "$extras" "$addons" "$additional"; do
    while IFS= read -r component; do
        [[ -z "$component" ]] || components+=("$component")
    done <<< "$component_list"
done

for ndk_major_version in "${android_ndk_major_versions[@]}"; do
    ndk_full_version=$(get_full_ndk_version $ndk_major_version)
    components+=("ndk;$ndk_full_version")
done

available_platforms=($(run_sdkmanager --list | sed -n '/Available Packages:/,/^$/p' | grep "platforms;android-[0-9]" | cut -d"|" -f 1))
all_build_tools=($(run_sdkmanager --list | grep "build-tools;" | cut -d"|" -f 1 | sort -u))
available_build_tools=()
for tool in "${all_build_tools[@]}"; do
    [[ "$tool" == *rc[0-9]* ]] || available_build_tools+=("$tool")
done

add_filtered_installation_components $minimum_platform_version "${available_platforms[@]}"
add_filtered_installation_components $minimum_build_tool_version "${available_build_tools[@]}"

# Add platform tools to the list of components to install
components+=("platform-tools")

# Install components
echo "y" | run_sdkmanager "${components[@]}"
validate_build_toolcache_stage "$HELPER_SCRIPTS" "$ANDROID_SDK_ROOT"
if [[ "$ANDROID_SDK_ROOT" != "$ANDROID_BUILD_SDK_ROOT" ]]; then
    mv -T -- "$ANDROID_SDK_ROOT" "$ANDROID_BUILD_SDK_ROOT"
fi

# The system configuration step seeds the runner's writable copy and switches
# these variables to its path after the protected build SDK is complete.
export ANDROID_SDK_ROOT="$ANDROID_BUILD_SDK_ROOT" ANDROID_HOME="$ANDROID_BUILD_SDK_ROOT"
export ANDROID_NDK="$ANDROID_SDK_ROOT/ndk/$ndk_default_full_version"
export ANDROID_NDK_HOME="$ANDROID_NDK" ANDROID_NDK_ROOT="$ANDROID_NDK"
export ANDROID_NDK_LATEST_HOME="$ANDROID_SDK_ROOT/ndk/$ndk_latest_full_version"
for name in ANDROID_SDK_ROOT ANDROID_HOME ANDROID_NDK ANDROID_NDK_HOME ANDROID_NDK_ROOT ANDROID_NDK_LATEST_HOME; do
    set_etc_environment_variable "$name" "${!name}"
done

invoke_tests "Android"
