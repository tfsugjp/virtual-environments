#!/bin/bash -e
################################################################################
##  File:  install-git.sh
##  Desc:  Install Git and Git-FTP
################################################################################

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

clean_provisioning_git_trust() {
    local entry user uid home
    # Never edit a user-controlled home directory as root.
    remove_git_safe_wildcard --system /usr/bin/env -i HOME=/root PATH=/usr/sbin:/usr/bin:/sbin:/bin /usr/bin/git
    remove_git_safe_wildcard --global /usr/bin/env -i HOME=/root PATH=/usr/sbin:/usr/bin:/sbin:/bin /usr/bin/git
    if [[ -n "$SUDO_USER" && "$SUDO_USER" != root ]]; then
        entry=$(/usr/bin/getent passwd "$SUDO_USER") || return 1
        IFS=: read -r user _ uid _ _ home _ <<< "$entry"
        [[ "$user" == "$SUDO_USER" && "$uid" != 0 && "$home" == /* ]] || return 1
        remove_git_safe_wildcard --global /usr/sbin/runuser -u "$user" -- /usr/bin/env -i \
            "HOME=$home" PATH=/usr/sbin:/usr/bin:/sbin:/bin /usr/bin/git
    fi
}

# Source the helpers for use with the script
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
source $HELPER_SCRIPTS/install.sh

GIT_REPO="ppa:git-core/ppa"

## Install git
add-apt-repository $GIT_REPO -y
apt-get update
apt-get install git

clean_provisioning_git_trust

# Install git-ftp
apt-get install git-ftp

# Remove source repo's
add-apt-repository --remove $GIT_REPO

# Document apt source repo's
echo "git-core $GIT_REPO" >> $HELPER_SCRIPTS/apt-sources.txt

known_hosts=/etc/ssh/ssh_known_hosts
# Pin GitHub's published Ed25519 key and verify Azure's RSA host key before use.
# GitHub: https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/githubs-ssh-key-fingerprints
# Azure: https://learn.microsoft.com/en-us/azure/devops/repos/git/use-ssh-keys-to-authenticate
azure_keys=$(ssh-keyscan -T 10 -t rsa ssh.dev.azure.com 2>/dev/null) || {
    echo "Unable to retrieve the Azure DevOps SSH host key" >&2
    exit 1
}
azure_key=
while read -r host key_type key_data _; do
    [[ "$host" == ssh.dev.azure.com && "$key_type" == ssh-rsa && "$key_data" =~ ^[A-Za-z0-9+/=]+$ ]] || continue
    fingerprint=$(printf '%s %s\n' "$key_type" "$key_data" | ssh-keygen -l -f - -E sha256 2>/dev/null | awk '{print $2}') || continue
    if [[ "$fingerprint" == 'SHA256:ohD8VZEXGWo6Ez8GSEJQ9WpafgLFsOfLOtGGQCQo6Og' ]]; then
        azure_key="$key_type $key_data"
        break
    fi
done <<< "$azure_keys"
[[ -n "$azure_key" ]] || { echo "Azure DevOps SSH host key fingerprint did not match" >&2; exit 1; }

[[ ! -L "$known_hosts" && ( ! -e "$known_hosts" || -f "$known_hosts" ) ]] || {
    echo "Refusing an unsafe known_hosts path: $known_hosts" >&2
    exit 1
}
staged_known_hosts=$(mktemp "$known_hosts.XXXXXX")
trap 'rm -f "$staged_known_hosts" "$staged_known_hosts.old"' EXIT
if [[ -f "$known_hosts" ]]; then
    awk '{print}' "$known_hosts" > "$staged_known_hosts"
fi
for host in github.com ssh.dev.azure.com; do
    matches=$(ssh-keygen -F "$host" -f "$staged_known_hosts" 2>/dev/null) || true
    if [[ -n "$matches" ]]; then
        # Removing a shared or wildcard entry could change trust for unrelated hosts.
        if ! printf '%s\n' "$matches" | awk -v host="$host" '/^#/ {next} $1 != host && $1 !~ /^\|1\|/ {exit 1}'; then
            echo "Refusing to replace a shared known_hosts entry for $host" >&2
            exit 1
        fi
        ssh-keygen -R "$host" -f "$staged_known_hosts" >/dev/null
        rm -f "$staged_known_hosts.old"
    fi
done
printf '%s\n' \
    'github.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl' \
    "ssh.dev.azure.com $azure_key" >> "$staged_known_hosts"
chmod 644 "$staged_known_hosts"
mv -f "$staged_known_hosts" "$known_hosts"
trap - EXIT
