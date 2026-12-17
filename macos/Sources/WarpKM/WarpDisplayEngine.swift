import Darwin
import Foundation

// MARK: - Pillar 2: Isolated Display Luminance & Power Engine (DeskLux v1.3.1 Core)
// Runs strictly on dedicated background DispatchQueue ("dev.warp.display") and Task.detached
// so DDC/CI, BetterDisplay :55777, or peer mesh I/O never touches CGEventTap or InputController.

struct WarpDisplaySnapshot: Codable, Sendable {
    var targetNits: Double
    var betterDisplayReachable: Bool
    var latencyMs: Int
    var retinaPresent: Bool
    var retinaNits: Double?
    var retinaBrightness01: Double?
    var swiftPresentOnMac: Bool
    var swiftBrightness01: Double?
    var swiftHdrOnMac: Bool
    var error: String?

    static let empty = WarpDisplaySnapshot(
        targetNits: 240,
        betterDisplayReachable: false,
        latencyMs: 0,
        retinaPresent: false,
        retinaNits: nil,
        retinaBrightness01: nil,
        swiftPresentOnMac: false,
        swiftBrightness01: nil,
        swiftHdrOnMac: false,
        error: nil
    )
}

enum WarpDisplayPresets {
    static let all: [String: Double] = [
        "darkroom": 40,
        "night": 90,
        "night_oled": 90,
        "dim": 140,
        "evening": 140,
        "desk": 200,
        "studio": 200,
        "match": 240,
        "bright": 265,
        "daylight": 265,
        "max": 450
    ]

    static func resolve(_ name: String) -> Double? {
        all[name.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()]
    }
}

final class WarpDisplayEngine: @unchecked Sendable {
    private static let betterDisplayPort: UInt16 = 55777
    private let ioQueue = DispatchQueue(label: "dev.warp.display", qos: .utility)
    private let stateLock = NSLock()

    private var retinaName: String = "Retina"
    private var swiftName: String = "Swift"
    private var retinaScale: Double = 1.205
    private var swiftMaxSdrNits: Double = 265.0
    private var cachedTargetNits: Double = 240.0
    private var minNits: Double = 15.0
    private var maxNits: Double = 450.0

    init() {
        reloadConfig()
    }

