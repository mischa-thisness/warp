package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"net/http"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"sync"
	"time"
)

type RoomLightInfo struct {
	EntityID        string `json:"entity_id"`
	FriendlyName    string `json:"friendly_name"`
	IsOn            bool   `json:"is_on"`
	IsAvailable     bool   `json:"is_available"`
	BrightnessPct   int    `json:"brightness_pct"`
	ColorTempKelvin int    `json:"color_temp_kelvin"`
	ColorMode       string `json:"color_mode"`
	RgbColor        []int  `json:"rgb_color,omitempty"`
}

type RoomPlugInfo struct {
	EntityID        string  `json:"entity_id"`
	Slug            string  `json:"slug"`
	FriendlyName    string  `json:"friendly_name"`
	IsOn            bool    `json:"is_on"`
	IsAvailable     bool    `json:"is_available"`
	SafetyLocked    bool    `json:"safety_locked"`
	PowerWatts      float64 `json:"power_watts"`
	DailyEnergyKwh  float64 `json:"daily_energy_kwh"`
	BlueLedEntityID string  `json:"blue_led_entity_id,omitempty"`
}

type RoomStateSnapshot struct {
	OK        bool            `json:"ok"`
	Online    bool            `json:"online"`
	ElapsedMs int64           `json:"elapsed_ms"`
	Lights    []RoomLightInfo `json:"lights"`
	Plugs     []RoomPlugInfo  `json:"plugs"`
	Error     string          `json:"error,omitempty"`
}

type RoomLightPreset struct {
	ID            string `json:"id"`
	Label         string `json:"label"`
	BrightnessPct int    `json:"brightness_pct"`
	Kelvin        int    `json:"kelvin,omitempty"`
	RGB           []int  `json:"rgb,omitempty"`
}

var roomLightPresets = map[string]RoomLightPreset{
	"night":    {ID: "night", Label: "Night", BrightnessPct: 1, Kelvin: 2800},
	"dim":      {ID: "dim", Label: "Dim", BrightnessPct: 10, Kelvin: 2800},
	"cozy":     {ID: "cozy", Label: "Cozy", BrightnessPct: 45, Kelvin: 2800},
	"bright":   {ID: "bright", Label: "Bright", BrightnessPct: 100, Kelvin: 2800},
	"daylight": {ID: "daylight", Label: "Daylight", BrightnessPct: 100, Kelvin: 5000},
	"ember":    {ID: "ember", Label: "Ember", BrightnessPct: 15, RGB: []int{255, 112, 20}},
}

type WholeRoomSceneSpec struct {
	ID                     string  `json:"id"`
	Label                  string  `json:"label"`
	Description            string  `json:"description"`
	DisplayNits            float64 `json:"display_nits,omitempty"`
	DisplaysOffKeepAwake   bool    `json:"displays_off_keep_awake"`
	AudioVolume            *int    `json:"audio_volume,omitempty"`
	AudioMute              *bool   `json:"audio_mute,omitempty"`
	AudioNightMode         *bool   `json:"audio_night_mode,omitempty"`
	AudioSpeechEnhancement *bool   `json:"audio_speech_enhancement,omitempty"`
	AudioEqPreset          string  `json:"audio_eq_preset,omitempty"`
	LightsOn               bool    `json:"lights_on"`
	LightsBrightnessPct    int     `json:"lights_brightness_pct,omitempty"`
	LightsKelvin           int     `json:"lights_kelvin,omitempty"`
	LightsRGB              []int   `json:"lights_rgb,omitempty"`
	BlackoutPlugLeds       bool    `json:"blackout_plug_leds"`
}

func intPtr(v int) *int { return &v }

