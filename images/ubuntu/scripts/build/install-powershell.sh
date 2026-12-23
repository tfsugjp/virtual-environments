#!/bin/bash -e
################################################################################
##  File:  install-powershell.sh
##  Desc:  Install PowerShell Core
################################################################################

export PATH=/usr/sbin:/usr/bin:/sbin:/bin
umask 022
unset TAR_OPTIONS GZIP
live_host=false
if [[ $# -gt 1 || (${1:-} != "" && ${1:-} != --live-host) ]]; then
    echo "Usage: $0 [--live-host]" >&2
    exit 2
fi
[[ ${1:-} != --live-host ]] || live_host=true

source "$HELPER_SCRIPTS/install.sh"
source "$HELPER_SCRIPTS/os.sh"

if is_x64; then
    pwsh_arch=x64
elif is_arm64; then
    pwsh_arch=arm64
else
    echo "Unsupported architecture" >&2
    exit 1
fi

pwsh_version=$(get_toolset_value .pwsh.version)
if [[ "$live_host" == true && ! "$pwsh_version" =~ ^[0-9]+\.[0-9]+(\.[0-9]+)?$ ]]; then
    echo "Invalid requested PowerShell version: $pwsh_version" >&2
    exit 1
fi

# Return 0 for the requested release, 1 for an older release, and 2 for
# an unsupported or newer version. Compare numeric versions using dpkg.
compare_live_pwsh_version() {
    local installed=$1
    if [[ ! "$installed" =~ ^[0-9]+\.[0-9]+(\.[0-9]+)?$ ]]; then
        echo "Cannot determine the installed PowerShell version: $installed" >&2
        return 2
    fi
    if [[ "$installed" == "$pwsh_version" || "$installed" == "$pwsh_version".* ]]; then
        return 0
    fi
    if dpkg --compare-versions "$installed" gt "$pwsh_version"; then
        echo "Installed PowerShell $installed is newer than requested $pwsh_version; refusing to downgrade" >&2
        return 2
    fi
    if dpkg --compare-versions "$installed" lt "$pwsh_version"; then
        return 1
    fi
    echo "Cannot safely compare PowerShell versions: $installed and $pwsh_version" >&2
    return 2
}

get_live_pwsh_package_version() {
    local package_version=$1
    if [[ "$package_version" =~ ^([0-9]+:)?([0-9]+\.[0-9]+(\.[0-9]+)?)(-[0-9]+[A-Za-z0-9.+]*)?$ ]]; then
        printf '%s\n' "${BASH_REMATCH[2]}"
    else
        echo "Cannot determine the installed PowerShell package version: $package_version" >&2
        return 1
    fi
}

# Only the explicitly approved Ubuntu 24.04 x64 package transition may downgrade.
can_downgrade_live_apt_pwsh() {
    local installed=$1
    is_ubuntu24 && is_x64 && [[ "$pwsh_version" =~ ^7[.]6([.][0-9]+)?$ &&
                               "$installed" =~ ^7[.]7([.][0-9]+)?$ ]]
}

# Resolve only an official stable release asset and verify its published digest.
download_verified_pwsh_asset() {
    local url=$1 destination=$2 kind=$3 tag name metadata expected actual numeric
    if [[ ! "$url" =~ ^https://github[.]com/PowerShell/PowerShell/releases/download/(v[0-9]+[.][0-9]+[.][0-9]+)/([^/]+)$ ]]; then
        echo "Unexpected PowerShell release URL: $url" >&2
        return 1
    fi
    tag=${BASH_REMATCH[1]}
    name=${BASH_REMATCH[2]}
    numeric=${tag#v}
    if [[ "$numeric" != "$pwsh_version" && "$numeric" != "$pwsh_version".* ]]; then
        echo "PowerShell release does not match $pwsh_version" >&2
        return 1
    fi
    case "$kind" in
        tar) [[ "$name" == "powershell-$numeric-linux-$pwsh_arch.tar.gz" ]] || return 1 ;;
        deb) [[ "$name" == "powershell_$numeric-1.deb_amd64.deb" ]] || return 1 ;;
        *) return 1 ;;
    esac
    metadata=$(get_github_api_json "repos/PowerShell/PowerShell/releases/tags/$tag") || return 1
    expected=$(printf '%s' "$metadata" | /usr/bin/python3 -I -c '
import json, re, sys
data = json.load(sys.stdin)
assets = [a for a in data["assets"] if a.get("browser_download_url") == sys.argv[1]]
if len(assets) != 1 or not re.fullmatch(r"sha256:[0-9a-fA-F]{64}", assets[0].get("digest") or ""):
    sys.exit("PowerShell release asset has no unique SHA-256 digest")
print(assets[0]["digest"][7:].lower())
' "$url") || return 1
    download_with_retry "$url" "$destination" >/dev/null || return 1
    actual=$(sha256sum -- "$destination") || return 1
    if [[ "${actual%% *}" != "$expected" ]]; then
        echo "PowerShell release asset SHA-256 mismatch" >&2
        return 1
    fi
}

# Restore only the two Microsoft parent directories, after verifying the
# release asset. Their other contents are never modified.
restore_pwsh_parent_modes() {
    /usr/bin/python3 -I - "$pwsh_opt_root" <<'PYTHON'
import os
import re
import stat
import sys

root = sys.argv[1]
with open("/proc/self/mountinfo", encoding="utf-8") as stream:
    mounts = {re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), line.split()[4]) for line in stream}
for path in (root + "/microsoft", root + "/microsoft/powershell"):
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        break
    if path in mounts or not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_gid != 0:
        sys.exit("Unsafe PowerShell parent: " + path)
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        opened = os.fstat(fd)
        if ((opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino)
                or stat.S_IMODE(opened.st_mode) not in (0o755, 0o775, 0o777)
                or {"system.posix_acl_access", "system.posix_acl_default"}.intersection(os.listxattr(fd))):
            sys.exit("Unexpected PowerShell parent metadata: " + path)
        os.fchmod(fd, 0o755)
    finally:
        os.close(fd)
PYTHON
}

# Never follow or execute the old tree. Refuse mounts, links and unexpected
# ownership before moving it into the private release staging directory.
check_pwsh_replacement_target() {
    /usr/bin/python3 -I - "$pwsh_install_dir" <<'PYTHON'
import os
import re
import stat
import sys

path = sys.argv[1]
try:
    info = os.lstat(path)
except FileNotFoundError:
    sys.exit(0)
if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_gid != 0:
    sys.exit("Unsafe PowerShell replacement target: " + path)
with open("/proc/self/mountinfo", encoding="utf-8") as stream:
    for line in stream:
        mount = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), line.split()[4])
        if mount == path or mount.startswith(path + "/"):
            sys.exit("Mount in PowerShell replacement target: " + mount)
