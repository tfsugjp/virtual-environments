#!/bin/bash -e
################################################################################
##  File:  install-clang.sh
##  Desc:  Install Clang compiler
################################################################################

# Source the helpers for use with the script
live_host=false
if [[ $# -gt 1 || (${1:-} != "" && ${1:-} != --live-host) ]]; then
    echo "Usage: $0 [--live-host]" >&2
    exit 2
fi
if [[ ${1:-} == --live-host ]]; then
    live_host=true
    export PATH=/usr/sbin:/usr/bin:/sbin:/bin
fi
source "$HELPER_SCRIPTS/install.sh"
source "$HELPER_SCRIPTS/os.sh"

if [[ $live_host == true ]]; then
    source "$HELPER_SCRIPTS/build-toolcache.sh"
    prepare_build_toolcache "$HELPER_SCRIPTS"
    update_live_apt_cache
fi

install_compiler_packages() {
    if [[ "$live_host" == true ]]; then
        install_live_apt_packages -- "$@"
    else
        apt-get install "$@"
    fi
}

# Ubuntu's versioned Python LLDB packages conflict with each other. Keep
# their matching files in a private tree so all requested debuggers coexist.
install_private_lldb() (
    local version=$1 package_version tree stage payload package package_name package_arch
    local library_package= candidate package_info package_status query_status
    local architecture python_dir python_relative name target python_output native_link sibling line
    local version_lines=0
    local -a packages python_dirs native_links
    local -A seen=()
    if [[ ! $version =~ ^[0-9]{1,2}$ ]]; then
        echo "Invalid LLVM version: $version" >&2
        return 1
    fi
    if [[ $(dpkg-query -W -f='${Status}' "lldb-$version" 2>/dev/null || true) == 'install ok installed' ]]; then
        return 0
    fi
    # Ubuntu renamed some runtime libraries for the 64-bit time transition.
    # Require one fully installed package and fail closed on query errors.
    for candidate in "liblldb-$version" "liblldb-${version}t64"; do
        if package_info=$(LC_ALL=C dpkg-query -W -f='${Status}\t${Version}\n' "$candidate" 2>&1); then
            [[ $package_info == *$'\t'* ]] || {
                echo "Invalid LLDB library package information: $candidate" >&2; return 1;
            }
            package_status=${package_info%%$'\t'*}
            case "$package_status" in
                "install ok installed"|"hold ok installed")
                    [[ -z $library_package ]] || {
                        echo "Multiple installed LLDB libraries for LLVM $version" >&2; return 1;
                    }
                    library_package=$candidate
                    package_version=${package_info#*$'\t'}
                    ;;
                "deinstall ok config-files"|"purge ok not-installed"|"unknown ok not-installed") ;;
                *) echo "Unexpected LLDB library package status: $candidate: $package_status" >&2; return 1 ;;
            esac
        else
            query_status=$?
            if [[ $query_status -ne 1 || $package_info != "dpkg-query: no packages found matching $candidate" ]]; then
                echo "Failed to query LLDB library package: $candidate" >&2
                return 1
            fi
        fi
    done
    [[ -n $library_package ]] || {
        echo "No installed LLDB library for LLVM $version" >&2; return 1;
    }
    [[ $package_version =~ ^[0-9]+(:[0-9]+)?[0-9A-Za-z.+~:-]*$ ]] || {
        echo "Invalid installed LLDB library version: $package_version" >&2; return 1;
    }
    select_lldb_python_dir() {
        local root=$1 phase=$2 base site= dist multiarch abi native expected
        local llvm_release global global_target argument argument_target entry target
        local -a directories entries
        base="$root/usr/lib/llvm-$version/lib"
        mapfile -t directories < <(find "$base" \( -type d -o -type l \) \
            \( -path '*/site-packages/lldb' -o -path '*/dist-packages/lldb' \) -print)
        if [[ $version =~ ^(16|17|18)$ ]]; then
            dist="$base/python3/dist-packages/lldb"
            if [[ $phase == staged ]] && (( ${#directories[@]} == 2 )); then
                for native in "${directories[@]}"; do
                    if [[ $native != "$dist" ]]; then site=$native; fi
                done
                [[ ${directories[0]} == "$dist" || ${directories[1]} == "$dist" ]] || return 1
            elif [[ $phase == installed ]] && (( ${#directories[@]} == 1 )); then
                site=${directories[0]}
                [[ ! -e $dist && ! -L $dist ]] || return 1
            else
                echo "Unexpected LLDB Python layouts for LLVM $version" >&2; return 1
            fi
            [[ -n $site && $site == "$base/"* &&
               ${site#"$base/"} =~ ^python3[.][0-9]+/site-packages/lldb$ &&
               $(realpath -e -- "$site") == "$site" &&
               -f $site/__init__.py && ! -L $site/__init__.py && ! -L $site/native ]] || {
                echo "Unexpected LLDB Python layouts for LLVM $version" >&2; return 1;
            }
            case $(dpkg --print-architecture) in
                amd64) multiarch=x86_64-linux-gnu ;;
                arm64) multiarch=aarch64-linux-gnu ;;
                *) echo "Unsupported LLDB architecture" >&2; return 1 ;;
            esac
            expected="$root/usr/lib/$multiarch/liblldb-$version.so.1"
            abi=${site#"$base/python3."}
            abi=${abi%%/*}
            native="$site/_lldb.cpython-3${abi}-$multiarch.so"
            argument="$site/lldb-argdumper"
            argument_target="$root/usr/lib/llvm-$version/bin/lldb-argdumper"
            global="$root/usr/lib/python3/dist-packages/lldb"
            global_target="../../llvm-$version/lib/${site#"$base/"}"
            [[ -f $expected && ! -L $expected && $(realpath -e -- "$expected") == "$expected" &&
               -L $base/liblldb.so.1 && $(readlink -- "$base/liblldb.so.1") == "../../$multiarch/liblldb-$version.so.1" &&
               $(realpath -e -- "$base/liblldb.so.1") == "$expected" && -L $native &&
               -f $argument_target && ! -L $argument_target &&
               $(realpath -e -- "$argument_target") == "$argument_target" &&
               -L $argument && $(readlink -- "$argument") == ../../../../bin/lldb-argdumper &&
               $(realpath -e -- "$argument") == "$argument_target" &&
               -L $global && $(realpath -e -- "${global%/*}") == "${global%/*}" ]] || {
                echo "Unexpected LLDB native library layout for LLVM $version" >&2; return 1;
            }
            if [[ $phase == staged ]]; then
                # The duplicate Ubuntu dist-packages directory contains links
                # to libLLVM from a separate package. Keep only the site module.
                llvm_release=${package_version#*:}
                llvm_release=${llvm_release%%-*}
                [[ $llvm_release =~ ^$version[.][0-9]+[.][0-9]+$ &&
                   $(realpath -e -- "$dist") == "$dist" &&
                   $(readlink -- "$native") == ../../../liblldb.so &&
                   $(readlink -- "$global") == "../../llvm-$version/lib/python3/dist-packages/lldb" &&
                   $(realpath -e -- "$global") == "$dist" ]] || {
                    echo "Unexpected staged LLDB Python layout for LLVM $version" >&2; return 1;
                }
                mapfile -d '' -t entries < <(find "$dist" -mindepth 1 -maxdepth 1 -print0)
                (( ${#entries[@]} == 3 )) || {
                    echo "Unexpected LLDB dist-packages entries for LLVM $version" >&2; return 1;
                }
                for entry in "${entries[@]}"; do
                    case ${entry##*/} in
                        _lldb.so) target="../../../../../$multiarch/liblldb-$version.so.1" ;;
                        "libLLVM-$version.so.1"|"libLLVM-$llvm_release.so.1")
                            target="../../../../../$multiarch/libLLVM-$llvm_release.so.1" ;;
                        *) echo "Unexpected LLDB dist-packages entry: $entry" >&2; return 1 ;;
                    esac
                    [[ -L $entry && $(readlink -- "$entry") == "$target" ]] || {
                        echo "Unexpected LLDB dist-packages link: $entry" >&2; return 1;
                    }
                    if [[ ${entry##*/} == _lldb.so ]]; then
                        [[ $(realpath -e -- "$entry") == "$expected" ]] || return 1
                    fi
                done
                ln -sfn -- ../../../liblldb.so.1 "$native" || return 1
                ln -sfn -- "$global_target" "$global" || return 1
                for entry in "${entries[@]}"; do
                    rm -- "$entry" || return 1
                done
                rmdir -- "$dist" || return 1
            else
                [[ $(readlink -- "$native") == ../../../liblldb.so.1 &&
                   $(realpath -e -- "$native") == "$expected" &&
                   $(readlink -- "$global") == "$global_target" &&
                   $(realpath -e -- "$global") == "$site" ]] || {
                    echo "Unexpected installed LLDB native binding: $native" >&2; return 1;
                }
            fi
        elif (( ${#directories[@]} == 1 )); then
            site=${directories[0]}
            [[ $site == "$base/"* && ${site#"$base/"} =~ ^python3[.][0-9]+/(site|dist)-packages/lldb$ &&
               $(realpath -e -- "$site") == "$site" && ! -L $site/native ]] || {
                echo "Unexpected LLDB Python layout: $site" >&2; return 1;
            }
        else
            echo "Expected an unambiguous LLDB Python module for LLVM $version" >&2
            return 1
        fi
        printf '%s\n' "${site%/lldb}"
    }
    tree="$PROVISIONING_PREFIX/lldb-$version"
    validate_build_toolcache_stage "$HELPER_SCRIPTS" "$tree"
    if [[ ! -f $tree/.package-version || -L $tree/.package-version || $(< "$tree/.package-version") != "$package_version" ]]; then
        stage=$(create_build_toolcache_stage)
        trap 'rm -rf -- "$stage"' EXIT
        mkdir "$stage/payload"
        (
            cd "$stage"
            apt-get -o Acquire::AllowInsecureRepositories=false \
                -o Acquire::AllowWeakRepositories=false \
                -o Acquire::AllowDowngradeToInsecureRepositories=false \
                -o APT::Get::AllowUnauthenticated=false download \
                "lldb-$version=$package_version" "python3-lldb-$version=$package_version" "$library_package=$package_version"
        )
        shopt -s nullglob
        packages=("$stage"/*.deb)
        (( ${#packages[@]} == 3 )) || { echo "Expected three LLDB packages" >&2; return 1; }
        architecture=$(dpkg --print-architecture)
        for package in "${packages[@]}"; do
            package_name=$(dpkg-deb -f "$package" Package)
            package_arch=$(dpkg-deb -f "$package" Architecture)
            [[ $package_name == "lldb-$version" || $package_name == "python3-lldb-$version" || $package_name == "$library_package" ]] &&
                [[ -z ${seen[$package_name]:-} && ( $package_arch == "$architecture" || $package_arch == all ) ]] &&
                [[ $(dpkg-deb -f "$package" Version) == "$package_version" ]] || {
                    echo "Unexpected LLDB package: $package" >&2; return 1;
                }
            seen[$package_name]=true
            dpkg-deb -x "$package" "$stage/payload"
        done
        # Ubuntu's documentation links refer to the separate libllvm package.
        # Documentation is unnecessary in this private runtime.
        [[ ! -L $stage/payload/usr && ! -L $stage/payload/usr/share ]] || {
            echo "Unexpected LLDB package layout" >&2; return 1;
        }
        rm -rf -- "$stage/payload/usr/share/doc"
        python_dir=$(select_lldb_python_dir "$stage/payload" staged) || return 1
        python_relative=${python_dir#"$stage/payload/"}
        [[ $python_relative =~ ^usr/lib/llvm-$version/lib/python3[.][0-9]+/(site|dist)-packages$ &&
           ! -L $python_dir/lldb/native ]] || {
            echo "Unexpected LLDB Python layout: $python_relative" >&2; return 1;
        }
        # LLVM 22's native binding points to liblldb.so, which is supplied by
        # the development package. Use the matching versioned binding shipped
        # in python3-lldb instead of adding a system-wide development package.
        native_links=("$python_dir/lldb/native"/_lldb*.so)
        for native_link in "${native_links[@]}"; do
            [[ -L $native_link && $(readlink -- "$native_link") == ../../../../liblldb.so ]] || {
                echo "Unexpected LLDB native binding: $native_link" >&2; return 1;
            }
            sibling="$python_dir/lldb/${native_link##*/}"
            [[ -L $sibling || -f $sibling ]] || {
                echo "Missing versioned LLDB binding: $sibling" >&2; return 1;
            }
            ln -sfn -- "../${native_link##*/}" "$native_link"
        done
        mkdir "$stage/payload/bin"
        cat > "$stage/payload/bin/lldb-$version" <<EOF
#!/bin/bash
unset PYTHONHOME
export PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$tree/$python_relative:$tree/$python_relative/lldb"
exec "$tree/usr/lib/llvm-$version/bin/lldb" "\$@"
EOF
        chmod 0755 "$stage/payload/bin/lldb-$version"
        printf '%s\n' "$package_version" > "$stage/payload/.package-version"
        publish_provisioning_tree "$HELPER_SCRIPTS" "$stage/payload" "lldb-$version"
    fi
    link_provisioning_tool "$tree/bin/lldb-$version" "lldb-$version"
    for name in lldb-argdumper lldb-dap lldb-instr lldb-server; do
        if [[ -e $tree/usr/bin/$name-$version ]]; then
            target=$(realpath -e -- "$tree/usr/bin/$name-$version")
            link_provisioning_tool "$target" "$name-$version"
        fi
    done
    env -i HOME=/nonexistent XDG_CACHE_HOME=/nonexistent PATH=/usr/sbin:/usr/bin:/sbin:/bin \
        "$tree/bin/lldb-$version" --version
    python_dir=$(select_lldb_python_dir "$tree" installed) || return 1
    # Let LLDB initialize its embedded Python before importing its bindings.
    python_output=$(env -i HOME=/nonexistent XDG_CACHE_HOME=/nonexistent PATH=/usr/sbin:/usr/bin:/sbin:/bin \
        PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1 LLDB_EXPECTED_PYTHON="$python_dir/lldb/__init__.py" \
        "$tree/bin/lldb-$version" --no-lldbinit --batch -o \
        'script import lldb, os; assert os.path.realpath(lldb.__file__) == os.environ["LLDB_EXPECTED_PYTHON"]; print(lldb.SBDebugger.GetVersionString())') || {
        echo "LLDB Python verification failed for LLVM $version" >&2; return 1;
    }
    while IFS= read -r line; do
        if [[ $line =~ ^lldb[[:space:]]+version([[:space:]]|$) ]]; then
            [[ $line =~ ^lldb[[:space:]]+version[[:space:]]+([0-9]+)([.][0-9]+)+([[:space:]].*)?$ &&
               ${BASH_REMATCH[1]} == "$version" ]] || {
                echo "Unexpected LLDB Python version: $line" >&2; return 1;
            }
            (( version_lines += 1 ))
        fi
    done <<< "$python_output"
    (( version_lines == 1 )) || {
        echo "Expected one LLDB Python version line for LLVM $version" >&2; return 1;
    }
)

install_clang() {
    local version=$1

    echo "Installing clang-$version..."
    if [[ $live_host == true ]]; then
        install_compiler_packages "clang-$version" "lld-$version" "clang-format-$version" "clang-tidy-$version" "liblldb-$version"
        install_private_lldb "$version"
    else
        install_compiler_packages "clang-$version" "lldb-$version" "lld-$version" "clang-format-$version" "clang-tidy-$version"
    fi
    if is_ubuntu22_arm64 || is_ubuntu24_arm64; then
        install_compiler_packages "llvm-$version"
    fi
}

set_default_clang() {
    local version=$1

    echo "Make Clang ${version} default"
    update-alternatives --install /usr/bin/clang++ clang++ /usr/bin/clang++-${version} 100
    update-alternatives --install /usr/bin/clang clang /usr/bin/clang-${version} 100
    update-alternatives --install /usr/bin/clang-format clang-format /usr/bin/clang-format-${version} 100
    update-alternatives --install /usr/bin/clang-tidy clang-tidy /usr/bin/clang-tidy-${version} 100
    update-alternatives --install /usr/bin/run-clang-tidy run-clang-tidy /usr/bin/run-clang-tidy-${version} 100
    if is_ubuntu22_arm64 || is_ubuntu24_arm64; then
        update-alternatives --install /usr/bin/llvm-config llvm-config /usr/bin/llvm-config-${version} 100
    fi
}

versions=$(get_toolset_value '.clang.versions[]')
default_clang_version=$(get_toolset_value '.clang.default_version')

for version in ${versions[*]}; do
    if [[ $version != $default_clang_version ]]; then
        install_clang $version
    fi
done

install_clang $default_clang_version
set_default_clang $default_clang_version

invoke_tests "Tools" "clang"
