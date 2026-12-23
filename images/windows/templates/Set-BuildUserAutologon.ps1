param([switch] $Disable)
$ErrorActionPreference = 'Stop'

# Winlogon can read the password from an LSA private secret. Do not write it to
# the Winlogon registry key, where other local users may be able to read it.
Add-Type -TypeDefinition @'
using System;
using System.ComponentModel;
using System.Runtime.InteropServices;
public static class BuildUserLsa {
    [StructLayout(LayoutKind.Sequential)]
    private struct Attributes {
        public int Length;
        public IntPtr RootDirectory, ObjectName;
        public uint AttributesValue;
        public IntPtr SecurityDescriptor, SecurityQualityOfService;
    }
    [StructLayout(LayoutKind.Sequential)]
    private struct UnicodeString {
        public ushort Length, MaximumLength;
        public IntPtr Buffer;
    }
    [DllImport("advapi32.dll")] private static extern uint LsaOpenPolicy(
        IntPtr system, ref Attributes attributes, uint access, out IntPtr handle);
    [DllImport("advapi32.dll")] private static extern uint LsaStorePrivateData(
        IntPtr handle, ref UnicodeString key, ref UnicodeString data);
    [DllImport("advapi32.dll", EntryPoint="LsaStorePrivateData")] private static extern uint DeletePrivateData(
        IntPtr handle, ref UnicodeString key, IntPtr data);
    [DllImport("advapi32.dll")] private static extern uint LsaClose(IntPtr handle);
    [DllImport("advapi32.dll")] private static extern uint LsaNtStatusToWinError(uint status);
    private static UnicodeString Allocate(string value) {
        if (value.Length > 32766) throw new ArgumentException("Value is too long.");
        return new UnicodeString { Length = (ushort)(value.Length * 2),
            MaximumLength = (ushort)((value.Length + 1) * 2), Buffer = Marshal.StringToHGlobalUni(value) };
    }
    private static void Check(uint status) {
        if (status != 0) throw new Win32Exception((int)LsaNtStatusToWinError(status));
    }
    public static void Store(string password, bool remove) {
        var attributes = new Attributes();
        attributes.Length = Marshal.SizeOf(typeof(Attributes));
        IntPtr handle;
        Check(LsaOpenPolicy(IntPtr.Zero, ref attributes, 0x20, out handle));
        var key = new UnicodeString();
        var data = new UnicodeString();
        try {
            key = Allocate("DefaultPassword");
            if (remove) Check(DeletePrivateData(handle, ref key, IntPtr.Zero));
            else {
                data = Allocate(password);
                Check(LsaStorePrivateData(handle, ref key, ref data));
            }
        } finally {
            if (data.Buffer != IntPtr.Zero) Marshal.ZeroFreeGlobalAllocUnicode(data.Buffer);
            if (key.Buffer != IntPtr.Zero) Marshal.FreeHGlobal(key.Buffer);
            LsaClose(handle);
        }
    }
}
'@

$winlogon = 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon'
if ($Disable) {
    Remove-ItemProperty -Path $winlogon -Name AutoAdminLogon, DefaultPassword, DefaultUsername, DefaultDomainName -ErrorAction SilentlyContinue
    [BuildUserLsa]::Store('', $true)
    return
}
if ($env:BUILD_USER -notmatch '^[a-zA-Z][a-zA-Z0-9_-]{0,19}$' -or
    $env:BUILD_PASSWORD -notmatch '^[a-zA-Z0-9]{32,128}$') {
    throw 'A valid build user and a strong password are required.'
}
[BuildUserLsa]::Store($env:BUILD_PASSWORD, $false)
Remove-Item Env:\BUILD_PASSWORD
try {
    Remove-ItemProperty -Path $winlogon -Name DefaultPassword -ErrorAction SilentlyContinue
    New-ItemProperty -Path $winlogon -Name DefaultUserName -Value $env:BUILD_USER -PropertyType String -Force | Out-Null
    New-ItemProperty -Path $winlogon -Name DefaultDomainName -Value $env:COMPUTERNAME -PropertyType String -Force | Out-Null
    New-ItemProperty -Path $winlogon -Name AutoAdminLogon -Value '1' -PropertyType String -Force | Out-Null
} catch {
    [BuildUserLsa]::Store('', $true)
    throw 'Unable to configure temporary build logon.'
}
