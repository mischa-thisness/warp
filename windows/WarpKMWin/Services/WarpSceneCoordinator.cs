using System.Diagnostics;
using WarpKMWin.Services.Audio;
using WarpKMWin.Services.Display;
using WarpKMWin.Services.Room;

namespace WarpKMWin.Services;

public sealed record WarpSceneDefinition(
    string Id,
    string Label,
    string Description,
    double? DisplayNits,
    bool DisplaysOffKeepAwake,
    int? AudioVolume,
    bool? AudioMute,
    bool? AudioNightMode,
    bool? AudioSpeechEnhancement,
    string? AudioEqPreset,
    bool LightsOn,
    int? LightsBrightnessPct,
    int? LightsKelvin,
    int[]? LightsRgb,
    bool BlackoutPlugLeds);

public sealed class WarpSceneApplyReport
{
    public bool Ok { get; set; }
    public string Scene { get; set; } = "";
    public bool DryRun { get; set; }
    public string DisplayDetail { get; set; } = "";
    public bool DisplayOk { get; set; }
    public string AudioDetail { get; set; } = "";
    public bool AudioOk { get; set; }
    public string RoomDetail { get; set; } = "";
    public bool RoomOk { get; set; }
    public int TotalMs { get; set; }
}

/// <summary>
/// Atomic 1-Tap Whole-Room Scene Coordinator (`Focus`, `Cinema`, `Sleep`):
/// Fans out concurrently across Worker 2 (Sound) and Worker 3 (Displays + Room Lights &amp; Plugs)
/// while keeping Worker 1 (1 kHz Input KVM) completely untouched.
/// </summary>
public sealed class WarpSceneCoordinator
{
    public static readonly IReadOnlyList<WarpSceneDefinition> BuiltInScenes = new[]
    {
        new WarpSceneDefinition(
            Id: "focus",
            Label: "Focus",
            Description: "240 nits matched displays · Speech ON, Night OFF, 28% vol · Daylight 85% 4500K lights",
            DisplayNits: 240,
            DisplaysOffKeepAwake: false,
            AudioVolume: 28,
            AudioMute: false,
            AudioNightMode: false,
            AudioSpeechEnhancement: true,
            AudioEqPreset: "voice",
            LightsOn: true,
            LightsBrightnessPct: 85,
            LightsKelvin: 4500,
            LightsRgb: null,
            BlackoutPlugLeds: false),

        new WarpSceneDefinition(
            Id: "cinema",
            Label: "Cinema",
            Description: "140 nits OLED displays · Cinema EQ, Speech ON, 38% vol · Warm 12% amber ambient lights",
            DisplayNits: 140,
            DisplaysOffKeepAwake: false,
            AudioVolume: 38,
            AudioMute: false,
            AudioNightMode: false,
            AudioSpeechEnhancement: true,
            AudioEqPreset: "cinema",
            LightsOn: true,
            LightsBrightnessPct: 12,
            LightsKelvin: null,
            LightsRgb: new[] { 255, 112, 20 },
            BlackoutPlugLeds: true),

        new WarpSceneDefinition(
            Id: "sleep",
            Label: "Sleep",
            Description: "All displays off (keep-awake) · Sonos muted + Night Sound ON · All lights off & plug LEDs blacked out (locked plugs stay powered)",
            DisplayNits: null,
            DisplaysOffKeepAwake: true,
            AudioVolume: null,
            AudioMute: true,
            AudioNightMode: true,
            AudioSpeechEnhancement: false,
            AudioEqPreset: "night",
            LightsOn: false,
            LightsBrightnessPct: null,
            LightsKelvin: null,
            LightsRgb: null,
            BlackoutPlugLeds: true)
    };

    private readonly WarpDisplayService _display;
    private readonly WarpAudioEngine _audio;
    private readonly WarpRoomClient _room;

    public WarpSceneCoordinator(WarpDisplayService display, WarpAudioEngine audio, WarpRoomClient room)
    {
        _display = display;
        _audio = audio;
        _room = room;
    }

    public static WarpSceneDefinition? FindScene(string? id) =>
        string.IsNullOrWhiteSpace(id)
            ? null
            : BuiltInScenes.FirstOrDefault(s => s.Id.Equals(id.Trim(), StringComparison.OrdinalIgnoreCase));

