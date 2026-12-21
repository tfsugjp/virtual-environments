#!/bin/bash -e
################################################################################
##  File:  install-cmake.sh
##  Desc:  Install CMake
##  Supply chain security: CMake - checksum validation
################################################################################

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

cmake_version=$(get_toolset_value .cmake.version)
[[ $cmake_version =~ ^[0-9]+(\.[0-9]+){1,3}$ ]] || {
    echo "Invalid CMake version: $cmake_version" >&2
    exit 1
}
cmake_root="$PROVISIONING_PREFIX/cmake-$cmake_version"
validate_build_toolcache_stage "$HELPER_SCRIPTS" "$cmake_root"
if [[ ! -d "$cmake_root" ]]; then
    installer_stage=$(create_build_toolcache_stage)
    trap 'rm -rf -- "$installer_stage"' EXIT
    download_url=$(resolve_github_release_asset_url "Kitware/CMake" "endswith(\"inux-$cmake_arch.sh\")" "$cmake_version")
    installer=$(download_with_retry "$download_url" "$installer_stage/cmake.sh")
    hash_url=$(resolve_github_release_asset_url "Kitware/CMake" "endswith(\"SHA-256.txt\")" "$cmake_version")
    external_hash=$(get_checksum_from_url "$hash_url" "linux-$cmake_arch.sh" "SHA256")
    use_checksum_comparison "$installer" "$external_hash"
    /usr/bin/bash "$installer" --prefix="$installer_stage/cmake" --exclude-subdir
    validate_build_toolcache_stage "$HELPER_SCRIPTS" "$installer_stage/cmake"
    mv -T -- "$installer_stage/cmake" "$cmake_root"
    validate_build_toolcache_stage "$HELPER_SCRIPTS" "$cmake_root"
fi
for name in cmake ctest cpack; do
    link_provisioning_tool "$(realpath -e -- "$cmake_root/bin/$name")" "$name"
done
PATH="$PROVISIONING_BIN:$PATH" invoke_tests "Tools" "Cmake"
