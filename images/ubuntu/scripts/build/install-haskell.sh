#!/bin/bash -e
################################################################################
##  File:  install-haskell.sh
##  Desc:  Install Haskell, GHCup, Cabal and Stack
################################################################################

validate_protected_directory() {
    local path=$1 attributes owner mode
    if [[ ! -d "$path" || -L "$path" ]]; then
        echo "Refusing missing or linked system directory: $path" >&2
        return 1
    fi
    attributes=$(stat -c '%u %a' -- "$path") || return 1
    read -r owner mode <<< "$attributes"
    if [[ "$owner" != 0 || ! "$mode" =~ ^[0-7]+$ ]] || (( (8#$mode & 0022) != 0 )); then
        echo "Refusing unprotected system directory: $path" >&2
        return 1
    fi
}

validate_protected_file() {
    local path=$1 attributes owner mode links
    if [[ -L "$path" ]]; then
        echo "Refusing linked system file: $path" >&2
        return 1
    fi
    if [[ ! -e "$path" ]]; then
        return 0
    fi
    if [[ ! -f "$path" ]]; then
        echo "Refusing non-regular system file: $path" >&2
        return 1
    fi
    attributes=$(stat -c '%u %a %h' -- "$path") || return 1
    read -r owner mode links <<< "$attributes"
    if [[ "$owner" != 0 || "$links" != 1 || ! "$mode" =~ ^[0-7]+$ ]] || (( (8#$mode & 06022) != 0 )); then
        echo "Refusing unprotected system file: $path" >&2
        return 1
    fi
}

validate_ghcup_tree() {
    # The shared checker also verifies ancestors, links, hardlinks and mounts.
    /usr/bin/python3 -I "$HELPER_SCRIPTS/check-build-toolcache.py" "$1"
}

validate_ghcup_skeleton_link() {
    local link=$1 target=$2 attributes owner links
    if [[ -L "$link" ]]; then
        attributes=$(stat -c '%u %h' -- "$link") || return 1
        read -r owner links <<< "$attributes"
        if [[ "$owner" != 0 || "$links" != 1 || "$(readlink -- "$link")" != "$target" ]]; then
            echo "Refusing conflicting GHCup skeleton link: $link" >&2
            return 1
        fi
    elif [[ -e "$link" ]]; then
        echo "Refusing existing GHCup skeleton path: $link" >&2
        return 1
    fi
}

# Allow isolated tests to exercise the validation functions without installing.
if [[ "${BASH_SOURCE[0]}" != "$0" ]]; then
    return
fi

if [[ "$EUID" -ne 0 ]]; then
    echo "Haskell installation requires root." >&2
    exit 1
fi

# Do not resolve privileged commands through a runner-writable PATH.
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
set -o pipefail
umask 022
export HOME=/root USER=root LOGNAME=root
unset XDG_CONFIG_HOME XDG_CACHE_HOME XDG_DATA_HOME XDG_STATE_HOME XDG_RUNTIME_DIR
unset GHCUP_USE_XDG_DIRS SUDO_USER SUDO_UID SUDO_GID
export BOOTSTRAP_HASKELL_NONINTERACTIVE=1
export BOOTSTRAP_HASKELL_MINIMAL=1
export BOOTSTRAP_HASKELL_INSTALL_NO_STACK=1
export BOOTSTRAP_HASKELL_INSTALL_NO_STACK_HOOK=1
export GHCUP_INSTALL_BASE_PREFIX=/usr/local
export BOOTSTRAP_HASKELL_GHC_VERSION=0
ghcup_root="$GHCUP_INSTALL_BASE_PREFIX/.ghcup"
ghcup_bin="$ghcup_root/bin"
skel_link=/etc/skel/.ghcup

# Validate all paths before changing the environment or downloading scripts.
validate_ghcup_tree "$ghcup_root"
for directory in /etc /etc/skel /root /run; do
    validate_protected_directory "$directory"
done
validate_protected_file /etc/environment
validate_ghcup_skeleton_link "$skel_link" "$ghcup_root"
validate_ghcup_skeleton_link "$skel_link" "$ghcup_root"

source "$HELPER_SCRIPTS/etc-environment.sh"
source "$HELPER_SCRIPTS/build-toolcache.sh"
prepare_build_toolcache "$HELPER_SCRIPTS"
set_etc_environment_variable "BOOTSTRAP_HASKELL_NONINTERACTIVE" "$BOOTSTRAP_HASKELL_NONINTERACTIVE"
set_etc_environment_variable "GHCUP_INSTALL_BASE_PREFIX" "$GHCUP_INSTALL_BASE_PREFIX"

# Never execute a partial download or use a predictable shared temporary file.
bootstrap_dir=$(mktemp -d /run/haskell-install.XXXXXXXX)
trap 'rm -rf -- "$bootstrap_dir"' EXIT
export TMPDIR="$bootstrap_dir"
download_bootstrap() {
    curl --proto '=https' --proto-redir '=https' --tlsv1.2 -fsSL "$1" -o "$2"
}

if [[ ! -e "$ghcup_bin/ghcup" && ! -L "$ghcup_bin/ghcup" ]]; then
    download_bootstrap https://get-ghcup.haskell.org "$bootstrap_dir/ghcup.sh"
    sh "$bootstrap_dir/ghcup.sh"
    validate_ghcup_tree "$ghcup_root"
fi
if [[ ! -f "$ghcup_bin/ghcup" || ! -x "$ghcup_bin/ghcup" ]]; then
    echo "GHCup executable is missing or not executable: $ghcup_bin/ghcup" >&2
    exit 1
fi

export PATH="$ghcup_bin:$PATH"
existing_path=$(get_etc_environment_variable PATH || true)
case ":$existing_path:" in
    *":$ghcup_bin:"*) ;;
    *) set_etc_environment_variable PATH "$ghcup_bin${existing_path:+:$existing_path}" ;;
esac

available_versions=$("$ghcup_bin/ghcup" list -t ghc -r | grep -v "prerelease" | awk '{print $2}')
major_minor=$(printf '%s\n' "$available_versions" | cut -d. -f 1,2 | uniq | tail -n1)
if [[ ! "$major_minor" =~ ^[0-9]+\.[0-9]+$ ]]; then
    echo "Could not select a GHC major.minor version." >&2
    exit 1
fi
full_version=$(printf '%s\n' "$available_versions" | awk -v prefix="$major_minor." 'index($0, prefix) == 1' | tail -n1)
if [[ ! "$full_version" =~ ^[0-9]+(\.[0-9]+){2,3}$ ]]; then
    echo "Invalid GHC version: $full_version" >&2
    exit 1
fi

echo "Installing GHC $full_version..."
"$ghcup_bin/ghcup" install ghc "$full_version"
validate_ghcup_tree "$ghcup_root"
"$ghcup_bin/ghcup" set ghc "$full_version"
validate_ghcup_tree "$ghcup_root"
echo "Installing Cabal..."
"$ghcup_bin/ghcup" install cabal latest
validate_ghcup_tree "$ghcup_root"

if [[ ! -L "$skel_link" ]]; then
    ln -sT -- "$ghcup_root" "$skel_link"
fi

# Install Stack using its upstream bootstrap script.
download_bootstrap https://get.haskellstack.org/ "$bootstrap_dir/stack.sh"
bash "$bootstrap_dir/stack.sh" -f -d "$bootstrap_dir"
publish_provisioning_binary "$bootstrap_dir/stack" stack
validate_ghcup_tree "$ghcup_root"

# The test helper needs the protected system Stack binary on PATH.
PATH="$PROVISIONING_BIN:$PATH" /usr/bin/bash "$HELPER_SCRIPTS/invoke-tests.sh" Haskell
