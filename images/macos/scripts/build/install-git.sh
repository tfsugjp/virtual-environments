#!/bin/bash -e -o pipefail
################################################################################
##  File:  install-git.sh
##  Desc:  Install Git and Git LFS
################################################################################

source ~/utils/utils.sh

# Remove wildcard trust from the selected Git configuration and verify the result.
remove_git_safe_wildcard() {
    local scope=$1 status
    shift
    if "$@" config "$scope" --includes --get-all safe.directory '^([*]|.*/[*])$' >/dev/null; then
        "$@" config "$scope" --unset-all safe.directory '^([*]|.*/[*])$' || return 1
    else
        status=$?
        (( status == 1 )) || return "$status"
    fi
    if "$@" config "$scope" --includes --get-all safe.directory '^([*]|.*/[*])$' >/dev/null; then
        echo "An unsafe Git wildcard remains in $scope configuration" >&2
        return 1
    else
        status=$?
        (( status == 1 )) || return "$status"
    fi
}

echo "Installing Git..."
brew_smart_install "git"

# Check the system configuration for both the system and Homebrew Git.
remove_git_safe_wildcard --system sudo /usr/bin/git
remove_git_safe_wildcard --system "$(command -v git)"
remove_git_safe_wildcard --global "$(command -v git)"

echo "Installing Git LFS"
if is_Arm64; then
    # git-lfs works fine on ARM64 images
    brew_smart_install "git-lfs"
else
    # For the Intel images git-lfs stopped to work, using pinned commit
    COMMIT=70cbd7e455267402af156a5b733a774b15ef9949
    FILE_NAME="g/git-lfs.rb"
    FORMULA_NAME="git-lfs"
    brew_install_pinned_formula "$FORMULA_NAME" "$FILE_NAME" "$COMMIT"
fi

# Update global git config
git lfs install
# Update system git config
sudo git lfs install --system

echo "Disable all the Git help messages..."
git config --global advice.pushUpdateRejected false
git config --global advice.pushNonFFCurrent false
git config --global advice.pushNonFFMatching false
git config --global advice.pushAlreadyExists false
git config --global advice.pushFetchFirst false
git config --global advice.pushNeedsForce false
git config --global advice.statusHints false
git config --global advice.statusUoption false
git config --global advice.commitBeforeMerge false
git config --global advice.resolveConflict false
git config --global advice.implicitIdentity false
git config --global advice.detachedHead false
git config --global advice.amWorkDir false
git config --global advice.rmHints false

invoke_tests "Git"
