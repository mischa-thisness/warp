package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"
)

func TestBlinkFramingAndLoopbackStream(t *testing.T) {
	// 4.0ms @ 48kHz stereo int16 = 192 frames * 4B = 768B + 16B header = 784B
	pcm16 := make([]byte, BlinkPacketFrames*4)
	for i := range pcm16 {
		pcm16[i] = byte(i & 0xFF)
	}
	pkt16 := EncodeBlinkPacket(BlinkHeader{
		Version:    BlinkVersion,
		Flags:      0,
		Frames:     BlinkPacketFrames,
		Seq:        42,
		SampleRate: BlinkSampleRate,
	}, pcm16)
	if len(pkt16) != 784 {
		t.Fatalf("int16 BLNK length = %d, want 784", len(pkt16))
	}
	h16, dec16, err := DecodeBlinkPacket(pkt16)
	if err != nil {
		t.Fatalf("DecodeBlinkPacket int16: %v", err)
	}
	if h16.Version != 1 || h16.Frames != 192 || h16.Seq != 42 || h16.SampleRate != 48000 {
		t.Fatalf("unexpected decoded header: %+v", h16)
	}
	if !bytes.Equal(dec16, pcm16) {
		t.Fatalf("decoded int16 PCM mismatch")
	}

	// 4.0ms @ 48kHz stereo int24 = 192 frames * 6B = 1152B + 16B header = 1168B
	pcm24 := make([]byte, BlinkPacketFrames*6)
	pkt24 := EncodeBlinkPacket(BlinkHeader{
		Version:    BlinkVersion,
		Flags:      BlinkFlagPcm24 | BlinkFlagPixel,
		Frames:     BlinkPacketFrames,
		Seq:        99,
		SampleRate: BlinkSampleRate,
	}, pcm24)
	if len(pkt24) != 1168 {
		t.Fatalf("int24 BLNK length = %d, want 1168", len(pkt24))
	}
	h24, dec24, err := DecodeBlinkPacket(pkt24)
	if err != nil {
		t.Fatalf("DecodeBlinkPacket int24: %v", err)
	}
	if h24.Flags&(BlinkFlagPcm24|BlinkFlagPixel) != (BlinkFlagPcm24 | BlinkFlagPixel) || len(dec24) != 1152 {
		t.Fatalf("unexpected int24 decode: %+v len=%d", h24, len(dec24))
	}

	// Negative cases: short, bad magic, bad version, truncated payload
	if _, _, err := DecodeBlinkPacket([]byte("short")); err == nil {
		t.Fatalf("expected error on short packet")
	}
	badMagic := append([]byte(nil), pkt16...)
	badMagic[0] = 'X'
	if _, _, err := DecodeBlinkPacket(badMagic); err == nil {
		t.Fatalf("expected error on bad magic")
	}
	badVer := append([]byte(nil), pkt16...)
	badVer[4] = 9
	if _, _, err := DecodeBlinkPacket(badVer); err == nil {
		t.Fatalf("expected error on bad version")
	}
	if _, _, err := DecodeBlinkPacket(pkt16[:100]); err == nil {
		t.Fatalf("expected error on truncated payload")
	}

	// Live loopback UDP StreamPCMChunkToPeer check
	udpSrv, err := net.ListenUDP("udp4", &net.UDPAddr{IP: net.IPv4(127, 0, 0, 1), Port: 0})
	if err != nil {
		t.Fatalf("ListenUDP: %v", err)
	}
	defer udpSrv.Close()

	aud := newLinuxAudioEngine()
	if err := aud.StreamPCMChunkToPeer(udpSrv.LocalAddr().String(), pcm16, 0); err != nil {
		t.Fatalf("StreamPCMChunkToPeer: %v", err)
	}
	rx := make([]byte, 1500)
	_ = udpSrv.SetReadDeadline(time.Now().Add(time.Second))
	n, _, err := udpSrv.ReadFromUDP(rx)
	if err != nil {
		t.Fatalf("ReadFromUDP: %v", err)
	}
	hRx, _, err := DecodeBlinkPacket(rx[:n])
	if err != nil || hRx.Seq != 1 || hRx.Frames != BlinkPacketFrames {
		t.Fatalf("loopback BLNK packet decode failed: h=%+v err=%v", hRx, err)
	}
}