PYTHON
}

# The Ubuntu 24.04 PowerShell postinst can create two unowned OpenSSL
# compatibility links whose targets do not exist. Remove only those exact
# links after a successful package installation, before the full tree check.
remove_unowned_apt_pwsh_links() {
    is_ubuntu24 && is_x64 || return 0
    /usr/bin/python3 -I - "$pwsh_install_dir" <<'PYTHON'
import os
import re
import stat
import subprocess
import sys

ROOT_UID = 0
path = sys.argv[1]
if not os.path.isabs(path) or path == "/" or os.path.normpath(path) != path or path.startswith("//"):
    sys.exit("Invalid PowerShell installation path")
with open("/proc/self/mountinfo", encoding="utf-8") as stream:
    mounts = {re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), line.split()[4])
              for line in stream}

def check_directory(fd, name):
    info = os.fstat(fd)
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != ROOT_UID
            or info.st_mode & 0o022
            or "system.posix_acl_default" in os.listxattr(fd)):
        sys.exit("Unsafe PowerShell directory: " + name)

def is_dangling(name, fd):
    try:
        os.stat(name, dir_fd=fd)
    except FileNotFoundError:
        return True
    return False

flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
fd = os.open("/", flags)
try:
    if any(m == path or m.startswith(path + "/") for m in mounts):
        sys.exit("Mount in PowerShell installation tree: " + path)
    check_directory(fd, "/")
    current = ""
    for component in path.split("/")[1:]:
        current += "/" + component
        child = os.open(component, flags, dir_fd=fd)
        os.close(fd)
        fd = child
        check_directory(fd, current)

    device = os.fstat(fd).st_dev

    candidates = []
    for name, target in (("libcrypto.so.1.0.0", "/lib64/libcrypto.so.10"),
                         ("libssl.so.1.0.0", "/lib64/libssl.so.10")):
        link = path + "/" + name
        if link in mounts:
            sys.exit("Mount at PowerShell link: " + link)
        try:
            info = os.stat(name, dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            continue
        if (not stat.S_ISLNK(info.st_mode) or info.st_uid != ROOT_UID
                or info.st_nlink != 1 or info.st_dev != device
                or os.readlink(name, dir_fd=fd) != target or not is_dangling(name, fd)):
            continue
        result = subprocess.run(
            ["/usr/bin/dpkg-query", "--search", "--", link], capture_output=True, text=True,
            env={"LC_ALL": "C", "PATH": "/usr/sbin:/usr/bin:/sbin:/bin"}, check=False)
        if result.returncode == 0:
            continue
        if (result.returncode != 1 or result.stdout
                or result.stderr != f"dpkg-query: no path found matching pattern {link}\n"):
            sys.exit("Failed to determine package ownership of " + link)
        candidates.append((name, target, info))

    for name, target, original in candidates:
        info = os.stat(name, dir_fd=fd, follow_symlinks=False)
        if ((info.st_dev, info.st_ino, info.st_uid, info.st_gid, info.st_nlink, info.st_mode)
                != (original.st_dev, original.st_ino, original.st_uid, original.st_gid,
                    original.st_nlink, original.st_mode)
                or os.readlink(name, dir_fd=fd) != target or not is_dangling(name, fd)):
            sys.exit("PowerShell link changed during inspection: " + name)
        os.unlink(name, dir_fd=fd)
finally:
    os.close(fd)
PYTHON
}

