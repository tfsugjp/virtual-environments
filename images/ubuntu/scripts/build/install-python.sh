#!/bin/bash -e
################################################################################
##  File:  install-python.sh
##  Desc:  Install Python 3
################################################################################

set -e
live_host=false
case "$#:${1-}" in
    0:) ;;
    1:--live-host) live_host=true ;;
    *) echo "Usage: $0 [--live-host]" >&2; exit 2 ;;
esac

# Source the helpers for use with the script
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
source "$HELPER_SCRIPTS/build-toolcache.sh"
prepare_build_toolcache "$HELPER_SCRIPTS"
source "$HELPER_SCRIPTS/etc-environment.sh"
source "$HELPER_SCRIPTS/os.sh"
source "$HELPER_SCRIPTS/install.sh"

# Prevent inherited Python and pip settings from selecting user-controlled code
# or installation destinations during privileged provisioning.
unset PYTHONPATH PYTHONHOME PYTHONSTARTUP PYTHONINSPECT SSL_CERT_FILE SSL_CERT_DIR
for variable in ${!PIP_@} ${!PIPX_@}; do unset "$variable"; done
export PYTHONNOUSERSITE=1 PIP_CONFIG_FILE=/dev/null HOME=/root

install_python_packages() {
    if [[ "$live_host" == true ]]; then
        install_live_apt_packages -o APT::Install-Recommends=false -- "$@"
    else
        apt-get install --no-install-recommends "$@"
    fi
}

# Install Python, Python 3, pip, pip3
install_python_packages python3 python3-dev python3-pip python3-venv

if [[ "$live_host" != true ]] && ! is_ubuntu22; then
    # allow user to continue using pip
    sudo tee /etc/pip.conf > /dev/null <<EOF
[global]
break-system-packages = true
EOF
fi

# Install pipx into its own protected environment.
export PIPX_BIN_DIR="$PROVISIONING_BIN"
export PIPX_HOME="$PROVISIONING_PREFIX/pipx"
validate_build_toolcache_stage "$HELPER_SCRIPTS" "$PIPX_HOME"
mkdir -p -- "$PIPX_HOME"
/usr/bin/python3 -I -m venv "$PIPX_HOME/bootstrap"
pipx_python="$PIPX_HOME/bootstrap/bin/python3"

if is_ubuntu24; then
    # Noble ships Debian-managed packaging 24.0, which pip cannot replace for pipx 1.17.1.
    # Keep this pin for the Ubuntu 24.04 lifetime unless the distro package is upgraded.
    "$pipx_python" -I -m pip install "pipx==1.16.7"
elif is_ubuntu26; then
    # Resolute ships Debian-managed packaging 26.0, which pip cannot replace for pipx 1.17.11 (packaging>=26.3).
    # Keep this pin for the Ubuntu 26.04 lifetime unless the distro package is upgraded.
    "$pipx_python" -I -m pip install "pipx==1.17.10"
else
    "$pipx_python" -I -m pip install pipx
fi
validate_build_toolcache_stage "$HELPER_SCRIPTS" "$PIPX_HOME"
link_provisioning_tool "$PIPX_HOME/bootstrap/bin/pipx" pipx

# Test pipx
if [[ ! -x "$PROVISIONING_BIN/pipx" ]]; then
    echo "pipx was not installed or not found on PATH"
    exit 1
fi

# Live provisioning keeps the runner's existing PATH unchanged.
if [[ "$live_host" != true ]]; then
    prepend_etc_environment_path '$HOME/.local/bin'
fi

PATH="$PROVISIONING_BIN:$PATH" invoke_tests "Tools" "Python"
