#!/bin/bash -e
################################################################################
##  File:  install-codeql-bundle.sh
##  Desc:  Install CodeQL CLI Bundle to the toolcache.
################################################################################

normalize_codeql_permissions() {
  local tree=$1
  # Reject unprotected trees and links escaping the tree before changing modes.
  validate_build_toolcache_stage "$HELPER_SCRIPTS" "$tree" || return 1
  /usr/bin/python3 -I - "$tree" <<'PYTHON'
import os
import stat
import sys

directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
file_flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
root = os.open(sys.argv[1], directory_flags)
try:
    root_info = os.fstat(root)

    def check(info):
        if (info.st_uid != root_info.st_uid or info.st_dev != root_info.st_dev
                or (not stat.S_ISLNK(info.st_mode) and info.st_mode & 0o022)):
            raise ValueError("Unprotected CodeQL entry")
        if stat.S_ISREG(info.st_mode) and info.st_mode & (stat.S_ISUID | stat.S_ISGID):
            raise ValueError("Set-ID CodeQL file")

    def open_checked(parent, name, flags, expected):
        fd = os.open(name, flags, dir_fd=parent)
        try:
            actual = os.fstat(fd)
            check(actual)
            if (actual.st_dev, actual.st_ino, stat.S_IFMT(actual.st_mode)) != (
                    expected.st_dev, expected.st_ino, stat.S_IFMT(expected.st_mode)):
                raise ValueError("CodeQL entry changed during normalization")
        except BaseException:
            os.close(fd)
            raise
        return fd

    def normalize_directory(fd):
        info = os.fstat(fd)
        check(info)
        mode = stat.S_IMODE(info.st_mode)
        if mode & 0o555 != 0o555:
            os.fchmod(fd, mode | 0o555)
        with os.scandir(fd) as entries:
            for entry in entries:
                info = os.stat(entry.name, dir_fd=fd, follow_symlinks=False)
                check(info)
                if stat.S_ISLNK(info.st_mode):
                    continue
                if stat.S_ISDIR(info.st_mode):
                    child = open_checked(fd, entry.name, directory_flags, info)
                    try:
                        normalize_directory(child)
                    finally:
                        os.close(child)
                elif stat.S_ISREG(info.st_mode):
                    mode = stat.S_IMODE(info.st_mode)
                    # Match chmod a+rX without making data files executable.
                    required = 0o444 | (0o111 if mode & 0o111 else 0)
                    if mode & required != required:
                        child = open_checked(fd, entry.name, file_flags, info)
                        try:
                            os.fchmod(child, stat.S_IMODE(os.fstat(child).st_mode) | required)
                        finally:
                            os.close(child)
                else:
                    raise ValueError("Unsupported CodeQL entry")

    normalize_directory(root)
finally:
    os.close(root)
PYTHON
}

# Allow permission tests to source the normalizer without installing CodeQL.
if [[ "${BASH_SOURCE[0]}" != "$0" ]]; then
  return
fi

# Source the helpers for use with the script
source "$HELPER_SCRIPTS/build-toolcache.sh"
prepare_build_toolcache "$HELPER_SCRIPTS"
source "$HELPER_SCRIPTS/install.sh"
build_stage=$(create_build_toolcache_stage)
trap 'rm -rf -- "$build_stage"' EXIT

# Retrieve the latest major version of the CodeQL Action to use in the base URL for downloading the bundle.
releases=$(curl -fsSL "https://api.github.com/repos/github/codeql-action/releases")

# Get the release tags starting with v[0-9] and sort them in descending order, then take the first major version.
codeql_action_latest_major_version=$(echo "$releases" |
    jq -r '.[].tag_name' |
    grep -E '^v[0-9]' |
    sed -E 's/^v([0-9]+).*/\1/' |
    sort -nr |
    head -n 1)
if [ -z "$codeql_action_latest_major_version" ]; then
  echo "Error: Unable to find the latest major version of the CodeQL Action."
  exit 1
fi

# Retrieve the CLI version of the latest CodeQL bundle.
base_url="$(curl -fsSL https://raw.githubusercontent.com/github/codeql-action/v"$codeql_action_latest_major_version"/src/defaults.json)"
bundle_version="$(echo "$base_url" | jq -r '.cliVersion')"
if [[ ! "$bundle_version" =~ ^[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?$ ]]; then
  echo "Invalid CodeQL bundle version: $bundle_version" >&2
  exit 1
fi
bundle_tag_name="codeql-bundle-v$bundle_version"

echo "Downloading CodeQL bundle $bundle_version..."
# Note that this is the all-platforms CodeQL bundle, to support scenarios where customers run
# different operating systems within containers.
codeql_toolcache_path="$AGENT_TOOLSDIRECTORY/CodeQL/$bundle_version/x64"
if [[ -f "$codeql_toolcache_path.complete" && -d "$codeql_toolcache_path" ]]; then
  normalize_codeql_permissions "$codeql_toolcache_path"
  exit 0
fi
codeql_archive=$(download_with_retry "https://github.com/github/codeql-action/releases/download/$bundle_tag_name/codeql-bundle-linux64.tar.gz" "$build_stage/archive")
mkdir "$build_stage/payload"

echo "Unpacking the downloaded CodeQL bundle archive..."
tar -xzf "$codeql_archive" --no-same-owner --no-same-permissions -C "$build_stage/payload"
normalize_codeql_permissions "$build_stage/payload"
publish_build_toolcache_entry "$HELPER_SCRIPTS" "$build_stage/payload" "$codeql_toolcache_path"

# Touch a file to indicate to the CodeQL Action that this bundle shipped with the toolcache. This is
# to support overriding the CodeQL version specified in defaults.json on GitHub Enterprise.
touch "$codeql_toolcache_path/pinned-version"

# Touch a file to indicate to the toolcache that setting up CodeQL is complete.
touch "$codeql_toolcache_path.complete"
