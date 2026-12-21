#!/bin/bash -e
################################################################################
##  File:  install-php.sh
##  Desc:  Install php
################################################################################

# Source the helpers for use with the script
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
live_host=false
if [[ $# -gt 1 || (${1:-} != "" && ${1:-} != --live-host) ]]; then
    echo "Usage: $0 [--live-host]" >&2
    exit 2
fi
[[ ${1:-} != --live-host ]] || live_host=true
source "$HELPER_SCRIPTS/build-toolcache.sh"
prepare_build_toolcache "$HELPER_SCRIPTS"
source "$HELPER_SCRIPTS/etc-environment.sh"
source "$HELPER_SCRIPTS/os.sh"
source "$HELPER_SCRIPTS/install.sh"

install_php_packages() {
    if [[ "$live_host" == true ]]; then
        install_live_apt_packages -o APT::Install-Recommends=false -- "$@"
    else
        apt-get install --no-install-recommends "$@"
    fi
}

# Install PHP
php_versions=$(get_toolset_value '.php.versions[]')

for version in $php_versions; do
    echo "Installing PHP $version"
    install_php_packages \
        php$version \
        php$version-amqp \
        php$version-apcu \
        php$version-bcmath \
        php$version-bz2 \
        php$version-cgi \
        php$version-cli \
        php$version-common \
        php$version-curl \
        php$version-dba \
        php$version-dev \
        php$version-enchant \
        php$version-fpm \
        php$version-gd \
        php$version-gmp \
        php$version-igbinary \
        php$version-imagick \
        php$version-interbase \
        php$version-intl \
        php$version-ldap \
        php$version-mbstring \
        php$version-memcache \
        php$version-memcached \
        php$version-mongodb \
        php$version-mysql \
        php$version-odbc \
        php$version-pgsql \
        php$version-phpdbg \
        php$version-pspell \
        php$version-readline \
        php$version-redis \
        php$version-snmp \
        php$version-soap \
        php$version-sqlite3 \
        php$version-sybase \
        php$version-tidy \
        php$version-xdebug \
        php$version-xml \
        php$version-xsl \
        php$version-yaml \
        php$version-zip \
        php$version-zmq

        # https://php.watch/versions/8.4/imap-unbundled
        # https://php.watch/articles/php-8-5-installation-upgrade-guide-debian-ubuntu
        if [[ $version == "8.1" || $version == "8.3" ]]; then
            install_php_packages \
                php$version-imap \
                php$version-opcache
        fi

        install_php_packages "php$version-pcov"

        # Disable PCOV, as Xdebug is enabled by default
        # https://github.com/krakjoe/pcov#interoperability
        phpdismod -v $version pcov

    if [[ $version == "7.2" || $version == "7.3" || $version == "7.4" ]]; then
        install_php_packages "php$version-recode"
    fi

    if [[ $version != "8.0" && $version != "8.1" && $version != "8.2" && $version != "8.3" && $version != "8.5" ]]; then
        install_php_packages "php$version-xmlrpc" "php$version-json"
    fi
done

install_php_packages php-pear

install_php_packages snmp

# Install composer
stage=$(create_build_toolcache_stage)
trap 'rm -rf -- "$stage"' EXIT
installer=$(download_with_retry https://getcomposer.org/installer "$stage/composer-setup.php")
checksum=$(download_with_retry https://composer.github.io/installer.sig "$stage/composer.sig")
expected=$(cat "$checksum")
actual=$(sha384sum "$installer")
[[ "$expected" =~ ^[[:xdigit:]]{96}$ && "${actual%% *}" == "$expected" ]] || {
    echo "Composer installer checksum mismatch" >&2; exit 1;
}
php "$installer" --install-dir="$stage" --filename=composer
publish_provisioning_file "$HELPER_SCRIPTS" "$stage/composer" composer

# Add composer bin folder to path
if [[ "$live_host" != true ]]; then
    prepend_etc_environment_path '$HOME/.config/composer/vendor/bin'
fi

# Install phpunit (for PHP)
phpunit=$(download_with_retry https://phar.phpunit.de/phpunit-8.phar "$stage/phpunit")
publish_provisioning_file "$HELPER_SCRIPTS" "$phpunit" phpunit

PATH="$PROVISIONING_BIN:$PATH" invoke_tests "Common" "PHP"
