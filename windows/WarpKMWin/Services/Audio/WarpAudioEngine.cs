using System.Buffers.Binary;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.Json;

namespace WarpKMWin.Services.Audio;

public sealed record WarpEqPreset(
    string Id,
    string Name,
    int Bass,
    int Treble,
    int Height,
    bool Loudness,
    bool Night,
    bool Speech);

public sealed class WarpAudioStatusSnapshot
{
    public bool Online { get; set; }
    public string SpeakerIp { get; set; } = "";
    public string RoomName { get; set; } = "Beam";
    public string Firmware { get; set; } = "";
    public string Rincon { get; set; } = "";
    public string TransportState { get; set; } = "STOPPED";
    public string AudioInLabel { get; set; } = "Offline";
    public bool IsOpticalSource { get; set; }
    public int Volume { get; set; }
    public bool Muted { get; set; }
    public int Bass { get; set; }
    public int Treble { get; set; }
    public int HeightLevel { get; set; }
    public bool Loudness { get; set; }
    public bool NightMode { get; set; }
    public bool SpeechEnhancement { get; set; }
    public bool BlinkLinkListening { get; set; }
    public int BlinkAudioPort { get; set; } = WarpAudioEngine.BlinkAudioPort;
    public ulong BlinkPacketsRx { get; set; }
    public ulong BlinkPacketsTx { get; set; }
    public string DefaultMicName { get; set; } = "";
    public bool AudioGuardMicPinned { get; set; }
    public string Error { get; set; } = "";
}

/// <summary>
/// Worker 2 — Isolated Audio Pillar (`Sound`):
/// - Pure-stdlib Sonos Beam UPnP/SOAP `:1400` controller (volume, mute, EQ, Night Sound, Speech Enhancement, Optical SPDIF)
/// - `4ms` `BLNK` UDP `:18422` desk audio wire framing (16-byte header + 192 frames @ 48 kHz = 784 B)
/// - Pure Win32 CoreAudio COM `AudioGuard` hook pinning capture mic to non-BT Realtek mic (keeps A2DP stereo)
/// Strictly isolated on its own async semaphore and socket state — never shares locks with Input (`WH_MOUSE_LL`) or Display (DDC/CI I2C).
/// </summary>
public sealed class WarpAudioEngine : IDisposable
{
    public const int SonosUpnpPort = 1400;
    public const int BlinkAudioPort = 18422;
    public const int BlinkCtrlPort = 18423;
    public const int BlinkHeaderSize = 16;
    public const int BlinkSampleRate = 48000;
    public const int BlinkPacketFrames = 192; // 4.0 ms @ 48 kHz
    public const byte BlinkFlagPcm24 = 0x02;

    public static readonly IReadOnlyList<WarpEqPreset> EqPresets = new[]
    {
        new WarpEqPreset("flat",   "Flat",   0,  0,  0, true,  false, false),
        new WarpEqPreset("cinema", "Cinema", 4,  2,  3, true,  false, true),
        new WarpEqPreset("night",  "Night", -3,  1,  0, false, true,  true),
        new WarpEqPreset("music",  "Music",  3,  3,  1, true,  false, false),
        new WarpEqPreset("voice",  "Voice", -2,  2,  0, false, false, true)
    };

    private readonly SemaphoreSlim _audioGate = new(1, 1);
    private readonly object _cfgLock = new();
    private string _speakerIp = "";
    private string _rincon = "";
    private string _peerLinkIp = "";
    private int _agentMaxVolume = 50;
    private uint _txSeq;
    private long _blinkRx;
    private long _blinkTx;
    private bool _disposed;

    public WarpAudioEngine()
    {
        ReloadConfig();
    }

    public string SpeakerIp { get { lock (_cfgLock) return _speakerIp; } }
    public string Rincon { get { lock (_cfgLock) return _rincon; } }
    public int AgentMaxVolume { get { lock (_cfgLock) return _agentMaxVolume; } }