func TestSonosUPnPSOAPEnvelopeAndMockSpeaker(t *testing.T) {
	env := BuildSonosSOAPEnvelope("RenderingControl", "SetVolume", "<InstanceID>0</InstanceID><Channel>Master</Channel><DesiredVolume>28</DesiredVolume>")
	if !strings.Contains(env, `xmlns:u="urn:schemas-upnp-org:service:RenderingControl:1"`) || !strings.Contains(env, "<DesiredVolume>28</DesiredVolume>") {
		t.Fatalf("unexpected SOAP envelope: %s", env)
	}
	if decodeHTAudioInCode(83886098) != "Dolby Atmos" || decodeHTAudioInCode(2) != "Stereo PCM 2.0" {
		t.Fatalf("decodeHTAudioInCode mismatch")
	}

	var mu sync.Mutex
	curVol := 22
	curMute := 0
	curNight := 0
	curSpeech := 1
	curURI := "x-sonos-htastream:RINCON_TEST001:spdif"
	playCount := 0

	sonosSrv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		mu.Lock()
		defer mu.Unlock()
		if r.URL.Path == "/status/zp" {
			_, _ = io.WriteString(w, `<ZPSupportInfo><ZPInfo><ZoneName>Desk Beam</ZoneName><SoftwareVersion>85.0</SoftwareVersion><LocalUID>RINCON_TEST001</LocalUID><HTAudioInCode>2</HTAudioInCode></ZPInfo></ZPSupportInfo>`)
			return
		}
		bodyBytes, _ := io.ReadAll(r.Body)
		body := string(bodyBytes)
		action := r.Header.Get("SOAPACTION")
		switch {
		case strings.Contains(action, "#GetVolume"):
			_, _ = fmt.Fprintf(w, `<CurrentVolume>%d</CurrentVolume>`, curVol)
		case strings.Contains(action, "#SetVolume"):
			if v, ok := xmlExtractTag(body, "DesiredVolume"); ok {
				_, _ = fmt.Sscanf(v, "%d", &curVol)
			}
			_, _ = io.WriteString(w, `<u:SetVolumeResponse/>`)
		case strings.Contains(action, "#GetMute"):
			_, _ = fmt.Fprintf(w, `<CurrentMute>%d</CurrentMute>`, curMute)
		case strings.Contains(action, "#SetMute"):
			if v, ok := xmlExtractTag(body, "DesiredMute"); ok {
				_, _ = fmt.Sscanf(v, "%d", &curMute)
			}
			_, _ = io.WriteString(w, `<u:SetMuteResponse/>`)
		case strings.Contains(action, "#GetTransportInfo"):
			_, _ = io.WriteString(w, `<CurrentTransportState>PLAYING</CurrentTransportState>`)
		case strings.Contains(action, "#GetMediaInfo"):
			_, _ = fmt.Fprintf(w, `<CurrentURI>%s</CurrentURI>`, curURI)
		case strings.Contains(action, "#GetEQ"):
			if strings.Contains(body, "<EQType>NightMode</EQType>") {
				_, _ = fmt.Fprintf(w, `<CurrentValue>%d</CurrentValue>`, curNight)
			} else {
				_, _ = fmt.Fprintf(w, `<CurrentValue>%d</CurrentValue>`, curSpeech)
			}
		case strings.Contains(action, "#SetEQ"):
			if strings.Contains(body, "<EQType>NightMode</EQType>") {
				if v, ok := xmlExtractTag(body, "DesiredValue"); ok {
					_, _ = fmt.Sscanf(v, "%d", &curNight)
				}
			} else if strings.Contains(body, "<EQType>DialogLevel</EQType>") {
				if v, ok := xmlExtractTag(body, "DesiredValue"); ok {
					_, _ = fmt.Sscanf(v, "%d", &curSpeech)
				}
			}
			_, _ = io.WriteString(w, `<u:SetEQResponse/>`)
		case strings.Contains(action, "#GetLoudness"):
			_, _ = io.WriteString(w, `<CurrentLoudness>1</CurrentLoudness>`)
		case strings.Contains(action, "#GetBass"):
			_, _ = io.WriteString(w, `<CurrentBass>2</CurrentBass>`)
		case strings.Contains(action, "#GetTreble"):
			_, _ = io.WriteString(w, `<CurrentTreble>1</CurrentTreble>`)
		case strings.Contains(action, "#SetAVTransportURI"):
			if v, ok := xmlExtractTag(body, "CurrentURI"); ok {
				curURI = v
			}
			_, _ = io.WriteString(w, `<u:SetAVTransportURIResponse/>`)
		case strings.Contains(action, "#Play"):
			playCount++
			_, _ = io.WriteString(w, `<u:PlayResponse/>`)
		default:
			_, _ = io.WriteString(w, `<ok/>`)
		}
	}))
	defer sonosSrv.Close()

	cfg := defaultWarpPeerConfig()
	cfg.SonosIP = sonosSrv.URL
	cfg.AgentMaxVolume = 40

	aud := newLinuxAudioEngine()
	st := aud.GetStatus(cfg)
	if !st.Online || st.RoomName != "Desk Beam" || st.Volume != 22 || !st.IsOpticalSource || !st.SpeechEnhancement {
		t.Fatalf("unexpected initial Sonos status: %+v", st)
	}

	// Enforce agent_max_volume ceiling (requesting 85 clamps to 40)
	ok, applied, _ := aud.SetVolume(cfg, 85)
	if !ok || applied != 40 {
		t.Fatalf("SetVolume cap failed: ok=%v applied=%d", ok, applied)
	}
	if ok, _ := aud.SetMute(cfg, true); !ok {
		t.Fatalf("SetMute failed")
	}
	nightOn := true
	if ok, _ := aud.SetModes(cfg, AudioModeUpdate{NightMode: &nightOn, PlayURI: "http://127.0.0.1/chime.mp3"}); !ok {
		t.Fatalf("SetModes failed")
	}

	st2 := aud.GetStatus(cfg)
	if st2.Volume != 40 || !st2.Muted || !st2.NightMode || playCount != 1 {
		t.Fatalf("post-mutation Sonos status mismatch: %+v playCount=%d", st2, playCount)
	}
}

