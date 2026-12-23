#!/bin/bash -e
################################################################################
##  File:  install-ruby.sh
##  Desc:  Install Ruby requirements and ruby gems
################################################################################

ensure_ruby_directory() {
    local directory=$1
    if [[ -L "$directory" || ( -e "$directory" && ! -d "$directory" ) ]]; then
        echo "Refusing to use an unsafe Ruby directory: $directory" >&2
        return 1
    fi
    mkdir -p -- "$directory"
}

install_toolset_ruby_gems() {
    local gems=$1 live_host=$2 build_stage=$3 gem bindir wrapper fastlane=false
    [[ -n "$gems" ]] || return 0

    # Validate every name before installing anything.
    while IFS= read -r gem; do
        [[ -n "$gem" ]] || continue
        if [[ ! "$gem" =~ ^[A-Za-z0-9][A-Za-z0-9._+-]*$ ]]; then
            echo "Invalid toolset gem name: $gem" >&2
            return 1
        fi
        [[ "$gem" != fastlane ]] || fastlane=true
    done <<< "$gems"

    if [[ "$live_host" == true ]]; then
        bindir="$build_stage/gem-bin"
        mkdir -- "$bindir" || return 1
    fi
    while IFS= read -r gem; do
        [[ -n "$gem" ]] || continue
        echo "Installing gem $gem"
        if [[ "$live_host" == true ]]; then
            gem install --no-document --bindir "$bindir" "$gem" || return 1
        else
            gem install --no-document "$gem" || return 1
        fi
    done <<< "$gems"

    if [[ "$live_host" == true && "$fastlane" == true ]]; then
        wrapper="$bindir/fastlane"
        if [[ ! -f "$wrapper" || -L "$wrapper" || ! -x "$wrapper" ]]; then
            echo "Missing or unsafe Fastlane wrapper: $wrapper" >&2
            return 1
        fi
        # The publisher checks the protected file before atomically installing it.
        publish_provisioning_binary "$wrapper" fastlane || return 1
    fi
}

# Allow isolated tests to exercise directory checks without installing packages.
if [[ "${BASH_SOURCE[0]}" != "$0" ]]; then
    return
fi

set -e
live_host=false
case "$#:${1-}" in
    0:) ;;
    1:--live-host) live_host=true ;;
    *) echo "Usage: $0 [--live-host]" >&2; exit 2 ;;
esac

# Source the helpers for use with the script
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
source "$HELPER_SCRIPTS/build-toolcache.sh"
prepare_build_toolcache "$HELPER_SCRIPTS"
source "$HELPER_SCRIPTS/os.sh"
source "$HELPER_SCRIPTS/install.sh"
build_stage=$(create_build_toolcache_stage)
trap 'rm -rf -- "$build_stage"' EXIT

install_ruby_packages() {
    if [[ "$live_host" == true ]]; then
        install_live_apt_packages -- "$@"
    else
        apt-get install "$@"
    fi
}

install_ruby_packages ruby-full

# Install ruby gems from toolset
gems_to_install=$(get_toolset_value ".rubygems[] .name")
install_toolset_ruby_gems "$gems_to_install" "$live_host" "$build_stage"

# Install Ruby requirements
install_ruby_packages libz-dev openssl libssl-dev

echo "Install Ruby from toolset..."
toolset_versions=$(get_toolset_value '.toolcache[] | select(.name | contains("Ruby")) | .versions[]')
platform_version=$(get_toolset_value '.toolcache[] | select(.name | contains("Ruby")) | .platform_version')
arch=$(get_toolset_value '.toolcache[] | select(.name | contains("Ruby")) | .arch')
ruby_path="$AGENT_TOOLSDIRECTORY/Ruby"

echo "Check if Ruby hostedtoolcache folder exist..."
ensure_ruby_directory "$AGENT_TOOLSDIRECTORY"
ensure_ruby_directory "$ruby_path"

for toolset_version in ${toolset_versions[@]}; do
    download_url=$(resolve_github_release_asset_url "ruby/ruby-builder" "test(\"ruby-${toolset_version}-ubuntu-${platform_version}-${arch}.tar.gz\")" "${toolset_version}" "false" "true")
    package_tar_name="${download_url##*/}"
    ruby_version=$(echo "$package_tar_name" | cut -d'-' -f 2)
    if [[ ! "$ruby_version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
        echo "Invalid Ruby version: $ruby_version" >&2
        exit 1
    fi
    ruby_version_path="$ruby_path/$ruby_version"

    if [[ -f "$ruby_version_path/$arch.complete" && -d "$ruby_version_path/$arch" ]]; then
        echo "Ruby $ruby_version is already installed."
        continue
    fi

    echo "Downloading tar archive $package_tar_name"
    package_stage=$(mktemp -d "$build_stage/ruby.XXXXXXXX")
    package_archive_path=$(download_with_retry "$download_url" "$package_stage/archive")

    echo "Expand '$package_tar_name' to a private staging directory"
    mkdir "$package_stage/payload"
    tar -xf "$package_archive_path" --no-same-owner --no-same-permissions -C "$package_stage/payload"
    validate_build_toolcache_stage "$HELPER_SCRIPTS" "$package_stage"

    touch "$package_stage/payload/$arch.complete"
    publish_build_toolcache_entry "$HELPER_SCRIPTS" "$package_stage/payload" "$ruby_version_path"
done

invoke_tests "Tools" "Ruby"