    public void ReloadConfig(WarpConfig? warpCfg = null)
    {
        string ip = "";
        string rincon = "";
        string peerIp = "";
        int maxVol = 50;

        if (warpCfg != null)
        {
            if (!string.IsNullOrWhiteSpace(warpCfg.SonosIp)) ip = warpCfg.SonosIp.Trim();
            if (!string.IsNullOrWhiteSpace(warpCfg.SonosRincon)) rincon = warpCfg.SonosRincon.Trim();
            if (!string.IsNullOrWhiteSpace(warpCfg.BeamLinkPeerIp)) peerIp = warpCfg.BeamLinkPeerIp.Trim();
            if (warpCfg.AgentMaxVolume is >= 5 and <= 100) maxVol = warpCfg.AgentMaxVolume;
        }

        string? envIp = Environment.GetEnvironmentVariable("WARP_SONOS_IP") ?? Environment.GetEnvironmentVariable("SONOS_BEAM_IP");
        if (!string.IsNullOrWhiteSpace(envIp)) ip = envIp.Trim();

        // Fallback to ~/.config/sonos-beam/config.json if present on host
        if (string.IsNullOrWhiteSpace(ip) || string.IsNullOrWhiteSpace(rincon))
        {
            try
            {
                string beamCfgPath = Path.Combine(
                    Environment.GetFolderPath(Environment.SpecialFolder.UserProfile),
                    ".config", "sonos-beam", "config.json");
                if (File.Exists(beamCfgPath))
                {
                    using var doc = JsonDocument.Parse(File.ReadAllText(beamCfgPath));
                    var root = doc.RootElement;
                    if (string.IsNullOrWhiteSpace(ip) && root.TryGetProperty("beam_ip", out var bip) && bip.ValueKind == JsonValueKind.String)
                        ip = (bip.GetString() ?? "").Trim();
                    if (string.IsNullOrWhiteSpace(rincon) && root.TryGetProperty("beam_rincon", out var br) && br.ValueKind == JsonValueKind.String)
                        rincon = (br.GetString() ?? "").Trim();
                    if (string.IsNullOrWhiteSpace(peerIp) && root.TryGetProperty("link_peer_ip", out var lp) && lp.ValueKind == JsonValueKind.String)
                        peerIp = (lp.GetString() ?? "").Trim();
                    if (root.TryGetProperty("agent_max_volume", out var mv) && mv.TryGetInt32(out int parsedMv) && parsedMv is >= 5 and <= 100)
                        maxVol = parsedMv;
                }
            }
            catch { }
        }

        lock (_cfgLock)
        {
            _speakerIp = ip;
            _rincon = rincon;
            _peerLinkIp = peerIp;
            _agentMaxVolume = maxVol;
        }
    }

    public static byte[] EncodeBlinkFrame(ReadOnlySpan<byte> pcmPayload, ushort frames, uint seq, uint sampleRate = BlinkSampleRate, byte flags = 0)
    {
        var pkt = new byte[BlinkHeaderSize + pcmPayload.Length];
        pkt[0] = (byte)'B';
        pkt[1] = (byte)'L';
        pkt[2] = (byte)'N';
        pkt[3] = (byte)'K';
        pkt[4] = 1; // version
        pkt[5] = flags;
        BinaryPrimitives.WriteUInt16LittleEndian(pkt.AsSpan(6, 2), frames);
        BinaryPrimitives.WriteUInt32LittleEndian(pkt.AsSpan(8, 4), seq);
        BinaryPrimitives.WriteUInt32LittleEndian(pkt.AsSpan(12, 4), sampleRate);
        if (!pcmPayload.IsEmpty)
            pcmPayload.CopyTo(pkt.AsSpan(BlinkHeaderSize));
        return pkt;
    }

    public static bool TryDecodeBlinkHeader(ReadOnlySpan<byte> pkt, out byte flags, out ushort frames, out uint seq, out uint sampleRate)
    {
        flags = 0; frames = 0; seq = 0; sampleRate = 0;
        if (pkt.Length < BlinkHeaderSize || pkt[0] != (byte)'B' || pkt[1] != (byte)'L' || pkt[2] != (byte)'N' || pkt[3] != (byte)'K' || pkt[4] != 1)
            return false;
        flags = pkt[5];
        frames = BinaryPrimitives.ReadUInt16LittleEndian(pkt.Slice(6, 2));
        seq = BinaryPrimitives.ReadUInt32LittleEndian(pkt.Slice(8, 4));
        sampleRate = BinaryPrimitives.ReadUInt32LittleEndian(pkt.Slice(12, 4));
        return true;
    }

