$ErrorActionPreference = 'Stop'
if ($env:BUILD_USER -notmatch '^[a-zA-Z][a-zA-Z0-9_-]{0,19}$' -or
    $env:BUILD_PASSWORD -notmatch '^[a-zA-Z0-9]{32,128}$') {
    throw 'A valid build user and a strong password are required.'
}
if (Get-LocalUser -Name $env:BUILD_USER -ErrorAction SilentlyContinue) {
    throw 'The build user already exists.'
}
$password = ConvertTo-SecureString -String $env:BUILD_PASSWORD -AsPlainText -Force
Remove-Item Env:\BUILD_PASSWORD
try {
    $user = New-LocalUser -Name $env:BUILD_USER -Password $password -PasswordNeverExpires -UserMayNotChangePassword
    $administrators = Get-LocalGroup -SID 'S-1-5-32-544'
    Add-LocalGroupMember -Group $administrators -Member $user
} finally {
    $password.Dispose()
}
