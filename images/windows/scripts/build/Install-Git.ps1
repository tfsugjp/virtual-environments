################################################################################
##  File:  Install-Git.ps1
##  Desc:  Install Git for Windows
##  Supply chain security: Git - checksum validation, Hub CLI - managed by package manager
################################################################################

if (Test-IsArm64) {
    $gitArch = "arm64"
} else {
    $gitArch = "64-bit"
}

# Install the latest version of Git for Windows
$downloadUrl = Resolve-GithubReleaseAssetUrl `
    -Repo "git-for-windows/git" `
    -Version "latest" `
    -UrlMatchPattern "Git-*-$gitArch.exe"

$externalHash = Get-ChecksumFromGithubRelease `
    -Repo "git-for-windows/git" `
    -Version "latest" `
    -FileName (Split-Path $downloadUrl -Leaf) `
    -HashType "SHA256"

Install-Binary `
    -Url $downloadUrl `
    -InstallArgs @(`
        "/VERYSILENT", `
        "/NORESTART", `
        "/NOCANCEL", `
        "/SP-", `
        "/CLOSEAPPLICATIONS", `
        "/RESTARTAPPLICATIONS", `
        "/o:PathOption=CmdTools", `
        "/o:BashTerminalOption=ConHost", `
        "/o:EnableSymlinks=Enabled", `
        "/COMPONENTS=gitlfs") `
    -ExpectedSHA256Sum $externalHash

Update-Environment

# Git trusts repositories owned by the current user without an exception.
# Remove only wildcard entries, keeping unrelated settings and explicit paths.
foreach ($scope in @('--system', '--global')) {
    git config $scope --no-includes --unset-all safe.directory '[*]'
    if ($LASTEXITCODE -notin @(0, 5)) {
        throw "Failed to remove wildcard safe.directory entries from $scope, exit code $LASTEXITCODE"
    }
    $remaining = @(git config $scope --includes --get-all safe.directory)
    if ($LASTEXITCODE -notin @(0, 1)) { throw "Cannot inspect $scope Git configuration" }
    if ($remaining | Where-Object { $_ -match '[*]' }) {
        throw "Wildcard safe.directory remains in $scope Git configuration"
    }
}

# Disable GCM machine-wide
[Environment]::SetEnvironmentVariable("GCM_INTERACTIVE", "Never", "Machine")

# Add to PATH
Add-MachinePathItem "C:\Program Files\Git\bin"

# GitHub publishes these keys and fingerprints in its SSH fingerprint documentation.
# Azure DevOps publishes its RSA fingerprint in the SSH authentication guide.
$trustedFingerprints = @{
    'github.com' = @(
        'SHA256:uNiVztksCsDhcc0u9e8BujQXVUpKZIDTMczCvj3tD2s',
        'SHA256:p2QAMXNIC1TJYWeIOttrVc98/R1BUFWu3/LiyKgUfQM',
        'SHA256:+DiY3wvvV6TuJJhbpZisF/zLDA0zPMSvHdkr4UvCOqU'
    )
    'ssh.dev.azure.com' = @('SHA256:ohD8VZEXGWo6Ez8GSEJQ9WpafgLFsOfLOtGGQCQo6Og')
}

function Test-TrustedSshHostKey {
    param([string]$Line, [string]$HostName)

    $match = [regex]::Match($Line, '^(?<host>\S+)\s+(?<type>ssh-rsa|ssh-ed25519|ecdsa-sha2-nistp256)\s+(?<key>[A-Za-z0-9+/]+={0,2})(?:\s.*)?$')
    if (-not $match.Success -or -not $trustedFingerprints.ContainsKey($HostName)) { return $false }
    try {
        $bytes = [Convert]::FromBase64String($match.Groups['key'].Value)
        $sha = [Security.Cryptography.SHA256]::Create()
        try { $fingerprint = 'SHA256:' + [Convert]::ToBase64String($sha.ComputeHash($bytes)).TrimEnd('=') }
        finally { $sha.Dispose() }
        return $fingerprint -cin $trustedFingerprints[$HostName]
    } catch { return $false }
}

