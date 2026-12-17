package main

import (
	"bytes"
	"encoding/binary"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"time"
)

// BLNK UDP :18422 Wire Protocol v1 constants (1:1 parity with BeamWin / Beam.app).
// 16-byte header: ["BLNK"(4), ver=1(1), flags(1), frames(u16LE)=192, seq(u32LE), sr(u32LE)=48000]
// followed by interleaved int16 LE stereo (768B -> 784B total for 4.0ms @ 48 kHz) or int24 LE stereo.
const (
	BlinkAudioPort    = 18422
	BlinkCtrlPort     = 18423
	BlinkHeaderSize   = 16
	BlinkVersion      = 1
	BlinkSampleRate   = 48000
	BlinkPacketFrames = 192 // 4.0 ms @ 48 kHz
	BlinkFlagPixel    = 0x01
	BlinkFlagPcm24    = 0x02

	PipeWireSinkName = "warp_sonos_beam"
	PipeWireSinkDesc = "Warp Sonos Beam"
)

type BlinkHeader struct {
	Version    uint8
	Flags      uint8
	Frames     uint16
	Seq        uint32
	SampleRate uint32
}

// EncodeBlinkPacket builds a binary BLNK v1 UDP packet (16B header + PCM payload).
func EncodeBlinkPacket(h BlinkHeader, pcm []byte) []byte {
	if h.Version == 0 {
		h.Version = BlinkVersion
	}
	if h.SampleRate == 0 {
		h.SampleRate = BlinkSampleRate
	}
	out := make([]byte, BlinkHeaderSize+len(pcm))
	out[0] = 'B'
	out[1] = 'L'
	out[2] = 'N'
	out[3] = 'K'
	out[4] = h.Version
	out[5] = h.Flags
	binary.LittleEndian.PutUint16(out[6:8], h.Frames)
	binary.LittleEndian.PutUint32(out[8:12], h.Seq)
	binary.LittleEndian.PutUint32(out[12:16], h.SampleRate)
	copy(out[BlinkHeaderSize:], pcm)
	return out
}

// DecodeBlinkPacket validates and unpacks a BLNK v1 UDP packet.
func DecodeBlinkPacket(pkt []byte) (BlinkHeader, []byte, error) {
	if len(pkt) < BlinkHeaderSize {
		return BlinkHeader{}, nil, errors.New("blink packet shorter than 16 bytes")
	}
	if pkt[0] != 'B' || pkt[1] != 'L' || pkt[2] != 'N' || pkt[3] != 'K' {
		return BlinkHeader{}, nil, errors.New("invalid blink magic")
	}
	if pkt[4] != BlinkVersion {
		return BlinkHeader{}, nil, fmt.Errorf("unsupported blink version %d", pkt[4])
	}
	h := BlinkHeader{
		Version:    pkt[4],
		Flags:      pkt[5],
		Frames:     binary.LittleEndian.Uint16(pkt[6:8]),
		Seq:        binary.LittleEndian.Uint32(pkt[8:12]),
		SampleRate: binary.LittleEndian.Uint32(pkt[12:16]),
	}
	bytesPerFrame := 4
	if h.Flags&BlinkFlagPcm24 != 0 {
		bytesPerFrame = 6
	}
	expectedPayload := int(h.Frames) * bytesPerFrame
	if len(pkt)-BlinkHeaderSize < expectedPayload {
		return BlinkHeader{}, nil, fmt.Errorf("truncated blink payload: got %d need %d", len(pkt)-BlinkHeaderSize, expectedPayload)
	}
	return h, pkt[BlinkHeaderSize : BlinkHeaderSize+expectedPayload], nil
}

// SonosEqPreset mirrors BeamWin/Beam.app presets.
type SonosEqPreset struct {
	ID       string
	Bass     int
	Treble   int
	Height   int
	Loudness bool
	Night    bool
	Speech   bool
}

