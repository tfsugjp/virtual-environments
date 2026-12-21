#!/bin/bash -e
################################################################################
##  File:  install-kubernetes-tools.sh
##  Desc:  Install Kubernetes tools in the protected provisioning prefix
################################################################################

source "$HELPER_SCRIPTS/install.sh"
source "$HELPER_SCRIPTS/os.sh"
source "$HELPER_SCRIPTS/build-toolcache.sh"
prepare_build_toolcache "$HELPER_SCRIPTS"
if [[ $# -gt 1 || (${1:-} != "" && ${1:-} != --live-host) ]]; then
    echo "Usage: $0 [--live-host]" >&2
    exit 2
fi

if is_x64; then
    tools_arch=amd64
elif is_arm64; then
    tools_arch=arm64
else
    echo "Unsupported architecture" >&2
    exit 1
fi

installer_stage=$(create_build_toolcache_stage)
trap 'rm -rf -- "$installer_stage"' EXIT

kind_url=$(resolve_github_release_asset_url "kubernetes-sigs/kind" "endswith(\"kind-linux-${tools_arch}\")" latest)
kind=$(download_with_retry "$kind_url" "$installer_stage/kind")
kind_hash=$(get_checksum_from_url "${kind_url}.sha256sum" "kind-linux-${tools_arch}" SHA256)
use_checksum_comparison "$kind" "$kind_hash"
publish_provisioning_binary "$kind" kind

kubectl_version=$(curl -fsSL --retry 5 --retry-delay 10 https://dl.k8s.io/release/stable.txt)
[[ $kubectl_version =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "Invalid kubectl version" >&2; exit 1; }
kubectl_url="https://dl.k8s.io/release/$kubectl_version/bin/linux/$tools_arch/kubectl"
kubectl=$(download_with_retry "$kubectl_url" "$installer_stage/kubectl")
kubectl_hash=$(curl -fsSL "${kubectl_url}.sha256")
[[ $kubectl_hash =~ ^[a-fA-F0-9]{64}$ ]] || { echo "Invalid kubectl checksum" >&2; exit 1; }
use_checksum_comparison "$kubectl" "$kubectl_hash"
publish_provisioning_binary "$kubectl" kubectl

if is_ubuntu26; then helm_major=4; else helm_major=3; fi
helm_version=$(get_github_api_json 'repos/helm/helm/releases?per_page=100' | jq -er --arg major "$helm_major" \
    '[.[] | select(.prerelease | not) | .tag_name | select(test("^v" + $major + "\\.[0-9]+\\.[0-9]+$"))] | sort_by(ltrimstr("v") | split(".") | map(tonumber)) | last // error("No Helm release")')
[[ $helm_version =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "Invalid Helm version" >&2; exit 1; }
helm_url="https://get.helm.sh/helm-${helm_version}-linux-${tools_arch}.tar.gz"
helm_archive=$(download_with_retry "$helm_url" "$installer_stage/helm.tar.gz")
helm_hash=$(get_checksum_from_url "${helm_url}.sha256sum" "linux-${tools_arch}.tar.gz" SHA256)
use_checksum_comparison "$helm_archive" "$helm_hash"
tar --no-same-owner --no-same-permissions -xzf "$helm_archive" -C "$installer_stage"
publish_provisioning_binary "$installer_stage/linux-${tools_arch}/helm" helm

minikube_url="https://storage.googleapis.com/minikube/releases/latest/minikube-linux-${tools_arch}"
minikube=$(download_with_retry "$minikube_url" "$installer_stage/minikube")
minikube_hash=$(get_checksum_from_github_release kubernetes/minikube "linux-${tools_arch}" latest SHA256)
use_checksum_comparison "$minikube" "$minikube_hash"
publish_provisioning_binary "$minikube" minikube

kustomize_latest=$(curl -fsSL --retry 5 --retry-delay 10 -o /dev/null -w '%{url_effective}' https://github.com/kubernetes-sigs/kustomize/releases/latest)
kustomize_tag=${kustomize_latest#*/releases/tag/}
kustomize_version=${kustomize_tag##*/}
kustomize_version=${kustomize_version##*%2F}
[[ $kustomize_version =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "Invalid kustomize version" >&2; exit 1; }
kustomize_name="kustomize_${kustomize_version}_linux_${tools_arch}.tar.gz"
kustomize_url="https://github.com/kubernetes-sigs/kustomize/releases/download/${kustomize_tag}/${kustomize_name}"
kustomize_archive=$(download_with_retry "$kustomize_url" "$installer_stage/kustomize.tar.gz")
kustomize_hash=$(get_checksum_from_url "https://github.com/kubernetes-sigs/kustomize/releases/download/${kustomize_tag}/checksums.txt" "$kustomize_name" SHA256)
use_checksum_comparison "$kustomize_archive" "$kustomize_hash"
tar --no-same-owner --no-same-permissions -xzf "$kustomize_archive" -C "$installer_stage"
publish_provisioning_binary "$installer_stage/kustomize" kustomize

PATH="$PROVISIONING_BIN:$PATH" invoke_tests "Tools" "Kubernetes tools"
