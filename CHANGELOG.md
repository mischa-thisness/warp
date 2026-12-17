# Changelog

All notable changes to **WARP** (formerly **WarpKM**) are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.0.0] - 2026-12-16

### Added — WARP Unified 4-Pillar Fabric (`Inputs · Displays · Sound · Room`)
- **Strict 3-Worker Real-Time Isolation:** Unified Inputs (`WarpKM`), Displays (`DeskLux v1.3.1`), Sound (`Sonos Beam v1.5.3`), and Room Lights & Safety-Locked Plugs (`Home Assistant`) into one cross-platform app and MCP plane while keeping the zero-lock 1 kHz `WKM1` Input path, Audio worker, and Display/Room worker strictly decoupled.
- **Windows 4-Tab Unified `WarpKMWin` (`windows/WarpKMWin/`):**
  - Integrated calibrated Display engine (`Services/Display/`: `MeshTokenGuard.cs`, `DeskLuxConfig.cs`, `WindowsDisplayEngine.cs`, `PeerMacBridge.cs`, `WarpDisplayService.cs`) supporting CCD HDR SDR-White (`0xFFFFFFEE`), DDC/CI VCP `0x10`, WMI laptop OLED, native keep-awake display blanking, and optional `:18432` DeskLux compatibility listener.
  - Integrated isolated Audio engine (`Services/Audio/WarpAudioEngine.cs`) with pure-stdlib Sonos UPnP/SOAP `:1400`, `4 ms` `BLNK` UDP `:18422` packetizer, and pure Win32 CoreAudio COM `AudioGuard` non-Bluetooth mic pinning.
  - Integrated Room & Atomic Scene engines (`Services/Room/WarpRoomClient.cs`, `Services/WarpSceneCoordinator.cs`) for Home Assistant bulbs, energy-monitoring smart plugs with `locked_plugs` safety-lock enforcement, and 1-tap `Focus` / `Cinema` / `Sleep` scenes.
  - Upgraded WPF flyout (`UI/WarpKMWindow.xaml`, `ViewModels/WarpViewModel.cs`) to 4 top-level pillar tabs (`Inputs`, `Displays`, `Sound`, `Room`) and expanded `WarpKMAgentServer.cs` to 20 MCP tools + REST v1 routes.
- **macOS 4-Tab Unified `WarpKM.app` (`macos/Sources/WarpKM/`):**
  - Added idiomatic Swift 5.9 isolated modules (`WarpDisplayEngine.swift`, `WarpAudioEngine.swift`, `WarpRoomClient.swift`, `WarpSceneCoordinator.swift`) on dedicated `DispatchQueue` / `Task.detached` executors completely decoupled from `CGEventTap`.
  - Wired all 4 tabs into `MenuBarUI.swift`, `AppModel.swift`, and the 20-tool embedded POSIX-socket MCP/REST server (`WarpKMAgentServer.swift`).
- **Linux Go `warpd` Daemon (`peer/`):**
  - `display_fabric.go` + `display_linux.go`: `ddcutil`, `brightnessctl`, `/sys/class/backlight`, Wayland `wlr-randr`/`hyprctl`/`xset`, `systemd-inhibit` keep-awake, plus headless Wayland (`WLR_BACKENDS=headless` / `vkms` + Sunshine/QSV) and NanoKVM-Pro OOB HDMI EDID inspector.
  - `audio_fabric.go` + `audio_linux.go`: PipeWire virtual sink (`Warp Sonos Beam`) manager, `4 ms` `BLNK` UDP `:18422` wire codec + `parec`/`pw-cat` PCM streamer, and pure-stdlib Sonos UPnP/SOAP `:1400` controller.
  - `room_ha.go`: 24/7 Home Assistant Lights, Safety-Locked Plugs, and Whole-Room Scene Engine (`Focus` / `Cinema` / `Sleep`).
  - Systemd service templates (`peer/systemd/warpd-zima.service`, `peer/systemd/warpd-omarchy.service`), 20-tool MCP/REST wiring in `peer/mcp_server.go`, and unit test suite (`peer/warp_fabric_test.go`).
- **Unified Python MCP Server (`mcp/warp_mcp.py` + `mcp/warpkm_mcp.py` v1.0.0):**
  - Expanded to 20 tools across all 4 pillars with live `:18433` proxying, direct standalone `WKM1` / Sonos UPnP / Home Assistant fallback, `mcp/warp_mcp.py` canonical alias, and isolated 33-check 4-pillar `--self-test`.
- **Issue Form & CI Hardening:** Added `.github/ISSUE_TEMPLATE/session-goal.yml` and upgraded `.github/workflows/ci.yml` to verify `linux/arm64` cross-compilation, both `warpkm_mcp.py` and `warp_mcp.py` self-tests, and automated PII + copy hygiene checks.

## [0.6.1] - 2026-12-16

