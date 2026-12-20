#!/bin/bash -e
################################################################################
##  File:  install-powershell.sh
##  Desc:  Install PowerShell Core
################################################################################

export PATH=/usr/sbin:/usr/bin:/sbin:/bin
umask 022
unset TAR_OPTIONS GZIP
source "$HELPER_SCRIPTS/install.sh"
source "$HELPER_SCRIPTS/os.sh"

if is_x64; then
    pwsh_arch=x64
elif is_arm64; then
    pwsh_arch=arm64
else
    echo "Unsupported architecture" >&2
    exit 1
fi

pwsh_version=$(get_toolset_value .pwsh.version)

if is_ubuntu26 || is_arm64; then
    if [[ "$EUID" -ne 0 ]]; then
        echo "PowerShell installation requires root." >&2
        exit 1
    fi
    source "$HELPER_SCRIPTS/check-opt-permissions.sh"
    pwsh_opt_root=/opt
    pwsh_install_dir=/opt/microsoft/powershell/7
    pwsh_executable="$pwsh_install_dir/pwsh"
    pwsh_link=/usr/bin/pwsh

    for directory in / "$pwsh_opt_root" /usr /usr/bin; do
        validate_opt_directory "$directory"
    done
    # Check each existing ancestor before creating or traversing it.
    for directory in "$pwsh_opt_root/microsoft" "$pwsh_opt_root/microsoft/powershell"; do
        if [[ -L "$directory" || -e "$directory" ]]; then
            validate_opt_directory "$directory"
        else
            break
        fi
    done
    if [[ -L "$pwsh_install_dir" || -e "$pwsh_install_dir" ]]; then
        /usr/bin/python3 -I "$HELPER_SCRIPTS/check-build-toolcache.py" "$pwsh_install_dir"
    fi

    check_pwsh_link() {
        local attributes target relative
        if [[ -L "$pwsh_link" ]]; then
            attributes=$(stat -c '%u %h' -- "$pwsh_link")
            target=$(readlink -- "$pwsh_link")
            relative=$(realpath -ms --relative-to="${pwsh_link%/*}" "$pwsh_executable")
            if [[ "$attributes" != "0 1" || ( "$target" != "$pwsh_executable" && "$target" != "$relative" ) ]]; then
                echo "Refusing to replace conflicting PowerShell link: $pwsh_link" >&2
                exit 1
            fi
        elif [[ -e "$pwsh_link" ]]; then
            echo "Refusing to replace existing PowerShell file: $pwsh_link" >&2
            exit 1
        fi
    }
    check_pwsh_link

    # Do not overwrite paths managed by a Debian package.
    if ! command -v dpkg-query >/dev/null 2>&1; then
        echo "Cannot check PowerShell package ownership without dpkg-query" >&2
        exit 1
    fi
    for path in "$pwsh_link" "$pwsh_install_dir" "$pwsh_install_dir/*"; do
        if dpkg-query --search "$path" >/dev/null 2>&1; then
            echo "Refusing to modify package-owned PowerShell path: $path" >&2
            exit 1
        else
            query_status=$?
            if [[ "$query_status" -ne 1 ]]; then
                echo "Failed to check PowerShell package ownership: $path" >&2
                exit 1
            fi
        fi
    done

    # The stage is on the verified filesystem and never depends on TMPDIR.
    pwsh_download_dir=$(mktemp -d "$pwsh_opt_root/.powershell.XXXXXXXX")
    published=false
    cleanup_pwsh_stage() {
        local status=$?
        if [[ "$status" -ne 0 && "$published" == true && -d "$pwsh_install_dir" ]]; then
            rm -rf -- "$pwsh_install_dir" || return 1
        fi
        if [[ "$status" -ne 0 && -d "$pwsh_download_dir/previous" ]]; then
            if ! mv -T -- "$pwsh_download_dir/previous" "$pwsh_install_dir"; then
                echo "Could not restore PowerShell from $pwsh_download_dir/previous" >&2
                return 1
            fi
        fi
        rm -rf -- "$pwsh_download_dir"
        return "$status"
    }
    trap cleanup_pwsh_stage EXIT
    export TMPDIR="$pwsh_download_dir"
    download_url=$(resolve_github_release_asset_url "PowerShell/PowerShell" "endswith(\"linux-${pwsh_arch}.tar.gz\")" "$pwsh_version" "" "true")
    archive_path=$(download_with_retry "$download_url" "$pwsh_download_dir/powershell.tar.gz")
    mkdir "$pwsh_download_dir/payload"
    tar --no-same-owner --no-same-permissions -zxf "$archive_path" -C "$pwsh_download_dir/payload"
    /usr/bin/python3 -I "$HELPER_SCRIPTS/check-build-toolcache.py" "$pwsh_download_dir/payload"
    if [[ -L "$pwsh_download_dir/payload/pwsh" || ! -f "$pwsh_download_dir/payload/pwsh" ]]; then
        echo "Refusing invalid PowerShell executable in archive." >&2
        exit 1
    fi
    chmod 0755 "$pwsh_download_dir/payload/pwsh"

    if [[ ! -d "${pwsh_install_dir%/*}" ]]; then
        install -d -m 0755 -- "${pwsh_install_dir%/*}"
    fi
    if [[ "$(stat -c '%d' -- "$pwsh_download_dir")" != "$(stat -c '%d' -- "${pwsh_install_dir%/*}")" ]]; then
        echo "PowerShell staging and installation must share a filesystem." >&2
        exit 1
    fi
    if [[ -d "$pwsh_install_dir" ]]; then
        mv -T -- "$pwsh_install_dir" "$pwsh_download_dir/previous"
    fi
    mv -T -n -- "$pwsh_download_dir/payload" "$pwsh_install_dir"
    if [[ -e "$pwsh_download_dir/payload" ]]; then
        echo "PowerShell destination already exists." >&2
        exit 1
    fi
    published=true
    /usr/bin/python3 -I "$HELPER_SCRIPTS/check-build-toolcache.py" "$pwsh_install_dir"
    check_pwsh_link
    if [[ ! -L "$pwsh_link" ]]; then
        ln -sT -- "$pwsh_executable" "$pwsh_link"
    fi
else
    apt-get install powershell=$pwsh_version*
fi
