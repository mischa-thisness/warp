import Foundation

// MARK: - Atomic 1-Tap Whole-Room Scene Coordinator (Focus · Cinema · Sleep)
// Runs strictly inside detached async tasks across Display, Audio, and Room pillars — never blocks CGEventTap.

struct WarpSceneSpec: Identifiable, Sendable {
    let id: String
    let label: String
    let description: String
    let displayNits: Double?
    let displaysOffKeepAwake: Bool
    let audioVolume: Int?
    let audioMute: Bool?
    let audioNightMode: Bool?
    let audioSpeechEnhancement: Bool?
    let audioEqPreset: String?
    let lightsOn: Bool
    let lightsBrightnessPct: Int?
    let lightsKelvin: Int?
    let lightsRgb: [Int]?
    let blackoutPlugLeds: Bool

    static let builtIn: [WarpSceneSpec] = [
        WarpSceneSpec(
            id: "focus",
            label: "Focus",
            description: "240 nits matched displays · Speech ON, 28% vol · Daylight 85% 4500K lights",
            displayNits: 240,
            displaysOffKeepAwake: false,
            audioVolume: 28,
            audioMute: false,
            audioNightMode: false,
            audioSpeechEnhancement: true,
            audioEqPreset: "voice",
            lightsOn: true,
            lightsBrightnessPct: 85,
            lightsKelvin: 4500,
            lightsRgb: nil,
            blackoutPlugLeds: false
        ),
        WarpSceneSpec(
            id: "cinema",
            label: "Cinema",
            description: "140 nits OLED displays · Cinema EQ, 38% vol · Warm 12% amber lights",
            displayNits: 140,
            displaysOffKeepAwake: false,
            audioVolume: 38,
            audioMute: false,
            audioNightMode: false,
            audioSpeechEnhancement: true,
            audioEqPreset: "cinema",
            lightsOn: true,
            lightsBrightnessPct: 12,
            lightsKelvin: nil,
            lightsRgb: [255, 112, 20],
            blackoutPlugLeds: true
        ),
        WarpSceneSpec(
            id: "sleep",
            label: "Sleep",
            description: "Displays off (keep-awake) · Sonos muted + Night Sound · Lights off & plug LEDs blacked out",
            displayNits: nil,
            displaysOffKeepAwake: true,
            audioVolume: nil,
            audioMute: true,
            audioNightMode: true,
            audioSpeechEnhancement: false,
            audioEqPreset: "night",
            lightsOn: false,
            lightsBrightnessPct: nil,
            lightsKelvin: nil,
            lightsRgb: nil,
            blackoutPlugLeds: true
        )
    ]

    static func find(_ id: String) -> WarpSceneSpec? {
        let low = id.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return builtIn.first { $0.id == low }
    }
}

struct WarpSceneReport: Sendable {
    let ok: Bool
    let scene: String
    let dryRun: Bool
    let displayOk: Bool
    let displayDetail: String
    let audioOk: Bool
    let audioDetail: String
    let roomOk: Bool
    let roomDetail: String
    let totalMs: Int

    func toDict() -> [String: Any] {
        [
            "ok": ok,
            "scene": scene,
            "dry_run": dryRun,
            "display_ok": displayOk,
            "display_detail": displayDetail,
            "audio_ok": audioOk,
            "audio_detail": audioDetail,
            "room_ok": roomOk,
            "room_detail": roomDetail,
            "total_ms": totalMs
        ]
    }
}

final class WarpSceneCoordinator: @unchecked Sendable {
    private let display: WarpDisplayEngine
    private let audio: WarpAudioEngine
    private let room: WarpRoomClient

    init(display: WarpDisplayEngine, audio: WarpAudioEngine, room: WarpRoomClient) {
        self.display = display
        self.audio = audio
        self.room = room
    }

