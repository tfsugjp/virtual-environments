#!/bin/bash -e
################################################################################
##  File:  install-nvm.sh
##  Desc:  Install Nvm
################################################################################

set -e

if [[ $# -gt 1 || (${1:-} != "" && ${1:-} != --live-host) ]]; then
    echo "Usage: $0 [--live-host]" >&2
    exit 2
fi

export PATH=/usr/sbin:/usr/bin:/sbin:/bin
source "$HELPER_SCRIPTS/build-toolcache.sh"
prepare_build_toolcache "$HELPER_SCRIPTS"
source "$HELPER_SCRIPTS/install.sh"

# Only the protected copy may be sourced during provisioning. The user's
# NVM_DIR and any existing /etc/skel/.nvm are left untouched.
nvm_root="$PROVISIONING_PREFIX/nvm"
if [[ -e "$nvm_root" || -L "$nvm_root" ]]; then
    validate_build_toolcache_stage "$HELPER_SCRIPTS" "$nvm_root"
    [[ -s "$nvm_root/nvm.sh" && ! -L "$nvm_root/nvm.sh" && -f "$nvm_root/nvm-exec" && ! -L "$nvm_root/nvm-exec" ]] || {
        echo "Incomplete existing NVM installation: $nvm_root" >&2; exit 1;
    }
else
    stage=$(create_build_toolcache_stage)
    trap 'rm -rf -- "$stage"' EXIT
    release=$(get_github_api_json "repos/nvm-sh/nvm/releases/latest")
    version=$(printf '%s\n' "$release" | jq -er '.tag_name')
    [[ "$version" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "Invalid NVM release" >&2; exit 1; }
    installer=$(download_with_retry "https://raw.githubusercontent.com/nvm-sh/nvm/$version/install.sh" "$stage/install.sh")
    # The upstream installer requires a custom NVM_DIR to already exist.
    # The enclosing staging directory remains private until publication.
    install -d -m 0755 -- "$stage/nvm"
    install -d -m 0700 -- "$stage/home"
    env -i HOME="$stage/home" PATH="$PATH" NVM_DIR="$stage/nvm" NVM_INSTALL_VERSION="$version" \
        PROFILE=/dev/null METHOD=script /usr/bin/bash "$installer"
    [[ -s "$stage/nvm/nvm.sh" && ! -L "$stage/nvm/nvm.sh" && -f "$stage/nvm/nvm-exec" && ! -L "$stage/nvm/nvm-exec" ]] || {
        echo "Incomplete NVM installation" >&2; exit 1;
    }
    chmod 0755 -- "$stage/nvm"
    rm -rf -- "$stage/nvm/test"
    validate_build_toolcache_stage "$HELPER_SCRIPTS" "$stage/nvm"
    publish_provisioning_tree "$HELPER_SCRIPTS" "$stage/nvm" nvm
fi

# User shells keep their own Node installations. The shared NVM shell code is
# read from the protected prefix; supporting scripts are copied by the user.
validate_download_path /etc/profile.d directory
validate_download_path /etc/profile.d/runner-nvm.sh
if [[ -f /etc/profile.d/runner-nvm.sh ]] && ! grep -Fxq '# Managed by runner provisioning.' /etc/profile.d/runner-nvm.sh; then
    echo "Refusing to replace an unmanaged NVM profile" >&2
    exit 1
fi
profile_tmp=$(mktemp /etc/profile.d/.runner-nvm.XXXXXXXX)
cat > "$profile_tmp" <<'PROFILE'
# Managed by runner provisioning.
if [ -n "${HOME:-}" ] && [ "$(/usr/bin/id -u)" -ne 0 ]; then
    export NVM_DIR="$HOME/.nvm"
    if [ ! -e "$NVM_DIR/nvm.sh" ]; then
        (umask 022; /usr/bin/mkdir -p "$NVM_DIR" &&
            /usr/bin/cp -n /opt/runner-provisioning/nvm/nvm.sh /opt/runner-provisioning/nvm/nvm-exec "$NVM_DIR/")
    fi
    [ -s /opt/runner-provisioning/nvm/nvm.sh ] && . /opt/runner-provisioning/nvm/nvm.sh
fi
PROFILE
chmod 0644 "$profile_tmp"
mv -T -- "$profile_tmp" /etc/profile.d/runner-nvm.sh

env -i HOME=/root PATH="$PATH" NVM_DIR="$PROVISIONING_PREFIX/nvm" \
    /bin/bash --noprofile --norc -c '. "$NVM_DIR/nvm.sh"; nvm --version'
