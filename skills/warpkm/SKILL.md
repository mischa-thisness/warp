---
name: warpkm
description: Inspect and control WARP (v1.0.0) across all 4 isolated pillars — Inputs (26B WKM1 UDP KVM + WKC1 clipboard), Displays (calibrated nits + keep-awake power), Sound (Sonos Beam UPnP :1400 + 4ms BLNK :18422 + PipeWire/AudioGuard), and Room Lights & Safety-Locked Plugs (Home Assistant + atomic Focus/Cinema/Sleep scenes) — via embedded Streamable HTTP MCP (:18433/mcp), stdio MCP, REST v1, or SSE.
---

# WARP — Portable AI Agent Skill (v1.0.0)

Use this skill whenever the user wants to control their multi-machine desk or room: switch keyboard/mouse focus, sync clipboards, probe USB4/LAN/Tailscale latency, match monitor luminance in nits or blank displays with keep-awake, control Sonos Beam volume/EQ/Night Sound/Speech Enhancement/Optical SPDIF, adjust Home Assistant lights or smart plugs, or trigger atomic Whole-Room Scenes (`Focus`, `Cinema`, `Sleep`).

## Preferred Control Ladder

1. **MCP First (Fastest & Richest):**
   - Connect via Streamable HTTP at `http://127.0.0.1:18433/mcp` (embedded in `WarpKMWin.exe`, `WarpKM.app`, `warpd -mcp-http`, or `python3 mcp/warp_mcp.py --http`), OR via stdio (`python3 mcp/warp_mcp.py`, `python3 mcp/warpkm_mcp.py`, `WarpKMWin.exe --mcp`, or `warpd -mcp-stdio`).
   - Call `warp_status` (or pillar status tools `warp_display_status`, `warp_audio_status`, `warp_room_lights`) first when live state is unknown.
2. **Local REST API / SSE (Non-MCP Agents):**
   - Schema & manifest: `GET /openapi.json`, `GET /.well-known/agent.json`.
   - Live status & SSE: `GET /api/v1/status`, `/api/v1/display/status`, `/api/v1/audio/status`, `/api/v1/room/lights`, `/api/v1/events`.
   - Actions: `POST /api/v1/switch`, `/api/v1/control`, `/api/v1/clipboard`, `/api/v1/display/nits`, `/api/v1/display/off`, `/api/v1/audio/volume`, `/api/v1/audio/mode`, `/api/v1/room/lights`, `/api/v1/room/plugs`, `/api/v1/scene`.

## High-Signal Tool Selection (20 Tools)

- **Inputs (10):** `warp_status`, `warp_list_peers`, `warp_switch_target`, `warp_control` (`lock_to_current`, `pause`, `resume`, `reconnect`, `start_android_peer`), `warp_clipboard`, `warp_peers_config`, `warp_preferences`, `warp_probe_routes`, `warp_send_input` *(opt-in only)*, `warp_diagnostics`.
- **Displays (3):** `warp_display_status`, `warp_display_set_nits(nits=240 | preset="night")`, `warp_displays_off(action="off" | "wake", keep_awake=true)`.
- **Sound (3):** `warp_audio_status`, `warp_audio_volume(volume=28, muted=false)`, `warp_audio_mode(night_mode=..., speech_enhancement=..., eq_preset="cinema", optical_spdif=true)`.
- **Room & Scenes (4):** `warp_room_lights(action="status"|"on"|"off"|"preset", preset="cozy")`, `warp_room_plugs(action="status"|"on"|"off"|"blue_led")`, `warp_room_scene(action="list"|"apply")`, `warp_scene_apply(scene="focus"|"cinema"|"sleep")`.

## Safety & Isolation Guardrails

- **Never hijack live physical input silently:** `warp_send_input` is disabled by default (`agent_allow_input_injection: false`) and requires BOTH explicit config opt-in AND `confirm: true`.
- **Respect hardware safety ceilings:** Never bypass `agent_max_volume`, `agent_min_nits..agent_max_nits`, or `locked_plugs` (critical plugs like UPS/router/server power strictly refuse power-off).
- **Zero secret leakage:** Never echo `agent_remote_token`, `ha_token`, or `ClipboardToken`; `warpkm://config` and `GET /api/v1/config` automatically redact all tokens.
- **Emergency cursor recovery:** Call `warp_switch_target(target="local")` or use the hardware panic chord (`Ctrl+Opt+Cmd+Esc` on macOS / `Ctrl+Alt+Win+Esc` on Windows).