var wholeRoomScenes = []WholeRoomSceneSpec{
	{
		ID:                     "focus",
		Label:                  "Focus",
		Description:            "240 nits matched displays · Speech ON, 28% vol · Daylight 85% 4500K lights",
		DisplayNits:            240,
		AudioVolume:            intPtr(28),
		AudioMute:              boolPtr(false),
		AudioNightMode:         boolPtr(false),
		AudioSpeechEnhancement: boolPtr(true),
		AudioEqPreset:          "voice",
		LightsOn:               true,
		LightsBrightnessPct:    85,
		LightsKelvin:           4500,
	},
	{
		ID:                     "cinema",
		Label:                  "Cinema",
		Description:            "140 nits OLED displays · Cinema EQ, 38% vol · Warm 12% amber lights",
		DisplayNits:            140,
		AudioVolume:            intPtr(38),
		AudioMute:              boolPtr(false),
		AudioNightMode:         boolPtr(false),
		AudioSpeechEnhancement: boolPtr(true),
		AudioEqPreset:          "cinema",
		LightsOn:               true,
		LightsBrightnessPct:    12,
		LightsRGB:              []int{255, 112, 20},
		BlackoutPlugLeds:       true,
	},
	{
		ID:                     "sleep",
		Label:                  "Sleep",
		Description:            "Displays off (keep-awake) · Sonos muted + Night Sound · Lights off & plug LEDs blacked out (locked plugs stay on)",
		DisplaysOffKeepAwake:   true,
		AudioMute:              boolPtr(true),
		AudioNightMode:         boolPtr(true),
		AudioSpeechEnhancement: boolPtr(false),
		AudioEqPreset:          "night",
		LightsOn:               false,
		BlackoutPlugLeds:       true,
	},
}

func findWholeRoomScene(id string) (WholeRoomSceneSpec, bool) {
	low := strings.ToLower(strings.TrimSpace(id))
	for _, sc := range wholeRoomScenes {
		if sc.ID == low {
			return sc, true
		}
	}
	return WholeRoomSceneSpec{}, false
}

// HomeAssistantRoomEngine is the 24/7 Room Lights, Safety-Locked Plugs & Whole-Room Scene Engine
// (runs cleanly on an always-on Linux server node as well as desktop peers).
type HomeAssistantRoomEngine struct {
	httpClient *http.Client
	mu         sync.Mutex
	prefsPath  string
}

func newHomeAssistantRoomEngine() *HomeAssistantRoomEngine {
	home, _ := os.UserHomeDir()
	return &HomeAssistantRoomEngine{
		httpClient: &http.Client{Timeout: 5 * time.Second},
		prefsPath:  filepath.Join(home, ".config", "homelab", "lights_prefs.json"),
	}
}

func (r *HomeAssistantRoomEngine) resolveCredentials(cfg warpPeerConfig) (string, string) {
	baseURL := strings.TrimSpace(os.Getenv("HA_URL"))
	token := strings.TrimSpace(os.Getenv("HA_TOKEN"))
	if baseURL == "" {
		baseURL = strings.TrimSpace(cfg.HaURL)
	}
	if token == "" {
		token = strings.TrimSpace(cfg.HaToken)
	}
	if baseURL == "" || token == "" {
		home, _ := os.UserHomeDir()
		credsPath := filepath.Join(home, ".config", "homelab", "ha_creds.json")
		if raw, err := os.ReadFile(credsPath); err == nil {
			var obj map[string]any
			if json.Unmarshal(raw, &obj) == nil {
				if baseURL == "" {
					baseURL = firstNonEmptyStr(getArgStr(obj, "url"), getArgStr(obj, "base_url"))
				}
				if token == "" {
					token = firstNonEmptyStr(getArgStr(obj, "long_lived_token"), getArgStr(obj, "token"), getArgStr(obj, "access_token"))
				}
			}
		}
	}
	return strings.TrimRight(baseURL, "/"), token
}

func (r *HomeAssistantRoomEngine) loadLockedPlugs(cfg warpPeerConfig) map[string]bool {
	locked := make(map[string]bool)
	for _, p := range cfg.LockedPlugs {
		if t := strings.ToLower(strings.TrimSpace(p)); t != "" {
			locked[t] = true
		}
	}
	if r.prefsPath != "" {
		if raw, err := os.ReadFile(r.prefsPath); err == nil {
			var obj struct {
				LockedPlugs []string `json:"locked_plugs"`
			}
			if json.Unmarshal(raw, &obj) == nil {
				for _, p := range obj.LockedPlugs {
					if t := strings.ToLower(strings.TrimSpace(p)); t != "" {
						locked[t] = true
					}
				}
			}
		}
	}
	return locked
}

