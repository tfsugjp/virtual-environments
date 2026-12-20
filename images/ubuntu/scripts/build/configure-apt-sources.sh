#!/bin/bash -e
################################################################################
##  File:  configure-apt-sources.sh
##  Desc:  Configure apt sources with failover mirror based on cloud environment.
##         Supports Azure (azure.archive.ubuntu.com) and AWS (us-east-2.ec2.archive.ubuntu.com).
################################################################################

source "$HELPER_SCRIPTS/os.sh"

if is_ubuntu22; then
    sources_file="/etc/apt/sources.list"
else
    sources_file="/etc/apt/sources.list.d/ubuntu.sources"
fi
mirror_file="/etc/apt/apt-mirrors.txt"

if [[ ! -r "$sources_file" ]]; then
    echo "APT sources file not found: $sources_file" >&2
    exit 1
fi

# On a rerun, the original cloud URI has already been replaced by mirror+file.
# Preserve a known cloud priority from the existing mirror list in that case.
preferred_mirror=""
if grep -Eq 'http://azure\.archive\.ubuntu\.com/ubuntu/?([[:space:]]|$)' "$sources_file"; then
    preferred_mirror="http://azure.archive.ubuntu.com/ubuntu/"
elif grep -Eq 'http://us-east-2\.ec2\.archive\.ubuntu\.com/ubuntu/?([[:space:]]|$)' "$sources_file"; then
    preferred_mirror="http://us-east-2.ec2.archive.ubuntu.com/ubuntu/"
elif [[ -f "$mirror_file" ]] && grep -Fq "mirror+file:$mirror_file" "$sources_file"; then
    if grep -Eq '^http://azure\.archive\.ubuntu\.com/ubuntu/?[[:space:]]+priority:1([[:space:]]|$)' "$mirror_file"; then
        preferred_mirror="http://azure.archive.ubuntu.com/ubuntu/"
    elif grep -Eq '^http://us-east-2\.ec2\.archive\.ubuntu\.com/ubuntu/?[[:space:]]+priority:1([[:space:]]|$)' "$mirror_file"; then
        preferred_mirror="http://us-east-2.ec2.archive.ubuntu.com/ubuntu/"
    fi
fi

# Replace the list on each run rather than accumulating duplicate mirrors.
# The temporary file is created beside the destination for an atomic rename.
temporary_mirror_file=$(mktemp "$mirror_file.XXXXXX")
trap 'rm -f "$temporary_mirror_file"' EXIT
{
    if [[ -n "$preferred_mirror" ]]; then
        printf '%s\tpriority:1\n' "$preferred_mirror"
    fi
    printf 'https://archive.ubuntu.com/ubuntu/\tpriority:2\n'
    printf 'https://security.ubuntu.com/ubuntu/\tpriority:3\n'
} > "$temporary_mirror_file"
chmod 0644 "$temporary_mirror_file"
mv -f "$temporary_mirror_file" "$mirror_file"
trap - EXIT

# Also match the base image defaults, in case cloud-init has not switched the sources to the Azure mirror.
# cloud-init's fallback mirrors have no trailing slash, so it is optional.
if ! is_ubuntu22; then
    sed -i -E 's#http://(azure\.archive|archive|security|us-east-2\.ec2\.archive)\.ubuntu\.com/ubuntu/?([[:space:]]|$)#mirror+file:/etc/apt/apt-mirrors.txt\2#' "$sources_file"

    # Apt changes to survive Cloud Init
    cp -f /etc/apt/sources.list.d/ubuntu.sources /etc/cloud/templates/sources.list.ubuntu.deb822.tmpl
else
    sed -i -E 's#http://(azure\.archive|archive|security|us-east-2\.ec2\.archive)\.ubuntu\.com/ubuntu/?([[:space:]]|$)#mirror+file:/etc/apt/apt-mirrors.txt\2#' "$sources_file"

    # Apt changes to survive Cloud Init
    cp -f /etc/apt/sources.list /etc/cloud/templates/sources.list.ubuntu.tmpl
fi

# Configure APT snapshot if the timestamp is provided
if [[ -n "$APT_SNAPSHOT_TIMESTAMP" ]]; then
    echo "APT::Snapshot \"$APT_SNAPSHOT_TIMESTAMP\";" > /etc/apt/apt.conf.d/zz-snapshot
fi

echo "Configured APT repositories"
for repository_file in /etc/apt/sources.list /etc/apt/sources.list.d/*.list /etc/apt/sources.list.d/*.sources; do
    [[ -f "$repository_file" ]] || continue
    echo "--- $repository_file"
    cat "$repository_file"
done

apt-get update
echo "Configured APT mirrors"
cat "$mirror_file"
