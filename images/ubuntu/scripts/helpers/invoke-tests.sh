#!/bin/bash -e
################################################################################
##  File:  invoke-tests.sh
##  Desc:  Helper function for invoking tests
################################################################################

if [[ ${LIVE_HOST_PROVISIONING:-false} == true ]]; then
    : "${HELPER_SCRIPTS:?HELPER_SCRIPTS must identify the build helper directory}"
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
    export RUNNER_PROTECTED_PSMODULEPATH="$provisioning_root/powershell-az-modules:$provisioning_root/powershell-modules:$pwsh_root/Modules"
    export PSModulePath="$RUNNER_PROTECTED_PSMODULEPATH"
    export RUNNER_PESTER_TEST_FILE="${1:?Test file is required}"
    export RUNNER_PESTER_TEST_NAME="${2:?Test name is required}"
    unset BASH_ENV ENV CDPATH
    exec "$pwsh_root/pwsh" -NoLogo -NoProfile -NonInteractive -Command '
        $PSModuleAutoLoadingPreference = "None"
        $env:PSModulePath = $env:RUNNER_PROTECTED_PSMODULEPATH
        $ErrorActionPreference = "Stop"
        $PSModuleAutoLoadingPreference = "All"
        Import-Module -Name "$env:HELPER_SCRIPTS/../tests/Helpers.psm1" -DisableNameChecking
        Invoke-PesterTests -TestFile $env:RUNNER_PESTER_TEST_FILE -TestName $env:RUNNER_PESTER_TEST_NAME
    '
fi

pwsh -Command "Import-Module '$HELPER_SCRIPTS/../tests/Helpers.psm1' -DisableNameChecking
    Invoke-PesterTests -TestFile \"$1\" -TestName \"$2\""