    public bool SendBlinkProbeSilence(string? overridePeerIp = null)
    {
        string targetIp;
        lock (_cfgLock) targetIp = !string.IsNullOrWhiteSpace(overridePeerIp) ? overridePeerIp.Trim() : _peerLinkIp;
        if (string.IsNullOrWhiteSpace(targetIp) || !IPAddress.TryParse(targetIp, out var addr)) return false;
        try
        {
            uint seq = Interlocked.Increment(ref _txSeq);
            var silence = new byte[BlinkPacketFrames * 4]; // 4ms int16 stereo silence
            var pkt = EncodeBlinkFrame(silence, BlinkPacketFrames, seq, BlinkSampleRate, 0);
            using var s = new Socket(AddressFamily.InterNetwork, SocketType.Dgram, ProtocolType.Udp);
            s.SendTo(pkt, new IPEndPoint(addr, BlinkAudioPort));
            Interlocked.Increment(ref _blinkTx);
            return true;
        }
        catch
        {
            return false;
        }
    }

    public async Task<WarpAudioStatusSnapshot> GetStatusAsync(CancellationToken ct = default)
    {
        var (micName, micNonBt) = InspectDefaultCaptureMic();
        string ip = SpeakerIp;
        var snap = new WarpAudioStatusSnapshot
        {
            SpeakerIp = ip,
            Rincon = Rincon,
            BlinkPacketsRx = (ulong)Interlocked.Read(ref _blinkRx),
            BlinkPacketsTx = (ulong)Interlocked.Read(ref _blinkTx),
            DefaultMicName = micName,
            AudioGuardMicPinned = micNonBt
        };

        if (string.IsNullOrWhiteSpace(ip))
        {
            snap.Error = "Sonos speaker IP not configured (set SonosIp or ~/.config/sonos-beam/config.json)";
            return snap;
        }

        await _audioGate.WaitAsync(ct).ConfigureAwait(false);
        try
        {
            string zp = await SendHttpAsync(ip, "GET", "/status/zp", Array.Empty<(string, string)>(), null, 1800, ct).ConfigureAwait(false);
            if (string.IsNullOrWhiteSpace(zp) || !zp.Contains("<ZPSupportInfo", StringComparison.OrdinalIgnoreCase))
            {
                snap.Error = "Speaker did not return ZPSupportInfo";
                return snap;
            }

            snap.Online = true;
            snap.RoomName = XmlTag("ZoneName", zp) ?? snap.RoomName;
            snap.Firmware = XmlTag("SoftwareVersion", zp) ?? "";
            string? uid = XmlTag("LocalUID", zp);
            if (!string.IsNullOrWhiteSpace(uid))
            {
                lock (_cfgLock) _rincon = uid;
                snap.Rincon = uid;
            }
            if (int.TryParse(XmlTag("HTAudioInCode", zp), out int htCode))
                snap.AudioInLabel = DecodeHtAudioIn(htCode);

            async Task<string?> TrySoap(string path, string svc, string act, string body = "")
            {
                try { return await SoapAsync(ip, path, svc, act, body, 1800, ct).ConfigureAwait(false); }
                catch { return null; }
            }

            var tVol = TrySoap("/MediaRenderer/RenderingControl/Control", "RenderingControl", "GetVolume", "<InstanceID>0</InstanceID><Channel>Master</Channel>");
            var tMut = TrySoap("/MediaRenderer/RenderingControl/Control", "RenderingControl", "GetMute", "<InstanceID>0</InstanceID><Channel>Master</Channel>");
            var tTi  = TrySoap("/MediaRenderer/AVTransport/Control", "AVTransport", "GetTransportInfo", "<InstanceID>0</InstanceID>");
            var tMi  = TrySoap("/MediaRenderer/AVTransport/Control", "AVTransport", "GetMediaInfo", "<InstanceID>0</InstanceID>");
            var tBas = TrySoap("/MediaRenderer/RenderingControl/Control", "RenderingControl", "GetBass", "<InstanceID>0</InstanceID>");
            var tTrb = TrySoap("/MediaRenderer/RenderingControl/Control", "RenderingControl", "GetTreble", "<InstanceID>0</InstanceID>");
            var tLou = TrySoap("/MediaRenderer/RenderingControl/Control", "RenderingControl", "GetLoudness", "<InstanceID>0</InstanceID><Channel>Master</Channel>");
            var tNgt = TrySoap("/MediaRenderer/RenderingControl/Control", "RenderingControl", "GetEQ", "<InstanceID>0</InstanceID><EQType>NightMode</EQType>");
            var tSpc = TrySoap("/MediaRenderer/RenderingControl/Control", "RenderingControl", "GetEQ", "<InstanceID>0</InstanceID><EQType>DialogLevel</EQType>");
            var tHgt = TrySoap("/MediaRenderer/RenderingControl/Control", "RenderingControl", "GetEQ", "<InstanceID>0</InstanceID><EQType>HeightChannelLevel</EQType>");

            await Task.WhenAll(tVol, tMut, tTi, tMi, tBas, tTrb, tLou, tNgt, tSpc, tHgt).ConfigureAwait(false);

            if (tVol.Result != null && int.TryParse(XmlTag("CurrentVolume", tVol.Result), out int v)) snap.Volume = v;
            if (tMut.Result != null && XmlTag("CurrentMute", tMut.Result) is string m) snap.Muted = m == "1";
            if (tTi.Result != null && XmlTag("CurrentTransportState", tTi.Result) is string ts) snap.TransportState = ts;
            if (tMi.Result != null && XmlTag("CurrentURI", tMi.Result) is string uri)
                snap.IsOpticalSource = uri.StartsWith("x-sonos-htastream:", StringComparison.OrdinalIgnoreCase);
            if (tBas.Result != null && int.TryParse(XmlTag("CurrentBass", tBas.Result), out int b)) snap.Bass = b;
            if (tTrb.Result != null && int.TryParse(XmlTag("CurrentTreble", tTrb.Result), out int tr)) snap.Treble = tr;
            if (tLou.Result != null && XmlTag("CurrentLoudness", tLou.Result) is string lou) snap.Loudness = lou == "1";
            if (tNgt.Result != null && XmlTag("CurrentValue", tNgt.Result) is string ngt) snap.NightMode = ngt == "1";
            if (tSpc.Result != null && XmlTag("CurrentValue", tSpc.Result) is string spc) snap.SpeechEnhancement = spc == "1";
            if (tHgt.Result != null && int.TryParse(XmlTag("CurrentValue", tHgt.Result), out int h)) snap.HeightLevel = h;
            return snap;
        }
        catch (Exception ex)
        {
            snap.Error = ex.Message;
            return snap;
        }
        finally
        {
            _audioGate.Release();
        }
    }