$githubKeys = @(
    'github.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl',
    'github.com ecdsa-sha2-nistp256 AAAAE2VjZHNhLXNoYTItbmlzdHAyNTYAAAAIbmlzdHAyNTYAAABBBEmKSENjQEezOmxkZMy7opKgwFB9nkt5YRrYMjNuG5N87uRgg6CLrbo5wAdT/y6v0mKV0U2w0WZ2YB/++Tpockg='
)
$sshKeyScan = 'C:\Program Files\Git\usr\bin\ssh-keyscan.exe'
$sshKeyGen = 'C:\Program Files\Git\usr\bin\ssh-keygen.exe'

$trustedPathOwners = @(
    'S-1-5-18', 'S-1-5-32-544',
    'S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464'
)

function Test-ProtectedPathAcl {
    param([string]$Owner, [object[]]$Rules, [bool]$Directory, [bool]$Strict)

    if ($Owner -notin $trustedPathOwners) { return $false }
    $rights = [System.Security.AccessControl.FileSystemRights]
    $unsafe = [int]$rights::Delete -bor [int]$rights::ChangePermissions -bor [int]$rights::TakeOwnership
    # Standard Windows ancestors may allow creating children and writing
    # directory attributes. They must not permit replacing existing children.
    if ($Strict -or -not $Directory) {
        $unsafe = $unsafe -bor [int]$rights::WriteAttributes -bor [int]$rights::WriteExtendedAttributes
    }
    if ($Directory) {
        $unsafe = $unsafe -bor [int]$rights::DeleteSubdirectoriesAndFiles
        if ($Strict) { $unsafe = $unsafe -bor [int]$rights::CreateFiles -bor [int]$rights::CreateDirectories }
    } else {
        $unsafe = $unsafe -bor [int]$rights::WriteData -bor [int]$rights::AppendData
    }
    foreach ($rule in $Rules) {
        if ($rule.AccessControlType -ne 'Allow' -or ($rule.PropagationFlags -band
            [System.Security.AccessControl.PropagationFlags]::InheritOnly)) { continue }
        if ($rule.IdentityReference.Value -notin $trustedPathOwners -and
            ([int]$rule.FileSystemRights -band $unsafe)) { return $false }
    }
    return $true
}

function Assert-ProtectedPath {
    param([string]$Path, [bool]$Directory, [bool]$Strict)

    $item = Get-Item -LiteralPath $Path -Force -ErrorAction Stop
    if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
        $item.PSIsContainer -ne $Directory -or $item.LinkType -eq 'HardLink') {
        throw "Unexpected link or item type at $Path"
    }
    $acl = Get-Acl -LiteralPath $Path -ErrorAction Stop
    $sidType = [System.Security.Principal.SecurityIdentifier]
    $owner = $acl.GetOwner($sidType).Value
    $rules = @($acl.GetAccessRules($true, $true, $sidType))
    if (-not (Test-ProtectedPathAcl -Owner $owner -Rules $rules -Directory $Directory -Strict $Strict)) {
        throw "Untrusted owner or permissions at $Path"
    }
}

function New-ProtectedSshAcl {
    param([bool]$Directory)

    if ($Directory) {
        $acl = [System.Security.AccessControl.DirectorySecurity]::new()
        $inherit = [System.Security.AccessControl.InheritanceFlags]'ContainerInherit, ObjectInherit'
    } else {
        $acl = [System.Security.AccessControl.FileSecurity]::new()
        $inherit = [System.Security.AccessControl.InheritanceFlags]::None
    }
    $acl.SetAccessRuleProtection($true, $false)
    $admin = [System.Security.Principal.SecurityIdentifier]::new('S-1-5-32-544')
    $acl.SetOwner($admin)
    foreach ($sid in @('S-1-5-18', 'S-1-5-32-544')) {
        $identity = [System.Security.Principal.SecurityIdentifier]::new($sid)
        $rule = [System.Security.AccessControl.FileSystemAccessRule]::new(
            $identity, [System.Security.AccessControl.FileSystemRights]::FullControl, $inherit,
            [System.Security.AccessControl.PropagationFlags]::None, [System.Security.AccessControl.AccessControlType]::Allow)
        $acl.AddAccessRule($rule)
    }
    $users = [System.Security.Principal.SecurityIdentifier]::new('S-1-5-11')
    $read = if ($Directory) { [System.Security.AccessControl.FileSystemRights]::ReadAndExecute }
        else { [System.Security.AccessControl.FileSystemRights]::Read }
    $acl.AddAccessRule([System.Security.AccessControl.FileSystemAccessRule]::new(
        $users, $read, [System.Security.AccessControl.AccessControlType]::Allow))
    return $acl
}

