#!/bin/bash -e
################################################################################
##  File:  install-swift.sh
##  Desc:  Install Swift
################################################################################

# Source the helpers for use with the script
source $HELPER_SCRIPTS/install.sh
source $HELPER_SCRIPTS/etc-environment.sh
source $HELPER_SCRIPTS/os.sh

live_host=false
if [[ $# -gt 1 || (${1:-} != "" && ${1:-} != --live-host) ]]; then
  echo "Usage: $0 [--live-host]" >&2
  exit 2
fi
if [[ ${1:-} == --live-host ]]; then
  live_host=true
  source "$HELPER_SCRIPTS/live-apt-sources.sh"
  source "$HELPER_SCRIPTS/build-toolcache.sh"
  prepare_live_apt_sources
fi

# Install
image_label="ubuntu$(lsb_release -rs)"
swift_version=$(curl -fsSL "https://api.github.com/repos/apple/swift/releases/latest" | jq -r '.tag_name | match("[0-9.]+").string')

if is_x64; then
  swift_release_name="swift-${swift_version}-RELEASE-${image_label}"
  archive_url="https://download.swift.org/swift-${swift_version}-release/${image_label//./}/swift-${swift_version}-RELEASE/${swift_release_name}.tar.gz"
elif is_arm64; then
  swift_release_name="swift-${swift_version}-RELEASE-${image_label}-aarch64"
  archive_url="https://download.swift.org/swift-${swift_version}-release/${image_label//./}-aarch64/swift-${swift_version}-RELEASE/${swift_release_name}.tar.gz"
else
  echo "Unsupported architecture"
  exit 1
fi

SWIFT_INSTALL_ROOT="/usr/share/swift"
swift_bin_root="$SWIFT_INSTALL_ROOT/usr/bin"
swift_lib_root="$SWIFT_INSTALL_ROOT/usr/lib"
if $live_host; then
  validate_download_path /usr/share directory
  validate_download_path /var/tmp directory
fi
if $live_host && [[ -e $SWIFT_INSTALL_ROOT || -L $SWIFT_INSTALL_ROOT ]]; then
  validate_build_toolcache_stage "$HELPER_SCRIPTS" "$SWIFT_INSTALL_ROOT"
  [[ -x $swift_bin_root/swift ]] || { echo "Incomplete Swift installation" >&2; exit 1; }
  installed_version=$("$swift_bin_root/swift" --version)
  [[ $installed_version == *"Swift version $swift_version"* ]] || {
    echo "Existing Swift does not match $swift_version; preserve it for manual maintenance" >&2
    exit 1
  }
  ensure_live_tool_link "$swift_bin_root/swift" /usr/local/bin/swift
  ensure_live_tool_link "$swift_bin_root/swiftc" /usr/local/bin/swiftc
  ensure_live_tool_link "$swift_lib_root/libsourcekitdInProc.so" /usr/local/lib/libsourcekitdInProc.so
  set_etc_environment_variable "SWIFT_PATH" "$swift_bin_root"
  invoke_tests "Common" "Swift"
  exit 0
fi

# Stage the download on the root disk: on Ubuntu 26.04 /tmp is a RAM-backed tmpfs
# that is too small for the toolchain archive and its extracted contents
validate_download_path /var/tmp directory
download_dir=$(mktemp -d -p /var/tmp swift-install.XXXXXXXX)
cleanup_swift_install() {
  if [[ $download_dir == /var/tmp/swift-install.* && -d $download_dir && ! -L $download_dir ]]; then
    rm -rf -- "$download_dir"
  fi
  if $live_host; then
    cleanup_live_apt_sources
  fi
}
trap cleanup_swift_install EXIT
install -d -m 0700 "$download_dir/gnupg"
export GNUPGHOME="$download_dir/gnupg"
archive_path=$(download_with_retry "$archive_url" "${download_dir}/${swift_release_name}.tar.gz")

# Verifying PGP signature using official Swift PGP key. Referring to https://www.swift.org/install/linux/#Installation-via-Tarball
# Download and import Swift PGP keys
gpg --keyserver hkps://keyserver.ubuntu.com:443 \
      --recv-keys \
      '7463 A81A 4B2E EA1B 551F  FBCF D441 C977 412B 37AD' \
      '1BE1 E29A 084C B305 F397  D62A 9F59 7F4D 21A5 6D5F' \
      'A3BA FD35 56A5 9079 C068  94BD 63BC 1CFE 91D3 06C6' \
      '5E4D F843 FB06 5D7F 7E24  FBA2 EF54 30F0 71E1 B235' \
      '8513 444E 2DA3 6B7C 1659  AF4D 7638 F1FB 2B2B 08C4' \
      'A62A E125 BBBF BB96 A6E0  42EC 925C C1CC ED3D 1561' \
      '8A74 9566 2C3C D4AE 18D9  5637 FAF6 989E 1BC1 6FEA' \
      'E813 C892 820A 6FA1 3755  B268 F167 DF1A CF9C E069' \
      '52BB 7E3D E28A 71BE 22EC  05FF EF80 A866 B47A 981F'

gpg --keyserver hkps://keyserver.ubuntu.com:443 --refresh-keys Swift

# Download and verify signature
signature_path=$(download_with_retry "${archive_url}.sig" "${archive_path}.sig")
gpg --verify "$signature_path" "$archive_path"

# Extract and install swift
tar xzf "$archive_path" -C "$download_dir"

mv "${download_dir}/${swift_release_name}" $SWIFT_INSTALL_ROOT
mkdir -p /usr/local/lib

if $live_host; then
  ensure_live_tool_link "$swift_bin_root/swift" /usr/local/bin/swift
  ensure_live_tool_link "$swift_bin_root/swiftc" /usr/local/bin/swiftc
  ensure_live_tool_link "$swift_lib_root/libsourcekitdInProc.so" /usr/local/lib/libsourcekitdInProc.so
else
  ln -s "$swift_bin_root/swift" /usr/local/bin/swift
  ln -s "$swift_bin_root/swiftc" /usr/local/bin/swiftc
  ln -s "$swift_lib_root/libsourcekitdInProc.so" /usr/local/lib/libsourcekitdInProc.so
fi

set_etc_environment_variable "SWIFT_PATH" "${swift_bin_root}"

invoke_tests "Common" "Swift"
