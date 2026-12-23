using System;
using System.ComponentModel;
using System.Runtime.InteropServices;

// Read-only HTTP.sys snapshots. Mutation is performed by the supported netsh
// command after the caller has checked that every policy value is expressible.
public static class IISExpressSslBinding
{
    [StructLayout(LayoutKind.Sequential)]
    private struct ApiVersion { public ushort Major, Minor; }
    [StructLayout(LayoutKind.Sequential)]
    private struct Key { public IntPtr Address; }
    [StructLayout(LayoutKind.Sequential)]
    private struct Query { public int Type; public Key Key; public uint Token; }
    [StructLayout(LayoutKind.Sequential)]
    private struct Param {
        public uint HashLength;
        public IntPtr Hash;
        public Guid AppId;
        public IntPtr Store;
        public uint CheckMode, Freshness, Timeout;
        public IntPtr CtlIdentifier, CtlStore;
        public uint Flags;
    }
    [StructLayout(LayoutKind.Sequential)]
    private struct Set { public Key Key; public Param Param; }
    [StructLayout(LayoutKind.Explicit, Size = 128)]
    private struct AddressStorage {
        [FieldOffset(0)] public ushort Family;
        [FieldOffset(2)] public ushort Port;
        [FieldOffset(8)] public long Alignment;
    }
    [StructLayout(LayoutKind.Sequential)]
    private struct ExtendedQuery {
        public int Type;
        public AddressStorage Address;
        public uint Token;
        public int ParamType;
    }

    public sealed class Snapshot {
        public string Hash { get; set; }
        public Guid AppId { get; set; }
        public string Store { get; set; }
        public uint CheckMode { get; set; }
        public uint Freshness { get; set; }
        public uint Timeout { get; set; }
        public string CtlIdentifier { get; set; }
        public string CtlStore { get; set; }
        public uint Flags { get; set; }
        public bool HasExtended { get; set; }

        public bool SamePolicy(Snapshot other) {
            return other != null && AppId == other.AppId && Store == other.Store &&
                CheckMode == other.CheckMode && Freshness == other.Freshness &&
                Timeout == other.Timeout && CtlIdentifier == other.CtlIdentifier &&
                CtlStore == other.CtlStore && Flags == other.Flags && HasExtended == other.HasExtended;
        }
        public bool SameRecord(Snapshot other) {
            return SamePolicy(other) && String.Equals(Hash, other.Hash, StringComparison.OrdinalIgnoreCase);
        }
    }

    [DllImport("httpapi.dll")]
    private static extern uint HttpInitialize(ApiVersion version, uint flags, IntPtr reserved);
    [DllImport("httpapi.dll")]
    private static extern uint HttpTerminate(uint flags, IntPtr reserved);
    [DllImport("httpapi.dll")]
    private static extern uint HttpQueryServiceConfiguration(IntPtr handle, int id, IntPtr input,
        uint inputLength, IntPtr output, uint outputLength, out uint returnLength, IntPtr overlapped);

    private static string Text(IntPtr p) { return p == IntPtr.Zero ? null : Marshal.PtrToStringUni(p); }
    private static bool Missing(uint code) { return code == 2 || code == 259 || code == 1168; }
    // HTTP_SSL_SERVICE_CONFIG_EX_PARAM_TYPE, including ExParamTypeCertConfig.
    private static readonly int[] ExtendedPolicyTypes = { 0, 1, 2, 3, 4, 5, 6 };
    private static void Error(uint code, string operation) {
        throw new Win32Exception((int)code, operation);
    }
    private static bool HasExtended(int port) {
        foreach (int type in ExtendedPolicyTypes) {
            ExtendedQuery q = new ExtendedQuery {
                Type = 0, Address = new AddressStorage {
                    Family = 2, Port = unchecked((ushort)((port >> 8) | ((port & 255) << 8)))
                }, Token = 0, ParamType = type
            };
            int size = Marshal.SizeOf(typeof(ExtendedQuery));
            IntPtr input = Marshal.AllocHGlobal(size);
            try {
                Marshal.StructureToPtr(q, input, false);
                uint length;
                uint code = HttpQueryServiceConfiguration(IntPtr.Zero, 8, input, (uint)size,
                    IntPtr.Zero, 0, out length, IntPtr.Zero);
                if (code == 122 || code == 234 || code == 0) return true;
                if (!Missing(code)) Error(code, "Cannot inspect extended SSL policy");
            } finally { Marshal.FreeHGlobal(input); }
        }
        return false;
    }

    public static Snapshot Read(int port) {
        if (port < 44300 || port > 44399) throw new ArgumentOutOfRangeException("port");
        uint code = HttpInitialize(new ApiVersion { Major = 2, Minor = 0 }, 2, IntPtr.Zero);
        if (code != 0) Error(code, "HttpInitialize");
        IntPtr address = IntPtr.Zero, input = IntPtr.Zero, output = IntPtr.Zero;
        try {
            byte[] socket = new byte[16];
            socket[0] = 2; socket[2] = (byte)(port >> 8); socket[3] = (byte)port;
            address = Marshal.AllocHGlobal(socket.Length);
            Marshal.Copy(socket, 0, address, socket.Length);
            Query q = new Query { Type = 0, Key = new Key { Address = address }, Token = 0 };
            int size = Marshal.SizeOf(typeof(Query));
            input = Marshal.AllocHGlobal(size);
            Marshal.StructureToPtr(q, input, false);
            uint length;
            code = HttpQueryServiceConfiguration(IntPtr.Zero, 1, input, (uint)size,
                IntPtr.Zero, 0, out length, IntPtr.Zero);
            if (Missing(code)) return null;
            if (code != 122 && code != 234) Error(code, "Cannot query SSL binding");
            if (length < Marshal.SizeOf(typeof(Set))) throw new InvalidOperationException("Invalid SSL binding size");
            output = Marshal.AllocHGlobal(checked((int)length));
            code = HttpQueryServiceConfiguration(IntPtr.Zero, 1, input, (uint)size,
                output, length, out length, IntPtr.Zero);
            if (code != 0) Error(code, "Cannot read SSL binding");
            Param p = ((Set)Marshal.PtrToStructure(output, typeof(Set))).Param;
            if (p.HashLength != 20 || p.Hash == IntPtr.Zero) throw new InvalidOperationException("Invalid SSL hash");
            byte[] hash = new byte[20];
            Marshal.Copy(p.Hash, hash, 0, hash.Length);
            return new Snapshot {
                Hash = BitConverter.ToString(hash).Replace("-", ""), AppId = p.AppId,
                Store = Text(p.Store) ?? "MY", CheckMode = p.CheckMode, Freshness = p.Freshness,
                Timeout = p.Timeout, CtlIdentifier = Text(p.CtlIdentifier), CtlStore = Text(p.CtlStore),
                Flags = p.Flags, HasExtended = HasExtended(port)
            };
        } finally {
            if (output != IntPtr.Zero) Marshal.FreeHGlobal(output);
            if (input != IntPtr.Zero) Marshal.FreeHGlobal(input);
            if (address != IntPtr.Zero) Marshal.FreeHGlobal(address);
            HttpTerminate(2, IntPtr.Zero);
        }
    }
}
