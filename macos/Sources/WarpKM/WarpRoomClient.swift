import Foundation

// MARK: - Pillar 4: Isolated Home Assistant Room Lights & Safety-Locked Plugs Client
// Reads HA_URL / HA_TOKEN, ~/.config/warpkm/config.json, or ~/.config/homelab/ha_creds.json.
// Zero hardcoded personal IPs; enforces locked_plugs safety lock before any power-off call.

struct WarpLightSnapshot: Identifiable, Equatable, Codable, Sendable {
    let entityId: String
    let friendlyName: String
    let isOn: Bool
    let isAvailable: Bool
    let brightnessPct: Int
    let colorTempKelvin: Int
    let colorMode: String
    let rgbColor: [Int]?

    var id: String { entityId }
    var shortName: String {
        friendlyName
            .replacingOccurrences(of: "Bedroom Overhead ", with: "Overhead ", options: .caseInsensitive)
            .replacingOccurrences(of: " Light", with: "", options: .caseInsensitive)
            .trimmingCharacters(in: .whitespaces)
    }
}

struct WarpPlugSnapshot: Identifiable, Equatable, Codable, Sendable {
    let entityId: String
    let slug: String
    let friendlyName: String
    let isOn: Bool
    let isAvailable: Bool
    let safetyLocked: Bool
    let powerWatts: Double
    let dailyEnergyKwh: Double
    let blueLedEntityId: String?

    var id: String { entityId }
    var shortName: String {
        friendlyName.replacingOccurrences(of: "Kauf ", with: "", options: .caseInsensitive).trimmingCharacters(in: .whitespaces)
    }
}

struct WarpRoomSnapshot: Sendable {
    let online: Bool
    let lights: [WarpLightSnapshot]
    let plugs: [WarpPlugSnapshot]
    let elapsedMs: Int
    let error: String
}

struct WarpRoomPrefs: Codable {
    var lockedPlugs: [String] = []
    var utilityRatePerKwh: Double = 0.115
    var circuitLimitWatts: Double = 1800.0
    var nightBlackoutPlugLeds: Bool = true

    enum CodingKeys: String, CodingKey {
        case lockedPlugs = "locked_plugs"
        case utilityRatePerKwh = "utility_rate_per_kwh"
        case circuitLimitWatts = "circuit_limit_watts"
        case nightBlackoutPlugLeds = "night_blackout_plug_leds"
    }
}

struct WarpLightPreset: Identifiable, Sendable {
    let id: String
    let label: String
    let brightnessPct: Int
    let kelvin: Int?
    let rgb: [Int]?

    static let all: [WarpLightPreset] = [
        WarpLightPreset(id: "night",    label: "Night",    brightnessPct: 1,   kelvin: 2800, rgb: nil),
        WarpLightPreset(id: "dim",      label: "Dim",      brightnessPct: 10,  kelvin: 2800, rgb: nil),
        WarpLightPreset(id: "cozy",     label: "Cozy",     brightnessPct: 45,  kelvin: 2800, rgb: nil),
        WarpLightPreset(id: "bright",   label: "Bright",   brightnessPct: 100, kelvin: 2800, rgb: nil),
        WarpLightPreset(id: "daylight", label: "Daylight", brightnessPct: 100, kelvin: 5000, rgb: nil),
        WarpLightPreset(id: "ember",    label: "Ember",    brightnessPct: 15,  kelvin: nil,  rgb: [255, 112, 20])
    ]

    static func find(_ id: String) -> WarpLightPreset? {
        let low = id.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return all.first { $0.id == low }
    }
}

final class WarpRoomClient: @unchecked Sendable {
    private let session: URLSession
    private let lock = NSLock()
    private var baseURL: String = ""
    private var token: String = ""