### Added
- **macOS USB4 / Thunderbolt 4 Auto-IP & Route Guard (`macos/scripts/warpkm-usb4-autoip.sh`, `macos/launchdaemons/dev.warpkm.usb4-autoip.plist`):** Symmetric macOS companion to Windows' `warpkm-usb4-autoip.ps1`. Ensures the macOS `Thunderbolt Bridge` network service stays enabled at static `10.99.99.1/30` (no router), applies `mtu 9000` and `net.inet.tcp.tso=0` to avoid asymmetric `bridge0` TX stalls, guards the `10.99.99.0/30` route against VPN/Tailscale exit-node hijacks, clears stale static host routes, and supports `--status`, `--install`, and `--uninstall`.

### Fixed
- **Windows Flyout Window-Close Crash, UIPI Tray Recovery & Build Deploy Race (`WarpKMWindow.xaml.cs`, `App.xaml.cs`, `TrayIconHost.cs`, `windows/build.ps1`):**
  - **Flyout Lifecycle Hardening (`WarpKMWindow.xaml.cs`, `App.xaml.cs`):** Overrode `OnClosing` so `Alt+F4` or external `WM_CLOSE` hides the flyout instead of permanently disposing the WPF `Window` under `ShutdownMode="OnExplicitShutdown"`, added `EnsureWindow()` / `ShowFlyoutSafe()` automatic window recreation and `DispatcherUnhandledException`/`AppDomain`/`TaskScheduler` logging, and prevented secondary `--tray`/`--minimized` launches from firing the single-instance flyout wake event. Eliminates the unhandled `InvalidOperationException` crash on subsequent `ShowFlyout()` calls.
  - **Elevated Tray Auto-Recovery (`TrayIconHost.cs`):** Allowed `TaskbarCreated` through UIPI via `ChangeWindowMessageFilterEx` so an elevated `WarpKMWin` tray icon automatically re-registers after `explorer.exe` restarts.
  - **Elevation-Aware Hot-Redeploy (`windows/build.ps1`):** Synchronizes builds to the scheduled task's deployed directory when `-RestartTray` runs elevated, waits for process exit/startup confirmation, and preserves any live elevated instance without sending destructive task restarts when invoked non-elevated.
- **Bidirectional Path Verification & Multi-Path `LEAVE`/`RELEASE_ALL` Fan-Out (Windows + macOS):**
  - **Asymmetric Blackhole Immunity (`WkmProtocol.cs`, `UdpEngine.cs`, `UDPEngine.swift`, `WarpKMAgentServer.cs`, `WarpKMAgentServer.swift`, `MenuBarUI.swift`):** Track per-route bidirectional liveness (`LastBidiSeenUtc` / `lastBidiSeen`, updated strictly on `PONG` and `HELLO_ACK`, never on unsolicited one-way `HELLO` beacons). `Auto` transport selection now strictly prefers bidirectionally verified routes (`USB4 > LAN > Tailscale`) so one-way asymmetric routes (e.g. dual-homed Wi-Fi/Ethernet firewall drops or VPN/Tailscale exit-node route hijacks on `bridge0`) can never hijack `active_transport` or falsely report `usb4.peer_reachable: true`.
  - **Zero-Trap Cursor Return (`UdpEngine.cs`, `UDPEngine.swift`):** `SendLeave` retries (1 ms / 3 ms, carrying the same deduplicated `(sessionId, seq)`) and `SendReleaseAll` now fan out across all alive routes for the target peer, preventing trapped cursors even if the active transport drops mid-session.
  - **Faster macOS USB4 Route Guard (`macos/scripts/warpkm-usb4-autoip.sh`, `macos/launchdaemons/dev.warpkm.usb4-autoip.plist`):** Tightened LaunchDaemon `StartInterval` from `300 s` to `30 s` so `10.99.99.0/30 -> bridge0` recovers quickly after link bounces or VPN route refreshes.
- **Automatic USB4 / TB4 Hot-Plug Detection, Self-Heal & Bridge Diagnostics (Windows + macOS):**
  - **Windows (`windows/scripts/warpkm-usb4-autoip.ps1`, `WarpConfig.cs`, `UdpEngine.cs`, `WarpViewModel.cs`, `WarpKMAgentServer.cs`):** Prefers active `Up` USB4/TB4 P2P adapters, clears stale duplicate `/30` bindings from inactive/ghosted USB4 adapters after switching physical ports, retries Private network profile assignment, flushes incomplete peer ARP entries, cuts USB4 interface poll lag from `15 s` to `3 s` with coalesced multi-wave `NetworkChange` reprobes (`300 ms` / `1.5 s` / `3.5 s`), and auto-provisions missing `/30` IPv4 when running elevated.
  - **macOS (`UDPEngine.swift`, `AppModel.swift`, `MenuBarUI.swift`, `WarpKMAgentServer.swift`, `ClipboardSyncService.swift`, `macos/build.sh`):** Detects active `bridge0` L2 media via `SIOCGIFMEDIA` (`IFM_ACTIVE`) even when `Thunderbolt Bridge` is disabled in macOS Network Settings and surfaces actionable diagnostics in the menu bar UI and `/api/v1/diagnostics`; adds `isFresh` (`< 2.0 s`) fast failover parity in `Auto` mode and multi-wave `NWPathMonitor` reprobes; prioritizes `~/.config/warpkm/config.json` over stale `UserDefaults` on launch; enforces `±60 s` replay window + peer-IP allowlist and defers duplicate pasteboard watching if TCP `:48891` is owned by an external `warpkm_clipd.py` daemon; auto-detects installed `Apple Development:` codesigning identities in `macos/build.sh` to preserve macOS Accessibility TCC across rebuilds.
