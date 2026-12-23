#!/bin/bash -e
################################################################################
##  File:  install-heroku.sh
##  Desc:  Install Heroku CLI. Based on instructions found here: https://devcenter.heroku.com/articles/heroku-cli
################################################################################

REPO_URL="https://cli-assets.heroku.com/channels/stable/apt"
# The primary fingerprint is pinned from Heroku's published release.key.
HEROKU_FINGERPRINT=EAB29D16009525636E0A6605868C56076B935C6E
key_file=$(mktemp)
keyring=
repo_file=
cleanup_heroku_repository() {
    rm -f -- "$key_file"
    if [[ -n "$repo_file" ]]; then rm -f -- "$repo_file"; fi
    if [[ -n "$keyring" ]]; then rm -f -- "$keyring"; fi
}
trap cleanup_heroku_repository EXIT

curl --proto '=https' --proto-redir '=https' -fsSL "$REPO_URL/release.key" -o "$key_file"
key_info=$(gpg --batch --with-colons --show-keys "$key_file")
fingerprint=$(printf '%s\n' "$key_info" | awk -F: '
    $1 == "pub" { count++; primary = 1 }
    $1 == "fpr" && primary { print $10; primary = 0 }
    END { if (count != 1) exit 1 }
')
[[ "$fingerprint" == "$HEROKU_FINGERPRINT" ]] || {
    echo "Heroku repository signing key fingerprint did not match" >&2
    exit 1
}
keyring=$(mktemp /usr/share/keyrings/heroku-XXXXXXXX.gpg)
gpg --batch --yes --dearmor --output "$keyring" "$key_file"
chmod 0644 "$keyring"
repo_file=$(mktemp /etc/apt/sources.list.d/heroku-XXXXXXXX.list)
printf 'deb [signed-by=%s] %s ./\n' "$keyring" "$REPO_URL" > "$repo_file"
chmod 0644 "$repo_file"

apt-get update
apt-get install heroku

invoke_tests "Tools" "Heroku"
