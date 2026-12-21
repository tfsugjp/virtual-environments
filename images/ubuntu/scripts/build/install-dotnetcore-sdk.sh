#!/bin/bash -e
################################################################################
##  File:  install-dotnetcore-sdk.sh
##  Desc:  Install .NET Core SDK
################################################################################

# Source the helpers for use with the script
live_host=false
if [[ $# -gt 1 || (${1:-} != "" && ${1:-} != --live-host) ]]; then
    echo "Usage: $0 [--live-host]" >&2
    exit 2
fi
if [[ ${1:-} == --live-host ]]; then
    live_host=true
    export PATH=/usr/sbin:/usr/bin:/sbin:/bin
fi
source $HELPER_SCRIPTS/etc-environment.sh
source $HELPER_SCRIPTS/install.sh
source $HELPER_SCRIPTS/os.sh

if [[ "$live_host" == true ]]; then
    source "$HELPER_SCRIPTS/build-toolcache.sh"
    prepare_build_toolcache "$HELPER_SCRIPTS"
    stage=$(create_build_toolcache_stage)
    trap 'rm -rf -- "$stage"' EXIT
fi

install_dotnet_packages() {
    if [[ "$live_host" == true ]]; then
        install_live_apt_packages -o APT::Install-Recommends=false -- "$@"
    else
        apt-get install --no-install-recommends "$@"
    fi
}

dotnet_versions=$(get_toolset_value '.dotnet.versions[]')
dotnet_tools=$(get_toolset_value '.dotnet.tools[].name')

# Disable telemetry
export DOTNET_CLI_TELEMETRY_OPTOUT=1

# Install dotnet dependencies
# https://learn.microsoft.com/en-us/dotnet/core/install/linux-ubuntu-decision#dependencies
if [[ "$live_host" == true ]]; then
    update_live_apt_cache
else
    apt-get update
fi
install_dotnet_packages \
    ca-certificates \
    libc6 \
    libgcc-s1 \
    libgssapi-krb5-2 \
    liblttng-ust1 \
    libssl3 \
    libstdc++6 \
    zlib1g

if is_ubuntu22; then
    install_dotnet_packages libicu70
fi

if is_ubuntu24; then
    install_dotnet_packages libicu74
fi

if is_ubuntu26; then
    install_dotnet_packages libicu78
fi

sdks=()
for version in ${dotnet_versions[@]}; do
    release_url="https://dotnetcli.blob.core.windows.net/dotnet/release-metadata/${version}/releases.json"
    if [[ "$live_host" == true ]]; then
        [[ "$version" =~ ^[0-9]+\.[0-9]+$ ]] || { echo "Invalid .NET release: $version" >&2; exit 1; }
        download_with_retry "$release_url" "$stage/releases-$version.json" >/dev/null
        releases=$(cat "$stage/releases-$version.json")
    else
        releases=$(cat "$(download_with_retry "$release_url")")
    fi
    sdks=("${sdks[@]}" $(echo "${releases}" | jq -r '.releases[].sdk.version | select(contains("preview") or contains("rc") | not)'))
    sdks=("${sdks[@]}" $(echo "${releases}" | jq -r '.releases[].sdks[]?.version | select(contains("preview") or contains("rc") | not)'))
done

sorted_sdks=$(echo ${sdks[@]} | tr ' ' '\n' | sort -rV | awk -F'.' '!seen[$1"."$2"."int($3/100)]++' )

# Issue https://github.com/actions/runner-images/issues/13705
# Workaround for broken .NET SDK 10.0.103 - replace it with .NET SDK 10.0.102
sorted_sdks=$(echo "${sorted_sdks}" | sed 's/^10\.0\.103$/10.0.102/')

if [[ "$live_host" == true ]]; then
    if is_x64; then
        dotnet_arch=x64
    elif is_arm64; then
        dotnet_arch=arm64
    else
        echo "Unsupported .NET architecture" >&2
        exit 1
    fi
    [[ -n "$sorted_sdks" ]] || { echo "No stable .NET SDKs found" >&2; exit 1; }
    mkdir -- "$stage/dotnet" "$stage/dotnet-tools"

    # Obtain the archive URL and SHA-512 from Microsoft's release metadata.
    # Never execute the existing /usr/share/dotnet or a downloaded installer.
    for sdk in $(printf '%s\n' "$sorted_sdks" | sort -V); do
        [[ "$sdk" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "Invalid SDK version: $sdk" >&2; exit 1; }
        if ! read -r sdk_url sdk_hash < <(/usr/bin/python3 -I - "$stage" "$sdk" "$dotnet_arch" <<'PYTHON'
import glob
import json
import os
import re
import sys
from urllib.parse import urlsplit

stage, version, arch = sys.argv[1:]
filename = f"dotnet-sdk-{version}-linux-{arch}.tar.gz"
matches = set()
for path in glob.glob(os.path.join(stage, "releases-*.json")):
    with open(path, encoding="utf-8") as stream:
        data = json.load(stream)
    for release in data.get("releases", []):
        for sdk in [release.get("sdk") or {}, *(release.get("sdks") or [])]:
            if sdk.get("version") != version:
                continue
            for file in sdk.get("files") or []:
                url = file.get("url", "")
                digest = file.get("hash", "").lower()
                parsed = urlsplit(url)
                if (file.get("rid") == f"linux-{arch}" and parsed.scheme == "https"
                        and parsed.netloc in ("builds.dotnet.microsoft.com", "download.visualstudio.microsoft.com",
                                              "dotnetcli.blob.core.windows.net", "dotnetcli.azureedge.net")
                        and parsed.path.rsplit("/", 1)[-1] == filename
                        and not parsed.query and not parsed.fragment and re.fullmatch(r"[0-9a-f]{128}", digest)):
                    matches.add((url, digest))
if len(matches) != 1:
    sys.exit(f"No unique verified Microsoft SDK asset for {version} linux-{arch}")
print(*matches.pop())
PYTHON
        ); then
            echo "Cannot resolve verified .NET SDK $sdk" >&2
            exit 1
        fi
        archive="$stage/sdk-$sdk.tar.gz"
        download_with_retry "$sdk_url" "$archive" >/dev/null
        read -r actual _ < <(sha512sum -- "$archive")
        [[ "$actual" == "$sdk_hash" ]] || { echo ".NET SDK checksum mismatch: $sdk" >&2; exit 1; }
        /usr/bin/python3 -I - "$archive" "$stage/dotnet" <<'PYTHON'
import os
import posixpath
import stat
import sys
import tarfile

archive_path, destination = sys.argv[1:]
entries = {}
directories = {"."}
links = {}


def reject(name):
    sys.exit("Unsafe .NET SDK archive entry: " + name)


def safe_text(value):
    return value and "\\" not in value and not any(ord(c) < 32 or ord(c) == 127 for c in value)


with tarfile.open(archive_path, "r:gz") as archive:
    for member in archive:
        name = member.name
        if name in (".", "./") and member.isdir():
            continue
        while name.startswith("./"):
            name = name[2:]
        parts = name.rstrip("/").split("/")
        if (not safe_text(name) or name.startswith("/") or any(part in ("", ".", "..") for part in parts)
                or member.mode & 0o6000 or not (member.isdir() or member.isfile() or member.issym())):
            reject(member.name)
        name = "/".join(parts)
        kind = "directory" if member.isdir() else "link" if member.issym() else "file"
        if name in entries and not (kind == entries[name] == "directory"):
            reject(member.name)
        entries[name] = kind
        parent = posixpath.dirname(name)
        while parent:
            directories.add(parent)
            parent = posixpath.dirname(parent)
        if kind == "directory":
            directories.add(name)
        elif kind == "link":
            target = member.linkname
            if not safe_text(target) or target.startswith("/"):
                reject(member.name)
            links[name] = target

# A member must never be extracted through another member's symlink.
for name in entries:
    parent = posixpath.dirname(name)
    while parent:
        if parent in entries and entries[parent] != "directory":
            reject(name)
        parent = posixpath.dirname(parent)

targets = {}
for name, target in links.items():
    # Resolve after reading all entries so forward references cannot hide a
    # symlink in an intermediate component.
    components = name.split("/")[:-1]
    parts = target.split("/")
    for index, part in enumerate(parts):
        if part == "..":
            if not components:
                reject(name)
            components.pop()
        elif part not in ("", "."):
            components.append(part)
        current = "/".join(components) or "."
        if index < len(parts) - 1 and current not in directories:
            reject(name)
    targets[name] = "/".join(components) or "."

for name, target in targets.items():
    visited = {name}
    while target in targets:
        if target in visited:
            reject(name)
        visited.add(target)
        target = targets[target]
    if target not in entries and target not in directories:
        reject(name)

# Previous SDKs share the staging directory. Reject existing symlink
# ancestors and directory collisions before tar writes any files.
if not stat.S_ISDIR(os.lstat(destination).st_mode):
    sys.exit("Unsafe .NET SDK staging directory")
remove = []
for name, kind in entries.items():
    path = destination
    parts = name.split("/")
    for index, part in enumerate(parts):
        path = os.path.join(path, part)
        try:
            info = os.lstat(path)
            mode = info.st_mode
        except FileNotFoundError:
            break
        if index < len(parts) - 1:
            if not stat.S_ISDIR(mode):
                reject(name)
        elif ((kind == "directory" and not stat.S_ISDIR(mode))
              or (kind != "directory" and not (stat.S_ISREG(mode) or stat.S_ISLNK(mode)))):
            reject(name)
        elif kind != "directory":
            if stat.S_ISREG(mode) and info.st_nlink != 1:
                reject(name)
            remove.append(path)

# Remove only verified leaf entries after the entire archive has passed
# validation. Tar can then extract without following old links.
for path in remove:
    os.unlink(path)
PYTHON
        tar --no-same-owner --no-same-permissions -xzf "$archive" -C "$stage/dotnet"
        rm -- "$archive"
    done
    validate_build_toolcache_stage "$HELPER_SCRIPTS" "$stage/dotnet"
    [[ -f "$stage/dotnet/dotnet" && -x "$stage/dotnet/dotnet" ]] || {
        echo "Verified .NET SDK has no executable" >&2; exit 1;
    }

    # Install tools with the staged SDK and an explicit NuGet source.
    # The existing user skeleton remains untouched.
    cat > "$stage/NuGet.Config" <<'NUGET'
<?xml version="1.0" encoding="utf-8"?>
<configuration><packageSources><clear /><add key="nuget.org" value="https://api.nuget.org/v3/index.json" /></packageSources></configuration>
NUGET
    for dotnet_tool in $dotnet_tools; do
        [[ "$dotnet_tool" =~ ^[A-Za-z0-9][A-Za-z0-9._+-]*$ ]] || {
            echo "Invalid .NET tool: $dotnet_tool" >&2; exit 1;
        }
        (
            cd "$stage"
            DOTNET_ROOT="$stage/dotnet" DOTNET_MULTILEVEL_LOOKUP=0 DOTNET_CLI_HOME="$stage/home" \
                NUGET_PACKAGES="$stage/nuget" "$stage/dotnet/dotnet" tool install "$dotnet_tool" \
                --tool-path "$stage/dotnet-tools" --configfile "$stage/NuGet.Config"
        )
        [[ -f "$stage/dotnet-tools/$dotnet_tool" && -x "$stage/dotnet-tools/$dotnet_tool" ]] || {
            echo "Missing .NET tool command: $dotnet_tool" >&2; exit 1;
        }
    done
    validate_build_toolcache_stage "$HELPER_SCRIPTS" "$stage/dotnet-tools"
    publish_provisioning_tree "$HELPER_SCRIPTS" "$stage/dotnet" dotnet
    publish_provisioning_tree "$HELPER_SCRIPTS" "$stage/dotnet-tools" dotnet-tools
    link_provisioning_tool "$PROVISIONING_PREFIX/dotnet/dotnet" dotnet
    for dotnet_tool in $dotnet_tools; do
        # Tool shims require DOTNET_ROOT when the runtime is outside /usr/share.
        printf '#!/bin/sh\nexport DOTNET_ROOT=/opt/runner-provisioning/dotnet\nexec /opt/runner-provisioning/dotnet-tools/%s "$@"\n' "$dotnet_tool" > "$stage/$dotnet_tool"
        chmod 0755 "$stage/$dotnet_tool"
        publish_provisioning_file "$HELPER_SCRIPTS" "$stage/$dotnet_tool" "$dotnet_tool"
    done
    export DOTNET_ROOT="$PROVISIONING_PREFIX/dotnet"
    export DOTNET_MULTILEVEL_LOOKUP=0
    PATH="$PROVISIONING_BIN:$PATH" invoke_tests "DotnetSDK"
    exit 0
fi

# Install .NET SDKs and Runtimes in the image build.
mkdir -p /usr/share/dotnet

## Download installer from dot.net
DOTNET_INSTALL_SCRIPT="https://dot.net/v1/dotnet-install.sh"
install_script_path=$(download_with_retry $DOTNET_INSTALL_SCRIPT)
chmod +x $install_script_path

for sdk in ${sorted_sdks[@]}; do
    echo "Installing .NET SDK $sdk"
    $install_script_path --version $sdk --install-dir /usr/share/dotnet --no-path
done

## Dotnet installer doesn't create symlinks to executable or modify PATH
if [[ "$live_host" == true ]]; then
    if [[ -L /usr/bin/dotnet ]]; then
        dotnet_target=$(readlink -- /usr/bin/dotnet)
        [[ $(stat -c '%u %h' -- /usr/bin/dotnet) == "0 1" &&
           ( "$dotnet_target" == /usr/share/dotnet/dotnet || "$dotnet_target" == ../share/dotnet/dotnet ) ]] || {
            echo "Conflicting dotnet link: /usr/bin/dotnet" >&2
            exit 1
        }
    elif [[ -e /usr/bin/dotnet ]]; then
        echo "Conflicting dotnet file: /usr/bin/dotnet" >&2
        exit 1
    else
        ln -sT -- /usr/share/dotnet/dotnet /usr/bin/dotnet
    fi
else
    ln -s /usr/share/dotnet/dotnet /usr/bin/dotnet
fi

set_etc_environment_variable DOTNET_SKIP_FIRST_TIME_EXPERIENCE 1
set_etc_environment_variable DOTNET_NOLOGO 1
set_etc_environment_variable DOTNET_MULTILEVEL_LOOKUP 0
prepend_etc_environment_path '$HOME/.dotnet/tools'

# Install .Net tools
for dotnet_tool in ${dotnet_tools[@]}; do
    echo "Installing dotnet tool $dotnet_tool"
    dotnet tool install $dotnet_tool --tool-path '/etc/skel/.dotnet/tools'
done

invoke_tests "DotnetSDK"
