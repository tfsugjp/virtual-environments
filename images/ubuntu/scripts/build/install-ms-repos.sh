#!/bin/bash -e
################################################################################
##  File:  install-ms-repos.sh
##  Desc:  Install official Microsoft package repos for the distribution
################################################################################

live_host=false
case "$#:${1-}" in
    0:) ;;
    1:--live-host) live_host=true ;;
    *) echo "Usage: $0 [--live-host]" >&2; exit 2 ;;
esac

if [[ "$live_host" == true ]]; then
    # Live installers use temporary signed sources for Microsoft packages.
    # Do not install a repository package into the host's APT configuration.
    source "$HELPER_SCRIPTS/install.sh"
    update_live_apt_cache
    install_live_apt_packages apt-transport-https ca-certificates curl software-properties-common
    exit 0
fi

# Wait for cloud-init before the first apt use, as it may still be rewriting the apt sources on first boot
timeout 120 cloud-init status --wait --long || true

os_label=$(lsb_release -rs)

# Install Microsoft repository
wget https://packages.microsoft.com/config/ubuntu/$os_label/packages-microsoft-prod.deb
dpkg -i packages-microsoft-prod.deb

# update
apt-get install apt-transport-https ca-certificates curl software-properties-common
apt-get update
apt-get dist-upgrade
