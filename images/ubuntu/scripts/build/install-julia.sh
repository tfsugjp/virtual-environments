#!/bin/bash -e
################################################################################
##  File:  install-julia.sh
##  Desc:  Install Julia in the protected provisioning prefix
################################################################################

source "$HELPER_SCRIPTS/install.sh"
source "$HELPER_SCRIPTS/os.sh"
source "$HELPER_SCRIPTS/build-toolcache.sh"
prepare_build_toolcache "$HELPER_SCRIPTS"

if is_x64; then
    julia_arch=x86_64
elif is_arm64; then
    julia_arch=aarch64
else
    echo "Unsupported architecture" >&2
    exit 1
fi

installer_stage=$(create_build_toolcache_stage)
trap 'rm -rf -- "$installer_stage"' EXIT
versions=$(download_with_retry https://julialang-s3.julialang.org/bin/versions.json "$installer_stage/versions.json")
julia_version=$(jq -r --arg triplet "$julia_arch-linux-gnu" \
    '.[].files[] | select(.triplet == $triplet and (.version | contains("-") | not)).version' "$versions" | sort -V | tail -n1)
[[ $julia_version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "Invalid Julia version" >&2; exit 1; }
archive_name="julia-${julia_version}-linux-${julia_arch}.tar.gz"
archive_url=$(jq -er --arg version "$julia_version" --arg name "$archive_name" \
    '[.[$version].files[] | select(.url | endswith("/" + $name))] | if length == 1 then .[0].url else error("Invalid archive") end' "$versions")
archive_hash=$(jq -er --arg version "$julia_version" --arg name "$archive_name" \
    '[.[$version].files[] | select(.url | endswith("/" + $name))] | if length == 1 then .[0].sha256 else error("Invalid checksum") end' "$versions")
[[ $archive_url == https://julialang-s3.julialang.org/* && $archive_hash =~ ^[a-fA-F0-9]{64}$ ]] || {
    echo "Invalid Julia archive metadata" >&2
    exit 1
}

julia_root="$PROVISIONING_PREFIX/julia$julia_version"
validate_build_toolcache_stage "$HELPER_SCRIPTS" "$julia_root"
if [[ ! -d "$julia_root" ]]; then
    archive=$(download_with_retry "$archive_url" "$installer_stage/julia.tar.gz")
    use_checksum_comparison "$archive" "$archive_hash"
    mkdir "$installer_stage/julia"
    tar --no-same-owner --no-same-permissions -xzf "$archive" --strip-components=1 -C "$installer_stage/julia"
    validate_build_toolcache_stage "$HELPER_SCRIPTS" "$installer_stage/julia"
    mv -T -- "$installer_stage/julia" "$julia_root"
fi
link_provisioning_tool "$(realpath -e -- "$julia_root/bin/julia")" julia
PATH="$PROVISIONING_BIN:$PATH" invoke_tests "Tools" "Julia"
