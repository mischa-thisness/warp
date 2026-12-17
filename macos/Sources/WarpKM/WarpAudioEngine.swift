import Darwin
import Foundation

// MARK: - Pillar 3: Isolated Sonos Beam UPnP :1400 & 4ms BLNK :18422 Audio Engine
// Strictly isolated on DispatchQueue ("dev.warp.audio") — never touches CGEventTap or Display I2C locks.

struct WarpAudioEqPreset: Identifiable, Sendable {
    let id: String
    let name: String
    let bass: Int
    let treble: Int
    let height: Int
    let loudness: Bool
    let night: Bool
    let speech: Bool

    static let all: [WarpAudioEqPreset] = [
        WarpAudioEqPreset(id: "flat",   name: "Flat",   bass: 0,  treble: 0, height: 0, loudness: true,  night: false, speech: false),
        WarpAudioEqPreset(id: "cinema", name: "Cinema", bass: 4,  treble: 2, height: 3, loudness: true,  night: false, speech: true),
        WarpAudioEqPreset(id: "night",  name: "Night",  bass: -3, treble: 1, height: 0, loudness: false, night: true,  speech: true),
        WarpAudioEqPreset(id: "music",  name: "Music",  bass: 3,  treble: 3, height: 1, loudness: true,  night: false, speech: false),
        WarpAudioEqPreset(id: "voice",  name: "Voice",  bass: -2, treble: 2, height: 0, loudness: false, night: false, speech: true)
    ]

    static func find(_ id: String) -> WarpAudioEqPreset? {
        let low = id.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return all.first { $0.id == low }
    }
}

struct WarpAudioSnapshot: Codable, Sendable {
    var online: Bool
    var speakerIp: String
    var roomName: String
    var firmware: String
    var rincon: String
    var transportState: String
    var audioInLabel: String
    var isOpticalSource: Bool
    var volume: Int
    var muted: Bool
    var bass: Int
    var treble: Int
    var heightLevel: Int
    var loudness: Bool
    var nightMode: Bool
    var speechEnhancement: Bool
    var blinkAudioPort: Int
    var error: String

    static let empty = WarpAudioSnapshot(
        online: false, speakerIp: "", roomName: "Beam", firmware: "", rincon: "",
        transportState: "STOPPED", audioInLabel: "Offline", isOpticalSource: false,
        volume: 0, muted: false, bass: 0, treble: 0, heightLevel: 0,
        loudness: true, nightMode: false, speechEnhancement: false,
        blinkAudioPort: 18422, error: ""
    )
}

final class WarpAudioEngine: @unchecked Sendable {
    static let sonosUpnpPort: UInt16 = 1400
    static let blinkAudioPort: UInt16 = 18422
    static let blinkHeaderSize = 16
    static let blinkSampleRate: UInt32 = 48000
    static let blinkPacketFrames: UInt16 = 192 // 4.0 ms @ 48 kHz

    private let ioQueue = DispatchQueue(label: "dev.warp.audio", qos: .userInitiated)
    private let cfgLock = NSLock()
    private var speakerIP: String = ""
    private var ifaceName: String = "en8"
    private var rinconID: String = ""
    private var agentMaxVolume: Int = 50

    init() {
        reloadConfig()
    }

    var currentSpeakerIP: String { cfgLock.withLock { speakerIP } }
    var currentMaxVolume: Int { cfgLock.withLock { agentMaxVolume } }