    func reloadConfig() {
        let home = NSHomeDirectory()
        let path = ProcessInfo.processInfo.environment["DESKLUX_CONFIG_PATH"]
            ?? (home + "/.config/desk-brightness/config.json")
        guard let data = try? Data(contentsOf: URL(fileURLWithPath: path)),
              let root = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] else {
            return
        }
        stateLock.lock()
        defer { stateLock.unlock() }
        if let n = root["targetNits"] as? Double { cachedTargetNits = n }
        if let mn = root["agentMinNits"] as? Double { minNits = max(15.0, min(500.0, mn)) }
        if let mx = root["agentMaxNits"] as? Double { maxNits = max(minNits, min(500.0, mx)) }
        if let displays = root["displays"] as? [String: Any] {
            if let r = displays["retina"] as? [String: Any] {
                if let rn = r["macName"] as? String, !rn.isEmpty { retinaName = rn }
                if let sc = r["nitsScale"] as? Double, sc > 0.1 { retinaScale = sc }
            }
            if let s = displays["swift"] as? [String: Any] {
                if let sn = s["macName"] as? String, !sn.isEmpty { swiftName = sn }
                if let sm = s["maxSdrNits"] as? Double, sm > 50 { swiftMaxSdrNits = sm }
            }
        }
    }

    var currentTargetNits: Double {
        stateLock.lock()
        defer { stateLock.unlock() }
        return cachedTargetNits
    }

    private func encodeQuery(_ value: String) -> String {
        value.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed) ?? value
    }

    private func betterDisplayRequest(_ pathAndQuery: String) async -> (ok: Bool, body: String) {
        await withCheckedContinuation { cont in
            ioQueue.async {
                cont.resume(returning: Self.loopbackHTTPGet(pathAndQuery: pathAndQuery))
            }
        }
    }

    private static func loopbackHTTPGet(pathAndQuery: String) -> (ok: Bool, body: String) {
        let fd = Darwin.socket(AF_INET, SOCK_STREAM, 0)
        guard fd >= 0 else { return (false, "socket error") }
        defer { Darwin.close(fd) }

        var noSigPipe: Int32 = 1
        _ = Darwin.setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &noSigPipe, socklen_t(MemoryLayout<Int32>.size))
        var tv = timeval(tv_sec: 1, tv_usec: 100_000)
        _ = Darwin.setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, socklen_t(MemoryLayout<timeval>.size))
        _ = Darwin.setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, socklen_t(MemoryLayout<timeval>.size))

        var addr = sockaddr_in()
        addr.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = betterDisplayPort.bigEndian
        addr.sin_addr = in_addr(s_addr: UInt32(0x7F000001).bigEndian)

        let connRes = withUnsafePointer(to: &addr) { ptr in
            ptr.withMemoryRebound(to: sockaddr.self, capacity: 1) { sa in
                Darwin.connect(fd, sa, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }
        guard connRes == 0 else { return (false, "BetterDisplay :55777 unreachable") }

        let reqStr = "GET /\(pathAndQuery) HTTP/1.1\r\nHost: 127.0.0.1:\(betterDisplayPort)\r\nConnection: close\r\n\r\n"
        let sentOK = reqStr.withCString { cstr -> Bool in
            let total = strlen(cstr)
            var offset = 0
            while offset < total {
                let n = Darwin.send(fd, cstr.advanced(by: offset), total - offset, 0)
                if n <= 0 { return false }
                offset += n
            }
            return true
        }
        guard sentOK else { return (false, "send failed") }

        var rawData = Data()
        var buf = [UInt8](repeating: 0, count: 4096)
        while true {
            let n = Darwin.recv(fd, &buf, buf.count, 0)
            if n > 0 {
                rawData.append(buf, count: n)
                if rawData.count > 65536 { break }
            } else {
                break
            }
        }

        guard let text = String(data: rawData, encoding: .utf8), !text.isEmpty else {
            return (false, "empty response")
        }
        guard let sep = text.range(of: "\r\n\r\n") ?? text.range(of: "\n\n") else {
            return (false, "malformed HTTP response")
        }
        let headerText = String(text[..<sep.lowerBound])
        let bodyText = String(text[sep.upperBound...]).trimmingCharacters(in: .whitespacesAndNewlines)
        let statusLine = headerText.split(whereSeparator: \.isNewline).first.map(String.init) ?? ""
        let parts = statusLine.split(separator: " ")
        let code = (parts.count >= 2 ? Int(parts[1]) : nil) ?? 0
        if code != 200 || bodyText.isEmpty || bodyText.localizedCaseInsensitiveContains("failed") {
            return (false, bodyText.isEmpty ? "HTTP \(code)" : bodyText)
        }
        return (true, bodyText)
    }

    func getStatus() async -> WarpDisplaySnapshot {
        await Task.detached(priority: .utility) { [self] in
            let t0 = Date()
            let (rName, sName, curTarget) = stateLock.withLock {
                (encodeQuery(retinaName), encodeQuery(swiftName), cachedTargetNits)
            }

            async let rnReq = betterDisplayRequest("get?name=\(rName)&brightnessNits")
            async let rbReq = betterDisplayRequest("get?name=\(rName)&brightness")
            async let sbReq = betterDisplayRequest("get?name=\(sName)&brightness")
            async let shReq = betterDisplayRequest("get?name=\(sName)&hdr")

            let (rn, rb, sb, sh) = await (rnReq, rbReq, sbReq, shReq)
            let ms = max(1, Int(Date().timeIntervalSince(t0) * 1000.0))

            let retinaNits = rn.ok ? Double(rn.body).map { ($0 * 10.0).rounded() / 10.0 } : nil
            let retina01 = rb.ok ? Double(rb.body).map { ($0 * 10000.0).rounded() / 10000.0 } : nil
            let swift01 = sb.ok ? Double(sb.body).map { ($0 * 10000.0).rounded() / 10000.0 } : nil
            let swiftHdr = sh.ok && ["on", "1", "true"].contains(sh.body.lowercased())
            let reachable = rn.ok || rb.ok || sb.ok || rn.body.localizedCaseInsensitiveContains("failed")

            return WarpDisplaySnapshot(
                targetNits: curTarget,
                betterDisplayReachable: reachable,
                latencyMs: ms,
                retinaPresent: retinaNits != nil || retina01 != nil,
                retinaNits: retinaNits,
                retinaBrightness01: retina01,
                swiftPresentOnMac: swift01 != nil,
                swiftBrightness01: swift01,
                swiftHdrOnMac: swiftHdr,
                error: reachable ? nil : rn.body
            )
        }.value
    }

    func setTargetNits(_ requestedNits: Double, onlyDisplay: String? = nil) async -> (ok: Bool, targetNits: Double, detail: String) {
        await Task.detached(priority: .utility) { [self] in
            let (bounded, rName, sName, rVal, s01) = stateLock.withLock { () -> (Double, String, String, Double, Double) in
                let b = min(max(requestedNits.rounded(), minNits), maxNits)
                let rn = encodeQuery(retinaName)
                let sn = encodeQuery(swiftName)
                let rv = min(max((b * retinaScale).rounded(), 15.0), 500.0)
                let s = min(max(b / max(1.0, swiftMaxSdrNits), 0.0), 1.0)
                cachedTargetNits = b
                return (b, rn, sn, rv, s)
            }

            let filter = onlyDisplay?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() ?? ""
            let doRetina = filter.isEmpty || filter == "retina"
            let doSwift = filter.isEmpty || filter == "swift"

            var details: [String] = []
            var anyOk = false

            if doRetina {
                let rRes = await betterDisplayRequest("set?name=\(rName)&brightnessNits=\(String(format: "%.1f", rVal))")
                if rRes.ok { anyOk = true; details.append("Retina \(Int(rVal))n") }
                else { details.append("Retina err: \(rRes.body)") }
            }
            if doSwift {
                let sRes = await betterDisplayRequest("set?name=\(sName)&brightness=\(String(format: "%.3f", s01))")
                if sRes.ok { anyOk = true; details.append("Swift \(Int((s01 * 100.0).rounded()))%") }
            }
            return (anyOk, bounded, details.isEmpty ? "no-op" : details.joined(separator: " · "))
        }.value
    }

    func setDisplaysPower(off: Bool, keepAwake: Bool = true, dryRun: Bool = false) async -> (ok: Bool, detail: String) {
        if dryRun {
            return (true, off ? "dry-run: pmset displaysleepnow (keep_awake=\(keepAwake))" : "dry-run: wake displays")
        }
        return await withCheckedContinuation { cont in
            ioQueue.async {
                let cmd = off
                    ? (keepAwake
                        ? "nohup caffeinate -i -t 28800 >/dev/null 2>&1 & pmset displaysleepnow"
                        : "pmset displaysleepnow")
                    : "caffeinate -u -t 2"
                let proc = Process()
                proc.executableURL = URL(fileURLWithPath: "/bin/zsh")
                proc.arguments = ["-c", cmd]
                do {
                    try proc.run()
                    proc.waitUntilExit()
                    let ok = proc.terminationStatus == 0
                    cont.resume(returning: (ok, ok ? (off ? "mac displays off (keep_awake=\(keepAwake))" : "mac displays woken") : "exit \(proc.terminationStatus)"))
                } catch {
                    cont.resume(returning: (false, error.localizedDescription))
                }
            }
        }
    }
}
