using System.Windows;

namespace Ascent.Desktop;

/// <summary>
/// Hosts the RTSP video surface. One per application; reopened rather than
/// duplicated if the page asks for video again.
/// </summary>
public partial class VideoWindow : Window
{
    private readonly GstVideoController _controller = new();
    private readonly System.Windows.Threading.DispatcherTimer _nightTimer =
        new() { Interval = TimeSpan.FromMilliseconds(150) };
    private VideoSurface? _surface;
    private readonly BoundedLogWriter? _log;
    private long _generation;
    private string? _lastState, _lastCaps, _lastError, _lastDetail;
    internal event Action<VideoPlaybackStatus>? StatusChanged;

    internal event Action? NightStateChanged;
    internal bool HasPreview => _controller.Preview != null;
    internal NightMode SelectedNight => (NightMode)NightChoice.SelectedIndex;
    internal string? NightFailure => _controller.Preview?.Failure;
    internal bool NightPending => _controller.Preview is { Failure: null } p && p.Submitted != SelectedNight;
    private (bool Active, NightMode Mode, bool Pending, string? Failure) _reported;

    internal void SelectNight(NightMode mode)
    {
        if (NightChoice.IsEnabled && Enum.IsDefined(mode)) NightChoice.SelectedIndex = (int)mode;
    }

    private void ReportNight()
    {
        var current = (HasPreview, SelectedNight, NightPending, NightFailure);
        if (_reported == current) return;
        _reported = current;
        NightStateChanged?.Invoke();
    }

    public VideoWindow(BoundedLogWriter? log = null)
    {
        InitializeComponent();
        _log = log;
        _nightTimer.Tick += (_, _) => RefreshNightState();
        Closed += (_, _) => { _nightTimer.Stop(); Interlocked.Increment(ref _generation); _controller.Dispose(); };
        _controller.Changed += status =>
        {
            var generation = Interlocked.Read(ref _generation);
            Dispatcher.BeginInvoke(new Action(() =>
            {
                if (generation != Interlocked.Read(ref _generation)) return;
                if (_lastState != status.State || _lastCaps != status.DecodedCaps
                    || _lastError != status.Error || _lastDetail != status.Detail)
                {
                    _log?.WriteLine($"[video] state={status.State} sink_buffers={status.SinkBuffers} caps={status.DecodedCaps ?? "unknown"} error={VideoPlaybackOptions.LogDetail(status.Error)} detail={VideoPlaybackOptions.LogDetail(status.Detail)}");
                    _lastState = status.State; _lastCaps = status.DecodedCaps;
                    _lastError = status.Error; _lastDetail = status.Detail;
                }
                Status.Text = status.State switch
                {
                    "decoded-input" => "",
                    "waiting-for-frames" => "WAITING FOR DECODED VIDEO FRAMES…",
                    "frames-stale" => "VIDEO INPUT STALE — no new decoded frames",
                    "starting" => "STARTING VIDEO…",
                    "warning" => "VIDEO WARNING — " + status.Detail,
                    "source-timeout" => "RTCP TIMEOUT REPORTED — playback remains open",
                    _ => status.Error ?? "Waiting for video"
                };
                if (status.StopRequired)
                {
                    Interlocked.Increment(ref _generation);
                    _controller.Stop();
                    ResetNight();
                    ReportNight();
                }
                StatusChanged?.Invoke(status);
            }));
        };
    }

    private void ResetNight()
    {
        _nightTimer.Stop();
        NightChoice.IsEnabled = false;
        NightChoice.SelectedIndex = 0;
        NightState.Text = "Desktop only";
    }

    private void NightChanged(object sender, System.Windows.Controls.SelectionChangedEventArgs e)
    {
        if (NightChoice is not { IsEnabled: true, SelectedIndex: >= 0 }) return;
        _controller.Preview?.Select((NightMode)NightChoice.SelectedIndex);
        RefreshNightState();
    }

    private void RefreshNightState()
    {
        var preview = _controller.Preview;
        if (preview is null) { ResetNight(); ReportNight(); return; }
        if (preview.Failure is string failure)
        {
            ResetNight();
            NightState.Text = failure;
            ReportNight();
            _log?.WriteLine("[video] " + failure);
            return;
        }
        NightChoice.IsEnabled = true;
        NightState.Text = NightPending ? "Desktop only · Waiting for video…" : "Desktop only";
        ReportNight();
    }

    /// <summary>The pipeline this window would run, for the UI to display.</summary>
    public static string DescribePipeline(string rtspUri, int latencyMs = 20, string transport = "auto") =>
        GstVideoController.BuildDescription(rtspUri, latencyMs, transport: transport);

    /// <summary>Start the stream. Returns null on success or a reason to show.</summary>
    internal string? Play(string rtspUri, VideoPlaybackOptions? options = null, NightMode initial = NightMode.Off)
    {
        var reason = StartPlayback((controller, handle) => controller.Start(rtspUri, handle, options), initial);
        if (reason is null)
            _log?.WriteLine("[video] playback requested " + VideoPlaybackOptions.DisplayEndpoint(rtspUri)
                + $" transport={options?.Transport ?? "auto"} buffer_ms={options?.LatencyMs ?? 20}");
        return reason;
    }

    // Also exercised with a finite local source by the Windows desktop fixture.
    internal string? StartPlayback(Func<GstVideoController, IntPtr, string?> start, NightMode initial = NightMode.Off)
    {
        Interlocked.Increment(ref _generation);
        ResetNight();
        Status.Text = "STARTING VIDEO…";
        if (_surface is null)
        {
            try
            {
                _surface = new VideoSurface();
                Root.Children.Add(_surface);
            }
            catch (Exception ex)
            {
                _log?.WriteLine("[video] surface creation failed: " + ex);
                _surface = null;
                return ShowFailure("The native video surface could not be created.", ex.Message);
            }
        }

        // BuildWindowCore runs when the HwndHost is first arranged, so the handle may
        // not exist yet on the very first call. Force a layout pass rather than
        // guessing at a delay.
        _surface.UpdateLayout();
        var handle = _surface.SurfaceHandle;
        if (handle == IntPtr.Zero)
        {
            UpdateLayout();
            handle = _surface.SurfaceHandle;
        }

        var reason = start(_controller, handle);
        if (reason is not null)
        {
            _controller.Stop();
            _log?.WriteLine("[video] start failed: " + reason);
            return ShowFailure("Video could not start.", reason);
        }
        _nightTimer.Start();
        if (_controller.Preview is { Failure: null })
        {
            NightChoice.IsEnabled = true;
            SelectNight(initial);
        }
        RefreshNightState();
        return null;
    }

    public void StopVideo()
    {
        Interlocked.Increment(ref _generation);
        _controller.Stop();
        ResetNight();
        ReportNight();
        Status.Text = "VIDEO STOPPED.";
    }

    /// <summary>Anything the bus reported since the last check, or null.</summary>
    public string? PollError() => _controller.LastError;

    private string ShowFailure(string headline, string detail)
    {
        Status.Text = headline + "\n\n" + detail;
        if (_surface is not null)
        {
            Root.Children.Remove(_surface);
            _surface.Dispose();
            _surface = null;
        }
        return detail;
    }
}
