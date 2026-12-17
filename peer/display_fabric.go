package main

import (
	"fmt"
	"math"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"
	"sync"
)

// DisplayPresetNits maps lighting presets to calibrated luminance targets (15..450 nits).
var DisplayPresetNits = map[string]float64{
	"darkroom":   40,
	"night":      90,
	"night_oled": 90,
	"dim":        140,
	"evening":    140,
	"desk":       200,
	"studio":     200,
	"match":      240,
	"bright":     265,
	"daylight":   265,
	"max":        450,
}

type LinuxMonitorInfo struct {
	Name          string  `json:"name"`
	Backend       string  `json:"backend"`
	Width         int     `json:"width,omitempty"`
	Height        int     `json:"height,omitempty"`
	BrightnessPct int     `json:"brightness_pct"`
	EstimatedNits float64 `json:"estimated_nits"`
	Enabled       bool    `json:"enabled"`
}

type HeadlessWaylandStatus struct {
	HeadlessEnv      bool     `json:"wlr_headless_env"`
	VkmsPresent      bool     `json:"vkms_present"`
	QsvRenderNode    string   `json:"qsv_render_node,omitempty"`
	SunshineRunning  bool     `json:"sunshine_running"`
	HdmiEdidDetected bool     `json:"hdmi_edid_detected"`
	HdmiConnectors   []string `json:"hdmi_connectors,omitempty"`
	NanoKvmEdidHint  string   `json:"nanokvm_edid_hint"`
	VirtualWidth     int      `json:"virtual_width"`
	VirtualHeight    int      `json:"virtual_height"`
}

type LinuxDisplayStatus struct {
	OK             bool                  `json:"ok"`
	Platform       string                `json:"platform"`
	Arch           string                `json:"arch"`
	TargetNits     float64               `json:"target_nits"`
	KeepAwakeGuard bool                  `json:"keep_awake_guard_active"`
	Monitors       []LinuxMonitorInfo    `json:"monitors"`
	Headless       HeadlessWaylandStatus `json:"headless_wayland"`
	EdgePortal     edgePortalCfg         `json:"edge_portal"`
}

// LinuxDisplayEngine manages multi-monitor luminance (ddcutil / brightnessctl / sysfs backlight),
// Wayland wlr-randr / DPMS display power with systemd-inhibit keep-awake, and headless Wayland
// (WLR_BACKENDS=headless / vkms + Sunshine/QSV + NanoKVM-Pro OOB HDMI EDID awareness).
type LinuxDisplayEngine struct {
	mu             sync.Mutex
	targetNits     float64
	keepAwakeGuard bool
	inhibitCmd     *exec.Cmd
	drmBasePath    string // injectable for tests (defaults to /sys/class/drm)
}

func newLinuxDisplayEngine() *LinuxDisplayEngine {
	return &LinuxDisplayEngine{
		targetNits:  240,
		drmBasePath: "/sys/class/drm",
	}
}

func nitsToPercent(nits float64) int {
	clamped := clampFloat(nits, 15, 500)
	pct := int(math.Round(((clamped - 15.0) / 485.0) * 100.0))
	if pct < 0 {
		return 0
	}
	if pct > 100 {
		return 100
	}
	return pct
}

func percentToNits(pct int) float64 {
	if pct < 0 {
		pct = 0
	}
	if pct > 100 {
		pct = 100
	}
	return math.Round(15.0 + (float64(pct)/100.0)*485.0)
}

