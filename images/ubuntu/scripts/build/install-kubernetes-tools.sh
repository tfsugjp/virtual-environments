#!/bin/bash -e
################################################################################
##  File:  install-kubernetes-tools.sh
##  Desc:  Installs kubectl, helm, kustomize
##  Supply chain security: KIND, minikube, kustomize - checksum validation
################################################################################

# Source the helpers for use with the script
source $HELPER_SCRIPTS/install.sh
source $HELPER_SCRIPTS/os.sh

live_host=false
if [[ $# -gt 1 || (${1:-} != "" && ${1:-} != --live-host) ]]; then
    echo "Usage: $0 [--live-host]" >&2
    exit 2
fi
if [[ ${1:-} == --live-host ]]; then
    live_host=true
    source "$HELPER_SCRIPTS/live-apt-sources.sh"
    prepare_live_apt_sources
fi

if is_x64; then
  tools_arch="amd64"
elif is_arm64; then
  tools_arch="arm64"
else
  echo "Unsupported architecture"
  exit 1
fi

# Download KIND
kind_url=$(resolve_github_release_asset_url "kubernetes-sigs/kind" "endswith(\"kind-linux-${tools_arch}\")" "latest")
kind_binary_path=$(download_with_retry "${kind_url}")

# Supply chain security - KIND
kind_external_hash=$(get_checksum_from_url "${kind_url}.sha256sum" "kind-linux-${tools_arch}" "SHA256")
use_checksum_comparison "${kind_binary_path}" "${kind_external_hash}"

# Install KIND
if $live_host; then
    install_live_tool_binary "$kind_binary_path" /usr/local/bin/kind
else
    install "${kind_binary_path}" /usr/local/bin/kind
fi

## Install kubectl

# Ensure keyrings directory exists only if it doesn't already
if ! $live_host; then
    [ -d /etc/apt/keyrings ] || sudo mkdir -p -m 755 /etc/apt/keyrings
fi

kubectl_minor_version=$(curl -fsSL --retry 5 --retry-delay 10 "https://dl.k8s.io/release/stable.txt" | cut -d'.' -f1,2 )
[[ $kubectl_minor_version =~ ^v[0-9]+\.[0-9]+$ ]] || {
    echo "Invalid Kubernetes release version: $kubectl_minor_version" >&2
    exit 1
}

# Download and validate GPG key
key_url="https://pkgs.k8s.io/core:/stable:/$kubectl_minor_version/deb/Release.key"
if $live_host; then
    if [[ $(dpkg-query -W -f='${Status}' kubectl 2>/dev/null || true) == "install ok installed" ]]; then
        installed_kubectl_version=$(kubectl version --client -o json | jq -r '.clientVersion.gitVersion')
        [[ $installed_kubectl_version == "$kubectl_minor_version".* ]] || {
            echo "Existing kubectl does not match $kubectl_minor_version; manual maintenance required" >&2
            exit 1
        }
    else
        add_live_apt_source kubernetes "https://pkgs.k8s.io/core:/stable:/$kubectl_minor_version/deb/" / "$key_url" ""
        apt-get update
        install_live_apt_packages -- kubectl
    fi
else
    if curl -fsSL --retry 5 --retry-delay 10 -A "Mozilla/5.0" "$key_url" | sudo gpg --dearmor -o /etc/apt/keyrings/kubernetes-apt-keyring.gpg; then
        echo "Key downloaded and stored successfully."
    else
        echo "Failed to download valid GPG key from: $key_url"
        exit 1
    fi
    echo 'deb [signed-by=/etc/apt/keyrings/kubernetes-apt-keyring.gpg] https://pkgs.k8s.io/core:/stable:/'$kubectl_minor_version'/deb/ /' | sudo tee /etc/apt/sources.list.d/kubernetes.list
    apt-get update
    apt-get install kubectl
    rm -f /etc/apt/sources.list.d/kubernetes.list
fi

# Install Helm
if is_ubuntu26; then
    helm_installer_script="get-helm-4"
else
    helm_installer_script="get-helm-3"
fi
if $live_host; then
    helm_major=${helm_installer_script##*-}
    if command -v helm >/dev/null; then
        [[ $(helm version --short) == "v$helm_major."* ]] || {
            echo "Existing Helm does not match major version $helm_major" >&2
            exit 1
        }
    else
        install -d -m 0755 "$live_apt_dir/helm-bin"
        curl -fsSL "https://raw.githubusercontent.com/helm/helm/master/scripts/${helm_installer_script}" |
            HELM_INSTALL_DIR="$live_apt_dir/helm-bin" bash
        install_live_tool_binary "$live_apt_dir/helm-bin/helm" /usr/local/bin/helm
    fi
else
    curl -fsSL "https://raw.githubusercontent.com/helm/helm/master/scripts/${helm_installer_script}" | bash
fi

# Download and install minikube
minikube_version="latest"
minikube_binary_path=$(download_with_retry "https://storage.googleapis.com/minikube/releases/${minikube_version}/minikube-linux-${tools_arch}")

# Supply chain security - Minikube
minikube_hash=$(get_checksum_from_github_release "kubernetes/minikube" "linux-${tools_arch}" "${minikube_version}" "SHA256")
use_checksum_comparison "${minikube_binary_path}" "${minikube_hash}"

if $live_host; then
    install_live_tool_binary "$minikube_binary_path" /usr/local/bin/minikube
else
    install "${minikube_binary_path}" /usr/local/bin/minikube
fi

# Install kustomize
exact_latest_url=$(curl -fsSL --retry 5 --retry-delay 10 -o /dev/null -w "%{url_effective}" "https://github.com/kubernetes-sigs/kustomize/releases/latest")
kustomize_release_tag=${exact_latest_url#*"/releases/tag/"}
kustomize_version=${kustomize_release_tag##*/}
kustomize_archive_name="kustomize_${kustomize_version}_linux_${tools_arch}.tar.gz"
kustomize_archive_path=$(download_with_retry "https://github.com/kubernetes-sigs/kustomize/releases/download/${kustomize_release_tag}/${kustomize_archive_name}")

# Supply chain security - Kustomize
kustomize_hash=$(get_checksum_from_url "https://github.com/kubernetes-sigs/kustomize/releases/download/${kustomize_release_tag}/checksums.txt" "$kustomize_archive_name" "SHA256")
use_checksum_comparison "$kustomize_archive_path" "$kustomize_hash"

tmp_dir=$(mktemp -d)
tar -xzf "$kustomize_archive_path" -C "$tmp_dir"
if $live_host; then
    install_live_tool_binary "$tmp_dir/kustomize" /usr/local/bin/kustomize
else
    mv "$tmp_dir/kustomize" /usr/local/bin
fi
rm -rf "$tmp_dir" "$kustomize_archive_path"

invoke_tests "Tools" "Kubernetes tools"
