namespace Ascent.Desktop;

// Native request eligibility only. No token, credential or widget API is exposed.
internal static class ServiceHostRequestPolicy
{
    internal static bool ShouldAttach(Uri? backend, object? trustedView, object? sender,
        string? pageUrl, string? requestUrl, string method, bool scriptRequest)
    {
        if (backend is null || trustedView is null || !ReferenceEquals(trustedView, sender) ||
            !scriptRequest || backend.Scheme != Uri.UriSchemeHttp || !backend.IsLoopback ||
            !Uri.TryCreate(pageUrl, UriKind.Absolute, out var page) ||
            !Uri.TryCreate(requestUrl, UriKind.Absolute, out var request)) return false;
        var origin = backend.GetLeftPart(UriPartial.Authority);
        if (backend.UserInfo.Length != 0 || page.UserInfo.Length != 0 || request.UserInfo.Length != 0 ||
            !string.Equals(page.GetLeftPart(UriPartial.Authority), origin, StringComparison.OrdinalIgnoreCase) ||
            !string.Equals(request.GetLeftPart(UriPartial.Authority), origin, StringComparison.OrdinalIgnoreCase) ||
            page.AbsolutePath is not ("/" or "/index.html")) return false;
        return (method, request.AbsolutePath) switch
        {
            ("POST", "/api/tracker/panel-control") => true,
            ("POST", "/api/front-panel/probe") => true,
            ("POST", "/api/front-panel/push") => true,
            ("POST", "/api/front-panel/status") => true,
            ("POST", "/api/tracker/aat-read") => true,
            ("POST", "/api/front-panel/factory") => true,
            ("POST", "/api/settings/ownship") => true,
            ("POST", "/api/settings/panel-costume") => true,
            ("POST", "/api/settings/panel-field") => true,
            ("POST", "/api/front-panel/build") => true,
            ("POST", "/api/settings/panel-button") => true,
            ("POST", "/api/front-panel/options") => true,
            ("POST", "/api/front-panel/stage-fields") => true,
            ("GET", "/api/acplus/fcc/status") => true,
            ("POST", "/api/acplus/fcc/apply") => true,
            ("GET", "/api/acplus/background/review") => true,
            ("POST", "/api/acplus/background/stage") => true,
            ("POST", "/api/wallpaper/prepare") => true,
            ("POST", "/api/fleet/aircraft-identity") => true,
            ("GET", "/api/vtx-recovery") => true,
            ("POST", "/api/vtx-recovery/action") => true,
            ("GET", "/api/widgets/packages/discover") => true,
            ("POST", "/api/widgets/packages/import") => true,
            ("POST", "/api/widgets/packages/simulation") => true,
            ("POST", "/api/widgets/packages/review-update") => true,
            ("POST", "/api/widgets/packages/approve-update") => true,
            ("GET", "/api/widgets/map-library") => true,
            ("POST", "/api/widgets/map-library") => true,
            ("GET", "/api/widgets/layout/map-status") => true,
            ("GET", "/api/widgets/layout/discovery") => true,
            ("POST", "/api/widgets/layout/apply") => true,
            ("POST", "/api/widgets/tracker/home") => true,
            ("POST", "/api/widgets/packages/load") => true,
            ("POST", "/api/widgets/packages/unload") => true,
            ("POST", "/api/widgets/packages/profile") => true,
            ("GET", "/api/widgets/local/catalog") => true,
            ("GET", "/api/widgets/manager") => true,
            ("GET", "/api/widgets/manager/status") => true,
            ("POST", "/api/widgets/manager/action") => true,
            ("POST", "/api/widgets/manager/repair") => true,
            ("POST", "/api/widgets/local/rescan") => true,
            ("POST", "/api/widgets/local/open-folder") => true,
            ("GET", "/api/service-mode/local/status") => true,
            ("POST", "/api/service-mode/local/enabled") => true,
            ("POST", "/api/service-mode/local/activate") => true,
            ("POST", "/api/service-mode/local/prepare") => true,
            ("POST", "/api/service-mode/local/credential") => true,
            ("POST", "/api/service-mode/local/restore-portable") => true,
            ("POST", "/api/service-mode/local/receiver/inspect") => true,
            ("POST", "/api/service-mode/local/receiver/verify") => true,
            _ => false
        };
    }
}
