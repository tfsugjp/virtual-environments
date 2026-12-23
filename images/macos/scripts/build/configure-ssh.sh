#!/bin/bash -e -o pipefail
################################################################################
##  File:  configure-ssh.sh
##  Desc:  Configure ssh
################################################################################

ssh_dir="$HOME/.ssh"
[[ ! -L "$ssh_dir" ]] || { echo "Refusing a symlinked SSH directory" >&2; exit 1; }
mkdir -p -m 700 "$ssh_dir"
[[ -d "$ssh_dir" && "$(stat -f '%u' "$ssh_dir")" == "$(id -u)" ]] || {
    echo "The SSH directory must be owned by the current user" >&2; exit 1;
}
known_hosts="$ssh_dir/known_hosts"
[[ ! -L "$known_hosts" && ( ! -e "$known_hosts" || ( -f "$known_hosts" && "$(stat -f '%u' "$known_hosts")" == "$(id -u)" ) ) ]] || {
    echo "The known_hosts file must be a regular file owned by the current user" >&2; exit 1;
}
chmod 700 "$ssh_dir"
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
chmod 600 "$staged_known_hosts"
mv -f "$staged_known_hosts" "$known_hosts"
trap - EXIT
