#!/bin/bash -e
################################################################################
##  File:  install-vcpkg.sh
##  Desc:  Install vcpkg
################################################################################

if (( EUID != 0 )); then
  echo "vcpkg installation requires root." >&2
  exit 1
fi

export PATH=/usr/sbin:/usr/bin:/sbin:/bin:/usr/local/sbin:/usr/local/bin
export HOME=/root
export PSModulePath=/usr/local/share/powershell/Modules:/usr/share/powershell/Modules:/opt/microsoft/powershell/7/Modules
export AGENT_TOOLSDIRECTORY=/opt/hostedtoolcache RUNNER_TOOL_CACHE=/opt/hostedtoolcache
unset BASH_ENV ENV CDPATH CURL_HOME XDG_CONFIG_HOME XDG_CACHE_HOME XDG_DATA_HOME XDG_STATE_HOME
unset LD_PRELOAD LD_LIBRARY_PATH PYTHONPATH PYTHONHOME CURL_CA_BUNDLE SSL_CERT_FILE SSL_CERT_DIR
unset VCPKG_ROOT VCPKG_DOWNLOADS VCPKG_DEFAULT_BINARY_CACHE VCPKG_REGISTRIES_CACHE
umask 022

source "$HELPER_SCRIPTS/build-toolcache.sh"
source "$HELPER_SCRIPTS/check-opt-permissions.sh"
source "$HELPER_SCRIPTS/etc-environment.sh"
source "$HELPER_SCRIPTS/install.sh"
source "$HELPER_SCRIPTS/os.sh"

VCPKG_INSTALLATION_ROOT=/usr/local/share/vcpkg
# Validate the existing tree and its ancestors before touching any of them.
validate_build_toolcache_stage "$HELPER_SCRIPTS" "$VCPKG_INSTALLATION_ROOT"
validate_opt_directory /usr/local/bin

vcpkg_link=/usr/local/bin/vcpkg
if [[ -L "$vcpkg_link" ]]; then
  if [[ $(stat -c '%u:%h' -- "$vcpkg_link") != 0:1 ||
        $(readlink -- "$vcpkg_link") != "$VCPKG_INSTALLATION_ROOT/vcpkg" ]]; then
    echo "Refusing to replace an unexpected vcpkg link: $vcpkg_link" >&2
    exit 1
  fi
elif [[ -e "$vcpkg_link" ]]; then
  if [[ ! -f "$vcpkg_link" || $(stat -c '%u:%a:%h' -- "$vcpkg_link") != 0:755:1 ]] ||
     ! grep -Fxq '# Installed by the vcpkg build script.' "$vcpkg_link"; then
    echo "Refusing to replace an unmanaged vcpkg executable: $vcpkg_link" >&2
    exit 1
  fi
fi

# Keep the staging tree on the destination filesystem for an atomic replacement.
build_stage=$(mktemp -d /usr/local/share/.vcpkg-build.XXXXXXXX)
wrapper_tmp=
cleanup_vcpkg_stage() {
  if [[ -n "$wrapper_tmp" ]]; then
    rm -f -- "$wrapper_tmp"
  fi
  if [[ -e "$build_stage/.previous-tree" || -L "$build_stage/.previous-tree" ]]; then
    echo "Retaining the vcpkg recovery tree: $build_stage" >&2
    return
  fi
  rm -rf -- "$build_stage"
}
trap cleanup_vcpkg_stage EXIT
mkdir -p "$build_stage/home" "$build_stage/tmp"
export TMPDIR="$build_stage/tmp"

# Preserve proxy settings without exposing their values in process arguments.
proxy_file="$build_stage/proxy-env"
touch "$proxy_file"
chmod 0600 "$proxy_file"
for proxy in http_proxy https_proxy no_proxy HTTP_PROXY HTTPS_PROXY NO_PROXY; do
  if [[ -n "${!proxy:-}" ]]; then
    printf 'export %s=%q\n' "$proxy" "${!proxy}" >> "$proxy_file"
  fi
done

# Build with a private home and a clean environment to avoid running user tools.
build_env=(/usr/bin/env -i "PATH=$PATH" "HOME=$build_stage/home" "TMPDIR=$build_stage/tmp"
  LANG=C.UTF-8 GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null)
