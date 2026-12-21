#!/bin/bash -e
################################################################################
##  File:  configure-dpkg.sh
##  Desc:  Configure dpkg
################################################################################

live_host=false
case "$#:${1-}" in
  0:) ;;
  1:--live-host) live_host=true ;;
  *) echo "Usage: $0 [--live-host]" >&2; exit 2 ;;
esac

source "$HELPER_SCRIPTS/os.sh"
if [[ $live_host == true ]]; then
  export PATH=/usr/sbin:/usr/bin:/sbin:/bin
  source "$HELPER_SCRIPTS/install.sh"
  # Leave host-wide APT and dpkg options unchanged.
  if is_ubuntu24 && [[ $(dpkg-query -W -f='${Status}' libicu70 2>/dev/null || true) != 'install ok installed' ]]; then
    is_x64 || { echo "No pinned libicu70 package for this architecture" >&2; exit 1; }
    validate_download_path /opt directory
    installer_stage=$(mktemp -d /opt/.libicu70.XXXXXXXX)
    trap 'rm -rf -- "$installer_stage"' EXIT
    package=$(download_with_retry https://archive.ubuntu.com/ubuntu/pool/main/i/icu/libicu70_70.1-2_amd64.deb \
      "$installer_stage/libicu70_70.1-2_amd64.deb")
    # SHA256 published by Ubuntu for the Jammy amd64 package.
    expected=58a154f6307289813da2276f900498ef536ae7c0522d2cf31a3c3c5cf62dfd9a
    use_checksum_comparison "$package" "$expected" 256
    # Allow APT's unprivileged verifier to read the verified package.
    chmod 0755 "$installer_stage"
    install_live_apt_packages -- "$package"
  fi
  exit 0
fi

# Source the helpers for use with the image build.
source "$HELPER_SCRIPTS/etc-environment.sh"
# This is the anti-frontend. It never interacts with you  at  all,
# and  makes  the  default  answers  be used for all questions. It
# might mail error messages to root, but that's it;  otherwise  it
# is  completely  silent  and  unobtrusive, a perfect frontend for
# automatic installs. If you are using this front-end, and require
# non-default  answers  to questions, you will need to pre-seed the
# debconf database
set_etc_environment_variable "DEBIAN_FRONTEND" "noninteractive"

# dpkg can be instructed not to ask for confirmation
# when replacing a configuration file (with the --force-confdef --force-confold options)
# --force-unsafe-io drops the fsync calls dpkg makes while unpacking packages. Runner VMs are
# ephemeral, so trading crash consistency for faster package installation is acceptable here
cat <<EOF >> /etc/apt/apt.conf.d/10dpkg-options
Dpkg::Options {
  "--force-confdef";
  "--force-confold";
  "--force-unsafe-io";
}
EOF

# hide information about packages that are no longer required
cat <<EOF >> /etc/apt/apt.conf.d/10apt-autoremove
APT::Get::AutomaticRemove "0";
APT::Get::HideAutoRemove "1";
EOF

# Install libicu70 package for Ubuntu 24
if  is_ubuntu24 ; then
  wget https://archive.ubuntu.com/ubuntu/pool/main/i/icu/libicu70_70.1-2_amd64.deb

  EXPECTED_LIBICU_SHA512="a6315482d93606e375c272718d2458870b95e4ed4b672ea8640cf7bc2d2c2f41aea13b798b1e417e1ffc472a90c6aad150d3d293aa9bddec48e39106e4042807"
  ACTUAL_LIBICU_SHA512="$(sha512sum "./libicu70_70.1-2_amd64.deb" | awk '{print $1}')"
  [ "$EXPECTED_LIBICU_SHA512" = "$ACTUAL_LIBICU_SHA512" ] || { echo "libicu checksum mismatch in configure-dpkg.sh"; exit 1;}
  sudo apt-get install -y ./libicu70_70.1-2_amd64.deb
fi
