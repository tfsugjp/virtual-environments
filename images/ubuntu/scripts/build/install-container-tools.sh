#!/bin/bash -e
################################################################################
##  File:  install-container-tools.sh
##  Desc:  Install container tools: podman, buildah and skopeo onto the image
################################################################################

# Source the helpers for use with the script
live_host=false
case "$#:${1-}" in
    0:) ;;
    1:--live-host) live_host=true ;;
    *) echo "Usage: $0 [--live-host]" >&2; exit 2 ;;
esac
if [[ $live_host == true ]]; then
    export PATH=/usr/sbin:/usr/bin:/sbin:/bin
fi
source "$HELPER_SCRIPTS/os.sh"

if [[ $live_host == true ]]; then
    source "$HELPER_SCRIPTS/install.sh"
    # Preserve existing container and AppArmor configuration and networks.
    update_live_apt_cache
    if is_ubuntu22; then
        install_live_apt_packages -- podman=3.4.4+ds1-1ubuntu1 buildah skopeo
    else
        install_live_apt_packages -- podman buildah skopeo
    fi
    invoke_tests "Tools" "Containers"
    exit 0
fi

# Pin podman due to https://github.com/actions/runner-images/issues/7753
#                   https://bugs.launchpad.net/ubuntu/+source/libpod/+bug/2024394
if is_ubuntu22; then
    install_packages=(podman=3.4.4+ds1-1ubuntu1 buildah skopeo)
else
    install_packages=(podman buildah skopeo)
fi

if is_ubuntu22_x64; then
    # Install containernetworking-plugins for Ubuntu 22 x64
    curl -fsSLO https://archive.ubuntu.com/ubuntu/pool/universe/g/golang-github-containernetworking-plugins/containernetworking-plugins_1.1.1+ds1-3build1_amd64.deb
    dpkg -i containernetworking-plugins_1.1.1+ds1-3build1_amd64.deb
fi

apt-get update
apt-get install ${install_packages[@]}

mkdir -p /etc/containers
printf 'unqualified-search-registries = ["docker.io", "quay.io"]\n' | tee /etc/containers/registries.conf

# https://github.com/actions/runner-images/issues/14230
# netavark on Ubuntu 26.04 defaults to nftables and fails name resolution
if is_ubuntu26; then
    mkdir -p /etc/containers/containers.conf.d
    printf '[network]\nfirewall_driver = "iptables"\n' | tee /etc/containers/containers.conf.d/99-fix-firewall.conf
    podman network reload --all 2>/dev/null

    # https://github.com/actions/runner-images/issues/15182
    # The pasta AppArmor profile does not let podman stop pasta, so tearing down the rootless
    # netns fails with "kill network process: permission denied" (https://bugs.launchpad.net/bugs/2154379).
    # The profile has no local/ include, so the rule is added in place.
    pasta_profile="/etc/apparmor.d/usr.bin.pasta"
    if ! grep -q 'peer=podman' "$pasta_profile"; then
        sed -i '$ i\  signal (receive) set=(term) peer=podman,' "$pasta_profile"
    fi
    apparmor_parser -r -W "$pasta_profile"
fi

invoke_tests "Tools" "Containers"
