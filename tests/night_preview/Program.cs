using Ascent.Desktop;
using System.Runtime.InteropServices;

// Real D3D11 commands, in-memory software device. No network or receiver.
internal static unsafe partial class Program
{
    [DllImport("d3d11.dll")]
    private static extern int D3D11CreateDevice(nint adapter, int driver, nint module, uint flags,
        nint levels, uint count, uint version, out nint device, out uint level, out nint context);

    private static void** Slots(nint value) => *(void***)value;
    private static void Check(bool ok, string message)
    {
        if (!ok) throw new InvalidOperationException(message);
    }

    [STAThread]
    private static void Main(string[] args)
    {
        using var scratch = new TempFiles();
        var controls = new NightControls(scratch.PathName);
        Check(controls.Next == NightMode.Off, "Factory default");
        Check(controls.Change(null, "Strong", true) == null, "Save");
        controls = new NightControls(scratch.PathName);
        Check(controls.Default == NightMode.Strong && controls.Next == NightMode.Strong, "Reload");
        Check(controls.Change(null, "1", true) != null && controls.Change(null, "Bogus", false) != null,
            "Only named modes");
        Check(controls.Change(null, "Normal", false) == null && controls.Next == NightMode.Normal,
            "Stage next session");
        controls.Reset();
        Check(controls.Next == NightMode.Strong, "Reset");
        var path = System.IO.Path.Combine(scratch.PathName, "night-preview.txt");
        var blocked = new NightControls(path);
        Check(blocked.Change(null, "Normal", true) != null && blocked.Default == NightMode.Off, "Save failure");
        System.IO.File.WriteAllText(path, "bad mode");
        Check(new NightControls(scratch.PathName).Default == NightMode.Off, "Invalid preference");
        Console.WriteLine("PASS default, reload, staging, invalid modes and failed save");
        var code = NightRenderer.Shaders.Value.GetAwaiter().GetResult();
        using var renderer = new NightRenderer();
        for (int i = 0; i < 2; i++)
        {
            Marshal.ThrowExceptionForHR(D3D11CreateDevice(0, 5 /* WARP */, 0, 0, 0, 0, 7,
                out var device, out _, out var context));
            try
            {
                foreach (var mode in new[] {NightMode.Off, NightMode.Normal, NightMode.Strong,
                         NightMode.Monochrome, NightMode.Off})
                    Verify(device, context, renderer, code, mode, 87, 256);
                Verify(device, context, renderer, code, NightMode.Normal, 28, 97);
                Verify(device, context, renderer, code, NightMode.Strong, 24, 64);
            }
            finally { Marshal.Release(context); Marshal.Release(device); }
        }
        Console.WriteLine("PASS D3D11 WARP pixel readback, modes, resize, unsupported format and device change");
        if (args.Length == 1) CheckPlayer(args[0]);
    }

    private static void Verify(nint device, nint context, NightRenderer renderer, byte[][] code,
        NightMode mode, uint format, uint width)
    {
        // Row 0 is a grayscale ramp. Row 1 exercises independently varying channels.
        byte* pixels = stackalloc byte[checked((int)width * 8)];
        for (int i = 0; i < width * 2; i++)
        {
            pixels[4*i] = (byte)i;
            pixels[4*i+1] = (byte)(i < width ? i : 255-i);
            pixels[4*i+2] = (byte)(i < width ? i : 3*i);
            pixels[4*i+3] = (byte)(255-i);
        }
        uint* desc = stackalloc uint[] { width, 2, 1, 1, format, 1, 0, 0, 32, 0, 0 };
        nuint* initial = stackalloc nuint[] { (nuint)pixels, width*4, 0 };
        var create = (delegate* unmanaged[Stdcall]<nint, uint*, nuint*, nint*, int>)Slots(device)[5];
        nint tex = 0, target = 0, staging = 0;
        try
        {
            Marshal.ThrowExceptionForHR(create(device, desc, initial, &tex));
            Marshal.ThrowExceptionForHR(((delegate* unmanaged[Stdcall]<nint,nint,nint,nint*,int>)
                Slots(device)[9])(device, tex, 0, &target));
            bool rejected = false;
            try { renderer.Apply(target, mode, code); }
            catch (NotSupportedException) { rejected = true; }
            Check(rejected == (format == 24), "Incorrect format handling");
            desc[7] = 3; desc[8] = 0; desc[9] = 0x20000; // staging, CPU read
            Marshal.ThrowExceptionForHR(create(device, desc, null, &staging));
            ((delegate* unmanaged[Stdcall]<nint,nint,nint,void>)Slots(context)[47])(context, staging, tex);
            nuint* map = stackalloc nuint[3];
            Marshal.ThrowExceptionForHR(((delegate* unmanaged[Stdcall]<nint,nint,uint,int,uint,nuint*,int>)
                Slots(context)[14])(context, staging, 0, 1, 0, map));
            try
            {
                for (int y = 0; y < 2; y++)
                for (int x = 0; x < width; x++)
                {
                    var src = pixels + 4*(width*y + x);
                    var dst = (byte*)map[0] + (uint)map[1]*y + x*4;
                    for (int c = 0; c < 4; c++)
                    {
                        double value = src[c];
                        bool bypass = rejected || mode == NightMode.Off || c == 3;
                        if (!bypass)
                        {
                            if (mode == NightMode.Monochrome)
                                value = 0.0722*src[0] + 0.7152*src[1] + 0.2126*src[2];
                            value = Math.Round(255*Math.Pow(value/255, mode == NightMode.Normal ? 0.8 : 0.65));
                        }
                        Check(Math.Abs(dst[c] - value) <= (bypass ? 0 : 1),
                            $"{mode} format {format} ({x},{y}) channel {c}: {dst[c]} expected {value}");
                    }
                }
            }
            finally { ((delegate* unmanaged[Stdcall]<nint,nint,uint,void>)Slots(context)[15])(context, staging, 0); }
        }
        finally
        {
            if (staging != 0) Marshal.Release(staging);
            if (target != 0) Marshal.Release(target);
            if (tex != 0) Marshal.Release(tex);
        }
    }
}
