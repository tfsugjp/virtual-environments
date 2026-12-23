#!/bin/bash -e
################################################################################
##  File:  install-nginx.sh
##  Desc:  Install Nginx
################################################################################

export PATH=/usr/sbin:/usr/bin:/sbin:/bin
live_host=false
case "$#:${1-}" in
    0:) ;;
    1:--live-host) live_host=true ;;
    *) echo "Usage: $0 [--live-host]" >&2; exit 2 ;;
esac

if [[ "$live_host" == true ]]; then
    source "$HELPER_SCRIPTS/install.sh"
    require_live_apt_package_installed nginx
    install_live_apt_packages nginx
    invoke_tests "WebServers" "Nginx"
    exit 0
fi

# Install Nginx
apt-get install nginx

# Disable nginx.service
systemctl is-active --quiet nginx.service && systemctl stop nginx.service
systemctl disable nginx.service

invoke_tests "WebServers" "Nginx"
