# MCP & AI Agent Integration (`WARP` v1.0.0)

**WARP** ships with an embedded **Streamable HTTP MCP, REST v1, OpenAPI 3.1, and SSE control plane** (`127.0.0.1:18433`) spanning all **4 isolated pillars** (**Inputs · Displays · Sound · Room Lights & Safety-Locked Plugs**). Across Windows 11 (`WarpKMWin.exe`), macOS (`WarpKM.app`), Linux/Android (`warpd`), and Python (`mcp/warp_mcp.py` / `mcp/warpkm_mcp.py`), it exposes:

- **Embedded Streamable HTTP MCP:** `POST http://127.0.0.1:18433/mcp` (zero runtime dependencies; protocols `2024-11-05` through `2026-01-26`)
- **Universal Stdio MCP:**
  - Cross-platform Python 3.9+ stdlib: `python3 mcp/warp_mcp.py` (or compatible alias `python3 mcp/warpkm_mcp.py`; proxies `:18433/mcp` with direct `WKM1` UDP / Sonos UPnP `:1400` / Home Assistant REST standalone fallback)
  - Windows native (zero Python): `WarpKMWin.exe --mcp`
  - Go daemon native (Omarchy Linux, headless Linux server, Android Termux): `warpd -mcp-stdio`
- **Local REST API v1 + OpenAPI 3.1:** `GET http://127.0.0.1:18433/openapi.json` & `/api/v1/*`
- **Live Server-Sent Events (SSE):** `GET http://127.0.0.1:18433/api/v1/events`
- **Agent Discovery Manifest:** `GET http://127.0.0.1:18433/.well-known/agent.json`
- **Optional DeskLux Compatibility Port:** Enable `enable_desklux_compat_listener: true` on Windows to also expose display routes on `127.0.0.1:18432`.

---

## 1-Step Client Setup

### Option A — Streamable HTTP MCP (Recommended: Zero Dependencies)
Works with **Antigravity, Cursor, Claude Code, Codex, Windsurf, OpenAI Agents SDK**:
```json
{
  "mcpServers": {
    "warp": {
      "url": "http://127.0.0.1:18433/mcp"
    }
  }
}
```
**VS Code (`.vscode/mcp.json`):**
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

### Option B — Stdio MCP (Claude Desktop / Headless / Offline Fallback)
Cross-platform Python 3.9+ stdlib (zero pip installs):
```json
{
  "mcpServers": {
    "warp": {
      "command": "python3",
      "args": ["/absolute/path/to/warp/mcp/warp_mcp.py"]
    }
  }
}
```
Windows native (zero Python required):
```json
{
  "mcpServers": {
    "warp": {
      "command": "C:\\path\\to\\WarpKMWin.exe",
      "args": ["--mcp"]
    }
  }
}
```
Headless Go daemon (Omarchy Linux / headless server / Android Termux):
```json
{
  "mcpServers": {
    "warp": {
      "command": "/usr/local/bin/warpd",
      "args": ["-mcp-stdio"]
    }
  }
}
```

Generate snippets automatically with:
```bash
python3 mcp/warp_mcp.py --print-config [http|stdio|claude|cursor|antigravity|codex|vscode]
```

---

## MCP Capabilities

### 20 Unified Tools Across 4 Pillars (with MCP Annotations & `structuredContent`)

#### Pillar 1 — Inputs (10 Tools)
| Tool | Read-Only | Destructive | What It Controls |
|---|---|---|---|
| `warp_status` | Yes | No | Active target node, local role, transport route (USB4/LAN/Tailscale), live RTT ms, bidirectionally verified USB4 bridge telemetry, packet stats, paused/locked state, safety flags |
| `warp_list_peers` | Yes | No | All configured peers, routes, screen edges, portal bounds, reachability & RTT |
| `warp_switch_target` | No | No | Switch active keyboard/mouse target to `local` or any configured peer by name/ID |
| `warp_control` | No | No | `pause`, `resume`, `toggle_pause`, `lock_to_current`, `unlock_screen_edge`, `reconnect`, `start_android_peer` |
| `warp_clipboard` | No | No | `get`, `push_to_peer`, `sync_all` UTF-8 boundary-safe clipboard transfer across mesh peers |
| `warp_peers_config` | No | No | `upsert_peer`, `remove_peer`, `set_routes`, `set_edge_layout` persisted to `~/.config/warpkm/config.json` |
| `warp_preferences` | No | No | `get` (secrets redacted) or `set` KVM, display, audio, room, hotkey, and safety settings |
| `warp_probe_routes` | Yes | No | Actively measures live `WKM1 MsgPing`/`MsgPong` UDP latency across USB4, LAN, and Tailscale routes |
| `warp_send_input` | No | **Yes (Opt-In)** | Strictly gated by `agent_allow_input_injection: true` (default `false`) AND `confirm: true` — emits synthetic `WKM1` key chords/text/mouse |
| `warp_diagnostics` | Yes | No | Checks UDP `:48890` bind, USB4/TB4 bridge L2/IPv4/disabled-service state, Accessibility/UIPI/UHID permissions, portal overlaps, and config health |

#### Pillar 2 — Displays (3 Tools)
| Tool | Read-Only | Destructive | What It Controls |
|---|---|---|---|
| `warp_display_status` | Yes | No | Calibrated target nits, local monitors (CCD HDR/DDC/WMI/CoreDisplay/`ddcutil`/`wlr-randr`), keep-awake guard, and headless Wayland/`vkms`/NanoKVM-Pro HDMI EDID state |
| `warp_display_set_nits` | No | No | Set target luminance in nits (clamped by `agent_min_nits..agent_max_nits`) or named preset (`darkroom`, `night`, `dim`, `desk`, `match`, `bright`, `max`) |
| `warp_displays_off` | No | No | Blank displays (`action="off"`) with host keep-awake (`keep_awake=true`) or wake displays (`action="wake"`); supports `dry_run` |

