$script:AzureVmDeploymentTemplate = Join-Path $PSScriptRoot 'azure-vm-deployment.json'

. (Join-Path $PSScriptRoot 'AzureNetworkRestrictions.ps1')

function Invoke-AzureVmCli {
    [CmdletBinding()]
    param ([Parameter(Mandatory = $true)][string[]] $Arguments)

    # Suppress CLI diagnostics because deployment errors can contain request data.
    $result = & az @Arguments 2>$null
    if ($LASTEXITCODE -ne 0) {
        throw "Azure CLI failed while executing $($Arguments[0]) $($Arguments[1])."
    }
    return $result
}

function Initialize-AzureVmPrivateFilesystem {
    if (-not ('RunnerProvisioning.PrivateDirectory' -as [type])) {
        Add-Type -TypeDefinition @'
using System;
using System.ComponentModel;
using System.Runtime.InteropServices;
using System.Text;
using Microsoft.Win32.SafeHandles;

namespace RunnerProvisioning {
    public static class PrivateDirectory {
        [StructLayout(LayoutKind.Sequential)]
        private struct SecurityAttributes {
            public int Length;
            public IntPtr SecurityDescriptor;
            [MarshalAs(UnmanagedType.Bool)] public bool InheritHandle;
        }

        [DllImport("kernel32.dll", EntryPoint = "CreateDirectoryW", CharSet = CharSet.Unicode,
            ExactSpelling = true, SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool CreateDirectory(string path, ref SecurityAttributes attributes);

        [DllImport("libc", EntryPoint = "mkdir", CharSet = CharSet.Ansi, SetLastError = true)]
        private static extern int MakeDirectory(string path, uint mode);

        [DllImport("libc", EntryPoint = "open", CharSet = CharSet.Ansi, SetLastError = true)]
        private static extern int Open(string path, int flags, uint mode);

        [DllImport("kernel32.dll", EntryPoint = "CreateFileW", CharSet = CharSet.Unicode,
            ExactSpelling = true, SetLastError = true)]
        private static extern SafeFileHandle CreateFile(string path, uint access, uint share,
            ref SecurityAttributes security, uint disposition, uint flags, IntPtr template);

        [DllImport("kernel32.dll", EntryPoint = "GetVolumePathNameW", CharSet = CharSet.Unicode,
            ExactSpelling = true, SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool GetVolumePathName(string path, StringBuilder volumePath, uint length);

        [DllImport("kernel32.dll", EntryPoint = "GetVolumeInformationW", CharSet = CharSet.Unicode,
            ExactSpelling = true, SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool GetVolumeInformation(string root, IntPtr volumeName, uint volumeNameSize,
            out uint serial, out uint maxComponentLength, out uint flags, IntPtr fileSystemName, uint fileSystemNameSize);

        public static void RequireWindowsAcl(string parent) {
            var root = new StringBuilder(32768);
            if (!GetVolumePathName(parent, root, (uint)root.Capacity)) {
                throw new Win32Exception(Marshal.GetLastWin32Error());
            }
            uint serial, maxComponentLength, flags;
            if (!GetVolumeInformation(root.ToString(), IntPtr.Zero, 0, out serial, out maxComponentLength,
                    out flags, IntPtr.Zero, 0)) {
                throw new Win32Exception(Marshal.GetLastWin32Error());
            }
            if ((flags & 8) == 0) { throw new InvalidOperationException("The volume does not support persistent ACLs."); }
        }

        public static void CreateWindows(string path, byte[] descriptor) {
            var pinned = GCHandle.Alloc(descriptor, GCHandleType.Pinned);
            try {
                var attributes = new SecurityAttributes {
                    Length = Marshal.SizeOf(typeof(SecurityAttributes)),
                    SecurityDescriptor = pinned.AddrOfPinnedObject(),
                    InheritHandle = false
                };
                if (!CreateDirectory(path, ref attributes)) {
                    throw new Win32Exception(Marshal.GetLastWin32Error());
                }
            }
            finally { pinned.Free(); }
        }

        public static void CreateUnix(string path) {
            // mkdir creates the directory with mode 0700, subject only to a more restrictive umask.
            if (MakeDirectory(path, 448) != 0) {
                throw new Win32Exception(Marshal.GetLastWin32Error());
            }
        }

        public static SafeFileHandle CreateWindowsFile(string path, byte[] descriptor) {
            // CREATE_NEW and FILE_FLAG_OPEN_REPARSE_POINT reject even dangling links.
            var pinned = GCHandle.Alloc(descriptor, GCHandleType.Pinned);
            try {
                var attributes = new SecurityAttributes {
                    Length = Marshal.SizeOf(typeof(SecurityAttributes)),
                    SecurityDescriptor = pinned.AddrOfPinnedObject(),
                    InheritHandle = false
                };
                var handle = CreateFile(path, 0x40000000, 0, ref attributes, 1, 0x00200080, IntPtr.Zero);
                if (handle.IsInvalid) {
                    int error = Marshal.GetLastWin32Error();
                    handle.Dispose();
                    throw new Win32Exception(error);
                }
                return handle;
            }
            finally { pinned.Free(); }
        }

        public static SafeFileHandle CreateLinuxFile(string path) {
            // O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, mode 0600.
            int fd = Open(path, 1 | 64 | 128 | 131072 | 524288, 384);
            if (fd < 0) { throw new Win32Exception(Marshal.GetLastWin32Error()); }
            return new SafeFileHandle(new IntPtr(fd), true);
        }
    }
}
'@ -ErrorAction Stop
    }
}

function New-AzureVmPrivateParameterDirectory {
    param (
        [string] $Path = (Join-Path ([IO.Path]::GetTempPath()) ("runner-vm-" + [guid]::NewGuid().ToString('N')))
    )

    Initialize-AzureVmPrivateFilesystem

    if ([Environment]::OSVersion.Platform -eq [PlatformID]::Win32NT) {
        [RunnerProvisioning.PrivateDirectory]::RequireWindowsAcl([IO.Path]::GetDirectoryName([IO.Path]::GetFullPath($Path)))
        $userSid = [Security.Principal.WindowsIdentity]::GetCurrent().User
        $systemSid = [Security.Principal.SecurityIdentifier]::new('S-1-5-18')
        $acl = [Security.AccessControl.DirectorySecurity]::new()
        $acl.SetOwner($userSid)
        $acl.SetAccessRuleProtection($true, $false)
        foreach ($sid in @($userSid, $systemSid)) {
            $rule = [Security.AccessControl.FileSystemAccessRule]::new(
                $sid, 'FullControl', 'ContainerInherit, ObjectInherit', 'None', 'Allow')
            $acl.AddAccessRule($rule)
        }
        [RunnerProvisioning.PrivateDirectory]::CreateWindows($Path, $acl.GetSecurityDescriptorBinaryForm())
    }
    elseif ([Environment]::OSVersion.Platform -eq [PlatformID]::Unix) {
        [RunnerProvisioning.PrivateDirectory]::CreateUnix($Path)
    }
    else {
        throw 'Private temporary directories are not supported on this platform.'
    }
    return $Path
}

function Open-AzureVmPrivateParameterFile {
    param ([Parameter(Mandatory = $true)][string] $Path)

    if ([Environment]::OSVersion.Platform -eq [PlatformID]::Win32NT) {
        Initialize-AzureVmPrivateFilesystem
        [RunnerProvisioning.PrivateDirectory]::RequireWindowsAcl([IO.Path]::GetDirectoryName([IO.Path]::GetFullPath($Path)))
        $userSid = [Security.Principal.WindowsIdentity]::GetCurrent().User
        $systemSid = [Security.Principal.SecurityIdentifier]::new('S-1-5-18')
        $acl = [Security.AccessControl.FileSecurity]::new()
        $acl.SetOwner($userSid)
        $acl.SetAccessRuleProtection($true, $false)
        foreach ($sid in @($userSid, $systemSid)) {
            $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new($sid, 'FullControl', 'Allow'))
        }
        $handle = [RunnerProvisioning.PrivateDirectory]::CreateWindowsFile($Path, $acl.GetSecurityDescriptorBinaryForm())
        try { return [IO.FileStream]::new($handle, [IO.FileAccess]::Write) }
        catch { $handle.Dispose(); throw }
    }
    if ([Runtime.InteropServices.RuntimeInformation]::IsOSPlatform([Runtime.InteropServices.OSPlatform]::Linux)) {
        Initialize-AzureVmPrivateFilesystem
        $handle = [RunnerProvisioning.PrivateDirectory]::CreateLinuxFile($Path)
        try { return [IO.FileStream]::new($handle, [IO.FileAccess]::Write) }
        catch { $handle.Dispose(); throw }
    }
    throw 'Private temporary files are not supported on this platform.'
}

function CreateAzureVMFromPackerTemplate {
    <#
        .SYNOPSIS
            Deploy a VM from a managed image with private networking by default.
        .PARAMETER EnablePublicIp
            Create a public IP only when source CIDRs and TCP ports are supplied.
        .PARAMETER AllowedSourceCidr
            Explicit network CIDRs permitted to reach the public IP.
        .PARAMETER AllowedInboundPort
            Explicit destination TCP ports permitted on the public IP.
    #>
    [CmdletBinding()]
    param (
        [Parameter(Mandatory = $true)][string] $SubscriptionId,
        [Parameter(Mandatory = $true)][string] $ResourceGroupName,
        [Parameter(Mandatory = $true)][string] $ManagedImageName,
        [Parameter(Mandatory = $true)][string] $VirtualMachineName,
        [Parameter(Mandatory = $true)][string] $AdminUsername,
        [Parameter(Mandatory = $true)][string] $AdminPassword,
        [Parameter(Mandatory = $true)][string] $AzureLocation,
        [switch] $EnablePublicIp,
        [string[]] $AllowedSourceCidr = @(),
        [int[]] $AllowedInboundPort = @()
    )

    # Validate all exposure settings before creating any resources.
    Test-AzurePublicNetworkRestrictions -EnablePublicIp:$EnablePublicIp -AllowedSourceCidr $AllowedSourceCidr -AllowedInboundPort $AllowedInboundPort
    if (-not (Test-Path -LiteralPath $script:AzureVmDeploymentTemplate -PathType Leaf)) {
        throw 'The VM deployment template is missing.'
    }
    $suffix = [guid]::NewGuid().ToString('N')
    $vnetName = "runner-vnet-$suffix"
    $subnetName = "runner-subnet-$suffix"
    $nicName = "runner-nic-$suffix"
    $nsgName = "runner-nsg-$suffix"
    $publicIpName = "runner-pip-$suffix"
    $common = @('--subscription', $SubscriptionId, '--resource-group', $ResourceGroupName, '--only-show-errors')

    if ($ManagedImageName -match '^/subscriptions/') {
        $image = Invoke-AzureVmCli -Arguments @('image', 'show', '--ids', $ManagedImageName, '--subscription', $SubscriptionId, '--only-show-errors', '--output', 'json')
    }
    else {
        $image = Invoke-AzureVmCli -Arguments (@('image', 'show', '--name', $ManagedImageName, '--output', 'json') + $common)
    }
    $imageDetails = $image | ConvertFrom-Json
    $imageId = $imageDetails.id
    $osType = $imageDetails.storageProfile.osDisk.osType
    if (-not $imageId -or $osType -notin @('Linux', 'Windows')) {
        throw 'The managed image ID or OS type could not be resolved.'
    }
    $existingVm = Invoke-AzureVmCli -Arguments (@('resource', 'list', '--name', $VirtualMachineName, '--resource-type', 'Microsoft.Compute/virtualMachines', '--query', '[].id', '--output', 'tsv') + $common)
    if ($existingVm) { throw 'A VM with this name already exists.' }

    $created = @{}
    $deploymentStarted = $false
    try {
        $vnet = Invoke-AzureVmCli -Arguments (@('network', 'vnet', 'create', '--name', $vnetName, '--location', $AzureLocation, '--address-prefixes', '10.0.0.0/16', '--subnet-name', $subnetName, '--subnet-prefixes', '10.0.1.0/24', '--output', 'json') + $common)
        $created.vnet = $vnetName
        $subnetId = ($vnet | ConvertFrom-Json).newVNet.subnets[0].id
        if (-not $subnetId) { throw 'Azure did not return a subnet ID.' }

        $nicArguments = @('network', 'nic', 'create', '--name', $nicName, '--location', $AzureLocation, '--subnet', $subnetId, '--output', 'json')
        if ($EnablePublicIp) {
            $nsg = Invoke-AzureVmCli -Arguments (@('network', 'nsg', 'create', '--name', $nsgName, '--location', $AzureLocation, '--output', 'json') + $common)
            $created.nsg = $nsgName
            $nsgId = ($nsg | ConvertFrom-Json).NewNSG.id
            if (-not $nsgId) { throw 'Azure did not return an NSG ID.' }
            $priority = 100
            foreach ($cidr in $AllowedSourceCidr) {
                foreach ($port in $AllowedInboundPort) {
                    $null = Invoke-AzureVmCli -Arguments (@('network', 'nsg', 'rule', 'create', '--nsg-name', $nsgName, '--name', "allow-$priority", '--priority', "$priority", '--source-address-prefixes', $cidr, '--source-port-ranges', '*', '--destination-address-prefixes', '*', '--destination-port-ranges', "$port", '--access', 'Allow', '--protocol', 'Tcp', '--direction', 'Inbound', '--output', 'none') + $common)
                    $priority++
                }
            }
            $null = Invoke-AzureVmCli -Arguments (@('network', 'nsg', 'rule', 'create', '--nsg-name', $nsgName, '--name', 'deny-other-inbound', '--priority', '4096', '--source-address-prefixes', '*', '--source-port-ranges', '*', '--destination-address-prefixes', '*', '--destination-port-ranges', '*', '--access', 'Deny', '--protocol', '*', '--direction', 'Inbound', '--output', 'none') + $common)
            $nicArguments += @('--network-security-group', $nsgId)
        }
        $nic = Invoke-AzureVmCli -Arguments ($nicArguments + $common)
        $created.nic = $nicName
        $nicId = ($nic | ConvertFrom-Json).NewNIC.id
        if (-not $nicId) { throw 'Azure did not return a network interface ID.' }

        if ($EnablePublicIp) {
            $publicIp = Invoke-AzureVmCli -Arguments (@('network', 'public-ip', 'create', '--name', $publicIpName, '--location', $AzureLocation, '--allocation-method', 'Static', '--sku', 'Standard', '--version', 'IPv4', '--output', 'json') + $common)
            $created.publicIp = $publicIpName
            $publicIpId = ($publicIp | ConvertFrom-Json).publicIp.id
            if (-not $publicIpId) { throw 'Azure did not return a public IP ID.' }
            $null = Invoke-AzureVmCli -Arguments (@('network', 'nic', 'ip-config', 'update', '--nic-name', $nicName, '--name', 'ipconfig1', '--public-ip-address', $publicIpId, '--output', 'none') + $common)
        }

        # ARM receives the password as a secureString through a private file.
        # No password is passed in the Azure CLI process arguments or printed.
        $directory = New-AzureVmPrivateParameterDirectory
        $parameterFile = Join-Path $directory 'parameters.json'
        $fileCreated = $false
        $stream = $null
        try {
            $parameters = @{
                '$schema' = 'https://schema.management.azure.com/schemas/2019-04-01/deploymentParameters.json#'
                contentVersion = '1.0.0.0'
                parameters = @{
                    location = @{ value = $AzureLocation }
                    vmName = @{ value = $VirtualMachineName }
                    adminUsername = @{ value = $AdminUsername }
                    adminPassword = @{ value = $AdminPassword }
                    imageId = @{ value = $imageId }
                    nicId = @{ value = $nicId }
                    osType = @{ value = $osType }
                }
            } | ConvertTo-Json -Depth 6 -Compress
            $stream = Open-AzureVmPrivateParameterFile -Path $parameterFile
            $fileCreated = $true
            $writer = [IO.StreamWriter]::new($stream, [Text.UTF8Encoding]::new($false))
            try { $writer.Write($parameters) }
            finally { $writer.Dispose() }
            $stream.Dispose()
            $stream = $null
            $deploymentStarted = $true
            $null = Invoke-AzureVmCli -Arguments (@('deployment', 'group', 'create', '--name', "runner-vm-$suffix", '--template-file', $script:AzureVmDeploymentTemplate, '--parameters', "@$parameterFile", '--output', 'none') + $common)
        }
        finally {
            if ($null -ne $stream) { $stream.Dispose() }
            if ($fileCreated) {
                Remove-Item -LiteralPath $parameterFile -Force -ErrorAction Stop
            }
            Remove-Item -LiteralPath $directory -Force -ErrorAction Stop
            $parameters = $null
        }
    }
    catch {
        if (-not $deploymentStarted) {
            # Delete only resources confirmed created by this invocation.
            foreach ($kind in @('nic', 'publicIp', 'nsg', 'vnet')) {
                if (-not $created[$kind]) { continue }
                $resourceType = if ($kind -eq 'publicIp') { 'public-ip' } else { $kind }
                try {
                    $null = Invoke-AzureVmCli -Arguments (@('network', $resourceType, 'delete', '--name', $created[$kind]) + $common)
                }
                catch { Write-Warning "Could not remove $resourceType '$($created[$kind])'." }
            }
        }
        else {
            Write-Warning "VM deployment may have partially completed. Inspect deployment 'runner-vm-$suffix' and network resources '$nicName', '$publicIpName', '$nsgName', '$vnetName' before cleanup."
        }
        throw
    }
    Write-Host "Created VM '$VirtualMachineName' in '$ResourceGroupName' with NIC '$nicName' and VNet '$vnetName'."
    if ($EnablePublicIp) { Write-Host "Public IP '$publicIpName' is restricted by NSG '$nsgName'." }
}
