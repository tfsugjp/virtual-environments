#!/bin/bash -e
################################################################################
##  File:  install-google-cloud-cli.sh
##  Desc:  Install the Google Cloud CLI in the protected provisioning prefix
################################################################################

source "$HELPER_SCRIPTS/install.sh"
source "$HELPER_SCRIPTS/os.sh"
source "$HELPER_SCRIPTS/build-toolcache.sh"
prepare_build_toolcache "$HELPER_SCRIPTS"

if is_x64; then
    cloud_arch=x86_64
elif is_arm64; then
    cloud_arch=arm
else
    echo "Unsupported architecture" >&2
    exit 1
fi

# The APT package can resolve to an old shared SDK tree. Use the vendor archive
# so privileged commands execute only from the protected provisioning prefix.
cloud_root="$PROVISIONING_PREFIX/google-cloud-sdk"
validate_build_toolcache_stage "$HELPER_SCRIPTS" "$cloud_root"
installer_stage=$(create_build_toolcache_stage)
trap 'rm -rf -- "$installer_stage"' EXIT
if [[ ! -d "$cloud_root" ]]; then
    archive=$(download_with_retry "https://dl.google.com/dl/cloudsdk/channels/rapid/downloads/google-cloud-cli-linux-${cloud_arch}.tar.gz" "$installer_stage/cloud.tar.gz")
    tar --no-same-owner --no-same-permissions -xzf "$archive" -C "$installer_stage"
    validate_build_toolcache_stage "$HELPER_SCRIPTS" "$installer_stage/google-cloud-sdk"
    mv -T -- "$installer_stage/google-cloud-sdk" "$cloud_root"
    HOME=/root CLOUDSDK_CONFIG="$installer_stage/config" "$cloud_root/install.sh" \
        --quiet --usage-reporting false --path-update false --bash-completion false --command-completion false
fi

HOME=/root CLOUDSDK_CONFIG="$installer_stage/config" "$cloud_root/bin/gcloud" components install --quiet anthoscli
validate_build_toolcache_stage "$HELPER_SCRIPTS" "$cloud_root"
for name in anthoscli bq docker-credential-gcloud gcloud gcloud-crc32c git-credential-gcloud.sh gsutil; do
    target=$(realpath -e -- "$cloud_root/bin/$name")
    link_provisioning_tool "$target" "$name"
done

PATH="$PROVISIONING_BIN:$PATH" invoke_tests "CLI.Tools" "Google Cloud CLI"
