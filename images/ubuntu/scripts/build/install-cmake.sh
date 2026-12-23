#!/bin/bash -e
################################################################################
##  File:  install-cmake.sh
##  Desc:  Install CMake
##  Supply chain security: CMake - checksum validation
################################################################################

set -e

get_cmake_release_tag() {
    printf '%s\n' "$1" | jq -er 'select(.draft == false and .prerelease == false) | .tag_name | select(type == "string")'
}

get_cmake_release_asset_url() {
    local release=$1 tag=$2 name=$3 url
    url=$(printf '%s\n' "$release" | jq -er --arg name "$name" \
        '[.assets[] | select(.name == $name) | .browser_download_url] | select(length == 1) | .[0] | select(type == "string")') || return 1
    if [[ "$url" != "https://github.com/Kitware/CMake/releases/download/$tag/$name" ]]; then
        echo "Unexpected CMake asset URL: $url" >&2
        return 1
    fi
    printf '%s\n' "$url"
}

source "$HELPER_SCRIPTS/install.sh"
source "$HELPER_SCRIPTS/os.sh"
source "$HELPER_SCRIPTS/build-toolcache.sh"
prepare_build_toolcache "$HELPER_SCRIPTS"

if is_x64; then
    cmake_arch=x86_64
elif is_arm64; then
    cmake_arch=aarch64
else
    echo "Unsupported architecture" >&2
    exit 1
fi

cmake_requested_version=$(get_toolset_value .cmake.version)
cmake_release=
if [[ "$cmake_requested_version" == latest ]]; then
    cmake_release=$(get_github_api_json "repos/Kitware/CMake/releases/latest")
    cmake_tag=$(get_cmake_release_tag "$cmake_release")
    [[ "$cmake_tag" =~ ^v[0-9]+(\.[0-9]+){1,3}$ ]] || {
        echo "Invalid CMake release tag: $cmake_tag" >&2
        exit 1
    }
    cmake_version=${cmake_tag#v}
else
    cmake_version=$cmake_requested_version
fi
[[ $cmake_version =~ ^[0-9]+(\.[0-9]+){1,3}$ ]] || {
    echo "Invalid CMake version: $cmake_version" >&2
    exit 1
}
cmake_root="$PROVISIONING_PREFIX/cmake-$cmake_version"
validate_build_toolcache_stage "$HELPER_SCRIPTS" "$cmake_root"
if [[ ! -d "$cmake_root" ]]; then
    installer_stage=$(create_build_toolcache_stage)
    trap 'rm -rf -- "$installer_stage"' EXIT
    if [[ -z "$cmake_release" ]]; then
        cmake_release=$(get_github_api_json "repos/Kitware/CMake/releases/tags/v$cmake_version")
    fi
    cmake_tag=$(get_cmake_release_tag "$cmake_release")
    [[ "$cmake_tag" == "v$cmake_version" ]] || {
        echo "Unexpected CMake release tag: $cmake_tag" >&2
        exit 1
    }
    installer_name="cmake-$cmake_version-linux-$cmake_arch.sh"
    checksum_name="cmake-$cmake_version-SHA-256.txt"
    download_url=$(get_cmake_release_asset_url "$cmake_release" "$cmake_tag" "$installer_name")
    hash_url=$(get_cmake_release_asset_url "$cmake_release" "$cmake_tag" "$checksum_name")
    installer=$(download_with_retry "$download_url" "$installer_stage/cmake.sh")
    checksums=$(download_with_retry "$hash_url" "$installer_stage/checksums.txt")
    external_hash=$(awk -v name="$installer_name" '$2 == name || $2 == "*" name { print $1 }' "$checksums")
    [[ "$external_hash" =~ ^[[:xdigit:]]{64}$ ]] || {
        echo "Invalid CMake SHA256 checksum for $installer_name" >&2
        exit 1
    }
    use_checksum_comparison "$installer" "${external_hash,,}"
    # The CMake self-extractor requires an existing prefix with --exclude-subdir.
    mkdir -m 0755 -- "$installer_stage/cmake"
    /usr/bin/bash "$installer" --prefix="$installer_stage/cmake" --exclude-subdir
    validate_build_toolcache_stage "$HELPER_SCRIPTS" "$installer_stage/cmake"
    mv -T -n -- "$installer_stage/cmake" "$cmake_root"
    [[ ! -e "$installer_stage/cmake" ]] || { echo "CMake destination already exists: $cmake_root" >&2; exit 1; }
    validate_build_toolcache_stage "$HELPER_SCRIPTS" "$cmake_root"
fi
for name in cmake ctest cpack; do
    link_provisioning_tool "$(realpath -e -- "$cmake_root/bin/$name")" "$name"
done
PATH="$PROVISIONING_BIN:$PATH" invoke_tests "Tools" "Cmake"
