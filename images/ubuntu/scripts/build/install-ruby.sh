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

# Allow isolated tests to exercise directory checks without installing packages.
if [[ "${BASH_SOURCE[0]}" != "$0" ]]; then
    return
fi

# Source the helpers for use with the script
source $HELPER_SCRIPTS/os.sh
source $HELPER_SCRIPTS/install.sh

apt-get install ruby-full

# Install ruby gems from toolset
gems_to_install=$(get_toolset_value ".rubygems[] .name")
if [[ -n "$gems_to_install" ]]; then
    for gem in $gems_to_install; do
        echo "Installing gem $gem"
        gem install --no-document $gem
    done
fi

# Install Ruby requirements
apt-get install libz-dev openssl libssl-dev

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

    echo "Create Ruby $ruby_version directory..."
    ensure_ruby_directory "$ruby_version_path"

    echo "Downloading tar archive $package_tar_name"
    package_archive_path=$(download_with_retry "$download_url")

    echo "Expand '$package_tar_name' to the '$ruby_version_path' folder"
    tar xf "$package_archive_path" -C "$ruby_version_path"

    complete_file_path="$ruby_version_path/$arch.complete"
    if [[ ! -f $complete_file_path ]]; then
        echo "Create complete file"
        touch $complete_file_path
    fi
done

invoke_tests "Tools" "Ruby"