    func applyScene(_ sceneId: String, dryRun: Bool = false) async -> WarpSceneReport {
        let t0 = Date()
        guard let scene = WarpSceneSpec.find(sceneId) else {
            return WarpSceneReport(
                ok: false, scene: sceneId, dryRun: dryRun,
                displayOk: false, displayDetail: "unknown_scene (expected focus|cinema|sleep)",
                audioOk: false, audioDetail: "", roomOk: false, roomDetail: "", totalMs: 1
            )
        }
        if dryRun {
            return WarpSceneReport(
                ok: true, scene: scene.id, dryRun: true,
                displayOk: true, displayDetail: scene.displaysOffKeepAwake ? "dry-run: displays off (keep-awake)" : "dry-run: \(Int(scene.displayNits ?? 240)) nits",
                audioOk: true, audioDetail: "dry-run: preset=\(scene.audioEqPreset ?? "none")",
                roomOk: true, roomDetail: scene.lightsOn ? "dry-run: lights on" : "dry-run: lights off + plug LEDs blackout",
                totalMs: 1
            )
        }

        return await Task.detached(priority: .userInitiated) { [display, audio, room] in
            async let dTask: (Bool, String) = {
                if scene.displaysOffKeepAwake {
                    return await display.setDisplaysPower(off: true, keepAwake: true)
                }
                if let nits = scene.displayNits {
                    let r = await display.setTargetNits(nits)
                    return (r.ok, r.detail)
                }
                return (true, "unchanged")
            }()

            async let aTask: (Bool, String) = {
                guard !audio.currentSpeakerIP.isEmpty else { return (true, "skipped (sonos not configured)") }
                var ok = true
                var notes: [String] = []
                if let mute = scene.audioMute {
                    let m = await audio.setMute(mute)
                    ok = ok && m.ok
                    notes.append(m.detail)
                }
                if let vol = scene.audioVolume {
                    let v = await audio.setVolume(vol, enforceAgentCap: true)
                    ok = ok && v.ok
                    notes.append(v.detail)
                }
                let md = await audio.setModes(
                    nightMode: scene.audioNightMode,
                    speechEnhancement: scene.audioSpeechEnhancement,
                    eqPreset: scene.audioEqPreset
                )
                ok = ok && md.ok
                notes.append(md.detail)
                return (ok, notes.joined(separator: " · "))
            }()

            async let rTask: (Bool, String) = {
                guard room.hasCredentials else { return (true, "skipped (HA not configured)") }
                let snap = await room.getRoomState()
                guard snap.online else { return (false, snap.error) }
                let ids = snap.lights.filter { $0.isAvailable }.map { $0.entityId }
                var ok = true
                var notes: [String] = []
                if !ids.isEmpty {
                    let lr = await room.setLights(entityIds: ids, turnOn: scene.lightsOn,
                                                  brightnessPct: scene.lightsBrightnessPct,
                                                  kelvin: scene.lightsKelvin, rgb: scene.lightsRgb)
                    ok = ok && lr.ok
                    notes.append(lr.detail)
                }
                if scene.blackoutPlugLeds {
                    let blueIds = snap.plugs.compactMap { $0.blueLedEntityId }
                    if !blueIds.isEmpty {
                        let br = await room.setPlugBlueLeds(entityIds: blueIds, value: 0)
                        ok = ok && br.ok
                        notes.append(br.detail)
                    }
                }
                return (ok, notes.isEmpty ? "room unchanged" : notes.joined(separator: " · "))
            }()

            let (dRes, aRes, rRes) = await (dTask, aTask, rTask)
            let ms = max(1, Int(Date().timeIntervalSince(t0) * 1000.0))
            return WarpSceneReport(
                ok: dRes.0 || aRes.0 || rRes.0,
                scene: scene.id,
                dryRun: false,
                displayOk: dRes.0,
                displayDetail: dRes.1,
                audioOk: aRes.0,
                audioDetail: aRes.1,
                roomOk: rRes.0,
                roomDetail: rRes.1,
                totalMs: ms
            )
        }.value
    }
}
