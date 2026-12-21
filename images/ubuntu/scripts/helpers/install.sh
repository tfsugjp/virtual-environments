#!/bin/bash -e
################################################################################
##  File:  install.sh
##  Desc:  Helper functions for installing tools
################################################################################

# Invoke the trusted helper directly when privileged PATH excludes local bin.
invoke_tests() {
    if [[ ${live_host:-false} == true ]]; then
        LIVE_HOST_PROVISIONING=true /usr/bin/bash "$HELPER_SCRIPTS/invoke-tests.sh" "$@"
    else
        /usr/bin/bash "$HELPER_SCRIPTS/invoke-tests.sh" "$@"
    fi
}

# A live installation must never change the state of an existing package.
# Call through apt-get so temporary, signature-checked source wrappers apply.
install_live_apt_packages() (
    local -a apt_options=()
    local -a security_options=(
        -o Acquire::AllowInsecureRepositories=false
        -o Acquire::AllowWeakRepositories=false
        -o Acquire::AllowDowngradeToInsecureRepositories=false
        -o APT::Get::AllowUnauthenticated=false
    )
    local option package plan line source_file

    if [[ ${1-} == -o ]]; then
        while [[ ${1-} == -o && $# -ge 2 ]]; do
            option=$2
            case "$option" in
                APT::Install-Recommends=false|Dir::Etc::sourceparts=/etc/apt/sources.list.d) ;;
                Dir::Etc::sourcelist=*)
                    source_file=${option#*=}
                    if [[ ! $source_file =~ ^/var/tmp/runner-pgdg\.[A-Za-z0-9]{8}/pgdg\.list$ &&
                          ! $source_file =~ ^/var/tmp/runner-cran\.[A-Za-z0-9]{8}/cran\.list$ &&
                          ! $source_file =~ ^/var/tmp/runner-sqlpackage\.[A-Za-z0-9]{8}/focal\.list$ ]]; then
                        echo "Unsupported live APT source: $source_file" >&2
                        return 2
                    fi
                    [[ -f $source_file && ! -L $source_file ]] && validate_download_path "$source_file" file || {
                        echo "Unsafe live APT source: $source_file" >&2
                        return 1
                    }
                    ;;
                *) echo "Unsupported live APT option: $option" >&2; return 2 ;;
            esac
            apt_options+=(-o "$option")
            shift 2
        done
        [[ ${1-} == -- ]] || { echo "Expected -- before packages" >&2; return 2; }
        shift
    elif [[ ${1-} == -- ]]; then
        shift
    fi
    (( $# > 0 )) || { echo "No live APT packages specified" >&2; return 2; }
    for package in "$@"; do
        if [[ $package == /*.deb ]]; then
            [[ -f $package && ! -L $package ]] && validate_download_path "$package" file || {
                echo "Unsafe local APT package: $package" >&2
                return 1
            }
        elif [[ ! $package =~ ^[a-z0-9][a-z0-9.+-]*(:[a-z0-9][a-z0-9-]*)?(=[0-9][A-Za-z0-9.+:~_-]*)?$ ]]; then
            echo "Invalid live APT package: $package" >&2
            return 2
        fi
    done

    export LC_ALL=C DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l
    plan=$(apt-get -s --no-upgrade --no-remove "${apt_options[@]}" "${security_options[@]}" install -- "$@") || {
        echo "Live APT simulation failed" >&2
        return 1
    }
    while IFS= read -r line; do
        if [[ $line =~ ^(Remv|Purg)[[:space:]] ]] ||
           [[ $line =~ ^Inst[[:space:]]+[^[:space:]]+[[:space:]]+\[ ]]; then
            echo "Refusing to change an existing package: $line" >&2
            return 1
        fi
    done <<< "$plan"
    apt-get -y --no-upgrade --no-remove "${apt_options[@]}" "${security_options[@]}" install -- "$@"
)

update_live_apt_cache() (
    export LC_ALL=C DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l
    apt-get "$@" -o Acquire::AllowInsecureRepositories=false \
        -o Acquire::AllowWeakRepositories=false \
        -o Acquire::AllowDowngradeToInsecureRepositories=false \
        -o APT::Get::AllowUnauthenticated=false update
)

# Server post-install scripts can start or enable services. Require the
# server package to be fully installed before any live package installation.
require_live_apt_package_installed() {
    local package=$1 status
    status=$(dpkg-query -W -f='${Status}' "$package" 2>/dev/null) || status=
    if [[ $status != 'install ok installed' ]]; then
        echo "Live deployment requires an already installed server package: $package" >&2
        return 1
    fi
}

validate_download_path() {
    /usr/bin/python3 -I - "$1" "${2:-file}" <<'PYTHON'
import os
import stat
import sys

path, kind = sys.argv[1:]
if not os.path.isabs(path) or os.path.normpath(path) != path or path == "/":
    sys.exit(f"Invalid download path: {path}")
parts = path.split("/")[1:]
current = "/"
for index, part in enumerate(parts):
    current = os.path.join(current, part)
    try:
        info = os.lstat(current)
    except FileNotFoundError:
        if index == len(parts) - 1 and kind == "file":
            break
        sys.exit(f"Missing download directory: {current}")
    if index == len(parts) - 1 and kind == "file":
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_nlink != 1 or info.st_mode & 0o022):
            sys.exit(f"Unsafe download destination: {current}")
        continue
    if not stat.S_ISDIR(info.st_mode) or info.st_uid not in (0, os.geteuid()):
        sys.exit(f"Unprotected download directory: {current}")
    if info.st_mode & 0o022:
        # A root-owned sticky ancestor such as /tmp cannot replace a
        # protected child. The destination's immediate parent must be private.
        sticky_ancestor = info.st_uid == 0 and info.st_mode & stat.S_ISVTX
        immediate_parent = index == len(parts) - 2 and kind == "file"
        if not sticky_ancestor or immediate_parent:
            sys.exit(f"Writable download directory: {current}")
PYTHON
}

download_with_retry() (
    local PATH=/usr/sbin:/usr/bin:/sbin:/bin
    local url=$1
    local download_path=$2
    local default_dir= stage= success=false name

    if [ -z "$download_path" ]; then
        name=${url##*/}
        if [[ -z "$name" || "$name" == . || "$name" == .. ]]; then
            echo "Invalid download filename: $url" >&2
            return 1
        fi
        validate_download_path /tmp directory || return 1
        default_dir=$(mktemp -d /tmp/runner-download.XXXXXXXX) || return 1
        download_path="$default_dir/$name"
    fi
    cleanup_download() {
        [[ -z "$stage" ]] || rm -rf -- "$stage"
        if [[ -n "$default_dir" && "$success" != true ]]; then
            rm -rf -- "$default_dir"
        fi
    }
    trap cleanup_download EXIT
    validate_download_path "$download_path" || return 1
    stage=$(mktemp -d "${download_path%/*}/.runner-download.XXXXXXXX") || return 1

    echo "Downloading package from $url to $download_path..." >&2

    interval=30
    download_start_time=$(date +%s)

    for ((retries=20; retries>0; retries--)); do
        attempt_start_time=$(date +%s)
        if http_code=$(curl -q -4sSLo "$stage/download" -w '%{http_code}' -- "$url"); then
            attempt_seconds=$(($(date +%s) - attempt_start_time))
            if [ "$http_code" -eq 200 ]; then
                echo "Package downloaded in $attempt_seconds seconds" >&2
                break
            else
                echo "Received HTTP status code $http_code after $attempt_seconds seconds" >&2
            fi
        else
            attempt_seconds=$(($(date +%s) - attempt_start_time))
            echo "Package download failed in $attempt_seconds seconds" >&2
        fi

        if [ "$retries" -le 1 ]; then
            total_seconds=$(($(date +%s) - download_start_time))
            echo "Package download failed after $total_seconds seconds" >&2
            exit 1
        fi

        echo "Waiting $interval seconds before retrying (retries left: $retries)..." >&2
        sleep $interval
    done

    chmod 0644 "$stage/download" || return 1
    mv -T -- "$stage/download" "$download_path" || return 1
    success=true
    printf '%s\n' "$download_path"
)

get_toolset_value() {
    local toolset_path="${INSTALLER_SCRIPT_FOLDER}/toolset.json"
    local query=$1

    echo "$(jq -r "$query" $toolset_path)"
}

# Unauthenticated api.github.com requests are limited to 60 per hour per source IP,
# so one refused request would otherwise kill the whole build.
get_github_api_json() {
    local api_path=$1
    local url="https://api.github.com/${api_path}"
    local response_path
    local http_code

    response_path=$(mktemp)
    interval=15

    for ((retries=5; retries>0; retries--)); do
        if http_code=$(curl -sSL -o "$response_path" -w '%{http_code}' "$url"); then
            if [ "$http_code" -eq 200 ]; then
                cat "$response_path"
                rm -f "$response_path"
                return 0
            fi
            echo "Request to ${url} returned HTTP status code ${http_code}: $(head -c 500 "$response_path")" >&2
            if [[ ! "$http_code" =~ ^(403|429|5[0-9][0-9])$ ]]; then
                rm -f "$response_path"
                return 1
            fi
        else
            echo "Request to ${url} failed" >&2
        fi

        if [ "$retries" -le 1 ]; then
            echo "Request to ${url} failed after all attempts" >&2
            rm -f "$response_path"
            return 1
        fi

        echo "Waiting $interval seconds before retrying (retries left: $retries)..." >&2
        sleep $interval
    done
}

get_github_releases_by_version() {
    local repo=$1
    local version=${2:-".+"}
    local allow_pre_release=${3:-false}
    local with_assets_only=${4:-false}

    page_size="100"

    if ! json=$(get_github_api_json "repos/${repo}/releases?per_page=${page_size}") || [[ -z "$json" ]]; then
        echo "Failed to get releases from ${repo}" >&2
        exit 1
    fi

    if [[ $with_assets_only == "true" ]]; then
        json=$(echo $json | jq -r '.[] | select(.assets | length > 0)')
    else
        json=$(echo $json | jq -r '.[]')
    fi

    if [[ $allow_pre_release == "true" ]]; then
        json=$(echo $json | jq -r '.')
    else
        json=$(echo $json | jq -r '. | select(.prerelease==false)')
    fi

    # Filter out rc/beta/etc releases, convert to numeric version and sort
    json=$(echo $json | jq '. | select(.tag_name | test(".*-[a-z]|beta") | not)' | jq '.tag_name |= gsub("[^\\d.]"; "")' | jq -s 'sort_by(.tag_name | split(".") | map(tonumber))')

    # Select releases matching version
    if [[ $version == "latest" ]]; then
        json_filtered=$(echo $json | jq .[-1])
    elif [[ $version == *"+"* ]] || [[ $version == *"*"* ]]; then
        json_filtered=$(echo $json | jq --arg version $version '.[] | select(.tag_name | test($version))')
    else
        json_filtered=$(echo $json | jq --arg version $version '.[] | select(.tag_name | contains($version))')
    fi

    if [[ -z "$json_filtered" ]]; then
        echo "Failed to get releases from ${repo} matching version ${version}" >&2
        echo "Available versions: $(echo "$json" | jq -r '.tag_name')" >&2
        exit 1
    fi

    echo $json_filtered
}

resolve_github_release_asset_url() {
    local repo=$1
    local url_filter=$2
    local version=${3:-".+"}
    local allow_pre_release=${4:-false}
    local allow_multiple_matches=${5:-false}

    matching_releases=$(get_github_releases_by_version "${repo}" "${version}" "${allow_pre_release}" "true")
    if [[ -z "$matching_releases" ]]; then
        exit 1
    fi
    matched_url=$(echo $matching_releases | jq -r ".assets[].browser_download_url | select(${url_filter})")

    if [[ -z "$matched_url" ]]; then
        echo "Found no download urls matching pattern: ${url_filter}" >&2
        echo "Available download urls: $(echo "$matching_releases" | jq -r '.assets[].browser_download_url')" >&2
        exit 1
    fi

    if [[ "$(echo "$matched_url" | wc -l)" -gt 1 ]]; then
        if [[ $allow_multiple_matches == "true" ]]; then
            matched_url=$(echo "$matched_url" | tail -n 1)
        else
            echo "Multiple matches found for ${version} version and ${url_filter} URL filter. Please make filters more specific" >&2
            exit 1
        fi
    fi

    echo $matched_url
}

get_checksum_from_github_release() {
    local repo=$1
    local file_name=$2
    local version=${3:-".+"}
    local hash_type=$4
    local allow_pre_release=${5:-false}

    if [[ -z "$file_name" ]]; then
        echo "File name is not specified." >&2
        exit 1
    fi

    if [[ "$hash_type" == "SHA256" ]]; then
        hash_pattern="[A-Fa-f0-9]{64}"
    elif [[ "$hash_type" == "SHA512" ]]; then
        hash_pattern="[A-Fa-f0-9]{128}"
    else
        echo "Unknown hash type: ${hash_type}" >&2
        exit 1
    fi

    matching_releases=$(get_github_releases_by_version "${repo}" "${version}" "${allow_pre_release}" "true")
    if [[ -z "$matching_releases" ]]; then
        exit 1
    fi
    matched_line=$(printf "$(echo $matching_releases | jq '.body')\n" | grep "$file_name")

    if [[ -z "$matched_line" ]]; then
        echo "File name ${file_name} not found in release body" >&2
        exit 1
    fi

    if [[ "$(echo "$matched_line" | wc -l)" -gt 1 ]]; then
        echo "Multiple matches found for ${file_name} in release body: ${matched_line}" >&2
        exit 1
    fi

    hash=$(echo $matched_line | grep -oP "$hash_pattern")

    if [[ -z "$hash" ]]; then
        echo "Found ${file_name} in body of release, but failed to get hash from it: ${matched_line}" >&2
        exit 1
    fi

    echo "$hash"
}

get_checksum_from_url() {
    local url=$1
    local file_name=$2
    local hash_type=$3
    local use_custom_search_pattern=${4:-false}
    local delimiter=${5:-' '}
    local word_number=${6:-1}

    if [[ "$hash_type" == "SHA256" ]]; then
        hash_pattern="[A-Fa-f0-9]{64}"
    elif [[ "$hash_type" == "SHA512" ]]; then
        hash_pattern="[A-Fa-f0-9]{128}"
    else
        echo "Unknown hash type: ${hash_type}" >&2
        exit 1
    fi

    checksums_file_path=$(download_with_retry "$url")
    checksums=$(cat "$checksums_file_path")
    rm "$checksums_file_path"

    matched_line=$(printf "$checksums\n" | grep "$file_name")

    if [[ "$(echo "$matched_line" | wc -l)" -gt 1 ]]; then
        echo "Found multiple lines matching file name ${file_name} in checksum file." >&2
        exit 1
    fi

    if [[ -z "$matched_line" ]]; then
        echo "File name ${file_name} not found in checksum file." >&2
        exit 1
    fi

    if [[ $use_custom_search_pattern == "true" ]]; then
        hash=$(echo "$matched_line" | sed 's/  */ /g' | cut -d "$delimiter" -f "$word_number" | tr -d -c '[:alnum:]')
    else
        hash=$(echo $matched_line | grep -oP "$hash_pattern")
    fi

    if [[ -z "$hash" ]]; then
        echo "Found ${file_name} in checksum file, but failed to get hash from it: ${matched_line}" >&2
        exit 1
    fi

    echo "$hash"
}

use_checksum_comparison() {
    local file_path=$1
    local checksum=$2
    local sha_type=${3:-"256"}

    echo "Performing checksum verification"

    if [[ ! -f "$file_path" ]]; then
        echo "File not found: $file_path"
        exit 1
    fi

    local_file_hash=$(shasum --algorithm "$sha_type" "$file_path" | awk '{print $1}')

    if [[ "$local_file_hash" != "$checksum" ]]; then
        echo "Checksum verification failed. Expected hash: $checksum; Actual hash: $local_file_hash."
        exit 1
    else
        echo "Checksum verification passed"
    fi
}