func (d *LinuxDisplayEngine) InspectHeadlessWayland() HeadlessWaylandStatus {
	base := d.drmBasePath
	if base == "" {
		base = "/sys/class/drm"
	}
	wlrBackends := strings.ToLower(strings.TrimSpace(os.Getenv("WLR_BACKENDS")))
	st := HeadlessWaylandStatus{
		HeadlessEnv:     strings.Contains(wlrBackends, "headless"),
		SunshineRunning: platformSunshineRunning(),
		VirtualWidth:    1920,
		VirtualHeight:   1080,
	}

	if _, err := os.Stat("/sys/devices/virtual/drm"); err == nil {
		st.VkmsPresent = true
	}
	if _, err := os.Stat("/dev/dri/renderD128"); err == nil {
		st.QsvRenderNode = "/dev/dri/renderD128"
	}

	if entries, err := os.ReadDir(base); err == nil {
		for _, ent := range entries {
			name := ent.Name()
			if !strings.Contains(strings.ToUpper(name), "HDMI") {
				continue
			}
			statusPath := filepath.Join(base, name, "status")
			rawStatus, err := os.ReadFile(statusPath)
			if err != nil {
				continue
			}
			if strings.EqualFold(strings.TrimSpace(string(rawStatus)), "connected") {
				st.HdmiConnectors = append(st.HdmiConnectors, name)
				edidPath := filepath.Join(base, name, "edid")
				if fi, err := os.Stat(edidPath); err == nil && fi.Size() >= 128 {
					st.HdmiEdidDetected = true
				}
			}
		}
	}

	switch {
	case st.HdmiEdidDetected:
		st.NanoKvmEdidHint = "Active HDMI EDID detected (OOB NanoKVM-Pro or physical monitor attached); physical connector drives mode."
	case st.VkmsPresent || st.HeadlessEnv:
		st.NanoKvmEdidHint = "Virtual Wayland/vkms headless output active; ready for Sunshine/QSV streaming and WARP edge portal."
	default:
		st.NanoKvmEdidHint = "No HDMI EDID or vkms virtual display detected; enable WLR_BACKENDS=headless, modprobe vkms, or attach NanoKVM-Pro EDID."
	}

	b := getScreenBounds()
	if b.W > 0 && b.H > 0 {
		st.VirtualWidth = int(b.W)
		st.VirtualHeight = int(b.H)
	}
	return st
}

func (d *LinuxDisplayEngine) GetStatus(cfg warpPeerConfig) LinuxDisplayStatus {
	d.mu.Lock()
	curNits := d.targetNits
	guard := d.keepAwakeGuard
	d.mu.Unlock()

	monitors := platformEnumerateMonitors(curNits)
	if len(monitors) == 0 {
		b := getScreenBounds()
		monitors = []LinuxMonitorInfo{{
			Name:          "primary",
			Backend:       runtime.GOOS + "-virtual",
			Width:         int(b.W),
			Height:        int(b.H),
			BrightnessPct: nitsToPercent(curNits),
			EstimatedNits: curNits,
			Enabled:       true,
		}}
	}
	return LinuxDisplayStatus{
		OK:             true,
		Platform:       runtime.GOOS,
		Arch:           runtime.GOARCH,
		TargetNits:     curNits,
		KeepAwakeGuard: guard,
		Monitors:       monitors,
		Headless:       d.InspectHeadlessWayland(),
		EdgePortal:     cfg.MacPortal,
	}
}

func (d *LinuxDisplayEngine) SetTargetNits(nits float64, minNits, maxNits float64) (bool, float64, string) {
	if minNits < 15 {
		minNits = 15
	}
	if maxNits < minNits || maxNits > 500 {
		maxNits = 450
	}
	bounded := math.Round(clampFloat(nits, minNits, maxNits))
	pct := nitsToPercent(bounded)

	d.mu.Lock()
	d.targetNits = bounded
	d.mu.Unlock()

	detail := platformApplyBrightnessPct(bounded, pct)
	return true, bounded, detail
}

func (d *LinuxDisplayEngine) SetDisplaysPower(off bool, keepAwake bool, dryRun bool) (bool, string) {
	if dryRun {
		return true, fmt.Sprintf("dry-run: displays %s (keep_awake=%v)", map[bool]string{true: "off", false: "wake"}[off], keepAwake)
	}
	detail := d.platformSetDisplaysPower(off, keepAwake)
	return true, detail
}
