using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace WarpKMWin.Services.Room;

public sealed record HaConnectionConfig(string BaseUrl, string Token);

public sealed record WarpLightSnapshot(
    string EntityId,
    string FriendlyName,
    bool IsOn,
    bool IsAvailable,
    int BrightnessPct,
    int ColorTempKelvin,
    int MinKelvin,
    int MaxKelvin,
    string ColorMode,
    int[]? RgbColor)
{
    public string ShortName => FriendlyName
        .Replace("Bedroom Overhead ", "Overhead ", StringComparison.OrdinalIgnoreCase)
        .Replace(" Light", "", StringComparison.OrdinalIgnoreCase)
        .Trim();
}

public sealed record WarpPlugSnapshot(
    string EntityId,
    string Slug,
    string FriendlyName,
    bool IsOn,
    bool IsAvailable,
    bool SafetyLocked,
    double PowerWatts,
    double CurrentAmps,
    double VoltageVolts,
    double DailyEnergyKwh,
    bool DeviceInUse,
    string? BlueLedEntityId,
    int BlueLedBrightness)
{
    public string ShortName => FriendlyName.Replace("Kauf ", "", StringComparison.OrdinalIgnoreCase).Trim();
}

public sealed record WarpRoomStateSnapshot(
    bool Online,
    string BaseUrl,
    List<WarpLightSnapshot> Lights,
    List<WarpPlugSnapshot> Plugs,
    long ElapsedMs,
    string Error = "");

public sealed class RoomPrefs
{
    [JsonPropertyName("locked_plugs")]
    public HashSet<string> LockedPlugs { get; set; } = new(StringComparer.OrdinalIgnoreCase);

    [JsonPropertyName("utility_rate_per_kwh")]
    public double UtilityRatePerKwh { get; set; } = 0.115;

    [JsonPropertyName("circuit_limit_watts")]
    public double CircuitLimitWatts { get; set; } = 1800.0;

    [JsonPropertyName("night_blackout_plug_leds")]
    public bool NightBlackoutPlugLeds { get; set; } = true;
}

public sealed record WarpLightPreset(
    string Id,
    string Label,
    string Subtitle,
    int BrightnessPct,
    int? Kelvin,
    int[]? Rgb)
{
    public static readonly IReadOnlyList<WarpLightPreset> All = new[]
    {
        new WarpLightPreset("night",    "Night",    "1% · 2800K",   1,   2800, null),
        new WarpLightPreset("dim",      "Dim",      "10% · 2800K",  10,  2800, null),
        new WarpLightPreset("cozy",     "Cozy",     "45% · 2800K",  45,  2800, null),
        new WarpLightPreset("bright",   "Bright",   "100% · 2800K", 100, 2800, null),
        new WarpLightPreset("daylight", "Daylight", "100% · 5000K", 100, 5000, null),
        new WarpLightPreset("ember",    "Ember",    "15% · Amber",  15,  null, new[] { 255, 112, 20 })
    };

    public static WarpLightPreset? Find(string? id) =>
        string.IsNullOrWhiteSpace(id)
            ? null
            : All.FirstOrDefault(p => p.Id.Equals(id.Trim(), StringComparison.OrdinalIgnoreCase));
}

/// <summary>
/// Worker 3 — Isolated Room Pillar (`Room` Lights &amp; Plugs):
/// Clean Home Assistant REST client controlling smart bulbs (brightness, Kelvin, RGB, presets)
/// and smart plugs (power toggle, wattage telemetry, and locked_plugs safety-lock enforcement).
/// Reads credentials exclusively from HA_URL/HA_TOKEN, WarpConfig, or ~/.config/homelab/ha_creds.json.
/// </summary>
public sealed class WarpRoomClient : IDisposable
{
    private readonly HttpClient _http;
    private readonly object _lock = new();
    private HaConnectionConfig? _config;

    public string BaseUrl { get { lock (_lock) return _config?.BaseUrl ?? ""; } }
    public bool HasCredentials { get { lock (_lock) return _config != null && !string.IsNullOrWhiteSpace(_config.BaseUrl) && !string.IsNullOrWhiteSpace(_config.Token); } }

    public WarpRoomClient(WarpConfig? warpCfg = null)
    {
        _http = new HttpClient { Timeout = TimeSpan.FromSeconds(6) };
        ReloadConfig(warpCfg);
    }

