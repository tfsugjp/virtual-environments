#!/bin/bash -e
################################################################################
##  File:  install-apache.sh
##  Desc:  Install Apache HTTP Server
################################################################################

live_host=false
case "$#:${1-}" in
    0:) ;;
    1:--live-host) live_host=true ;;
    *) echo "Usage: $0 [--live-host]" >&2; exit 2 ;;
esac

if [[ "$live_host" == true ]]; then
    source "$HELPER_SCRIPTS/install.sh"
    require_live_apt_package_installed apache2
    install_live_apt_packages apache2
    invoke_tests "WebServers" "Apache"
    exit 0
fi

# Install Apache
apt-get install apache2

# Disable apache2.service
systemctl is-active --quiet apache2.service && systemctl stop apache2.service
systemctl disable apache2.service

invoke_tests "WebServers" "Apache"
