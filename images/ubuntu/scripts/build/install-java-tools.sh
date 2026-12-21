#!/bin/bash -e
################################################################################
##  File:  install-java-tools.sh
##  Desc:  Install Java and related tooling (Ant, Gradle, Maven)
################################################################################

# Source the helpers for use with the script
source "$HELPER_SCRIPTS/build-toolcache.sh"
prepare_build_toolcache "$HELPER_SCRIPTS"
source "$HELPER_SCRIPTS/install.sh"
source "$HELPER_SCRIPTS/etc-environment.sh"
source "$HELPER_SCRIPTS/os.sh"
source "$HELPER_SCRIPTS/check-opt-permissions.sh"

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
validate_opt_directory /usr
validate_opt_directory /usr/lib
validate_opt_directory /usr/share
validate_opt_directory /usr/bin
if [[ ! -e /usr/lib/jvm && ! -L /usr/lib/jvm ]]; then
    install -d -o root -g root -m 0755 /usr/lib/jvm
fi
validate_opt_directory /usr/lib/jvm

if is_x64; then
  java_arch="amd64"
elif is_arm64; then
  java_arch="arm64"
else
  echo "Unsupported architecture"
  exit 1
fi

install_java_archive() (
    local name=$1 executable=$2 primary=$3 fallback=${4:-} destination="/usr/share/$1" stage archive
    if [[ -L "$destination" || -e "$destination" ]]; then
        validate_build_toolcache_stage "$HELPER_SCRIPTS" "$destination"
        [[ -x "$destination/$executable" ]] || {
            echo "Incomplete existing installation: $destination" >&2
            return 1
        }
        return 0
    fi
    stage=$(mktemp -d /usr/share/.java-tools.XXXXXXXX)
    trap 'rm -rf -- "$stage"' EXIT
    if [[ -n "$fallback" ]]; then
        archive=$(download_with_retry "$primary" "$stage/archive") ||
            archive=$(download_with_retry "$fallback" "$stage/archive") || return 1
    else
        archive=$(download_with_retry "$primary" "$stage/archive") || return 1
    fi
    mkdir "$stage/unpacked"
    unzip -qq "$archive" -d "$stage/unpacked"
    validate_build_toolcache_stage "$HELPER_SCRIPTS" "$stage/unpacked/$name"
    [[ -x "$stage/unpacked/$name/$executable" ]] || {
        echo "Incomplete archive: $name" >&2
        return 1
    }
    mv -T -n -- "$stage/unpacked/$name" "$destination"
    [[ ! -e "$stage/unpacked/$name" ]] || {
        echo "Destination already exists: $destination" >&2
        return 1
    }
)