    public async Task<(bool Ok, int Volume, string Detail)> SetVolumeAsync(int volume, bool enforceAgentCap = true, CancellationToken ct = default)
    {
        string ip = SpeakerIp;
        if (string.IsNullOrWhiteSpace(ip)) return (false, 0, "Sonos speaker IP not configured");
        int cap = enforceAgentCap ? AgentMaxVolume : 100;
        int clamped = Math.Clamp(volume, 0, Math.Clamp(cap, 5, 100));
        await _audioGate.WaitAsync(ct).ConfigureAwait(false);
        try
        {
            await SoapAsync(ip, "/MediaRenderer/RenderingControl/Control", "RenderingControl", "SetVolume",
                $"<InstanceID>0</InstanceID><Channel>Master</Channel><DesiredVolume>{clamped}</DesiredVolume>", 1800, ct).ConfigureAwait(false);
            return (true, clamped, $"volume={clamped}%");
        }
        catch (Exception ex)
        {
            return (false, clamped, ex.Message);
        }
        finally
        {
            _audioGate.Release();
        }
    }

    public async Task<(bool Ok, bool Muted, string Detail)> SetMuteAsync(bool muted, CancellationToken ct = default)
    {
        string ip = SpeakerIp;
        if (string.IsNullOrWhiteSpace(ip)) return (false, muted, "Sonos speaker IP not configured");
        await _audioGate.WaitAsync(ct).ConfigureAwait(false);
        try
        {
            await SoapAsync(ip, "/MediaRenderer/RenderingControl/Control", "RenderingControl", "SetMute",
                $"<InstanceID>0</InstanceID><Channel>Master</Channel><DesiredMute>{(muted ? 1 : 0)}</DesiredMute>", 1800, ct).ConfigureAwait(false);
            return (true, muted, muted ? "muted" : "unmuted");
        }
        catch (Exception ex)
        {
            return (false, muted, ex.Message);
        }
        finally
        {
            _audioGate.Release();
        }
    }

