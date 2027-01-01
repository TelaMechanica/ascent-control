using System.Diagnostics;
using System.Text.Json;
using Ascent.Desktop;

// Compare the two owned Windows publishes without launching the desktop or touching hardware.
if (args.Length == 3 && args[0] == "panel-publish-policy")
{
    var backend = new Uri("http://127.0.0.1:45678/");
    var view = new object();
    int cases = 0;
    foreach (var privateBuild in new[] { false, true })
    {
        var root = Path.GetFullPath(args[privateBuild ? 2 : 1]);
        if (File.ReadAllText(Path.Combine(root, "ascent_edition.txt")).Trim() != "acplus") return 2;
        var assembly = System.Reflection.Assembly.LoadFile(Path.Combine(root, "AscentControl.dll"));
        var method = assembly.GetType("Ascent.Desktop.ServiceHostRequestPolicy", true)!
            .GetMethod("ShouldAttach", System.Reflection.BindingFlags.NonPublic | System.Reflection.BindingFlags.Static)!;
        foreach (var path in new[] { "front-panel/probe", "front-panel/build", "front-panel/factory",
            "front-panel/push", "front-panel/status", "tracker/aat-read", "tracker/panel-control",
            "service-mode/local/activate", "service-mode/local/enabled" })
        {
            bool Expected(string page, string verb, object sender, bool script, bool expected)
            {
                ++cases;
                return (bool)method.Invoke(null, new object[] {backend, view, sender, page,
                    new Uri(backend, "/api/" + path).ToString(), verb, script})! == expected;
            }
            var home = backend.ToString();
            if (!Expected(home, "POST", view, true, privateBuild || path.StartsWith("service-mode/")) ||
                !Expected(home, "GET", view, true, false) ||
                !Expected(home, "POST", view, false, false) ||
                !Expected(home, "POST", new object(), true, false) ||
                !Expected("https://widget.invalid/", "POST", view, true, false)) return 1;
        }
    }
    Console.WriteLine(JsonSerializer.Serialize(new { passed = true, publish_policy_cases = cases }));
    return 0;
}