func (r *HomeAssistantRoomEngine) doHARequest(cfg warpPeerConfig, method, path string, payload any) ([]byte, error) {
	baseURL, token := r.resolveCredentials(cfg)
	if baseURL == "" || token == "" {
		return nil, errors.New("Home Assistant credentials not configured (set HA_URL/HA_TOKEN, ha_url/ha_token, or ~/.config/homelab/ha_creds.json)")
	}
	var bodyReader io.Reader
	if payload != nil {
		raw, err := json.Marshal(payload)
		if err != nil {
			return nil, err
		}
		bodyReader = bytes.NewReader(raw)
	}
	req, err := http.NewRequest(method, baseURL+path, bodyReader)
	if err != nil {
		return nil, err
	}
	req.Header.Set("Authorization", "Bearer "+token)
	req.Header.Set("Accept", "application/json")
	if payload != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	resp, err := r.httpClient.Do(req)
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()
	data, err := io.ReadAll(io.LimitReader(resp.Body, 4<<20))
	if err != nil {
		return nil, err
	}
	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		return data, fmt.Errorf("Home Assistant HTTP %d", resp.StatusCode)
	}
	return data, nil
}

func pctToRawBrightness(pct int) int {
	if pct <= 1 {
		return 1
	}
	if pct >= 100 {
		return 255
	}
	return clampInt(int(math.Round(float64(pct)*2.55)), 1, 255)
}

func (r *HomeAssistantRoomEngine) GetRoomState(cfg warpPeerConfig) RoomStateSnapshot {
	t0 := time.Now()
	locked := r.loadLockedPlugs(cfg)
	raw, err := r.doHARequest(cfg, http.MethodGet, "/api/states", nil)
	elapsed := time.Since(t0).Milliseconds()
	if err != nil {
		return RoomStateSnapshot{OK: false, Online: false, ElapsedMs: elapsed, Lights: []RoomLightInfo{}, Plugs: []RoomPlugInfo{}, Error: err.Error()}
	}
	var items []map[string]any
	if err := json.Unmarshal(raw, &items); err != nil {
		return RoomStateSnapshot{OK: false, Online: false, ElapsedMs: elapsed, Lights: []RoomLightInfo{}, Plugs: []RoomPlugInfo{}, Error: err.Error()}
	}
	byID := make(map[string]map[string]any, len(items))
	for _, it := range items {
		if eid := strings.ToLower(getArgStr(it, "entity_id")); eid != "" {
			byID[eid] = it
		}
	}

	var lights []RoomLightInfo
	var plugs []RoomPlugInfo

	for _, it := range items {
		eid := getArgStr(it, "entity_id")
		low := strings.ToLower(eid)
		attrs, _ := it["attributes"].(map[string]any)
		if attrs == nil {
			continue
		}
		state := strings.ToLower(getArgStr(it, "state"))
		avail := state != "unavailable" && state != "unknown" && state != ""
		isOn := state == "on"

		if strings.HasPrefix(low, "light.") {
			if _, isGroup := attrs["entity_id"].([]any); isGroup {
				continue
			}
			friendly := firstNonEmptyStr(getArgStr(attrs, "friendly_name"), eid[6:])
			kelvin := toInt(attrs["color_temp_kelvin"], 2800)
			mode := firstNonEmptyStr(getArgStr(attrs, "color_mode"), "color_temp")
			rawBri := toInt(attrs["brightness"], map[bool]int{true: 255, false: 0}[isOn])
			pct := 0
			if rawBri == 1 {
				pct = 1
			} else if rawBri > 1 {
				pct = clampInt(int(math.Round(float64(rawBri)*100.0/255.0)), 1, 100)
			}
			var rgb []int
			if rawRGB, ok := attrs["rgb_color"].([]any); ok && len(rawRGB) == 3 {
				rgb = []int{toInt(rawRGB[0], 0), toInt(rawRGB[1], 0), toInt(rawRGB[2], 0)}
			}
			lights = append(lights, RoomLightInfo{
				EntityID: eid, FriendlyName: friendly, IsOn: isOn, IsAvailable: avail,
				BrightnessPct: pct, ColorTempKelvin: kelvin, ColorMode: mode, RgbColor: rgb,
			})
		} else if strings.HasPrefix(low, "switch.") {
			slug := low[7:]
			powerID := "sensor." + slug + "_power"
			powerItem, ok := byID[powerID]
			if !ok {
				continue
			}
			friendly := firstNonEmptyStr(getArgStr(attrs, "friendly_name"), slug)
			watts, _ := strconv.ParseFloat(getArgStr(powerItem, "state"), 64)
			if watts < 0.05 {
				watts = 0
			}
			var kwh float64
			if kItem, ok := byID["sensor."+slug+"_total_daily_energy"]; ok {
				kwh, _ = strconv.ParseFloat(getArgStr(kItem, "state"), 64)
			}
			blueID := "number." + slug + "_blue_led_brightness"
			if _, hasBlue := byID[blueID]; !hasBlue {
				blueID = ""
			}
			plugs = append(plugs, RoomPlugInfo{
				EntityID: eid, Slug: slug, FriendlyName: friendly, IsOn: isOn, IsAvailable: avail,
				SafetyLocked: locked[low], PowerWatts: watts, DailyEnergyKwh: kwh, BlueLedEntityID: blueID,
			})
		}
	}

	sort.Slice(lights, func(i, j int) bool { return strings.ToLower(lights[i].FriendlyName) < strings.ToLower(lights[j].FriendlyName) })
	sort.Slice(plugs, func(i, j int) bool { return strings.ToLower(plugs[i].FriendlyName) < strings.ToLower(plugs[j].FriendlyName) })
	return RoomStateSnapshot{OK: true, Online: true, ElapsedMs: elapsed, Lights: lights, Plugs: plugs}
}

