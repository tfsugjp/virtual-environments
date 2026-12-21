#!/bin/bash -e
################################################################################
##  File:  install-powershell.sh
##  Desc:  Install PowerShell Core
################################################################################

export PATH=/usr/sbin:/usr/bin:/sbin:/bin
umask 022
unset TAR_OPTIONS GZIP
live_host=false
if [[ $# -gt 1 || (${1:-} != "" && ${1:-} != --live-host) ]]; then
    echo "Usage: $0 [--live-host]" >&2
    exit 2
fi
[[ ${1:-} != --live-host ]] || live_host=true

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
if [[ "$live_host" == true && ! "$pwsh_version" =~ ^[0-9]+\.[0-9]+(\.[0-9]+)?$ ]]; then
    echo "Invalid requested PowerShell version: $pwsh_version" >&2
    exit 1
fi

# Return 0 for the requested release, 1 for an older release, and 2 for
# an unsupported or newer version. Compare numeric versions using dpkg.
compare_live_pwsh_version() {
    local installed=$1
    if [[ ! "$installed" =~ ^[0-9]+\.[0-9]+(\.[0-9]+)?$ ]]; then
        echo "Cannot determine the installed PowerShell version: $installed" >&2
        return 2
    fi
    if [[ "$installed" == "$pwsh_version" || "$installed" == "$pwsh_version".* ]]; then
        return 0
    fi
    if dpkg --compare-versions "$installed" gt "$pwsh_version"; then
        echo "Installed PowerShell $installed is newer than requested $pwsh_version; refusing to downgrade" >&2
        return 2
    fi
    if dpkg --compare-versions "$installed" lt "$pwsh_version"; then
        return 1
    fi
    echo "Cannot safely compare PowerShell versions: $installed and $pwsh_version" >&2
    return 2
}

get_live_pwsh_package_version() {
    local package_version=$1
    if [[ "$package_version" =~ ^([0-9]+:)?([0-9]+\.[0-9]+(\.[0-9]+)?)(-[0-9]+[A-Za-z0-9.+]*)?$ ]]; then
        printf '%s\n' "${BASH_REMATCH[2]}"
    else
        echo "Cannot determine the installed PowerShell package version: $package_version" >&2
        return 1
    fi
}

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

    # Only execute a binary after verifying the protected tree and link.
    if [[ -f "$pwsh_executable" && ! -L "$pwsh_executable" && -x "$pwsh_executable" ]]; then
        if ! installed_version=$("$pwsh_executable" --version); then
            echo "Cannot determine the existing PowerShell version." >&2
            exit 1
        fi
        installed_version=${installed_version#PowerShell }
        if [[ "$live_host" == true ]]; then
            if compare_live_pwsh_version "$installed_version"; then
                if [[ ! -L "$pwsh_link" ]]; then
                    ln -sT -- "$pwsh_executable" "$pwsh_link"
                fi
                echo "PowerShell version matches $pwsh_version."
                exit 0
            else
                comparison_status=$?
                [[ "$comparison_status" -eq 1 ]] || exit 1
            fi
        fi
        if [[ "$installed_version" == "$pwsh_version" || "$installed_version" == "$pwsh_version".* ]]; then
            if [[ ! -L "$pwsh_link" ]]; then
                ln -sT -- "$pwsh_executable" "$pwsh_link"
            fi
            echo "PowerShell version matches $pwsh_version."
            exit 0
        fi
    elif [[ "$live_host" == true && -e "$pwsh_install_dir" ]]; then
        echo "Incomplete existing PowerShell installation; refusing to replace $pwsh_install_dir" >&2
        exit 1
    fi

    # The stage is on the verified filesystem and never depends on TMPDIR.
    echo "Installing PowerShell $pwsh_version."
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
    if [[ "$live_host" == true ]]; then
        staged_version=$("$pwsh_download_dir/payload/pwsh" --version)
        staged_version=${staged_version#PowerShell }
        if ! compare_live_pwsh_version "$staged_version"; then
            echo "Staged PowerShell does not match requested $pwsh_version" >&2
            exit 1
        fi
    fi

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
    source "$HELPER_SCRIPTS/check-opt-permissions.sh"
    pwsh_opt_root=/opt
    pwsh_install_dir=/opt/microsoft/powershell/7
    pwsh_executable="$pwsh_install_dir/pwsh"
    pwsh_link=/usr/bin/pwsh

    check_apt_pwsh_paths() {
        local directory attributes target relative
        for directory in / /usr /usr/bin "$pwsh_opt_root"; do
            validate_opt_directory "$directory" || return 1
        done
        /usr/bin/python3 -I "$HELPER_SCRIPTS/check-build-toolcache.py" "$pwsh_install_dir" || return 1
        if [[ -L "$pwsh_link" ]]; then
            attributes=$(stat -c '%u %h' -- "$pwsh_link") || return 1
            target=$(readlink -- "$pwsh_link") || return 1
            relative=$(realpath -ms --relative-to="${pwsh_link%/*}" "$pwsh_executable") || return 1
            if [[ "$attributes" != "0 1" || ( "$target" != "$pwsh_executable" && "$target" != "$relative" ) ]]; then
                echo "Refusing conflicting PowerShell link: $pwsh_link" >&2
                return 1
            fi
        elif [[ -e "$pwsh_link" ]]; then
            echo "Refusing conflicting PowerShell file: $pwsh_link" >&2
            return 1
        fi
    }

    ensure_apt_pwsh_link() {
        if [[ ! -f "$pwsh_executable" || -L "$pwsh_executable" || ! -x "$pwsh_executable" ]]; then
            echo "PowerShell executable is missing or invalid: $pwsh_executable" >&2
            return 1
        fi
        if [[ ! -L "$pwsh_link" ]]; then
            ln -sT -- "$pwsh_executable" "$pwsh_link" || return 1
        fi
    }

    check_apt_pwsh_paths
    reinstall=false
    if package_info=$(dpkg-query -W -f='${Status}\t${Version}' powershell 2>/dev/null); then
        package_status=${package_info%%$'\t'*}
        installed_version=${package_info#*$'\t'}
        if [[ "$live_host" == true && "$package_status" != "install ok installed" &&
              "$package_status" != "hold ok installed" && "$package_status" != "deinstall ok config-files" ]]; then
            echo "Unexpected PowerShell package state: $package_status" >&2
            exit 1
        fi
        if [[ "$live_host" == true && ( "$package_status" == "install ok installed" || "$package_status" == "hold ok installed" ) ]]; then
            numeric_version=$(get_live_pwsh_package_version "$installed_version")
            if compare_live_pwsh_version "$numeric_version"; then
                if [[ -f "$pwsh_executable" && ! -L "$pwsh_executable" && -x "$pwsh_executable" ]]; then
                    ensure_apt_pwsh_link
                    echo "PowerShell version matches $pwsh_version."
                    exit 0
                fi
                if [[ "$package_status" == "hold ok installed" ]]; then
                    echo "PowerShell package is held; refusing to reinstall it" >&2
                    exit 1
                fi
                reinstall=true
            else
                comparison_status=$?
                [[ "$comparison_status" -eq 1 ]] || exit 1
                if [[ "$package_status" == "hold ok installed" ]]; then
                    echo "PowerShell package is held; refusing to update it" >&2
                    exit 1
                fi
            fi
        fi
        if [[ "$package_status" == "install ok installed" &&
              "$live_host" == false &&
              ( "$installed_version" == "$pwsh_version" || "$installed_version" == "$pwsh_version".* ) ]]; then
            if [[ -f "$pwsh_executable" && ! -L "$pwsh_executable" && -x "$pwsh_executable" ]]; then
                ensure_apt_pwsh_link
                echo "PowerShell version matches $pwsh_version."
                exit 0
            fi
            reinstall=true
        fi
    else
        query_status=$?
        if [[ "$query_status" -ne 1 ]]; then
            echo "Failed to query the PowerShell package." >&2
            exit 1
        fi
    fi
    echo "Installing PowerShell $pwsh_version."
    if [[ "$live_host" == true ]]; then
        if [[ "$pwsh_version" =~ ^[0-9]+\.[0-9]+$ ]]; then
            package_selection="powershell=${pwsh_version}.*"
        else
            package_selection="powershell=${pwsh_version}-*"
        fi
        apt_options=(--no-remove -o Dpkg::Options::=--force-confold)
        if [[ "$reinstall" == true ]]; then
            apt_options+=(--reinstall)
        fi
        simulation=$(LC_ALL=C DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l \
            apt-get -s install "${apt_options[@]}" -- "$package_selection")
        candidate_pattern='[(]([^[:space:]()]+)'
        while read -r action package remainder; do
            case "$action" in
                Remv|Purg)
                    echo "Refusing PowerShell installation that removes packages: $action $package" >&2
                    exit 1 ;;
                Inst|Conf)
                    if [[ "$package" != powershell ]]; then
                        echo "Refusing PowerShell installation that changes another package: $action $package" >&2
                        exit 1
                    fi
                    if [[ "$action" == Inst ]]; then
                        if [[ ! "$remainder" =~ $candidate_pattern ]]; then
                            echo "Cannot determine simulated PowerShell version: $remainder" >&2
                            exit 1
                        fi
                        candidate_version=$(get_live_pwsh_package_version "${BASH_REMATCH[1]}")
                        compare_live_pwsh_version "$candidate_version" || {
                            echo "Simulated PowerShell does not match requested $pwsh_version" >&2
                            exit 1
                        }
                    fi ;;
            esac
        done <<< "$simulation"
        DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l \
            apt-get install -y "${apt_options[@]}" -- "$package_selection"
        package_info=$(dpkg-query -W -f='${Status}\t${Version}' powershell)
        [[ "${package_info%%$'\t'*}" == "install ok installed" ]] || {
            echo "PowerShell package installation did not complete" >&2
            exit 1
        }
        numeric_version=$(get_live_pwsh_package_version "${package_info#*$'\t'}")
        compare_live_pwsh_version "$numeric_version" || {
            echo "Installed PowerShell does not match requested $pwsh_version" >&2
            exit 1
        }
    elif [[ "$reinstall" == true ]]; then
        DEBIAN_FRONTEND=noninteractive apt-get install -y --reinstall -- "powershell=${pwsh_version}*"
    else
        DEBIAN_FRONTEND=noninteractive apt-get install -y -- "powershell=${pwsh_version}*"
    fi
    check_apt_pwsh_paths
    ensure_apt_pwsh_link
fi