#### Pillar 3 — Sound (3 Tools)
| Tool | Read-Only | Destructive | What It Controls |
|---|---|---|---|
| `warp_audio_status` | Yes | No | Live Sonos Beam UPnP `:1400` volume, mute, Night Sound, Speech Enhancement, optical SPDIF state, PipeWire `Warp Sonos Beam` sink status, and `BLNK :18422` counters |
| `warp_audio_volume` | No | No | Set Sonos Beam Master volume (hard-capped by `agent_max_volume`) and/or mute state over local UPnP/SOAP `:1400` |
| `warp_audio_mode` | No | No | Set Night Sound, Speech Enhancement, Loudness, Bass/Treble/Height, EQ presets (`flat`, `cinema`, `night`, `music`, `voice`), Optical SPDIF source, playback URI, or PipeWire sink creation |

#### Pillar 4 — Room Lights, Safety-Locked Plugs & Whole-Room Scenes (4 Tools)
| Tool | Read-Only | Destructive | What It Controls |
|---|---|---|---|
| `warp_room_lights` | No | No | Inspect bulbs (`status`) or turn on/off, adjust brightness/Kelvin/RGB, or apply presets (`night`, `dim`, `cozy`, `bright`, `daylight`, `ember`) via Home Assistant |
| `warp_room_plugs` | No | **Yes (Safety-Locked)** | Inspect smart plugs + wattage telemetry (`status`), toggle plugs (`on`/`off` — strictly refuses power-off on `locked_plugs`), or dim blue LEDs (`blue_led`) |
| `warp_room_scene` | No | No | List available whole-room scenes (`action="list"`) or apply (`focus`, `cinema`, `sleep`) with optional `dry_run` |
| `warp_scene_apply` | No | No | Concurrently coordinate Displays + Sound + Room Lights & Plug LEDs in one atomic call (`focus`, `cinema`, `sleep`) while preserving safety-locked plugs |

### Live Resources (`resources/read`)
- Standard: `warpkm://status`, `warpkm://peers`, `warpkm://topology`, `warpkm://config` *(all secret tokens automatically redacted)*
- Extended pillar URIs: `warp://displays`, `warp://audio`, `warp://room`

### Built-In Prompts (`prompts/get`)
- `optimize-kvm-routing` — Probe USB4, LAN, and Tailscale routes and tune transport & polling rate
- `configure-three-node-desk` — Configure non-overlapping physical edge portals for a 3-node desk
- `diagnose-kvm-latency` — Diagnose UDP bind, USB4 IP, jitter/loss, and OS permissions

---

## REST API v1 & Real-Time SSE

Base URL: `http://127.0.0.1:18433` (override via `WARP_MCP_PORT` / `WARPKM_MCP_PORT`).

- `GET /.well-known/agent.json` — Agent discovery manifest (`name: "warp"`, `version: "1.0.0"`)
- `GET /openapi.json` — OpenAPI 3.1.0 schema
- `GET /api/v1/status`, `/api/v1/peers`, `/api/v1/topology`, `/api/v1/config`, `/api/v1/diagnostics`
- `GET /api/v1/display/status`, `/api/v1/audio/status`, `/api/v1/room/lights`, `/api/v1/room/plugs`, `/api/v1/scene`
- `GET /api/v1/events` — Real-time SSE (`event: status` + 20s `: ping`)
- `POST /api/v1/switch`, `/api/v1/control`, `/api/v1/clipboard`, `/api/v1/peers`, `/api/v1/preferences`, `/api/v1/probe`, `/api/v1/input`
- `POST /api/v1/display/nits`, `/api/v1/display/off`, `/api/v1/audio/volume`, `/api/v1/audio/mode`, `/api/v1/room/lights`, `/api/v1/room/plugs`, `/api/v1/room/scene`, `/api/v1/scene`, `/api/v1/tool/<tool_name>`

---

## Safety & Security Guardrails

- **Loopback-Only Default:** Binds `127.0.0.1:18433`. Non-loopback bind is refused unless `agent_remote_token` (or `WARP_MCP_TOKEN` / `WARPKM_MCP_TOKEN`) is configured.
- **Browser CSRF / DNS-Rebinding Block:** Any request carrying a browser `Origin:` header is rejected (`403 browser_origin_forbidden`). All JSON responses include `Cache-Control: no-store`.
- **Constant-Time Token Auth:** Remote requests require `Authorization: Bearer <token>` (or `X-Warp-Token` / `X-WarpKM-Token`) compared in constant time.
- **Master Kill Switch (`agent_mcp_enabled`):** Setting `"agent_mcp_enabled": false` immediately returns `503 agent_mcp_disabled`.
- **Zero-Hijack Input Injection Gate:** `agent_allow_input_injection` defaults to `false`; `warp_send_input` requires BOTH config opt-in AND `"confirm": true`.
- **Hardware & Acoustic Guardrails:** `warp_audio_volume` enforces `agent_max_volume`; `warp_display_set_nits` enforces `agent_min_nits..agent_max_nits`; `warp_room_plugs` and whole-room scenes refuse power-off on `locked_plugs`.
- **Automatic Secret Redaction:** `warpkm://config`, `GET /api/v1/config`, and `warp_preferences(action="get")` automatically redact `agent_remote_token`, `ha_token`, and `ClipboardToken`.

## Self-Test Verification

Run the isolated zero-mutation 4-pillar end-to-end self-test (temporary config + ephemeral loopback WKM1 UDP, mock Sonos UPnP, and mock Home Assistant servers):
```bash
python3 mcp/warp_mcp.py --self-test
python3 mcp/warpkm_mcp.py --self-test
```