    func reloadConfig() {
        var ip = ""
        var iface = "en8"
        var rincon = ""
        var maxVol = 50

        let shared = WarpKMAgentServer.loadSharedConfig()
        if let s = shared["sonos_ip"] as? String, !s.isEmpty { ip = s.trimmingCharacters(in: .whitespacesAndNewlines) }
        if let r = shared["sonos_rincon"] as? String, !r.isEmpty { rincon = r.trimmingCharacters(in: .whitespacesAndNewlines) }
        if let mv = shared["agent_max_volume"] as? Int, (5...100).contains(mv) { maxVol = mv }

        let env = ProcessInfo.processInfo.environment
        if let eip = env["WARP_SONOS_IP"] ?? env["SONOS_BEAM_IP"], !eip.isEmpty {
            ip = eip.trimmingCharacters(in: .whitespacesAndNewlines)
        }

        if ip.isEmpty || rincon.isEmpty {
            let beamPath = NSHomeDirectory() + "/.config/sonos-beam/config.json"
            if let data = try? Data(contentsOf: URL(fileURLWithPath: beamPath)),
               let obj = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] {
                if ip.isEmpty, let bip = obj["beam_ip"] as? String { ip = bip.trimmingCharacters(in: .whitespacesAndNewlines) }
                if rincon.isEmpty, let br = obj["beam_rincon"] as? String { rincon = br.trimmingCharacters(in: .whitespacesAndNewlines) }
                if let ifc = obj["beam_interface"] as? String, !ifc.isEmpty { iface = ifc }
                if let mv = obj["agent_max_volume"] as? Int, (5...100).contains(mv) { maxVol = mv }
            }
        }

