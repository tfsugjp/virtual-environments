#!/bin/bash -e
################################################################################
##  File:  install-pipx-packages.sh
##  Desc:  Install tools via pipx
################################################################################

# Source the helpers for use with the script
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
source "$HELPER_SCRIPTS/build-toolcache.sh"
prepare_build_toolcache "$HELPER_SCRIPTS"
source "$HELPER_SCRIPTS/install.sh"

unset PYTHONPATH PYTHONHOME PYTHONSTARTUP PYTHONINSPECT SSL_CERT_FILE SSL_CERT_DIR
for variable in ${!PIP_@} ${!PIPX_@}; do unset "$variable"; done
export PYTHONNOUSERSITE=1 PIP_CONFIG_FILE=/dev/null HOME=/root
export PIPX_BIN_DIR="$PROVISIONING_BIN" PIPX_HOME="$PROVISIONING_PREFIX/pipx"
validate_build_toolcache_stage "$HELPER_SCRIPTS" "$PIPX_HOME"
pipx="$PIPX_HOME/bootstrap/bin/pipx"

pipx_packages=$(get_toolset_value ".pipx[] .package")

for package in $pipx_packages; do
    echo "Install $package into default python"
    "$pipx" install --force "$package"

    # https://docs.ansible.com/ansible/latest/installation_guide/intro_installation.html
    # Install ansible into an existing ansible-core Virtual Environment
    if [[ $package == "ansible-core" ]]; then
        "$pipx" inject "$package" ansible
    fi
done

validate_build_toolcache_stage "$HELPER_SCRIPTS" "$PIPX_HOME"
validate_provisioning_bin "$HELPER_SCRIPTS"
PATH="$PROVISIONING_BIN:$PATH" invoke_tests "Common" "PipxPackages"