set_java_tool_link() {
    local target=$1 link=$2 previous owner previous_root
    if [[ -L "$link" ]]; then
        owner=$(stat -c '%u' -- "$link")
        previous=$(readlink -- "$link")
        if [[ "$owner" != 0 || ! "$previous" =~ ^/usr/share/(apache-maven-[0-9][0-9A-Za-z.-]*|gradle-[0-9][0-9A-Za-z.-]*)/bin/(mvn|gradle)$ ]]; then
            echo "Unexpected existing tool link: $link" >&2
            return 1
        fi
        previous_root=${previous%/bin/*}
        validate_build_toolcache_stage "$HELPER_SCRIPTS" "$previous_root"
        [[ -d "$previous_root" && ! -L "$previous_root" ]] || {
            echo "Missing previous tool installation: $previous_root" >&2
            return 1
        }
        ln -sfnT -- "$target" "$link"
    elif [[ -e "$link" ]]; then
        echo "Refusing to replace a non-symlink: $link" >&2
        return 1
    else
        ln -s -- "$target" "$link"
    fi
}

create_java_environment_variable() {
    local java_version=$1
    local default=$2

    local install_path_pattern="/usr/lib/jvm/temurin-${java_version}-jdk-${java_arch}"

    if [[ ${default} == "True" ]]; then
        echo "Setting up JAVA_HOME variable to ${install_path_pattern}"
        set_etc_environment_variable "JAVA_HOME" "${install_path_pattern}"
        export JAVA_HOME="$install_path_pattern"
        echo "Setting up default symlink"
        update-java-alternatives -s ${install_path_pattern}
    fi

    echo "Setting up JAVA_HOME_${java_version}_X64 variable to ${install_path_pattern}"
    set_etc_environment_variable "JAVA_HOME_${java_version}_X64" "${install_path_pattern}"
    export "JAVA_HOME_${java_version}_X64=$install_path_pattern"
}

install_open_jdk() {
    local java_version=$1

    if [[ ! "$java_version" =~ ^[0-9]+$ ]]; then
        echo "Invalid Java version: $java_version" >&2
        return 1
    fi
    java_version_path="/usr/lib/jvm/temurin-${java_version}-jdk-${java_arch}"
    # Never repair or install over an untrusted existing JDK.
    if [[ -e "$java_version_path" || -L "$java_version_path" ]]; then
        validate_build_toolcache_stage "$HELPER_SCRIPTS" "$java_version_path"
    elif [[ -e /usr/lib/jvm || -L /usr/lib/jvm ]]; then
        validate_build_toolcache_stage "$HELPER_SCRIPTS" "$java_version_path"
    fi

    # Install Java from PPA repositories.
    if $live_host; then
        if [[ $(dpkg-query -W -f='${Status}' "temurin-${java_version}-jdk" 2>/dev/null || true) != "install ok installed" ]]; then
            install_live_apt_packages -- "temurin-${java_version}-jdk"
        fi
    else
        apt-get -y install temurin-${java_version}-jdk=\*
    fi
    validate_build_toolcache_stage "$HELPER_SCRIPTS" "$java_version_path"

    java_toolcache_path="${AGENT_TOOLSDIRECTORY}/Java_Temurin-Hotspot_jdk"

    full_java_version=$(cat "${java_version_path}/release" | grep "^SEMANTIC" | cut -d "=" -f 2 | tr -d "\"" | tr "+" "-")

    # If there is no semver in java release, then extract java version from -fullversion
    [[ -z ${full_java_version} ]] && full_java_version=$(${java_version_path}/bin/java -fullversion 2>&1 | tr -d "\"" | tr "+" "-" | awk '{print $4}')

    # Convert non valid semver like 11.0.14.1-9 -> 11.0.14-9
    # https://github.com/adoptium/temurin-build/issues/2248
    [[ ${full_java_version} =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+ ]] && full_java_version=$(echo $full_java_version | sed -E 's/\.[0-9]+-/-/')

    # When version string is too short, add extra ".0" to make it valid semver
    [[ ${full_java_version} =~ ^[0-9]+- ]] && full_java_version=$(echo $full_java_version | sed -E 's/-/.0-/')
    [[ ${full_java_version} =~ ^[0-9]+\.[0-9]+- ]] && full_java_version=$(echo $full_java_version | sed -E 's/-/.0-/')

    if [[ ! "$full_java_version" =~ ^[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?$ ]]; then
        echo "Invalid Java toolcache version: $full_java_version" >&2
        return 1
    fi
    java_toolcache_version_path="${java_toolcache_path}/${full_java_version}"
    echo "Java ${java_version} Toolcache Version Path: ${java_toolcache_version_path}"
    mkdir -p "${java_toolcache_version_path}"

    # Create a complete file
    # Create symlink for Java
    if [[ -L "$java_toolcache_version_path/x64" ]]; then
        if [[ $(readlink -- "$java_toolcache_version_path/x64") != "$java_version_path" ]]; then
            echo "Unexpected Java toolcache link: $java_toolcache_version_path/x64" >&2
            return 1
        fi
    else
        ln -s -- "$java_version_path" "$java_toolcache_version_path/x64"
    fi
    touch "${java_toolcache_version_path}/x64.complete"
}

# Add Adoptium PPA
# apt-key is deprecated, dearmor and add manually
if $live_host; then
    add_live_apt_source adoptium https://packages.adoptium.net/artifactory/deb/ "$(lsb_release -cs)" \
        https://packages.adoptium.net/artifactory/api/gpg/key/public
else
    validate_download_path /usr/share/keyrings/adoptium.gpg
    wget -qO - https://packages.adoptium.net/artifactory/api/gpg/key/public | gpg --dearmor > /usr/share/keyrings/adoptium.gpg
    echo "deb [signed-by=/usr/share/keyrings/adoptium.gpg] https://packages.adoptium.net/artifactory/deb/ $(lsb_release -cs) main" > /etc/apt/sources.list.d/adoptium.list
fi

# Get all the updates from enabled repositories.
apt-get update

defaultVersion=$(get_toolset_value '.java.default')
jdkVersionsToInstall=($(get_toolset_value ".java.versions[]"))

for jdkVersionToInstall in ${jdkVersionsToInstall[@]}; do
    install_open_jdk ${jdkVersionToInstall}

    if [[ ${jdkVersionToInstall} == ${defaultVersion} ]]
    then
        create_java_environment_variable ${jdkVersionToInstall} True
    else
        create_java_environment_variable ${jdkVersionToInstall} False
    fi
done

# Install Ant
if $live_host; then
    install_live_apt_packages -o APT::Install-Recommends=false -- ant ant-optional
else
    apt-get install --no-install-recommends ant ant-optional
fi
set_etc_environment_variable "ANT_HOME" "/usr/share/ant"

# Install Maven
mavenVersion=$(get_toolset_value '.java.maven')

if [[ "$mavenVersion" =~ ^[0-9]+$ ]]; then
  mavenLatest=$(
    curl -fsSL https://repo.maven.apache.org/maven2/org/apache/maven/apache-maven/maven-metadata.xml \
      | grep -oE "<version>${mavenVersion}\.[0-9]+\.[0-9]+</version>" \
      | sed -E 's#</?version>##g' \
      | sort -V \
      | tail -n 1
  )
else
  mavenLatest="$mavenVersion"
fi

if [[ ! "$mavenLatest" =~ ^[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?$ ]]; then
  echo "Failed to resolve Maven version from '$mavenVersion'"
  exit 1
fi

mavenPrimaryUrl="https://archive.apache.org/dist/maven/maven-${mavenLatest%%.*}/${mavenLatest}/binaries/apache-maven-${mavenLatest}-bin.zip"
mavenFallbackUrl="https://dlcdn.apache.org/maven/maven-${mavenLatest%%.*}/${mavenLatest}/binaries/apache-maven-${mavenLatest}-bin.zip"

install_java_archive "apache-maven-$mavenLatest" bin/mvn "$mavenPrimaryUrl" "$mavenFallbackUrl"
set_java_tool_link "/usr/share/apache-maven-$mavenLatest/bin/mvn" /usr/bin/mvn


# Install Gradle
# This script founds the latest gradle release from https://services.gradle.org/versions/all
# The release is downloaded, extracted, a symlink is created that points to it, and GRADLE_HOME is set.
gradleJson=$(curl -fsSL https://services.gradle.org/versions/all)
gradleLatestVersion=$(echo ${gradleJson} | jq -r '.[] | select(.version | contains("-") | not).version' | sort -V | tail -n1)
gradleDownloadUrl=$(echo ${gradleJson} | jq -r ".[] | select(.version==\"$gradleLatestVersion\") | .downloadUrl")
echo "gradleUrl=${gradleDownloadUrl}"
echo "gradleVersion=${gradleLatestVersion}"
if [[ ! "$gradleLatestVersion" =~ ^[0-9]+\.[0-9]+(\.[0-9]+)?(-[0-9A-Za-z.-]+)?$ ]]; then
    echo "Invalid Gradle version: $gradleLatestVersion" >&2
    exit 1
fi
install_java_archive "gradle-$gradleLatestVersion" bin/gradle "$gradleDownloadUrl"
set_java_tool_link "/usr/share/gradle-$gradleLatestVersion/bin/gradle" /usr/bin/gradle
set_etc_environment_variable "GRADLE_HOME" "/usr/share/gradle-$gradleLatestVersion"

# Delete java repositories and keys
if ! $live_host; then
    rm -f /etc/apt/sources.list.d/adoptium.list
    rm -f /etc/apt/sources.list.d/zulu.list
    rm -f /usr/share/keyrings/adoptium.gpg
    rm -f /usr/share/keyrings/zulu.gpg
fi

export JAVA_HOME="/usr/lib/jvm/temurin-$defaultVersion-jdk-$java_arch"
export GRADLE_HOME="/usr/share/gradle-$gradleLatestVersion"
invoke_tests "Java"