function Initialize-ProtectedKnownHosts {
    param([string]$Path)

    $fullPath = [IO.Path]::GetFullPath($Path)
    $root = [IO.Path]::GetPathRoot($fullPath)
    $directory = [IO.Path]::GetDirectoryName($fullPath)
    $current = $root
    Assert-ProtectedPath -Path $current -Directory $true -Strict $false
    foreach ($part in $directory.Substring($root.Length).Split([char]'\')) {
        if (-not $part) { continue }
        $current = Join-Path $current $part
        if (-not (Get-Item -LiteralPath $current -Force -ErrorAction SilentlyContinue)) {
            $acl = New-ProtectedSshAcl -Directory $true
            if ($PSVersionTable.PSEdition -eq 'Core') {
                Add-Type -AssemblyName System.IO.FileSystem.AccessControl
                [System.IO.FileSystemAclExtensions]::CreateDirectory($acl, $current) | Out-Null
            } else {
                [IO.Directory]::CreateDirectory($current, $acl) | Out-Null
            }
        }
        Assert-ProtectedPath -Path $current -Directory $true -Strict ($current -ieq $directory)
    }
    if (-not (Get-Item -LiteralPath $fullPath -Force -ErrorAction SilentlyContinue)) {
        $acl = New-ProtectedSshAcl -Directory $false
        if ($PSVersionTable.PSEdition -eq 'Core') {
            Add-Type -AssemblyName System.IO.FileSystem.AccessControl
            $stream = [System.IO.FileSystemAclExtensions]::Create(
                [IO.FileInfo]::new($fullPath), [IO.FileMode]::CreateNew,
                [System.Security.AccessControl.FileSystemRights]::FullControl, [IO.FileShare]::None,
                4096, [IO.FileOptions]::None, $acl)
        } else {
            $stream = [IO.FileStream]::new($fullPath, [IO.FileMode]::CreateNew,
                [System.Security.AccessControl.FileSystemRights]::FullControl, [IO.FileShare]::None,
                4096, [IO.FileOptions]::None, $acl)
        }
        $stream.Dispose()
    }
    Assert-ProtectedPath -Path $fullPath -Directory $false -Strict $true
}

$azureKeys = @(& $sshKeyScan -T 10 -t rsa ssh.dev.azure.com 2>$null | Where-Object { $_ -and -not $_.StartsWith('#') })
if ($LASTEXITCODE -ne 0 -or $azureKeys.Count -eq 0) {
    throw 'Unable to retrieve the Azure DevOps SSH host key'
}
foreach ($line in $githubKeys) {
    if (-not (Test-TrustedSshHostKey -Line $line -HostName 'github.com')) { throw 'Invalid pinned GitHub SSH key' }
}
foreach ($line in $azureKeys) {
    if ($line -notmatch '^ssh\.dev\.azure\.com\s+ssh-rsa\s' -or
        -not (Test-TrustedSshHostKey -Line $line -HostName 'ssh.dev.azure.com')) {
        throw 'Azure DevOps SSH host key did not match the approved fingerprint'
    }
}

foreach ($knownHosts in @('C:\ProgramData\ssh\ssh_known_hosts', 'C:\Program Files\Git\etc\ssh\ssh_known_hosts')) {
    Initialize-ProtectedKnownHosts -Path $knownHosts
    # Check existing entries too, including hashed hostnames. Stop on an
    # unapproved key so it cannot remain trusted alongside the pinned keys.
    foreach ($hostName in @('github.com', 'ssh.dev.azure.com')) {
        $existing = @(& $sshKeyGen -F $hostName -f $knownHosts 2>$null)
        if ($LASTEXITCODE -notin @(0, 1)) { throw "Unable to inspect SSH keys in $knownHosts" }
        foreach ($line in $existing) {
            if (-not $line -or $line.StartsWith('#')) { continue }
            if (-not (Test-TrustedSshHostKey -Line $line -HostName $hostName)) {
                throw "Unapproved SSH host key for $hostName in $knownHosts; rotate it explicitly"
            }
        }
    }
    $contents = @(Get-Content -LiteralPath $knownHosts)
    foreach ($line in @(($githubKeys + $azureKeys) | Select-Object -Unique)) {
        if ($line -cnotin $contents) { Add-Content -LiteralPath $knownHosts -Value $line }
    }
}

Invoke-PesterTests -TestFile "Git"
