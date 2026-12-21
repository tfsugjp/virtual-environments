#!/bin/bash -e
################################################################################
##  File:  install-postgresql.sh
##  Desc:  Install PostgreSQL
################################################################################

export PATH=/usr/sbin:/usr/bin:/sbin:/bin
live_host=false
case "$#:${1-}" in
    0:) ;;
    1:--live-host) live_host=true ;;
    *) echo "Usage: $0 [--live-host]" >&2; exit 2 ;;
esac

# Source the helpers
source "$HELPER_SCRIPTS/os.sh"
source "$HELPER_SCRIPTS/install.sh"

REPO_URL="https://apt.postgresql.org/pub/repos/apt/"

# A new PostgreSQL server runs maintainer scripts that can start its cluster.
# Refuse any existing PostgreSQL installation, policy or unit before using
# a temporary policy for the new service.
install_new_live_postgresql() (
    local version=$1 policy=/usr/sbin/policy-rc.d stage= installed=false
    local path units rc mode
    shift
    [[ $EUID -eq 0 ]] || { echo "Live installation requires root" >&2; return 1; }
    validate_download_path /usr/sbin directory || return 1
    mode=$(stat -c '%a' /usr/sbin)
    [[ $(stat -c '%u' /usr/sbin) == 0 ]] && (( (8#$mode & 022) == 0 )) || {
        echo "Unprotected /usr/sbin" >&2
        return 1
    }
    shopt -s nullglob
    for path in "$policy" /etc/postgresql /etc/postgresql-common /var/lib/postgresql \
        /usr/lib/postgresql /run/postgresql /etc/init.d/postgres* \
        /etc/systemd/system/postgres* /run/systemd/system/postgres* \
        /usr/lib/systemd/system/postgres*; do
        if [[ -e $path || -L $path ]]; then
            echo "Refusing live PostgreSQL installation: existing $path" >&2
            return 1
        fi
    done
    units=$(systemctl list-unit-files --no-legend --no-pager 'postgres*') || return 1
    [[ -z $units ]] || { echo "Existing PostgreSQL unit files" >&2; return 1; }
    units=$(systemctl list-units --all --no-legend --no-pager 'postgres*') || return 1
    [[ -z $units ]] || { echo "Existing PostgreSQL units" >&2; return 1; }
    if pgrep -x postgres >/dev/null; then
        echo "Existing PostgreSQL process" >&2
        return 1
    else
        rc=$?
        [[ $rc == 1 ]] || { echo "Cannot inspect PostgreSQL processes" >&2; return 1; }
    fi

    stage=$(mktemp -d /usr/sbin/.runner-pg-policy.XXXXXXXX) || return 1
    cleanup_pg_policy() {
        local result=$?
        trap - EXIT
        # Only units absent at preflight can have been created by this install.
        if [[ $installed == true ]]; then
            for path in "postgresql@$version-main.service" postgresql.service; do
                if systemctl is-active --quiet "$path"; then
                    systemctl stop "$path" || result=1
                fi
            done
            if systemctl list-unit-files --no-legend --no-pager postgresql.service | grep -q '^postgresql.service'; then
                systemctl disable postgresql.service || result=1
            fi
        fi
        if [[ ! -L $policy && $policy -ef $stage/policy ]]; then
            rm -f -- "$policy" || result=1
        elif [[ -e $policy || -L $policy ]]; then
            echo "Policy changed during installation; refusing to remove it" >&2
            result=1
        fi
        rm -f -- "$stage/policy" || result=1
        rmdir -- "$stage" || result=1
        exit "$result"
    }
    trap cleanup_pg_policy EXIT
    trap 'exit 129' HUP
    trap 'exit 130' INT
    trap 'exit 143' TERM
    cat > "$stage/policy" <<'POLICY'
#!/bin/sh
case "$1:$2" in
    postgresql*:start|postgresql*:restart|postgresql*:try-restart|postgresql*:reload|postgresql*:force-reload)
        exit 101 ;;
    *) exit 0 ;;
esac
POLICY
    chmod 0755 "$stage/policy"
    # GNU ln -T fails if any file or symlink already occupies the path.
    ln -T -- "$stage/policy" "$policy" || return 1
    installed=true
    install_live_apt_packages "$@" "postgresql-$version" libpq-dev
)

if [[ "$live_host" == true ]]; then
    # Use a private, temporary source without replacing the host's PGDG
    # configuration or altering the state of an installed service.
    toolset_version=$(get_toolset_value '.postgresql.version')
    [[ $toolset_version =~ ^[0-9]+$ ]] || { echo "Invalid PostgreSQL version" >&2; exit 1; }
    apt_sources=()
    if ! grep -RqsF 'apt.postgresql.org' /etc/apt/sources.list /etc/apt/sources.list.d; then
        validate_download_path /var/tmp directory
        live_repo_dir=$(mktemp -d /var/tmp/runner-pgdg.XXXXXXXX)
        trap 'rm -rf -- "$live_repo_dir"' EXIT
        chmod 0755 "$live_repo_dir"
        mkdir -m 0700 "$live_repo_dir/gnupg"
        wget -qO "$live_repo_dir/key.asc" https://www.postgresql.org/media/keys/ACCC4CF8.asc
        GNUPGHOME="$live_repo_dir/gnupg" gpg --no-options --batch --yes --dearmor --output "$live_repo_dir/key.gpg" "$live_repo_dir/key.asc"
        chmod 0644 "$live_repo_dir/key.gpg"
        printf 'deb [signed-by=%s/key.gpg] %s %s-pgdg main\n' \
            "$live_repo_dir" "$REPO_URL" "$(lsb_release -cs)" > "$live_repo_dir/pgdg.list"
        chmod 0644 "$live_repo_dir/pgdg.list"
        apt_sources=(-o "Dir::Etc::sourcelist=$live_repo_dir/pgdg.list" -o Dir::Etc::sourceparts=/etc/apt/sources.list.d)
    fi
    update_live_apt_cache "${apt_sources[@]}"
    if status=$(dpkg-query -W -f='${Status}' "postgresql-$toolset_version" 2>/dev/null) &&
       [[ $status == 'install ok installed' ]]; then
        install_live_apt_packages "${apt_sources[@]}" -- "postgresql-$toolset_version" libpq-dev
    else
        install_new_live_postgresql "$toolset_version" "${apt_sources[@]}" --
    fi
    invoke_tests "Databases" "PostgreSQL"
    exit 0
fi

# Preparing repo for PostgreSQL
wget -qO - https://www.postgresql.org/media/keys/ACCC4CF8.asc | gpg --dearmor > /usr/share/keyrings/postgresql.gpg
echo "deb [signed-by=/usr/share/keyrings/postgresql.gpg] $REPO_URL $(lsb_release -cs)-pgdg main" > /etc/apt/sources.list.d/pgdg.list

# Fetch PostgreSQL version to install from the toolset
toolset_version=$(get_toolset_value '.postgresql.version')

# Install PostgreSQL
echo "Install PostgreSQL"
apt update
apt-get install postgresql-$toolset_version

echo "Install libpq-dev"
apt-get install libpq-dev

# Disable postgresql.service
systemctl is-active --quiet postgresql.service && systemctl stop postgresql.service
systemctl disable postgresql.service

rm /etc/apt/sources.list.d/pgdg.list
rm /usr/share/keyrings/postgresql.gpg

echo "postgresql $REPO_URL" >> $HELPER_SCRIPTS/apt-sources.txt

invoke_tests "Databases" "PostgreSQL"
