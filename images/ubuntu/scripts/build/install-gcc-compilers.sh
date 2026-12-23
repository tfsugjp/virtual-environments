#!/bin/bash -e
################################################################################
##  File:  install-gcc-compilers.sh
##  Desc:  Install GNU C++ compilers
################################################################################

# Source the helpers for use with the script
live_host=false
if [[ $# -gt 1 || (${1:-} != "" && ${1:-} != --live-host) ]]; then
    echo "Usage: $0 [--live-host]" >&2
    exit 2
fi
if [[ ${1:-} == --live-host ]]; then
    live_host=true
    export PATH=/usr/sbin:/usr/bin:/sbin:/bin
fi
source $HELPER_SCRIPTS/install.sh

install_compiler_packages() {
    if [[ "$live_host" == true ]]; then
        install_live_apt_packages -- "$@"
    else
        apt-get install "$@"
    fi
}

versions=$(get_toolset_value '.gcc.versions[]')

for version in ${versions[*]}; do
    echo "Installing $version..."
    install_compiler_packages "$version"
done

invoke_tests "Tools" "gcc"
