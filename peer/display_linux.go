//go:build linux

package main

import (
	"fmt"
	"math"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
)

func platformSunshineRunning() bool {
	out, err := exec.Command("pgrep", "-x", "sunshine").Output()
	return err == nil && len(strings.TrimSpace(string(out))) > 0
}

func platformEnumerateMonitors(fallbackNits float64) []LinuxMonitorInfo {
	var list []LinuxMonitorInfo
	// 1. Internal laptop panels via /sys/class/backlight
	if entries, err := os.ReadDir("/sys/class/backlight"); err == nil {
		for _, ent := range entries {
			dir := filepath.Join("/sys/class/backlight", ent.Name())
			curRaw, err1 := os.ReadFile(filepath.Join(dir, "brightness"))
			maxRaw, err2 := os.ReadFile(filepath.Join(dir, "max_brightness"))
			if err1 == nil && err2 == nil {
				cur, _ := strconv.Atoi(strings.TrimSpace(string(curRaw)))
				mx, _ := strconv.Atoi(strings.TrimSpace(string(maxRaw)))
				if mx > 0 {
					pct := int(math.Round(float64(cur) * 100.0 / float64(mx)))
					list = append(list, LinuxMonitorInfo{
						Name:          ent.Name(),
						Backend:       "sysfs-backlight",
						BrightnessPct: pct,
						EstimatedNits: percentToNits(pct),
						Enabled:       true,
					})
				}
			}
		}
	}
	// 2. Wayland outputs via wlr-randr (Omarchy / Hyprland / wlroots / headless)
	if _, err := exec.LookPath("wlr-randr"); err == nil {
		if out, err := exec.Command("wlr-randr").Output(); err == nil {
			for _, line := range strings.Split(string(out), "\n") {
				if len(line) > 0 && line[0] != ' ' && line[0] != '\t' {
					fields := strings.Fields(line)
					if len(fields) > 0 {
						list = append(list, LinuxMonitorInfo{
							Name:          fields[0],
							Backend:       "wlr-randr",
							BrightnessPct: nitsToPercent(fallbackNits),
							EstimatedNits: fallbackNits,
							Enabled:       true,
						})
					}
				}
			}
		}
	}
	return list
}

func platformApplyBrightnessPct(nits float64, pct int) string {
	var notes []string
	if _, err := exec.LookPath("brightnessctl"); err == nil {
		if err := exec.Command("brightnessctl", "set", fmt.Sprintf("%d%%", pct)).Run(); err == nil {
			notes = append(notes, fmt.Sprintf("brightnessctl=%d%%", pct))
		}
	}
	if _, err := exec.LookPath("ddcutil"); err == nil {
		if err := exec.Command("ddcutil", "setvcp", "10", strconv.Itoa(pct), "--noverify").Run(); err == nil {
			notes = append(notes, fmt.Sprintf("ddcutil VCP 0x10=%d%%", pct))
		}
	}
	if len(notes) == 0 {
		notes = append(notes, fmt.Sprintf("target=%.0f nits (%d%%, no local DDC/backlight binary)", nits, pct))
	}
	return strings.Join(notes, " · ")
}

func (d *LinuxDisplayEngine) platformSetDisplaysPower(off bool, keepAwake bool) string {
	d.mu.Lock()
	if off && keepAwake {
		d.keepAwakeGuard = true
		if d.inhibitCmd == nil {
			if _, err := exec.LookPath("systemd-inhibit"); err == nil {
				cmd := exec.Command("systemd-inhibit", "--what=idle:sleep", "--who=WARP", "--why=Displays-Off Keep-Awake", "sleep", "28800")
				if cmd.Start() == nil {
					d.inhibitCmd = cmd
				}
			}
		}
	} else if !off {
		d.keepAwakeGuard = false
		if d.inhibitCmd != nil && d.inhibitCmd.Process != nil {
			_ = d.inhibitCmd.Process.Kill()
			d.inhibitCmd = nil
		}
	}
	d.mu.Unlock()

	var notes []string
	if _, err := exec.LookPath("hyprctl"); err == nil {
		arg := "on"
		if off {
			arg = "off"
		}
		if err := exec.Command("hyprctl", "dispatch", "dpms", arg).Run(); err == nil {
			notes = append(notes, "hyprctl dpms "+arg)
		}
	} else if _, err := exec.LookPath("wlr-randr"); err == nil {
		flag := "--on"
		if off {
			flag = "--off"
		}
		if err := exec.Command("wlr-randr", "--output", "*", flag).Run(); err == nil {
			notes = append(notes, "wlr-randr "+flag)
		}
	} else if _, err := exec.LookPath("xset"); err == nil {
		arg := "on"
		if off {
			arg = "off"
		}
		if err := exec.Command("xset", "dpms", "force", arg).Run(); err == nil {
			notes = append(notes, "xset dpms "+arg)
		}
	}
	if len(notes) == 0 {
		notes = append(notes, fmt.Sprintf("state=%s keep_awake=%v", map[bool]string{true: "off", false: "wake"}[off], keepAwake))
	}
	return strings.Join(notes, " · ")
}
