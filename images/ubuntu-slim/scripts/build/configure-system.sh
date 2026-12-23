#!/bin/bash -e
################################################################################
##  File: configure-system.sh
##  Desc: Post deployment system configuration actions
################################################################################

source $HELPER_SCRIPTS/etc-environment.sh
source $HELPER_SCRIPTS/os.sh

# pipx requires protected parent directories. Create only its managed directories
# and refuse to use existing directories with unsafe ownership or permissions.
for directory in /opt /opt/pipx /opt/pipx/venvs; do
    [[ ! -L "$directory" ]] || { echo "Refusing a symlink: $directory" >&2; exit 1; }
    if [[ ! -e "$directory" ]]; then
        mkdir -m 0755 "$directory"
    fi
    [[ -d "$directory" ]] || { echo "Not a directory: $directory" >&2; exit 1; }
    owner=$(stat -c '%u' "$directory")
    mode=$(stat -c '%a' "$directory")
    [[ "$owner" == 0 ]] && (( (8#$mode & 022) == 0 )) || {
        echo "Unsafe directory ownership or permissions: $directory" >&2; exit 1;
    }
done

# Remove quotes around PATH
ENVPATH=$(grep 'PATH=' /etc/environment | head -n 1 | sed -z 's/^PATH=*//')
ENVPATH=${ENVPATH#"\""}
ENVPATH=${ENVPATH%"\""}
replace_etc_environment_variable "PATH" "${ENVPATH}"