validate_pwsh_deb() {
    local package=$1 payload=$2 expected_version=$3
    [[ $(dpkg-deb -f "$package" Package) == powershell &&
       $(dpkg-deb -f "$package" Architecture) == amd64 &&
       $(dpkg-deb -f "$package" Version) == "$expected_version" ]] || {
        echo "Unexpected PowerShell Debian package metadata" >&2
        return 1
    }
    # Inspect the package without running or extracting its contents.
    dpkg-deb --fsys-tarfile "$package" > "$payload" || return 1
    /usr/bin/python3 -I - "$payload" <<'PYTHON'
import stat
import sys
import tarfile

required = {"opt/microsoft", "opt/microsoft/powershell", "opt/microsoft/powershell/7",
            "opt/microsoft/powershell/7/pwsh"}
found = set()
with tarfile.open(sys.argv[1], "r:") as archive:
    for member in archive:
        name = member.name.removeprefix("./").rstrip("/")
        if name in required:
            if name in found or member.uid != 0 or member.gid != 0 or member.mode & 0o022:
                sys.exit("Unsafe PowerShell package entry: " + name)
            if name.endswith("/pwsh"):
                if not member.isfile() or not member.mode & 0o111:
                    sys.exit("Invalid PowerShell executable in package")
            elif not member.isdir() or stat.S_IMODE(member.mode) != 0o755:
                sys.exit("Invalid PowerShell directory in package: " + name)
            found.add(name)
if found != required:
    sys.exit("PowerShell package is missing required entries")
PYTHON
}

