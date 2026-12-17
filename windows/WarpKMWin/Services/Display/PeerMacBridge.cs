using System.Diagnostics;
using System.Globalization;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Text;
using System.Text.Json;

namespace WarpKMWin.Services.Display;

public sealed class MacDisplaysSnapshot
{
    public bool Online { get; set; }
    public int LatencyMs { get; set; }
    public string? Error { get; set; }
    public bool RetinaPresent { get; set; }
    public double? RetinaNits { get; set; }
    public double? RetinaBrightness01 { get; set; }
    public bool SwiftPresentOnMac { get; set; }
    public double? SwiftBrightness01 { get; set; }
    public bool SwiftHdrOnMac { get; set; }
}

/// <summary>
/// Keep-alive HTTPS client for a macOS Peer Mesh host (:8443/v1/exec) talking to BetterDisplay (:55777)
/// or WARP/DeskLux on macOS. Strictly bound to trusted https origins via <see cref="MeshTokenGuard"/>.
/// </summary>
public sealed class PeerMacBridge
{
    private static readonly HttpClient SharedHttp = new(new SocketsHttpHandler { AllowAutoRedirect = false })
    {
        Timeout = TimeSpan.FromMilliseconds(6000)
    };

    private static readonly HashSet<string> ValidDisplays = new(StringComparer.OrdinalIgnoreCase)
    {
        "swift", "retina", "legion"
    };

    private readonly object _lock = new();
    private string _peerName = "mac-peer";
    private string? _peerUrl;
    private string? _token;
    private string? _trustedOrigin;
    private bool _tokenWithheld;
    private DateTime _offlineCooldownUntilUtc = DateTime.MinValue;

    public PeerMacBridge(DeskLuxConfig? cfg = null)
    {
        ReloadMeshCredentials(cfg);
    }

    public string PeerName { get { lock (_lock) return _peerName; } }
    public string? PeerUrl { get { lock (_lock) return _peerUrl; } }
    public bool IsConfigured { get { lock (_lock) return !string.IsNullOrWhiteSpace(_peerUrl) && !string.IsNullOrWhiteSpace(_token); } }
    public bool TokenWithheld { get { lock (_lock) return _tokenWithheld; } }

    private string NotConfiguredDetail =>
        TokenWithheld ? MeshTokenGuard.UntrustedDetail : "Peer mesh credentials missing";

    public void ReloadMeshCredentials(DeskLuxConfig? cfg = null)
    {
        var effectiveCfg = cfg ?? DeskLuxConfig.Load();
        var (resolvedName, resolvedUrl) = effectiveCfg.ResolveMacPeerEndpoint();
        string? cleanUrl = string.IsNullOrWhiteSpace(resolvedUrl) ? null : resolvedUrl;
        string? origin = MeshTokenGuard.HttpsOrigin(cleanUrl);
        bool trusted = origin != null && MeshTokenGuard.LoadTrustedOrigins().Contains(origin);
        string? loadedToken = trusted ? MeshTokenGuard.LoadToken() : null;

        lock (_lock)
        {
            _peerName = string.IsNullOrWhiteSpace(resolvedName) ? "mac-peer" : resolvedName;
            _peerUrl = cleanUrl;
            _token = loadedToken;
            _trustedOrigin = trusted ? origin : null;
            _tokenWithheld = cleanUrl != null && !trusted;
        }
    }

    public void ClearOfflineCooldown() { lock (_lock) _offlineCooldownUntilUtc = DateTime.MinValue; }
    private bool IsInCooldown() { lock (_lock) return DateTime.UtcNow < _offlineCooldownUntilUtc; }
    private void SetCooldown(double seconds) { lock (_lock) _offlineCooldownUntilUtc = DateTime.UtcNow.AddSeconds(seconds); }

    private (string Name, string? Url, string? Token, string? TrustedOrigin) SnapshotCredentials()
    {
        lock (_lock) return (_peerName, _peerUrl, _token, _trustedOrigin);
    }

    private static string? SanitizeDisplay(string? display) =>
        !string.IsNullOrWhiteSpace(display) && ValidDisplays.Contains(display.Trim())
            ? display.Trim().ToLowerInvariant()
            : null;

