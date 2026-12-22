#!/bin/bash -e
################################################################################
##  File:  live-apt-sources.sh
##  Desc:  Use temporary APT sources without replacing host configuration
################################################################################

# Call only from a root installer with a protected PATH.
prepare_live_apt_sources() {
    [[ $EUID -eq 0 ]] || { echo "Live installation requires root" >&2; return 1; }
    validate_download_path /var/tmp directory || return 1
    live_apt_dir=$(mktemp -d /var/tmp/runner-live-apt.XXXXXXXX) || return 1
    trap cleanup_live_apt_sources EXIT
    # APT's unprivileged verifier must be able to read the public keys.
    chmod 0755 "$live_apt_dir"
    install -d -m 0755 "$live_apt_dir/sources.list.d"
    install -d -m 0700 "$live_apt_dir/gnupg"
    export GNUPGHOME="$live_apt_dir/gnupg"
    if [[ -d /etc/apt/sources.list.d ]]; then
        cp -a /etc/apt/sources.list.d/. "$live_apt_dir/sources.list.d/"
    fi
}

cleanup_live_apt_sources() {
    if [[ ${live_apt_dir:-} == /var/tmp/runner-live-apt.* && -d $live_apt_dir && ! -L $live_apt_dir ]]; then
        rm -rf -- "$live_apt_dir"
    fi
}

add_live_apt_source() {
    local name=$1 repo=$2 suite=$3 key_url=$4 component=${5-main} key source_file
    local -a existing_sources
    [[ $name =~ ^[a-z0-9-]+$ && ( $suite =~ ^[a-z0-9.-]+$ || $suite == / ) &&
       ( $component == main || -z $component ) &&
       $repo =~ ^https://[a-zA-Z0-9._:/+-]+$ && $key_url =~ ^https://[a-zA-Z0-9._:/+-]+$ ]] || {
        echo "Invalid temporary APT source" >&2
        return 1
    }
    # Keep an existing source and its signing configuration intact. Adding a
    # second Signed-By for the same repository can make APT reject its sources.
    mapfile -t existing_sources < <(grep -R -F -l -- "$repo" /etc/apt/sources.list /etc/apt/sources.list.d 2>/dev/null || true)
    if (( ${#existing_sources[@]} > 0 )); then
        if grep -i -E -q '(^|[^[:alnum:]_-])(trusted|allow-insecure|allow-weak|allow-downgrade-to-insecure)[[:space:]]*[:=][[:space:]]*(yes|true|1)' \
            -- "${existing_sources[@]}"; then
            echo "Existing APT source disables signature verification: $name" >&2
            return 1
        fi
        echo "Using existing APT source for $name"
        return 0
    fi
    key="$live_apt_dir/$name.gpg"
    source_file="$live_apt_dir/sources.list.d/runner-live-$name.list"
    [[ ! -e $key && ! -L $key && ! -e $source_file && ! -L $source_file ]] || {
        echo "Temporary APT source already exists: $name" >&2
        return 1
    }
    curl -fsSL --retry 3 "$key_url" | gpg --batch --no-options --dearmor --output "$key"
    chmod 0644 "$key"
    printf 'deb [arch=%s signed-by=%s] %s %s %s\n' "$(dpkg --print-architecture)" "$key" "$repo" "$suite" "$component" > "$source_file"
    chmod 0644 "$source_file"
}

# Apply the temporary source directory to this shell's APT commands only.
apt-get() {
    /usr/bin/apt-get \
        -o "Dir::Etc::sourceparts=$live_apt_dir/sources.list.d" \
        -o Acquire::AllowInsecureRepositories=false \
        -o Acquire::AllowWeakRepositories=false \
        -o Acquire::AllowDowngradeToInsecureRepositories=false \
        -o APT::Get::AllowUnauthenticated=false "$@"
}

# Install a new archive only when the destination does not already exist.
publish_live_zip() (
    local archive=$1 destination=$2 subdirectory=$3 executable=$4
    local parent stage extracted
    parent=$(dirname -- "$destination")
    validate_download_path "$parent" directory || return 1
    [[ ! -e $destination && ! -L $destination ]] || {
        echo "Refusing to replace existing installation: $destination" >&2
        return 1
    }
    stage=$(mktemp -d "$parent/.runner-zip.XXXXXXXX") || return 1
    trap 'rm -rf -- "$stage"' EXIT
    mkdir "$stage/unpacked"
    unzip -q "$archive" -d "$stage/unpacked"
    extracted="$stage/unpacked"
    [[ -z $subdirectory ]] || extracted="$extracted/$subdirectory"
    [[ -f $extracted/$executable && ! -L $extracted/$executable ]] || {
        echo "Archive does not contain $executable" >&2
        return 1
    }
    chmod 0755 "$extracted/$executable"
    mv -T -n -- "$extracted" "$destination"
    [[ ! -e $extracted ]] || {
        echo "Destination already exists: $destination" >&2
        return 1
    }
)

ensure_live_tool_link() {
    local target=$1 link=$2
    if [[ -L $link ]]; then
        [[ $(stat -c '%u' -- "$link") == 0 && $(readlink -- "$link") == "$target" ]] || {
            echo "Unexpected existing tool link: $link" >&2
            return 1
        }
    elif [[ -e $link ]]; then
        echo "Refusing to replace existing tool: $link" >&2
        return 1
    else
        ln -s -- "$target" "$link"
    fi
}

install_live_tool_binary() {
    local source=$1 destination=$2
    validate_download_path "$destination" file || return 1
    if [[ -e $destination ]]; then
        cmp -s -- "$source" "$destination" || {
            echo "Existing tool differs; manual maintenance required: $destination" >&2
            return 1
        }
    else
        install -m 0755 -- "$source" "$destination"
    fi
}
