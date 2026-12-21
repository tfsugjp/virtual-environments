#!/bin/bash -e
################################################################################
##  File:  install-mssql-tools.sh
##  Desc:  Install MS SQL Server client tools
################################################################################

source "$HELPER_SCRIPTS/install.sh"
source "$HELPER_SCRIPTS/build-toolcache.sh"
prepare_build_toolcache "$HELPER_SCRIPTS"
export ACCEPT_EULA=Y DEBIAN_FRONTEND=noninteractive

# Extract the authenticated package into the private prefix. The original
# /opt/mssql-tools tree and unrelated /usr/local/bin entries remain untouched.
update_live_apt_cache
install_live_apt_packages -- msodbcsql17 unixodbc-dev
installer_stage=$(create_build_toolcache_stage)
trap 'rm -rf -- "$installer_stage"' EXIT
(
    cd "$installer_stage"
    apt-get -o APT::Get::AllowUnauthenticated=false \
        -o Acquire::AllowInsecureRepositories=false download mssql-tools
)
shopt -s nullglob
packages=("$installer_stage"/mssql-tools_*.deb)
(( ${#packages[@]} == 1 )) || { echo "Expected one mssql-tools package" >&2; exit 1; }
mkdir "$installer_stage/extracted"
dpkg-deb -x "${packages[0]}" "$installer_stage/extracted"
validate_build_toolcache_stage "$HELPER_SCRIPTS" "$installer_stage/extracted"
sql_root="$PROVISIONING_PREFIX/mssql-tools"
validate_build_toolcache_stage "$HELPER_SCRIPTS" "$sql_root"
mv -T -- "$installer_stage/extracted/opt/mssql-tools" "$installer_stage/payload"
publish_provisioning_tree "$HELPER_SCRIPTS" "$installer_stage/payload" mssql-tools
for name in sqlcmd bcp; do
    link_provisioning_tool "$(realpath -e -- "$sql_root/bin/$name")" "$name"
done
PATH="$PROVISIONING_BIN:$PATH" invoke_tests "Tools" "MSSQLCommandLineTools"
