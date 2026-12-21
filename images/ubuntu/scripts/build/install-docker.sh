#!/bin/bash -e
################################################################################
##  File:  install-docker.sh
##  Desc:  Install docker onto the image
##  Supply chain security: amazon-ecr-credential-helper - dynamic checksum validation
################################################################################

# Source the helpers for use with the script
source $HELPER_SCRIPTS/install.sh
source $HELPER_SCRIPTS/os.sh

live_host=false
if (( $# > 1 )); then
    echo "Usage: $0 [--live-host]" >&2
    exit 2
fi
case "${1:-}" in
    "") ;;
    --live-host) live_host=true ;;
    *) echo "Usage: $0 [--live-host]" >&2; exit 2 ;;
esac

if is_x64; then
  docker_arch="amd64"
elif is_arm64; then
  docker_arch="arm64"
else
  echo "Unsupported architecture"
  exit 1
fi

REPO_URL="https://download.docker.com/linux/ubuntu"
GPG_KEY="/usr/share/keyrings/docker.gpg"
REPO_PATH="/etc/apt/sources.list.d/docker.list"
os_codename=$(lsb_release -cs)

if [[ "$live_host" == false ]]; then
    curl -fsSL https://download.docker.com/linux/ubuntu/gpg | gpg --dearmor -o $GPG_KEY
    echo "deb [arch=$docker_arch signed-by=$GPG_KEY] $REPO_URL ${os_codename} stable" > $REPO_PATH
    apt-get update
fi

