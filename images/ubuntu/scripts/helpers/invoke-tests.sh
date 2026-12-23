#!/bin/bash -e
################################################################################
##  File:  invoke-tests.sh
##  Desc:  Helper function for invoking tests
################################################################################

if [[ -z ${1:-} || $# -gt 2 ]]; then
    echo "Usage: $0 TEST_FILE [TEST_NAME]" >&2
    exit 2
fi
export HELPER_SCRIPTS="${HELPER_SCRIPTS:?HELPER_SCRIPTS must identify the build helper directory}"
export RUNNER_PESTER_TEST_FILE="$1"
export RUNNER_PESTER_TEST_NAME="${2-}"

if [[ ${LIVE_HOST_PROVISIONING:-false} == true ]]; then
    export PATH=/usr/sbin:/usr/bin:/sbin:/bin
    pwsh_root=/opt/microsoft/powershell/7
    provisioning_root=/opt/runner-provisioning
    for protected in "$pwsh_root" "$provisioning_root/powershell-modules" "$provisioning_root/powershell-az-modules"; do
        /usr/bin/python3 -I "$HELPER_SCRIPTS/check-build-toolcache.py" "$protected" || exit 1
    done
    /usr/bin/python3 -I "$HELPER_SCRIPTS/check-build-toolcache.py" --provisioning-bin || exit 1
    if [[ -L $pwsh_root/pwsh || ! -f $pwsh_root/pwsh || ! -x $pwsh_root/pwsh ]]; then
        echo "Protected PowerShell executable is missing or invalid: $pwsh_root/pwsh" >&2
        exit 1
    fi
    export HOME=/root
    export PATH="$provisioning_root/bin:$PATH"
    if [[ $RUNNER_PESTER_TEST_FILE == Haskell ]]; then
        ghcup_root=/usr/local/.ghcup
        /usr/bin/python3 -I "$HELPER_SCRIPTS/check-build-toolcache.py" "$ghcup_root" || exit 1
        if [[ ! -d $ghcup_root/bin || -L $ghcup_root/bin || ! -x $ghcup_root/bin/ghcup ]]; then
            echo "Protected GHCup installation is missing or invalid: $ghcup_root" >&2
            exit 1
        fi
        export GHCUP_INSTALL_BASE_PREFIX="${ghcup_root%/.ghcup}"
        unset GHCUP_USE_XDG_DIRS
        export PATH="$ghcup_root/bin:$PATH"
    fi
    export RUNNER_PROTECTED_PSMODULEPATH="$provisioning_root/powershell-az-modules:$provisioning_root/powershell-modules:$pwsh_root/Modules"
    export PSModulePath="$RUNNER_PROTECTED_PSMODULEPATH"
    unset BASH_ENV ENV CDPATH
    exec "$pwsh_root/pwsh" -NoLogo -NoProfile -NonInteractive -Command '
        $PSModuleAutoLoadingPreference = "None"
        $env:PSModulePath = $env:RUNNER_PROTECTED_PSMODULEPATH
        $ErrorActionPreference = "Stop"
        $PSModuleAutoLoadingPreference = "All"
        Import-Module -Name "$env:HELPER_SCRIPTS/../tests/Helpers.psm1" -DisableNameChecking
        $testArgs = @{ TestFile = $env:RUNNER_PESTER_TEST_FILE }
        if ($env:RUNNER_PESTER_TEST_NAME) { $testArgs.TestName = $env:RUNNER_PESTER_TEST_NAME }
        Invoke-PesterTests @testArgs
    '
fi

pwsh -Command '
    Import-Module -Name "$env:HELPER_SCRIPTS/../tests/Helpers.psm1" -DisableNameChecking
    $testArgs = @{ TestFile = $env:RUNNER_PESTER_TEST_FILE }
    if ($env:RUNNER_PESTER_TEST_NAME) { $testArgs.TestName = $env:RUNNER_PESTER_TEST_NAME }
    Invoke-PesterTests @testArgs
'
