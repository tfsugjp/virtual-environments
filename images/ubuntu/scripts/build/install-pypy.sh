#!/bin/bash -e
################################################################################
##  File:  install-pypy.sh
##  Desc:  Install PyPy
################################################################################

live_host=false
if [[ $# -gt 1 || (${1:-} != "" && ${1:-} != --live-host) ]]; then
    echo "Usage: $0 [--live-host]" >&2
    exit 2
fi
[[ ${1:-} != --live-host ]] || live_host=true

export PATH=/usr/sbin:/usr/bin:/sbin:/bin
source "$HELPER_SCRIPTS/build-toolcache.sh"
prepare_build_toolcache "$HELPER_SCRIPTS"
source "$HELPER_SCRIPTS/install.sh"
build_stage=$(create_build_toolcache_stage)
published_entry=
cleanup_pypy_install() {
    if [[ "$published_entry" =~ ^/opt/hostedtoolcache/PyPy/[0-9]+\.[0-9]+\.[0-9]+/x64$ ]]; then
        rm -rf -- "$published_entry"
        rm -f -- "$published_entry.complete"
    fi
    rm -rf -- "$build_stage"
}
trap cleanup_pypy_install EXIT

check_live_pypy_version() {
    local version=$1 path name bin incomplete=false found=false
    if [[ ! "$version" =~ ^[0-9]+\.[0-9]+$ ]]; then
        echo "Invalid PyPy version: $version" >&2
        return 2
    fi
    for path in "$AGENT_TOOLSDIRECTORY/PyPy/$version".*; do
        [[ -e "$path" || -L "$path" ]] || continue
        name=${path##*/}
        [[ "$name" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || continue
        if [[ -L "$path" || ! -d "$path" || -L "$path/x64" || ! -d "$path/x64" ||
              -L "$path/x64.complete" || ! -f "$path/x64.complete" ]]; then
            incomplete=true
            continue
        fi
        bin="$path/x64/bin"
        if [[ ! -x "$bin/python" || ! -x "$bin/python3" || ! -x "$bin/pypy3" ||
              ! -f "$path/x64/PYPY_VERSION" ]]; then
            incomplete=true
            continue
        fi
        found=true
    done
    if [[ "$found" == true ]]; then
        echo "Keeping installed PyPy for Python $version"
        return 0
    fi
    if [[ "$incomplete" == true ]]; then
        echo "Incomplete existing PyPy installation for Python $version; refusing to replace it" >&2
        return 2
    fi
    return 1
}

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
    if [[ "$live_host" == true ]]; then
        if [[ "$python_full_version" != "$toolset_version".* ||
              -e "$pypy_toolcache_version_arch_path" || -L "$pypy_toolcache_version_arch_path" ||
              -e "$pypy_toolcache_version_path/x64.complete" || -L "$pypy_toolcache_version_path/x64.complete" ]]; then
            echo "Refusing to replace an existing or unexpected PyPy entry: $pypy_toolcache_version_arch_path" >&2
            return 1
        fi
    fi
    if [[ -f "$pypy_toolcache_version_path/x64.complete" && -d "$pypy_toolcache_version_arch_path" ]]; then
        echo "PyPy $python_full_version is already installed."
        return 0
    fi

    publish_build_toolcache_entry "$HELPER_SCRIPTS" "$package_temp_folder" "$pypy_toolcache_version_arch_path"
    if [[ "$live_host" == true ]]; then
        published_entry=$pypy_toolcache_version_arch_path
    fi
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
    published_entry=
}

pypy_versions_json=
toolset_versions=$(get_toolset_value '.toolcache[] | select(.name | contains("PyPy")) | .versions[]')

for toolset_version in $toolset_versions; do
    if [[ "$live_host" == true ]]; then
        if check_live_pypy_version "$toolset_version"; then
            continue
        else
            status=$?
            [[ "$status" -eq 1 ]] || exit "$status"
        fi
    fi
    if [[ -z "$pypy_versions_json" ]]; then
        pypy_versions_json=$(curl -fsSL https://downloads.python.org/pypy/versions.json)
    fi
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