if is_arm64; then
  build_env+=(VCPKG_FORCE_SYSTEM_BINARIES=1)
fi
build_env+=(/bin/bash -c 'source "$1"; shift; exec "$@"' -- "$proxy_file")

"${build_env[@]}" /usr/bin/git -c core.hooksPath=/dev/null clone -- https://github.com/Microsoft/vcpkg "$build_stage/payload"
vcpkg_commit=$(get_toolset_value '.vcpkg.commit // empty')
if [[ -n "$vcpkg_commit" ]]; then
  if [[ ! "$vcpkg_commit" =~ ^[0-9a-fA-F]{7,64}$ ]]; then
    echo "Invalid vcpkg commit: $vcpkg_commit" >&2
    exit 1
  fi
  "${build_env[@]}" /usr/bin/git -c core.hooksPath=/dev/null -C "$build_stage/payload" checkout --detach "$vcpkg_commit"
fi

validate_build_toolcache_stage "$HELPER_SCRIPTS" "$build_stage/payload"
(
  cd "$build_stage/payload"
  "${build_env[@]}" /bin/bash ./bootstrap-vcpkg.sh
)
validate_build_toolcache_stage "$HELPER_SCRIPTS" "$build_stage/payload"
if [[ ! -f "$build_stage/payload/vcpkg" || -L "$build_stage/payload/vcpkg" ||
      -e "$build_stage/payload/.vcpkg-build-id" || -L "$build_stage/payload/.vcpkg-build-id" ]]; then
  echo "The vcpkg snapshot does not contain the expected files." >&2
  exit 1
fi
commit=$("${build_env[@]}" /usr/bin/git -c core.hooksPath=/dev/null -C "$build_stage/payload" rev-parse --verify HEAD)
binary_hash=$(sha256sum "$build_stage/payload/vcpkg")
binary_hash=${binary_hash%% *}
if [[ ! "$commit" =~ ^([0-9a-f]{40}|[0-9a-f]{64})$ || ! "$binary_hash" =~ ^[0-9a-f]{64}$ ]]; then
  echo "Unable to identify the vcpkg snapshot." >&2
  exit 1
fi
build_id=$(printf '%s\n%s\n' "$commit" "$binary_hash" | sha256sum)
build_id=${build_id%% *}
printf '%s\n' "$build_id" > "$build_stage/payload/.vcpkg-build-id"
validate_build_toolcache_stage "$HELPER_SCRIPTS" "$build_stage/payload"
replace_build_tree "$HELPER_SCRIPTS" "$build_stage/payload" "$VCPKG_INSTALLATION_ROOT"

if is_arm64; then
  export VCPKG_FORCE_SYSTEM_BINARIES=1
  set_etc_environment_variable "VCPKG_FORCE_SYSTEM_BINARIES" "${VCPKG_FORCE_SYSTEM_BINARIES}"
fi

set_etc_environment_variable "VCPKG_INSTALLATION_ROOT" /opt/runner-vcpkg-current

# Replace the old link itself, never its target. The wrapper runs user copies
# only as their owner and uses the protected snapshot for root version checks.
wrapper_tmp=$(mktemp /usr/local/bin/.vcpkg-wrapper.XXXXXXXX)
install -o root -g root -m 0755 -- "$HELPER_SCRIPTS/vcpkg-wrapper.py" "$wrapper_tmp"
mv -T -- "$wrapper_tmp" "$vcpkg_link"
wrapper_tmp=

export VCPKG_DISABLE_METRICS=1
export VCPKG_ROOT="$VCPKG_INSTALLATION_ROOT" VCPKG_INSTALLATION_ROOT
(
  cd /
  /usr/bin/env -i "PATH=$PATH" HOME=/root VCPKG_DISABLE_METRICS=1 \
    "VCPKG_ROOT=$VCPKG_INSTALLATION_ROOT" "VCPKG_INSTALLATION_ROOT=$VCPKG_INSTALLATION_ROOT" \
    "$VCPKG_INSTALLATION_ROOT/vcpkg" version
)
(
  cd /
  export PATH="$VCPKG_INSTALLATION_ROOT:$PATH"
  invoke_tests "Tools" "Vcpkg"
)
