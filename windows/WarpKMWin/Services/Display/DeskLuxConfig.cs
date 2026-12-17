using System.IO;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Text.Json.Serialization;

namespace WarpKMWin.Services.Display;

public sealed class SwiftDisplayConfig
{
    public string Label { get; set; } = "External OLED Reference";
    public string EdidPrefix { get; set; } = "AUS32F4";
    public string FriendlyMatch { get; set; } = "PG32UCDP";
    public string MacName { get; set; } = "Swift";
    public double MaxSdrNits { get; set; } = 265;
    public double MinHdrSdrWhiteNits { get; set; } = 80;
    public double MaxHdrSdrWhiteNits { get; set; } = 480;
    public double HdrNitsScale { get; set; } = 1.0;
    public double HdrNitsOffset { get; set; } = 0.0;
    public List<double[]> SdrCurve { get; set; } = new()
    {
        new[] { 25.0, 0.0 },
        new[] { 60.0, 14.0 },
        new[] { 100.0, 30.0 },
        new[] { 140.0, 46.0 },
        new[] { 180.0, 64.0 },
        new[] { 220.0, 82.0 },
        new[] { 265.0, 100.0 }
    };

    [JsonExtensionData]
    public Dictionary<string, JsonElement>? ExtraFields { get; set; }
}

public sealed class LegionDisplayConfig
{
    public string Label { get; set; } = "Internal Laptop OLED";
    public string EdidPrefix { get; set; } = "SDC420B";
    public double MaxNits { get; set; } = 500;
    public double MinNits { get; set; } = 15;
    public int TrimOffset { get; set; } = 0;
    public bool KeepSdrWhiteAtBaseline { get; set; } = true;
    public List<double[]> WmiCurve { get; set; } = new()
    {
        new[] { 15.0, 5.0 },
        new[] { 40.0, 18.0 },
        new[] { 80.0, 32.0 },
        new[] { 100.0, 41.0 },
        new[] { 120.0, 44.0 },
        new[] { 160.0, 54.0 },
        new[] { 200.0, 62.0 },
        new[] { 240.0, 70.0 },
        new[] { 264.0, 75.0 },
        new[] { 320.0, 83.0 },
        new[] { 400.0, 92.0 },
        new[] { 500.0, 100.0 }
    };

    [JsonExtensionData]
    public Dictionary<string, JsonElement>? ExtraFields { get; set; }
}

public sealed class RetinaDisplayConfig
{
    public string Label { get; set; } = "MacBook XDR (Retina)";
    public string MacName { get; set; } = "Retina";
    public double MaxNits { get; set; } = 500;
    public double MinNits { get; set; } = 15;
    public double NitsScale { get; set; } = 1.205;
    public double NitsOffset { get; set; } = 0.0;

    [JsonExtensionData]
    public Dictionary<string, JsonElement>? ExtraFields { get; set; }
}

public sealed class DisplaysConfig
{
    public SwiftDisplayConfig Swift { get; set; } = new();
    public LegionDisplayConfig Legion { get; set; } = new();
    public RetinaDisplayConfig Retina { get; set; } = new();

    [JsonExtensionData]
    public Dictionary<string, JsonElement>? ExtraFields { get; set; }
}

public sealed class PeerEntryConfig
{
    public string Name { get; set; } = "";
    public string Os { get; set; } = "";
    public string Url { get; set; } = "";
    public string TailscaleIp { get; set; } = "";
    public bool Enabled { get; set; } = true;

    [JsonExtensionData]
    public Dictionary<string, JsonElement>? ExtraFields { get; set; }
}

public sealed class ScheduleEntryConfig
{
    public string Time { get; set; } = "08:00";
    public double Nits { get; set; } = 240;
    public string? Preset { get; set; }
    public string? Label { get; set; }

    [JsonExtensionData]
    public Dictionary<string, JsonElement>? ExtraFields { get; set; }
}

public sealed class ScheduleConfig
{
    public bool Enabled { get; set; } = false;
    public string Mode { get; set; } = "time_of_day";
    public List<ScheduleEntryConfig> Entries { get; set; } = new()
    {
        new() { Time = "07:30", Nits = 240, Preset = "match", Label = "Morning" },
        new() { Time = "18:30", Nits = 140, Preset = "evening", Label = "Evening" },
        new() { Time = "21:30", Nits = 90,  Preset = "night_oled", Label = "Night OLED" }
    };

