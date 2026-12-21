# Initialize the environment used by privileged PowerShell provisioning.
$env:PATH = '/usr/sbin:/usr/bin:/sbin:/bin'
$env:HOME = '/root'
$PSModuleAutoLoadingPreference = 'None'
$env:PSModulePath = "$PSHOME/Modules"

if ([string]::IsNullOrWhiteSpace($env:HELPER_SCRIPTS)) {
    throw 'HELPER_SCRIPTS must identify the build helper directory.'
}
& /usr/bin/python3 -I "$env:HELPER_SCRIPTS/check-build-toolcache.py" --provisioning-bin
if ($LASTEXITCODE -ne 0) {
    throw 'The protected provisioning bin directory failed validation.'
}
# Never search the shared local bin directories while running as root.
$env:PATH = '/usr/sbin:/usr/bin:/sbin:/bin:/opt/runner-provisioning/bin'
