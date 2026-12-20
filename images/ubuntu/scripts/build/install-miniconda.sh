#!/bin/bash -e
################################################################################
##  File:  install-miniconda.sh
##  Desc:  Install miniconda
################################################################################

# Source the helpers for use with the script
source "$HELPER_SCRIPTS/etc-environment.sh"
source "$HELPER_SCRIPTS/check-opt-permissions.sh"

if [[ "$EUID" -ne 0 ]]; then
    echo "Miniconda installation requires root." >&2
    exit 1
fi
umask 022

CONDA=/usr/share/miniconda
validate_opt_directory /opt
validate_opt_directory /usr/bin
/usr/bin/python3 -I "$HELPER_SCRIPTS/check-build-toolcache.py" "$CONDA"

if [[ -e /usr/bin/conda || -L /usr/bin/conda ]]; then
    if [[ ! -L /usr/bin/conda || $(stat -c '%u' -- /usr/bin/conda) != 0 ||
          ! -f "$CONDA/bin/conda" || ! -x "$CONDA/bin/conda" ||
          $(realpath -e -- /usr/bin/conda) != "$(realpath -e -- "$CONDA/bin/conda")" ]]; then
        echo "Unsafe existing conda executable link." >&2
        exit 1
    fi
fi

if [[ -e "$CONDA" ]]; then
    if [[ ! -f "$CONDA/bin/conda" || ! -x "$CONDA/bin/conda" ]]; then
        echo "Incomplete existing Miniconda installation: $CONDA" >&2
        exit 1
    fi
else
    # The installer must never be downloaded or executed in a shared directory.
    installer_stage=$(mktemp -d /opt/.miniconda.XXXXXXXX)
    trap 'rm -rf -- "$installer_stage"' EXIT
    curl -fsSL https://repo.anaconda.com/miniconda/Miniconda3-latest-Linux-x86_64.sh -o "$installer_stage/miniconda.sh"
    bash "$installer_stage/miniconda.sh" -b -p "$CONDA"
    /usr/bin/python3 -I "$HELPER_SCRIPTS/check-build-toolcache.py" "$CONDA"
fi

set_etc_environment_variable "CONDA" "${CONDA}"

if [[ ! -L /usr/bin/conda ]]; then
    ln -s -- "$CONDA/bin/conda" /usr/bin/conda
fi

invoke_tests "Tools" "Conda"
