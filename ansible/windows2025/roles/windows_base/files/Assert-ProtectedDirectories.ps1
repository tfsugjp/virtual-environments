param(
    [Parameter(Mandatory = $true)]
    [string[]] $Paths,
    [string[]] $InspectPaths = @()
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$sidType = [System.Security.Principal.SecurityIdentifier]
$trusted = @(
    'S-1-5-18',
    'S-1-5-32-544',
    ([System.Security.Principal.NTAccount]::new('NT SERVICE', 'TrustedInstaller').Translate($sidType)).Value
)
$dangerous = [int]([System.Security.AccessControl.FileSystemRights]::Write -bor
    [System.Security.AccessControl.FileSystemRights]::Delete -bor
    [System.Security.AccessControl.FileSystemRights]::DeleteSubdirectoriesAndFiles -bor
    [System.Security.AccessControl.FileSystemRights]::ChangePermissions -bor
    [System.Security.AccessControl.FileSystemRights]::TakeOwnership)
$creationOnly = [int]([System.Security.AccessControl.FileSystemRights]::WriteData -bor
    [System.Security.AccessControl.FileSystemRights]::AppendData)

function Get-ExistingAttributes {
    param([string] $Path)
    try {
        return [System.IO.File]::GetAttributes($Path)
    } catch [System.IO.FileNotFoundException] {
        return $null
    } catch [System.IO.DirectoryNotFoundException] {
        return $null
    }
}

function Assert-SafeObject {
    param([string] $Path, [bool] $Ancestor)
    $attributes = Get-ExistingAttributes $Path
    if ($null -eq $attributes) {
        throw "Expected path is missing: $Path"
    }
    if (($attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
        throw "Reparse points are not allowed: $Path"
    }
    $acl = Get-Acl -LiteralPath $Path
    if ($trusted -notcontains $acl.GetOwner($sidType).Value) {
        throw "Untrusted owner on protected path: $Path"
    }
    foreach ($rule in $acl.GetAccessRules($true, $true, $sidType)) {
        if ($rule.AccessControlType -ne [System.Security.AccessControl.AccessControlType]::Allow -or
            $trusted -contains $rule.IdentityReference.Value) {
            continue
        }
        $inheritOnly = ($rule.PropagationFlags -band [System.Security.AccessControl.PropagationFlags]::InheritOnly) -ne 0
        if ($Ancestor -and $inheritOnly) {
            continue
        }
        $mask = [int]$rule.FileSystemRights -band $dangerous
        if ($Ancestor) {
            # Creating new siblings does not grant access to an existing protected child.
            $mask = $mask -band (-bnot $creationOnly)
        }
        if ($mask -ne 0) {
            throw "Untrusted write permissions on protected path: $Path"
        }
    }
}

function New-ProtectedDirectory {
    param([string] $Path)
    $security = [System.Security.AccessControl.DirectorySecurity]::new()
    $security.SetAccessRuleProtection($true, $false)
    $security.SetOwner([System.Security.Principal.SecurityIdentifier]::new('S-1-5-32-544'))
    foreach ($sid in @('S-1-5-18', 'S-1-5-32-544')) {
        $rule = [System.Security.AccessControl.FileSystemAccessRule]::new(
            [System.Security.Principal.SecurityIdentifier]::new($sid), [System.Security.AccessControl.FileSystemRights]::FullControl,
            [System.Security.AccessControl.InheritanceFlags]'ContainerInherit, ObjectInherit',
            [System.Security.AccessControl.PropagationFlags]::None,
            [System.Security.AccessControl.AccessControlType]::Allow)
        $security.AddAccessRule($rule)
    }
    # Both APIs pass the security descriptor to directory creation itself.
    # Never create an unsecured directory and apply its ACL afterward.
    if ($PSVersionTable.PSEdition -eq 'Desktop') {
        [void][System.IO.Directory]::CreateDirectory($Path, $security)
    } else {
        [System.IO.FileSystemAclExtensions]::Create([System.IO.DirectoryInfo]::new($Path), $security)
    }
}

function Assert-SafeTree {
    param([string] $Path)
    $pending = [System.Collections.Generic.Stack[string]]::new()
    $pending.Push($Path)
    while ($pending.Count -gt 0) {
        $item = $pending.Pop()
        Assert-SafeObject $item $false
        $attributes = Get-ExistingAttributes $item
        if (($attributes -band [System.IO.FileAttributes]::Directory) -ne 0) {
            foreach ($child in [System.IO.Directory]::EnumerateFileSystemEntries($item)) {
                $pending.Push($child)
            }
        }
    }
}

function Assert-PathComponents {
    param([string] $Path, [bool] $Create)
    if ($Path -notmatch '^[A-Za-z]:\\[^:]*$' -or $Path -match '(^|\\)\.{1,2}(\\|$)' -or
        $Path -match '[. ](\\|$)') {
        throw "A fully qualified local directory without relative components is required: $Path"
    }
    $full = [System.IO.Path]::GetFullPath($Path).TrimEnd('\')
    $root = [System.IO.Path]::GetPathRoot($full)
    if ($full.Length -le $root.Length) {
        throw 'A drive root cannot be a managed directory.'
    }
    $current = $root
    Assert-SafeObject $current $true
    $parts = $full.Substring($root.Length).Split('\')
    for ($i = 0; $i -lt $parts.Length; $i++) {
        $current = [System.IO.Path]::Combine($current, $parts[$i])
        $attributes = Get-ExistingAttributes $current
        if ($null -eq $attributes) {
            if (-not $Create) { return }
            New-ProtectedDirectory $current
            $attributes = Get-ExistingAttributes $current
        }
        if (($attributes -band [System.IO.FileAttributes]::Directory) -eq 0) {
            throw "Expected a directory: $current"
        }
        Assert-SafeObject $current ($i -lt ($parts.Length - 1))
    }
    Assert-SafeTree $full
}

$changed = $false
foreach ($path in $Paths) {
    if ($null -eq (Get-ExistingAttributes $path)) { $changed = $true }
    Assert-PathComponents $path $true
}
foreach ($path in $InspectPaths) {
    Assert-PathComponents $path $false
}
if (Test-Path variable:Ansible) {
    $Ansible.Changed = $changed
}