var sonosEqPresets = map[string]SonosEqPreset{
	"flat":   {ID: "flat", Bass: 0, Treble: 0, Height: 0, Loudness: true, Night: false, Speech: false},
	"cinema": {ID: "cinema", Bass: 4, Treble: 2, Height: 3, Loudness: true, Night: false, Speech: true},
	"night":  {ID: "night", Bass: -3, Treble: 1, Height: 0, Loudness: false, Night: true, Speech: true},
	"music":  {ID: "music", Bass: 3, Treble: 3, Height: 1, Loudness: true, Night: false, Speech: false},
	"voice":  {ID: "voice", Bass: -2, Treble: 2, Height: 0, Loudness: false, Night: false, Speech: true},
}

type SonosStatusSnapshot struct {
	Online            bool   `json:"online"`
	SpeakerEndpoint   string `json:"speaker_endpoint"`
	RoomName          string `json:"room_name"`
	Firmware          string `json:"firmware"`
	Rincon            string `json:"rincon"`
	TransportState    string `json:"transport_state"`
	AudioInLabel      string `json:"audio_in_label"`
	IsOpticalSource   bool   `json:"is_optical_source"`
	Volume            int    `json:"volume"`
	Muted             bool   `json:"muted"`
	Bass              int    `json:"bass"`
	Treble            int    `json:"treble"`
	HeightLevel       int    `json:"height_level"`
	Loudness          bool   `json:"loudness"`
	NightMode         bool   `json:"night_mode"`
	SpeechEnhancement bool   `json:"speech_enhancement"`
	PipeWireSinkReady bool   `json:"pipewire_sink_ready"`
	PipeWireSinkName  string `json:"pipewire_sink_name"`
	BlinkAudioPort    int    `json:"blink_audio_port"`
	BlinkPacketsTx    uint64 `json:"blink_packets_tx"`
	Error             string `json:"error,omitempty"`
}

// LinuxAudioEngine manages:
// 1. PipeWire virtual sink ("Warp Sonos Beam") on Linux (Omarchy + headless Linux hosts)
// 2. 4ms BLNK UDP :18422 PCM packetizer/streamer toward a paired Beam host
// 3. Pure-stdlib Sonos UPnP/SOAP :1400 controller (volume, mute, Night Sound, Speech Enhancement, EQ, Optical, TTS/chime URI)
type LinuxAudioEngine struct {
	httpClient *http.Client
	mu         sync.Mutex
	rincon     string
	txSeq      atomic.Uint32
	txPackets  atomic.Uint64
}

func newLinuxAudioEngine() *LinuxAudioEngine {
	return &LinuxAudioEngine{
		httpClient: &http.Client{Timeout: 2500 * time.Millisecond},
	}
}

func normalizeSonosBaseURL(raw string) string {
	s := strings.TrimSpace(raw)
	if s == "" {
		return ""
	}
	if strings.HasPrefix(s, "http://") || strings.HasPrefix(s, "https://") {
		return strings.TrimRight(s, "/")
	}
	if strings.Contains(s, ":") {
		return "http://" + s
	}
	return "http://" + s + ":1400"
}

// BuildSonosSOAPEnvelope creates a valid UPnP AV SOAP 1.1 XML envelope.
func BuildSonosSOAPEnvelope(service, action, innerXML string) string {
	return fmt.Sprintf(
		`<?xml version="1.0" encoding="utf-8"?>`+
			`<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" s:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">`+
			`<s:Body><u:%s xmlns:u="urn:schemas-upnp-org:service:%s:1">%s</u:%s></s:Body>`+
			`</s:Envelope>`,
		action, service, innerXML, action,
	)
}

func xmlEscape(s string) string {
	r := strings.NewReplacer("&", "&amp;", "<", "&lt;", ">", "&gt;", "\"", "&quot;")
	return r.Replace(s)
}

func xmlExtractTag(xmlStr, tag string) (string, bool) {
	open := "<" + tag + ">"
	closeTag := "</" + tag + ">"
	i := strings.Index(xmlStr, open)
	if i < 0 {
		if strings.Contains(xmlStr, "<"+tag+"/>") || strings.Contains(xmlStr, "<"+tag+" />") {
			return "", true
		}
		return "", false
	}
	start := i + len(open)
	end := strings.Index(xmlStr[start:], closeTag)
	if end < 0 {
		return "", false
	}
	return strings.TrimSpace(xmlStr[start : start+end]), true
}