recover_apt_pwsh_tree() (
    local stage url release_tag package_version package_info numeric_version simulation action package remainder
    local candidate_pattern='[(]([^[:space:]()]+)' simulated_version= downgrade=false
    package_info=$(dpkg-query -W -f='${Status}\t${Version}' powershell) || return 1
    [[ ${package_info%%$'\t'*} == "install ok installed" ]] || {
        echo "Cannot recover an uninstalled or held PowerShell package" >&2
        return 1
    }
    numeric_version=$(get_live_pwsh_package_version "${package_info#*$'\t'}") || return 1
    if can_downgrade_live_apt_pwsh "$numeric_version"; then
        downgrade=true
    else
        if compare_live_pwsh_version "$numeric_version"; then
            :
        else
            local comparison_status=$?
            [[ "$comparison_status" -eq 1 ]] || return 1
        fi
    fi
    local owners
    owners=$(dpkg-query --search "$pwsh_executable") || return 1
    [[ "$owners" == "powershell: $pwsh_executable" || "$owners" == "powershell:amd64: $pwsh_executable" ]] || {
        echo "PowerShell executable is not owned by the expected package" >&2
        return 1
    }

    stage=$(mktemp -d "$pwsh_opt_root/.powershell-recovery.XXXXXXXX") || return 1
    pwsh_recovery_stage=$stage
    pwsh_recovery_moved=false
    pwsh_recovery_completed=false
    cleanup_apt_pwsh_stage() {
        local status=$?
        if [[ "$pwsh_recovery_moved" == true && "$pwsh_recovery_completed" != true ]]; then
            echo "PowerShell recovery failed. Previous tree retained at $pwsh_recovery_stage/previous" >&2
            return "$status"
        fi
        rm -rf --one-file-system -- "$pwsh_recovery_stage"
        return "$status"
    }
    trap cleanup_apt_pwsh_stage EXIT
    url=$(resolve_github_release_asset_url "PowerShell/PowerShell" 'contains("/powershell_") and endswith("_amd64.deb")' "$pwsh_version" "" "true") || return 1
    download_verified_pwsh_asset "$url" "$stage/powershell.deb" deb || return 1
    release_tag=${url%/*}
    release_tag=${release_tag##*/}
    package_version="${release_tag#v}-1.deb"
    validate_pwsh_deb "$stage/powershell.deb" "$stage/payload.tar" "$package_version" || return 1
    rm -- "$stage/payload.tar"

    local apt_options=(--no-remove --reinstall -o Dpkg::Options::=--force-confold
        -o APT::Get::AllowUnauthenticated=false -o Acquire::AllowInsecureRepositories=false)
    if [[ "$downgrade" == true ]]; then
        apt_options+=(--allow-downgrades)
    fi
    simulation=$(LC_ALL=C DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l \
        apt-get -s install "${apt_options[@]}" -- "$stage/powershell.deb") || return 1
    while read -r action package remainder; do
        case "$action" in
            Remv|Purg)
                echo "Refusing PowerShell recovery that removes packages: $action $package" >&2
                return 1 ;;
            Inst|Conf)
                [[ "$package" == powershell ]] || {
                    echo "Refusing PowerShell recovery that changes another package: $package" >&2
                    return 1
                }
                if [[ "$action" == Inst ]]; then
                    [[ "$remainder" =~ $candidate_pattern ]] || return 1
                    simulated_version=${BASH_REMATCH[1]}
                fi ;;
        esac
    done <<< "$simulation"
    [[ "$simulated_version" == "$package_version" ]] || {
        echo "Unexpected simulated PowerShell package version: $simulated_version" >&2
        return 1
    }
    restore_pwsh_parent_modes || return 1
    check_pwsh_replacement_target || return 1
    local other_owners
    other_owners=$(dpkg-query --search "$pwsh_install_dir/*" 2>/dev/null) || :
    while IFS= read -r owners; do
        [[ -z "$owners" || "$owners" == powershell:\ * || "$owners" == powershell:amd64:\ * ]] || {
            echo "Refusing to replace another package's PowerShell files: $owners" >&2
            return 1
        }
    done <<< "$other_owners"
    mv -T -- "$pwsh_install_dir" "$stage/previous" || return 1
    pwsh_recovery_moved=true
    DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l \
        apt-get install -y "${apt_options[@]}" -- "$stage/powershell.deb" || return 1
    package_info=$(dpkg-query -W -f='${Status}\t${Version}' powershell) || return 1
    [[ "$package_info" == "install ok installed"$'\t'"$package_version" ]] || {
        echo "PowerShell recovery did not install the verified package" >&2
        return 1
    }
    finish_apt_pwsh_install || return 1
    ensure_apt_pwsh_link || return 1
    publish_pwsh_provisioning_link || return 1
    pwsh_recovery_completed=true
)

