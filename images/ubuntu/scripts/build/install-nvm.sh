#!/bin/bash -e
################################################################################
##  File:  install-nvm.sh
##  Desc:  Install Nvm
################################################################################

set -e

live_host=false
if [[ $# -gt 1 || (${1:-} != "" && ${1:-} != --live-host) ]]; then
    echo "Usage: $0 [--live-host]" >&2
    exit 2
fi
[[ ${1:-} != --live-host ]] || live_host=true

# Source the helpers for use with the script
source $HELPER_SCRIPTS/install.sh
source $HELPER_SCRIPTS/etc-environment.sh

export NVM_DIR="/etc/skel/.nvm"

if [[ "$live_host" == true ]]; then
    export PATH=/usr/sbin:/usr/bin:/sbin:/bin
    source "$HELPER_SCRIPTS/build-toolcache.sh"
    validate_download_path /etc/skel directory
    validate_download_path /etc/environment
    for profile in /etc/skel/.bash_profile /etc/skel/.bash_login /etc/skel/.bashrc /etc/skel/.profile; do
        validate_download_path "$profile"
    done

    if [[ -e "$NVM_DIR" || -L "$NVM_DIR" ]]; then
        validate_build_toolcache_stage "$HELPER_SCRIPTS" "$NVM_DIR"
        if [[ ! -f "$NVM_DIR/nvm.sh" || -L "$NVM_DIR/nvm.sh" || ! -s "$NVM_DIR/nvm.sh" ]]; then
            echo "Incomplete existing NVM installation; refusing to replace it: $NVM_DIR" >&2
            exit 1
        fi
        echo "Keeping installed NVM: $NVM_DIR"
    else
        nvm_stage=$(mktemp -d /etc/skel/.nvm-stage.XXXXXXXX)
        trap 'rm -rf -- "$nvm_stage"' EXIT
        nvm_release=$(get_github_api_json "repos/nvm-sh/nvm/releases/latest")
        nvm_version=$(echo "$nvm_release" | jq -r '.tag_name')
        if [[ ! "$nvm_version" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
            echo "Invalid NVM release tag: $nvm_version" >&2
            exit 1
        fi
        installer=$(download_with_retry "https://raw.githubusercontent.com/nvm-sh/nvm/$nvm_version/install.sh" "$nvm_stage/install.sh")
        env -i HOME=/root PATH="$PATH" NVM_DIR="$nvm_stage/nvm" NVM_INSTALL_VERSION="$nvm_version" \
            PROFILE=/dev/null METHOD=script /usr/bin/bash "$installer"
        validate_build_toolcache_stage "$HELPER_SCRIPTS" "$nvm_stage/nvm"
        if [[ ! -f "$nvm_stage/nvm/nvm.sh" || -L "$nvm_stage/nvm/nvm.sh" || ! -s "$nvm_stage/nvm/nvm.sh" ||
              -L "$nvm_stage/nvm/alias" || -L "$nvm_stage/nvm/alias/default" ]]; then
            echo "Incomplete or unexpected staged NVM installation" >&2
            exit 1
        fi
        rm -rf -- "$nvm_stage/nvm/test"
        mkdir -p -- "$nvm_stage/nvm/alias"
        if [[ ! -e "$nvm_stage/nvm/alias/default" ]]; then
            printf 'system\n' > "$nvm_stage/nvm/alias/default"
        fi
        if [[ -e "$NVM_DIR" || -L "$NVM_DIR" ]]; then
            echo "NVM destination appeared during installation: $NVM_DIR" >&2
            exit 1
        fi
        mv -T -n -- "$nvm_stage/nvm" "$NVM_DIR"
        [[ ! -e "$nvm_stage/nvm" ]] || { echo "Could not publish NVM safely" >&2; exit 1; }
    fi

    # Leave existing environment and profile settings unchanged.
    if ! grep -Eq '^[[:space:]]*(export[[:space:]]+)?NVM_DIR=' /etc/environment; then
        printf '%s\n' 'NVM_DIR=$HOME/.nvm' >> /etc/environment
    fi
    profile_has_nvm=false
    for profile in /etc/skel/.bash_profile /etc/skel/.bash_login /etc/skel/.bashrc /etc/skel/.profile; do
        if [[ -f "$profile" ]] && grep -Fq 'nvm.sh' "$profile"; then
            profile_has_nvm=true
        fi
    done
    if [[ "$profile_has_nvm" == false ]]; then
        # Bash reads the first available login profile. Creating .bash_profile
        # would otherwise hide an existing .profile or .bash_login.
        login_profile=/etc/skel/.profile
        for profile in /etc/skel/.bash_login /etc/skel/.bash_profile; do
            if [[ -f "$profile" ]]; then
                login_profile=$profile
            fi
        done
        cat >> "$login_profile" <<'PROFILE'
if [ -z "${NVM_DIR:-}" ] || [ "$NVM_DIR" = '$HOME/.nvm' ]; then
    export NVM_DIR="$HOME/.nvm"
fi
[ -s "$NVM_DIR/nvm.sh" ] && \. "$NVM_DIR/nvm.sh"  # This loads nvm
PROFILE
    fi
    echo "Live NVM provisioning completed"
    exit 0
fi

mkdir $NVM_DIR
nvm_release=$(get_github_api_json "repos/nvm-sh/nvm/releases/latest")
nvm_version=$(echo "$nvm_release" | jq -r '.tag_name')
curl -fsSL https://raw.githubusercontent.com/nvm-sh/nvm/$nvm_version/install.sh | bash

# Remove nvm's own test suite: some file names contain non-ASCII characters
# that adduser 3.153+ (Ubuntu 26.04) rejects when copying /etc/skel
rm -rf "$NVM_DIR/test"

set_etc_environment_variable "NVM_DIR" '$HOME/.nvm'

echo '[ -s "$NVM_DIR/nvm.sh" ] && \. "$NVM_DIR/nvm.sh"  # This loads nvm' | tee -a /etc/skel/.bash_profile
[ -s "$NVM_DIR/nvm.sh" ] && \. "$NVM_DIR/nvm.sh"

invoke_tests "Tools" "nvm"

# set system node.js as default one
nvm alias default system