    public async Task<WarpSceneApplyReport> ApplySceneAsync(string sceneId, bool dryRun = false, CancellationToken ct = default)
    {
        var sw = Stopwatch.StartNew();
        var scene = FindScene(sceneId);
        if (scene == null)
        {
            return new WarpSceneApplyReport
            {
                Ok = false,
                Scene = sceneId ?? "",
                DryRun = dryRun,
                DisplayDetail = "unknown_scene (expected focus|cinema|sleep)"
            };
        }

        if (dryRun)
        {
            sw.Stop();
            return new WarpSceneApplyReport
            {
                Ok = true,
                Scene = scene.Id,
                DryRun = true,
                DisplayOk = true,
                DisplayDetail = scene.DisplaysOffKeepAwake ? "dry-run: displays off (keep-awake)" : $"dry-run: {scene.DisplayNits:F0} nits",
                AudioOk = true,
                AudioDetail = $"dry-run: mute={scene.AudioMute}, vol={scene.AudioVolume}, preset={scene.AudioEqPreset}",
                RoomOk = true,
                RoomDetail = scene.LightsOn ? $"dry-run: lights on ({scene.LightsBrightnessPct}%)" : "dry-run: lights off + plug LEDs blackout",
                TotalMs = Math.Max(1, (int)sw.ElapsedMilliseconds)
            };
        }

        // Concurrent fan-out across Worker 2 (Audio) and Worker 3 (Display + Room)
        var dispTask = Task.Run(async () =>
        {
            try
            {
                if (scene.DisplaysOffKeepAwake)
                {
                    var (ok, detail) = await _display.SetDisplaysPowerAsync(off: true, scope: "all", keepAwake: true, dryRun: false, ct).ConfigureAwait(false);
                    return (ok, detail);
                }
                if (scene.DisplayNits.HasValue)
                {
                    var res = await _display.SetTargetNitsAsync(scene.DisplayNits.Value, includePeer: true, ct: ct).ConfigureAwait(false);
                    return (res.Ok, $"{res.TargetNits:F0} nits ({res.TotalMs}ms)");
                }
                return (true, "unchanged");
            }
            catch (Exception ex) { return (false, ex.Message); }
        }, ct);

        var audioTask = Task.Run(async () =>
        {
            try
            {
                if (string.IsNullOrWhiteSpace(_audio.SpeakerIp)) return (true, "skipped (sonos not configured)");
                var notes = new List<string>();
                bool ok = true;
                if (scene.AudioMute.HasValue)
                {
                    var m = await _audio.SetMuteAsync(scene.AudioMute.Value, ct).ConfigureAwait(false);
                    ok &= m.Ok;
                    notes.Add(m.Detail);
                }
                if (scene.AudioVolume.HasValue)
                {
                    var v = await _audio.SetVolumeAsync(scene.AudioVolume.Value, enforceAgentCap: true, ct).ConfigureAwait(false);
                    ok &= v.Ok;
                    notes.Add(v.Detail);
                }
                var md = await _audio.SetModesAsync(
                    nightMode: scene.AudioNightMode,
                    speechEnhancement: scene.AudioSpeechEnhancement,
                    eqPreset: scene.AudioEqPreset,
                    ct: ct).ConfigureAwait(false);
                ok &= md.Ok;
                notes.Add(md.Detail);
                return (ok, string.Join(" · ", notes));
            }
            catch (Exception ex) { return (false, ex.Message); }
        }, ct);

        var roomTask = Task.Run(async () =>
        {
            try
            {
                if (!_room.HasCredentials) return (true, "skipped (HA not configured)");
                var state = await _room.GetRoomStateAsync(ct).ConfigureAwait(false);
                if (!state.Online) return (false, state.Error);
                var lightIds = state.Lights.Where(l => l.IsAvailable).Select(l => l.EntityId).ToArray();
                var notes = new List<string>();
                bool ok = true;
                if (lightIds.Length > 0)
                {
                    var lr = await _room.SetLightsAsync(lightIds, scene.LightsOn, scene.LightsBrightnessPct, scene.LightsKelvin, scene.LightsRgb, ct).ConfigureAwait(false);
                    ok &= lr.Ok;
                    notes.Add(lr.Detail);
                }
                if (scene.BlackoutPlugLeds)
                {
                    var blueIds = state.Plugs.Where(p => !string.IsNullOrWhiteSpace(p.BlueLedEntityId)).Select(p => p.BlueLedEntityId!).ToArray();
                    if (blueIds.Length > 0)
                    {
                        var br = await _room.SetPlugBlueLedsAsync(blueIds, 0, ct).ConfigureAwait(false);
                        ok &= br.Ok;
                        notes.Add(br.Detail);
                    }
                }
                // Note: Safety-locked smart plugs are NEVER powered off by scenes.
                return (ok, notes.Count > 0 ? string.Join(" · ", notes) : "room unchanged");
            }
            catch (Exception ex) { return (false, ex.Message); }
        }, ct);

        await Task.WhenAll(dispTask, audioTask, roomTask).ConfigureAwait(false);
        var (dOk, dDet) = await dispTask.ConfigureAwait(false);
        var (aOk, aDet) = await audioTask.ConfigureAwait(false);
        var (rOk, rDet) = await roomTask.ConfigureAwait(false);
        sw.Stop();

        return new WarpSceneApplyReport
        {
            Ok = dOk || aOk || rOk,
            Scene = scene.Id,
            DryRun = false,
            DisplayOk = dOk,
            DisplayDetail = dDet,
            AudioOk = aOk,
            AudioDetail = aDet,
            RoomOk = rOk,
            RoomDetail = rDet,
            TotalMs = Math.Max(1, (int)sw.ElapsedMilliseconds)
        };
    }
}
