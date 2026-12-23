#!/bin/bash -e -o pipefail
################################################################################
##  File:  install-vcpkg.sh
##  Desc:  Install vcpkg
################################################################################

source ~/utils/utils.sh

# Keep executable tools under a root-owned path. Only vcpkg's working
# directories need to be writable by the provisioning and runner user.
provisioning=/opt/runner-provisioning
VCPKG_INSTALLATION_ROOT="$provisioning/vcpkg"
for directory in /opt "$provisioning" "$provisioning/bin"; do
    [[ ! -L "$directory" ]] || { echo "Refusing a symlink: $directory" >&2; exit 1; }
    if [[ ! -e "$directory" ]]; then
        /usr/bin/sudo /bin/mkdir -m 0755 "$directory"
    fi
    [[ -d "$directory" ]] || { echo "Invalid directory: $directory" >&2; exit 1; }
    read -r owner mode <<< "$(/usr/bin/stat -f '%u %Lp' "$directory")"
    [[ "$owner" == 0 && "$mode" =~ ^[0-7]+$ ]] && (( (8#$mode & 022) == 0 )) || {
        echo "Unsafe provisioning directory: $directory" >&2; exit 1;
    }
done

if [[ ! -e "$VCPKG_INSTALLATION_ROOT" && ! -L "$VCPKG_INSTALLATION_ROOT" ]]; then
    stage=$(/usr/bin/sudo /usr/bin/mktemp -d "$provisioning/.vcpkg.XXXXXXXX")
    [[ "$stage" == "$provisioning/.vcpkg."* ]] || { echo "Invalid vcpkg stage" >&2; exit 1; }
    trap '/usr/bin/sudo /bin/rm -rf -- "$stage"' EXIT
    /usr/bin/sudo /usr/bin/env -i HOME=/var/root PATH=/usr/bin:/bin:/usr/sbin:/sbin \
        GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null /usr/bin/git -c core.hooksPath=/dev/null \
        clone -- https://github.com/Microsoft/vcpkg "$stage/payload"
    /usr/bin/sudo /usr/bin/env -i HOME=/var/root PATH=/usr/bin:/bin:/usr/sbin:/sbin \
        /bin/bash "$stage/payload/bootstrap-vcpkg.sh"
    /usr/bin/sudo /bin/mv "$stage/payload" "$VCPKG_INSTALLATION_ROOT"
fi
[[ -d "$VCPKG_INSTALLATION_ROOT" && ! -L "$VCPKG_INSTALLATION_ROOT" &&
   -f "$VCPKG_INSTALLATION_ROOT/vcpkg" && ! -L "$VCPKG_INSTALLATION_ROOT/vcpkg" ]] || {
    echo "Invalid managed vcpkg installation" >&2; exit 1;
}
for path in "$VCPKG_INSTALLATION_ROOT" "$VCPKG_INSTALLATION_ROOT/vcpkg" \
    "$VCPKG_INSTALLATION_ROOT/.git" "$VCPKG_INSTALLATION_ROOT/.git/config"; do
    [[ ! -L "$path" ]] || { echo "Refusing a symlink: $path" >&2; exit 1; }
    read -r owner mode <<< "$(/usr/bin/stat -f '%u %Lp' "$path")"
    [[ "$owner" == 0 && "$mode" =~ ^[0-7]+$ ]] && (( (8#$mode & 022) == 0 )) || {
        echo "Unsafe managed vcpkg path: $path" >&2; exit 1;
    }
done
for directory in buildtrees downloads packages installed; do
    path="$VCPKG_INSTALLATION_ROOT/$directory"
    [[ ! -L "$path" ]] || { echo "Refusing a symlink: $path" >&2; exit 1; }
    if [[ ! -e "$path" ]]; then
        /usr/bin/sudo /usr/bin/install -d -o "$(/usr/bin/id -u)" -g "$(/usr/bin/id -g)" -m 0755 "$path"
    fi
    [[ -d "$path" && "$(/usr/bin/stat -f '%u' "$path")" == "$(/usr/bin/id -u)" ]] || {
        echo "Invalid vcpkg working directory: $path" >&2; exit 1;
    }
done
link="$provisioning/bin/vcpkg"
if [[ -L "$link" ]]; then
    [[ "$(/usr/bin/readlink "$link")" == "$VCPKG_INSTALLATION_ROOT/vcpkg" ]] || {
        echo "Refusing to replace an unmanaged vcpkg link" >&2; exit 1;
    }
elif [[ -e "$link" ]]; then
    echo "Refusing to replace an unmanaged vcpkg executable" >&2; exit 1
else
    /usr/bin/sudo /bin/ln -s "$VCPKG_INSTALLATION_ROOT/vcpkg" "$link"
fi

export VCPKG_INSTALLATION_ROOT
if ! git config --global --get-all safe.directory | grep -Fxq "$VCPKG_INSTALLATION_ROOT"; then
    git config --global --add safe.directory "$VCPKG_INSTALLATION_ROOT"
fi
grep -Fxq "export VCPKG_INSTALLATION_ROOT=$VCPKG_INSTALLATION_ROOT" ~/.bashrc 2>/dev/null ||
    echo "export VCPKG_INSTALLATION_ROOT=$VCPKG_INSTALLATION_ROOT" >> ~/.bashrc
"$link" integrate install
# Retain the user-facing command on existing runner PATHs.
if [[ -L /usr/local/bin/vcpkg ]]; then
    old_target=$(/usr/bin/readlink /usr/local/bin/vcpkg)
    [[ "$old_target" == "$link" || "$old_target" == /usr/local/share/vcpkg/vcpkg ]] || {
        echo "Refusing to replace an unmanaged vcpkg link" >&2; exit 1;
    }
    ln -sf "$link" /usr/local/bin/vcpkg
elif [[ -e /usr/local/bin/vcpkg ]]; then
    echo "Refusing to replace an unmanaged vcpkg executable" >&2; exit 1
else
    ln -s "$link" /usr/local/bin/vcpkg
fi

invoke_tests "Common" "vcpkg"