func (r *HomeAssistantRoomEngine) ControlLights(cfg warpPeerConfig, entityIDs []string, turnOn bool, brightnessPct *int, kelvin *int, rgb []int) (bool, string) {
	if len(entityIDs) == 0 {
		snap := r.GetRoomState(cfg)
		if !snap.Online {
			return false, snap.Error
		}
		for _, l := range snap.Lights {
			if l.IsAvailable {
				entityIDs = append(entityIDs, l.EntityID)
			}
		}
	}
	if len(entityIDs) == 0 {
		return false, "no light entities available"
	}
	payload := map[string]any{"entity_id": entityIDs}
	path := "/api/services/light/turn_off"
	if turnOn {
		path = "/api/services/light/turn_on"
		if brightnessPct != nil {
			payload["brightness"] = pctToRawBrightness(*brightnessPct)
		}
		if len(rgb) == 3 {
			payload["rgb_color"] = rgb
		} else if kelvin != nil {
			payload["color_temp_kelvin"] = clampInt(*kelvin, 2200, 6600)
		}
	}
	if _, err := r.doHARequest(cfg, http.MethodPost, path, payload); err != nil {
		return false, err.Error()
	}
	stateWord := "off"
	if turnOn {
		stateWord = "on"
	}
	return true, fmt.Sprintf("%d light(s) -> %s", len(entityIDs), stateWord)
}

// ControlPlug enforces the locked_plugs safety lock: refuses power-off for any locked plug.
func (r *HomeAssistantRoomEngine) ControlPlug(cfg warpPeerConfig, entityID string, turnOn bool) (bool, string) {
	clean := strings.TrimSpace(entityID)
	if clean == "" {
		return false, "missing_entity_id"
	}
	if !turnOn {
		locked := r.loadLockedPlugs(cfg)
		if locked[strings.ToLower(clean)] {
			return false, fmt.Sprintf("safety_lock_blocked: %s is locked against accidental power-off", clean)
		}
	}
	svc := "turn_off"
	if turnOn {
		svc = "turn_on"
	}
	if _, err := r.doHARequest(cfg, http.MethodPost, "/api/services/switch/"+svc, map[string]any{"entity_id": clean}); err != nil {
		return false, err.Error()
	}
	return true, fmt.Sprintf("%s -> %s", clean, map[bool]string{true: "on", false: "off"}[turnOn])
}

func (r *HomeAssistantRoomEngine) SetPlugBlueLeds(cfg warpPeerConfig, blueLedIDs []string, value int) (bool, string) {
	if len(blueLedIDs) == 0 {
		return true, "no plug LEDs"
	}
	if _, err := r.doHARequest(cfg, http.MethodPost, "/api/services/number/set_value", map[string]any{
		"entity_id": blueLedIDs,
		"value":     clampInt(value, 0, 100),
	}); err != nil {
		return false, err.Error()
	}
	return true, fmt.Sprintf("%d plug LED(s) -> %d%%", len(blueLedIDs), value)
}

