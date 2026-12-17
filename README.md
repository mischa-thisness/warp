<!-- oled-neon:hero:start -->
<p align="center">
  <img src="docs/assets/hero-banner.png" alt="WARP — Unified Inputs, Displays, Sound & Room Control" width="100%" />
</p>
<!-- oled-neon:hero:end -->

# WARP — Unified Inputs, Displays, Sound & Room Control (v1.0.0)

[![Release](https://img.shields.io/github/v/release/mischa-thisness/warp?style=flat-square)](https://github.com/mischa-thisness/warp/releases)
[![CI](https://github.com/mischa-thisness/warp/actions/workflows/ci.yml/badge.svg)](https://github.com/mischa-thisness/warp/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg?style=flat-square)](LICENSE)
[![Platforms](https://img.shields.io/badge/Platforms-Windows%2011%20%7C%20macOS%20%7C%20Omarchy%20Linux%20%7C%20Headless%20Server%20%7C%20Android-222222?style=flat-square)](#quick-start)
[![MCP](https://img.shields.io/badge/MCP-20%20Tools%20%7C%20HTTP%20%26%20Stdio-6E56CF?style=flat-square)](#ai-agent--mcp-integration)
[![Protocols](https://img.shields.io/badge/Wire-WKM1%2026B%20%7C%20WKC1%20%7C%20BLNK%204ms%20%7C%20UPnP%20%7C%20HA-00F0FF?style=flat-square)](#four-isolated-pillars)

Unified, direct-transport desk and room fabric consolidating **Inputs** (`WarpKM`), **Displays** (`DeskLux`), **Sound** (`Sonos Beam`), and **Room Lights & Safety-Locked Smart Plugs** (`Home Assistant`) into a single native application and AI-agent control plane across **Windows 11 (`WarpKMWin`)**, **macOS (`WarpKM.app`)**, **Omarchy / NullG Linux (`x86_64` & `aarch64`)**, **always-on headless Linux server nodes (`warpd` + `warpd-zima.service`)**, and **Pixel / Android (`/dev/uhid`)**.

[Four Isolated Pillars](#four-isolated-pillars) · [3-Worker Real-Time Architecture](#3-worker-real-time-isolation) · [AI Agent & MCP](#ai-agent--mcp-integration) · [Repository Layout](#repository-layout) · [Quick Start](#quick-start) · [Configuration](#configuration-configwarpkmconfigjson) · [Security Model](#security-model) · [Documentation](#documentation) · [Changelog](CHANGELOG.md)

Licensed under the [MIT License](LICENSE).

---

<!-- oled-neon:showcase:start -->
## Visual Showcase

<p align="center">
  <img src="docs/assets/showcase-desktop.png" alt="WARP Visual Showcase" width="100%" />
</p>
<!-- oled-neon:showcase:end -->

---

## Four Isolated Pillars

1. **Inputs (26-Byte `WKM1` UDP `:48890` + `WKC1` TCP `:48891` Clipboard):**
   - Zero-lock 1 kHz keyboard/mouse KVM with monotonic `uint32` sequence ordering, 3× redundant `ENTER`/`LEAVE` handoffs, DSCP EF (`0xB8`) QoS tagging, and configured-peer source-IP allowlisting.
   - Multi-transport auto-failover (**USB4/TB4 Direct** `~0.65 ms` → **LAN** → **Tailscale**) with strict bidirectional liveness verification (`PONG` / `HELLO_ACK`) for asymmetric blackhole immunity and multi-path `LEAVE`/`RELEASE_ALL` fan-out.
   - Authenticated cross-OS `WKC1` TCP `:48891` clipboard sync (text up to `4 MiB`, PNG/TIFF up to `16 MiB`, constant-time HMAC-SHA256 + `±60 s` replay window) across Windows, macOS, Linux, and Android (`/dev/uhid` + `warpkm_clip.dex`).
2. **Displays (Calibrated Luminance + Keep-Awake Power):**
   - Perceptual nits matching (`15–450 nits`) and presets (`Darkroom`, `Night`, `Dim`, `Desk`, `Match`, `Bright`, `Max`) across Windows CCD HDR SDR-White (`0xFFFFFFEE`) + DDC/CI VCP `0x10` + WMI laptop OLED (`WindowsDisplayEngine.cs`), macOS CoreDisplay/BetterDisplay (`WarpDisplayEngine.swift`), and Linux `ddcutil` / `brightnessctl` / `/sys/class/backlight` / Wayland `wlr-randr` / `hyprctl` (`peer/display_linux.go`).
   - **Displays-Off Keep-Awake:** Blanks all monitors (`SC_MONITORPOWER` + `SetThreadExecutionState` on Windows, `pmset displaysleepnow` + `caffeinate` on macOS, DPMS + `systemd-inhibit` on Linux) without suspending background builds or AI agents.
   - **Headless Wayland & OOB KVM Awareness (`peer/display_fabric.go`):** Detects `WLR_BACKENDS=headless`, `vkms`, `/dev/dri/renderD128` QSV, Sunshine streaming, and physical/NanoKVM-Pro HDMI EDIDs on headless Linux server nodes.
   - **Backwards-Compatible `:18432` Listener:** Optional DeskLux compatibility port alongside unified `:18433`.
3. **Sound (Sonos Beam UPnP `:1400` + `4 ms` `BLNK` UDP `:18422` + PipeWire + AudioGuard):**
   - Pure-stdlib local UPnP/SOAP `:1400` control for Master volume (capped by `agent_max_volume`), mute, Night Sound, Speech Enhancement, Loudness, Bass/Treble/Height EQ presets (`flat`, `cinema`, `night`, `music`, `voice`), Optical SPDIF source switching, and TTS/chime URI playback.
   - **4 ms `BLNK` UDP `:18422` PCM Link:** 16-byte binary header + 192-frame 48 kHz stereo PCM (`784 B` int16 / `1168 B` int24) across Windows, macOS, and Linux (`peer/audio_linux.go` creates the `Warp Sonos Beam` PipeWire virtual sink and streams 4 ms frames via `parec`/`pw-cat` directly to the Beam host).
   - **Windows `AudioGuard`:** Pure Win32 CoreAudio COM hook pins the input microphone to a non-Bluetooth device so Bluetooth headphones stay on stereo A2DP rather than falling back to mono HFP.
4. **Room Lights, Safety-Locked Smart Plugs & Atomic Whole-Room Scenes:**
   - Direct Home Assistant REST integration for smart bulbs (on/off, brightness, Kelvin, RGB, `Night`/`Dim`/`Cozy`/`Bright`/`Daylight`/`Ember` presets) and energy-monitoring smart plugs (real-time wattage, daily kWh, blue status LED dimming).
   - **Hardware Safety-Lock Guard (`locked_plugs`):** Strictly refuses power-off commands on protected plugs (e.g., workstation UPS, router, or hypervisor outlets) across Windows, macOS, Go daemon, and Python MCP.
   - **Atomic 1-Tap Whole-Room Scenes (`Focus`, `Cinema`, `Sleep`):** Concurrently coordinates Displays + Sound + Room Lights & Plug LEDs in one action while guaranteeing safety-locked plugs are never switched off.

---

## 3-Worker Real-Time Isolation

WARP enforces strict concurrency isolation so slow I2C or LAN operations can never introduce cursor jitter or audio underruns:

| Worker | Pillar(s) | Concurrency Domain | Invariant |
|---|---|---|---|
| **Worker 1** | **Inputs** (`WKM1` / `WKC1`) | Zero-lock 1 kHz OS hooks (`WH_MOUSE_LL` / `CGEventTap` / `/dev/uhid`) | Never awaits Display DDC/CI, Audio UPnP, or Room HTTP |
| **Worker 2** | **Sound** (`UPnP :1400` / `BLNK :18422`) | Dedicated audio queue (`SemaphoreSlim` / `dev.warp.audio` / PipeWire goroutine) | Never shares locks with Input hooks or Display I2C |
| **Worker 3** | **Displays + Room + Scenes** | Serialized background queue (`dev.warp.display` / async `Task` / goroutines) | Fans out atomic `Focus`/`Cinema`/`Sleep` scenes without blocking UI or Input |

---

## AI Agent & MCP Integration

Whenever `WarpKMWin.exe`, `WarpKM.app`, `warpd -mcp-http`, or `python3 mcp/warp_mcp.py --http` is running, all 4 pillars are controllable over **Streamable HTTP MCP (`http://127.0.0.1:18433/mcp`)**, **stdio MCP**, **REST API v1**, **OpenAPI 3.1**, and **real-time SSE**.

### 1-Step MCP Connection

**Option A — Embedded Streamable HTTP MCP (Recommended · Zero Dependencies):**
Works with Antigravity, Cursor, Claude Code, Codex, Windsurf, and OpenAI Agents:
```json
{
  "mcpServers": {
    "warp": {
      "url": "http://127.0.0.1:18433/mcp"
    }
  }
}
```
For **VS Code** (`.vscode/mcp.json`):
```json
{
  "servers": {
    "warp": {
      "type": "http",
      "url": "http://127.0.0.1:18433/mcp"
    }
  }
}
```

**Option B — Stdio MCP (Claude Desktop / Offline Fallback / Zero-Python Windows / Headless Go Daemon):**
- **Cross-platform Python 3.9+ stdlib** (`mcp/warp_mcp.py` or compatibility alias `mcp/warpkm_mcp.py`; proxies `:18433/mcp` with direct `WKM1`/UPnP/HA standalone fallback):
  ```json
  { "mcpServers": { "warp": { "command": "python3", "args": ["/path/to/warp/mcp/warp_mcp.py"] } } }
  ```
- **Windows native (zero Python):**
  ```json
  { "mcpServers": { "warp": { "command": "C:\\path\\to\\WarpKMWin.exe", "args": ["--mcp"] } } }
  ```
- **Linux / Android Termux native Go daemon:**
  ```json
  { "mcpServers": { "warp": { "command": "/usr/local/bin/warpd", "args": ["-mcp-stdio"] } } }
  ```

### 20 Unified MCP Tools Across 4 Pillars

| Pillar | Tools |
|---|---|
| **Inputs (10)** | `warp_status`, `warp_list_peers`, `warp_switch_target`, `warp_control`, `warp_clipboard`, `warp_peers_config`, `warp_preferences`, `warp_probe_routes`, `warp_send_input` *(double-gated opt-in)*, `warp_diagnostics` |
| **Displays (3)** | `warp_display_status`, `warp_display_set_nits`, `warp_displays_off` |
| **Sound (3)** | `warp_audio_status`, `warp_audio_volume`, `warp_audio_mode` |
| **Room & Scenes (4)** | `warp_room_lights`, `warp_room_plugs` *(safety-lock enforced)*, `warp_room_scene`, `warp_scene_apply` |

- **Resources (`resources/read`):** `warpkm://status`, `warpkm://peers`, `warpkm://topology`, `warpkm://config` *(secret tokens redacted)*, plus `warp://displays`, `warp://audio`, `warp://room`.
- **Prompts (`prompts/get`):** `optimize-kvm-routing`, `configure-three-node-desk`, `diagnose-kvm-latency`.

### Local REST API v1, OpenAPI 3.1 & Real-Time SSE

Base URL: `http://127.0.0.1:18433` (override via `WARP_MCP_PORT` / `WARPKM_MCP_PORT`):
- **Discovery & Live Stream (`GET`):** `/.well-known/agent.json`, `/openapi.json`, `/api/v1/status`, `/api/v1/peers`, `/api/v1/topology`, `/api/v1/config`, `/api/v1/diagnostics`, `/api/v1/display/status`, `/api/v1/audio/status`, `/api/v1/room/lights`, `/api/v1/room/plugs`, `/api/v1/scene`, `/api/v1/events` (`text/event-stream` SSE).
- **Control (`POST`):** `/api/v1/switch`, `/api/v1/control`, `/api/v1/clipboard`, `/api/v1/peers`, `/api/v1/preferences`, `/api/v1/probe`, `/api/v1/input`, `/api/v1/display/nits`, `/api/v1/display/off`, `/api/v1/audio/volume`, `/api/v1/audio/mode`, `/api/v1/room/lights`, `/api/v1/room/plugs`, `/api/v1/room/scene`, `/api/v1/scene`, `/api/v1/tool/<tool_name>`.

```bash
# Apply atomic Sleep whole-room scene (displays off keep-awake + Sonos mute/night + lights off + plug LEDs blacked out)
curl -s -X POST http://127.0.0.1:18433/api/v1/scene \
  -H "Content-Type: application/json" \
  -d '{"scene":"sleep"}'

# Match all displays to 240 nits
curl -s -X POST http://127.0.0.1:18433/api/v1/display/nits \
  -H "Content-Type: application/json" \
  -d '{"nits":240}'

# Set Sonos Beam volume (capped by agent_max_volume)
curl -s -X POST http://127.0.0.1:18433/api/v1/audio/volume \
  -H "Content-Type: application/json" \
  -d '{"volume":28,"muted":false}'
```

See [mcp/README.md](mcp/README.md) for full tool schemas, client configs, Bearer token auth, and `--self-test` verification.

---

<!-- oled-neon:arch:start -->
## Architecture & Signal Flow

<p align="center">
  <img src="docs/assets/architecture.png" alt="WARP Architecture & Signal Flow" width="100%" />
</p>
<!-- oled-neon:arch:end -->

---

## Repository Layout

```text
warp/
├── windows/
│   ├── WarpKMWin/                  # Native .NET 8 WPF 4-Tab WARP app (Inputs · Displays · Sound · Room)
│   │   ├── Services/Display/       # DeskLux v1.3.1 engine (CCD HDR, DDC/CI, WMI OLED, PeerMacBridge, MeshTokenGuard)
│   │   ├── Services/Audio/         # Isolated Sonos Beam UPnP :1400 + 4ms BLNK :18422 + CoreAudio AudioGuard
│   │   ├── Services/Room/          # Home Assistant Lights + Safety-Locked Smart Plugs REST client
│   │   ├── Services/WarpSceneCoordinator.cs  # Atomic Focus / Cinema / Sleep whole-room scene engine
│   │   └── Services/WarpKMAgentServer.cs     # Embedded :18433 MCP/REST/SSE + optional :18432 DeskLux compat
│   ├── scripts/                    # warpkm-usb4-autoip.ps1 (USB4/TB4 P2P auto-IP)
│   └── build.ps1                   # Elevation-aware publish & scheduled-task sync
├── macos/
│   ├── Sources/
│   │   ├── WarpKM/                 # Native SwiftUI/AppKit 4-Tab WARP app (Inputs, WarpDisplayEngine, WarpAudioEngine, WarpRoomClient, WarpSceneCoordinator)
│   │   └── WarpKMCLI/              # Local Unix socket CLI (~/.local/bin/warpkm)
│   ├── Info.plist                  # Bundle ID: dev.warpkm.app (v1.0.0)
│   ├── build.sh                    # Builds Go daemons + WarpKM.app + CLI
│   ├── scripts/                    # warpkm-usb4-autoip.sh (TB4 bridge + 30s route guard)
│   ├── launchdaemons/              # dev.warpkm.usb4-autoip.plist
│   └── launchagents/               # dev.warpkm.app.plist
├── peer/                           # Zero-dependency Go 1.24+ warpd daemon (Omarchy x86_64/aarch64, headless Linux, Android UHID)
│   ├── display_fabric.go           # Multi-monitor nits/presets + headless Wayland/vkms/Sunshine/NanoKVM EDID inspector
│   ├── display_linux.go            # Linux ddcutil, brightnessctl, sysfs, wlr-randr, hyprctl, xset, systemd-inhibit
│   ├── audio_fabric.go             # 4ms BLNK UDP :18422 codec + pure-stdlib Sonos UPnP/SOAP :1400 controller
│   ├── audio_linux.go              # PipeWire "Warp Sonos Beam" virtual sink & 4ms parec/pw-cat BLNK streamer
│   ├── room_ha.go                  # 24/7 Home Assistant Lights, Safety-Locked Plugs & Whole-Room Scene Engine
│   ├── mcp_server.go               # Embedded 20-tool Streamable HTTP/stdio MCP, REST v1, OpenAPI 3.1, SSE
│   ├── clip_sync.go                # WKC1 TCP :48891 clipboard engine (HMAC-SHA256 + ±60s replay guard)
│   ├── protocol.go                 # 26-byte WKM1 UDP :48890 binary codec
│   ├── android_uhid.go             # Android /dev/uhid virtual HID keyboard + mouse daemon
│   ├── systemd/                    # warpd-zima.service (24/7 headless server) & warpd-omarchy.service (user desktop)
│   └── warp_fabric_test.go         # Unit tests for BLNK framing, Sonos UPnP SOAP, HA safety-lock & scenes, MCP dispatch
├── mcp/
│   ├── warp_mcp.py                 # Canonical zero-dependency Python 3.9+ stdio & --http MCP entrypoint
│   ├── warpkm_mcp.py               # Full 20-tool 4-pillar Python MCP implementation (compatible alias)
│   ├── warpkm_clipd.py             # Standalone WKC1 TCP :48891 clipboard sync daemon
│   └── README.md                   # Client setup, 20 tool schemas, REST/SSE & guardrails
├── skills/
│   └── warpkm/SKILL.md             # Portable cross-agent skill definition
├── shared_icons/                   # Cross-OS tray icons + SharedSymbolAssets.cs
├── config/
│   └── config.example.json         # Shared ~/.config/warpkm/config.json schema (RFC 5737/6598 examples)
├── .github/
│   ├── ISSUE_TEMPLATE/session-goal.yml  # Structured multi-pillar session goal issue form
│   └── workflows/ci.yml            # Automated Go, .NET 8, Python 4-pillar self-test & hygiene CI
├── llms.txt                        # Machine-readable AI discovery index
├── AGENTS.md                       # Developer / coding-agent context
├── SECURITY.md                     # Security model & vulnerability reporting
├── CONTRIBUTING.md                 # Contribution guide
└── LICENSE                         # MIT License
```

---

## Quick Start

### 1. Prerequisites

| Platform | Required | Optional |
|---|---|---|
| **Windows 11** | Windows 11 (x64), [.NET 8 Desktop Runtime](https://dotnet.microsoft.com/download/dotnet/8.0) (or .NET 8 SDK to build) | `adb` (Android UHID), USB4/TB4 cable |
| **macOS** | macOS 14+ (Apple Silicon), Xcode Command Line Tools (`swiftc`), Go 1.24+ | BetterDisplay CLI (`:55777`), `adb`, USB4/TB4 cable |
| **Omarchy / NullG Linux (`x86_64` & `aarch64`)** | Go 1.24+ | `ddcutil`, `brightnessctl`, `wlr-randr`/`hyprctl`, `pipewire-pulse` (`pactl`, `parec`) |
| **Always-On Headless Linux Server (`warpd-zima.service`)** | Go 1.24+ | `vkms` / `WLR_BACKENDS=headless`, Sunshine/QSV, NanoKVM-Pro HDMI EDID |
| **Android (`/dev/uhid`)** | Go 1.24+ (cross-compile `android_uhid`) | ADB shell access to `/dev/uhid` |
| **Python MCP Server** | Python 3.9+ (stdlib only — zero `pip install`) | — |

### 2. Build & Run

#### Windows 11 (`WarpKMWin`)
```powershell
git clone https://github.com/mischa-thisness/warp.git
cd warp\windows
dotnet build .\WarpKMWin\WarpKMWin.csproj -c Release
.\build.ps1
.\WarpKMWin\publish\WarpKMWin.exe --tray
```

#### macOS (`WarpKM.app`) + Cross-Compiled Go Daemons
```bash
git clone https://github.com/mischa-thisness/warp.git
cd warp/macos
./build.sh
open /Applications/WarpKM.app
```

#### Linux `warpd` Daemon (Omarchy / NullG / Headless Server)
```bash
cd peer
go test -v ./...
go build -o warpd .
./warpd -listen :48890 -mcp-http 127.0.0.1:18433
```
Systemd unit templates are provided in [peer/systemd/warpd-omarchy.service](peer/systemd/warpd-omarchy.service) (Wayland + PipeWire desktop user service) and [peer/systemd/warpd-zima.service](peer/systemd/warpd-zima.service) (24/7 always-on headless server Room & Peer coordinator with headless Wayland / `vkms` awareness).

#### Android `/dev/uhid` Peer
```bash
cd peer
GOOS=linux GOARCH=arm64 CGO_ENABLED=0 go build -tags android_uhid -ldflags "-s -w" -o ../dist/warpkm-android .
```

---

## Configuration (`~/.config/warpkm/config.json`)

All components (`WarpKMWin`, `WarpKM.app`, `warpd`, `mcp/warp_mcp.py`, and `mcp/warpkm_mcp.py`) share the same JSON schema at `~/.config/warpkm/config.json` (fallback `~/.warpkm/config.json`, override `WARP_CONFIG_PATH` / `WARPKM_CONFIG_PATH`). Copy [config/config.example.json](config/config.example.json) and substitute your local network addresses:

```json
{
  "LocalName": "desk-pc",
  "PrimaryPeerName": "studio-mac",
  "PixelPeerName": "phone-peer",
  "Usb4PeerIp": "10.99.99.1",
  "LanPeerIp": "192.168.1.20",
  "TailscalePeerIp": "100.64.0.20",
  "agent_mcp_enabled": true,
  "agent_mcp_port": 18433,
  "enable_desklux_compat_listener": false,
  "desklux_compat_port": 18432,
  "agent_min_nits": 15,
  "agent_max_nits": 450,
  "sonos_ip": "192.168.1.50",
  "beam_link_peer_ip": "192.168.1.20",
  "agent_max_volume": 50,
  "ha_url": "http://192.168.1.10:8123",
  "ha_token": "",
  "locked_plugs": ["switch.desk_ups_plug"]
}
```

### Environment Variables
- `WARP_CONFIG_PATH` / `WARPKM_CONFIG_PATH`: Override config file path.
- `WARP_MCP_PORT` / `WARPKM_MCP_PORT`: Override embedded HTTP MCP/REST/SSE port (default `18433`).
- `WARP_MCP_TOKEN` / `WARPKM_MCP_TOKEN`: Optional Bearer token for remote LAN/Tailscale MCP access.
- `WARP_MCP_HOST` / `WARPKM_MCP_HOST`: Optional bind address (non-loopback bind is refused unless a Bearer token is set).
- `WARP_URL` / `WARPKM_URL`: Target HTTP MCP base URL for stdio proxies (default `http://127.0.0.1:18433`).
- `HA_URL` / `HA_TOKEN`: Optional Home Assistant base URL and Long-Lived Access Token (also falls back to `~/.config/homelab/ha_creds.json`).

---

## Security Model

- **Strict Peer Allowlists & Replay Defense:** All `WKM1` UDP `:48890` input packets, `WKC1` TCP `:48891` clipboard frames, `BLNK` UDP `:18422` audio packets, Sonos UPnP `:1400`, Home Assistant REST, and `:18433` MCP/REST/SSE traffic stay strictly on your local network, USB4 P2P cable, or private Tailscale mesh. `WKC1` enforces constant-time HMAC-SHA256 verification plus a `±60 s` replay window.
- **Loopback-Only Default & Browser CSRF Defense:** The embedded HTTP server binds to `127.0.0.1:18433` by default, rejects any request carrying a browser `Origin:` header (`403 browser_origin_forbidden`), and sets `Cache-Control: no-store`.
- **Constant-Time Auth & Automatic Secret Redaction:** Optional remote agent access requires constant-time `Authorization: Bearer <token>` matching. `warpkm://config`, `GET /api/v1/config`, and `warp_preferences(action="get")` automatically redact all `*token*`, `*secret*`, and `*password*` fields (`agent_remote_token`, `ha_token`, `ClipboardToken`).
- **Safety Ceilings & Hardware Locks:**
  - `warp_send_input`: disabled by default (`agent_allow_input_injection: false`) and requires explicit `confirm: true`.
  - `warp_audio_volume`: hard-clamped by `agent_max_volume` (default `50%`).
  - `warp_display_set_nits`: hard-clamped by `agent_min_nits..agent_max_nits` (`15..450 nits`).
  - `warp_room_plugs` & whole-room scenes: strictly refuse power-off on any entity listed in `locked_plugs`.
  - Master kill switch: setting `agent_mcp_enabled: false` immediately returns `503` on all MCP/REST endpoints.
- **Hardware Panic Release:** `Ctrl + Opt + Cmd + Esc` (macOS) / `Ctrl + Alt + Win + Esc` (Windows) and a 2.5 s peer heartbeat timeout always release stuck keys and cursor grabs.

See [SECURITY.md](SECURITY.md) for the complete threat model and disclosure process.

---

## AI Authorship & Provenance

This project — including its unified 4-pillar native Windows/macOS/Linux/Android implementations, embedded & stdio MCP/REST/OpenAPI/SSE servers, test suites, CI workflows, and documentation — was generated and built in **Google Antigravity**, under the direction, testing, and architectural review of Mischa.

---

## Documentation

- [mcp/README.md](mcp/README.md) — Streamable HTTP & stdio MCP setup, 20 tools across 4 pillars, resources, prompts, REST/SSE, and guardrails.
- [llms.txt](llms.txt) — Concise machine-readable index for LLMs and autonomous coding agents.
- [AGENTS.md](AGENTS.md) — Quick architecture & codebase orientation for coding agents.
- [skills/warpkm/SKILL.md](skills/warpkm/SKILL.md) — Drop-in portable AI agent skill.
- [config/config.example.json](config/config.example.json) — Shared `~/.config/warpkm/config.json` schema.
- [CHANGELOG.md](CHANGELOG.md) — Release history (`v0.5.0` through `v1.0.0`).
- [SECURITY.md](SECURITY.md) — Security posture and vulnerability reporting.
- [CONTRIBUTING.md](CONTRIBUTING.md) — Development workflow and test checklist.
- [LICENSE](LICENSE) — MIT License.