install_live_docker_packages() {
    local package version version_string simulation
    local -a packages=() requested=()
    for package in $components; do
        if [[ ! "$package" =~ ^[a-z0-9][a-z0-9+.-]*$ ]]; then
            echo "Invalid Docker package: $package" >&2
            return 1
        fi
        if [[ "$(dpkg-query -W -f='${db:Status-Status}' "$package" 2>/dev/null || true)" == installed ]]; then
            echo "Keeping installed Docker package: $package"
        else
            packages+=("$package")
        fi
    done
    if (( ${#packages[@]} == 0 )); then
        return 0
    fi

    # Use only the host's configured repositories. Never replace its keys or
    # sources, and do not upgrade or remove installed packages during repair.
    export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l
    apt-get update
    for package in "${packages[@]}"; do
        version=$(get_toolset_value ".docker.components[] | select(.package == \"$package\") | .version")
        if [[ "$version" == latest ]]; then
            requested+=("$package")
        else
            version_string=$(apt-cache madison "$package" | awk -v version="$version" -v codename="$os_codename" 'index($3, version) && index($0, codename) { print $3; exit }')
            if [[ -z "$version_string" ]]; then
                echo "Docker package $package version $version is unavailable from the configured repositories" >&2
                return 1
            fi
            requested+=("${package}=${version_string}")
        fi
    done
    simulation=$(LC_ALL=C apt-get -s --no-install-recommends --no-upgrade --no-remove install "${requested[@]}")
    if grep -Eq '^(Remv |Inst [^ ]+ \[)' <<< "$simulation"; then
        echo "Refusing Docker installation that changes or removes installed packages" >&2
        return 1
    fi
    apt-get -y --no-install-recommends --no-upgrade --no-remove \
        -o Dpkg::Options::=--force-confold install "${requested[@]}"
}

# Install docker components which available via apt-get
# Using toolsets keep installation order to install dependencies before the package in order to control versions

components=$(get_toolset_value '.docker.components[] .package')
if [[ "$live_host" == true ]]; then
    install_live_docker_packages
else
for package in $components; do
    version=$(get_toolset_value ".docker.components[] | select(.package == \"$package\") | .version")
    if [[ $version == "latest" ]]; then
        apt-get install --no-install-recommends "$package"
    else
        version_string=$(apt-cache madison "$package" | awk '{ print $3 }' | grep "$version" | grep "$os_codename" | head -1)
        apt-get install --no-install-recommends "${package}=${version_string}"
    fi
done
fi

# Install plugins that are best installed from the GitHub repository
# Be aware that `url` built from github repo name and plugin name because of current repo naming for those plugins

case "$docker_arch" in
    amd64) arch_pattern="amd64|x86_64" ;;
    arm64) arch_pattern="arm64|aarch64" ;;
esac

plugins=$(get_toolset_value '.docker.plugins[] .plugin')
for plugin in $plugins; do
    if [[ ! "$plugin" =~ ^[a-zA-Z0-9_-]+$ ]]; then
        echo "Invalid Docker plugin name: $plugin" >&2
        exit 1
    fi
    if [[ "$live_host" == true ]]; then
        existing_plugin=
        for plugin_dir in /usr/local/lib/docker/cli-plugins /usr/local/libexec/docker/cli-plugins \
            /usr/lib/docker/cli-plugins /usr/libexec/docker/cli-plugins; do
            plugin_path="$plugin_dir/docker-$plugin"
            if [[ -e "$plugin_path" || -L "$plugin_path" ]]; then
                if [[ ! -f "$plugin_path" || ! -x "$plugin_path" ]]; then
                    echo "Refusing to replace invalid Docker plugin: $plugin_path" >&2
                    exit 1
                fi
                existing_plugin=$plugin_path
                break
            fi
        done
        if [[ -n "$existing_plugin" ]]; then
            echo "Keeping installed Docker plugin: $existing_plugin"
            continue
        fi
    fi
    version=$(get_toolset_value ".docker.plugins[] | select(.plugin == \"$plugin\") | .version")
    filter=$(get_toolset_value ".docker.plugins[] | select(.plugin == \"$plugin\") | .asset")

    # Toolset asset filters are architecture-specific strings (e.g. "linux-arm64"), unlike the
    # engine arch above, which is machine-detected. Fail fast instead of silently installing a
    # plugin binary that doesn't match the host, which fails at runtime with "exec format error".
    if ! [[ "$filter" =~ ($arch_pattern) ]]; then
        echo "Error: host architecture is '$docker_arch' but toolset plugin '$plugin' targets asset '$filter'." >&2
        echo "This build definition/toolset combination doesn't match the host it's running on." >&2
        exit 1
    fi

    url=$(resolve_github_release_asset_url "docker/$plugin" "endswith(\"$filter\")" "$version")
    binary_path=$(download_with_retry "$url")
    validate_download_path /usr/libexec directory
    if [[ -L /usr/libexec/docker || -e /usr/libexec/docker ]]; then
        validate_download_path /usr/libexec/docker directory
    fi
    if [[ -L /usr/libexec/docker/cli-plugins || -e /usr/libexec/docker/cli-plugins ]]; then
        validate_download_path /usr/libexec/docker/cli-plugins directory
    fi
    mkdir -pv "/usr/libexec/docker/cli-plugins"
    validate_download_path "/usr/libexec/docker/cli-plugins/docker-$plugin"
    install "$binary_path" "/usr/libexec/docker/cli-plugins/docker-$plugin"
    rm -f -- "$binary_path"
done

if [[ "$live_host" == true ]]; then
    if ! getent group docker >/dev/null; then
        groupadd --system docker
    fi
else
# Preserve the Docker group ID across reruns so existing sockets and runner
# processes retain their group permissions.
if ! getent group docker >/dev/null; then
    groupadd --system docker
fi

is_docker_socket() {
    [[ -S /run/docker.sock && ! -L /run/docker.sock ]]
}

# Refuse unexpected paths, including dangling symlinks.
if [[ -L /run/docker.sock ]] || { [[ -e /run/docker.sock ]] && ! is_docker_socket; }; then
    echo "Refusing to modify a non-socket Docker path: /run/docker.sock" >&2
    exit 1
fi

tmpfiles_config=/etc/tmpfiles.d/docker.conf
tmpfiles_rule='z /run/docker.sock 0660 - docker - -'
legacy_rule='L /run/docker.sock - - - - root docker 0770'
dropin_dir=/etc/systemd/system/docker.service.d
dropin_path="$dropin_dir/90-tfsugjp-socket-permissions.conf"
dropin_content="[Service]
ExecStartPost=-/bin/sh -c 'if [ -S /run/docker.sock ] && [ ! -L /run/docker.sock ]; then /usr/bin/systemd-tmpfiles --create /etc/tmpfiles.d/docker.conf; else echo \"Docker socket missing or invalid; skipping permission adjustment\" >&2; fi'"

# Only migrate the configuration previously generated by this installer.
# Never replace an unrelated configuration or follow a configuration symlink.
for path in "$tmpfiles_config" "$dropin_path"; do
    if [[ -L "$path" || ( -e "$path" && ! -f "$path" ) ]]; then
        echo "Refusing to modify unexpected configuration path: $path" >&2
        exit 1
    fi
done
if [[ -f "$tmpfiles_config" ]]; then
    current_rule=$(cat "$tmpfiles_config")
    if [[ "$current_rule" != "$tmpfiles_rule" && "$current_rule" != "$legacy_rule" ]]; then
        echo "Refusing to overwrite existing tmpfiles configuration: $tmpfiles_config" >&2
        exit 1
    fi
fi
if [[ -f "$dropin_path" && "$(cat "$dropin_path")" != "$dropin_content" ]]; then
    echo "Refusing to overwrite existing Docker service drop-in: $dropin_path" >&2
    exit 1
fi

if [[ ! -f "$tmpfiles_config" ]]; then
    printf '%s\n' "$tmpfiles_rule" | sudo sh -c 'set -C; cat > "$1"' sh "$tmpfiles_config"
elif [[ "$current_rule" != "$tmpfiles_rule" ]]; then
    printf '%s\n' "$tmpfiles_rule" | sudo tee "$tmpfiles_config" >/dev/null
fi
if [[ ! -f "$dropin_path" ]]; then
    sudo mkdir -p "$dropin_dir"
    printf '%s\n' "$dropin_content" | sudo sh -c 'set -C; cat > "$1"' sh "$dropin_path"
fi
systemctl daemon-reload

# Enable docker.service
systemctl is-active --quiet docker.service || systemctl start docker.service
systemctl is-enabled --quiet docker.service || systemctl enable docker.service

# Docker daemon takes time to come up after installing
sleep 10
if ! is_docker_socket; then
    echo "Docker did not create the expected socket: /run/docker.sock" >&2
    exit 1
fi
sudo systemd-tmpfiles --create "$tmpfiles_config"
docker info

if ! is_ubuntu22; then
    # Pull Dependabot docker image
    # The image is published for amd64 only, so pin the platform to keep ARM64 pulls working: https://github.com/dependabot/dependabot-core/issues/15874
    docker pull --platform linux/amd64 ghcr.io/dependabot/dependabot-updater-core:latest

    # Pull AW docker images
    docker pull ghcr.io/github/gh-aw-mcpg:latest
    docker pull ghcr.io/github/gh-aw-firewall/agent:latest
    docker pull ghcr.io/github/gh-aw-firewall/api-proxy:latest
    docker pull ghcr.io/github/gh-aw-firewall/squid:latest
    docker pull ghcr.io/github/github-mcp-server:latest
fi
fi

# Download amazon-ecr-credential-helper
if [[ "$live_host" == true ]]; then
    validate_download_path /usr/bin/docker-credential-ecr-login
fi
if [[ "$live_host" == true && -e /usr/bin/docker-credential-ecr-login ]]; then
    echo "Keeping installed Docker ECR credential helper"
else
aws_latest_release_url="https://api.github.com/repos/awslabs/amazon-ecr-credential-helper/releases/latest"
aws_helper_url=$(curl -fsSL "${aws_latest_release_url}" | jq -r '.body' | awk -F'[()]' '/linux-'"${docker_arch}"'/ {print $2}')
aws_helper_binary_path=$(download_with_retry "$aws_helper_url")

# Supply chain security - amazon-ecr-credential-helper
aws_helper_external_hash=$(get_checksum_from_url "${aws_helper_url}.sha256" "docker-credential-ecr-login" "SHA256")
use_checksum_comparison "$aws_helper_binary_path" "$aws_helper_external_hash"

# Install amazon-ecr-credential-helper
install "$aws_helper_binary_path" "/usr/bin/docker-credential-ecr-login"
fi

if [[ "$live_host" == false ]]; then
# Cleanup custom repositories
rm $GPG_KEY
rm $REPO_PATH

invoke_tests "Tools" "Docker"
else
    echo "Live Docker provisioning completed without changing service configuration"
fi
