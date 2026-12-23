#!/bin/bash -e
################################################################################
##  File:  install-java-tools.sh
##  Desc:  Install Temurin JDKs, Ant, Gradle and Maven in the protected prefix
################################################################################

source "$HELPER_SCRIPTS/install.sh"
source "$HELPER_SCRIPTS/etc-environment.sh"
source "$HELPER_SCRIPTS/os.sh"
source "$HELPER_SCRIPTS/build-toolcache.sh"
prepare_build_toolcache "$HELPER_SCRIPTS"
if [[ $# -gt 1 || (${1:-} != "" && ${1:-} != --live-host) ]]; then
    echo "Usage: $0 [--live-host]" >&2
    exit 2
fi

if is_x64; then
    java_arch=x64
    cache_arch=x64
elif is_arm64; then
    java_arch=aarch64
    cache_arch=arm64
else
    echo "Unsupported architecture" >&2
    exit 1
fi

installer_stage=$(create_build_toolcache_stage)
trap 'rm -rf -- "$installer_stage"' EXIT
default_version=$(get_toolset_value '.java.default')
[[ $default_version =~ ^[0-9]+$ ]] || { echo "Invalid default Java version" >&2; exit 1; }
versions=$(get_toolset_value '.java.versions[]')
[[ -n $versions ]] || { echo "No Java versions configured" >&2; exit 1; }
default_root=
for major in $versions; do
    [[ $major =~ ^[0-9]+$ ]] || { echo "Invalid Java version: $major" >&2; exit 1; }
    metadata=$(download_with_retry "https://api.adoptium.net/v3/assets/latest/$major/hotspot?architecture=$java_arch&image_type=jdk&os=linux&vendor=eclipse" "$installer_stage/metadata.json")
    version=$(jq -er 'if length == 1 then .[0].version.semver else error("Invalid JDK metadata") end' "$metadata")
    url=$(jq -er '.[0].binary.package.link' "$metadata")
    checksum=$(jq -er '.[0].binary.package.checksum' "$metadata")
    [[ $version =~ ^[0-9][0-9A-Za-z.+-]*$ && $url == "https://github.com/adoptium/temurin${major}-binaries/releases/download/"* &&
       $checksum =~ ^[a-fA-F0-9]{64}$ ]] || { echo "Invalid JDK metadata" >&2; exit 1; }
    cache_version=${version//+/-}
    jdk_name="jdk-$major-$cache_version"
    jdk_root="$PROVISIONING_PREFIX/$jdk_name"
    validate_build_toolcache_stage "$HELPER_SCRIPTS" "$jdk_root"
    if [[ ! -d $jdk_root ]]; then
        archive=$(download_with_retry "$url" "$installer_stage/jdk.tar.gz")
        use_checksum_comparison "$archive" "${checksum,,}"
        mkdir "$installer_stage/payload"
        tar --no-same-owner --no-same-permissions -xzf "$archive" --strip-components=1 -C "$installer_stage/payload"
        [[ -x $installer_stage/payload/bin/java ]] || { echo "Incomplete JDK archive" >&2; exit 1; }
        publish_provisioning_tree "$HELPER_SCRIPTS" "$installer_stage/payload" "$jdk_name"
    fi
    cache_dir="$AGENT_TOOLSDIRECTORY/Java_Temurin-Hotspot_jdk/$cache_version"
    mkdir -p -- "$cache_dir"
    cache_link="$cache_dir/$cache_arch"
    if [[ -L $cache_link ]]; then
        [[ $(readlink -- "$cache_link") == "$jdk_root" ]] || { echo "Conflicting Java toolcache link" >&2; exit 1; }
    elif [[ -e $cache_link ]]; then
        echo "Conflicting Java toolcache entry: $cache_link" >&2
        exit 1
    else
        ln -sT -- "$jdk_root" "$cache_link"
    fi
    touch "$cache_dir/$cache_arch.complete"
    set_etc_environment_variable "JAVA_HOME_${major}_X64" "$jdk_root"
    export "JAVA_HOME_${major}_X64=$jdk_root"
    [[ $major != "$default_version" ]] || default_root=$jdk_root
done
[[ -n $default_root ]] || { echo "Default JDK is not configured" >&2; exit 1; }
for executable in "$default_root"/bin/*; do
    [[ -f $executable && -x $executable ]] || continue
    link_provisioning_tool "$(realpath -e -- "$executable")" "${executable##*/}"
done
set_etc_environment_variable JAVA_HOME "$default_root"
export JAVA_HOME="$default_root" PATH="$PROVISIONING_BIN:$PATH"

install_java_archive() {
    local name=$1 url=$2 hash_type=$3 archive checksum
    archive=$(download_with_retry "$url" "$installer_stage/$name.archive")
    checksum=$(curl -fsSL "$url.$hash_type" | grep -oE "[a-fA-F0-9]{${4}}" | head -n1)
    [[ ${#checksum} == "$4" ]] || { echo "Invalid $name checksum" >&2; return 1; }
    use_checksum_comparison "$archive" "${checksum,,}" "${5}"
    mkdir "$installer_stage/payload"
    if [[ $url == *.zip ]]; then
        mkdir "$installer_stage/unpacked"
        unzip -qq "$archive" -d "$installer_stage/unpacked"
        local -a entries=("$installer_stage/unpacked"/*)
        [[ ${#entries[@]} == 1 && -d ${entries[0]} ]] || { echo "Invalid $name archive" >&2; return 1; }
        mv -T -- "${entries[0]}" "$installer_stage/payload"
        rmdir "$installer_stage/unpacked"
    else
        tar --no-same-owner --no-same-permissions -xzf "$archive" --strip-components=1 -C "$installer_stage/payload"
    fi
    publish_provisioning_tree "$HELPER_SCRIPTS" "$installer_stage/payload" "$name"
}

maven_version=$(get_toolset_value '.java.maven')
if [[ $maven_version =~ ^[0-9]+$ ]]; then
    maven_version=$(curl -fsSL https://repo.maven.apache.org/maven2/org/apache/maven/apache-maven/maven-metadata.xml |
        grep -oE "<version>${maven_version}\.[0-9]+\.[0-9]+</version>" | sed -E 's#</?version>##g' | sort -V | tail -n1)
fi
[[ $maven_version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "Invalid Maven version" >&2; exit 1; }
maven_url="https://archive.apache.org/dist/maven/maven-${maven_version%%.*}/$maven_version/binaries/apache-maven-${maven_version}-bin.zip"
install_java_archive maven "$maven_url" sha512 128 512
link_provisioning_tool "$PROVISIONING_PREFIX/maven/bin/mvn" mvn

gradle_version=$(curl -fsSL https://services.gradle.org/versions/current | jq -er '.version')
[[ $gradle_version =~ ^[0-9]+\.[0-9]+(\.[0-9]+)?$ ]] || { echo "Invalid Gradle version" >&2; exit 1; }
gradle_url="https://services.gradle.org/distributions/gradle-${gradle_version}-bin.zip"
install_java_archive gradle "$gradle_url" sha256 64 256
link_provisioning_tool "$PROVISIONING_PREFIX/gradle/bin/gradle" gradle

ant_version=$(curl -fsSL https://downloads.apache.org/ant/binaries/ |
    grep -oE 'apache-ant-[0-9]+\.[0-9]+\.[0-9]+-bin\.tar\.gz' | sort -Vu | tail -n1)
[[ $ant_version =~ ^apache-ant-[0-9]+\.[0-9]+\.[0-9]+-bin\.tar\.gz$ ]] || { echo "Invalid Ant release" >&2; exit 1; }
install_java_archive ant "https://downloads.apache.org/ant/binaries/$ant_version" sha512 128 512
link_provisioning_tool "$PROVISIONING_PREFIX/ant/bin/ant" ant
set_etc_environment_variable ANT_HOME "$PROVISIONING_PREFIX/ant"
set_etc_environment_variable GRADLE_HOME "$PROVISIONING_PREFIX/gradle"
export ANT_HOME="$PROVISIONING_PREFIX/ant" GRADLE_HOME="$PROVISIONING_PREFIX/gradle"
invoke_tests Java