    public async Task<(bool Ok, string Detail)> SetModesAsync(
        bool? nightMode = null,
        bool? speechEnhancement = null,
        bool? loudness = null,
        int? bass = null,
        int? treble = null,
        int? heightLevel = null,
        string? eqPreset = null,
        bool switchOptical = false,
        CancellationToken ct = default)
    {
        string ip = SpeakerIp;
        if (string.IsNullOrWhiteSpace(ip)) return (false, "Sonos speaker IP not configured");

        if (!string.IsNullOrWhiteSpace(eqPreset))
        {
            var preset = EqPresets.FirstOrDefault(p => p.Id.Equals(eqPreset.Trim(), StringComparison.OrdinalIgnoreCase));
            if (preset != null)
            {
                bass ??= preset.Bass;
                treble ??= preset.Treble;
                heightLevel ??= preset.Height;
                loudness ??= preset.Loudness;
                nightMode ??= preset.Night;
                speechEnhancement ??= preset.Speech;
            }
        }

        await _audioGate.WaitAsync(ct).ConfigureAwait(false);
        try
        {
            var applied = new List<string>();
            if (nightMode.HasValue)
            {
                await SoapAsync(ip, "/MediaRenderer/RenderingControl/Control", "RenderingControl", "SetEQ",
                    $"<InstanceID>0</InstanceID><EQType>NightMode</EQType><DesiredValue>{(nightMode.Value ? 1 : 0)}</DesiredValue>", 1800, ct).ConfigureAwait(false);
                applied.Add($"night={(nightMode.Value ? "on" : "off")}");
            }
            if (speechEnhancement.HasValue)
            {
                await SoapAsync(ip, "/MediaRenderer/RenderingControl/Control", "RenderingControl", "SetEQ",
                    $"<InstanceID>0</InstanceID><EQType>DialogLevel</EQType><DesiredValue>{(speechEnhancement.Value ? 1 : 0)}</DesiredValue>", 1800, ct).ConfigureAwait(false);
                applied.Add($"speech={(speechEnhancement.Value ? "on" : "off")}");
            }
            if (loudness.HasValue)
            {
                await SoapAsync(ip, "/MediaRenderer/RenderingControl/Control", "RenderingControl", "SetLoudness",
                    $"<InstanceID>0</InstanceID><Channel>Master</Channel><DesiredLoudness>{(loudness.Value ? 1 : 0)}</DesiredLoudness>", 1800, ct).ConfigureAwait(false);
                applied.Add($"loudness={(loudness.Value ? "on" : "off")}");
            }
            if (bass.HasValue)
            {
                int b = Math.Clamp(bass.Value, -10, 10);
                await SoapAsync(ip, "/MediaRenderer/RenderingControl/Control", "RenderingControl", "SetBass",
                    $"<InstanceID>0</InstanceID><DesiredBass>{b}</DesiredBass>", 1800, ct).ConfigureAwait(false);
                applied.Add($"bass={b}");
            }
            if (treble.HasValue)
            {
                int t = Math.Clamp(treble.Value, -10, 10);
                await SoapAsync(ip, "/MediaRenderer/RenderingControl/Control", "RenderingControl", "SetTreble",
                    $"<InstanceID>0</InstanceID><DesiredTreble>{t}</DesiredTreble>", 1800, ct).ConfigureAwait(false);
                applied.Add($"treble={t}");
            }
            if (heightLevel.HasValue)
            {
                int h = Math.Clamp(heightLevel.Value, -10, 10);
                await SoapAsync(ip, "/MediaRenderer/RenderingControl/Control", "RenderingControl", "SetEQ",
                    $"<InstanceID>0</InstanceID><EQType>HeightChannelLevel</EQType><DesiredValue>{h}</DesiredValue>", 1800, ct).ConfigureAwait(false);
                applied.Add($"height={h}");
            }
            if (switchOptical)
            {
                string r = Rincon;
                if (string.IsNullOrWhiteSpace(r))
                {
                    string zp = await SendHttpAsync(ip, "GET", "/status/zp", Array.Empty<(string, string)>(), null, 1500, ct).ConfigureAwait(false);
                    r = XmlTag("LocalUID", zp) ?? "";
                    if (!string.IsNullOrWhiteSpace(r)) { lock (_cfgLock) _rincon = r; }
                }
                if (!string.IsNullOrWhiteSpace(r))
                {
                    string uri = $"x-sonos-htastream:{r}:spdif";
                    await SoapAsync(ip, "/MediaRenderer/AVTransport/Control", "AVTransport", "SetAVTransportURI",
                        $"<InstanceID>0</InstanceID><CurrentURI>{XmlEscape(uri)}</CurrentURI><CurrentURIMetaData></CurrentURIMetaData>", 1800, ct).ConfigureAwait(false);
                    applied.Add("source=optical_spdif");
                }
            }
            return (true, applied.Count > 0 ? string.Join(" · ", applied) : "no-op");
        }
        catch (Exception ex)
        {
            return (false, ex.Message);
        }
        finally
        {
            _audioGate.Release();
        }
    }

