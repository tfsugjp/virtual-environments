#!/bin/bash -e
################################################################################
##  File:  install-pypy.sh
##  Desc:  Install PyPy
################################################################################

source "$HELPER_SCRIPTS/build-toolcache.sh"
prepare_build_toolcache "$HELPER_SCRIPTS"
source "$HELPER_SCRIPTS/install.sh"
build_stage=$(create_build_toolcache_stage)
trap 'rm -rf -- "$build_stage"' EXIT

install_pypy() {
    local package_url=$1 package_tar_name package_name package_stage package_archive
    local major_version python_major pypy_major package_temp_folder python_full_version pypy_full_version
    local pypy_toolcache_path pypy_toolcache_version_path pypy_toolcache_version_arch_path

    package_tar_name=$(basename -- "$package_url")
    package_name=${package_tar_name%.tar.*}
    if [[ ! "$package_name" =~ ^[A-Za-z0-9._-]+$ ]]; then
        echo "Invalid PyPy package name: $package_name" >&2
        return 1
    fi
    package_stage=$(mktemp -d "$build_stage/pypy.XXXXXXXX")
    echo "Downloading tar archive '$package_name'"
    package_archive=$(download_with_retry "$package_url" "$package_stage/archive")
    mkdir "$package_stage/unpacked"
    tar -xf "$package_archive" --no-same-owner --no-same-permissions -C "$package_stage/unpacked"
    validate_build_toolcache_stage "$HELPER_SCRIPTS" "$package_stage"

    package_temp_folder="$package_stage/unpacked/$package_name"
    major_version=$(echo "${package_name/pypy/}" | cut -d. -f1)
    python_major="python$major_version"
    if [[ "$major_version" != 2 ]]; then
        pypy_major="pypy$major_version"
    else
        pypy_major=pypy
    fi

    python_full_version=$("$package_temp_folder/bin/$pypy_major" -c "import sys;print('{}.{}.{}'.format(sys.version_info[0],sys.version_info[1],sys.version_info[2]))")
    pypy_full_version=$("$package_temp_folder/bin/$pypy_major" -c "import sys;print('{}.{}.{}'.format(*sys.pypy_version_info[0:3]))")
    if [[ ! "$python_full_version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ || ! "$pypy_full_version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
        echo "Invalid PyPy version information." >&2
        return 1
    fi
    echo "$pypy_full_version" > "$package_temp_folder/PYPY_VERSION"

    pypy_toolcache_path="$AGENT_TOOLSDIRECTORY/PyPy"
    pypy_toolcache_version_path="$pypy_toolcache_path/$python_full_version"
    pypy_toolcache_version_arch_path="$pypy_toolcache_version_path/x64"
    if [[ -f "$pypy_toolcache_version_path/x64.complete" && -d "$pypy_toolcache_version_arch_path" ]]; then
        echo "PyPy $python_full_version is already installed."
        return 0
    fi

    publish_build_toolcache_entry "$HELPER_SCRIPTS" "$package_temp_folder" "$pypy_toolcache_version_arch_path"
    echo "Create additional symlinks required by UsePythonVersion"
    local bin="$pypy_toolcache_version_arch_path/bin"
    [[ -f "$bin/$python_major" ]] || ln -s "$pypy_major" "$bin/$python_major"
    [[ -f "$bin/python" ]] || ln -s "$python_major" "$bin/python"
    chmod +x "$bin/python" "$bin/$python_major"
    echo "Install latest Pip"
    "$bin/python" -m ensurepip
    "$bin/python" -m pip install --ignore-installed pip
    validate_build_toolcache_stage "$HELPER_SCRIPTS" "$pypy_toolcache_version_arch_path"
    touch "$pypy_toolcache_version_path/x64.complete"
}

pypy_versions_json=$(curl -fsSL https://downloads.python.org/pypy/versions.json)
toolset_versions=$(get_toolset_value '.toolcache[] | select(.name | contains("PyPy")) | .versions[]')

for toolset_version in $toolset_versions; do
    latest_major_pypy_version=$(echo "$pypy_versions_json" |
        jq -r --arg toolset_version "$toolset_version" '.[]
        | select((.python_version | startswith($toolset_version)) and .stable == true).files[]
        | select(.arch == "x64" and .platform == "linux").download_url' | head -1)
    if [[ -z "$latest_major_pypy_version" ]]; then
        echo "Failed to get PyPy version '$toolset_version'" >&2
        exit 1
    fi
    install_pypy "$latest_major_pypy_version"
done
