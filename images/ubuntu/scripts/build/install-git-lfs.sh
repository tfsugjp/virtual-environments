#!/bin/bash -e
################################################################################
##  File:  install-git-lfs.sh
##  Desc:  Install Git-lfs
################################################################################

live_host=false
case "$#:${1-}" in
    0:) ;;
    1:--live-host) live_host=true ;;
    *) echo "Usage: $0 [--live-host]" >&2; exit 2 ;;
esac

if [[ $live_host == true ]]; then
    export PATH=/usr/sbin:/usr/bin:/sbin:/bin
    source "$HELPER_SCRIPTS/install.sh"
    # A package post-install script can run git-lfs install --system.
    # Keep that operation confined to a disposable Git configuration.
    validate_download_path /opt directory
    installer_stage=$(mktemp -d /opt/.git-lfs.XXXXXXXX)
    trap 'rm -rf -- "$installer_stage"' EXIT
    install -m 0600 /dev/null "$installer_stage/gitconfig"
    update_live_apt_cache
    (
        unset GIT_CONFIG GIT_CONFIG_COUNT GIT_CONFIG_PARAMETERS GIT_CONFIG_NOSYSTEM
        unset GIT_EXEC_PATH GIT_DIR GIT_WORK_TREE
        export GIT_CONFIG_SYSTEM="$installer_stage/gitconfig" GIT_CONFIG_GLOBAL=/dev/null HOME=/root
        install_live_apt_packages -- git-lfs
    )
    invoke_tests "Tools" "Git-lfs"
    exit 0
fi

# Source the helpers for use with the script
source "$HELPER_SCRIPTS/install.sh"

GIT_LFS_REPO="https://packagecloud.io/install/repositories/github/git-lfs"

# Install git-lfs
curl -fsSL $GIT_LFS_REPO/script.deb.sh | bash
apt-get install git-lfs

# Remove source repos
rm /etc/apt/sources.list.d/github_git-lfs.list

# Document apt source repos
echo "git-lfs $GIT_LFS_REPO" >> $HELPER_SCRIPTS/apt-sources.txt

invoke_tests "Tools" "Git-lfs"