    public static string PrefsPath =>
        Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), ".config", "homelab", "lights_prefs.json");

    public static RoomPrefs LoadPrefs()
    {
        try
        {
            if (File.Exists(PrefsPath))
            {
                var loaded = JsonSerializer.Deserialize<RoomPrefs>(File.ReadAllText(PrefsPath));
                if (loaded != null)
                {
                    loaded.LockedPlugs = new HashSet<string>(loaded.LockedPlugs ?? new(), StringComparer.OrdinalIgnoreCase);
                    return loaded;
                }
            }
        }
        catch { }
        return new RoomPrefs();
    }

    public static void SavePrefs(RoomPrefs prefs)
    {
        try
        {
            string? dir = Path.GetDirectoryName(PrefsPath);
            if (!string.IsNullOrWhiteSpace(dir)) Directory.CreateDirectory(dir);
            File.WriteAllText(PrefsPath, JsonSerializer.Serialize(prefs, new JsonSerializerOptions { WriteIndented = true }));
        }
        catch { }
    }

    public void ReloadConfig(WarpConfig? warpCfg = null)
    {
        string? url = Environment.GetEnvironmentVariable("HA_URL")?.Trim();
        string? tok = Environment.GetEnvironmentVariable("HA_TOKEN")?.Trim();

        if (warpCfg != null)
        {
            if (string.IsNullOrWhiteSpace(url) && !string.IsNullOrWhiteSpace(warpCfg.HaUrl)) url = warpCfg.HaUrl.Trim();
            if (string.IsNullOrWhiteSpace(tok) && !string.IsNullOrWhiteSpace(warpCfg.HaToken)) tok = warpCfg.HaToken.Trim();
        }

        if (string.IsNullOrWhiteSpace(url) || string.IsNullOrWhiteSpace(tok))
        {
            string path = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), ".config", "homelab", "ha_creds.json");
            if (File.Exists(path))
            {
                try
                {
                    using var doc = JsonDocument.Parse(File.ReadAllText(path));
                    var root = doc.RootElement;
                    if (string.IsNullOrWhiteSpace(url))
                        url = GetString(root, "url") ?? GetString(root, "base_url") ?? "";
                    if (string.IsNullOrWhiteSpace(tok))
                        tok = GetString(root, "long_lived_token") ?? GetString(root, "token") ?? GetString(root, "access_token") ?? "";
                }
                catch { }
            }
        }

        lock (_lock)
        {
            _config = (!string.IsNullOrWhiteSpace(url) && !string.IsNullOrWhiteSpace(tok))
                ? new HaConnectionConfig(url.TrimEnd('/'), tok.Trim())
                : null;
        }
    }

    private HttpRequestMessage CreateRequest(HttpMethod method, string relativePath, object? payload = null)
    {
        HaConnectionConfig? cfg;
        lock (_lock) cfg = _config;
        if (cfg == null)
        {
            ReloadConfig();
            lock (_lock) cfg = _config;
        }
        if (cfg == null || string.IsNullOrWhiteSpace(cfg.BaseUrl) || string.IsNullOrWhiteSpace(cfg.Token))
            throw new InvalidOperationException("Home Assistant credentials not configured (set HA_URL/HA_TOKEN or ~/.config/homelab/ha_creds.json).");

        var req = new HttpRequestMessage(method, $"{cfg.BaseUrl}{relativePath}");
        req.Headers.Authorization = new AuthenticationHeaderValue("Bearer", cfg.Token);
        req.Headers.Accept.Add(new MediaTypeWithQualityHeaderValue("application/json"));
        if (payload != null)
            req.Content = new StringContent(JsonSerializer.Serialize(payload), Encoding.UTF8, "application/json");
        return req;
    }

    public static int PctToRawBrightness(int pct)
    {
        if (pct <= 1) return 1;
        if (pct >= 100) return 255;
        return Math.Clamp((int)Math.Round(pct * 2.55), 1, 255);
    }

    public async Task<WarpRoomStateSnapshot> GetRoomStateAsync(CancellationToken ct = default)
    {
        var sw = Stopwatch.StartNew();
        var prefs = LoadPrefs();
        if (!HasCredentials)
            return new WarpRoomStateSnapshot(false, BaseUrl, new(), new(), 0, "Home Assistant credentials not configured");

        try
        {
            using var req = CreateRequest(HttpMethod.Get, "/api/states");
            using var resp = await _http.SendAsync(req, ct).ConfigureAwait(false);
            resp.EnsureSuccessStatusCode();
            string body = await resp.Content.ReadAsStringAsync(ct).ConfigureAwait(false);
            sw.Stop();

            var lights = new List<WarpLightSnapshot>();
            var plugs = new List<WarpPlugSnapshot>();
            using var doc = JsonDocument.Parse(body);
            if (doc.RootElement.ValueKind != JsonValueKind.Array)
                return new WarpRoomStateSnapshot(true, BaseUrl, lights, plugs, sw.ElapsedMilliseconds);

            var byId = new Dictionary<string, JsonElement>(StringComparer.OrdinalIgnoreCase);
            foreach (var el in doc.RootElement.EnumerateArray())
            {
                string eid = GetString(el, "entity_id") ?? "";
                if (!string.IsNullOrWhiteSpace(eid)) byId[eid] = el;
            }

            foreach (var (entityId, el) in byId)
            {
                if (!el.TryGetProperty("attributes", out var attrs) || attrs.ValueKind != JsonValueKind.Object) continue;
                string state = GetString(el, "state") ?? "unavailable";
                bool avail = !state.Equals("unavailable", StringComparison.OrdinalIgnoreCase) && !state.Equals("unknown", StringComparison.OrdinalIgnoreCase);
                bool isOn = state.Equals("on", StringComparison.OrdinalIgnoreCase);

                if (entityId.StartsWith("light.", StringComparison.OrdinalIgnoreCase))
                {
                    if (attrs.TryGetProperty("entity_id", out var grp) && grp.ValueKind == JsonValueKind.Array) continue;
                    string friendly = GetString(attrs, "friendly_name") ?? entityId[6..];
                    int minK = GetInt(attrs, "min_color_temp_kelvin", 2800);
                    int maxK = GetInt(attrs, "max_color_temp_kelvin", 6600);
                    int kelvin = GetInt(attrs, "color_temp_kelvin", minK);
                    string mode = GetString(attrs, "color_mode") ?? "color_temp";
                    int rawBri = GetInt(attrs, "brightness", isOn ? 255 : 0);
                    int pct = rawBri <= 0 ? 0 : (rawBri == 1 ? 1 : Math.Clamp((int)Math.Round(rawBri * 100.0 / 255.0), 1, 100));
                    int[]? rgb = null;
                    if (attrs.TryGetProperty("rgb_color", out var rgbEl) && rgbEl.ValueKind == JsonValueKind.Array && rgbEl.GetArrayLength() == 3)
                        rgb = new[] { rgbEl[0].GetInt32(), rgbEl[1].GetInt32(), rgbEl[2].GetInt32() };

                    lights.Add(new WarpLightSnapshot(entityId, friendly, isOn, avail, pct, kelvin, minK, maxK, mode, rgb));
                }
                else if (entityId.StartsWith("switch.", StringComparison.OrdinalIgnoreCase))
                {
                    string slug = entityId[7..];
                    string powerId = $"sensor.{slug}_power";
                    if (!byId.ContainsKey(powerId)) continue;
                    string friendly = GetString(attrs, "friendly_name") ?? slug;
                    double watts = Math.Max(0.0, ParseDoubleState(byId[powerId]));
                    if (watts < 0.05) watts = 0.0;
                    double amps = byId.TryGetValue($"sensor.{slug}_current", out var curEl) ? Math.Max(0.0, ParseDoubleState(curEl)) : 0.0;
                    double volts = byId.TryGetValue($"sensor.{slug}_voltage", out var voltEl) ? Math.Max(0.0, ParseDoubleState(voltEl)) : 0.0;
                    double kwh = byId.TryGetValue($"sensor.{slug}_total_daily_energy", out var kwhEl) ? Math.Max(0.0, ParseDoubleState(kwhEl)) : 0.0;
                    bool inUse = byId.TryGetValue($"binary_sensor.{slug}_device_in_use", out var useEl) &&
                                 string.Equals(GetString(useEl, "state"), "on", StringComparison.OrdinalIgnoreCase);
                    string blueLedId = $"number.{slug}_blue_led_brightness";
                    bool hasBlue = byId.TryGetValue(blueLedId, out var blueEl);
                    int blueBri = hasBlue ? Math.Clamp((int)Math.Round(ParseDoubleState(blueEl, 75.0)), 0, 100) : 75;
                    bool locked = prefs.LockedPlugs.Contains(entityId);

                    plugs.Add(new WarpPlugSnapshot(entityId, slug, friendly, isOn, avail, locked, watts, amps, volts, kwh, inUse, hasBlue ? blueLedId : null, blueBri));
                }
            }

            lights.Sort((a, b) => string.Compare(a.FriendlyName, b.FriendlyName, StringComparison.OrdinalIgnoreCase));
            plugs.Sort((a, b) => string.Compare(a.FriendlyName, b.FriendlyName, StringComparison.OrdinalIgnoreCase));
            return new WarpRoomStateSnapshot(true, BaseUrl, lights, plugs, sw.ElapsedMilliseconds);
        }
        catch (Exception ex)
        {
            sw.Stop();
            return new WarpRoomStateSnapshot(false, BaseUrl, new(), new(), sw.ElapsedMilliseconds, ex.Message);
        }
    }

    public async Task<(bool Ok, string Detail)> SetLightsAsync(
        IEnumerable<string> entityIds,
        bool turnOn,
        int? brightnessPct = null,
        int? kelvin = null,
        int[]? rgb = null,
        CancellationToken ct = default)
    {
        var ids = entityIds.Where(s => !string.IsNullOrWhiteSpace(s)).Distinct(StringComparer.OrdinalIgnoreCase).ToArray();
        if (ids.Length == 0) return (false, "no light entities specified");
        try
        {
            var payload = new Dictionary<string, object> { ["entity_id"] = ids };
            if (turnOn)
            {
                if (brightnessPct.HasValue) payload["brightness"] = PctToRawBrightness(brightnessPct.Value);
                if (rgb is { Length: 3 }) payload["rgb_color"] = rgb;
                else if (kelvin.HasValue) payload["color_temp_kelvin"] = Math.Clamp(kelvin.Value, 2200, 6600);
            }
            string svc = turnOn ? "/api/services/light/turn_on" : "/api/services/light/turn_off";
            using var req = CreateRequest(HttpMethod.Post, svc, payload);
            using var resp = await _http.SendAsync(req, ct).ConfigureAwait(false);
            resp.EnsureSuccessStatusCode();
            return (true, $"{ids.Length} light(s) -> {(turnOn ? "on" : "off")}");
        }
        catch (Exception ex)
        {
            return (false, ex.Message);
        }
    }

    /// <summary>
    /// Enforces safety-lock protection: refuses to turn off any smart plug listed in
    /// <see cref="RoomPrefs.LockedPlugs"/> unless explicitly unlocked first.
    /// </summary>
    public async Task<(bool Ok, string Detail)> SetPlugPowerAsync(string entityId, bool turnOn, CancellationToken ct = default)
    {
        if (string.IsNullOrWhiteSpace(entityId)) return (false, "missing entity_id");
        var prefs = LoadPrefs();
        if (!turnOn && prefs.LockedPlugs.Contains(entityId))
            return (false, $"safety_lock_blocked: {entityId} is locked against accidental power-off");

        try
        {
            string svc = turnOn ? "/api/services/switch/turn_on" : "/api/services/switch/turn_off";
            using var req = CreateRequest(HttpMethod.Post, svc, new { entity_id = entityId });
            using var resp = await _http.SendAsync(req, ct).ConfigureAwait(false);
            resp.EnsureSuccessStatusCode();
            return (true, $"{entityId} -> {(turnOn ? "on" : "off")}");
        }
        catch (Exception ex)
        {
            return (false, ex.Message);
        }
    }

    public bool SetPlugSafetyLock(string entityId, bool locked)
    {
        if (string.IsNullOrWhiteSpace(entityId)) return false;
        var prefs = LoadPrefs();
        if (locked) prefs.LockedPlugs.Add(entityId);
        else prefs.LockedPlugs.Remove(entityId);
        SavePrefs(prefs);
        return true;
    }

    public async Task<(bool Ok, string Detail)> SetPlugBlueLedsAsync(IEnumerable<string> blueLedIds, int value, CancellationToken ct = default)
    {
        var ids = blueLedIds.Where(s => !string.IsNullOrWhiteSpace(s)).Distinct(StringComparer.OrdinalIgnoreCase).ToArray();
        if (ids.Length == 0) return (true, "no plug LEDs");
        try
        {
            using var req = CreateRequest(HttpMethod.Post, "/api/services/number/set_value", new { entity_id = ids, value = Math.Clamp(value, 0, 100) });
            using var resp = await _http.SendAsync(req, ct).ConfigureAwait(false);
            resp.EnsureSuccessStatusCode();
            return (true, $"{ids.Length} plug LED(s) -> {value}%");
        }
        catch (Exception ex)
        {
            return (false, ex.Message);
        }
    }

    private static string? GetString(JsonElement obj, string prop) =>
        obj.ValueKind == JsonValueKind.Object && obj.TryGetProperty(prop, out var el) && el.ValueKind == JsonValueKind.String
            ? (string.IsNullOrWhiteSpace(el.GetString()) ? null : el.GetString())
            : null;

    private static int GetInt(JsonElement obj, string prop, int fallback)
    {
        if (obj.TryGetProperty(prop, out var el) && el.ValueKind == JsonValueKind.Number)
        {
            if (el.TryGetInt32(out int v)) return v;
            if (el.TryGetDouble(out double d)) return (int)Math.Round(d);
        }
        return fallback;
    }

    private static double ParseDoubleState(JsonElement obj, double fallback = 0.0)
    {
        string? s = GetString(obj, "state");
        return !string.IsNullOrWhiteSpace(s) && double.TryParse(s, NumberStyles.Float, CultureInfo.InvariantCulture, out double v) && !double.IsNaN(v) && !double.IsInfinity(v)
            ? v : fallback;
    }

    public void Dispose() => _http.Dispose();
}