// ApplyWholeRoomScene orchestrates Focus, Cinema, or Sleep concurrently across Displays, Sound, and Room Lights/Plugs.
func ApplyWholeRoomScene(
	cfg warpPeerConfig,
	sceneID string,
	dryRun bool,
	disp *LinuxDisplayEngine,
	aud *LinuxAudioEngine,
	room *HomeAssistantRoomEngine,
) (bool, map[string]any) {
	t0 := time.Now()
	sc, ok := findWholeRoomScene(sceneID)
	if !ok {
		return false, map[string]any{"ok": false, "error": "unknown_scene", "scene": sceneID}
	}
	if dryRun {
		return true, map[string]any{
			"ok":             true,
			"scene":          sc.ID,
			"dry_run":        true,
			"display_ok":     true,
			"display_detail": fmt.Sprintf("dry-run: off=%v nits=%.0f", sc.DisplaysOffKeepAwake, sc.DisplayNits),
			"audio_ok":       true,
			"audio_detail":   fmt.Sprintf("dry-run: preset=%s", sc.AudioEqPreset),
			"room_ok":        true,
			"room_detail":    fmt.Sprintf("dry-run: lights_on=%v blackout_leds=%v", sc.LightsOn, sc.BlackoutPlugLeds),
			"total_ms":       time.Since(t0).Milliseconds(),
		}
	}

	var wg sync.WaitGroup
	var dOk, aOk, rOk bool
	var dDet, aDet, rDet string

	wg.Add(3)
	go func() {
		defer wg.Done()
		if sc.DisplaysOffKeepAwake {
			dOk, dDet = disp.SetDisplaysPower(true, true, false)
		} else if sc.DisplayNits > 0 {
			dOk, _, dDet = disp.SetTargetNits(sc.DisplayNits, cfg.AgentMinNits, cfg.AgentMaxNits)
		} else {
			dOk, dDet = true, "unchanged"
		}
	}()

	go func() {
		defer wg.Done()
		if strings.TrimSpace(cfg.SonosIP) == "" {
			aOk, aDet = true, "skipped (sonos_ip not configured)"
			return
		}
		var notes []string
		okAll := true
		if sc.AudioMute != nil {
			okM, detM := aud.SetMute(cfg, *sc.AudioMute)
			okAll = okAll && okM
			notes = append(notes, detM)
		}
		if sc.AudioVolume != nil {
			okV, _, detV := aud.SetVolume(cfg, *sc.AudioVolume)
			okAll = okAll && okV
			notes = append(notes, detV)
		}
		okMd, detMd := aud.SetModes(cfg, AudioModeUpdate{
			NightMode:         sc.AudioNightMode,
			SpeechEnhancement: sc.AudioSpeechEnhancement,
			EqPreset:          sc.AudioEqPreset,
		})
		okAll = okAll && okMd
		notes = append(notes, detMd)
		aOk, aDet = okAll, strings.Join(notes, " · ")
	}()

	go func() {
		defer wg.Done()
		baseURL, tok := room.resolveCredentials(cfg)
		if baseURL == "" || tok == "" {
			rOk, rDet = true, "skipped (HA not configured)"
			return
		}
		snap := room.GetRoomState(cfg)
		if !snap.Online {
			rOk, rDet = false, snap.Error
			return
		}
		var lightIDs []string
		for _, l := range snap.Lights {
			if l.IsAvailable {
				lightIDs = append(lightIDs, l.EntityID)
			}
		}
		var notes []string
		okAll := true
		if len(lightIDs) > 0 {
			var briPtr, kelPtr *int
			if sc.LightsBrightnessPct > 0 {
				v := sc.LightsBrightnessPct
				briPtr = &v
			}
			if sc.LightsKelvin > 0 {
				v := sc.LightsKelvin
				kelPtr = &v
			}
			okL, detL := room.ControlLights(cfg, lightIDs, sc.LightsOn, briPtr, kelPtr, sc.LightsRGB)
			okAll = okAll && okL
			notes = append(notes, detL)
		}
		if sc.BlackoutPlugLeds {
			var blueIDs []string
			for _, p := range snap.Plugs {
				if p.BlueLedEntityID != "" {
					blueIDs = append(blueIDs, p.BlueLedEntityID)
				}
			}
			if len(blueIDs) > 0 {
				okB, detB := room.SetPlugBlueLeds(cfg, blueIDs, 0)
				okAll = okAll && okB
				notes = append(notes, detB)
			}
		}
		rOk = okAll
		if len(notes) == 0 {
			rDet = "room unchanged"
		} else {
			rDet = strings.Join(notes, " · ")
		}
	}()

	wg.Wait()
	return dOk || aOk || rOk, map[string]any{
		"ok":             dOk || aOk || rOk,
		"scene":          sc.ID,
		"dry_run":        false,
		"display_ok":     dOk,
		"display_detail": dDet,
		"audio_ok":       aOk,
		"audio_detail":   aDet,
		"room_ok":        rOk,
		"room_detail":    rDet,
		"total_ms":       time.Since(t0).Milliseconds(),
	}
}
