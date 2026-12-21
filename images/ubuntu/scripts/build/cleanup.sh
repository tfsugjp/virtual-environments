#!/bin/bash -e
################################################################################
##  File:  cleanup.sh
##  Desc:  Perform cleanup
################################################################################

cleanup_temporary_files() {
    local temporary_directory=$1

    # Keep runtime directories used by snapd and systemd services intact.
    find "$temporary_directory" -mindepth 1 -maxdepth 1 \
        ! -name '.*' ! -name 'snap-private-tmp' ! -name 'systemd-private-*' \
        -exec rm -rf -- {} +
}

ensure_snap_private_tmp() {
    local temporary_directory=$1 uid=$2 gid=$3
    # Use directory descriptors so a symlink cannot redirect privileged changes.
    /usr/bin/python3 - "$temporary_directory" "$uid" "$gid" <<'PYTHON'
import os
import stat
import sys

parent, uid, gid = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
name = "snap-private-tmp"
flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW

try:
    parent_fd = os.open(parent, flags)
    try:
        try:
            os.mkdir(name, mode=0o700, dir_fd=parent_fd)
        except FileExistsError:
            pass
        directory_fd = os.open(name, flags, dir_fd=parent_fd)
        try:
            info = os.fstat(directory_fd)
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != uid:
                raise SystemExit(f"Unsafe ownership for {parent}/{name}")
            os.fchmod(directory_fd, 0o700)
            if info.st_gid != gid:
                os.fchown(directory_fd, uid, gid)
            current = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
            if (current.st_dev, current.st_ino) != (info.st_dev, info.st_ino):
                raise SystemExit(f"Directory changed while configuring {parent}/{name}")
        finally:
            os.close(directory_fd)
    finally:
        os.close(parent_fd)
except OSError as error:
    raise SystemExit(f"Cannot configure {parent}/{name}: {error}") from error
PYTHON
}

# before cleanup
source "$HELPER_SCRIPTS/build-toolcache.sh"
prepare_build_toolcache "$HELPER_SCRIPTS"
before=$(df / -Pm | awk 'NR==2{print $4}')

# clears out the local repository of retrieved package files
# It removes everything but the lock file from /var/cache/apt/archives/ and /var/cache/apt/archives/partial
apt-get clean
rm -f /etc/apt/apt.conf.d/zz-snapshot # remove APT snapshot configuration
cleanup_temporary_files /tmp
ensure_snap_private_tmp /tmp 0 0
rm -rf /root/.cache

# journalctl
if command -v journalctl; then
    journalctl --rotate
    journalctl --vacuum-time=1s
fi

# delete all .gz and rotated file
find /var/log -type f -regex ".*\.gz$" -delete
find /var/log -type f -regex ".*\.[0-9]$" -delete

# wipe log files
find /var/log/ -type f -exec cp /dev/null {} \;

# delete symlink for tests running
rm -f -- "$PROVISIONING_BIN/invoke_tests"

# remove apt mock
for tool in apt apt-get apt-key;do
    rm -f -- "$PROVISIONING_BIN/$tool"
done

# after cleanup
after=$(df / -Pm | awk 'NR==2{print $4}')

# display size
echo "Before: $before MB"
echo "After : $after MB"
echo "Delta : $(($after-$before)) MB"