    public async Task<MacDisplaysSnapshot> GetMacStateAsync(DeskLuxConfig cfg, bool respectCooldown = false, CancellationToken ct = default)
    {
        if (respectCooldown && IsInCooldown())
            return new MacDisplaysSnapshot { Online = false, Error = "Offline (cooldown)" };

        var sw = Stopwatch.StartNew();
        if (!IsConfigured)
            return new MacDisplaysSnapshot { Online = false, Error = NotConfiguredDetail };

        string rName = Uri.EscapeDataString(cfg.Displays.Retina.MacName);
        string sName = Uri.EscapeDataString(cfg.Displays.Swift.MacName);
        string cmd =
            $"rn=$(curl -sS --connect-timeout 0.4 --max-time 0.8 'http://127.0.0.1:55777/get?name={rName}&brightnessNits' 2>/dev/null | tr -d '\\r\\n'); " +
            $"rb=$(curl -sS --connect-timeout 0.4 --max-time 0.8 'http://127.0.0.1:55777/get?name={rName}&brightness' 2>/dev/null | tr -d '\\r\\n'); " +
            $"sb=$(curl -sS --connect-timeout 0.4 --max-time 0.8 'http://127.0.0.1:55777/get?name={sName}&brightness' 2>/dev/null | tr -d '\\r\\n'); " +
            $"sh=$(curl -sS --connect-timeout 0.4 --max-time 0.8 'http://127.0.0.1:55777/get?name={sName}&hdr' 2>/dev/null | tr -d '\\r\\n'); " +
            "printf 'RN=%s\\nRB=%s\\nSB=%s\\nSH=%s\\n' \"$rn\" \"$rb\" \"$sb\" \"$sh\"";

        var (ok, stdout, err) = await ExecPeerAsync(cmd, timeoutSec: 4, httpTimeoutMs: 2800, ct).ConfigureAwait(false);
        sw.Stop();

        if (!ok)
        {
            SetCooldown(4.0);
            return new MacDisplaysSnapshot { Online = false, LatencyMs = (int)sw.ElapsedMilliseconds, Error = err };
        }

        ClearOfflineCooldown();
        var snap = new MacDisplaysSnapshot { Online = true, LatencyMs = (int)sw.ElapsedMilliseconds };
        foreach (string line in stdout.Split('\n', StringSplitOptions.RemoveEmptyEntries))
        {
            int eq = line.IndexOf('=');
            if (eq <= 0) continue;
            string k = line[..eq].Trim();
            string v = line[(eq + 1)..].Trim();
            if (string.IsNullOrEmpty(v) || v.Contains("Failed", StringComparison.OrdinalIgnoreCase)) continue;

            if (k == "RN" && double.TryParse(v, NumberStyles.Float, CultureInfo.InvariantCulture, out double rn))
            {
                snap.RetinaPresent = true;
                snap.RetinaNits = Math.Round(rn, 1);
            }
            else if (k == "RB" && double.TryParse(v, NumberStyles.Float, CultureInfo.InvariantCulture, out double rb))
            {
                snap.RetinaPresent = true;
                snap.RetinaBrightness01 = Math.Round(rb, 4);
            }
            else if (k == "SB" && double.TryParse(v, NumberStyles.Float, CultureInfo.InvariantCulture, out double sb))
            {
                snap.SwiftPresentOnMac = true;
                snap.SwiftBrightness01 = Math.Round(sb, 4);
            }
            else if (k == "SH")
            {
                snap.SwiftHdrOnMac = v.Equals("on", StringComparison.OrdinalIgnoreCase) || v == "1" || v.Equals("true", StringComparison.OrdinalIgnoreCase);
            }
        }
        return snap;
    }