func TestHomeAssistantSafetyLockWholeRoomSceneAndMCPDispatch(t *testing.T) {
	var mu sync.Mutex
	var serviceCalls []string

	haSrv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != "Bearer test-ha-token" {
			w.WriteHeader(http.StatusUnauthorized)
			return
		}
		if r.Method == http.MethodGet && r.URL.Path == "/api/states" {
			states := []map[string]any{
				{
					"entity_id": "light.desk_lamp",
					"state":     "on",
					"attributes": map[string]any{
						"friendly_name":     "Desk Lamp",
						"brightness":        200,
						"color_temp_kelvin": 3000,
						"color_mode":        "color_temp",
					},
				},
				{
					"entity_id":  "switch.desk_ups_plug",
					"state":      "on",
					"attributes": map[string]any{"friendly_name": "Desk UPS"},
				},
				{
					"entity_id":  "sensor.desk_ups_plug_power",
					"state":      "142.5",
					"attributes": map[string]any{},
				},
				{
					"entity_id":  "number.desk_ups_plug_blue_led_brightness",
					"state":      "50",
					"attributes": map[string]any{},
				},
				{
					"entity_id":  "switch.accent_strip",
					"state":      "on",
					"attributes": map[string]any{"friendly_name": "Accent Strip"},
				},
				{
					"entity_id":  "sensor.accent_strip_power",
					"state":      "8.4",
					"attributes": map[string]any{},
				},
			}
			_ = json.NewEncoder(w).Encode(states)
			return
		}
		if r.Method == http.MethodPost && strings.HasPrefix(r.URL.Path, "/api/services/") {
			body, _ := io.ReadAll(r.Body)
			mu.Lock()
			serviceCalls = append(serviceCalls, r.URL.Path+"|"+strings.TrimSpace(string(body)))
			mu.Unlock()
			_, _ = io.WriteString(w, `[]`)
			return
		}
		w.WriteHeader(http.StatusNotFound)
	}))
	defer haSrv.Close()

	// Synthetic DRM HDMI EDID directory for HeadlessWayland inspection
	drmDir := t.TempDir()
	hdmiDir := filepath.Join(drmDir, "card0-HDMI-A-1")
	if err := os.MkdirAll(hdmiDir, 0755); err != nil {
		t.Fatalf("MkdirAll: %v", err)
	}
	_ = os.WriteFile(filepath.Join(hdmiDir, "status"), []byte("connected\n"), 0644)
	_ = os.WriteFile(filepath.Join(hdmiDir, "edid"), make([]byte, 128), 0644)

	cfgPath := filepath.Join(t.TempDir(), "config.json")
	cfg := defaultWarpPeerConfig()
	cfg.HaURL = haSrv.URL
	cfg.HaToken = "test-ha-token"
	cfg.LockedPlugs = []string{"switch.desk_ups_plug"}
	if err := saveWarpPeerConfig(cfgPath, cfg); err != nil {
		t.Fatalf("saveWarpPeerConfig: %v", err)
	}

	srv := newMCPServer(nil, cfgPath)
	srv.disp.drmBasePath = drmDir
	srv.room.prefsPath = "" // isolate from host ~/.config/homelab/lights_prefs.json
	ts := httptest.NewServer(srv.handler())
	defer ts.Close()

	postTool := func(name string, args map[string]any) (bool, map[string]any) {
		raw, _ := json.Marshal(map[string]any{
			"jsonrpc": "2.0", "id": 1, "method": "tools/call",
			"params": map[string]any{"name": name, "arguments": args},
		})
		resp, err := http.Post(ts.URL+"/mcp", "application/json", bytes.NewReader(raw))
		if err != nil {
			t.Fatalf("POST /mcp %s: %v", name, err)
		}
		defer resp.Body.Close()
		var out map[string]any
		_ = json.NewDecoder(resp.Body).Decode(&out)
		res := out["result"].(map[string]any)
		isErr, _ := res["isError"].(bool)
		sc, _ := res["structuredContent"].(map[string]any)
		return !isErr, sc
	}

	// 1. Display status verifies synthetic HDMI EDID awareness
	ok, dispRes := postTool("warp_display_status", map[string]any{})
	if !ok {
		t.Fatalf("warp_display_status failed: %v", dispRes)
	}
	hl := dispRes["headless_wayland"].(map[string]any)
	if hl["hdmi_edid_detected"] != true {
		t.Fatalf("expected hdmi_edid_detected=true, got %+v", hl)
	}

	// 2. Display set nits with preset
	ok, nitsRes := postTool("warp_display_set_nits", map[string]any{"preset": "night"})
	if !ok || nitsRes["target_nits"].(float64) != 90 {
		t.Fatalf("warp_display_set_nits night failed: %v", nitsRes)
	}

	// 3. Room status discovers 1 light + 2 plugs (1 locked)
	ok, roomRes := postTool("warp_room_lights", map[string]any{"action": "status"})
	if !ok || roomRes["online"] != true {
		t.Fatalf("warp_room_lights status failed: %v", roomRes)
	}
	plugs := roomRes["plugs"].([]any)
	if len(plugs) != 2 {
		t.Fatalf("expected 2 plugs, got %d", len(plugs))
	}

	// 4. Safety-lock MUST refuse turning off locked plug
	ok, lockRes := postTool("warp_room_plugs", map[string]any{"action": "off", "entity_id": "switch.desk_ups_plug"})
	if ok || !strings.Contains(fmt.Sprintf("%v", lockRes["detail"]), "safety_lock_blocked") {
		t.Fatalf("expected safety_lock_blocked for locked plug, got ok=%v res=%v", ok, lockRes)
	}

	// 5. Turning off unlocked plug succeeds
	ok, unlockRes := postTool("warp_room_plugs", map[string]any{"action": "off", "entity_id": "switch.accent_strip"})
	if !ok {
		t.Fatalf("expected unlocked plug off to succeed: %v", unlockRes)
	}

	// 6. Atomic Whole-Room Scene "sleep" turns off lights + blacks out plug LEDs without touching locked plug switch
	ok, sleepRes := postTool("warp_scene_apply", map[string]any{"scene": "sleep"})
	if !ok || sleepRes["room_ok"] != true || sleepRes["display_ok"] != true {
		t.Fatalf("warp_scene_apply sleep failed: %v", sleepRes)
	}
	mu.Lock()
	callsCopy := append([]string(nil), serviceCalls...)
	mu.Unlock()
	joined := strings.Join(callsCopy, "\n")
	if !strings.Contains(joined, "/api/services/light/turn_off") || !strings.Contains(joined, "/api/services/number/set_value") {
		t.Fatalf("expected sleep scene to call light/turn_off and number/set_value, got:\n%s", joined)
	}
	if strings.Contains(joined, "switch.desk_ups_plug") {
		t.Fatalf("locked plug switch.desk_ups_plug MUST NEVER be switched off during sleep scene:\n%s", joined)
	}

	// 7. Dry-run scene + REST endpoint sanity check
	ok, dryRes := postTool("warp_room_scene", map[string]any{"action": "apply", "scene": "cinema", "dry_run": true})
	if !ok || dryRes["dry_run"] != true {
		t.Fatalf("dry-run cinema scene failed: %v", dryRes)
	}

	// 8. Verify ha_token is redacted in /api/v1/config
	rCfg, err := http.Get(ts.URL + "/api/v1/config")
	if err != nil {
		t.Fatalf("GET /api/v1/config: %v", err)
	}
	defer rCfg.Body.Close()
	var cfgMap map[string]any
	_ = json.NewDecoder(rCfg.Body).Decode(&cfgMap)
	if cfgMap["ha_token"] != "***REDACTED***" {
		t.Fatalf("expected ha_token redacted, got %v", cfgMap["ha_token"])
	}
}
