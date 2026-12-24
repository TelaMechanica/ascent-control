using System.Runtime.InteropServices;

namespace Ascent.Desktop;

/// <summary>One desktop playback session. The signal closure owns the renderer
/// through the final in-flight present, including redraws during resize.</summary>
internal sealed class NightPreview
{
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
    private delegate void Present(nint sink, nint device, nint target, nint data);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
    private delegate void Destroy(nint data, nint closure);

    private const string GObject = "gobject-2.0-0.dll";
    [DllImport(GObject, CallingConvention = CallingConvention.Cdecl)]
    private static extern uint g_signal_lookup(string name, nuint type);
    [DllImport(GObject, CallingConvention = CallingConvention.Cdecl)]
    private static extern uint g_signal_connect_data(nint sink, string name, Present callback,
        nint data, Destroy notify, uint flags);
    [DllImport(GObject, CallingConvention = CallingConvention.Cdecl)]
    private static extern void g_signal_handler_disconnect(nint sink, uint id);
    [DllImport("gstreamer-1.0-0.dll", CallingConvention = CallingConvention.Cdecl)]
    private static extern void gst_util_set_object_arg(nint element, string name, string value);

    private static readonly Present OnPresent = Render;
    private static readonly Destroy OnDestroy = DestroyRenderer;
    private readonly NightRenderer _renderer = new();
    private nint _sink;
    private uint _signal;
    private volatile bool _stopping;
    private volatile NightMode _requested;
    private volatile NightMode _submitted;
    private volatile string? _failure;
    internal NightMode Submitted => _submitted;
    internal string? Failure => _failure;

    // Connect while the sink is still NULL. GStreamer copies emit-present into
    // the window during setup. The caller owns a sink reference until Disconnect.
    internal void Attach(nint sink)
    {
        try
        {
            nuint type = (nuint)Marshal.ReadIntPtr(Marshal.ReadIntPtr(sink));
            if (g_signal_lookup("present", type) != 0)
            {
                gst_util_set_object_arg(sink, "emit-present", "true");
                var handle = GCHandle.Alloc(this);
                try
                {
                    _signal = g_signal_connect_data(sink, "present", OnPresent,
                        GCHandle.ToIntPtr(handle), OnDestroy, 0);
                    if (_signal != 0) { _sink = sink; return; }
                }
                finally { if (_signal == 0) handle.Free(); }
            }
        }
        catch (Exception) { /* An older runtime must still play normal video. */ }
        _failure = "Night mode unavailable on this video renderer.";
    }

    internal void Select(NightMode mode)
    {
        if (_stopping || _failure != null) return;
        if (mode != NightMode.Off) _ = NightRenderer.Shaders.Value;
        _requested = mode;
    }

    private static void Render(nint sink, nint device, nint target, nint data)
    {
        // GStreamer holds its D3D device lock. Never wait on the UI or on compilation.
        try
        {
            var preview = (NightPreview)GCHandle.FromIntPtr(data).Target!;
            if (preview._stopping || preview._failure != null) return;
            var mode = preview._requested;
            if (mode != NightMode.Off)
            {
                var shaders = NightRenderer.Shaders.Value;
                if (!shaders.IsCompleted) return;
                try { preview._renderer.Apply(target, mode, shaders.GetAwaiter().GetResult()); }
                catch (Exception error)
                {
                    preview._failure = error is NotSupportedException
                        ? "Night mode needs 8-bit SDR video."
                        : $"Night mode unavailable ({error.GetType().Name}).";
                    preview._submitted = NightMode.Off;
                    return;
                }
            }
            preview._submitted = mode;
        }
        catch (Exception) { /* Never unwind into GObject. */ }
    }

    internal void Disconnect()
    {
        _stopping = true;
        if (_signal != 0) g_signal_handler_disconnect(_sink, _signal);
        _signal = 0;
        _sink = 0;
    }

    private static void DestroyRenderer(nint data, nint closure)
    {
        try
        {
            var handle = GCHandle.FromIntPtr(data);
            try { ((NightPreview)handle.Target!)._renderer.Dispose(); }
            finally { handle.Free(); }
        }
        catch (Exception) { /* Native closure finalizer. */ }
    }
}
