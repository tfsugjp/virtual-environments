#!/bin/bash -e
################################################################################
##  File: check-opt-permissions.sh
##  Desc: Validate the system tools directory without changing it
################################################################################

validate_opt_directory() {
    local directory=$1 attributes owner mode
    if [[ -L "$directory" || ! -d "$directory" ]]; then
        echo "Refusing to use a missing or linked system tools directory: $directory" >&2
        return 1
    fi
    attributes=$(stat -c '%u %a' -- "$directory") || return 1
    read -r owner mode <<< "$attributes"
    if [[ "$owner" != 0 || ! "$mode" =~ ^[0-7]+$ ]]; then
        echo "System tools directory must be owned by root: $directory" >&2
        return 1
    fi
    if (( (8#$mode & 0022) != 0 )); then
        echo "System tools directory is writable by group or others: $directory. Restore it from a trusted baseline before rerunning." >&2
        return 1
    fi
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    validate_opt_directory /opt
fi