    public async Task<(bool Ok, int LatencyMs, string Detail)> SetMacTargetNitsAsync(
        DeskLuxConfig cfg,
        double targetNits,
        string? onlyDisplay = null,
        bool respectCooldown = false,
        CancellationToken ct = default)
    {
        string peerLabel = PeerName;
        if (respectCooldown && IsInCooldown())
            return (false, 0, $"{peerLabel} offline");

        var sw = Stopwatch.StartNew();
        if (!IsConfigured) return (false, 0, NotConfiguredDetail);

        int intNits = (int)Math.Round(targetNits);
        string? cleanDisp = SanitizeDisplay(onlyDisplay);
        string dispArg = cleanDisp != null ? $" --display {cleanDisp}" : "";
        string rName = Uri.EscapeDataString(cfg.Displays.Retina.MacName);
        string sName = Uri.EscapeDataString(cfg.Displays.Swift.MacName);
        string retStr = cfg.NitsToRetinaNits(targetNits).ToString("F1", CultureInfo.InvariantCulture);
        string sw01Str = (cfg.NitsToSwiftSdrPercent(targetNits) / 100.0).ToString("F3", CultureInfo.InvariantCulture);

        string fallbackCmd = cleanDisp == "swift"
            ? $"curl -sS --connect-timeout 0.4 --max-time 0.9 'http://127.0.0.1:55777/set?name={sName}&brightness={sw01Str}' >/dev/null 2>&1 && echo OK"
            : $"curl -sS --connect-timeout 0.4 --max-time 0.9 'http://127.0.0.1:55777/set?name={rName}&brightnessNits={retStr}' >/dev/null 2>&1 && echo OK";

        string cmd =
            "if [ -x /Applications/DeskLux.app/Contents/MacOS/DeskLux ]; then " +
            $"/Applications/DeskLux.app/Contents/MacOS/DeskLux set {intNits} --local{dispArg} --json >/dev/null 2>&1 && echo OK; " +
            $"else {fallbackCmd}; fi";

        var (ok, stdout, err) = await ExecPeerAsync(cmd, timeoutSec: 4, httpTimeoutMs: 2800, ct).ConfigureAwait(false);
        sw.Stop();
        bool success = ok && stdout.Contains("OK");
        if (success) ClearOfflineCooldown();
        else SetCooldown(4.0);
        return (success, (int)sw.ElapsedMilliseconds, success ? $"synced {intNits}n" : (string.IsNullOrWhiteSpace(err) ? $"{peerLabel} sync failed" : err));
    }

    public async Task<(bool Ok, string Detail)> SetMacDisplayPowerAsync(bool off, bool keepAwake = true, CancellationToken ct = default)
    {
        if (!IsConfigured) return (false, NotConfiguredDetail);
        string cmd = off
            ? (keepAwake
                ? "nohup caffeinate -i -t 28800 >/dev/null 2>&1 & pmset displaysleepnow && echo OK"
                : "pmset displaysleepnow && echo OK")
            : "caffeinate -u -t 2 && echo OK";
        var (ok, stdout, err) = await ExecPeerAsync(cmd, timeoutSec: 4, httpTimeoutMs: 3200, ct).ConfigureAwait(false);
        return (ok && stdout.Contains("OK"), ok && stdout.Contains("OK") ? (off ? "mac displays off" : "mac displays awake") : err);
    }

    private async Task<(bool Ok, string Stdout, string Error)> ExecPeerAsync(
        string command,
        int timeoutSec,
        int httpTimeoutMs,
        CancellationToken ct)
    {
        var (peerLabel, baseUrl, token, trustedOrigin) = SnapshotCredentials();
        if (string.IsNullOrWhiteSpace(baseUrl) || string.IsNullOrWhiteSpace(token))
            return (false, "", NotConfiguredDetail);

        try
        {
            using var req = new HttpRequestMessage(HttpMethod.Post, $"{baseUrl}/v1/exec");
            if (trustedOrigin == null || MeshTokenGuard.HttpsOrigin(req.RequestUri?.AbsoluteUri) != trustedOrigin)
                return (false, "", MeshTokenGuard.UntrustedDetail);
            req.Headers.Authorization = new AuthenticationHeaderValue("Bearer", token);
            req.Headers.Accept.Add(new MediaTypeWithQualityHeaderValue("application/json"));
            string payload = JsonSerializer.Serialize(new { command, shell = "bash", timeout = timeoutSec });
            req.Content = new StringContent(payload, Encoding.UTF8, "application/json");

            using var timeoutCts = CancellationTokenSource.CreateLinkedTokenSource(ct);
            timeoutCts.CancelAfter(httpTimeoutMs);
            using var resp = await SharedHttp.SendAsync(req, timeoutCts.Token).ConfigureAwait(false);
            string body = await resp.Content.ReadAsStringAsync(timeoutCts.Token).ConfigureAwait(false);
            if (!resp.IsSuccessStatusCode)
                return (false, "", $"HTTP {(int)resp.StatusCode}");

            using var doc = JsonDocument.Parse(body);
            bool ok = doc.RootElement.TryGetProperty("ok", out var okEl) && okEl.GetBoolean();
            string stdout = doc.RootElement.TryGetProperty("stdout", out var outEl) ? (outEl.GetString() ?? "") : "";
            string stderr = doc.RootElement.TryGetProperty("stderr", out var errEl) ? (errEl.GetString() ?? "") : "";
            return (ok, stdout, string.IsNullOrWhiteSpace(stderr) ? (ok ? "" : "peer exec failed") : stderr.Trim());
        }
        catch (TaskCanceledException)
        {
            return (false, "", $"{peerLabel} unreachable/timeout");
        }
        catch (Exception ex)
        {
            return (false, "", ex.Message);
        }
    }
}
