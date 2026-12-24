using System.IO;
using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Threading;
using Ascent.Desktop;

internal static unsafe partial class Program
{
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
    private static extern bool SetDllDirectory(string path);

    [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
    private delegate void Observe(nint sink, nint device, nint target, nint data);
    [DllImport("gobject-2.0-0.dll", CallingConvention = CallingConvention.Cdecl)]
    private static extern uint g_signal_connect_data(nint sink, string name, Observe callback,
        nint data, nint destroy, uint flags);
    private static readonly Observe Observer = Sample;
    private static volatile uint _pixel;
    private static volatile string? _error;

    // Read the sink target after the production callback, before the swap.
    private static void Sample(nint sink, nint gstDevice, nint target, nint data)
    {
        nint device = 0, context = 0, resource = 0, staging = 0, texture = 0;
        try
        {
            ((delegate* unmanaged[Stdcall]<nint,nint*,void>)Slots(target)[3])(target, &device);
            ((delegate* unmanaged[Stdcall]<nint,nint*,void>)Slots(target)[7])(target, &resource);
            ((delegate* unmanaged[Stdcall]<nint,nint*,void>)Slots(device)[40])(device, &context);
            var iid = new Guid("6f15aaf2-d208-4e89-9ab4-489535d34f9c");
            Marshal.ThrowExceptionForHR(Marshal.QueryInterface(resource, ref iid, out texture));
            uint* desc = stackalloc uint[11];
            ((delegate* unmanaged[Stdcall]<nint,uint*,void>)Slots(texture)[10])(texture, desc);
            Check(desc[4] is 87 or 28, $"format {desc[4]}");
            desc[7] = 3; desc[8] = 0; desc[9] = 0x20000; desc[10] = 0;
            Marshal.ThrowExceptionForHR(((delegate* unmanaged[Stdcall]<nint,uint*,nint,nint*,int>)
                Slots(device)[5])(device, desc, 0, &staging));
            ((delegate* unmanaged[Stdcall]<nint,nint,nint,void>)Slots(context)[47])(context, staging, resource);
            nuint* map = stackalloc nuint[3];
            Marshal.ThrowExceptionForHR(((delegate* unmanaged[Stdcall]<nint,nint,uint,int,uint,nuint*,int>)
                Slots(context)[14])(context, staging, 0, 1, 0, map));
            try
            {
                byte* c = (byte*)map[0] + (uint)map[1]*(desc[1]/2) + 4*(desc[0]/2);
                int r = desc[4] == 87 ? 2 : 0;
                _pixel = (uint)(c[r] | c[1]<<8 | c[2-r]<<16);
            }
            finally { ((delegate* unmanaged[Stdcall]<nint,nint,uint,void>)Slots(context)[15])(context, staging, 0); }
        }
        catch (Exception ex) { _error = ex.Message; }
        finally
        {
            foreach (var item in new[] { staging, texture, resource, context, device })
                if (item != 0) Marshal.Release(item);
        }
    }

    private static void WaitFor(Func<bool> done, string message)
    {
        var started = System.Diagnostics.Stopwatch.StartNew();
        while (!done())
        {
            Check(started.ElapsedMilliseconds < 5000, $"{message}, last pixel {_pixel:X6}");
            Check(_error == null, _error ?? "");
            var frame = new DispatcherFrame();
            Dispatcher.CurrentDispatcher.BeginInvoke(DispatcherPriority.Background, new Action(() => frame.Continue = false));
            Dispatcher.PushFrame(frame);
            Thread.Sleep(10);
        }
    }

    private static void CheckPlayer(string gstRoot)
    {
        string root = Path.GetFullPath(gstRoot);
        string bin = Path.Combine(root, "bin");
        string plugins = Path.Combine(root, "lib", "gstreamer-1.0");
        using var scratch = new TempFiles();
        Check(SetDllDirectory(bin), "GStreamer directory");
        foreach (var key in new[] { "GST_PLUGIN_SYSTEM_PATH_1_0", "GST_PLUGIN_PATH_1_0", "GST_PLUGIN_SYSTEM_PATH", "GST_PLUGIN_PATH" })
            Environment.SetEnvironmentVariable(key, plugins);
        Environment.SetEnvironmentVariable("GST_REGISTRY_1_0", Path.Combine(scratch.PathName, "registry.bin"));
        Environment.SetEnvironmentVariable("GST_REGISTRY_FORK", "no");
        NativeLibrary.Load(Path.Combine(bin, "gstreamer-1.0-0.dll"));
        GstInterop.gst_init(0, 0);
        Check(GstInterop.HasElement("d3d11videosink"), "D3D11 sink missing");

        // Filesrc sends equal-size frames at a bounded rate. No RTSP, camera, or external footage.
        var file = Path.Combine(scratch.PathName, "solid.bgra");
        var data = new byte[16 * 16 * 4 * 1000];
        for (int i = 0; i < data.Length; i += 4)
        {
            data[i] = 16; data[i + 1] = 32; data[i + 2] = 64; data[i + 3] = 255;
        }
        File.WriteAllBytes(file, data);
        var pipeline = $"filesrc location=\"{file.Replace('\\', '/')}\" blocksize=1024 " +
            "! video/x-raw,format=BGRA,width=16,height=16,framerate=30/1,pixel-aspect-ratio=1/1 " +
            "! identity sleep-time=33000 ! videoconvert ! d3d11videosink name=video-sink sync=false";
        var window = new VideoWindow { Width = 440, Height = 320, WindowStartupLocation = WindowStartupLocation.CenterScreen };
        window.StatusChanged += status => Console.WriteLine($"{status.State} {status.Error} {status.Detail}");
        window.Show();
        try
        {
            GstVideoController? player = null;
            var controls = new NightControls(scratch.PathName);
            string? latest = null;
            window.NightStateChanged += () => latest = controls.Snapshot(window);
            string? Start()
            {
                var result = window.StartPlayback((controller, handle) =>
                {
                    player = controller;
                    return controller.StartPipeline(pipeline, handle);
                }, controls.Next);
                if (result != null) return result;
                var preview = player!.Preview!;
                var field = typeof(NightPreview).GetField("_sink",
                    System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.NonPublic);
                var sink = (nint)field!.GetValue(preview)!;
                _pixel = uint.MaxValue;
                Check(sink != 0 && g_signal_connect_data(sink, "present", Observer, 0, 0, 1) != 0,
                    preview.Failure ?? "No present observer");
                return null;
            }
            var problem = Start();
            Check(problem is null, problem ?? "");
            var session = player!.Preview!;
            foreach (var (mode, value) in new (NightMode, uint)[]
                { (NightMode.Off, 0x102040), (NightMode.Normal, 0x1c3054), (NightMode.Strong, 0x2a4268),
                  (NightMode.Monochrome, 0x4a4a4a), (NightMode.Off, 0x102040) })
            {
                if (mode == NightMode.Normal || mode == NightMode.Monochrome)
                    Check(controls.Change(window, mode.ToString(), false) == null, "Live change");
                else window.NightChoice.SelectedIndex = (int)mode;
                WaitFor(() => latest != null && latest.Contains($"\"mode\":\"{mode}\"") &&
                    latest.Contains("\"pending\":false"), "Player reply");
                WaitFor(() => session.Failure != null || session.Submitted == mode && _pixel == value,
                        $"No matching {mode} pixels");
                Check(session.Failure == null && player.Preview == session, session.Failure ?? "Session replaced");
                Console.WriteLine($"{mode}: {_pixel:X6}");
                if (mode == NightMode.Normal) window.Width += 24;
            }
            window.NightChoice.SelectedIndex = 2;
            WaitFor(() => session.Submitted == NightMode.Strong, "Re-enable");
            window.StopVideo();
            Check(!window.NightChoice.IsEnabled && player.Preview == null, "Stop");
            Check(Start() == null && player.Preview != session && window.NightChoice.SelectedIndex == 0, "Restart");
            WaitFor(() => _pixel == 0x102040, "Restart Off");
            Check(controls.Change(window, "Strong", true) == null && window.SelectedNight == NightMode.Off,
                "Changing the default must leave playback alone");
            window.StopVideo();
            Check(Start() == null && window.SelectedNight == NightMode.Strong, "Saved default");
            WaitFor(() => _pixel == 0x2a4268, "Restart Strong");
            Console.WriteLine("PASS synthetic Windows player");
        }
        finally { window.Close(); }
    }

    private sealed class TempFiles : IDisposable
    {
        public string PathName { get; } = Directory.CreateTempSubdirectory("night-preview-").FullName;
        public void Dispose() => Directory.Delete(PathName, true);
    }
}
