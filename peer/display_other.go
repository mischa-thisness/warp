//go:build !linux

package main

import (
	"fmt"
	"runtime"
)

func platformSunshineRunning() bool { return false }

func platformEnumerateMonitors(fallbackNits float64) []LinuxMonitorInfo { return nil }

func platformApplyBrightnessPct(nits float64, pct int) string {
	return fmt.Sprintf("recorded target=%.0f nits (%d%%) on %s", nits, pct, runtime.GOOS)
}

func (d *LinuxDisplayEngine) platformSetDisplaysPower(off bool, keepAwake bool) string {
	d.mu.Lock()
	d.keepAwakeGuard = off && keepAwake
	d.mu.Unlock()
	return fmt.Sprintf("power=%s keep_awake=%v (%s)", map[bool]string{true: "off", false: "wake"}[off], keepAwake, runtime.GOOS)
}
