using System.Runtime.InteropServices;

namespace Ascent.Desktop;

internal static class UsbVideoDevices
{
    internal sealed record Input(string Name, string Path);

    private static readonly Guid SourceType = new("c60ac5fe-252a-478f-a0ef-bc8fa5f7cad3");
    private static readonly Guid VideoCapture = new("8ac3587a-4ae7-42d8-99e0-0a6013eef90f");
    private static readonly Guid FriendlyName = new("60d0e559-52f8-4fa2-bbce-acdb34a8ec01");
    private static readonly Guid SymbolicLink = new("58f0aad8-22bf-4f8a-bb3d-d2c4978c6e2f");

    [DllImport("mfplat.dll", ExactSpelling = true)]
    private static extern int MFStartup(uint version, uint flags);

    [DllImport("mfplat.dll", ExactSpelling = true)]
    private static extern int MFShutdown();

    [DllImport("mfplat.dll", ExactSpelling = true)]
    private static extern int MFCreateAttributes(out IntPtr attrs, uint capacity);

    [DllImport("mf.dll", ExactSpelling = true)]
    private static extern int MFEnumDeviceSources(IntPtr attrs, out IntPtr devices, out uint count);

    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int SetGuid(IntPtr self, in Guid key, in Guid value);

    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int GetAllocatedString(IntPtr self, in Guid key, out IntPtr value, out uint length);

    private static T AttributesMethod<T>(IntPtr self, int slot) where T : Delegate =>
        Marshal.GetDelegateForFunctionPointer<T>(Marshal.ReadIntPtr(Marshal.ReadIntPtr(self), slot * IntPtr.Size));

    private static string? ReadString(IntPtr device, in Guid key)
    {
        // IMFActivate derives from IMFAttributes. GetAllocatedString is vtable slot 13.
        var result = AttributesMethod<GetAllocatedString>(device, 13)(device, key, out var value, out _);
        try { return result < 0 ? null : Marshal.PtrToStringUni(value); }
        finally { Marshal.FreeCoTaskMem(value); }
    }

    internal static IReadOnlyList<Input> List()
    {
        const uint version = 0x00020070; // MF_VERSION
        Marshal.ThrowExceptionForHR(MFStartup(version, 0));
        IntPtr attrs = IntPtr.Zero, devices = IntPtr.Zero;
        uint count = 0;
        try
        {
            Marshal.ThrowExceptionForHR(MFCreateAttributes(out attrs, 1));
            // IMFAttributes::SetGUID is vtable slot 24.
            Marshal.ThrowExceptionForHR(AttributesMethod<SetGuid>(attrs, 24)(attrs, SourceType, VideoCapture));
            Marshal.ThrowExceptionForHR(MFEnumDeviceSources(attrs, out devices, out count));
            var inputs = new List<Input>();
            for (var i = 0; i < count; i++)
            {
                var device = Marshal.ReadIntPtr(devices, i * IntPtr.Size);
                var name = ReadString(device, FriendlyName);
                var path = ReadString(device, SymbolicLink);
                if (!string.IsNullOrWhiteSpace(name) && !string.IsNullOrWhiteSpace(path))
                    inputs.Add(new(name, path));
            }
            return inputs;
        }
        finally
        {
            for (var i = 0; i < count; i++)
                Marshal.Release(Marshal.ReadIntPtr(devices, i * IntPtr.Size));
            Marshal.FreeCoTaskMem(devices);
            if (attrs != IntPtr.Zero) Marshal.Release(attrs);
            MFShutdown();
        }
    }
}