        cfgLock.lock()
        speakerIP = ip
        ifaceName = iface
        rinconID = rincon
        agentMaxVolume = maxVol
        cfgLock.unlock()
    }

    static func encodeBlinkFrame(pcmPayload: Data, frames: UInt16, seq: UInt32, sampleRate: UInt32 = blinkSampleRate, flags: UInt8 = 0) -> Data {
        var pkt = Data(capacity: blinkHeaderSize + pcmPayload.count)
        pkt.append(contentsOf: [0x42, 0x4C, 0x4E, 0x4B]) // "BLNK"
        pkt.append(1) // ver = 1
        pkt.append(flags)
        var fLE = frames.littleEndian
        var sLE = seq.littleEndian
        var srLE = sampleRate.littleEndian
        withUnsafeBytes(of: &fLE) { pkt.append(contentsOf: $0) }
        withUnsafeBytes(of: &sLE) { pkt.append(contentsOf: $0) }
        withUnsafeBytes(of: &srLE) { pkt.append(contentsOf: $0) }
        pkt.append(pcmPayload)
        return pkt
    }

    func getStatus() async -> WarpAudioSnapshot {
        await withCheckedContinuation { cont in
            ioQueue.async { [self] in
                cont.resume(returning: pollSync())
            }
        }
    }

    func setVolume(_ volume: Int, enforceAgentCap: Bool = true) async -> (ok: Bool, volume: Int, detail: String) {
        let cap = enforceAgentCap ? currentMaxVolume : 100
        let clamped = max(0, min(cap, volume))
        return await withCheckedContinuation { cont in
            ioQueue.async { [self] in
                do {
                    _ = try soap(path: "/MediaRenderer/RenderingControl/Control", service: "RenderingControl", action: "SetVolume",
                                 body: "<InstanceID>0</InstanceID><Channel>Master</Channel><DesiredVolume>\(clamped)</DesiredVolume>")
                    cont.resume(returning: (true, clamped, "volume=\(clamped)%"))
                } catch {
                    cont.resume(returning: (false, clamped, error.localizedDescription))
                }
            }
        }
    }

    func setMute(_ muted: Bool) async -> (ok: Bool, muted: Bool, detail: String) {
        await withCheckedContinuation { cont in
            ioQueue.async { [self] in
                do {
                    _ = try soap(path: "/MediaRenderer/RenderingControl/Control", service: "RenderingControl", action: "SetMute",
                                 body: "<InstanceID>0</InstanceID><Channel>Master</Channel><DesiredMute>\(muted ? 1 : 0)</DesiredMute>")
                    cont.resume(returning: (true, muted, muted ? "muted" : "unmuted"))
                } catch {
                    cont.resume(returning: (false, muted, error.localizedDescription))
                }
            }
        }
    }

    func setModes(
        nightMode: Bool? = nil,
        speechEnhancement: Bool? = nil,
        loudness: Bool? = nil,
        bass: Int? = nil,
        treble: Int? = nil,
        heightLevel: Int? = nil,
        eqPreset: String? = nil,
        switchOptical: Bool = false
    ) async -> (ok: Bool, detail: String) {
        let preset = eqPreset.flatMap { WarpAudioEqPreset.find($0) }
        let effNight = nightMode ?? preset?.night
        let effSpeech = speechEnhancement ?? preset?.speech
        let effLoud = loudness ?? preset?.loudness
        let effBass = bass ?? preset?.bass
        let effTreble = treble ?? preset?.treble
        let effHeight = heightLevel ?? preset?.height

        return await withCheckedContinuation { cont in
            ioQueue.async { [self] in
                do {
                    var notes: [String] = []
                    if let n = effNight {
                        _ = try soap(path: "/MediaRenderer/RenderingControl/Control", service: "RenderingControl", action: "SetEQ",
                                     body: "<InstanceID>0</InstanceID><EQType>NightMode</EQType><DesiredValue>\(n ? 1 : 0)</DesiredValue>")
                        notes.append("night=\(n ? "on" : "off")")
                    }
                    if let sp = effSpeech {
                        _ = try soap(path: "/MediaRenderer/RenderingControl/Control", service: "RenderingControl", action: "SetEQ",
                                     body: "<InstanceID>0</InstanceID><EQType>DialogLevel</EQType><DesiredValue>\(sp ? 1 : 0)</DesiredValue>")
                        notes.append("speech=\(sp ? "on" : "off")")
                    }
                    if let lou = effLoud {
                        _ = try soap(path: "/MediaRenderer/RenderingControl/Control", service: "RenderingControl", action: "SetLoudness",
                                     body: "<InstanceID>0</InstanceID><Channel>Master</Channel><DesiredLoudness>\(lou ? 1 : 0)</DesiredLoudness>")
                        notes.append("loudness=\(lou ? "on" : "off")")
                    }
                    if let b = effBass {
                        let cb = max(-10, min(10, b))
                        _ = try soap(path: "/MediaRenderer/RenderingControl/Control", service: "RenderingControl", action: "SetBass",
                                     body: "<InstanceID>0</InstanceID><DesiredBass>\(cb)</DesiredBass>")
                        notes.append("bass=\(cb)")
                    }
                    if let tr = effTreble {
                        let ct = max(-10, min(10, tr))
                        _ = try soap(path: "/MediaRenderer/RenderingControl/Control", service: "RenderingControl", action: "SetTreble",
                                     body: "<InstanceID>0</InstanceID><DesiredTreble>\(ct)</DesiredTreble>")
                        notes.append("treble=\(ct)")
                    }
                    if let h = effHeight {
                        let ch = max(-10, min(10, h))
                        _ = try soap(path: "/MediaRenderer/RenderingControl/Control", service: "RenderingControl", action: "SetEQ",
                                     body: "<InstanceID>0</InstanceID><EQType>HeightChannelLevel</EQType><DesiredValue>\(ch)</DesiredValue>")
                        notes.append("height=\(ch)")
                    }
                    if switchOptical {
                        var r = cfgLock.withLock { rinconID }
                        if r.isEmpty, let zp = try? sendHTTP(method: "GET", path: "/status/zp", headers: [], body: nil),
                           let uid = Self.xmlTag("LocalUID", in: zp) {
                            r = uid
                            cfgLock.withLock { rinconID = uid }
                        }
                        if !r.isEmpty {
                            let uri = "x-sonos-htastream:\(r):spdif"
                            _ = try soap(path: "/MediaRenderer/AVTransport/Control", service: "AVTransport", action: "SetAVTransportURI",
                                         body: "<InstanceID>0</InstanceID><CurrentURI>\(Self.xmlEscape(uri))</CurrentURI><CurrentURIMetaData></CurrentURIMetaData>")
                            notes.append("source=optical_spdif")
                        }
                    }
                    cont.resume(returning: (true, notes.isEmpty ? "no-op" : notes.joined(separator: " · ")))
                } catch {
                    cont.resume(returning: (false, error.localizedDescription))
                }
            }
        }
    }

    private func pollSync() -> WarpAudioSnapshot {
        var snap = WarpAudioSnapshot.empty
        let ip = cfgLock.withLock { speakerIP }
        snap.speakerIp = ip
        snap.rincon = cfgLock.withLock { rinconID }
        guard !ip.isEmpty else {
            snap.error = "Sonos speaker IP not configured"
            return snap
        }
        guard let zp = try? sendHTTP(method: "GET", path: "/status/zp", headers: [], body: nil),
              zp.contains("<ZPSupportInfo") else {
            snap.error = "Sonos speaker unreachable"
            return snap
        }
        snap.online = true
        snap.roomName = Self.xmlTag("ZoneName", in: zp) ?? "Beam"
        snap.firmware = Self.xmlTag("SoftwareVersion", in: zp) ?? ""
        if let uid = Self.xmlTag("LocalUID", in: zp), !uid.isEmpty {
            snap.rincon = uid
            cfgLock.withLock { rinconID = uid }
        }
        if let codeStr = Self.xmlTag("HTAudioInCode", in: zp), let code = Int(codeStr) {
            snap.audioInLabel = Self.decodeHTAudioIn(code)
        }
        if let vXml = try? soap(path: "/MediaRenderer/RenderingControl/Control", service: "RenderingControl", action: "GetVolume", body: "<InstanceID>0</InstanceID><Channel>Master</Channel>"),
           let vStr = Self.xmlTag("CurrentVolume", in: vXml), let v = Int(vStr) { snap.volume = v }
        if let mXml = try? soap(path: "/MediaRenderer/RenderingControl/Control", service: "RenderingControl", action: "GetMute", body: "<InstanceID>0</InstanceID><Channel>Master</Channel>"),
           let mStr = Self.xmlTag("CurrentMute", in: mXml) { snap.muted = (mStr == "1") }
        if let tXml = try? soap(path: "/MediaRenderer/AVTransport/Control", service: "AVTransport", action: "GetTransportInfo", body: "<InstanceID>0</InstanceID>"),
           let ts = Self.xmlTag("CurrentTransportState", in: tXml) { snap.transportState = ts }
        if let miXml = try? soap(path: "/MediaRenderer/AVTransport/Control", service: "AVTransport", action: "GetMediaInfo", body: "<InstanceID>0</InstanceID>"),
           let uri = Self.xmlTag("CurrentURI", in: miXml) { snap.isOpticalSource = uri.lowercased().hasPrefix("x-sonos-htastream:") }
        if let nXml = try? soap(path: "/MediaRenderer/RenderingControl/Control", service: "RenderingControl", action: "GetEQ", body: "<InstanceID>0</InstanceID><EQType>NightMode</EQType>"),
           let nv = Self.xmlTag("CurrentValue", in: nXml) { snap.nightMode = (nv == "1") }
        if let sXml = try? soap(path: "/MediaRenderer/RenderingControl/Control", service: "RenderingControl", action: "GetEQ", body: "<InstanceID>0</InstanceID><EQType>DialogLevel</EQType>"),
           let sv = Self.xmlTag("CurrentValue", in: sXml) { snap.speechEnhancement = (sv == "1") }
        if let lXml = try? soap(path: "/MediaRenderer/RenderingControl/Control", service: "RenderingControl", action: "GetLoudness", body: "<InstanceID>0</InstanceID><Channel>Master</Channel>"),
           let lv = Self.xmlTag("CurrentLoudness", in: lXml) { snap.loudness = (lv == "1") }
        if let bXml = try? soap(path: "/MediaRenderer/RenderingControl/Control", service: "RenderingControl", action: "GetBass", body: "<InstanceID>0</InstanceID>"),
           let bv = Self.xmlTag("CurrentBass", in: bXml), let b = Int(bv) { snap.bass = b }
        if let trXml = try? soap(path: "/MediaRenderer/RenderingControl/Control", service: "RenderingControl", action: "GetTreble", body: "<InstanceID>0</InstanceID>"),
           let tv = Self.xmlTag("CurrentTreble", in: trXml), let tr = Int(tv) { snap.treble = tr }
        return snap
    }

    @discardableResult
    private func soap(path: String, service: String, action: String, body: String) throws -> String {
        let xml = """
        <?xml version="1.0" encoding="utf-8"?>
        <s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" s:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">
          <s:Body>
            <u:\(action) xmlns:u="urn:schemas-upnp-org:service:\(service):1">\(body)</u:\(action)>
          </s:Body>
        </s:Envelope>
        """
        return try sendHTTP(
            method: "POST",
            path: path,
            headers: [
                ("Content-Type", "text/xml; charset=\"utf-8\""),
                ("SOAPACTION", "\"urn:schemas-upnp-org:service:\(service):1#\(action)\"")
            ],
            body: Data(xml.utf8)
        )
    }

    private func sendHTTP(method: String, path: String, headers: [(String, String)], body: Data?) throws -> String {
        let (ip, iface) = cfgLock.withLock { (speakerIP, ifaceName) }
        guard !ip.isEmpty else {
            throw NSError(domain: "WarpAudio", code: -2, userInfo: [NSLocalizedDescriptionKey: "Sonos speaker IP not configured"])
        }
        let fd = Darwin.socket(AF_INET, SOCK_STREAM, 0)
        guard fd >= 0 else { throw NSError(domain: "WarpAudio", code: Int(errno)) }
        defer { Darwin.close(fd) }

        var tv = timeval(tv_sec: 2, tv_usec: 0)
        setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, socklen_t(MemoryLayout<timeval>.size))
        setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, socklen_t(MemoryLayout<timeval>.size))
        var noSigPipe: Int32 = 1
        setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &noSigPipe, socklen_t(MemoryLayout<Int32>.size))

        if ip.hasPrefix("10.99.") {
            var ifidx = UInt32(if_nametoindex(iface))
            if ifidx != 0 {
                setsockopt(fd, IPPROTO_IP, 25 /* IP_BOUND_IF */, &ifidx, socklen_t(MemoryLayout<UInt32>.size))
            }
        }

        var addr = sockaddr_in()
        addr.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = Self.sonosUpnpPort.bigEndian
        guard inet_pton(AF_INET, ip, &addr.sin_addr) == 1 else {
            throw NSError(domain: "WarpAudio", code: -1)
        }
        let cres = withUnsafePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                Darwin.connect(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }
        guard cres == 0 else { throw NSError(domain: "WarpAudio", code: Int(errno)) }

        var req = "\(method) \(path) HTTP/1.1\r\nHost: \(ip):1400\r\nConnection: close\r\n"
        for (k, v) in headers { req += "\(k): \(v)\r\n" }
        if let body { req += "Content-Length: \(body.count)\r\n" }
        req += "\r\n"

        var wire = Data(req.utf8)
        if let body { wire.append(body) }
        try wire.withUnsafeBytes { raw in
            guard let base = raw.baseAddress else { return }
            var sent = 0
            while sent < wire.count {
                let n = Darwin.send(fd, base.advanced(by: sent), wire.count - sent, 0)
                if n <= 0 { throw NSError(domain: "WarpAudio", code: Int(errno)) }
                sent += n
            }
        }

        var resp = Data()
        var buf = [UInt8](repeating: 0, count: 4096)
        while true {
            let n = Darwin.recv(fd, &buf, buf.count, 0)
            if n > 0 { resp.append(contentsOf: buf[0..<n]) } else { break }
        }
        let sep = Data([0x0D, 0x0A, 0x0D, 0x0A])
        guard let sepRange = resp.range(of: sep) else {
            return String(data: resp, encoding: .utf8) ?? ""
        }
        return String(data: resp[sepRange.upperBound...], encoding: .utf8) ?? ""
    }

    static func xmlEscape(_ s: String) -> String {
        s.replacingOccurrences(of: "&", with: "&amp;")
         .replacingOccurrences(of: "<", with: "&lt;")
         .replacingOccurrences(of: ">", with: "&gt;")
         .replacingOccurrences(of: "\"", with: "&quot;")
    }

    static func xmlTag(_ tag: String, in xml: String) -> String? {
        if let s = xml.range(of: "<\(tag)>"),
           let e = xml.range(of: "</\(tag)>", range: s.upperBound..<xml.endIndex) {
            return String(xml[s.upperBound..<e.lowerBound]).trimmingCharacters(in: .whitespacesAndNewlines)
        }
        return nil
    }

    static func decodeHTAudioIn(_ code: Int) -> String {
        switch code {
        case 0: return "No Signal"
        case 2, 33554434: return "Stereo PCM 2.0"
        case 7: return "Dolby 2.0"
        case 18, 33554450: return "Dolby 5.1"
        case 21: return "Other Source"
        case 22, 33554454: return "Silence"
        case 50331650: return "LPCM 5.1"
        case 50331654: return "LPCM 7.1"
        case 83886098, 117440530, 150994962: return "Dolby Atmos"
        default: return "Code \(code)"
        }
    }
}