    /// <summary>
    /// AudioGuard A2DP protection hook: pins default Windows capture endpoint to a non-Bluetooth
    /// microphone (preferring Realtek) so Bluetooth headphones never drop from A2DP stereo to 16 kHz HFP.
    /// </summary>
    public static (bool Ok, string MicName) PinNonBluetoothCaptureMic()
    {
        try
        {
            var enumType = Type.GetTypeFromCLSID(CLSID_MMDeviceEnumerator);
            if (enumType == null) return (false, "");
            var enumerator = (IMMDeviceEnumerator)Activator.CreateInstance(enumType)!;
            try
            {
                if (enumerator.EnumAudioEndpoints(eCapture, DEVICE_STATE_ACTIVE, out var col) != 0 || col == null)
                    return (false, "");
                try
                {
                    col.GetCount(out uint count);
                    string? bestId = null;
                    string bestName = "";
                    for (uint i = 0; i < count; i++)
                    {
                        if (col.Item(i, out var mic) != 0 || mic == null) continue;
                        try
                        {
                            mic.GetId(out string id);
                            string name = GetFriendlyName(mic) ?? "";
                            if (string.IsNullOrWhiteSpace(id) || IsBluetoothName(name)) continue;
                            if (name.Contains("realtek", StringComparison.OrdinalIgnoreCase))
                            {
                                bestId = id;
                                bestName = name;
                                break;
                            }
                            if (bestId == null) { bestId = id; bestName = name; }
                        }
                        finally { Marshal.ReleaseComObject(mic); }
                    }
                    if (string.IsNullOrWhiteSpace(bestId)) return (false, "");

                    var policyType = Type.GetTypeFromCLSID(CLSID_PolicyConfigClient);
                    if (policyType == null) return (false, bestName);
                    var policy = (IPolicyConfig)Activator.CreateInstance(policyType)!;
                    try
                    {
                        policy.SetDefaultEndpoint(bestId, eConsole);
                        policy.SetDefaultEndpoint(bestId, eMultimedia);
                        policy.SetDefaultEndpoint(bestId, eCommunications);
                        return (true, bestName);
                    }
                    finally { Marshal.ReleaseComObject(policy); }
                }
                finally { Marshal.ReleaseComObject(col); }
            }
            finally { Marshal.ReleaseComObject(enumerator); }
        }
        catch
        {
            return (false, "");
        }
    }

    public static (string MicName, bool IsNonBluetooth) InspectDefaultCaptureMic()
    {
        try
        {
            var enumType = Type.GetTypeFromCLSID(CLSID_MMDeviceEnumerator);
            if (enumType == null) return ("", false);
            var enumerator = (IMMDeviceEnumerator)Activator.CreateInstance(enumType)!;
            try
            {
                if (enumerator.GetDefaultAudioEndpoint(eCapture, eCommunications, out var mic) == 0 && mic != null)
                {
                    try
                    {
                        string name = GetFriendlyName(mic) ?? "";
                        return (name, !string.IsNullOrWhiteSpace(name) && !IsBluetoothName(name));
                    }
                    finally { Marshal.ReleaseComObject(mic); }
                }
            }
            finally { Marshal.ReleaseComObject(enumerator); }
        }
        catch { }
        return ("", false);
    }

    private static bool IsBluetoothName(string name)
    {
        var n = name.ToLowerInvariant();
        return n.Contains("hands-free") || n.Contains("ag audio") || n.Contains(" hfp") ||
               n.Contains("bluetooth") || n.Contains("airpods") || n.Contains("wh-1000") ||
               n.Contains("wf-1000") || n.Contains("bose") || n.Contains("beats");
    }

    // --- Pure-Stdlib UPnP/SOAP HTTP :1400 Transport ---

    private static Task<string> SoapAsync(string ip, string path, string service, string action, string body, int timeoutMs, CancellationToken ct)
    {
        var xml =
            "<?xml version=\"1.0\" encoding=\"utf-8\"?>" +
            "<s:Envelope xmlns:s=\"http://schemas.xmlsoap.org/soap/envelope/\" s:encodingStyle=\"http://schemas.xmlsoap.org/soap/encoding/\">" +
            "<s:Body>" +
            $"<u:{action} xmlns:u=\"urn:schemas-upnp-org:service:{service}:1\">{body}</u:{action}>" +
            "</s:Body>" +
            "</s:Envelope>";
        return SendHttpAsync(ip, "POST", path, new[]
        {
            ("Content-Type", "text/xml; charset=\"utf-8\""),
            ("SOAPACTION", $"\"urn:schemas-upnp-org:service:{service}:1#{action}\"")
        }, Encoding.UTF8.GetBytes(xml), timeoutMs, ct);
    }

