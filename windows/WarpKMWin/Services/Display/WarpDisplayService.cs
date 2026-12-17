using System.Diagnostics;

namespace WarpKMWin.Services.Display;

public sealed class WarpDisplayStatusSnapshot
{
    public string LocalHost { get; set; } = "";
    public string PeerHost { get; set; } = "";
    public double TargetNits { get; set; } = 240;
    public double EffectiveMaxNits { get; set; } = 500;
    public bool LockToSwiftMax { get; set; }
    public bool SyncPeer { get; set; } = true;
    public bool KeepAwakeGuardActive { get; set; }
    public string SwiftOwner { get; set; } = "none";
    public LocalDisplaysSnapshot Local { get; set; } = new();
    public MacDisplaysSnapshot Mac { get; set; } = new();
}

public sealed class WarpDisplayApplyResult
{
    public bool Ok { get; set; }
    public double TargetNits { get; set; }
    public bool SwiftOk { get; set; }
    public string SwiftDetail { get; set; } = "";
    public bool LegionOk { get; set; }
    public int LegionWmi { get; set; }
    public string LegionDetail { get; set; } = "";
    public bool MacOk { get; set; }
    public bool MacSkipped { get; set; }
    public int MacLatencyMs { get; set; }
    public string MacDetail { get; set; } = "";
    public int TotalMs { get; set; }
}

/// <summary>
/// Worker 3 Display Engine wrapper: serializes all DDC/CI, CCD, WMI, and peer display calls onto
/// a dedicated background semaphore/worker so slow I2C/WMI hardware calls can never contend with
/// Worker 1 (1 kHz Input) or Worker 2 (Audio).
/// </summary>
public sealed class WarpDisplayService : IDisposable
{
    private readonly SemaphoreSlim _workerGate = new(1, 1);
    public DeskLuxConfig Config { get; private set; }
    public WindowsDisplayEngine LocalEngine { get; }
    public PeerMacBridge MacBridge { get; }

    public WarpDisplayService()
    {
        Config = DeskLuxConfig.Load();
        LocalEngine = new WindowsDisplayEngine();
        MacBridge = new PeerMacBridge(Config);
    }

    public void ReloadConfig()
    {
        Config = DeskLuxConfig.Load();
        MacBridge.ReloadMeshCredentials(Config);
    }

    public async Task<WarpDisplayStatusSnapshot> GetStatusAsync(bool queryPeer = true, CancellationToken ct = default)
    {
        await _workerGate.WaitAsync(ct).ConfigureAwait(false);
        try
        {
            var localTask = Task.Run(() => LocalEngine.QuerySnapshot(Config, includeDdcForSdr: true), ct);
            var macTask = queryPeer
                ? MacBridge.GetMacStateAsync(Config, respectCooldown: true, ct: ct)
                : Task.FromResult(new MacDisplaysSnapshot { Online = false, Error = "skipped" });

            await Task.WhenAll(localTask, macTask).ConfigureAwait(false);
            var local = await localTask.ConfigureAwait(false);
            var mac = await macTask.ConfigureAwait(false);

            string localHost = Config.ResolveLocalHostName();
            string peerHost = MacBridge.PeerName;
            string swiftOwner = local.Swift != null ? localHost : (mac.SwiftPresentOnMac ? peerHost : "none");

            return new WarpDisplayStatusSnapshot
            {
                LocalHost = localHost,
                PeerHost = peerHost,
                TargetNits = Config.TargetNits,
                EffectiveMaxNits = Config.EffectiveMaxNits,
                LockToSwiftMax = Config.LockToSwiftMax,
                SyncPeer = Config.SyncPeer,
                KeepAwakeGuardActive = LocalEngine.KeepAwakeGuardActive,
                SwiftOwner = swiftOwner,
                Local = local,
                Mac = mac
            };
        }
        finally
        {
            _workerGate.Release();
        }
    }

