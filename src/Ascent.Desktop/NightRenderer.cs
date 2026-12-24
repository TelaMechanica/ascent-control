using System.Runtime.InteropServices;
using System.Text;

namespace Ascent.Desktop;

internal enum NightMode { Off, Normal, Strong, Monochrome }

/// <summary>One SDR display pass on the sink's D3D11 device. No receiver or decoder
/// access. Only the private input copy survives a present, never a swap-chain view.</summary>
internal sealed unsafe class NightRenderer : IDisposable
{
    // D3D11 SDK COM interfaces, including inherited slots (d3d11.h). The existing
    // desktop payload has no managed DirectX wrapper. Keep interop local to this pass.
    private static void** Slots(nint instance) => *(void***)instance;

    [StructLayout(LayoutKind.Sequential)]
    private struct TextureDesc
    {
        public uint Width, Height, Levels, ArraySize, Format, SampleCount, Quality;
        public uint Usage, BindFlags, CpuAccess, Misc;
    }

    private const string Vertex = """
        float4 main(uint id : SV_VertexID) : SV_Position {
            return float4(id == 1 ? 3 : -1, id == 2 ? -3 : 1, 0, 1);
        }
        """;

    private const string Pixel = """
        Texture2D<float4> image : register(t0);
        float4 main(float4 position : SV_Position) : SV_Target {
            float4 c = image.Load(int3(position.xy, 0));
        #ifdef MONO
            c.rgb = dot(c.rgb, float3(0.2126, 0.7152, 0.0722)).xxx;
        #endif
            return float4(pow(saturate(c.rgb), EXPONENT), c.a);
        }
        """;

