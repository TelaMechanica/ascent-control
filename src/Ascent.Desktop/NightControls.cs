using System.IO;
using System.Text.Json;

namespace Ascent.Desktop;

// Own the preference in the native host. The web UI has a different loopback
// port on each launch, and therefore cannot rely on a stable storage origin.
internal sealed class NightControls
{
    private readonly string _file;
    internal NightMode Default { get; private set; }
    internal NightMode Next { get; private set; }

    internal NightControls(string directory)
    {
        _file = Path.Combine(directory, "night-preview.txt");
        try
        {
            if (TryMode(File.ReadAllText(_file).Trim(), out var mode)) Default = mode;
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException) { }
        Next = Default;
    }

    private static bool TryMode(string? text, out NightMode mode) =>
        Enum.TryParse(text, out mode) && Enum.IsDefined(mode) && mode.ToString() == text;

    internal void Reset() => Next = Default;

    internal string? Change(VideoWindow? window, string? name, bool save)
    {
        if (!TryMode(name, out var mode)) return "Unknown night preview mode.";
        if (!save)
        {
            if (window?.HasPreview == true) window.SelectNight(mode);
            else Next = mode;
            return null;
        }

        var temp = _file + "." + Guid.NewGuid().ToString("N");
        try
        {
            Directory.CreateDirectory(Path.GetDirectoryName(_file)!);
            File.WriteAllText(temp, mode.ToString());
            File.Move(temp, _file, true);
            Default = Next = mode;
            return null;
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException)
        {
            try { File.Delete(temp); } catch (Exception cleanup) when (cleanup is IOException or UnauthorizedAccessException) { }
            return "Could not save the night preview default.";
        }
    }

    internal string Snapshot(VideoWindow? window, string? error = null, bool saving = false)
    {
        var active = window?.HasPreview == true;
        return JsonSerializer.Serialize(new
        {
            type = "videoNight",
            preferred = Default.ToString(),
            mode = (active ? window!.SelectedNight : Next).ToString(),
            active,
            failure = window?.NightFailure,
            pending = window?.NightPending == true,
            saving,
            error
        });
    }
}