- **Live USB4 Bridge Status Freshness When UI Closed (`UdpEngine.cs`, `WarpViewModel.cs`, `AppModel.swift`, `WarpKMAgentServer.swift`):** Kept live USB4 peer reachability and bridge interface telemetry fresh in `/api/v1/status`, `/api/v1/diagnostics`, and CLI `status` even while the Windows tray flyout or macOS menu bar popover is closed.
- **Windows Downstream `WH_MOUSE_LL` Keepalive During Remote Control (`Win32InputController.cs`):** Emits a ~1 Hz absolute zero-movement synthetic mouse keepalive (`MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK` at the parked cursor coordinate) while actively forwarding physical input to a remote peer (stopping 1.5 s after input ceases so Windows idle/sleep timers remain exact). Passes straight through WarpKM's `LLMHF_INJECTED` guard to downstream hooks so background input watchdogs (such as dictation apps) never falsely detect hook silence, re-arm ahead of WarpKM, or hijack remote modifier keys.

### Changed
- **Documentation, AI Discovery & `v0.6.1` Runtime/MCP Alignment:** Updated `README.md`, `llms.txt`, `AGENTS.md`, `mcp/README.md`, `mcp/warpkm_mcp.py`, `WarpKMAgentServer.cs`, `WarpKMWin.csproj`, `peer/mcp_server.go`, `macos/Sources/WarpKM/Protocol.swift`, and `macos/Info.plist` to `v0.6.1`, documenting bidirectional path verification, multi-path `LEAVE`/`RELEASE_ALL` fan-out, and Windows flyout/UIPI tray recovery, and scrubbing marketing copy from OpenAPI metadata and issue templates.
- **Unified `0.6.0` Runtime & Documentation Alignment:** Aligned runtime version strings (`WarpKMWin.csproj`, `WarpKMAgentServer.cs`, `macos/Info.plist`, `Protocol.swift`, `mcp/warpkm_mcp.py`, `peer/mcp_server.go`) and repository docs (`README.md`, `llms.txt`, `mcp/README.md`, `SECURITY.md`, `skills/warpkm/SKILL.md`, `AGENTS.md`) to `v0.6.0`, including `WKC1` security details and USB4/TB4 auto-IP diagnostics guidance.
- **OLED × Google Neon Visual Rebrand & Technical Copy Polish (`README.md`, `docs/assets/`, `llms.txt`, `SECURITY.md`, `mcp/README.md`, `skills/`):** Regenerated hero banner, GitHub social preview, luminous vector icon, architecture blueprint, and showcase frames in true `#000000` OLED Neon styling, and refined repo descriptions, badges, and docs to focus on concrete engineering specifications and technical differentiators.

## [v0.6.0] — 2026-12-04

### Highlights
- **CI & Repo Hygiene:** Upgraded CI to Node 24-compatible Actions (`@v7`/`@v6`) with concurrency/timeouts, normalized `.gitattributes`, and added Dependabot & Issue/PR templates.

### Security
- **WKC1 Replay Defense & Strict Peer Allowlists (`84e66ed`):** Enforced `±60 s` timestamp freshness checks alongside constant-time HMAC-SHA256 verification on `WKC1` TCP `:48891` clipboard frames, and enforced configured-peer source-IP allowlists on both `WKM1` UDP `:48890` and `WKC1` TCP `:48891`.

### Added
- **Cross-OS `WKC1` Clipboard Sync (`6215b4c`):** Added authenticated TCP `:48891` (`WKC1`) cross-OS clipboard synchronization across macOS, Windows, Android, and the Go peer daemon.

### Changed
- **Documentation & Visual Assets (`84e66ed`, `ca3030a`, `a2f0fcb`):** Updated `README.md` security model and visual-suite assets (hero banner, schematics, screenshots, and social preview).

## [v0.5.0] — 2026-11-29

### Added
- **Initial MIT Public Release (`6359153`, `236d952`, `0d138e6`):**
  - Ultra-low-latency 26-byte UDP (`WKM1` `:48890`) software KVM spanning macOS (`WarpKM.app`), Windows 11 (`WarpKMWin`), Android UHID, and Linux (`warpkm-peer`), with hardware panic release and 2.5 s peer heartbeat timeout.
  - Embedded Streamable HTTP MCP, REST API v1, OpenAPI 3.1, and SSE server (`127.0.0.1:18433`), zero-hijack `warp_send_input` gate (`agent_allow_input_injection: false` default + explicit `confirm: true`), portable AI agent skill (`skills/warpkm/SKILL.md`), `llms.txt`, `AGENTS.md`, `SECURITY.md`, and `CONTRIBUTING.md`.
