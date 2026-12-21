#!/bin/bash -e
################################################################################
##  File:  configure-apt-mock.sh
##  Desc:  A temporary workaround for https://github.com/Azure/azure-linux-extensions/issues/1238.
##         Cleaned up during cleanup.sh.
################################################################################

# Ansible also invokes this script explicitly with bash.
set -e

source "$HELPER_SCRIPTS/build-toolcache.sh"
prepare_build_toolcache "$HELPER_SCRIPTS"
installer_stage=$(create_build_toolcache_stage)
trap 'rm -rf -- "$installer_stage"' EXIT

for real_tool in /usr/bin/apt /usr/bin/apt-get /usr/bin/apt-key; do
    tool=$(basename "$real_tool")
    {
        printf '#!/bin/sh\nreal_tool=%s\n' "$real_tool"
        cat <<'WRAPPER'

err=$(mktemp) || exit 1
trap 'rm -f "$err"' EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

# Identify the command after any global options. An install argument named
# "update" must not be treated as an update command.
is_update=false
case "$real_tool" in
    */apt|*/apt-get)
        option_value=false
        for argument do
            if [ "$option_value" = true ]; then
                option_value=false
                continue
            fi
            case "$argument" in
                -o|-c|-t|--option|--config-file|--target-release|--default-release)
                    option_value=true ;;
                -*) ;;
                update) is_update=true; break ;;
                *) break ;;
            esac
        done
        ;;
esac

transient='Could not get lock|Problem renaming the file /var/cache/apt/(src)?pkgcache\.bin|Could not open file /var/lib/apt/lists|IPC connect call failed|Temporary failure in name resolution|Temporary failure resolving|Could not connect|Connection timed out|Connection failed|Connection reset by peer|Network is unreachable|dpkg frontend is locked by another process'
retry_pattern=$transient

attempt=1
while :; do
    if "$real_tool" "$@" 2>"$err"; then
        status=0
    else
        status=$?
    fi
    cat "$err" >&2

    if [ "$status" -eq 0 ]; then
        # apt may exit 0 after ignoring failed index downloads and using old
        # indexes. Treat that as an incomplete update.
        partial_update="$transient|Failed to fetch|Some index files failed to download"
        if [ "$is_update" != true ] || ! grep -Eq "$partial_update" "$err"; then
            exit 0
        fi
        status=100
        retry_pattern=$partial_update
    fi

    # Preserve the real exit status, or 100 for a partial update.
    if [ "$attempt" -ge 30 ] || ! grep -Eq "$retry_pattern" "$err"; then
        exit "$status"
    fi

    printf '...retry %s\n' "$attempt" >&2
    sleep 5 || exit "$status"
    attempt=$((attempt + 1))
done
WRAPPER
    } > "$installer_stage/$tool"
    publish_provisioning_binary "$installer_stage/$tool" "$tool"
done
