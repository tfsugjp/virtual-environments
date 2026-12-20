#!/bin/bash -e
################################################################################
##  File:  install-powershell.sh
##  Desc:  Install PowerShell Core
################################################################################

# Source the helpers for use with the script
source "$HELPER_SCRIPTS/install.sh"
source "$HELPER_SCRIPTS/os.sh"

if is_x64; then
  pwsh_arch="x64"
elif is_arm64; then
  pwsh_arch="arm64"
else
  echo "Unsupported architecture"
  exit 1
fi

pwsh_version=$(get_toolset_value .pwsh.version)

if is_ubuntu26 || is_arm64; then
    # pwsh for ubuntu 26.04 is not yet available in MS apt repo, install from GitHub release tarball
    # pwsh for arm64 architecture is not available in MS apt repo, install from GitHub release tarball
    pwsh_install_dir=/opt/microsoft/powershell/7
    pwsh_executable="$pwsh_install_dir/pwsh"
    pwsh_link=/usr/bin/pwsh

    check_pwsh_link() {
        # Do not overwrite an existing executable or a link to a different installation.
        if [[ -L "$pwsh_link" ]]; then
            if [[ "$(readlink "$pwsh_link")" != "$pwsh_executable" && ! "$pwsh_link" -ef "$pwsh_executable" ]]; then
                echo "Refusing to replace conflicting PowerShell link: $pwsh_link" >&2
                exit 1
            fi
        elif [[ -e "$pwsh_link" ]]; then
            echo "Refusing to replace existing PowerShell file: $pwsh_link" >&2
            exit 1
        fi
    }
    check_pwsh_link

    # A tarball must not modify files owned by an installed Debian package.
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

    download_url=$(resolve_github_release_asset_url "PowerShell/PowerShell" "endswith(\"linux-${pwsh_arch}.tar.gz\")" "$pwsh_version" "" "true")
    archive_path=$(download_with_retry "$download_url")

    # Create the target folder where powershell will be placed
    sudo mkdir -p "$pwsh_install_dir"

    # Expand powershell to the target folder
    sudo tar zxf "$archive_path" -C "$pwsh_install_dir"

    # Set execute permissions
    sudo chmod +x "$pwsh_executable"

    # Create the link only when it is missing. Never replace an existing path.
    check_pwsh_link
    if [[ ! -L "$pwsh_link" ]]; then
        sudo ln -sT -- "$pwsh_executable" "$pwsh_link"
    fi
else
    # Install Powershell via apt
    apt-get install powershell=$pwsh_version*
fi