if (args.Length == 1 && args[0] == "token-policy")
{
    var backend = new Uri("http://127.0.0.1:45678/");
    var view = new object();
    var passed = new List<bool>();
    bool Check(string? page, string? target, string method = "GET", bool script = true, object? sender = null)
        => ServiceHostRequestPolicy.ShouldAttach(backend, view, sender ?? view, page, target, method, script);
    string Origin(string path) => new Uri(backend, path).ToString();
    foreach (var path in new[] { "status", "prepare", "credential", "receiver/inspect", "receiver/verify" })
    {
        var method = path == "status" ? "GET" : "POST";
        passed.Add(Check(Origin("/"), Origin("/api/service-mode/local/" + path), method));
        passed.Add(!Check(Origin("/"), Origin("/api/service-mode/local/" + path), method, false));
    }
    foreach (var entry in new[] {
        ("POST", "/api/tracker/panel-control"),
        ("POST", "/api/front-panel/probe"),
        ("POST", "/api/front-panel/push"),
        ("POST", "/api/front-panel/status"),
        ("POST", "/api/tracker/aat-read"),
        ("POST", "/api/front-panel/build"),
        ("POST", "/api/settings/panel-button"),
        ("POST", "/api/front-panel/options"),
        ("POST", "/api/front-panel/stage-fields"),
        ("POST", "/api/settings/ownship"),
        ("POST", "/api/settings/panel-costume"), ("POST", "/api/settings/panel-field"),
        ("POST", "/api/front-panel/factory"),
        ("GET", "/api/widgets/local/catalog"), ("POST", "/api/widgets/local/rescan"), ("POST", "/api/widgets/local/open-folder"),
        ("POST", "/api/fleet/aircraft-identity"),
        ("GET", "/api/widgets/packages/discover"), ("POST", "/api/widgets/packages/import"),
        ("POST", "/api/widgets/packages/review-update"),
        ("POST", "/api/widgets/packages/approve-update"),
        ("GET", "/api/widgets/manager"), ("GET", "/api/widgets/manager/status"),
        ("POST", "/api/widgets/manager/action"),
        ("POST", "/api/widgets/manager/repair"),
        ("GET", "/api/widgets/map-library"),
        ("POST", "/api/widgets/map-library"),
        ("GET", "/api/widgets/layout/map-status"),
        ("GET", "/api/widgets/layout/discovery"),
        ("POST", "/api/widgets/layout/apply"),
        ("POST", "/api/widgets/tracker/home"), ("POST", "/api/widgets/packages/profile"),
        ("POST", "/api/widgets/packages/simulation"),
        ("POST", "/api/widgets/packages/load"), ("POST", "/api/widgets/packages/unload"),
        ("GET", "/api/vtx-recovery"), ("POST", "/api/vtx-recovery/action"),
        ("POST", "/api/service-mode/local/enabled"),
        ("POST", "/api/service-mode/local/activate")
    })
    {
        passed.Add(Check(Origin("/"), Origin(entry.Item2), entry.Item1));
        passed.Add(!Check(Origin("/"), Origin(entry.Item2), entry.Item1, false));
        passed.Add(!Check("https://widget.invalid/", Origin(entry.Item2), entry.Item1));
        passed.Add(!Check(Origin("/"), Origin(entry.Item2), entry.Item1 == "GET" ? "POST" : "GET"));
        passed.Add(!Check(Origin("/widget/view"), Origin(entry.Item2), entry.Item1));
        passed.Add(!Check(Origin("/"), Origin(entry.Item2), entry.Item1, sender: new object()));
    }
    passed.Add(!Check(Origin("/"), Origin("/api/widgets/local/catalog/extra")));
    passed.Add(!Check(Origin("/"), Origin("/api/widgets/packages/discover/extra")));
    passed.Add(!Check(Origin("/"), Origin("/api/vtx-recovery/action/extra"), "POST"));
    passed.Add(!Check(Origin("/"), Origin("/api/service-mode/local/status"), sender: new object()));
    passed.Add(!Check("https://widget.invalid/", Origin("/api/service-mode/local/status")));
    passed.Add(!Check(Origin("/widget/view"), Origin("/api/service-mode/local/status")));
    passed.Add(!Check(Origin("/"), "https://widget.invalid/api/service-mode/local/status"));
    passed.Add(!Check(Origin("/"), "http://127.0.0.1:45679/api/service-mode/local/status"));
    passed.Add(!Check(Origin("/"), Origin("/api/app")));
    passed.Add(!Check(Origin("/"), Origin("/api/service-mode/local/unknown")));
    passed.Add(!Check(Origin("/"), Origin("/api/service-mode/local/status"), "POST"));
    passed.Add(!Check("not-a-url", Origin("/api/service-mode/local/status")));
    passed.Add(!Check(Origin("/"), "http://fixture-user@127.0.0.1:45678/api/service-mode/local/status"));
    passed.Add(Check(Origin("/index.html#settings"), Origin("/api/service-mode/local/status")));
    Console.WriteLine(JsonSerializer.Serialize(new { token_policy_cases = passed.Count,
        passed = passed.All(value => value), browser_frame_isolation_proven = false }));
    return passed.All(value => value) ? 0 : 1;
}

// Owned child fixture only. No Python, app launch, credentials or device access.
if (args.Length > 0 && args[0] == "-c")
{
    switch (Environment.GetEnvironmentVariable("ASCENT_TEST_PROBE_CHILD"))
    {
        case "valid": Console.WriteLine("3.12"); return 0;
        case "old": Console.WriteLine("3.9"); return 0;
        case "invalid": Console.WriteLine("synthetic-invalid-version"); return 0;
        case "stderr":
            for (var n = 0; n < 256; n++) Console.Error.Write(new string('x', 4096));
            Console.WriteLine("3.12"); return 0;
        case "stdout":
            for (var n = 0; n < 256; n++) Console.Write(new string('x', 4096));
            return 0;
        case "hang": Thread.Sleep(Timeout.Infinite); return 0;
        default: return 3;
    }
}
if (args.Length != 1) return 2;
var mode = args[0];
Environment.SetEnvironmentVariable("ASCENT_TEST_PROBE_CHILD", mode);
var watch = Stopwatch.StartNew();
var accepted = BackendHost.IsUsableInterpreter(Environment.ProcessPath!);
var expected = mode is "valid" or "stderr";
Console.WriteLine(JsonSerializer.Serialize(new { mode, accepted, milliseconds = watch.ElapsedMilliseconds,
    passed = accepted == expected && watch.Elapsed < TimeSpan.FromSeconds(7), hardware_access = false }));
return accepted == expected && watch.Elapsed < TimeSpan.FromSeconds(7) ? 0 : 1;