    [JsonExtensionData]
    public Dictionary<string, JsonElement>? ExtraFields { get; set; }
}

public sealed record ConfigLoadStatus(bool Valid, string? Error, string? CorruptCopyPath);

/// <summary>
/// DeskLux v1.3.1 calibrated display configuration integrated into WARP.
/// Reads ~/.config/desk-brightness/config.json with fail-closed integrity and atomic writes.
/// </summary>
public sealed class DeskLuxConfig
{
    public const int CurrentSchemaVersion = 1;

    public int Version { get; set; } = CurrentSchemaVersion;
    public double TargetNits { get; set; } = 240;
    public bool LockToSwiftMax { get; set; } = false;
    public bool FollowLaptopKeys { get; set; } = true;
    public bool SyncPeer { get; set; } = true;
    public string PrimarySource { get; set; } = "auto";
    public string LocalName { get; set; } = "";
    public string PeerName { get; set; } = "";
    public string PeerUrl { get; set; } = "";
    public List<PeerEntryConfig> Peers { get; set; } = new();
    public string SonosIp { get; set; } = "";
    public string SonosInterface { get; set; } = "";
    public ScheduleConfig Schedule { get; set; } = new();

    public bool AgentMcpEnabled { get; set; } = true;
    public int AgentMcpPort { get; set; } = 18432;
    public string AgentRemoteToken { get; set; } = "";
    public bool AgentAllowRemote { get; set; } = false;
    public double AgentMinNits { get; set; } = 15;
    public double AgentMaxNits { get; set; } = 450;
    public bool AgentAllowDisplayPower { get; set; } = true;
    public bool AgentAllowLock { get; set; } = false;

    public List<double> NitsSteps { get; set; } = new() { 40, 60, 80, 100, 120, 145, 175, 205, 240, 265, 310, 370, 440, 500 };
    public Dictionary<string, double> Presets { get; set; } = new(StringComparer.OrdinalIgnoreCase)
    {
        ["night"] = 90,
        ["dim"] = 140,
        ["desk"] = 200,
        ["match"] = 240,
        ["bright"] = 265,
        ["max"] = 450
    };
    public DisplaysConfig Displays { get; set; } = new();

    [JsonExtensionData]
    public Dictionary<string, JsonElement>? ExtraFields { get; set; }

    [JsonIgnore]
    public string? LoadError { get; private set; }

    public static readonly Dictionary<string, double> BuiltInLightingPresets = new(StringComparer.OrdinalIgnoreCase)
    {
        ["darkroom"] = 40,
        ["night_oled"] = 90,
        ["evening"] = 140,
        ["studio"] = 200,
        ["match"] = 240,
        ["daylight"] = 265,
        ["max"] = 450
    };

