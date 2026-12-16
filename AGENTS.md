# WarpKM — Workspace Context for Coding Agents (v0.6.1)

Read `README.md` and `mcp/README.md` for architecture, wire protocol, and MCP/REST details.

## Quick Orientation
- **Public Repo (MIT):** `https://github.com/mischa-thisness/warpkm`
- **Components:**
  - **Windows (`windows/WarpKMWin/`):** `.NET 8` WPF Fluent 2 KVM host/client (`WarpKMWin.csproj`), close-to-hide flyout lifecycle (`UI/WarpKMWindow.xaml.cs` `OnClosing` + `App.xaml.cs` `EnsureWindow()`/`ShowFlyoutSafe()`), UIPI-aware tray icon recovery (`UI/TrayIconHost.cs` `ChangeWindowMessageFilterEx` for `TaskbarCreated`), bidirectional path-verified UDP engine & multi-path `LEAVE`/`RELEASE_ALL` fan-out (`Services/UdpEngine.cs`, `Services/WkmProtocol.cs`), Named Pipe CLI (`Services/WarpIpcServer.cs`), embedded Streamable HTTP MCP/REST/SSE + native `--mcp` stdio (`Services/WarpKMAgentServer.cs`), elevation-aware publish/scheduled-task sync (`windows/build.ps1`), and configurable USB4 P2P script (`windows/scripts/warpkm-usb4-autoip.ps1`).
  - **macOS (`macos/`):** Native SwiftUI/AppKit menu bar app (`Sources/WarpKM/`, bundle ID `dev.warpkm.app`, build via `macos/build.sh` with automatic `Apple Development:` identity detection), bidirectional path-verified UDP engine & multi-path `LEAVE`/`RELEASE_ALL` fan-out (`Sources/WarpKM/UDPEngine.swift`), Unix socket CLI (`Sources/WarpKMCLI/main.swift`), embedded POSIX-socket MCP/REST/SSE (`Sources/WarpKM/WarpKMAgentServer.swift`), configurable USB4/TB4 bridge & 30 s route guard (`macos/scripts/warpkm-usb4-autoip.sh`, `macos/launchdaemons/dev.warpkm.usb4-autoip.plist`), and LaunchAgent template (`macos/launchagents/dev.warpkm.app.plist`).
  - **Go Peer (`peer/`):** Zero-dependency Go 1.24+ peer daemon (`main.go`, `protocol.go`, `clip_sync.go`, `android_uhid.go`, `win32_windows.go`, `stub_other.go`) plus embedded Go HTTP/stdio MCP/REST/SSE (`mcp_server.go`) and unit tests (`protocol_test.go`, `clip_sync_test.go`, `mcp_server_test.go`).
  - **Universal Python MCP & Clipboard Daemon (`mcp/warpkm_mcp.py`, `mcp/warpkm_clipd.py`):** Pure Python 3.9+ stdlib stdio + `--http` MCP server (`v0.6.1`) with live HTTP proxy, standalone `WKM1` UDP fallback, `--print-config`, isolated `--self-test`, and standalone `WKC1` TCP `:48891` clipboard sync daemon.
  - **AI Discovery:** `llms.txt`, `mcp/README.md`, `skills/warpkm/SKILL.md`, `/.well-known/agent.json`, `/openapi.json`.
- **Transport Invariants (`v0.6.1`):**
  - **Bidirectional Liveness (`LastBidiSeenUtc` / `lastBidiSeen`):** Updated strictly on `PONG` and `HELLO_ACK`, never on unsolicited one-way `HELLO` beacons. `Auto` transport selection strictly prefers bidirectionally verified routes (`USB4 > LAN > Tailscale`) so asymmetric blackholes cannot hijack `active_transport` or fake `usb4.peer_reachable`.
  - **Multi-Path `LEAVE`/`RELEASE_ALL` Fan-Out:** `SendLeave` retries (1 ms / 3 ms, deduplicated `(sessionId, seq)`) and `SendReleaseAll` fan out across all alive routes for the target peer to prevent trapped cursors if the active route drops mid-session.
- **Configuration & Zero-PII Rule:** All user peer IPs, hostnames, and optional remote tokens live strictly outside the repo in `~/.config/warpkm/config.json` (fallback `~/.warpkm/config.json`, override `WARPKM_CONFIG_PATH`; clean RFC 5737/6598 example in `config/config.example.json`). Never commit personal hostnames, LAN/Tailscale IPs, serial numbers, local home paths, or tokens.
- **Wire & Agent Ports:** `UDP :48890` (`WKM1` 20-byte header + compact binary payload, magic `0x574B`, version `1`, DSCP EF `0xB8`, strict source-IP allowlist), `TCP :48891` (`WKC1` clipboard sync with constant-time HMAC-SHA256 + `±60 s` replay window + peer-IP allowlist), `HTTP 127.0.0.1:18433` (`/mcp`, `/api/v1/*`, `/api/v1/events` SSE, `/openapi.json`, `/.well-known/agent.json`; override via `WARPKM_MCP_PORT`).
- **Verification Commands:**
  - `dotnet build windows/WarpKMWin/WarpKMWin.csproj -c Release`
  - `cd peer && go test -v ./... && go build ./...`
  - `python3 -m py_compile mcp/warpkm_mcp.py mcp/warpkm_clipd.py && python3 mcp/warpkm_mcp.py --self-test`
