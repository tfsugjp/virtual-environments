#!/bin/bash -e
################################################################################
##  File:  install-rust.sh
##  Desc:  Install Rust
################################################################################

# Source the helpers for use with the script
set -e
live_host=false
case "$#:${1-}" in
    0:) ;;
    1:--live-host) live_host=true ;;
    *) echo "Usage: $0 [--live-host]" >&2; exit 2 ;;
esac

export PATH=/usr/sbin:/usr/bin:/sbin:/bin
source "$HELPER_SCRIPTS/build-toolcache.sh"
prepare_build_toolcache "$HELPER_SCRIPTS"
source "$HELPER_SCRIPTS/etc-environment.sh"
source "$HELPER_SCRIPTS/os.sh"
source "$HELPER_SCRIPTS/install.sh"

# Build the toolchain privately. No shell environment from /etc/skel is loaded.
stage=$(create_build_toolcache_stage)
trap 'rm -rf -- "$stage"' EXIT
export RUSTUP_HOME="$stage/rustup" CARGO_HOME="$stage/cargo"
installer=$(download_with_retry https://sh.rustup.rs "$stage/rustup-init.sh")
env -i HOME=/root PATH="$PATH" RUSTUP_HOME="$RUSTUP_HOME" CARGO_HOME="$CARGO_HOME" \
    /bin/sh "$installer" -y --no-modify-path --default-toolchain=stable --profile=minimal

# Rustup may create hard links for its proxies. Use internal symlinks so
# each published tool has one protected executable as its target.
for proxy in "$CARGO_HOME/bin/"*; do
    [[ ${proxy##*/} != rustup && -f "$proxy" && ! -L "$proxy" ]] || continue
    ln -s -- rustup "$proxy.new"
    mv -T -- "$proxy.new" "$proxy"
done
validate_build_toolcache_stage "$HELPER_SCRIPTS" "$stage/rustup"
validate_build_toolcache_stage "$HELPER_SCRIPTS" "$stage/cargo"
publish_provisioning_tree "$HELPER_SCRIPTS" "$stage/rustup" rustup
publish_provisioning_tree "$HELPER_SCRIPTS" "$stage/cargo" cargo
export RUSTUP_HOME="$PROVISIONING_PREFIX/rustup" CARGO_HOME="$PROVISIONING_PREFIX/cargo"

rust_env=(/usr/bin/env -i HOME=/root "PATH=$CARGO_HOME/bin:/usr/sbin:/usr/bin:/sbin:/bin"
    "RUSTUP_HOME=$RUSTUP_HOME" "CARGO_HOME=$CARGO_HOME")
"${rust_env[@]}" "$CARGO_HOME/bin/rustup" component add rustfmt clippy
if is_ubuntu22; then
    "${rust_env[@]}" "$CARGO_HOME/bin/cargo" install --locked bindgen-cli cbindgen cargo-audit cargo-outdated
fi
validate_build_toolcache_stage "$HELPER_SCRIPTS" "$CARGO_HOME"
validate_build_toolcache_stage "$HELPER_SCRIPTS" "$RUSTUP_HOME"
for tool in rustup cargo rustc rustdoc rustfmt cargo-fmt cargo-clippy clippy-driver bindgen cbindgen cargo-audit cargo-outdated; do
    if [[ -x "$CARGO_HOME/bin/$tool" ]]; then
        link_provisioning_tool "$(realpath -e -- "$CARGO_HOME/bin/$tool")" "$tool"
    fi
done
rm -rf -- "$CARGO_HOME/registry"
set_etc_environment_variable RUSTUP_HOME "$RUSTUP_HOME"
if [[ "$live_host" != true ]]; then
    prepend_etc_environment_path '$HOME/.cargo/bin'
fi
PATH="$PROVISIONING_BIN:$PATH" invoke_tests "Tools" "Rust"
