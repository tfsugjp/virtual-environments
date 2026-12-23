param(
    [Parameter(Mandatory = $true)][string] $Source,
    [Parameter(Mandatory = $true)][string] $Destination
)

$ErrorActionPreference = 'Stop'
$separators = [char[]]@([System.IO.Path]::DirectorySeparatorChar, [System.IO.Path]::AltDirectorySeparatorChar)
$separator = [System.IO.Path]::DirectorySeparatorChar
$sourceRoot = [System.IO.Path]::GetFullPath($Source).TrimEnd($separators)
$destinationRoot = [System.IO.Path]::GetFullPath($Destination).TrimEnd($separators)
if ($sourceRoot.Equals($destinationRoot, [StringComparison]::OrdinalIgnoreCase) -or
    $sourceRoot.StartsWith($destinationRoot + $separator, [StringComparison]::OrdinalIgnoreCase) -or
    $destinationRoot.StartsWith($sourceRoot + $separator, [StringComparison]::OrdinalIgnoreCase)) {
    throw 'Source and destination must be separate directories.'
}
foreach ($root in @($sourceRoot, $destinationRoot)) {
    $attributes = [System.IO.File]::GetAttributes($root)
    if (($attributes -band [System.IO.FileAttributes]::Directory) -eq 0 -or
        ($attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
        throw "A protected directory is required: $root"
    }
}

# Check every collision before writing. Existing files are never overwritten.
$pending = [System.Collections.Generic.Stack[string]]::new()
$entries = [System.Collections.Generic.List[object]]::new()
$pending.Push($sourceRoot)
while ($pending.Count -gt 0) {
    $directory = $pending.Pop()
    foreach ($item in [System.IO.Directory]::EnumerateFileSystemEntries($directory)) {
        $attributes = [System.IO.File]::GetAttributes($item)
        if (($attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
            throw "Source reparse points are not allowed: $item"
        }
        $relative = $item.Substring($sourceRoot.Length).TrimStart($separators)
        $target = [System.IO.Path]::Combine($destinationRoot, $relative)
        $targetAttributes = $null
        try { $targetAttributes = [System.IO.File]::GetAttributes($target) }
        catch [System.IO.FileNotFoundException] {}
        catch [System.IO.DirectoryNotFoundException] {}
        $isDirectory = ($attributes -band [System.IO.FileAttributes]::Directory) -ne 0
        if ($null -ne $targetAttributes) {
            if (($targetAttributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0 -or
                (($targetAttributes -band [System.IO.FileAttributes]::Directory) -ne 0) -ne $isDirectory) {
                throw "Unsafe destination or conflicting type: $target"
            }
            if (-not $isDirectory) {
                $sourceHash = (Get-FileHash -LiteralPath $item -Algorithm SHA256).Hash
                $targetHash = (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash
                if ($sourceHash -ne $targetHash) { throw "Destination file differs: $target" }
            }
        } else {
            $entries.Add([pscustomobject]@{ Source = $item; Target = $target; Directory = $isDirectory })
        }
        if ($isDirectory) { $pending.Push($item) }
    }
}

# Entries are collected parent-first. The destination tree was validated and
# protected before this script is invoked.
foreach ($entry in $entries) {
    if ($entry.Directory) {
        [void][System.IO.Directory]::CreateDirectory($entry.Target)
    } else {
        [System.IO.File]::Copy($entry.Source, $entry.Target, $false)
    }
}
if (Test-Path variable:Ansible) { $Ansible.Changed = $entries.Count -gt 0 }