func decodeHTAudioInCode(code int) string {
	switch code {
	case 0:
		return "No Signal"
	case 2, 33554434:
		return "Stereo PCM 2.0"
	case 7:
		return "Dolby 2.0"
	case 18, 33554450:
		return "Dolby 5.1"
	case 21:
		return "Other Source"
	case 22, 33554454:
		return "Silence"
	case 50331650:
		return "LPCM 5.1"
	case 50331654:
		return "LPCM 7.1"
	case 83886098, 117440530, 150994962:
		return "Dolby Atmos"
	default:
		return fmt.Sprintf("Code %d", code)
	}
}

func (a *LinuxAudioEngine) soapCall(baseURL, path, service, action, body string) (string, error) {
	if baseURL == "" {
		return "", errors.New("sonos speaker IP not configured")
	}
	xmlPayload := BuildSonosSOAPEnvelope(service, action, body)
	req, err := http.NewRequest(http.MethodPost, baseURL+path, bytes.NewBufferString(xmlPayload))
	if err != nil {
		return "", err
	}
	req.Header.Set("Content-Type", `text/xml; charset="utf-8"`)
	req.Header.Set("SOAPACTION", fmt.Sprintf(`"urn:schemas-upnp-org:service:%s:1#%s"`, service, action))
	resp, err := a.httpClient.Do(req)
	if err != nil {
		return "", err
	}
	defer resp.Body.Close()
	raw, err := io.ReadAll(io.LimitReader(resp.Body, 262144))
	if err != nil {
		return "", err
	}
	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		return string(raw), fmt.Errorf("sonos SOAP HTTP %d", resp.StatusCode)
	}
	return string(raw), nil
}

func (a *LinuxAudioEngine) httpGet(baseURL, path string) (string, error) {
	if baseURL == "" {
		return "", errors.New("sonos speaker IP not configured")
	}
	resp, err := a.httpClient.Get(baseURL + path)
	if err != nil {
		return "", err
	}
	defer resp.Body.Close()
	raw, err := io.ReadAll(io.LimitReader(resp.Body, 262144))
	if err != nil {
		return "", err
	}
	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		return string(raw), fmt.Errorf("sonos GET HTTP %d", resp.StatusCode)
	}
	return string(raw), nil
}

func (a *LinuxAudioEngine) EnsurePipeWireVirtualSink() (bool, string) {
	return platformEnsurePipeWireSink()
}

// StreamPCMChunkToPeer sends a 4ms (192-frame) stereo int16 PCM chunk over BLNK UDP :18422.
func (a *LinuxAudioEngine) StreamPCMChunkToPeer(peerAddr string, pcmInt16 []byte, flags uint8) error {
	if strings.TrimSpace(peerAddr) == "" {
		return errors.New("beam link peer address is empty")
	}
	if !strings.Contains(peerAddr, ":") {
		peerAddr = fmt.Sprintf("%s:%d", strings.TrimSpace(peerAddr), BlinkAudioPort)
	}
	ua, err := net.ResolveUDPAddr("udp4", peerAddr)
	if err != nil {
		return err
	}
	conn, err := net.DialUDP("udp4", nil, ua)
	if err != nil {
		return err
	}
	defer conn.Close()

	frames := uint16(len(pcmInt16) / 4)
	if flags&BlinkFlagPcm24 != 0 {
		frames = uint16(len(pcmInt16) / 6)
	}
	pkt := EncodeBlinkPacket(BlinkHeader{
		Version:    BlinkVersion,
		Flags:      flags,
		Frames:     frames,
		Seq:        a.txSeq.Add(1),
		SampleRate: BlinkSampleRate,
	}, pcmInt16)
	_, err = conn.Write(pkt)
	if err == nil {
		a.txPackets.Add(1)
	}
	return err
}

