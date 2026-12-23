#!/bin/bash -e
################################################################################
##  File:  install-mysql.sh
##  Desc:  Install MySQL Client
################################################################################

live_host=false
case "$#:${1-}" in
    0:) ;;
    1:--live-host) live_host=true ;;
    *) echo "Usage: $0 [--live-host]" >&2; exit 2 ;;
esac

# Source the helpers for use with the script
source $HELPER_SCRIPTS/os.sh

export ACCEPT_EULA=Y

if [[ "$live_host" == true ]]; then
    # Preserve installed packages, database credentials and service state.
    source "$HELPER_SCRIPTS/install.sh"
    require_live_apt_package_installed mysql-server
    install_live_apt_packages mysql-client mysql-server libmysqlclient-dev
    invoke_tests "Databases" "MySQL"
    exit 0
fi

# Mysql setting up root password
MYSQL_ROOT_PASSWORD=root
echo "mysql-server mysql-server/root_password password $MYSQL_ROOT_PASSWORD" | debconf-set-selections
echo "mysql-server mysql-server/root_password_again password $MYSQL_ROOT_PASSWORD" | debconf-set-selections

# Install MySQL Client
apt-get install mysql-client

# Install MySQL Server
apt-get install mysql-server

# Install MySQL Dev tools
apt-get install libmysqlclient-dev

# Disable mysql.service
systemctl is-active --quiet mysql.service && systemctl stop mysql.service
systemctl disable mysql.service

invoke_tests "Databases" "MySQL"
