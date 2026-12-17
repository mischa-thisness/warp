//go:build !linux

package main

func platformEnsurePipeWireSink() (bool, string) {
	return false, "PipeWire virtual sink only applies on Linux"
}

func platformIsPipeWireSinkPresent() bool { return false }