func (a *LinuxAudioEngine) GetStatus(cfg warpPeerConfig) SonosStatusSnapshot {
	baseURL := normalizeSonosBaseURL(cfg.SonosIP)
	snap := SonosStatusSnapshot{
		SpeakerEndpoint:   baseURL,
		RoomName:          "Beam",
		Rincon:            cfg.SonosRincon,
		TransportState:    "STOPPED",
		AudioInLabel:      "Offline",
		PipeWireSinkReady: platformIsPipeWireSinkPresent(),
		PipeWireSinkName:  PipeWireSinkName,
		BlinkAudioPort:    BlinkAudioPort,
		BlinkPacketsTx:    a.txPackets.Load(),
	}
	if baseURL == "" {
		snap.Error = "sonos_ip not configured"
		return snap
	}

	zp, err := a.httpGet(baseURL, "/status/zp")
	if err != nil || !strings.Contains(zp, "<ZPSupportInfo") {
		if err != nil {
			snap.Error = err.Error()
		} else {
			snap.Error = "invalid ZPSupportInfo response"
		}
		return snap
	}
	snap.Online = true
	if v, ok := xmlExtractTag(zp, "ZoneName"); ok && v != "" {
		snap.RoomName = v
	}
	if v, ok := xmlExtractTag(zp, "SoftwareVersion"); ok {
		snap.Firmware = v
	}
	if v, ok := xmlExtractTag(zp, "LocalUID"); ok && v != "" {
		snap.Rincon = v
		a.mu.Lock()
		a.rincon = v
		a.mu.Unlock()
	}
	if v, ok := xmlExtractTag(zp, "HTAudioInCode"); ok {
		if code, cerr := strconv.Atoi(v); cerr == nil {
			snap.AudioInLabel = decodeHTAudioInCode(code)
		}
	}

	if r, err := a.soapCall(baseURL, "/MediaRenderer/RenderingControl/Control", "RenderingControl", "GetVolume", "<InstanceID>0</InstanceID><Channel>Master</Channel>"); err == nil {
		if v, ok := xmlExtractTag(r, "CurrentVolume"); ok {
			snap.Volume, _ = strconv.Atoi(v)
		}
	}
	if r, err := a.soapCall(baseURL, "/MediaRenderer/RenderingControl/Control", "RenderingControl", "GetMute", "<InstanceID>0</InstanceID><Channel>Master</Channel>"); err == nil {
		if v, ok := xmlExtractTag(r, "CurrentMute"); ok {
			snap.Muted = v == "1"
		}
	}
	if r, err := a.soapCall(baseURL, "/MediaRenderer/AVTransport/Control", "AVTransport", "GetTransportInfo", "<InstanceID>0</InstanceID>"); err == nil {
		if v, ok := xmlExtractTag(r, "CurrentTransportState"); ok {
			snap.TransportState = v
		}
	}
	if r, err := a.soapCall(baseURL, "/MediaRenderer/AVTransport/Control", "AVTransport", "GetMediaInfo", "<InstanceID>0</InstanceID>"); err == nil {
		if v, ok := xmlExtractTag(r, "CurrentURI"); ok {
			snap.IsOpticalSource = strings.HasPrefix(strings.ToLower(v), "x-sonos-htastream:")
		}
	}
	if r, err := a.soapCall(baseURL, "/MediaRenderer/RenderingControl/Control", "RenderingControl", "GetEQ", "<InstanceID>0</InstanceID><EQType>NightMode</EQType>"); err == nil {
		if v, ok := xmlExtractTag(r, "CurrentValue"); ok {
			snap.NightMode = v == "1"
		}
	}
	if r, err := a.soapCall(baseURL, "/MediaRenderer/RenderingControl/Control", "RenderingControl", "GetEQ", "<InstanceID>0</InstanceID><EQType>DialogLevel</EQType>"); err == nil {
		if v, ok := xmlExtractTag(r, "CurrentValue"); ok {
			snap.SpeechEnhancement = v == "1"
		}
	}
	if r, err := a.soapCall(baseURL, "/MediaRenderer/RenderingControl/Control", "RenderingControl", "GetLoudness", "<InstanceID>0</InstanceID><Channel>Master</Channel>"); err == nil {
		if v, ok := xmlExtractTag(r, "CurrentLoudness"); ok {
			snap.Loudness = v == "1"
		}
	}
	if r, err := a.soapCall(baseURL, "/MediaRenderer/RenderingControl/Control", "RenderingControl", "GetBass", "<InstanceID>0</InstanceID>"); err == nil {
		if v, ok := xmlExtractTag(r, "CurrentBass"); ok {
			snap.Bass, _ = strconv.Atoi(v)
		}
	}
	if r, err := a.soapCall(baseURL, "/MediaRenderer/RenderingControl/Control", "RenderingControl", "GetTreble", "<InstanceID>0</InstanceID>"); err == nil {
		if v, ok := xmlExtractTag(r, "CurrentTreble"); ok {
			snap.Treble, _ = strconv.Atoi(v)
		}
	}
	return snap
}