    static var prefsURL: URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent(".config/homelab/lights_prefs.json")
    }

    init() {
        let cfg = URLSessionConfiguration.ephemeral
        cfg.timeoutIntervalForRequest = 5.0
        cfg.timeoutIntervalForResource = 6.0
        self.session = URLSession(configuration: cfg)
        reloadConfig()
    }

    var hasCredentials: Bool {
        lock.withLock { !baseURL.isEmpty && !token.isEmpty }
    }

    static func loadPrefs() -> WarpRoomPrefs {
        guard let data = try? Data(contentsOf: prefsURL),
              let decoded = try? JSONDecoder().decode(WarpRoomPrefs.self, from: data) else {
            return WarpRoomPrefs()
        }
        return decoded
    }

    static func savePrefs(_ prefs: WarpRoomPrefs) {
        do {
            try FileManager.default.createDirectory(at: prefsURL.deletingLastPathComponent(), withIntermediateDirectories: true)
            let enc = JSONEncoder()
            enc.outputFormatting = [.prettyPrinted, .sortedKeys]
            let data = try enc.encode(prefs)
            try data.write(to: prefsURL, options: .atomic)
        } catch {}
    }

    func reloadConfig() {
        let env = ProcessInfo.processInfo.environment
        var u = env["HA_URL"]?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        var t = env["HA_TOKEN"]?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""

        let shared = WarpKMAgentServer.loadSharedConfig()
        if u.isEmpty, let su = shared["ha_url"] as? String { u = su.trimmingCharacters(in: .whitespacesAndNewlines) }
        if t.isEmpty, let st = shared["ha_token"] as? String { t = st.trimmingCharacters(in: .whitespacesAndNewlines) }

        if u.isEmpty || t.isEmpty {
            let path = FileManager.default.homeDirectoryForCurrentUser
                .appendingPathComponent(".config/homelab/ha_creds.json")
            if let data = try? Data(contentsOf: path),
               let obj = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] {
                if u.isEmpty { u = (obj["url"] as? String) ?? (obj["base_url"] as? String) ?? "" }
                if t.isEmpty { t = (obj["long_lived_token"] as? String) ?? (obj["token"] as? String) ?? (obj["access_token"] as? String) ?? "" }
            }
        }

        lock.lock()
        baseURL = u.trimmingCharacters(in: CharacterSet(charactersIn: "/ \n\t"))
        token = t.trimmingCharacters(in: .whitespacesAndNewlines)
        lock.unlock()
    }

    private func makeRequest(method: String, path: String, payload: [String: Any]? = nil) throws -> URLRequest {
        var (u, t) = lock.withLock { (baseURL, token) }
        if u.isEmpty || t.isEmpty {
            reloadConfig()
            (u, t) = lock.withLock { (baseURL, token) }
        }
        guard !u.isEmpty, !t.isEmpty, let url = URL(string: "\(u)\(path)") else {
            throw NSError(domain: "WarpRoom", code: 401, userInfo: [NSLocalizedDescriptionKey: "Home Assistant credentials not configured"])
        }
        var req = URLRequest(url: url)
        req.httpMethod = method
        req.setValue("Bearer \(t)", forHTTPHeaderField: "Authorization")
        req.setValue("application/json", forHTTPHeaderField: "Accept")
        if let payload {
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
            req.httpBody = try JSONSerialization.data(withJSONObject: payload)
        }
        return req
    }

    static func pctToRawBrightness(_ pct: Int) -> Int {
        if pct <= 1 { return 1 }
        if pct >= 100 { return 255 }
        return max(1, min(255, Int(round(Double(pct) * 2.55))))
    }

    func getRoomState() async -> WarpRoomSnapshot {
        let t0 = Date()
        let prefs = Self.loadPrefs()
        let lockedSet = Set(prefs.lockedPlugs.map { $0.lowercased() })
        guard hasCredentials else {
            return WarpRoomSnapshot(online: false, lights: [], plugs: [], elapsedMs: 0, error: "Home Assistant credentials not configured")
        }
        do {
            let req = try makeRequest(method: "GET", path: "/api/states")
            let (data, resp) = try await session.data(for: req)
            let ms = max(1, Int(Date().timeIntervalSince(t0) * 1000.0))
            guard let http = resp as? HTTPURLResponse, (200...299).contains(http.statusCode),
                  let arr = try JSONSerialization.jsonObject(with: data) as? [[String: Any]] else {
                return WarpRoomSnapshot(online: false, lights: [], plugs: [], elapsedMs: ms, error: "Invalid Home Assistant response")
            }

            var byId: [String: [String: Any]] = [:]
            for item in arr {
                if let eid = item["entity_id"] as? String { byId[eid.lowercased()] = item }
            }

            var lights: [WarpLightSnapshot] = []
            var plugs: [WarpPlugSnapshot] = []

            for item in arr {
                guard let entityId = item["entity_id"] as? String,
                      let attrs = item["attributes"] as? [String: Any] else { continue }
                let low = entityId.lowercased()
                let state = (item["state"] as? String ?? "unavailable").lowercased()
                let avail = state != "unavailable" && state != "unknown"
                let isOn = state == "on"

                if low.hasPrefix("light.") {
                    if attrs["entity_id"] is [Any] { continue }
                    let friendly = (attrs["friendly_name"] as? String) ?? String(entityId.dropFirst(6))
                    let kelvin = (attrs["color_temp_kelvin"] as? NSNumber)?.intValue ?? 2800
                    let mode = (attrs["color_mode"] as? String) ?? "color_temp"
                    let rawBri = (attrs["brightness"] as? NSNumber)?.intValue ?? (isOn ? 255 : 0)
                    let pct = rawBri <= 0 ? 0 : (rawBri == 1 ? 1 : max(1, min(100, Int(round(Double(rawBri) * 100.0 / 255.0)))))
                    let rgb = (attrs["rgb_color"] as? [NSNumber]).flatMap { $0.count == 3 ? $0.map { $0.intValue } : nil }
                    lights.append(WarpLightSnapshot(entityId: entityId, friendlyName: friendly, isOn: isOn, isAvailable: avail,
                                                    brightnessPct: pct, colorTempKelvin: kelvin, colorMode: mode, rgbColor: rgb))
                } else if low.hasPrefix("switch.") {
                    let slug = String(low.dropFirst(7))
                    let powerId = "sensor.\(slug)_power"
                    guard let powerItem = byId[powerId] else { continue }
                    let friendly = (attrs["friendly_name"] as? String) ?? slug
                    let watts = max(0.0, Double((powerItem["state"] as? String) ?? "0") ?? 0.0)
                    let kwh = max(0.0, Double((byId["sensor.\(slug)_total_daily_energy"]?["state"] as? String) ?? "0") ?? 0.0)
                    let blueId = "number.\(slug)_blue_led_brightness"
                    plugs.append(WarpPlugSnapshot(
                        entityId: entityId,
                        slug: slug,
                        friendlyName: friendly,
                        isOn: isOn,
                        isAvailable: avail,
                        safetyLocked: lockedSet.contains(low),
                        powerWatts: watts < 0.05 ? 0.0 : watts,
                        dailyEnergyKwh: kwh,
                        blueLedEntityId: byId[blueId] != nil ? blueId : nil
                    ))
                }
            }
            lights.sort { $0.friendlyName.localizedCaseInsensitiveCompare($1.friendlyName) == .orderedAscending }
            plugs.sort { $0.friendlyName.localizedCaseInsensitiveCompare($1.friendlyName) == .orderedAscending }
            return WarpRoomSnapshot(online: true, lights: lights, plugs: plugs, elapsedMs: ms, error: "")
        } catch {
            return WarpRoomSnapshot(online: false, lights: [], plugs: [], elapsedMs: 0, error: error.localizedDescription)
        }
    }

    func setLights(entityIds: [String], turnOn: Bool, brightnessPct: Int? = nil, kelvin: Int? = nil, rgb: [Int]? = nil) async -> (ok: Bool, detail: String) {
        let ids = Array(Set(entityIds.filter { !$0.isEmpty }))
        guard !ids.isEmpty else { return (false, "no light entities specified") }
        do {
            var payload: [String: Any] = ["entity_id": ids]
            if turnOn {
                if let bri = brightnessPct { payload["brightness"] = Self.pctToRawBrightness(bri) }
                if let rgb, rgb.count == 3 { payload["rgb_color"] = rgb }
                else if let kelvin { payload["color_temp_kelvin"] = max(2200, min(6600, kelvin)) }
            }
            let path = turnOn ? "/api/services/light/turn_on" : "/api/services/light/turn_off"
            let req = try makeRequest(method: "POST", path: path, payload: payload)
            let (_, resp) = try await session.data(for: req)
            guard let http = resp as? HTTPURLResponse, (200...299).contains(http.statusCode) else {
                return (false, "Home Assistant light call failed")
            }
            return (true, "\(ids.count) light(s) -> \(turnOn ? "on" : "off")")
        } catch {
            return (false, error.localizedDescription)
        }
    }

    func setPlugPower(entityId: String, turnOn: Bool) async -> (ok: Bool, detail: String) {
        let clean = entityId.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !clean.isEmpty else { return (false, "missing entity_id") }
        let prefs = Self.loadPrefs()
        if !turnOn && prefs.lockedPlugs.contains(where: { $0.caseInsensitiveCompare(clean) == .orderedSame }) {
            return (false, "safety_lock_blocked: \(clean) is locked against accidental power-off")
        }
        do {
            let path = turnOn ? "/api/services/switch/turn_on" : "/api/services/switch/turn_off"
            let req = try makeRequest(method: "POST", path: path, payload: ["entity_id": clean])
            let (_, resp) = try await session.data(for: req)
            guard let http = resp as? HTTPURLResponse, (200...299).contains(http.statusCode) else {
                return (false, "Home Assistant switch call failed")
            }
            return (true, "\(clean) -> \(turnOn ? "on" : "off")")
        } catch {
            return (false, error.localizedDescription)
        }
    }

    func setPlugSafetyLock(entityId: String, locked: Bool) {
        var prefs = Self.loadPrefs()
        prefs.lockedPlugs.removeAll { $0.caseInsensitiveCompare(entityId) == .orderedSame }
        if locked { prefs.lockedPlugs.append(entityId) }
        Self.savePrefs(prefs)
    }

    func setPlugBlueLeds(entityIds: [String], value: Int) async -> (ok: Bool, detail: String) {
        let ids = Array(Set(entityIds.filter { !$0.isEmpty }))
        guard !ids.isEmpty else { return (true, "no plug LEDs") }
        do {
            let req = try makeRequest(method: "POST", path: "/api/services/number/set_value",
                                      payload: ["entity_id": ids, "value": max(0, min(100, value))])
            let (_, resp) = try await session.data(for: req)
            guard let http = resp as? HTTPURLResponse, (200...299).contains(http.statusCode) else {
                return (false, "plug LED call failed")
            }
            return (true, "\(ids.count) plug LED(s) -> \(value)%")
        } catch {
            return (false, error.localizedDescription)
        }
    }
}