    public async Task<WarpDisplayApplyResult> SetTargetNitsAsync(
        double requestedNits,
        bool includePeer = true,
        string? onlyDisplay = null,
        bool saveConfig = true,
        CancellationToken ct = default)
    {
        await _workerGate.WaitAsync(ct).ConfigureAwait(false);
        try
        {
            var sw = Stopwatch.StartNew();
            double targetNits = Config.ClampTargetNits(requestedNits);
            var res = new WarpDisplayApplyResult { TargetNits = targetNits };

            var localSnap = await Task.Run(() => LocalEngine.QuerySnapshot(Config, includeDdcForSdr: false), ct).ConfigureAwait(false);
            bool swiftIsLocal = localSnap.Swift != null;

            bool doSwift = string.IsNullOrEmpty(onlyDisplay) || onlyDisplay.Equals("swift", StringComparison.OrdinalIgnoreCase);
            bool doLegion = string.IsNullOrEmpty(onlyDisplay) || onlyDisplay.Equals("legion", StringComparison.OrdinalIgnoreCase);
            bool doRetina = string.IsNullOrEmpty(onlyDisplay) || onlyDisplay.Equals("retina", StringComparison.OrdinalIgnoreCase);

            var localWork = Task.Run(() =>
            {
                if (doSwift && swiftIsLocal && localSnap.Swift != null)
                {
                    var (ok, mode, detail) = LocalEngine.SetSwiftForNits(Config, targetNits, localSnap.Swift);
                    res.SwiftOk = ok;
                    res.SwiftDetail = $"{mode}: {detail}";
                }
                else if (!doSwift)
                {
                    res.SwiftOk = true;
                    res.SwiftDetail = "skipped";
                }

                if (doLegion && localSnap.Legion != null)
                {
                    var (ok, wmi, detail) = LocalEngine.SetLegionForNits(Config, targetNits, localSnap.Legion);
                    res.LegionOk = ok;
                    res.LegionWmi = wmi;
                    res.LegionDetail = detail;
                }
                else if (doLegion)
                {
                    res.LegionOk = false;
                    res.LegionDetail = "internal display not detected";
                }
                else
                {
                    res.LegionOk = true;
                    res.LegionDetail = "skipped";
                }
            }, ct);

            Task<(bool Ok, int LatencyMs, string Detail)>? macWork = null;
            if (includePeer && Config.SyncPeer && (doRetina || (doSwift && !swiftIsLocal)))
            {
                macWork = MacBridge.SetMacTargetNitsAsync(Config, targetNits, onlyDisplay, respectCooldown: false, ct);
            }
            else
            {
                res.MacSkipped = true;
                res.MacDetail = includePeer ? "peer sync disabled" : "local-only";
            }

            await localWork.ConfigureAwait(false);
            if (macWork != null)
            {
                var m = await macWork.ConfigureAwait(false);
                res.MacOk = m.Ok;
                res.MacLatencyMs = m.LatencyMs;
                res.MacDetail = m.Detail;
                if (doSwift && !swiftIsLocal)
                {
                    res.SwiftOk = m.Ok;
                    res.SwiftDetail = m.Detail;
                }
            }

            if (saveConfig && string.IsNullOrEmpty(onlyDisplay))
            {
                Config.TargetNits = targetNits;
                Config.Save();
            }

            sw.Stop();
            res.TotalMs = Math.Max(1, (int)sw.ElapsedMilliseconds);
            res.Ok = res.SwiftOk || res.LegionOk || res.MacOk;
            return res;
        }
        finally
        {
            _workerGate.Release();
        }
    }

    public async Task<(bool Ok, string Detail)> SetDisplaysPowerAsync(
        bool off,
        string scope = "all",
        bool keepAwake = true,
        bool dryRun = false,
        CancellationToken ct = default)
    {
        await _workerGate.WaitAsync(ct).ConfigureAwait(false);
        try
        {
            string norm = (scope ?? "all").Trim().ToLowerInvariant();
            if (norm is not ("all" or "local" or "peer")) norm = "all";
            bool doLocal = norm is "all" or "local";
            bool doPeer = (norm is "all" or "peer") && (norm == "peer" || Config.SyncPeer);

            var details = new List<string>();
            bool peerOk = true;
            if (doPeer && !dryRun && MacBridge.IsConfigured)
            {
                var pm = await MacBridge.SetMacDisplayPowerAsync(off, keepAwake, ct).ConfigureAwait(false);
                peerOk = pm.Ok;
                details.Add($"peer:{pm.Detail}");
            }
            else if (doPeer && dryRun)
            {
                details.Add("peer:dry-run");
            }

            bool localOk = true;
            if (doLocal)
            {
                localOk = off
                    ? LocalEngine.PowerOffLocalDisplays(keepAwake, dryRun)
                    : (dryRun || LocalEngine.WakeLocalDisplays());
                details.Add(localOk ? (off ? $"local:off(keep_awake={keepAwake})" : "local:wake") : "local:failed");
            }

            return (localOk || peerOk, string.Join(" · ", details));
        }
        finally
        {
            _workerGate.Release();
        }
    }

    public void Dispose()
    {
        LocalEngine.Dispose();
        _workerGate.Dispose();
    }
}
