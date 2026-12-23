#!/bin/bash -e
################################################################################
##  File:  install-rlang.sh
##  Desc:  Install R
################################################################################

set -e
live_host=false
case "$#:${1-}" in
    0:) ;;
    1:--live-host) live_host=true ;;
    *) echo "Usage: $0 [--live-host]" >&2; exit 2 ;;
esac

export PATH=/usr/sbin:/usr/bin:/sbin:/bin
source "$HELPER_SCRIPTS/install.sh"

# Keep the repository key and source outside the shared keyring directory.
validate_download_path /var/tmp directory
stage=$(mktemp -d /var/tmp/runner-cran.XXXXXXXX)
trap 'rm -rf -- "$stage"' EXIT
chmod 0755 "$stage"
mkdir -m 0700 "$stage/gnupg"
os_label=$(lsb_release -cs)
[[ "$os_label" =~ ^[a-z]+$ ]] || { echo "Invalid Ubuntu release" >&2; exit 1; }
wget -qO "$stage/key.asc" https://cloud.r-project.org/bin/linux/ubuntu/marutter_pubkey.asc
GNUPGHOME="$stage/gnupg" gpg --no-options --batch --dearmor --output "$stage/key.gpg" "$stage/key.asc"
chmod 0644 "$stage/key.gpg"
printf 'deb [signed-by=%s/key.gpg] https://cloud.r-project.org/bin/linux/ubuntu %s-cran40/\n' \
    "$stage" "$os_label" > "$stage/cran.list"
chmod 0644 "$stage/cran.list"
apt_sources=(-o "Dir::Etc::sourcelist=$stage/cran.list" -o Dir::Etc::sourceparts=/etc/apt/sources.list.d)
if [[ "$live_host" == true ]]; then
    update_live_apt_cache "${apt_sources[@]}"
    install_live_apt_packages "${apt_sources[@]}" -- r-base
else
    apt_options=("${apt_sources[@]}" -o APT::Get::AllowUnauthenticated=false -o Acquire::AllowInsecureRepositories=false)
    apt-get "${apt_options[@]}" update
    apt-get "${apt_options[@]}" install r-base
fi

invoke_tests "Tools" "R"