publish_pwsh_provisioning_link() {
    local bin=/opt/runner-provisioning/bin link=/opt/runner-provisioning/bin/pwsh
    /usr/bin/python3 -I "$HELPER_SCRIPTS/check-build-toolcache.py" --provisioning-bin || return 1
    install -d -o root -g root -m 0755 -- "$bin" || return 1
    if [[ -L "$link" ]]; then
        [[ $(readlink -- "$link") == "$pwsh_executable" ]] || {
            echo "Conflicting PowerShell provisioning link: $link" >&2
            return 1
        }
    elif [[ -e "$link" ]]; then
        echo "Conflicting PowerShell provisioning entry: $link" >&2
        return 1
    else
        ln -sT -- "$pwsh_executable" "$link" || return 1
    fi
    /usr/bin/python3 -I "$HELPER_SCRIPTS/check-build-toolcache.py" --provisioning-bin
}

if is_ubuntu26 || is_arm64; then
    if [[ "$EUID" -ne 0 ]]; then
        echo "PowerShell installation requires root." >&2
        exit 1
    fi
    source "$HELPER_SCRIPTS/check-opt-permissions.sh"
    pwsh_opt_root=/opt
    pwsh_install_dir=/opt/microsoft/powershell/7
    pwsh_executable="$pwsh_install_dir/pwsh"
    pwsh_link=/usr/bin/pwsh

    for directory in / "$pwsh_opt_root" /usr /usr/bin; do
        validate_opt_directory "$directory"
    done
    pwsh_recovery=false
    if ! /usr/bin/python3 -I "$HELPER_SCRIPTS/check-build-toolcache.py" "$pwsh_install_dir" >/dev/null 2>&1; then
        if [[ "$live_host" != true ]]; then
            echo "Unsafe existing PowerShell installation: $pwsh_install_dir" >&2
            exit 1
        fi
        pwsh_recovery=true
    fi

    check_pwsh_link() {
        local attributes target relative
        if [[ -L "$pwsh_link" ]]; then
            attributes=$(stat -c '%u %h' -- "$pwsh_link")
            target=$(readlink -- "$pwsh_link")
            relative=$(realpath -ms --relative-to="${pwsh_link%/*}" "$pwsh_executable")
            if [[ "$attributes" != "0 1" || ( "$target" != "$pwsh_executable" && "$target" != "$relative" ) ]]; then
                echo "Refusing to replace conflicting PowerShell link: $pwsh_link" >&2
                exit 1
            fi
        elif [[ -e "$pwsh_link" ]]; then
            echo "Refusing to replace existing PowerShell file: $pwsh_link" >&2
            exit 1
        fi
    }
    check_pwsh_link

    # Do not overwrite paths managed by a Debian package.
    if ! command -v dpkg-query >/dev/null 2>&1; then
        echo "Cannot check PowerShell package ownership without dpkg-query" >&2
        exit 1
    fi
    for path in "$pwsh_link" "$pwsh_install_dir" "$pwsh_install_dir/*"; do
        if dpkg-query --search "$path" >/dev/null 2>&1; then
            echo "Refusing to modify package-owned PowerShell path: $path" >&2
            exit 1
        else
            query_status=$?
            if [[ "$query_status" -ne 1 ]]; then
                echo "Failed to check PowerShell package ownership: $path" >&2
                exit 1
            fi
        fi
    done

    # Only execute a binary after verifying the protected tree and link.
    if [[ "$pwsh_recovery" == false && -f "$pwsh_executable" && ! -L "$pwsh_executable" && -x "$pwsh_executable" ]]; then
        if ! installed_version=$("$pwsh_executable" --version); then
            echo "Cannot determine the existing PowerShell version." >&2
            exit 1
        fi
        installed_version=${installed_version#PowerShell }
        if [[ "$live_host" == true ]]; then
            if compare_live_pwsh_version "$installed_version"; then
                if [[ ! -L "$pwsh_link" ]]; then
                    ln -sT -- "$pwsh_executable" "$pwsh_link"
                fi
                publish_pwsh_provisioning_link
                echo "PowerShell version matches $pwsh_version."
                exit 0
            else
                comparison_status=$?
                [[ "$comparison_status" -eq 1 ]] || exit 1
            fi
        fi
        if [[ "$installed_version" == "$pwsh_version" || "$installed_version" == "$pwsh_version".* ]]; then
            if [[ ! -L "$pwsh_link" ]]; then
                ln -sT -- "$pwsh_executable" "$pwsh_link"
            fi
            publish_pwsh_provisioning_link
            echo "PowerShell version matches $pwsh_version."
            exit 0
        fi
    elif [[ "$pwsh_recovery" == false && "$live_host" == true && -e "$pwsh_install_dir" ]]; then
        echo "Incomplete existing PowerShell installation; refusing to replace $pwsh_install_dir" >&2
        exit 1
    fi

    # The stage is on the verified filesystem and never depends on TMPDIR.
    echo "Installing PowerShell $pwsh_version."
    pwsh_download_dir=$(mktemp -d "$pwsh_opt_root/.powershell.XXXXXXXX")
    published=false
    cleanup_pwsh_stage() {
        local status=$?
        if [[ "$status" -ne 0 && "$published" == true && -d "$pwsh_install_dir" ]]; then
            rm -rf -- "$pwsh_install_dir" || return 1
        fi
        if [[ "$status" -ne 0 && -d "$pwsh_download_dir/previous" ]]; then
            if ! mv -T -- "$pwsh_download_dir/previous" "$pwsh_install_dir"; then
                echo "Could not restore PowerShell from $pwsh_download_dir/previous" >&2
                return 1
            fi
        fi
        rm -rf -- "$pwsh_download_dir"
        return "$status"
    }
    trap cleanup_pwsh_stage EXIT
    export TMPDIR="$pwsh_download_dir"
    download_url=$(resolve_github_release_asset_url "PowerShell/PowerShell" "endswith(\"linux-${pwsh_arch}.tar.gz\")" "$pwsh_version" "" "true")
    download_verified_pwsh_asset "$download_url" "$pwsh_download_dir/powershell.tar.gz" tar
    mkdir "$pwsh_download_dir/payload"
    tar --no-same-owner --no-same-permissions -zxf "$pwsh_download_dir/powershell.tar.gz" -C "$pwsh_download_dir/payload"
    /usr/bin/python3 -I "$HELPER_SCRIPTS/check-build-toolcache.py" "$pwsh_download_dir/payload"
    if [[ -L "$pwsh_download_dir/payload/pwsh" || ! -f "$pwsh_download_dir/payload/pwsh" ]]; then
        echo "Refusing invalid PowerShell executable in archive." >&2
        exit 1
    fi
    chmod 0755 "$pwsh_download_dir/payload/pwsh"
    if [[ "$live_host" == true ]]; then
        staged_version=$("$pwsh_download_dir/payload/pwsh" --version)
        staged_version=${staged_version#PowerShell }
        if ! compare_live_pwsh_version "$staged_version"; then
            echo "Staged PowerShell does not match requested $pwsh_version" >&2
            exit 1
        fi
    fi

    if [[ "$pwsh_recovery" == true ]]; then
        restore_pwsh_parent_modes
        check_pwsh_replacement_target
    fi
    if [[ ! -d "${pwsh_install_dir%/*}" ]]; then
        install -d -m 0755 -- "${pwsh_install_dir%/*}"
    fi
    if [[ "$(stat -c '%d' -- "$pwsh_download_dir")" != "$(stat -c '%d' -- "${pwsh_install_dir%/*}")" ]]; then
        echo "PowerShell staging and installation must share a filesystem." >&2
        exit 1
    fi
    if [[ -d "$pwsh_install_dir" ]]; then
        mv -T -- "$pwsh_install_dir" "$pwsh_download_dir/previous"
    fi
    mv -T -n -- "$pwsh_download_dir/payload" "$pwsh_install_dir"
    if [[ -e "$pwsh_download_dir/payload" ]]; then
        echo "PowerShell destination already exists." >&2
        exit 1
    fi
    published=true
    /usr/bin/python3 -I "$HELPER_SCRIPTS/check-build-toolcache.py" "$pwsh_install_dir"
    check_pwsh_link
    if [[ ! -L "$pwsh_link" ]]; then
        ln -sT -- "$pwsh_executable" "$pwsh_link"
    fi
    publish_pwsh_provisioning_link
else
    source "$HELPER_SCRIPTS/check-opt-permissions.sh"
    pwsh_opt_root=/opt
    pwsh_install_dir=/opt/microsoft/powershell/7
    pwsh_executable="$pwsh_install_dir/pwsh"
    pwsh_link=/usr/bin/pwsh

    check_apt_pwsh_link() {
        local directory attributes target relative
        for directory in / /usr /usr/bin "$pwsh_opt_root"; do
            validate_opt_directory "$directory" || return 1
        done
        if [[ -L "$pwsh_link" ]]; then
            attributes=$(stat -c '%u %h' -- "$pwsh_link") || return 1
            target=$(readlink -- "$pwsh_link") || return 1
            relative=$(realpath -ms --relative-to="${pwsh_link%/*}" "$pwsh_executable") || return 1
            if [[ "$attributes" != "0 1" || ( "$target" != "$pwsh_executable" && "$target" != "$relative" ) ]]; then
                echo "Refusing conflicting PowerShell link: $pwsh_link" >&2
                return 1
            fi
        elif [[ -e "$pwsh_link" ]]; then
            echo "Refusing conflicting PowerShell file: $pwsh_link" >&2
            return 1
        fi
    }

    check_apt_pwsh_paths() {
        check_apt_pwsh_link || return 1
        /usr/bin/python3 -I "$HELPER_SCRIPTS/check-build-toolcache.py" "$pwsh_install_dir"
    }

    finish_apt_pwsh_install() {
        local cleanup_status=0
        remove_unowned_apt_pwsh_links || cleanup_status=$?
        check_apt_pwsh_paths || return 1
        [[ "$cleanup_status" -eq 0 ]]
    }

    ensure_apt_pwsh_link() {
        if [[ ! -f "$pwsh_executable" || -L "$pwsh_executable" || ! -x "$pwsh_executable" ]]; then
            echo "PowerShell executable is missing or invalid: $pwsh_executable" >&2
            return 1
        fi
        if [[ ! -L "$pwsh_link" ]]; then
            ln -sT -- "$pwsh_executable" "$pwsh_link" || return 1
        fi
    }

    check_apt_pwsh_link
    if ! /usr/bin/python3 -I "$HELPER_SCRIPTS/check-build-toolcache.py" "$pwsh_install_dir" >/dev/null 2>&1; then
        if [[ "$live_host" != true ]]; then
            echo "Unsafe existing PowerShell installation: $pwsh_install_dir" >&2
            exit 1
        fi
        recover_apt_pwsh_tree
        exit 0
    fi
    reinstall=false
    downgrade=false
    if package_info=$(dpkg-query -W -f='${Status}\t${Version}' powershell 2>/dev/null); then
        package_status=${package_info%%$'\t'*}
        installed_version=${package_info#*$'\t'}
        if [[ "$live_host" == true && "$package_status" != "install ok installed" &&
              "$package_status" != "hold ok installed" && "$package_status" != "deinstall ok config-files" ]]; then
            echo "Unexpected PowerShell package state: $package_status" >&2
            exit 1
        fi
        if [[ "$live_host" == true && ( "$package_status" == "install ok installed" || "$package_status" == "hold ok installed" ) ]]; then
            numeric_version=$(get_live_pwsh_package_version "$installed_version")
            if can_downgrade_live_apt_pwsh "$numeric_version"; then
                if [[ "$package_status" == "hold ok installed" ]]; then
                    echo "PowerShell package is held; refusing to downgrade it" >&2
                    exit 1
                fi
                downgrade=true
            elif compare_live_pwsh_version "$numeric_version"; then
                if [[ -f "$pwsh_executable" && ! -L "$pwsh_executable" && -x "$pwsh_executable" ]]; then
                    ensure_apt_pwsh_link
                    publish_pwsh_provisioning_link
                    echo "PowerShell version matches $pwsh_version."
                    exit 0
                fi
                if [[ "$package_status" == "hold ok installed" ]]; then
                    echo "PowerShell package is held; refusing to reinstall it" >&2
                    exit 1
                fi
                reinstall=true
            else
                comparison_status=$?
                [[ "$comparison_status" -eq 1 ]] || exit 1
                if [[ "$package_status" == "hold ok installed" ]]; then
                    echo "PowerShell package is held; refusing to update it" >&2
                    exit 1
                fi
            fi
        fi
        if [[ "$package_status" == "install ok installed" &&
              "$live_host" == false &&
              ( "$installed_version" == "$pwsh_version" || "$installed_version" == "$pwsh_version".* ) ]]; then
            if [[ -f "$pwsh_executable" && ! -L "$pwsh_executable" && -x "$pwsh_executable" ]]; then
                ensure_apt_pwsh_link
                publish_pwsh_provisioning_link
                echo "PowerShell version matches $pwsh_version."
                exit 0
            fi
            reinstall=true
        fi
    else
        query_status=$?
        if [[ "$query_status" -ne 1 ]]; then
            echo "Failed to query the PowerShell package." >&2
            exit 1
        fi
    fi
    echo "Installing PowerShell $pwsh_version."
    if [[ "$live_host" == true ]]; then
        if [[ "$pwsh_version" =~ ^[0-9]+\.[0-9]+$ ]]; then
            package_selection="powershell=${pwsh_version}.*"
        else
            package_selection="powershell=${pwsh_version}-*"
        fi
        apt_options=(--no-remove -o Dpkg::Options::=--force-confold)
        if [[ "$downgrade" == true ]]; then
            apt_options+=(--allow-downgrades)
        fi
        if [[ "$reinstall" == true ]]; then
            apt_options+=(--reinstall)
        fi
        simulation=$(LC_ALL=C DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l \
            apt-get -s install "${apt_options[@]}" -- "$package_selection")
        candidate_pattern='[(]([^[:space:]()]+)'
        simulated_package_version=
        while read -r action package remainder; do
            case "$action" in
                Remv|Purg)
                    echo "Refusing PowerShell installation that removes packages: $action $package" >&2
                    exit 1 ;;
                Inst|Conf)
                    if [[ "$package" != powershell ]]; then
                        echo "Refusing PowerShell installation that changes another package: $action $package" >&2
                        exit 1
                    fi
                    if [[ "$action" == Inst ]]; then
                        if [[ ! "$remainder" =~ $candidate_pattern ]]; then
                            echo "Cannot determine simulated PowerShell version: $remainder" >&2
                            exit 1
                        fi
                        simulated_package_version=${BASH_REMATCH[1]}
                        candidate_version=$(get_live_pwsh_package_version "$simulated_package_version")
                        compare_live_pwsh_version "$candidate_version" || {
                            echo "Simulated PowerShell does not match requested $pwsh_version" >&2
                            exit 1
                        }
                    fi ;;
            esac
        done <<< "$simulation"
        if [[ "$downgrade" == true && -z "$simulated_package_version" ]]; then
            echo "Refusing PowerShell downgrade without a simulated package version" >&2
            exit 1
        fi
        # Install the exact version reviewed in the simulation when downgrading.
        if [[ "$downgrade" == true ]]; then
            package_selection="powershell=$simulated_package_version"
        fi
        DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l \
            apt-get install -y "${apt_options[@]}" -- "$package_selection"
        package_info=$(dpkg-query -W -f='${Status}\t${Version}' powershell)
        [[ "${package_info%%$'\t'*}" == "install ok installed" ]] || {
            echo "PowerShell package installation did not complete" >&2
            exit 1
        }
        numeric_version=$(get_live_pwsh_package_version "${package_info#*$'\t'}")
        compare_live_pwsh_version "$numeric_version" || {
            echo "Installed PowerShell does not match requested $pwsh_version" >&2
            exit 1
        }
    elif [[ "$reinstall" == true ]]; then
        DEBIAN_FRONTEND=noninteractive apt-get install -y --reinstall -- "powershell=${pwsh_version}*"
    else
        DEBIAN_FRONTEND=noninteractive apt-get install -y -- "powershell=${pwsh_version}*"
    fi
    finish_apt_pwsh_install
    ensure_apt_pwsh_link
    publish_pwsh_provisioning_link
fi