func (a *LinuxAudioEngine) SetVolume(cfg warpPeerConfig, volume int) (bool, int, string) {
	baseURL := normalizeSonosBaseURL(cfg.SonosIP)
	maxVol := cfg.AgentMaxVolume
	if maxVol < 5 || maxVol > 100 {
		maxVol = 50
	}
	if volume < 0 {
		volume = 0
	}
	if volume > maxVol {
		volume = maxVol
	}
	_, err := a.soapCall(baseURL, "/MediaRenderer/RenderingControl/Control", "RenderingControl", "SetVolume",
		fmt.Sprintf("<InstanceID>0</InstanceID><Channel>Master</Channel><DesiredVolume>%d</DesiredVolume>", volume))
	if err != nil {
		return false, volume, err.Error()
	}
	return true, volume, fmt.Sprintf("volume=%d%%", volume)
}

func (a *LinuxAudioEngine) SetMute(cfg warpPeerConfig, muted bool) (bool, string) {
	baseURL := normalizeSonosBaseURL(cfg.SonosIP)
	m := 0
	if muted {
		m = 1
	}
	_, err := a.soapCall(baseURL, "/MediaRenderer/RenderingControl/Control", "RenderingControl", "SetMute",
		fmt.Sprintf("<InstanceID>0</InstanceID><Channel>Master</Channel><DesiredMute>%d</DesiredMute>", m))
	if err != nil {
		return false, err.Error()
	}
	if muted {
		return true, "muted"
	}
	return true, "unmuted"
}

type AudioModeUpdate struct {
	NightMode         *bool
	SpeechEnhancement *bool
	Loudness          *bool
	Bass              *int
	Treble            *int
	Height            *int
	EqPreset          string
	OpticalSPDIF      bool
	PlayURI           string
}