    private static readonly JsonSerializerOptions JsonOpts = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.CamelCase,
        PropertyNameCaseInsensitive = true,
        WriteIndented = true,
        DefaultIgnoreCondition = JsonIgnoreCondition.WhenWritingNull
    };

    private static readonly object StateLock = new();
    private static readonly object SaveLock = new();
    private static ConfigLoadStatus _lastStatus = new(true, null, null);

    public static ConfigLoadStatus LastLoadStatus
    {
        get { lock (StateLock) return _lastStatus; }
    }

    public static string ConfigDir
    {
        get
        {
            string? custom = Environment.GetEnvironmentVariable("DESKLUX_CONFIG_PATH");
            if (!string.IsNullOrWhiteSpace(custom))
            {
                string? dir = Path.GetDirectoryName(custom);
                if (!string.IsNullOrWhiteSpace(dir)) return dir;
            }
            return Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.UserProfile),
                ".config", "desk-brightness");
        }
    }

    public static string ConfigPath
    {
        get
        {
            string? custom = Environment.GetEnvironmentVariable("DESKLUX_CONFIG_PATH");
            if (!string.IsNullOrWhiteSpace(custom)) return custom;
            return Path.Combine(ConfigDir, "config.json");
        }
    }

    public static DeskLuxConfig Load()
    {
        string path = ConfigPath;
        if (!File.Exists(path))
        {
            var def = new DeskLuxConfig();
            def.EnsureValid();
            lock (StateLock) _lastStatus = new ConfigLoadStatus(true, null, null);
            return def;
        }

        try
        {
            byte[] raw = File.ReadAllBytes(path);
            ReadOnlySpan<byte> utf8 = raw;
            if (utf8.Length >= 3 && utf8[0] == 0xEF && utf8[1] == 0xBB && utf8[2] == 0xBF) utf8 = utf8[3..];
            var cfg = JsonSerializer.Deserialize<DeskLuxConfig>(utf8, JsonOpts) ?? new DeskLuxConfig();
            if (cfg.Version < 1) cfg.Version = 1;
            cfg.EnsureValid();
            lock (StateLock) _lastStatus = new ConfigLoadStatus(true, null, null);
            return cfg;
        }
        catch (Exception ex)
        {
            var fallback = new DeskLuxConfig
            {
                AgentMcpEnabled = false,
                AgentAllowDisplayPower = false,
                AgentAllowLock = false,
                AgentAllowRemote = false,
                LoadError = ex.Message
            };
            fallback.EnsureValid();
            lock (StateLock) _lastStatus = new ConfigLoadStatus(false, ex.Message, null);
            return fallback;
        }
    }

    public void EnsureValid()
    {
        Displays ??= new DisplaysConfig();
        Displays.Swift ??= new SwiftDisplayConfig();
        Displays.Legion ??= new LegionDisplayConfig();
        Displays.Retina ??= new RetinaDisplayConfig();
        Peers ??= new List<PeerEntryConfig>();
        Schedule ??= new ScheduleConfig();
        Schedule.Entries ??= new List<ScheduleEntryConfig>();
        ExtraFields?.Remove("effectiveMaxNits");
        PrimarySource = string.IsNullOrWhiteSpace(PrimarySource) ? "auto" : PrimarySource.Trim().ToLowerInvariant();
        if (AgentMcpPort < 1024 || AgentMcpPort > 65535) AgentMcpPort = 18432;
        AgentMinNits = Math.Clamp(AgentMinNits, 15.0, 500.0);
        AgentMaxNits = Math.Clamp(AgentMaxNits, AgentMinNits, 500.0);
        if (NitsSteps == null || NitsSteps.Count < 2)
            NitsSteps = new() { 40, 60, 80, 100, 120, 145, 175, 205, 240, 265, 310, 370, 440, 500 };
        NitsSteps.Sort();
        if (Presets == null || Presets.Count == 0)
        {
            Presets = new(StringComparer.OrdinalIgnoreCase)
            {
                ["night"] = 90, ["dim"] = 140, ["desk"] = 200,
                ["match"] = 240, ["bright"] = 265, ["max"] = 450
            };
        }
        if (Displays.Swift.SdrCurve == null || Displays.Swift.SdrCurve.Count < 2)
            Displays.Swift.SdrCurve = new SwiftDisplayConfig().SdrCurve;
        if (Displays.Legion.WmiCurve == null || Displays.Legion.WmiCurve.Count < 2)
            Displays.Legion.WmiCurve = new LegionDisplayConfig().WmiCurve;
    }

    public bool Save()
    {
        if (LoadError != null) return false;
        lock (SaveLock)
        {
            try
            {
                string path = ConfigPath;
                string dir = Path.GetDirectoryName(path) is { Length: > 0 } d ? d : ConfigDir;
                Directory.CreateDirectory(dir);
                byte[] data = System.Text.Encoding.UTF8.GetBytes(ToJson());
                string tmp = Path.Combine(dir, $"{Path.GetFileName(path)}.{Environment.ProcessId}.{Guid.NewGuid():N}.tmp");
                File.WriteAllBytes(tmp, data);
                File.Move(tmp, path, overwrite: true);
                lock (StateLock) _lastStatus = new ConfigLoadStatus(true, null, null);
                return true;
            }
            catch
            {
                return false;
            }
        }
    }

    public string ToJson() => JsonSerializer.Serialize(this, JsonOpts);

    public bool TryGetPreset(string? name, out double nits)
    {
        nits = 0;
        if (string.IsNullOrWhiteSpace(name)) return false;
        string clean = name.Trim();
        if (Presets.TryGetValue(clean, out nits)) return true;
        foreach (var kv in Presets)
        {
            if (kv.Key.Equals(clean, StringComparison.OrdinalIgnoreCase))
            {
                nits = kv.Value;
                return true;
            }
        }
        return BuiltInLightingPresets.TryGetValue(clean, out nits);
    }

    public string ResolveLocalHostName()
    {
        string? env = Environment.GetEnvironmentVariable("DESKLUX_LOCAL_NAME");
        if (!string.IsNullOrWhiteSpace(env)) return env.Trim();
        if (!string.IsNullOrWhiteSpace(LocalName)) return LocalName.Trim();
        try
        {
            string host = Environment.MachineName;
            if (!string.IsNullOrWhiteSpace(host)) return host.ToLowerInvariant();
        }
        catch { }
        return "desk-pc";
    }

    public (string Name, string? Url) ResolveMacPeerEndpoint()
    {
        string? envUrl = (Environment.GetEnvironmentVariable("WARP_PEER_URL") ?? Environment.GetEnvironmentVariable("DESKLUX_PEER_URL"))?.Trim().TrimEnd('/');
        string? envName = (Environment.GetEnvironmentVariable("WARP_PEER_NAME") ?? Environment.GetEnvironmentVariable("DESKLUX_PEER_NAME"))?.Trim();
        if (!string.IsNullOrWhiteSpace(envUrl))
            return (!string.IsNullOrWhiteSpace(envName) ? envName : "mac-peer", envUrl);

        var macEntry = Peers.FirstOrDefault(p =>
            p.Enabled && !string.IsNullOrWhiteSpace(p.Url) &&
            (p.Os.Equals("macos", StringComparison.OrdinalIgnoreCase) ||
             p.Os.Equals("darwin", StringComparison.OrdinalIgnoreCase)));
        if (macEntry != null)
            return (!string.IsNullOrWhiteSpace(macEntry.Name) ? macEntry.Name.Trim() : "mac-peer", macEntry.Url.Trim().TrimEnd('/'));

        if (!string.IsNullOrWhiteSpace(PeerUrl))
            return (!string.IsNullOrWhiteSpace(PeerName) ? PeerName.Trim() : "mac-peer", PeerUrl.Trim().TrimEnd('/'));

        var (meshName, meshUrl) = ReadMeshPeerByOs("darwin", PeerName);
        if (!string.IsNullOrWhiteSpace(meshUrl))
            return (meshName ?? "mac-peer", meshUrl);

        return (!string.IsNullOrWhiteSpace(PeerName) ? PeerName.Trim() : "mac-peer", null);
    }

    private static (string? Name, string? Url) ReadMeshPeerByOs(string targetOs, string? preferredName)
    {
        try
        {
            string home = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
            string peersPath = Path.Combine(home, ".config", "antigravity-mesh", "peers.json");
            if (!File.Exists(peersPath)) return (null, null);
            using var doc = JsonDocument.Parse(File.ReadAllText(peersPath));
            string selfName = doc.RootElement.TryGetProperty("self", out var selfEl) ? (selfEl.GetString() ?? "") : "";
            if (!doc.RootElement.TryGetProperty("peers", out var peersEl) || peersEl.ValueKind != JsonValueKind.Object)
                return (null, null);

            if (!string.IsNullOrWhiteSpace(preferredName) &&
                peersEl.TryGetProperty(preferredName, out var prefObj) &&
                prefObj.TryGetProperty("url", out var prefUrlEl))
            {
                string? u = prefUrlEl.GetString()?.Trim().TrimEnd('/');
                if (!string.IsNullOrEmpty(u)) return (preferredName, u);
            }

            foreach (var prop in peersEl.EnumerateObject())
            {
                if (prop.Name.Equals(selfName, StringComparison.OrdinalIgnoreCase)) continue;
                if (prop.Value.ValueKind != JsonValueKind.Object) continue;
                string osVal = prop.Value.TryGetProperty("os", out var osEl) ? (osEl.GetString() ?? "") : "";
                bool osMatch = osVal.Equals(targetOs, StringComparison.OrdinalIgnoreCase) ||
                               (targetOs == "darwin" && osVal.Equals("macos", StringComparison.OrdinalIgnoreCase));
                if (!osMatch) continue;
                if (prop.Value.TryGetProperty("url", out var urlEl))
                {
                    string? u = urlEl.GetString()?.Trim().TrimEnd('/');
                    if (!string.IsNullOrEmpty(u)) return (prop.Name, u);
                }
            }
        }
        catch { }
        return (null, null);
    }

    [JsonIgnore]
    public double EffectiveMaxNits => LockToSwiftMax ? Displays.Swift.MaxSdrNits : 500.0;

    public double ClampTargetNits(double nits) => Math.Clamp(Math.Round(nits), 15.0, EffectiveMaxNits);

    public static double InterpolateForward(List<double[]> curve, double nits)
    {
        var pts = curve.Where(p => p is { Length: >= 2 }).OrderBy(p => p[0]).ToList();
        if (pts.Count == 0) return 50;
        if (nits <= pts[0][0]) return pts[0][1];
        if (nits >= pts[^1][0]) return pts[^1][1];
        for (int i = 0; i < pts.Count - 1; i++)
        {
            double x0 = pts[i][0], y0 = pts[i][1];
            double x1 = pts[i + 1][0], y1 = pts[i + 1][1];
            if (nits >= x0 && nits <= x1)
            {
                double t = (x1 - x0) > 1e-6 ? (nits - x0) / (x1 - x0) : 0.0;
                return y0 + t * (y1 - y0);
            }
        }
        return pts[^1][1];
    }

    public static double InterpolateInverse(List<double[]> curve, double rawValue)
    {
        var pts = curve.Where(p => p is { Length: >= 2 }).OrderBy(p => p[1]).ToList();
        if (pts.Count == 0) return 200;
        if (rawValue <= pts[0][1]) return pts[0][0];
        if (rawValue >= pts[^1][1]) return pts[^1][0];
        for (int i = 0; i < pts.Count - 1; i++)
        {
            double x0 = pts[i][0], y0 = pts[i][1];
            double x1 = pts[i + 1][0], y1 = pts[i + 1][1];
            if (rawValue >= y0 && rawValue <= y1)
            {
                double t = (y1 - y0) > 1e-6 ? (rawValue - y0) / (y1 - y0) : 0.0;
                return x0 + t * (x1 - x0);
            }
        }
        return pts[^1][0];
    }

    public uint NitsToSwiftHdrSdrWhite(double targetNits)
    {
        var s = Displays.Swift;
        double adjusted = (targetNits * s.HdrNitsScale) + s.HdrNitsOffset;
        double clamped = Math.Clamp(adjusted, s.MinHdrSdrWhiteNits, s.MaxHdrSdrWhiteNits);
        uint raw = (uint)Math.Round((clamped * 1000.0 / 80.0) / 50.0) * 50u;
        return Math.Clamp(raw, 1000u, 6000u);
    }

    public double SwiftHdrSdrWhiteToNits(uint sdrWhiteLevel)
    {
        var s = Displays.Swift;
        double rawNits = sdrWhiteLevel * 80.0 / 1000.0;
        double scale = Math.Abs(s.HdrNitsScale) > 1e-4 ? s.HdrNitsScale : 1.0;
        return Math.Round((rawNits - s.HdrNitsOffset) / scale, 1);
    }

    public int NitsToSwiftSdrPercent(double targetNits)
    {
        double clamped = Math.Clamp(targetNits, 15.0, Displays.Swift.MaxSdrNits);
        return Math.Clamp((int)Math.Round(InterpolateForward(Displays.Swift.SdrCurve, clamped)), 0, 100);
    }

    public double SwiftSdrPercentToNits(double percent) =>
        Math.Round(InterpolateInverse(Displays.Swift.SdrCurve, Math.Clamp(percent, 0, 100)), 1);

    public int NitsToLegionWmi(double targetNits)
    {
        var l = Displays.Legion;
        double clamped = Math.Clamp(targetNits, l.MinNits, l.MaxNits);
        double raw = InterpolateForward(l.WmiCurve, clamped) + l.TrimOffset;
        return Math.Clamp((int)Math.Round(raw), 0, 100);
    }

    public double LegionWmiToNits(int wmiPercent)
    {
        var l = Displays.Legion;
        double adjusted = Math.Clamp(wmiPercent - l.TrimOffset, 0, 100);
        return Math.Round(InterpolateInverse(l.WmiCurve, adjusted), 1);
    }

    public double NitsToRetinaNits(double targetNits)
    {
        var r = Displays.Retina;
        double val = (targetNits * r.NitsScale) + r.NitsOffset;
        return Math.Round(Math.Clamp(val, r.MinNits, r.MaxNits), 1);
    }
}
