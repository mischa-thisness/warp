# WARP — Workspace Context for Coding Agents (v1.0.0)

Read [README.md](README.md) and [mcp/README.md](mcp/README.md) for architecture, wire protocols, 3-worker isolation invariants, and MCP/REST details.

## Quick Orientation
- **Public Repo (MIT):** `https://github.com/mischa-thisness/warp` (evolved from `warpkm` into unified **WARP v1.0.0**: **Inputs · Displays · Sound · Room**)
- **Strict 3-Worker Real-Time Isolation:**
  - **Worker 1 (`Inputs`):** Zero-lock 1 kHz `WKM1` UDP `:48890` + `WKC1` TCP `:48891` clipboard (`WH_MOUSE_LL` / `CGEventTap` / `/dev/uhid`). Must NEVER block on Display DDC/CI, Sonos UPnP, or Home Assistant HTTP.
  - **Worker 2 (`Sound`):** Dedicated async audio worker for Sonos Beam UPnP/SOAP `:1400`, `4 ms` `BLNK` UDP `:18422` PCM link, Windows CoreAudio `AudioGuard`, and Linux PipeWire `Warp Sonos Beam` virtual sink.
  - **Worker 3 (`Displays` + `Room` + `Atomic Scenes`):** Dedicated background worker for calibrated luminance (`15–450 nits`), keep-awake display blanking, Home Assistant bulbs & safety-locked plugs (`locked_plugs`), and concurrent `Focus`/`Cinema`/`Sleep` whole-room scenes.
- **Components:**
  - **Windows (`windows/WarpKMWin/`):** `.NET 8` WPF Fluent 2 4-tab app (`Inputs`, `Displays`, `Sound`, `Room`) with `Services/Display/` (`MeshTokenGuard.cs`, `DeskLuxConfig.cs`, `WindowsDisplayEngine.cs`, `PeerMacBridge.cs`, `WarpDisplayService.cs`), `Services/Audio/` (`WarpAudioEngine.cs`), `Services/Room/` (`WarpRoomClient.cs`), `Services/WarpSceneCoordinator.cs`, embedded `:18433` 20-tool MCP/REST/SSE + optional `:18432` DeskLux compat listener + `--mcp` stdio (`Services/WarpKMAgentServer.cs`), close-to-hide flyout lifecycle (`UI/WarpKMWindow.xaml.cs`), and UIPI tray recovery (`UI/TrayIconHost.cs`).
  - **macOS (`macos/`):** Native SwiftUI/AppKit 4-tab menu bar app (`Sources/WarpKM/`) adding `WarpDisplayEngine.swift`, `WarpAudioEngine.swift`, `WarpRoomClient.swift`, `WarpSceneCoordinator.swift`, and 20-tool embedded MCP (`WarpKMAgentServer.swift`), keeping strict `DispatchQueue` / `Task.detached` isolation away from `CGEventTap`.
  - **Go Linux/Android Daemon (`peer/`):** Zero-dependency Go 1.24+ `warpd` supporting Omarchy/NullG (`x86_64` & `aarch64`), always-on headless Linux servers (`peer/systemd/warpd-zima.service`), desktop Linux (`peer/systemd/warpd-omarchy.service`), and Android `/dev/uhid`:
    - `display_fabric.go` + `display_linux.go` + `display_other.go` (`ddcutil`, `brightnessctl`, `wlr-randr`, `hyprctl`, `systemd-inhibit`, headless Wayland/`vkms`/Sunshine/NanoKVM-Pro HDMI EDID awareness)
    - `audio_fabric.go` + `audio_linux.go` + `audio_other.go` (PipeWire `Warp Sonos Beam` sink + `4 ms` `BLNK` UDP `:18422` + pure-stdlib Sonos UPnP `:1400`)
    - `room_ha.go` (24/7 Home Assistant Lights, Safety-Locked Plugs & Whole-Room Scenes)
    - `mcp_server.go` (20-tool Streamable HTTP/stdio MCP + REST v1 + OpenAPI 3.1 + SSE)
    - Tests: `protocol_test.go`, `clip_sync_test.go`, `mcp_server_test.go`, `warp_fabric_test.go`.
  - **Universal Python MCP (`mcp/warp_mcp.py`, `mcp/warpkm_mcp.py`, `mcp/warpkm_clipd.py`):** Pure Python 3.9+ stdlib 20-tool stdio + `--http` MCP server (`v1.0.0`) with live `:18433` proxy, direct `WKM1`/Sonos UPnP/HA standalone fallback, and isolated 4-pillar `--self-test`.
- **Transport & Safety Invariants:**
  - **Bidirectional Liveness (`LastBidiSeenUtc` / `lastBidiSeen`):** Updated strictly on `PONG` and `HELLO_ACK`, never on unsolicited one-way `HELLO` beacons.
  - **Multi-Path `LEAVE`/`RELEASE_ALL` Fan-Out:** Fans out across all alive routes to prevent trapped cursors if the active route drops mid-session.
  - **Safety Ceilings & Locks:** `warp_send_input` requires `agent_allow_input_injection=true` AND `confirm=true`; `warp_audio_volume` enforces `agent_max_volume`; `warp_display_set_nits` enforces `agent_min_nits..agent_max_nits`; `warp_room_plugs` and scenes strictly refuse power-off on `locked_plugs`.
- **Configuration & Zero-PII Rule:** All user IPs, hostnames, HA URLs, and tokens live outside the repo in `~/.config/warpkm/config.json` (override `WARP_CONFIG_PATH` / `WARPKM_CONFIG_PATH`; RFC 5737/6598 example in `config/config.example.json`). Never commit personal paths, personal IPs, tailnet domains, tokens, or banned marketing buzzwords.
- **Wire & Agent Ports:** `UDP :48890` (`WKM1`), `TCP :48891` (`WKC1`), `UDP :18422` (`BLNK` 4 ms audio), `HTTP :1400` (Sonos UPnP/SOAP), `HTTP 127.0.0.1:18433` (unified MCP/REST/SSE), optional `HTTP 127.0.0.1:18432` (DeskLux compat).
- **Verification Commands:**
  - `dotnet build windows/WarpKMWin/WarpKMWin.csproj -c Release`
  - `cd peer && go test -v ./... && go build ./...`
  - `python3 -m py_compile mcp/warpkm_mcp.py mcp/warp_mcp.py mcp/warpkm_clipd.py`
  - `python3 mcp/warpkm_mcp.py --self-test && python3 mcp/warp_mcp.py --self-test`