func (a *LinuxAudioEngine) SetModes(cfg warpPeerConfig, u AudioModeUpdate) (bool, string) {
	baseURL := normalizeSonosBaseURL(cfg.SonosIP)
	if baseURL == "" {
		return false, "sonos_ip not configured"
	}
	if u.EqPreset != "" {
		if p, ok := sonosEqPresets[strings.ToLower(strings.TrimSpace(u.EqPreset))]; ok {
			if u.NightMode == nil {
				v := p.Night
				u.NightMode = &v
			}
			if u.SpeechEnhancement == nil {
				v := p.Speech
				u.SpeechEnhancement = &v
			}
			if u.Loudness == nil {
				v := p.Loudness
				u.Loudness = &v
			}
			if u.Bass == nil {
				v := p.Bass
				u.Bass = &v
			}
			if u.Treble == nil {
				v := p.Treble
				u.Treble = &v
			}
			if u.Height == nil {
				v := p.Height
				u.Height = &v
			}
		}
	}

	var notes []string
	if u.NightMode != nil {
		val := 0
		if *u.NightMode {
			val = 1
		}
		if _, err := a.soapCall(baseURL, "/MediaRenderer/RenderingControl/Control", "RenderingControl", "SetEQ",
			fmt.Sprintf("<InstanceID>0</InstanceID><EQType>NightMode</EQType><DesiredValue>%d</DesiredValue>", val)); err != nil {
			return false, err.Error()
		}
		notes = append(notes, fmt.Sprintf("night=%v", *u.NightMode))
	}
	if u.SpeechEnhancement != nil {
		val := 0
		if *u.SpeechEnhancement {
			val = 1
		}
		if _, err := a.soapCall(baseURL, "/MediaRenderer/RenderingControl/Control", "RenderingControl", "SetEQ",
			fmt.Sprintf("<InstanceID>0</InstanceID><EQType>DialogLevel</EQType><DesiredValue>%d</DesiredValue>", val)); err != nil {
			return false, err.Error()
		}
		notes = append(notes, fmt.Sprintf("speech=%v", *u.SpeechEnhancement))
	}
	if u.Loudness != nil {
		val := 0
		if *u.Loudness {
			val = 1
		}
		if _, err := a.soapCall(baseURL, "/MediaRenderer/RenderingControl/Control", "RenderingControl", "SetLoudness",
			fmt.Sprintf("<InstanceID>0</InstanceID><Channel>Master</Channel><DesiredLoudness>%d</DesiredLoudness>", val)); err != nil {
			return false, err.Error()
		}
		notes = append(notes, fmt.Sprintf("loudness=%v", *u.Loudness))
	}
	if u.Bass != nil {
		b := clampInt(*u.Bass, -10, 10)
		if _, err := a.soapCall(baseURL, "/MediaRenderer/RenderingControl/Control", "RenderingControl", "SetBass",
			fmt.Sprintf("<InstanceID>0</InstanceID><DesiredBass>%d</DesiredBass>", b)); err != nil {
			return false, err.Error()
		}
		notes = append(notes, fmt.Sprintf("bass=%d", b))
	}
	if u.Treble != nil {
		tr := clampInt(*u.Treble, -10, 10)
		if _, err := a.soapCall(baseURL, "/MediaRenderer/RenderingControl/Control", "RenderingControl", "SetTreble",
			fmt.Sprintf("<InstanceID>0</InstanceID><DesiredTreble>%d</DesiredTreble>", tr)); err != nil {
			return false, err.Error()
		}
		notes = append(notes, fmt.Sprintf("treble=%d", tr))
	}
	if u.Height != nil {
		h := clampInt(*u.Height, -10, 10)
		if _, err := a.soapCall(baseURL, "/MediaRenderer/RenderingControl/Control", "RenderingControl", "SetEQ",
			fmt.Sprintf("<InstanceID>0</InstanceID><EQType>HeightChannelLevel</EQType><DesiredValue>%d</DesiredValue>", h)); err != nil {
			return false, err.Error()
		}
		notes = append(notes, fmt.Sprintf("height=%d", h))
	}
	if u.OpticalSPDIF {
		r := strings.TrimSpace(cfg.SonosRincon)
		if r == "" {
			a.mu.Lock()
			r = a.rincon
			a.mu.Unlock()
		}
		if r == "" {
			if zp, err := a.httpGet(baseURL, "/status/zp"); err == nil {
				r, _ = xmlExtractTag(zp, "LocalUID")
			}
		}
		if r != "" {
			uri := fmt.Sprintf("x-sonos-htastream:%s:spdif", r)
			if _, err := a.soapCall(baseURL, "/MediaRenderer/AVTransport/Control", "AVTransport", "SetAVTransportURI",
				fmt.Sprintf("<InstanceID>0</InstanceID><CurrentURI>%s</CurrentURI><CurrentURIMetaData></CurrentURIMetaData>", xmlEscape(uri))); err != nil {
				return false, err.Error()
			}
			notes = append(notes, "source=optical_spdif")
		}
	}
	if strings.TrimSpace(u.PlayURI) != "" {
		if _, err := a.soapCall(baseURL, "/MediaRenderer/AVTransport/Control", "AVTransport", "SetAVTransportURI",
			fmt.Sprintf("<InstanceID>0</InstanceID><CurrentURI>%s</CurrentURI><CurrentURIMetaData></CurrentURIMetaData>", xmlEscape(strings.TrimSpace(u.PlayURI)))); err != nil {
			return false, err.Error()
		}
		if _, err := a.soapCall(baseURL, "/MediaRenderer/AVTransport/Control", "AVTransport", "Play",
			"<InstanceID>0</InstanceID><Speed>1</Speed>"); err != nil {
			return false, err.Error()
		}
		notes = append(notes, "playing_uri")
	}
	if len(notes) == 0 {
		return true, "no-op"
	}
	return true, strings.Join(notes, " · ")
}

func clampInt(v, lo, hi int) int {
	if v < lo {
		return lo
	}
	if v > hi {
		return hi
	}
	return v
}