    [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
    [DllImport("d3dcompiler_47.dll", ExactSpelling = true)]
    private static extern int D3DCompile(byte[] source, nuint size, nint name, nint defines,
        nint include, string entry, string target, uint flags, uint flags2, out nint code, out nint errors);

    private static byte[] Compile(string text, string profile)
    {
        var bytes = Encoding.ASCII.GetBytes(text);
        int result = D3DCompile(bytes, (nuint)bytes.Length, 0, 0, 0, "main", profile, 0, 0,
            out var blob, out var errors);
        try
        {
            Marshal.ThrowExceptionForHR(result);
            var data = ((delegate* unmanaged[Stdcall]<nint, byte*>)Slots(blob)[3])(blob);
            var size = ((delegate* unmanaged[Stdcall]<nint, nuint>)Slots(blob)[4])(blob);
            return new ReadOnlySpan<byte>(data, checked((int)size)).ToArray();
        }
        finally { Release(ref errors); Release(ref blob); }
    }

    // Compile once, off the render thread. An ordinary Off session never needs the compiler.
    internal static readonly Lazy<Task<byte[][]>> Shaders = new(() => Task.Run(() => new[]
    {
        Compile(Vertex, "vs_4_0"),
        Compile("#define EXPONENT 0.80\n" + Pixel, "ps_4_0"),
        Compile("#define EXPONENT 0.65\n" + Pixel, "ps_4_0"),
        Compile("#define MONO\n#define EXPONENT 0.65\n" + Pixel, "ps_4_0")
    }));

    private nint _device, _immediate, _deferred, _copy, _view;
    private readonly nint[] _shaders = new nint[4];
    private uint _width, _height, _format;

    private static void Release(ref nint value)
    {
        if (value == 0) return;
        Marshal.Release(value);
        value = 0;
    }

    public void Dispose()
    {
        Release(ref _view);
        Release(ref _copy);
        foreach (ref var shader in _shaders.AsSpan()) Release(ref shader);
        Release(ref _deferred);
        Release(ref _immediate);
        Release(ref _device);
    }

    private void Prepare(nint device, TextureDesc desc, byte[][] code)
    {
        if (device != _device)
        {
            Dispose();
            Marshal.AddRef(device);
            _device = device;
            var api = Slots(device);
            nint obj = 0;
            // GetImmediateContext, CreateDeferredContext.
            ((delegate* unmanaged[Stdcall]<nint, nint*, void>)api[40])(device, &obj);
            _immediate = obj;
            Marshal.ThrowExceptionForHR(((delegate* unmanaged[Stdcall]<nint, uint, nint*, int>)
                api[27])(device, 0, &obj));
            _deferred = obj;
            for (int i = 0; i < code.Length; i++)
            {
                // CreateVertexShader / CreatePixelShader.
                var create = (delegate* unmanaged[Stdcall]<nint, byte*, nuint, nint, nint*, int>)api[i == 0 ? 12 : 15];
                fixed (byte* bytes = code[i])
                    Marshal.ThrowExceptionForHR(create(device, bytes, (nuint)code[i].Length, 0, &obj));
                _shaders[i] = obj;
            }
        }
        if (_view != 0 && desc.Width == _width && desc.Height == _height && desc.Format == _format) return;
        Release(ref _view);
        Release(ref _copy);
        _width = desc.Width;
        _height = desc.Height;
        _format = desc.Format;
        desc.Usage = desc.Misc = desc.CpuAccess = 0;
        desc.BindFlags = 8; // D3D11_BIND_SHADER_RESOURCE
        nint texture = 0, view = 0;
        Marshal.ThrowExceptionForHR(((delegate* unmanaged[Stdcall]<nint, TextureDesc*, nint, nint*, int>)
            Slots(device)[5])(device, &desc, 0, &texture));
        _copy = texture;
        Marshal.ThrowExceptionForHR(((delegate* unmanaged[Stdcall]<nint, nint, nint, nint*, int>)
            Slots(device)[7])(device, _copy, 0, &view));
        _view = view;
    }

    internal void Apply(nint target, NightMode mode, byte[][] code)
    {
        if (mode == NightMode.Off) return;
        if (target == 0 || (uint)mode >= _shaders.Length) throw new ArgumentException();
        nint device = 0, resource = 0, texture = 0, commands = 0;
        try
        {
            // ID3D11RenderTargetView::GetDesc. Only single-plane 8-bit SDR.
            uint* view = stackalloc uint[5];
            ((delegate* unmanaged[Stdcall]<nint, uint*, void>)Slots(target)[8])(target, view);
            if (view[1] != 4 || view[0] is not (28 or 87)) throw new NotSupportedException();
            ((delegate* unmanaged[Stdcall]<nint, nint*, void>)Slots(target)[7])(target, &resource);
            ((delegate* unmanaged[Stdcall]<nint, nint*, void>)Slots(target)[3])(target, &device);
            TextureDesc desc;
            var iid = new Guid("6f15aaf2-d208-4e89-9ab4-489535d34f9c");
            Marshal.ThrowExceptionForHR(Marshal.QueryInterface(resource, ref iid, out texture));
            ((delegate* unmanaged[Stdcall]<nint, TextureDesc*, void>)Slots(texture)[10])(texture, &desc);
            if (desc.Format != view[0] || desc.Levels != 1 || desc.ArraySize != 1 || desc.SampleCount != 1)
                throw new NotSupportedException();
            Prepare(device, desc, code);

            // Record in an isolated context, then restore all of GStreamer's bindings.
            nint ctx = _deferred, input = _view;
            var api = Slots(ctx);
            float* viewport = stackalloc float[] { 0, 0, _width, _height, 0, 1 };
            var copy = (delegate* unmanaged[Stdcall]<nint, nint, nint, void>)api[47];
            var setTargets = (delegate* unmanaged[Stdcall]<nint, uint, nint*, nint, void>)api[33];
            var setViews = (delegate* unmanaged[Stdcall]<nint, uint, uint, nint*, void>)api[8];
            var setViewport = (delegate* unmanaged[Stdcall]<nint, uint, float*, void>)api[44];
            var topology = (delegate* unmanaged[Stdcall]<nint, uint, void>)api[24];
            var vs = (delegate* unmanaged[Stdcall]<nint, nint, nint, uint, void>)api[11];
            var ps = (delegate* unmanaged[Stdcall]<nint, nint, nint, uint, void>)api[9];
            var draw = (delegate* unmanaged[Stdcall]<nint, uint, uint, void>)api[13];
            copy(ctx, _copy, resource);
            setTargets(ctx, 1, &target, 0);
            setViews(ctx, 0, 1, &input);
            setViewport(ctx, 1, viewport);
            topology(ctx, 4); // TRIANGLELIST
            vs(ctx, _shaders[0], 0, 0);
            ps(ctx, _shaders[(int)mode], 0, 0);
            draw(ctx, 3, 0);
            Marshal.ThrowExceptionForHR(((delegate* unmanaged[Stdcall]<nint, int, nint*, int>)
                api[114])(ctx, 0, &commands)); // FinishCommandList
            ((delegate* unmanaged[Stdcall]<nint, nint, int, void>)Slots(_immediate)[58])
                (_immediate, commands, 1); // ExecuteCommandList, restore state
        }
        catch
        {
            Dispose();
            throw;
        }
        finally { Release(ref commands); Release(ref texture); Release(ref device); Release(ref resource); }
    }
}