    private static async Task<string> SendHttpAsync(
        string ip,
        string method,
        string path,
        (string Key, string Value)[] headers,
        byte[]? body,
        int timeoutMs,
        CancellationToken ct)
    {
        using var tcp = new TcpClient();
        using var cts = CancellationTokenSource.CreateLinkedTokenSource(ct);
        cts.CancelAfter(timeoutMs);

        await tcp.ConnectAsync(ip, SonosUpnpPort, cts.Token).ConfigureAwait(false);
        tcp.NoDelay = true;

        using var stream = tcp.GetStream();
        var sb = new StringBuilder();
        sb.Append(method).Append(' ').Append(path).Append(" HTTP/1.1\r\n");
        sb.Append("Host: ").Append(ip).Append(":1400\r\n");
        sb.Append("Connection: close\r\n");
        foreach (var (k, v) in headers) sb.Append(k).Append(": ").Append(v).Append("\r\n");
        if (body != null) sb.Append("Content-Length: ").Append(body.Length).Append("\r\n");
        sb.Append("\r\n");

        await stream.WriteAsync(Encoding.UTF8.GetBytes(sb.ToString()), cts.Token).ConfigureAwait(false);
        if (body is { Length: > 0 }) await stream.WriteAsync(body, cts.Token).ConfigureAwait(false);
        await stream.FlushAsync(cts.Token).ConfigureAwait(false);

        using var ms = new MemoryStream();
        var buf = new byte[4096];
        while (true)
        {
            int n;
            try { n = await stream.ReadAsync(buf, cts.Token).ConfigureAwait(false); }
            catch { break; }
            if (n <= 0) break;
            ms.Write(buf, 0, n);
        }

        var raw = ms.ToArray();
        int sep = -1;
        for (int i = 0; i + 3 < raw.Length; i++)
        {
            if (raw[i] == '\r' && raw[i + 1] == '\n' && raw[i + 2] == '\r' && raw[i + 3] == '\n') { sep = i; break; }
        }
        return sep < 0 ? Encoding.UTF8.GetString(raw) : Encoding.UTF8.GetString(raw, sep + 4, raw.Length - (sep + 4));
    }

    public static string XmlEscape(string s) =>
        s.Replace("&", "&amp;").Replace("<", "&lt;").Replace(">", "&gt;").Replace("\"", "&quot;");

    public static string? XmlTag(string tag, string xml)
    {
        var open = $"<{tag}>";
        var close = $"</{tag}>";
        int s = xml.IndexOf(open, StringComparison.Ordinal);
        if (s < 0) return (xml.Contains($"<{tag}/>", StringComparison.Ordinal) || xml.Contains($"<{tag} />", StringComparison.Ordinal)) ? "" : null;
        s += open.Length;
        int e = xml.IndexOf(close, s, StringComparison.Ordinal);
        return e < 0 ? null : xml[s..e].Trim();
    }

    public static string DecodeHtAudioIn(int code) => code switch
    {
        0 => "No Signal",
        2 or 33554434 => "Stereo PCM 2.0",
        7 => "Dolby 2.0",
        18 or 33554450 => "Dolby 5.1",
        21 => "Other Source",
        22 or 33554454 => "Silence",
        50331650 => "LPCM 5.1",
        50331654 => "LPCM 7.1",
        83886098 or 117440530 or 150994962 => "Dolby Atmos",
        _ => $"Code {code}"
    };

    public void Dispose()
    {
        if (_disposed) return;
        _disposed = true;
        _audioGate.Dispose();
    }

    // --- Pure Win32 CoreAudio COM Interop (AudioGuard, zero NuGet dependencies) ---
    private const int eCapture = 1;
    private const int eConsole = 0;
    private const int eMultimedia = 1;
    private const int eCommunications = 2;
    private const uint DEVICE_STATE_ACTIVE = 0x00000001;
    private const uint STGM_READ = 0x00000000;
    private static readonly Guid CLSID_MMDeviceEnumerator = new("BCDE0395-E52F-467C-8E3D-C4579291692E");
    private static readonly Guid CLSID_PolicyConfigClient = new("870AF99C-171D-4F9E-AF0D-E63DF40C2BC9");
    private static NativePropertyKey PKEY_Device_FriendlyName = new(new Guid("A45C254E-DF1C-4EFD-8020-67D146A850E0"), 14);

