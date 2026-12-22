#!/bin/bash -e
################################################################################
##  File:  install-miniconda.sh
##  Desc:  Install Miniconda in the protected provisioning prefix
################################################################################

source "$HELPER_SCRIPTS/install.sh"
source "$HELPER_SCRIPTS/os.sh"
source "$HELPER_SCRIPTS/etc-environment.sh"
source "$HELPER_SCRIPTS/build-toolcache.sh"
prepare_build_toolcache "$HELPER_SCRIPTS"

if is_x64; then
    conda_arch=x86_64
elif is_arm64; then
    conda_arch=aarch64
else
    echo "Unsupported architecture" >&2
    exit 1
fi

CONDA="$PROVISIONING_PREFIX/miniconda"
installer=-
if [[ ! -e "$CONDA" && ! -L "$CONDA" ]]; then
    installer_stage=$(create_build_toolcache_stage)
    trap 'rm -rf -- "$installer_stage"' EXIT
    installer=$(download_with_retry "https://repo.anaconda.com/miniconda/Miniconda3-latest-Linux-${conda_arch}.sh" "$installer_stage/miniconda.sh")
fi
for helper in miniconda-quarantine.py repair-protected-directories.py; do
    /usr/bin/python3 -I "$HELPER_SCRIPTS/check-build-toolcache.py" --protected-file "$HELPER_SCRIPTS/$helper"
done
/usr/bin/python3 -I -B "$HELPER_SCRIPTS/miniconda-quarantine.py" ensure "$installer"
validate_build_toolcache_stage "$HELPER_SCRIPTS" "$CONDA"
link_provisioning_tool "$(realpath -e -- "$CONDA/bin/conda")" conda
set_etc_environment_variable CONDA "$CONDA"
PATH="$PROVISIONING_BIN:$PATH" invoke_tests "Tools" "Conda"
