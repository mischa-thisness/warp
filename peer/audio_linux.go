//go:build linux

package main

import (
	"context"
	"fmt"
	"io"
	"net"
	"os/exec"
	"strings"
)

func platformEnsurePipeWireSink() (bool, string) {
	if _, err := exec.LookPath("pactl"); err != nil {
		return false, "pactl not installed (install pipewire-pulse)"
	}
	if out, err := exec.Command("pactl", "list", "short", "sinks").Output(); err == nil {
		if strings.Contains(string(out), PipeWireSinkName) {
			return true, PipeWireSinkName + " already active"
		}
	}
	args := []string{
		"load-module", "module-null-sink",
		"sink_name=" + PipeWireSinkName,
		"rate=48000", "channels=2", "format=s16le",
		fmt.Sprintf(`sink_properties=device.description="%s"`, PipeWireSinkDesc),
	}
	if out, err := exec.Command("pactl", args...).CombinedOutput(); err != nil {
		return false, strings.TrimSpace(string(out))
	}
	return true, PipeWireSinkName + " created"
}

func platformIsPipeWireSinkPresent() bool {
	if _, err := exec.LookPath("pactl"); err != nil {
		return false
	}
	out, err := exec.Command("pactl", "list", "short", "sinks").Output()
	return err == nil && strings.Contains(string(out), PipeWireSinkName)
}

// StartPipeWireBlinkStream reads 4.0ms (192 frames = 768 bytes) stereo 48kHz int16 PCM chunks from
// the PipeWire virtual sink monitor ("warp_sonos_beam.monitor") and transmits BLNK v1 UDP packets
// to the paired Sonos Beam optical host (:18422). Blocks until ctx is cancelled or EOF.
func (a *LinuxAudioEngine) StartPipeWireBlinkStream(ctx context.Context, peerAddr string) error {
	if _, msg := platformEnsurePipeWireSink(); strings.HasPrefix(msg, "pactl not installed") {
		return fmt.Errorf("%s", msg)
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

	var cmd *exec.Cmd
	if _, err := exec.LookPath("parec"); err == nil {
		cmd = exec.CommandContext(ctx, "parec",
			"--device="+PipeWireSinkName+".monitor",
			"--rate=48000", "--channels=2", "--format=s16le",
			"--latency-msec=4", "--raw")
	} else if _, err := exec.LookPath("pw-cat"); err == nil {
		cmd = exec.CommandContext(ctx, "pw-cat", "--record",
			"--target="+PipeWireSinkName+".monitor",
			"--rate=48000", "--channels=2", "--format=s16",
			"--raw", "-")
	} else {
		return fmt.Errorf("neither parec nor pw-cat found in PATH")
	}

	stdout, err := cmd.StdoutPipe()
	if err != nil {
		return err
	}
	if err := cmd.Start(); err != nil {
		return err
	}
	defer func() { _ = cmd.Wait() }()

	chunk := make([]byte, BlinkPacketFrames*4) // 768 bytes = 4.0ms stereo 48kHz int16
	for {
		if _, err := io.ReadFull(stdout, chunk); err != nil {
			return err
		}
		pkt := EncodeBlinkPacket(BlinkHeader{
			Version:    BlinkVersion,
			Flags:      0,
			Frames:     BlinkPacketFrames,
			Seq:        a.txSeq.Add(1),
			SampleRate: BlinkSampleRate,
		}, chunk)
		if _, err := conn.Write(pkt); err == nil {
			a.txPackets.Add(1)
		}
	}
}