    private static string? GetFriendlyName(IMMDevice dev)
    {
        try
        {
            if (dev.OpenPropertyStore(STGM_READ, out var store) != 0 || store == null) return null;
            try
            {
                var key = PKEY_Device_FriendlyName;
                if (store.GetValue(ref key, out var pv) == 0)
                {
                    try { if (pv.vt == 31 && pv.p != IntPtr.Zero) return Marshal.PtrToStringUni(pv.p); }
                    finally { PropVariantClear(ref pv); }
                }
            }
            finally { Marshal.ReleaseComObject(store); }
        }
        catch { }
        return null;
    }

    [DllImport("ole32.dll")] private static extern int PropVariantClear(ref PropVariant pvar);

    [StructLayout(LayoutKind.Sequential)]
    private struct NativePropertyKey
    {
        public Guid fmtid;
        public uint pid;
        public NativePropertyKey(Guid g, uint p) { fmtid = g; pid = p; }
    }

    [StructLayout(LayoutKind.Explicit)]
    private struct PropVariant
    {
        [FieldOffset(0)] public ushort vt;
        [FieldOffset(8)] public IntPtr p;
    }

    [ComImport, Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IMMDeviceEnumerator
    {
        [PreserveSig] int EnumAudioEndpoints(int dataFlow, uint dwStateMask, out IMMDeviceCollection ppDevices);
        [PreserveSig] int GetDefaultAudioEndpoint(int dataFlow, int role, out IMMDevice ppEndpoint);
    }

    [ComImport, Guid("0BD7A1BE-7A1A-44DB-8397-CC5392387B5E"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IMMDeviceCollection
    {
        [PreserveSig] int GetCount(out uint pcDevices);
        [PreserveSig] int Item(uint nDevice, out IMMDevice ppDevice);
    }

    [ComImport, Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IMMDevice
    {
        [PreserveSig] int Activate(ref Guid iid, uint dwClsCtx, IntPtr pActivationParams, [MarshalAs(UnmanagedType.IUnknown)] out object ppInterface);
        [PreserveSig] int OpenPropertyStore(uint stgmAccess, out IPropertyStore ppProperties);
        [PreserveSig] int GetId([MarshalAs(UnmanagedType.LPWStr)] out string ppstrId);
        [PreserveSig] int GetState(out uint pdwState);
    }

    [ComImport, Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IPropertyStore
    {
        [PreserveSig] int GetCount(out uint cProps);
        [PreserveSig] int GetAt(uint iProp, out NativePropertyKey pkey);
        [PreserveSig] int GetValue(ref NativePropertyKey key, out PropVariant pv);
    }

    [ComImport, Guid("F8679F50-850A-41CF-9C72-430F290290C8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IPolicyConfig
    {
        [PreserveSig] int GetMixFormat(string pszDeviceName, out IntPtr ppFormat);
        [PreserveSig] int GetDeviceFormat(string pszDeviceName, int bDefault, out IntPtr ppFormat);
        [PreserveSig] int ResetDeviceFormat(string pszDeviceName);
        [PreserveSig] int SetDeviceFormat(string pszDeviceName, IntPtr pEndpointFormat, IntPtr mixFormat);
        [PreserveSig] int GetProcessingPeriod(string pszDeviceName, int bDefault, out long pmftDefaultPeriod, out long pmftMinimumPeriod);
        [PreserveSig] int SetProcessingPeriod(string pszDeviceName, long pmftPeriod);
        [PreserveSig] int GetShareMode(string pszDeviceName, out IntPtr pMode);
        [PreserveSig] int SetShareMode(string pszDeviceName, IntPtr mode);
        [PreserveSig] int GetPropertyValue(string pszDeviceName, bool bFxStore, IntPtr key, out PropVariant pv);
        [PreserveSig] int SetPropertyValue(string pszDeviceName, bool bFxStore, IntPtr key, ref PropVariant pv);
        [PreserveSig] int SetDefaultEndpoint([MarshalAs(UnmanagedType.LPWStr)] string pszDeviceName, int role);
        [PreserveSig] int SetEndpointVisibility([MarshalAs(UnmanagedType.LPWStr)] string pszDeviceName, bool bVisible);
    }
}
