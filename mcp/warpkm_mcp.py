#!/usr/bin/env python3
"""
warpkm_mcp.py (aliased by warp_mcp.py) — Universal Zero-Dependency Stdio & Streamable HTTP MCP Server for WARP (v1.0.0).

Pure Python 3.9+ stdlib (zero pip packages required). Works on macOS, Windows 11, Linux (Omarchy/NullG/headless), and Android Termux:
  1. Fast Path (Live Desktop App / Go Daemon): Proxies MCP JSON-RPC 2.0 to the embedded Streamable HTTP MCP
     endpoint inside WARP (WarpKM.app on macOS, WarpKMWin.exe on Windows, or warpd on Linux) at
     http://127.0.0.1:18433/mcp (override via WARP_URL/WARPKM_URL, WARP_MCP_PORT/WARPKM_MCP_PORT, and optional WARP_MCP_TOKEN/WARPKM_MCP_TOKEN).
  2. Standalone Fallback (Headless / App Closed): Reads & writes ~/.config/warpkm/config.json, speaks the
     26-byte binary UDP WKM1 protocol (:48890) directly for Inputs, calibrated luminance targets for Displays,
     Sonos Beam UPnP/SOAP (:1400) for Sound, and Home Assistant REST for Room Lights, Safety-Locked Plugs,
     and atomic Whole-Room Scenes (Focus / Cinema / Sleep).
  3. Built-in Streamable HTTP + REST API v1 + OpenAPI 3.1 + Agent Manifest + Live SSE Server (`--http`).

Usage:
  python3 mcp/warp_mcp.py                                  # Start MCP stdio server (alias: mcp/warpkm_mcp.py)
  python3 mcp/warp_mcp.py --http --port 18433              # Start Streamable HTTP MCP + REST + SSE server
  python3 mcp/warp_mcp.py --print-config http              # Print MCP client JSON snippet
  python3 mcp/warp_mcp.py --self-test                      # Run isolated zero-mutation end-to-end test suite
"""
from __future__ import annotations

import argparse
import concurrent.futures
import copy
import hmac
import http.server
import json
import os
import platform
import queue
import random
import shutil
import socket
import socketserver
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from xml.sax.saxutils import escape as xml_escape

SERVER_NAME = "warp"
SERVER_VERSION = "1.0.0"
DEFAULT_MCP_PORT = 18433
WKM_MAGIC = 0x574B  # "WK"
WKM_VERSION = 1
WKM_HEADER_SIZE = 20
WKM_DEFAULT_PORT = 48890

MSG_HELLO = 0x01
MSG_HELLO_ACK = 0x02
MSG_ENTER = 0x03
MSG_LEAVE = 0x04
MSG_MOUSE_REL = 0x05
MSG_MOUSE_BTN = 0x06
MSG_MOUSE_WHEEL = 0x07
MSG_KEY = 0x08
MSG_RELEASE_ALL = 0x09
MSG_PING = 0x0A
MSG_PONG = 0x0B
MSG_CLIPBOARD_TEXT = 0x0C
MSG_ROLE_SYNC = 0x0D

EDGE_MAP = {"left": 0, "right": 1, "top": 2, "bottom": 3}
BTN_MAP = {"left": 0, "right": 1, "middle": 2, "x1": 3, "back": 3, "x2": 4, "forward": 4}

SUPPORTED_PROTOCOLS = {
    "2024-11-05",
    "2025-03-26",
    "2025-06-18",
    "2025-11-25",
    "2026-01-26",
}


# ---------------------------------------------------------------------------
# Config Resolution, Persistence & Security Helpers
# ---------------------------------------------------------------------------

def resolve_config_path() -> Path:
    env_p = (os.environ.get("WARP_CONFIG_PATH") or os.environ.get("WARPKM_CONFIG_PATH") or "").strip()
    if env_p:
        return Path(env_p)
    xdg = Path.home() / ".config" / "warpkm" / "config.json"
    if xdg.exists():
        return xdg
    legacy = Path.home() / ".warpkm" / "config.json"
    if legacy.exists():
        return legacy
    return xdg


def default_config() -> Dict[str, Any]:
    host = socket.gethostname() or "warpkm-host"
    is_mac = platform.system().lower() == "darwin"
    return {
        "LocalName": host,
        "PrimaryPeerName": "desk-pc" if is_mac else "studio-mac",
        "PixelPeerName": "phone-peer",
        "Enabled": True,
        "Role": "Dual",
        "Transport": "Auto",
        "CrossingEdge": "Left" if is_mac else "Right",
        "MacPortal": {"Position": 0.5, "Span": 0.54, "PhysicalInches": 16.0},
        "PollingRateHz": 500,
        "Sensitivity": 1.0,
        "BarrierMs": 40,
        "SwapCmdCtrl": True,
        "ClipboardSync": True,
        "LockToCurrent": False,
        "ScrollNatural": False,
        "HotkeyToggle": "Ctrl+Opt+W" if is_mac else "Ctrl+Alt+W",
        "HotkeyPanic": "Ctrl+Opt+Cmd+Esc" if is_mac else "Ctrl+Alt+Win+Esc",
        "Usb4PeerIp": "10.99.99.2" if is_mac else "10.99.99.1",
        "LanPeerIp": "",
        "TailscalePeerIp": "",
        "PixelEnabled": True,
        "PixelEdge": "Bottom",
        "PixelPortal": {"Position": 0.5, "Span": 0.11, "PhysicalInches": 6.8},
        "PixelLanIp": "",
        "PixelTailscaleIp": "",
        "ExtraPeers": [],
        "agent_mcp_enabled": True,
        "agent_mcp_port": DEFAULT_MCP_PORT,
        "agent_remote_token": "",
        "agent_allow_input_injection": False,
        "target_nits": 240.0,
        "agent_min_nits": 15.0,
        "agent_max_nits": 450.0,
        "sonos_ip": "",
        "sonos_rincon": "",
        "beam_link_peer_ip": "",
        "agent_max_volume": 50,
        "ha_url": "",
        "ha_token": "",
        "locked_plugs": [],
    }


def load_config() -> Dict[str, Any]:
    cfg = default_config()
    path = resolve_config_path()
    try:
        if path.exists():
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                cfg.update(raw)
    except Exception:
        pass
    if not isinstance(cfg.get("ExtraPeers"), list):
        cfg["ExtraPeers"] = []
    if not isinstance(cfg.get("MacPortal"), dict):
        cfg["MacPortal"] = {"Position": 0.5, "Span": 0.54, "PhysicalInches": 16.0}
    if not isinstance(cfg.get("PixelPortal"), dict):
        cfg["PixelPortal"] = {"Position": 0.5, "Span": 0.11, "PhysicalInches": 6.8}
    return cfg


def save_config(cfg: Dict[str, Any]) -> None:
    path = resolve_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def resolve_mcp_port(cfg: Optional[Dict[str, Any]] = None) -> int:
    env_p = (os.environ.get("WARP_MCP_PORT") or os.environ.get("WARPKM_MCP_PORT") or "").strip()
    if env_p.isdigit():
        val = int(env_p)
        if 1 <= val <= 65535:
            return val
    c = cfg if cfg is not None else load_config()
    try:
        val = int(c.get("agent_mcp_port", DEFAULT_MCP_PORT))
        if 1 <= val <= 65535:
            return val
    except Exception:
        pass
    return DEFAULT_MCP_PORT


def resolve_remote_token(cfg: Optional[Dict[str, Any]] = None) -> str:
    env_t = (os.environ.get("WARP_MCP_TOKEN") or os.environ.get("WARPKM_MCP_TOKEN") or "").strip()
    if env_t:
        return env_t
    c = cfg if cfg is not None else load_config()
    return str(c.get("agent_remote_token", "") or "").strip()


def constant_time_eq(a: str, b: str) -> bool:
    if not a or not b:
        return False
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def redact_secrets(obj: Any) -> Any:
    if isinstance(obj, dict):
        out: Dict[str, Any] = {}
        for k, v in obj.items():
            kl = str(k).lower()
            if any(tok in kl for tok in ("token", "secret", "password")) and isinstance(v, str) and v:
                out[k] = "***REDACTED***"
            else:
                out[k] = redact_secrets(v)
        return out
    if isinstance(obj, list):
        return [redact_secrets(x) for x in obj]
    return obj


# ---------------------------------------------------------------------------
# WKM1 26-Byte Binary UDP Wire Protocol Helpers (Pure Stdlib)
# ---------------------------------------------------------------------------

def wkm_encode_header(msg_type: int, seq: int, ts_ns: int, session_id: int) -> bytes:
    return struct.pack("<HBB I Q I", WKM_MAGIC, WKM_VERSION, msg_type & 0xFF, seq & 0xFFFFFFFF, ts_ns & 0xFFFFFFFFFFFFFFFF, session_id & 0xFFFFFFFF)


def wkm_decode_header(data: bytes) -> Optional[Tuple[int, int, int, int]]:
    if len(data) < WKM_HEADER_SIZE:
        return None
    magic, ver, mtype, seq, ts_ns, sid = struct.unpack_from("<HBB I Q I", data, 0)
    if magic != WKM_MAGIC or ver != WKM_VERSION:
        return None
    return mtype, seq, ts_ns, sid


def wkm_send_udp(ip: str, port: int, payload: bytes) -> bool:
    ip = (ip or "").strip()
    if not ip:
        return False
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.sendto(payload, (ip, int(port or WKM_DEFAULT_PORT)))
        return True
    except Exception:
        return False
    finally:
        sock.close()


def wkm_probe_route(transport: str, ip: str, port: int = WKM_DEFAULT_PORT, samples: int = 3, timeout_ms: int = 400) -> Dict[str, Any]:
    ip = (ip or "").strip()
    samples = max(1, min(10, int(samples)))
    timeout_sec = max(0.1, min(2.0, int(timeout_ms) / 1000.0))
    if not ip:
        return {
            "transport": transport, "ip": "", "port": port, "reachable": False,
            "sent": 0, "received": 0, "loss_pct": 100.0,
            "min_ms": None, "p50_ms": None, "max_ms": None, "peer_proc_us": None,
        }

    sid = random.randint(1, 0xFFFFFFFF)
    bench_id = 0x50524F42  # "PROB"
    rtts: List[float] = []
    procs: List[float] = []
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(timeout_sec)
    try:
        for seq in range(1, samples + 1):
            t0 = time.monotonic_ns()
            hdr = wkm_encode_header(MSG_PING, seq, t0, sid)
            pkt = hdr + struct.pack("<IQ", bench_id, t0)
            sock.sendto(pkt, (ip, int(port or WKM_DEFAULT_PORT)))
            try:
                rx, _ = sock.recvfrom(128)
                t1 = time.monotonic_ns()
                dec = wkm_decode_header(rx)
                if dec and dec[0] == MSG_PONG and len(rx) >= 36:
                    _, sent_ns, proc_us = struct.unpack_from("<IQI", rx, 20)
                    delta = (t1 - sent_ns) if t1 >= sent_ns else (t1 - t0)
                    rtts.append(round(max(0.01, delta / 1_000_000.0), 3))
                    procs.append(float(proc_us))
            except socket.timeout:
                pass
            except OSError:
                break
    except OSError:
        pass
    finally:
        sock.close()

    if not rtts:
        return {
            "transport": transport, "ip": ip, "port": port, "reachable": False,
            "sent": samples, "received": 0, "loss_pct": 100.0,
            "min_ms": None, "p50_ms": None, "max_ms": None, "peer_proc_us": None,
        }
    rtts.sort()
    return {
        "transport": transport,
        "ip": ip,
        "port": port,
        "reachable": True,
        "sent": samples,
        "received": len(rtts),
        "loss_pct": round((samples - len(rtts)) / samples * 100.0, 1),
        "min_ms": rtts[0],
        "p50_ms": rtts[len(rtts) // 2],
        "max_ms": rtts[-1],
        "peer_proc_us": round(sum(procs) / len(procs), 1) if procs else 0.0,
    }


def utf8_safe_prefix(text: str, max_bytes: int = 1350) -> bytes:
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return raw
    end = max_bytes
    while end > 0 and (raw[end] & 0xC0) == 0x80:
        end -= 1
    return raw[:end]


def read_local_clipboard() -> str:
    sys_name = platform.system().lower()
    try:
        if sys_name == "darwin" and shutil.which("pbpaste"):
            return subprocess.check_output(["pbpaste"], timeout=2.0).decode("utf-8", errors="replace")
        if sys_name == "windows":
            out = subprocess.check_output(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-Clipboard -Raw"],
                timeout=3.0,
            )
            return out.decode("utf-8", errors="replace")
        for cmd in (["wl-paste", "-n"], ["xclip", "-o", "-selection", "clipboard"], ["xsel", "-ob"]):
            if shutil.which(cmd[0]):
                return subprocess.check_output(cmd, timeout=2.0).decode("utf-8", errors="replace")
    except Exception:
        pass
    return ""


def write_local_clipboard(text: str) -> bool:
    sys_name = platform.system().lower()
    try:
        if sys_name == "darwin" and shutil.which("pbcopy"):
            subprocess.run(["pbcopy"], input=text.encode("utf-8"), timeout=2.0, check=True)
            return True
        if sys_name == "windows":
            subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", "Set-Clipboard -Value ([Console]::In.ReadToEnd())"],
                input=text.encode("utf-8"),
                timeout=3.0,
                check=True,
            )
            return True
        for cmd in (["wl-copy"], ["xclip", "-i", "-selection", "clipboard"], ["xsel", "-ib"]):
            if shutil.which(cmd[0]):
                subprocess.run(cmd, input=text.encode("utf-8"), timeout=2.0, check=True)
                return True
    except Exception:
        pass
    return False


# ---------------------------------------------------------------------------
# HID Mapping for Opt-In Gated warp_send_input
# ---------------------------------------------------------------------------

KEY_NAME_TO_HID: Dict[str, int] = {
    "enter": 0x28, "return": 0x28, "esc": 0x29, "escape": 0x29, "backspace": 0x2A, "bksp": 0x2A,
    "tab": 0x2B, "space": 0x2C, "spacebar": 0x2C, "-": 0x2D, "=": 0x2E, "[": 0x2F, "]": 0x30,
    "\\": 0x31, ";": 0x33, "'": 0x34, "`": 0x35, ",": 0x36, ".": 0x37, "/": 0x38, "capslock": 0x39,
    "f1": 0x3A, "f2": 0x3B, "f3": 0x3C, "f4": 0x3D, "f5": 0x3E, "f6": 0x3F,
    "f7": 0x40, "f8": 0x41, "f9": 0x42, "f10": 0x43, "f11": 0x44, "f12": 0x45,
    "insert": 0x49, "home": 0x4A, "pageup": 0x4B, "delete": 0x4C, "end": 0x4D, "pagedown": 0x4E,
    "right": 0x4F, "left": 0x50, "down": 0x51, "up": 0x52,
    "ctrl": 0xE0, "lctrl": 0xE0, "control": 0xE0, "shift": 0xE1, "lshift": 0xE1,
    "alt": 0xE2, "opt": 0xE2, "option": 0xE2, "lalt": 0xE2,
    "cmd": 0xE3, "win": 0xE3, "meta": 0xE3, "super": 0xE3, "gui": 0xE3, "lcmd": 0xE3, "lwin": 0xE3,
    "rctrl": 0xE4, "rshift": 0xE5, "ralt": 0xE6, "ropt": 0xE6, "rcmd": 0xE7, "rwin": 0xE7,
    "mute": 0x7F, "volup": 0x80, "voldown": 0x81, "playpause": 0xE8, "next": 0xE9, "prev": 0xEA,
}


def resolve_key_hid(raw: str) -> Optional[int]:
    k = raw.strip().lower()
    if len(k) == 1:
        o = ord(k)
        if 97 <= o <= 122:
            return 0x04 + (o - 97)
        if 49 <= o <= 57:
            return 0x1E + (o - 49)
        if o == 48:
            return 0x27
    return KEY_NAME_TO_HID.get(k)


SHIFT_SYMBOLS: Dict[str, Tuple[int, bool]] = {
    "\n": (0x28, False), "\r": (0x28, False), "\t": (0x2B, False), " ": (0x2C, False),
    "-": (0x2D, False), "_": (0x2D, True), "=": (0x2E, False), "+": (0x2E, True),
    "[": (0x2F, False), "{": (0x2F, True), "]": (0x30, False), "}": (0x30, True),
    "\\": (0x31, False), "|": (0x31, True), ";": (0x33, False), ":": (0x33, True),
    "'": (0x34, False), '"': (0x34, True), "`": (0x35, False), "~": (0x35, True),
    ",": (0x36, False), "<": (0x36, True), ".": (0x37, False), ">": (0x37, True),
    "/": (0x38, False), "?": (0x38, True), "!": (0x1E, True), "@": (0x1F, True),
    "#": (0x20, True), "$": (0x21, True), "%": (0x22, True), "^": (0x23, True),
    "&": (0x24, True), "*": (0x25, True), "(": (0x26, True), ")": (0x27, True),
}


def char_to_hid(ch: str) -> Optional[Tuple[int, bool]]:
    o = ord(ch)
    if 97 <= o <= 122:
        return 0x04 + (o - 97), False
    if 65 <= o <= 90:
        return 0x04 + (o - 65), True
    if 49 <= o <= 57:
        return 0x1E + (o - 49), False
    if o == 48:
        return 0x27, False
    return SHIFT_SYMBOLS.get(ch)


# ---------------------------------------------------------------------------
# 4-Pillar Standalone Engines: Displays, Sonos UPnP (:1400), Room HA & Scenes
# ---------------------------------------------------------------------------

DISPLAY_PRESETS: Dict[str, float] = {
    "darkroom": 40.0,
    "night": 90.0,
    "night_oled": 90.0,
    "dim": 140.0,
    "evening": 140.0,
    "desk": 200.0,
    "studio": 200.0,
    "match": 240.0,
    "bright": 265.0,
    "daylight": 265.0,
    "max": 450.0,
}

SONOS_EQ_PRESETS: Dict[str, Dict[str, Any]] = {
    "flat": {"bass": 0, "treble": 0, "height": 0, "loudness": True, "night_mode": False, "speech_enhancement": False},
    "cinema": {"bass": 4, "treble": 2, "height": 3, "loudness": True, "night_mode": False, "speech_enhancement": True},
    "night": {"bass": -3, "treble": 1, "height": 0, "loudness": False, "night_mode": True, "speech_enhancement": True},
    "music": {"bass": 3, "treble": 3, "height": 1, "loudness": True, "night_mode": False, "speech_enhancement": False},
    "voice": {"bass": -2, "treble": 2, "height": 0, "loudness": False, "night_mode": False, "speech_enhancement": True},
}

ROOM_LIGHT_PRESETS: Dict[str, Dict[str, Any]] = {
    "night": {"id": "night", "label": "Night", "brightness_pct": 1, "kelvin": 2800},
    "dim": {"id": "dim", "label": "Dim", "brightness_pct": 10, "kelvin": 2800},
    "cozy": {"id": "cozy", "label": "Cozy", "brightness_pct": 45, "kelvin": 2800},
    "bright": {"id": "bright", "label": "Bright", "brightness_pct": 100, "kelvin": 2800},
    "daylight": {"id": "daylight", "label": "Daylight", "brightness_pct": 100, "kelvin": 5000},
    "ember": {"id": "ember", "label": "Ember", "brightness_pct": 15, "rgb": [255, 112, 20]},
}

WHOLE_ROOM_SCENES: Dict[str, Dict[str, Any]] = {
    "focus": {
        "id": "focus",
        "label": "Focus",
        "description": "240 nits matched displays · Speech ON, 28% vol · Daylight 85% 4500K lights",
        "display_nits": 240.0,
        "displays_off_keep_awake": False,
        "audio_volume": 28,
        "audio_mute": False,
        "audio_night_mode": False,
        "audio_speech_enhancement": True,
        "audio_eq_preset": "voice",
        "lights_on": True,
        "lights_brightness_pct": 85,
        "lights_kelvin": 4500,
        "blackout_plug_leds": False,
    },
    "cinema": {
        "id": "cinema",
        "label": "Cinema",
        "description": "140 nits OLED displays · Cinema EQ, 38% vol · Warm 12% amber lights",
        "display_nits": 140.0,
        "displays_off_keep_awake": False,
        "audio_volume": 38,
        "audio_mute": False,
        "audio_night_mode": False,
        "audio_speech_enhancement": True,
        "audio_eq_preset": "cinema",
        "lights_on": True,
        "lights_brightness_pct": 12,
        "lights_rgb": [255, 112, 20],
        "blackout_plug_leds": True,
    },
    "sleep": {
        "id": "sleep",
        "label": "Sleep",
        "description": "Displays off (keep-awake) · Sonos muted + Night Sound · Lights off & plug LEDs blacked out (locked plugs stay on)",
        "display_nits": 0.0,
        "displays_off_keep_awake": True,
        "audio_volume": None,
        "audio_mute": True,
        "audio_night_mode": True,
        "audio_speech_enhancement": False,
        "audio_eq_preset": "night",
        "lights_on": False,
        "blackout_plug_leds": True,
    },
}


def _normalize_sonos_url(raw: str) -> str:
    s = (raw or "").strip()
    if not s:
        return ""
    if s.startswith("http://") or s.startswith("https://"):
        return s.rstrip("/")
    if ":" in s:
        return f"http://{s}"
    return f"http://{s}:1400"


def _xml_extract(xml_str: str, tag: str) -> Optional[str]:
    open_t = f"<{tag}>"
    close_t = f"</{tag}>"
    idx = xml_str.find(open_t)
    if idx < 0:
        if f"<{tag}/>" in xml_str or f"<{tag} />" in xml_str:
            return ""
        return None
    start = idx + len(open_t)
    end = xml_str.find(close_t, start)
    if end < 0:
        return None
    return xml_str[start:end].strip()


def _decode_ht_audio_in(code: int) -> str:
    return {
        0: "No Signal",
        2: "Stereo PCM 2.0",
        33554434: "Stereo PCM 2.0",
        7: "Dolby 2.0",
        18: "Dolby 5.1",
        33554450: "Dolby 5.1",
        21: "Other Source",
        22: "Silence",
        33554454: "Silence",
        50331650: "LPCM 5.1",
        50331654: "LPCM 7.1",
        83886098: "Dolby Atmos",
        117440530: "Dolby Atmos",
        150994962: "Dolby Atmos",
    }.get(code, f"Code {code}")


def sonos_soap_call(base_url: str, path: str, service: str, action: str, inner_xml: str, timeout: float = 2.5) -> str:
    if not base_url:
        raise RuntimeError("sonos_ip not configured")
    envelope = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
        's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
        f'<s:Body><u:{action} xmlns:u="urn:schemas-upnp-org:service:{service}:1">{inner_xml}</u:{action}></s:Body>'
        "</s:Envelope>"
    )
    req = urllib.request.Request(
        f"{base_url}{path}",
        data=envelope.encode("utf-8"),
        headers={
            "Content-Type": 'text/xml; charset="utf-8"',
            "SOAPACTION": f'"urn:schemas-upnp-org:service:{service}:1#{action}"',
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def sonos_get_status(cfg: Dict[str, Any]) -> Dict[str, Any]:
    base_url = _normalize_sonos_url(str(cfg.get("sonos_ip", "")))
    snap: Dict[str, Any] = {
        "ok": True,
        "online": False,
        "speaker_endpoint": base_url,
        "room_name": "Beam",
        "firmware": "",
        "rincon": str(cfg.get("sonos_rincon", "")),
        "transport_state": "STOPPED",
        "audio_in_label": "Offline",
        "is_optical_source": False,
        "volume": 0,
        "muted": False,
        "bass": 0,
        "treble": 0,
        "loudness": False,
        "night_mode": False,
        "speech_enhancement": False,
        "blink_audio_port": 18422,
    }
    if not base_url:
        snap["error"] = "sonos_ip not configured"
        return snap
    try:
        with urllib.request.urlopen(f"{base_url}/status/zp", timeout=2.5) as r:
            zp = r.read().decode("utf-8", errors="replace")
        if "<ZPSupportInfo" not in zp:
            snap["error"] = "invalid ZPSupportInfo response"
            return snap
        snap["online"] = True
        zn = _xml_extract(zp, "ZoneName")
        if zn:
            snap["room_name"] = zn
        fw = _xml_extract(zp, "SoftwareVersion")
        if fw is not None:
            snap["firmware"] = fw
        uid = _xml_extract(zp, "LocalUID")
        if uid:
            snap["rincon"] = uid
        ht = _xml_extract(zp, "HTAudioInCode")
        if ht and ht.lstrip("-").isdigit():
            snap["audio_in_label"] = _decode_ht_audio_in(int(ht))
    except Exception as e:
        snap["error"] = str(e)
        return snap

    def _try_soap(path: str, svc: str, act: str, body: str, tag: str) -> Optional[str]:
        try:
            return _xml_extract(sonos_soap_call(base_url, path, svc, act, body), tag)
        except Exception:
            return None

    v = _try_soap("/MediaRenderer/RenderingControl/Control", "RenderingControl", "GetVolume", "<InstanceID>0</InstanceID><Channel>Master</Channel>", "CurrentVolume")
    if v and v.isdigit():
        snap["volume"] = int(v)
    m = _try_soap("/MediaRenderer/RenderingControl/Control", "RenderingControl", "GetMute", "<InstanceID>0</InstanceID><Channel>Master</Channel>", "CurrentMute")
    if m is not None:
        snap["muted"] = m == "1"
    ts = _try_soap("/MediaRenderer/AVTransport/Control", "AVTransport", "GetTransportInfo", "<InstanceID>0</InstanceID>", "CurrentTransportState")
    if ts:
        snap["transport_state"] = ts
    uri = _try_soap("/MediaRenderer/AVTransport/Control", "AVTransport", "GetMediaInfo", "<InstanceID>0</InstanceID>", "CurrentURI")
    if uri:
        snap["is_optical_source"] = uri.lower().startswith("x-sonos-htastream:")
    nm = _try_soap("/MediaRenderer/RenderingControl/Control", "RenderingControl", "GetEQ", "<InstanceID>0</InstanceID><EQType>NightMode</EQType>", "CurrentValue")
    if nm is not None:
        snap["night_mode"] = nm == "1"
    sp = _try_soap("/MediaRenderer/RenderingControl/Control", "RenderingControl", "GetEQ", "<InstanceID>0</InstanceID><EQType>DialogLevel</EQType>", "CurrentValue")
    if sp is not None:
        snap["speech_enhancement"] = sp == "1"
    ld = _try_soap("/MediaRenderer/RenderingControl/Control", "RenderingControl", "GetLoudness", "<InstanceID>0</InstanceID><Channel>Master</Channel>", "CurrentLoudness")
    if ld is not None:
        snap["loudness"] = ld == "1"
    bs = _try_soap("/MediaRenderer/RenderingControl/Control", "RenderingControl", "GetBass", "<InstanceID>0</InstanceID>", "CurrentBass")
    if bs and bs.lstrip("-").isdigit():
        snap["bass"] = int(bs)
    tr = _try_soap("/MediaRenderer/RenderingControl/Control", "RenderingControl", "GetTreble", "<InstanceID>0</InstanceID>", "CurrentTreble")
    if tr and tr.lstrip("-").isdigit():
        snap["treble"] = int(tr)
    return snap


def ha_resolve_creds(cfg: Dict[str, Any]) -> Tuple[str, str]:
    base = (os.environ.get("HA_URL") or str(cfg.get("ha_url", "")) or "").strip()
    token = (os.environ.get("HA_TOKEN") or str(cfg.get("ha_token", "")) or "").strip()
    if (not base or not token) and os.environ.get("WARP_IGNORE_HOST_PREFS") != "1":
        creds_p = Path.home() / ".config" / "homelab" / "ha_creds.json"
        if creds_p.exists():
            try:
                obj = json.loads(creds_p.read_text(encoding="utf-8"))
                if not base:
                    base = str(obj.get("url") or obj.get("base_url") or "").strip()
                if not token:
                    token = str(obj.get("long_lived_token") or obj.get("token") or obj.get("access_token") or "").strip()
            except Exception:
                pass
    return base.rstrip("/"), token


def ha_load_locked_plugs(cfg: Dict[str, Any]) -> set:
    locked = {str(p).strip().lower() for p in (cfg.get("locked_plugs") or []) if str(p).strip()}
    if os.environ.get("WARP_IGNORE_HOST_PREFS") != "1":
        prefs_p = Path.home() / ".config" / "homelab" / "lights_prefs.json"
        if prefs_p.exists():
            try:
                obj = json.loads(prefs_p.read_text(encoding="utf-8"))
                for p in obj.get("locked_plugs") or []:
                    if str(p).strip():
                        locked.add(str(p).strip().lower())
            except Exception:
                pass
    return locked


def ha_request(cfg: Dict[str, Any], method: str, path: str, payload: Optional[Dict[str, Any]] = None) -> Any:
    base, token = ha_resolve_creds(cfg)
    if not base or not token:
        raise RuntimeError("Home Assistant credentials not configured (set HA_URL/HA_TOKEN, ha_url/ha_token, or ~/.config/homelab/ha_creds.json)")
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{base}{path}", data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=5.0) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        return json.loads(raw) if raw.strip() else []


def ha_get_room_state(cfg: Dict[str, Any]) -> Dict[str, Any]:
    t0 = time.monotonic()
    locked = ha_load_locked_plugs(cfg)
    try:
        items = ha_request(cfg, "GET", "/api/states")
    except Exception as e:
        return {"ok": False, "online": False, "elapsed_ms": int((time.monotonic() - t0) * 1000), "lights": [], "plugs": [], "error": str(e)}
    by_id = {str(it.get("entity_id", "")).lower(): it for it in items if isinstance(it, dict) and it.get("entity_id")}
    lights: List[Dict[str, Any]] = []
    plugs: List[Dict[str, Any]] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        eid = str(it.get("entity_id", ""))
        low = eid.lower()
        attrs = it.get("attributes") or {}
        if not isinstance(attrs, dict):
            continue
        st = str(it.get("state", "")).lower()
        avail = st not in ("unavailable", "unknown", "")
        is_on = st == "on"
        if low.startswith("light."):
            if isinstance(attrs.get("entity_id"), list):
                continue
            raw_bri = int(attrs.get("brightness") if attrs.get("brightness") is not None else (255 if is_on else 0))
            pct = 0 if raw_bri <= 0 else (1 if raw_bri == 1 else max(1, min(100, round(raw_bri * 100.0 / 255.0))))
            lights.append({
                "entity_id": eid,
                "friendly_name": str(attrs.get("friendly_name") or eid[6:]),
                "is_on": is_on,
                "is_available": avail,
                "brightness_pct": pct,
                "color_temp_kelvin": int(attrs.get("color_temp_kelvin") or 2800),
                "color_mode": str(attrs.get("color_mode") or "color_temp"),
                "rgb_color": attrs.get("rgb_color"),
            })
        elif low.startswith("switch."):
            slug = low[7:]
            power_it = by_id.get(f"sensor.{slug}_power")
            if not power_it:
                continue
            try:
                watts = float(power_it.get("state", 0.0))
                if watts < 0.05:
                    watts = 0.0
            except Exception:
                watts = 0.0
            kwh = 0.0
            k_it = by_id.get(f"sensor.{slug}_total_daily_energy")
            if k_it:
                try:
                    kwh = float(k_it.get("state", 0.0))
                except Exception:
                    kwh = 0.0
            blue_id = f"number.{slug}_blue_led_brightness"
            plugs.append({
                "entity_id": eid,
                "slug": slug,
                "friendly_name": str(attrs.get("friendly_name") or slug),
                "is_on": is_on,
                "is_available": avail,
                "safety_locked": low in locked,
                "power_watts": watts,
                "daily_energy_kwh": kwh,
                "blue_led_entity_id": blue_id if blue_id in by_id else "",
            })
    lights.sort(key=lambda x: x["friendly_name"].lower())
    plugs.sort(key=lambda x: x["friendly_name"].lower())
    return {"ok": True, "online": True, "elapsed_ms": int((time.monotonic() - t0) * 1000), "lights": lights, "plugs": plugs}


# ---------------------------------------------------------------------------
# MCP Schema Definitions (20 Tools across 4 Pillars, 4 Resources, 3 Prompts)
# ---------------------------------------------------------------------------

def _tool(
    name: str,
    title: str,
    desc: str,
    props: Dict[str, Any],
    required: Optional[List[str]] = None,
    read_only: bool = False,
    destructive: bool = False,
    idempotent: bool = True,
) -> Dict[str, Any]:
    schema: Dict[str, Any] = {"type": "object", "properties": props}
    if required:
        schema["required"] = required
    return {
        "name": name,
        "title": title,
        "description": desc,
        "inputSchema": schema,
        "annotations": {
            "title": title,
            "readOnlyHint": read_only,
            "destructiveHint": destructive,
            "idempotentHint": idempotent,
            "openWorldHint": False,
        },
    }


TOOLS_SPEC: List[Dict[str, Any]] = [
    _tool(
        "warp_status",
        "Get WarpKM Live Status",
        "Inspect active target node, local role, transport route (USB4/LAN/Tailscale), live RTT ms, packet stats, paused/locked state, and safety flags.",
        {"refresh": {"type": "boolean"}},
        read_only=True,
    ),
    _tool(
        "warp_list_peers",
        "List Configured KVM Peers",
        "List all configured peers, routes (USB4/LAN/Tailscale), edge assignments, portal geometry, reachability, and RTT.",
        {"include_offline": {"type": "boolean"}},
        read_only=True,
    ),
    _tool(
        "warp_switch_target",
        "Switch Active Keyboard & Mouse Target",
        "Switch active keyboard/mouse target to 'local' or any configured peer by name or ID.",
        {
            "target": {"type": "string", "description": "Target node: 'local', 'primary', 'pixel', or peer name/ID."},
            "force": {"type": "boolean"},
        },
        required=["target"],
    ),
    _tool(
        "warp_control",
        "Control KVM State & Edge Lock",
        "Pause, resume, toggle_pause, lock_to_current, unlock_screen_edge, reconnect, or start_android_peer.",
        {
            "action": {"type": "string", "enum": ["pause", "resume", "toggle_pause", "lock_to_current", "unlock_screen_edge", "reconnect", "start_android_peer"]},
            "role": {"type": "string", "enum": ["dual", "host", "client"]},
            "transport": {"type": "string", "enum": ["auto", "usb4", "lan", "tailscale"]},
        },
        required=["action"],
        idempotent=False,
    ),
    _tool(
        "warp_clipboard",
        "Read or Sync Mesh Clipboard",
        "Read local clipboard ('get'), push UTF-8 text to one peer ('push_to_peer'), or sync across all mesh peers ('sync_all').",
        {
            "action": {"type": "string", "enum": ["get", "push_to_peer", "sync_all"]},
            "peer": {"type": "string"},
            "text": {"type": "string"},
            "set_local": {"type": "boolean"},
        },
        required=["action"],
        idempotent=False,
    ),
    _tool(
        "warp_peers_config",
        "Configure Peers, Routes & Edge Portals",
        "Upsert/remove peers, update USB4/LAN/Tailscale routes, or configure screen edges and portal geometry in config.json.",
        {
            "action": {"type": "string", "enum": ["upsert_peer", "remove_peer", "set_routes", "set_edge_layout"]},
            "peer": {"type": "string"},
            "name": {"type": "string"},
            "os": {"type": "string"},
            "enabled": {"type": "boolean"},
            "usb4_ip": {"type": "string"},
            "lan_ip": {"type": "string"},
            "tailscale_ip": {"type": "string"},
            "port": {"type": "integer"},
            "edge": {"type": "string", "enum": ["off", "left", "right", "top", "bottom"]},
            "position": {"type": "number"},
            "span": {"type": "number"},
            "physical_inches": {"type": "number"},
        },
        required=["action"],
    ),
    _tool(
        "warp_preferences",
        "Read or Update KVM Preferences & Guardrails",
        "Get (secrets redacted) or set role, transport, polling rate, pointer scaling, scroll direction, edge dwell ms, hotkeys, and safety flags.",
        {
            "action": {"type": "string", "enum": ["get", "set"]},
            "local_name": {"type": "string"},
            "role": {"type": "string", "enum": ["dual", "host", "client"]},
            "transport": {"type": "string", "enum": ["auto", "usb4", "lan", "tailscale"]},
            "polling_rate_hz": {"type": "integer"},
            "sensitivity": {"type": "number"},
            "barrier_ms": {"type": "integer"},
            "swap_cmd_ctrl": {"type": "boolean"},
            "clipboard_sync": {"type": "boolean"},
            "scroll_natural": {"type": "boolean"},
            "hotkey_toggle": {"type": "string"},
            "hotkey_panic": {"type": "string"},
            "binding_preset": {"type": "string"},
            "agent_mcp_enabled": {"type": "boolean"},
            "agent_allow_input_injection": {"type": "boolean"},
        },
        required=["action"],
    ),
    _tool(
        "warp_probe_routes",
        "Probe Live Multi-Transport UDP Latency",
        "Send real WKM1 MsgPing UDP probes across USB4, LAN, and Tailscale routes for each peer and report optimal lowest-RTT route.",
        {
            "peer": {"type": "string"},
            "samples": {"type": "integer"},
            "timeout_ms": {"type": "integer"},
        },
        read_only=True,
    ),
    _tool(
        "warp_send_input",
        "Inject Synthetic Input via WKM1 (Opt-In)",
        "Strictly gated by agent_allow_input_injection=true (default false) AND confirm=true. Emits key_chord, type_text, mouse_move, mouse_click, mouse_wheel, or release_all over WKM1.",
        {
            "target": {"type": "string"},
            "action": {"type": "string", "enum": ["key_chord", "type_text", "mouse_move", "mouse_click", "mouse_wheel", "release_all"]},
            "keys": {"type": "array", "items": {"type": "string"}},
            "text": {"type": "string"},
            "dx": {"type": "integer"},
            "dy": {"type": "integer"},
            "button": {"type": "string", "enum": ["left", "right", "middle", "x1", "x2"]},
            "confirm": {"type": "boolean"},
        },
        required=["target", "action", "confirm"],
        destructive=True,
        idempotent=False,
    ),
    _tool(
        "warp_diagnostics",
        "Run KVM Health & Permissions Diagnostics",
        "Check UDP :48890 socket bind availability, USB4 interface, platform permissions/UHID readiness, portal overlaps, and config validity.",
        {"include_network_interfaces": {"type": "boolean"}},
        read_only=True,
    ),
    _tool(
        "warp_display_status",
        "Get Unified Display Status",
        "Inspect calibrated target nits, display bounds, keep-awake guard, and local/peer display configuration.",
        {},
        read_only=True,
    ),
    _tool(
        "warp_display_set_nits",
        "Set Calibrated Display Luminance",
        "Set display luminance in nits (clamped by agent_min_nits..agent_max_nits) or apply a named preset (darkroom/night/dim/desk/match/bright/max).",
        {"nits": {"type": "number"}, "preset": {"type": "string"}},
    ),
    _tool(
        "warp_displays_off",
        "Turn Displays Off (Keep-Awake) or Wake",
        "Put displays to sleep while keeping the workstation awake, or wake displays back on.",
        {"action": {"type": "string", "enum": ["off", "wake"]}, "keep_awake": {"type": "boolean"}, "dry_run": {"type": "boolean"}},
    ),
    _tool(
        "warp_audio_status",
        "Get Sonos Beam & Audio Status",
        "Query live Sonos Beam UPnP :1400 volume, mute, Night Sound, Speech Enhancement, optical SPDIF, and BLNK :18422 info.",
        {},
        read_only=True,
    ),
    _tool(
        "warp_audio_volume",
        "Set Sonos Beam Volume or Mute",
        "Set Sonos Beam Master volume (capped by agent_max_volume) and/or mute state via local UPnP/SOAP :1400.",
        {"volume": {"type": "integer"}, "muted": {"type": "boolean"}},
    ),
    _tool(
        "warp_audio_mode",
        "Configure Sonos Beam EQ, Modes & Optical SPDIF",
        "Control Night Sound, Speech Enhancement, Loudness, Bass/Treble/Height, EQ presets (flat/cinema/night/music/voice), Optical SPDIF, or playback URI.",
        {
            "night_mode": {"type": "boolean"},
            "speech_enhancement": {"type": "boolean"},
            "loudness": {"type": "boolean"},
            "bass": {"type": "integer"},
            "treble": {"type": "integer"},
            "height": {"type": "integer"},
            "eq_preset": {"type": "string"},
            "optical_spdif": {"type": "boolean"},
            "play_uri": {"type": "string"},
        },
    ),
    _tool(
        "warp_room_lights",
        "Inspect or Control Room Smart Lights",
        "Query room bulbs or turn lights on/off, adjust brightness/Kelvin/RGB, or apply presets (night/dim/cozy/bright/daylight/ember) via Home Assistant.",
        {
            "action": {"type": "string", "enum": ["status", "on", "off", "preset"]},
            "entity_id": {"type": "string"},
            "entity_ids": {"type": "array", "items": {"type": "string"}},
            "preset": {"type": "string"},
            "brightness_pct": {"type": "integer"},
            "kelvin": {"type": "integer"},
            "rgb": {"type": "array", "items": {"type": "integer"}},
        },
    ),
    _tool(
        "warp_room_plugs",
        "Inspect or Toggle Room Smart Plugs (Safety-Locked)",
        "Query smart plugs + wattage telemetry, toggle plugs (refusing power-off on safety-locked plugs), or dim blue status LEDs.",
        {
            "action": {"type": "string", "enum": ["status", "on", "off", "blue_led"]},
            "entity_id": {"type": "string"},
            "value": {"type": "integer"},
        },
        destructive=True,
    ),
    _tool(
        "warp_room_scene",
        "List or Apply Whole-Room Scenes",
        "List available whole-room scenes (focus, cinema, sleep) or apply one across Displays, Sound, and Room Lights/Plugs.",
        {
            "action": {"type": "string", "enum": ["list", "apply"]},
            "scene": {"type": "string", "enum": ["focus", "cinema", "sleep"]},
            "dry_run": {"type": "boolean"},
        },
    ),
    _tool(
        "warp_scene_apply",
        "Apply Atomic Whole-Room Scene (Focus / Cinema / Sleep)",
        "Coordinate Displays, Sonos Beam Sound, and Room Lights & Plug LEDs in one atomic operation while preserving safety-locked plugs.",
        {
            "scene": {"type": "string", "enum": ["focus", "cinema", "sleep"]},
            "dry_run": {"type": "boolean"},
        },
        required=["scene"],
    ),
]

RESOURCES_SPEC: List[Dict[str, Any]] = [
    {"uri": "warpkm://status", "name": "Live WarpKM Status", "mimeType": "application/json"},
    {"uri": "warpkm://peers", "name": "Configured Peers & Routes", "mimeType": "application/json"},
    {"uri": "warpkm://topology", "name": "Desk Display & Edge Portal Topology", "mimeType": "application/json"},
    {"uri": "warpkm://config", "name": "Sanitized Configuration (Secrets Redacted)", "mimeType": "application/json"},
]

PROMPTS_SPEC: List[Dict[str, Any]] = [
    {"name": "optimize-kvm-routing", "description": "Probe USB4, LAN, and Tailscale routes and tune transport & polling rate for minimum RTT/jitter."},
    {"name": "configure-three-node-desk", "description": "Configure non-overlapping physical edge portals for a 3-node macOS + Windows + Android desk."},
    {"name": "diagnose-kvm-latency", "description": "Run diagnostics and multi-route probes to isolate jitter, packet loss, USB4 IP, or permission issues."},
]


def build_prompt_result(name: str) -> Optional[Dict[str, Any]]:
    prompts = {
        "optimize-kvm-routing": (
            "1. Call warp_status and warp_probe_routes(peer='all', samples=5) to measure USB4, LAN, and Tailscale RTT and packet loss.\n"
            "2. Compare p50/max RTT across routes. If USB4 direct is reachable (<1 ms), select transport='auto' or 'usb4' and polling_rate_hz=1000 (or 0 for raw).\n"
            "3. Apply tuned settings with warp_preferences(action='set', ...) and confirm via warp_status."
        ),
        "configure-three-node-desk": (
            "1. Read warpkm://topology and call warp_list_peers to inspect configured peers and portals.\n"
            "2. Ensure primary desktop peer and Android UHID peer do not overlap on the same outer screen edge.\n"
            "3. Use warp_peers_config(action='set_edge_layout', ...) to align edges and physical spans."
        ),
        "diagnose-kvm-latency": (
            "1. Call warp_diagnostics(include_network_interfaces=true) and warp_probe_routes(peer='all', samples=5).\n"
            "2. Verify UDP :48890 reachability, USB4 P2P addressing, OS permissions (Accessibility/UIPI/UHID), and packet loss.\n"
            "3. Summarize findings with actionable fixes."
        ),
    }
    if name not in prompts:
        return None
    return {
        "description": f"WarpKM workflow: {name}",
        "messages": [{"role": "user", "content": {"type": "text", "text": prompts[name]}}],
    }


# ---------------------------------------------------------------------------
# Stateful Standalone Engine (Full Real Implementation When App Is Closed or --http)
# ---------------------------------------------------------------------------

class WarpKMStandaloneEngine:
    def __init__(self, port: Optional[int] = None) -> None:
        self.session_id = "warppy-" + uuid.uuid4().hex[:12]
        self.port = port or resolve_mcp_port()
        self.active_target = "local"
        self.keep_awake_guard = False
        self.tx_packets = 0
        self.rx_packets = 0
        self._sse_lock = threading.Lock()
        self._sse_queues: List[queue.Queue] = []

    def subscribe_sse(self) -> Optional[queue.Queue]:
        with self._sse_lock:
            if len(self._sse_queues) >= 16:
                return None
            q: queue.Queue = queue.Queue(maxsize=32)
            self._sse_queues.append(q)
            return q

    def unsubscribe_sse(self, q: queue.Queue) -> None:
        with self._sse_lock:
            if q in self._sse_queues:
                self._sse_queues.remove(q)

    def broadcast_status(self) -> None:
        with self._sse_lock:
            if not self._sse_queues:
                return
            queues = list(self._sse_queues)
        payload = json.dumps(self.build_status(), separators=(",", ":"))
        frame = f"event: status\ndata: {payload}\n\n"
        for q in queues:
            try:
                q.put_nowait(frame)
            except queue.Full:
                pass

    def _portal_overlaps(self, cfg: Dict[str, Any]) -> bool:
        if not cfg.get("PixelEnabled", True):
            return False
        pe = str(cfg.get("PixelEdge", "Off")).strip().lower()
        ce = str(cfg.get("CrossingEdge", "Right")).strip().lower()
        if pe in ("off", "none", "disabled", "") or pe != ce:
            return False
        def bounds(p: Dict[str, Any]) -> Tuple[float, float]:
            pos = max(0.0, min(1.0, float(p.get("Position", 0.5))))
            span = max(0.06, min(1.0, float(p.get("Span", 0.5))))
            s = pos * (1.0 - span)
            return s, s + span
        s1, e1 = bounds(cfg.get("MacPortal", {}))
        s2, e2 = bounds(cfg.get("PixelPortal", {}))
        return max(s1, s2) < min(e1, e2) - 0.005

    def _resolve_peer_route(self, cfg: Dict[str, Any], key: str) -> Tuple[str, int, str]:
        k = (key or "").strip().lower()
        pname = str(cfg.get("PrimaryPeerName", "studio-mac"))
        pxname = str(cfg.get("PixelPeerName", "phone-peer"))
        if k in ("primary", "mac", "macbook", "legion", pname.lower()):
            ip = next((str(cfg.get(f, "")).strip() for f in ("Usb4PeerIp", "LanPeerIp", "TailscalePeerIp") if str(cfg.get(f, "")).strip()), "")
            return ip, WKM_DEFAULT_PORT, pname
        if k in ("pixel", "android", "secondary", pxname.lower()):
            ip = next((str(cfg.get(f, "")).strip() for f in ("PixelLanIp", "PixelTailscaleIp") if str(cfg.get(f, "")).strip()), "")
            return ip, WKM_DEFAULT_PORT, pxname
        for ep in cfg.get("ExtraPeers", []):
            eid = str(ep.get("Id", "")).lower()
            ename = str(ep.get("Name", "")).lower()
            if k in (eid, ename):
                ip = next((str(ep.get(f, "")).strip() for f in ("Usb4Ip", "LanIp", "TailscaleIp") if str(ep.get(f, "")).strip()), "")
                return ip, int(ep.get("Port") or WKM_DEFAULT_PORT), str(ep.get("Name") or ep.get("Id"))
        return "", WKM_DEFAULT_PORT, key

    def build_status(self) -> Dict[str, Any]:
        cfg = load_config()
        return {
            "ok": True,
            "app": "warpkm-mcp-python",
            "mode": "standalone_udp",
            "platform": platform.system().lower(),
            "version": SERVER_VERSION,
            "local_name": cfg.get("LocalName", ""),
            "local_role": str(cfg.get("Role", "Dual")).lower(),
            "active_target": self.active_target,
            "controlling_remote": self.active_target != "local",
            "controlled_by_remote": False,
            "enabled": bool(cfg.get("Enabled", True)),
            "paused": not bool(cfg.get("Enabled", True)),
            "locked_to_current": bool(cfg.get("LockToCurrent", False)),
            "transport_preference": str(cfg.get("Transport", "Auto")).lower(),
            "active_transport": "auto" if (cfg.get("LanPeerIp") or cfg.get("Usb4PeerIp") or cfg.get("TailscalePeerIp")) else "none",
            "rtt_ms": None,
            "packet_stats": {
                "packets_per_sec": 0,
                "tx_packets": self.tx_packets,
                "rx_packets": self.rx_packets,
                "udp_port": WKM_DEFAULT_PORT,
            },
            "safety": {
                "agent_mcp_enabled": bool(cfg.get("agent_mcp_enabled", True)),
                "agent_mcp_port": self.port,
                "agent_allow_input_injection": bool(cfg.get("agent_allow_input_injection", False)),
                "remote_token_configured": bool(resolve_remote_token(cfg)),
            },
            "ts_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }

    def build_peers(self, include_offline: bool = True) -> Dict[str, Any]:
        cfg = load_config()
        peers: List[Dict[str, Any]] = []
        if include_offline:
            peers.append({
                "id": "primary",
                "name": cfg.get("PrimaryPeerName", "studio-mac"),
                "enabled": True,
                "edge": str(cfg.get("CrossingEdge", "Right")).lower(),
                "portal": cfg.get("MacPortal", {}),
                "routes": {
                    "usb4": cfg.get("Usb4PeerIp", ""),
                    "lan": cfg.get("LanPeerIp", ""),
                    "tailscale": cfg.get("TailscalePeerIp", ""),
                    "port": WKM_DEFAULT_PORT,
                },
            })
            peers.append({
                "id": "pixel",
                "name": cfg.get("PixelPeerName", "phone-peer"),
                "enabled": bool(cfg.get("PixelEnabled", True)),
                "edge": str(cfg.get("PixelEdge", "Bottom")).lower(),
                "portal": cfg.get("PixelPortal", {}),
                "routes": {
                    "usb4": "",
                    "lan": cfg.get("PixelLanIp", ""),
                    "tailscale": cfg.get("PixelTailscaleIp", ""),
                    "port": WKM_DEFAULT_PORT,
                },
            })
            for ep in cfg.get("ExtraPeers", []):
                peers.append({
                    "id": ep.get("Id", ""),
                    "name": ep.get("Name", ""),
                    "os": ep.get("Os", "linux"),
                    "enabled": bool(ep.get("Enabled", True)),
                    "edge": str(ep.get("Edge", "off")).lower(),
                    "portal": ep.get("Portal", {}),
                    "routes": {
                        "usb4": ep.get("Usb4Ip", ""),
                        "lan": ep.get("LanIp", ""),
                        "tailscale": ep.get("TailscaleIp", ""),
                        "port": int(ep.get("Port") or WKM_DEFAULT_PORT),
                    },
                })
        return {"ok": True, "count": len(peers), "peers": peers}

    def build_topology(self) -> Dict[str, Any]:
        cfg = load_config()
        return {
            "ok": True,
            "local_name": cfg.get("LocalName", ""),
            "role": str(cfg.get("Role", "Dual")).lower(),
            "portal_conflict": self._portal_overlaps(cfg),
            "portals": {
                "primary": {
                    "peer": cfg.get("PrimaryPeerName", "studio-mac"),
                    "edge": str(cfg.get("CrossingEdge", "Right")).lower(),
                    "portal": cfg.get("MacPortal", {}),
                },
                "pixel": {
                    "peer": cfg.get("PixelPeerName", "phone-peer"),
                    "enabled": bool(cfg.get("PixelEnabled", True)),
                    "edge": str(cfg.get("PixelEdge", "Bottom")).lower(),
                    "portal": cfg.get("PixelPortal", {}),
                },
            },
        }

    def build_preferences(self, cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        c = cfg if cfg is not None else load_config()
        return {
            "ok": True,
            "local_name": c.get("LocalName", ""),
            "role": str(c.get("Role", "Dual")).lower(),
            "transport": str(c.get("Transport", "Auto")).lower(),
            "polling_rate_hz": int(c.get("PollingRateHz", 500)),
            "sensitivity": float(c.get("Sensitivity", 1.0)),
            "barrier_ms": int(c.get("BarrierMs", 40)),
            "swap_cmd_ctrl": bool(c.get("SwapCmdCtrl", True)),
            "clipboard_sync": bool(c.get("ClipboardSync", True)),
            "lock_to_current": bool(c.get("LockToCurrent", False)),
            "scroll_natural": bool(c.get("ScrollNatural", False)),
            "hotkey_toggle": str(c.get("HotkeyToggle", "Ctrl+Alt+W")),
            "hotkey_panic": str(c.get("HotkeyPanic", "Ctrl+Alt+Win+Esc")),
            "agent_mcp_enabled": bool(c.get("agent_mcp_enabled", True)),
            "agent_mcp_port": resolve_mcp_port(c),
            "agent_allow_input_injection": bool(c.get("agent_allow_input_injection", False)),
            "agent_remote_token": "***REDACTED***" if c.get("agent_remote_token") else "",
        }

    def build_sanitized_config(self) -> Dict[str, Any]:
        return redact_secrets(copy.deepcopy(load_config()))

    def build_diagnostics(self, include_interfaces: bool = True) -> Dict[str, Any]:
        cfg = load_config()
        cfg_path = resolve_config_path()
        udp_in_use = False
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.bind(("0.0.0.0", WKM_DEFAULT_PORT))
        except OSError:
            udp_in_use = True
        finally:
            s.close()

        issues: List[str] = []
        if self._portal_overlaps(cfg):
            issues.append("Primary peer and Android peer portals overlap on the same edge.")
        if not any(str(cfg.get(k, "")).strip() for k in ("Usb4PeerIp", "LanPeerIp", "TailscalePeerIp")):
            issues.append("No routes configured for primary peer.")

        ifaces: List[str] = []
        if include_interfaces:
            try:
                host_ips = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
                ifaces = sorted({x[4][0] for x in host_ips if x[4][0] != "127.0.0.1"})
            except Exception:
                pass

        return {
            "ok": len(issues) == 0,
            "platform": platform.system().lower(),
            "python": platform.python_version(),
            "version": SERVER_VERSION,
            "udp_48890": {
                "port": WKM_DEFAULT_PORT,
                "bound_by_daemon": udp_in_use,
                "available_for_bind": not udp_in_use,
            },
            "uhid_available": Path("/dev/uhid").exists(),
            "adb_found": bool(shutil.which("adb")),
            "config": {
                "path": str(cfg_path),
                "exists": cfg_path.exists(),
                "portal_conflict": self._portal_overlaps(cfg),
            },
            "issues": issues,
            "local_ipv4_addresses": ifaces,
        }

    def build_agent_manifest(self) -> Dict[str, Any]:
        cfg = load_config()
        return {
            "schema_version": "1.0",
            "name": SERVER_NAME,
            "title": "WARP — Unified Inputs, Displays, Sound & Room Control",
            "version": SERVER_VERSION,
            "pillars": ["inputs", "displays", "sound", "room"],
            "mcp": {
                "transport": "streamable-http",
                "url": f"http://127.0.0.1:{self.port}/mcp",
                "protocol_versions": sorted(SUPPORTED_PROTOCOLS),
            },
            "rest": {
                "base_url": f"http://127.0.0.1:{self.port}/api/v1",
                "openapi": f"http://127.0.0.1:{self.port}/openapi.json",
                "events_sse": f"http://127.0.0.1:{self.port}/api/v1/events",
            },
            "security": {
                "loopback_only_default": True,
                "browser_origin_blocked": True,
                "agent_mcp_enabled": bool(cfg.get("agent_mcp_enabled", True)),
                "agent_allow_input_injection": bool(cfg.get("agent_allow_input_injection", False)),
                "remote_token_configured": bool(resolve_remote_token(cfg)),
            },
        }

    def build_openapi_schema(self) -> Dict[str, Any]:
        return {
            "openapi": "3.1.0",
            "info": {"title": "WARP Unified Local Agent & MCP API", "version": SERVER_VERSION},
            "servers": [{"url": f"http://127.0.0.1:{self.port}"}],
            "paths": {
                "/mcp": {"post": {"summary": "Streamable HTTP MCP JSON-RPC 2.0"}, "get": {"summary": "MCP info"}},
                "/.well-known/agent.json": {"get": {"summary": "Agent discovery manifest"}},
                "/openapi.json": {"get": {"summary": "OpenAPI 3.1.0 schema"}},
                "/api/v1/status": {"get": {"summary": "Live KVM status"}},
                "/api/v1/peers": {"get": {"summary": "List peers & routes"}, "post": {"summary": "Configure peers/routes/edges"}},
                "/api/v1/topology": {"get": {"summary": "Display & edge portal topology"}},
                "/api/v1/config": {"get": {"summary": "Sanitized config (secrets redacted)"}},
                "/api/v1/diagnostics": {"get": {"summary": "KVM diagnostics"}},
                "/api/v1/events": {"get": {"summary": "Real-time SSE state stream"}},
                "/api/v1/switch": {"post": {"summary": "Switch active keyboard/mouse target"}},
                "/api/v1/control": {"post": {"summary": "Pause/resume/lock_to_current/unlock_screen_edge/reconnect"}},
                "/api/v1/clipboard": {"post": {"summary": "Get/push_to_peer/sync_all mesh clipboard"}},
                "/api/v1/preferences": {"post": {"summary": "Get/set preferences & guardrails"}},
                "/api/v1/probe": {"post": {"summary": "Probe multi-transport UDP WKM1 RTT"}},
                "/api/v1/input": {"post": {"summary": "Opt-in synthetic WKM1 input injection"}},
                "/api/v1/display/status": {"get": {"summary": "Display luminance & keep-awake status"}},
                "/api/v1/display/nits": {"post": {"summary": "Set calibrated display luminance (nits/preset)"}},
                "/api/v1/display/off": {"post": {"summary": "Displays off (keep-awake) or wake"}},
                "/api/v1/audio/status": {"get": {"summary": "Sonos Beam UPnP :1400 & BLNK status"}},
                "/api/v1/audio/volume": {"post": {"summary": "Set Sonos Beam volume/mute (capped)"}},
                "/api/v1/audio/mode": {"post": {"summary": "Set Night Sound, Speech, EQ, Optical SPDIF"}},
                "/api/v1/room/lights": {"get": {"summary": "Room lights & plugs status"}, "post": {"summary": "Control room lights via Home Assistant"}},
                "/api/v1/room/plugs": {"get": {"summary": "Smart plugs & wattage telemetry"}, "post": {"summary": "Toggle smart plugs (safety-lock enforced)"}},
                "/api/v1/scene": {"get": {"summary": "List whole-room scenes"}, "post": {"summary": "Apply atomic whole-room scene (Focus/Cinema/Sleep)"}},
                "/api/v1/tool/{name}": {"post": {"summary": "Invoke any MCP tool via REST"}},
            },
        }

    def execute_tool(self, name: str, args: Dict[str, Any]) -> Tuple[bool, Dict[str, Any]]:
        cfg = load_config()

        if name == "warp_status":
            return True, self.build_status()

        if name == "warp_list_peers":
            return True, self.build_peers(bool(args.get("include_offline", True)))

        if name == "warp_switch_target":
            target = str(args.get("target", "")).strip().lower()
            force = bool(args.get("force", False))
            if not target:
                return False, {"ok": False, "error": "missing_target"}
            if target in ("local", "self", "release", str(cfg.get("LocalName", "")).lower()):
                self.active_target = "local"
                self.broadcast_status()
                return True, {"ok": True, "active_target": "local", "controlling_remote": False}
            if cfg.get("LockToCurrent", False) and not force:
                return False, {"ok": False, "error": "locked_to_current", "hint": "Unlock screen edge or pass force=true."}
            ip, port, peer_name = self._resolve_peer_route(cfg, target)
            if not ip:
                return False, {"ok": False, "error": "unknown_or_unrouted_peer", "target": target}
            sid = random.randint(1, 0xFFFFFFFF)
            pkt = wkm_encode_header(MSG_ENTER, 1, time.monotonic_ns(), sid) + struct.pack("<BBH", EDGE_MAP["right"], 0, 32768)
            if wkm_send_udp(ip, port, pkt):
                self.tx_packets += 1
            self.active_target = peer_name
            self.broadcast_status()
            return True, {"ok": True, "active_target": peer_name, "ip": ip, "port": port}

        if name == "warp_control":
            action = str(args.get("action", "")).strip().lower()
            if not action:
                return False, {"ok": False, "error": "missing_action"}
            applied: Dict[str, Any] = {"action": action}
            if action == "pause":
                cfg["Enabled"] = False
                self.active_target = "local"
                applied["enabled"] = False
            elif action == "resume":
                cfg["Enabled"] = True
                applied["enabled"] = True
            elif action == "toggle_pause":
                cfg["Enabled"] = not bool(cfg.get("Enabled", True))
                applied["enabled"] = cfg["Enabled"]
            elif action == "lock_to_current":
                cfg["LockToCurrent"] = True
                applied["locked_to_current"] = True
            elif action == "unlock_screen_edge":
                cfg["LockToCurrent"] = False
                applied["locked_to_current"] = False
            elif action == "reconnect":
                applied["reprobed"] = True
            elif action == "start_android_peer":
                applied["note"] = "Run WarpKM.app or WarpKMWin.exe to auto-bootstrap warpkm-android via ADB."
            else:
                return False, {"ok": False, "error": "unknown_action", "action": action}
            if args.get("role"):
                r = str(args["role"]).strip().lower()
                if r in ("dual", "host", "client"):
                    cfg["Role"] = r.capitalize()
                    applied["role"] = r
            if args.get("transport"):
                t = str(args["transport"]).strip().lower()
                if t in ("auto", "usb4", "lan", "tailscale", "ts"):
                    cfg["Transport"] = "Tailscale" if t == "ts" else t.capitalize()
                    applied["transport"] = t
            save_config(cfg)
            self.broadcast_status()
            return True, {"ok": True, "applied": applied, "status": self.build_status()}

        if name == "warp_clipboard":
            action = str(args.get("action", "get")).strip().lower()
            if action == "get":
                txt = read_local_clipboard()
                return True, {
                    "ok": True,
                    "action": "get",
                    "clipboard_sync": bool(cfg.get("ClipboardSync", True)),
                    "text": txt,
                    "length_chars": len(txt),
                    "length_bytes_utf8": len(txt.encode("utf-8")),
                }
            text = str(args["text"]) if "text" in args and args["text"] is not None else read_local_clipboard()
            if not text:
                return False, {"ok": False, "error": "empty_clipboard_text"}
            set_local = bool(args.get("set_local", False))
            if set_local:
                write_local_clipboard(text)
            clip_bytes = utf8_safe_prefix(text, 1350)
            sid = random.randint(1, 0xFFFFFFFF)
            pkt = wkm_encode_header(MSG_CLIPBOARD_TEXT, 1, time.monotonic_ns(), sid) + clip_bytes
            if action == "push_to_peer":
                peer_arg = str(args.get("peer", "primary")).strip()
                ip, port, peer_name = self._resolve_peer_route(cfg, peer_arg)
                if not ip:
                    return False, {"ok": False, "error": "unknown_or_unrouted_peer", "peer": peer_arg}
                if wkm_send_udp(ip, port, pkt):
                    self.tx_packets += 1
                return True, {"ok": True, "action": action, "peer": peer_name, "ip": ip, "bytes_utf8": len(clip_bytes), "set_local": set_local}
            if action == "sync_all":
                pushed: List[str] = []
                for key in ("primary", "pixel"):
                    if key == "pixel" and not cfg.get("PixelEnabled", True):
                        continue
                    ip, port, pn = self._resolve_peer_route(cfg, key)
                    if ip and wkm_send_udp(ip, port, pkt):
                        self.tx_packets += 1
                        pushed.append(pn)
                for ep in cfg.get("ExtraPeers", []):
                    if not ep.get("Enabled", True):
                        continue
                    ip, port, pn = self._resolve_peer_route(cfg, str(ep.get("Id") or ep.get("Name")))
                    if ip and wkm_send_udp(ip, port, pkt):
                        self.tx_packets += 1
                        pushed.append(pn)
                return True, {"ok": True, "action": "sync_all", "peers_pushed": pushed, "bytes_utf8": len(clip_bytes), "set_local": set_local}
            return False, {"ok": False, "error": "unknown_action", "action": action}

        if name == "warp_peers_config":
            return self._execute_peers_config(cfg, args)

        if name == "warp_preferences":
            action = str(args.get("action", "get")).strip().lower()
            if action == "get":
                return True, self.build_preferences(cfg)
            if action != "set":
                return False, {"ok": False, "error": "unknown_action", "action": action}
            updated: Dict[str, Any] = {}
            if "local_name" in args and str(args["local_name"]).strip():
                cfg["LocalName"] = str(args["local_name"]).strip()
                updated["local_name"] = cfg["LocalName"]
            if "role" in args:
                r = str(args["role"]).strip().lower()
                if r in ("dual", "host", "client"):
                    cfg["Role"] = r.capitalize()
                    updated["role"] = r
            if "transport" in args:
                t = str(args["transport"]).strip().lower()
                if t in ("auto", "usb4", "lan", "tailscale", "ts"):
                    cfg["Transport"] = "Tailscale" if t == "ts" else t.capitalize()
                    updated["transport"] = t
            if "polling_rate_hz" in args:
                hz = int(args["polling_rate_hz"])
                if hz in (0, 250, 500, 1000):
                    cfg["PollingRateHz"] = hz
                    updated["polling_rate_hz"] = hz
            if "sensitivity" in args:
                s = round(max(0.4, min(2.2, float(args["sensitivity"]))), 2)
                cfg["Sensitivity"] = s
                updated["sensitivity"] = s
            if "barrier_ms" in args:
                b = max(0, min(500, int(args["barrier_ms"])))
                cfg["BarrierMs"] = b
                updated["barrier_ms"] = b
            for arg_k, cfg_k in (
                ("swap_cmd_ctrl", "SwapCmdCtrl"),
                ("clipboard_sync", "ClipboardSync"),
                ("scroll_natural", "ScrollNatural"),
                ("agent_mcp_enabled", "agent_mcp_enabled"),
                ("agent_allow_input_injection", "agent_allow_input_injection"),
            ):
                if arg_k in args:
                    cfg[cfg_k] = bool(args[arg_k])
                    updated[arg_k] = cfg[cfg_k]
            for arg_k, cfg_k in (("hotkey_toggle", "HotkeyToggle"), ("hotkey_panic", "HotkeyPanic")):
                if arg_k in args and str(args[arg_k]).strip():
                    cfg[cfg_k] = str(args[arg_k]).strip()
                    updated[arg_k] = cfg[cfg_k]
            save_config(cfg)
            self.broadcast_status()
            return True, {"ok": True, "updated": updated, "preferences": self.build_preferences(cfg)}

        if name == "warp_probe_routes":
            peer_filter = str(args.get("peer", "all")).strip().lower()
            samples = max(1, min(10, int(args.get("samples", 3))))
            timeout_ms = max(100, min(2000, int(args.get("timeout_ms", 400))))
            return True, self._probe_all_routes(cfg, peer_filter, samples, timeout_ms)

        if name == "warp_send_input":
            if not bool(cfg.get("agent_allow_input_injection", False)):
                return False, {
                    "ok": False,
                    "error": "input_injection_disabled",
                    "hint": "Synthetic input injection is disabled by default for zero-hijack safety. Opt in via agent_allow_input_injection=true in config.json AND pass confirm=true.",
                }
            if args.get("confirm") is not True:
                return False, {"ok": False, "error": "confirmation_required", "hint": "warp_send_input requires confirm=true."}
            return self._execute_send_input(cfg, args)

        if name == "warp_diagnostics":
            return True, self.build_diagnostics(bool(args.get("include_network_interfaces", True)))

        if name == "warp_display_status":
            return True, self.build_display_status(cfg)

        if name == "warp_display_set_nits":
            return self._execute_display_set_nits(cfg, args)

        if name == "warp_displays_off":
            return self._execute_displays_off(args)

        if name == "warp_audio_status":
            return True, sonos_get_status(cfg)

        if name == "warp_audio_volume":
            return self._execute_audio_volume(cfg, args)

        if name == "warp_audio_mode":
            return self._execute_audio_mode(cfg, args)

        if name == "warp_room_lights":
            return self._execute_room_lights(cfg, args)

        if name == "warp_room_plugs":
            return self._execute_room_plugs(cfg, args)

        if name == "warp_room_scene":
            act = str(args.get("action", "")).strip().lower()
            sc_name = str(args.get("scene", "")).strip().lower()
            if (not act and not sc_name) or act == "list":
                return True, {"ok": True, "scenes": list(WHOLE_ROOM_SCENES.values())}
            return self._execute_whole_room_scene(cfg, sc_name, bool(args.get("dry_run", False)))

        if name == "warp_scene_apply":
            sc_name = str(args.get("scene", "")).strip().lower()
            if not sc_name:
                return False, {"ok": False, "error": "missing_scene", "available": list(WHOLE_ROOM_SCENES.keys())}
            return self._execute_whole_room_scene(cfg, sc_name, bool(args.get("dry_run", False)))

        return False, {"ok": False, "error": "unknown_tool", "tool": name}

    def build_display_status(self, cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        c = cfg if cfg is not None else load_config()
        target = float(c.get("target_nits", 240.0))
        min_n = float(c.get("agent_min_nits", 15.0))
        max_n = float(c.get("agent_max_nits", 450.0))
        return {
            "ok": True,
            "platform": platform.system().lower(),
            "mode": "standalone",
            "target_nits": target,
            "agent_min_nits": min_n,
            "agent_max_nits": max_n,
            "keep_awake_guard_active": self.keep_awake_guard,
            "presets": DISPLAY_PRESETS,
        }

    def _execute_display_set_nits(self, cfg: Dict[str, Any], args: Dict[str, Any]) -> Tuple[bool, Dict[str, Any]]:
        preset = str(args.get("preset", "")).strip().lower()
        nits = args.get("nits")
        if preset:
            if preset not in DISPLAY_PRESETS:
                return False, {"ok": False, "error": "unknown_display_preset", "preset": preset}
            nits = DISPLAY_PRESETS[preset]
        if nits is None:
            return False, {"ok": False, "error": "missing_nits_or_preset"}
        min_n = max(15.0, float(cfg.get("agent_min_nits", 15.0)))
        max_n = min(500.0, max(min_n, float(cfg.get("agent_max_nits", 450.0))))
        bounded = round(max(min_n, min(max_n, float(nits))), 1)
        cfg["target_nits"] = bounded
        save_config(cfg)
        return True, {"ok": True, "target_nits": bounded, "preset": preset, "detail": f"target={bounded} nits"}

    def _execute_displays_off(self, args: Dict[str, Any]) -> Tuple[bool, Dict[str, Any]]:
        act = str(args.get("action", "off")).strip().lower()
        off = act not in ("wake", "on")
        keep_awake = bool(args.get("keep_awake", True))
        dry_run = bool(args.get("dry_run", False))
        if not dry_run:
            self.keep_awake_guard = off and keep_awake
        return True, {
            "ok": True,
            "off": off,
            "keep_awake": keep_awake,
            "dry_run": dry_run,
            "detail": f"{'dry-run: ' if dry_run else ''}displays {'off' if off else 'wake'} (keep_awake={keep_awake})",
        }

    def _execute_audio_volume(self, cfg: Dict[str, Any], args: Dict[str, Any]) -> Tuple[bool, Dict[str, Any]]:
        base_url = _normalize_sonos_url(str(cfg.get("sonos_ip", "")))
        if not base_url:
            return False, {"ok": False, "error": "sonos_ip not configured"}
        out: Dict[str, Any] = {"ok": True}
        has_any = False
        if "volume" in args and args["volume"] is not None:
            has_any = True
            max_vol = max(5, min(100, int(cfg.get("agent_max_volume", 50))))
            vol = max(0, min(max_vol, int(args["volume"])))
            try:
                sonos_soap_call(
                    base_url,
                    "/MediaRenderer/RenderingControl/Control",
                    "RenderingControl",
                    "SetVolume",
                    f"<InstanceID>0</InstanceID><Channel>Master</Channel><DesiredVolume>{vol}</DesiredVolume>",
                )
                out["volume"] = vol
                out["volume_detail"] = f"volume={vol}%"
            except Exception as e:
                return False, {"ok": False, "error": str(e)}
        mute_key = "muted" if "muted" in args else ("mute" if "mute" in args else None)
        if mute_key is not None and args[mute_key] is not None:
            has_any = True
            muted = bool(args[mute_key])
            try:
                sonos_soap_call(
                    base_url,
                    "/MediaRenderer/RenderingControl/Control",
                    "RenderingControl",
                    "SetMute",
                    f"<InstanceID>0</InstanceID><Channel>Master</Channel><DesiredMute>{1 if muted else 0}</DesiredMute>",
                )
                out["muted"] = muted
                out["mute_detail"] = "muted" if muted else "unmuted"
            except Exception as e:
                return False, {"ok": False, "error": str(e)}
        if not has_any:
            return False, {"ok": False, "error": "missing_volume_or_muted"}
        return True, out

    def _execute_audio_mode(self, cfg: Dict[str, Any], args: Dict[str, Any]) -> Tuple[bool, Dict[str, Any]]:
        base_url = _normalize_sonos_url(str(cfg.get("sonos_ip", "")))
        if not base_url:
            return False, {"ok": False, "error": "sonos_ip not configured"}
        eff = dict(args)
        preset_id = str(args.get("eq_preset", "")).strip().lower()
        if preset_id:
            if preset_id not in SONOS_EQ_PRESETS:
                return False, {"ok": False, "error": "unknown_eq_preset", "eq_preset": preset_id}
            for k, v in SONOS_EQ_PRESETS[preset_id].items():
                if k not in eff or eff[k] is None:
                    eff[k] = v
        notes: List[str] = []
        try:
            if eff.get("night_mode") is not None:
                v = 1 if bool(eff["night_mode"]) else 0
                sonos_soap_call(base_url, "/MediaRenderer/RenderingControl/Control", "RenderingControl", "SetEQ", f"<InstanceID>0</InstanceID><EQType>NightMode</EQType><DesiredValue>{v}</DesiredValue>")
                notes.append(f"night={bool(v)}")
            if eff.get("speech_enhancement") is not None:
                v = 1 if bool(eff["speech_enhancement"]) else 0
                sonos_soap_call(base_url, "/MediaRenderer/RenderingControl/Control", "RenderingControl", "SetEQ", f"<InstanceID>0</InstanceID><EQType>DialogLevel</EQType><DesiredValue>{v}</DesiredValue>")
                notes.append(f"speech={bool(v)}")
            if eff.get("loudness") is not None:
                v = 1 if bool(eff["loudness"]) else 0
                sonos_soap_call(base_url, "/MediaRenderer/RenderingControl/Control", "RenderingControl", "SetLoudness", f"<InstanceID>0</InstanceID><Channel>Master</Channel><DesiredLoudness>{v}</DesiredLoudness>")
                notes.append(f"loudness={bool(v)}")
            if eff.get("bass") is not None:
                b = max(-10, min(10, int(eff["bass"])))
                sonos_soap_call(base_url, "/MediaRenderer/RenderingControl/Control", "RenderingControl", "SetBass", f"<InstanceID>0</InstanceID><DesiredBass>{b}</DesiredBass>")
                notes.append(f"bass={b}")
            if eff.get("treble") is not None:
                tr = max(-10, min(10, int(eff["treble"])))
                sonos_soap_call(base_url, "/MediaRenderer/RenderingControl/Control", "RenderingControl", "SetTreble", f"<InstanceID>0</InstanceID><DesiredTreble>{tr}</DesiredTreble>")
                notes.append(f"treble={tr}")
            if eff.get("height") is not None:
                h = max(-10, min(10, int(eff["height"])))
                sonos_soap_call(base_url, "/MediaRenderer/RenderingControl/Control", "RenderingControl", "SetEQ", f"<InstanceID>0</InstanceID><EQType>HeightChannelLevel</EQType><DesiredValue>{h}</DesiredValue>")
                notes.append(f"height={h}")
            if bool(eff.get("optical_spdif", False)):
                rincon = str(cfg.get("sonos_rincon", "")).strip()
                if not rincon:
                    st = sonos_get_status(cfg)
                    rincon = str(st.get("rincon", "")).strip()
                if rincon:
                    uri = f"x-sonos-htastream:{rincon}:spdif"
                    sonos_soap_call(base_url, "/MediaRenderer/AVTransport/Control", "AVTransport", "SetAVTransportURI", f"<InstanceID>0</InstanceID><CurrentURI>{xml_escape(uri)}</CurrentURI><CurrentURIMetaData></CurrentURIMetaData>")
                    notes.append("source=optical_spdif")
            play_uri = str(eff.get("play_uri", "")).strip()
            if play_uri:
                sonos_soap_call(base_url, "/MediaRenderer/AVTransport/Control", "AVTransport", "SetAVTransportURI", f"<InstanceID>0</InstanceID><CurrentURI>{xml_escape(play_uri)}</CurrentURI><CurrentURIMetaData></CurrentURIMetaData>")
                sonos_soap_call(base_url, "/MediaRenderer/AVTransport/Control", "AVTransport", "Play", "<InstanceID>0</InstanceID><Speed>1</Speed>")
                notes.append("playing_uri")
        except Exception as e:
            return False, {"ok": False, "error": str(e)}
        return True, {"ok": True, "detail": " · ".join(notes) if notes else "no-op"}

    def _execute_room_lights(self, cfg: Dict[str, Any], args: Dict[str, Any]) -> Tuple[bool, Dict[str, Any]]:
        act = str(args.get("action", "status")).strip().lower() or "status"
        if act == "status":
            snap = ha_get_room_state(cfg)
            return bool(snap.get("ok")), snap
        eids: List[str] = []
        if isinstance(args.get("entity_ids"), list):
            eids.extend(str(x).strip() for x in args["entity_ids"] if str(x).strip())
        if args.get("entity_id"):
            eids.append(str(args["entity_id"]).strip())
        if not eids:
            snap = ha_get_room_state(cfg)
            if not snap.get("online"):
                return False, {"ok": False, "error": snap.get("error", "HA offline")}
            eids = [l["entity_id"] for l in snap["lights"] if l.get("is_available")]
        if not eids:
            return False, {"ok": False, "error": "no_lights_available"}
        if act == "off":
            try:
                ha_request(cfg, "POST", "/api/services/light/turn_off", {"entity_id": eids})
                return True, {"ok": True, "action": "off", "detail": f"{len(eids)} light(s) -> off"}
            except Exception as e:
                return False, {"ok": False, "error": str(e)}
        payload: Dict[str, Any] = {"entity_id": eids}
        if act == "preset" or args.get("preset"):
            pid = str(args.get("preset", "")).strip().lower()
            p = ROOM_LIGHT_PRESETS.get(pid)
            if not p:
                return False, {"ok": False, "error": "unknown_light_preset", "preset": pid}
            bri_pct = int(p["brightness_pct"])
            payload["brightness"] = 1 if bri_pct <= 1 else (255 if bri_pct >= 100 else max(1, min(255, round(bri_pct * 2.55))))
            if p.get("rgb"):
                payload["rgb_color"] = p["rgb"]
            elif p.get("kelvin"):
                payload["color_temp_kelvin"] = int(p["kelvin"])
        elif act == "on":
            if args.get("brightness_pct") is not None:
                bri_pct = int(args["brightness_pct"])
                payload["brightness"] = 1 if bri_pct <= 1 else (255 if bri_pct >= 100 else max(1, min(255, round(bri_pct * 2.55))))
            if isinstance(args.get("rgb"), list) and len(args["rgb"]) == 3:
                payload["rgb_color"] = [int(x) for x in args["rgb"]]
            elif args.get("kelvin") is not None:
                payload["color_temp_kelvin"] = max(2200, min(6600, int(args["kelvin"])))
        else:
            return False, {"ok": False, "error": "unknown_action", "action": act}
        try:
            ha_request(cfg, "POST", "/api/services/light/turn_on", payload)
            return True, {"ok": True, "action": act, "detail": f"{len(eids)} light(s) -> on"}
        except Exception as e:
            return False, {"ok": False, "error": str(e)}

    def _execute_room_plugs(self, cfg: Dict[str, Any], args: Dict[str, Any]) -> Tuple[bool, Dict[str, Any]]:
        act = str(args.get("action", "status")).strip().lower() or "status"
        if act == "status":
            snap = ha_get_room_state(cfg)
            return bool(snap.get("ok")), snap
        eid = str(args.get("entity_id", "")).strip()
        if act == "off":
            if not eid:
                return False, {"ok": False, "error": "missing_entity_id"}
            if eid.lower() in ha_load_locked_plugs(cfg):
                return False, {"ok": False, "entity_id": eid, "error": "safety_lock_blocked", "detail": f"safety_lock_blocked: {eid} is locked against accidental power-off"}
            try:
                ha_request(cfg, "POST", "/api/services/switch/turn_off", {"entity_id": eid})
                return True, {"ok": True, "entity_id": eid, "state": "off", "detail": f"{eid} -> off"}
            except Exception as e:
                return False, {"ok": False, "error": str(e)}
        if act == "on":
            if not eid:
                return False, {"ok": False, "error": "missing_entity_id"}
            try:
                ha_request(cfg, "POST", "/api/services/switch/turn_on", {"entity_id": eid})
                return True, {"ok": True, "entity_id": eid, "state": "on", "detail": f"{eid} -> on"}
            except Exception as e:
                return False, {"ok": False, "error": str(e)}
        if act == "blue_led":
            val = max(0, min(100, int(args.get("value", 0))))
            ids = [eid] if eid else [p["blue_led_entity_id"] for p in ha_get_room_state(cfg).get("plugs", []) if p.get("blue_led_entity_id")]
            if not ids:
                return True, {"ok": True, "value": val, "detail": "no plug LEDs"}
            try:
                ha_request(cfg, "POST", "/api/services/number/set_value", {"entity_id": ids, "value": val})
                return True, {"ok": True, "value": val, "detail": f"{len(ids)} plug LED(s) -> {val}%"}
            except Exception as e:
                return False, {"ok": False, "error": str(e)}
        return False, {"ok": False, "error": "unknown_action", "action": act}

    def _execute_whole_room_scene(self, cfg: Dict[str, Any], scene_id: str, dry_run: bool) -> Tuple[bool, Dict[str, Any]]:
        t0 = time.monotonic()
        sc = WHOLE_ROOM_SCENES.get(scene_id)
        if not sc:
            return False, {"ok": False, "error": "unknown_scene", "scene": scene_id}
        if dry_run:
            return True, {
                "ok": True,
                "scene": sc["id"],
                "dry_run": True,
                "display_ok": True,
                "display_detail": f"dry-run: off={sc['displays_off_keep_awake']} nits={sc['display_nits']}",
                "audio_ok": True,
                "audio_detail": f"dry-run: preset={sc['audio_eq_preset']}",
                "room_ok": True,
                "room_detail": f"dry-run: lights_on={sc['lights_on']} blackout_leds={sc['blackout_plug_leds']}",
                "total_ms": int((time.monotonic() - t0) * 1000),
            }

        def do_display() -> Tuple[bool, str]:
            if sc["displays_off_keep_awake"]:
                ok, res = self._execute_displays_off({"action": "off", "keep_awake": True})
                return ok, str(res.get("detail", ""))
            if sc["display_nits"] > 0:
                ok, res = self._execute_display_set_nits(cfg, {"nits": sc["display_nits"]})
                return ok, str(res.get("detail", ""))
            return True, "unchanged"

        def do_audio() -> Tuple[bool, str]:
            if not str(cfg.get("sonos_ip", "")).strip():
                return True, "skipped (sonos_ip not configured)"
            notes: List[str] = []
            ok_all = True
            v_args: Dict[str, Any] = {}
            if sc.get("audio_volume") is not None:
                v_args["volume"] = sc["audio_volume"]
            if sc.get("audio_mute") is not None:
                v_args["muted"] = sc["audio_mute"]
            if v_args:
                ok_v, rv = self._execute_audio_volume(cfg, v_args)
                ok_all = ok_all and ok_v
                notes.append(str(rv.get("volume_detail") or rv.get("mute_detail") or rv.get("error", "")))
            ok_m, rm = self._execute_audio_mode(cfg, {
                "night_mode": sc.get("audio_night_mode"),
                "speech_enhancement": sc.get("audio_speech_enhancement"),
                "eq_preset": sc.get("audio_eq_preset"),
            })
            ok_all = ok_all and ok_m
            notes.append(str(rm.get("detail") or rm.get("error", "")))
            return ok_all, " · ".join(n for n in notes if n)

        def do_room() -> Tuple[bool, str]:
            base, tok = ha_resolve_creds(cfg)
            if not base or not tok:
                return True, "skipped (HA not configured)"
            snap = ha_get_room_state(cfg)
            if not snap.get("online"):
                return False, str(snap.get("error", "HA offline"))
            notes: List[str] = []
            ok_all = True
            light_ids = [l["entity_id"] for l in snap["lights"] if l.get("is_available")]
            if light_ids:
                l_args: Dict[str, Any] = {"action": "on" if sc["lights_on"] else "off", "entity_ids": light_ids}
                if sc["lights_on"]:
                    if sc.get("lights_brightness_pct"):
                        l_args["brightness_pct"] = sc["lights_brightness_pct"]
                    if sc.get("lights_rgb"):
                        l_args["rgb"] = sc["lights_rgb"]
                    elif sc.get("lights_kelvin"):
                        l_args["kelvin"] = sc["lights_kelvin"]
                ok_l, rl = self._execute_room_lights(cfg, l_args)
                ok_all = ok_all and ok_l
                notes.append(str(rl.get("detail") or rl.get("error", "")))
            if sc.get("blackout_plug_leds"):
                blue_ids = [p["blue_led_entity_id"] for p in snap["plugs"] if p.get("blue_led_entity_id")]
                if blue_ids:
                    try:
                        ha_request(cfg, "POST", "/api/services/number/set_value", {"entity_id": blue_ids, "value": 0})
                        notes.append(f"{len(blue_ids)} plug LED(s) -> 0%")
                    except Exception as e:
                        ok_all = False
                        notes.append(str(e))
            return ok_all, " · ".join(n for n in notes if n) or "room unchanged"

        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            fd = pool.submit(do_display)
            fa = pool.submit(do_audio)
            fr = pool.submit(do_room)
            d_ok, d_det = fd.result()
            a_ok, a_det = fa.result()
            r_ok, r_det = fr.result()

        overall = d_ok or a_ok or r_ok
        return overall, {
            "ok": overall,
            "scene": sc["id"],
            "dry_run": False,
            "display_ok": d_ok,
            "display_detail": d_det,
            "audio_ok": a_ok,
            "audio_detail": a_det,
            "room_ok": r_ok,
            "room_detail": r_det,
            "total_ms": int((time.monotonic() - t0) * 1000),
        }

    def _execute_peers_config(self, cfg: Dict[str, Any], args: Dict[str, Any]) -> Tuple[bool, Dict[str, Any]]:
        action = str(args.get("action", "")).strip().lower()
        peer_key = str(args.get("peer", "primary")).strip().lower() or "primary"
        if not action:
            return False, {"ok": False, "error": "missing_action"}

        is_primary = peer_key in ("primary", "mac", "macbook", "legion", str(cfg.get("PrimaryPeerName", "")).lower())
        is_pixel = peer_key in ("pixel", "android", "secondary", str(cfg.get("PixelPeerName", "")).lower())

        def norm_frac(v: float) -> float:
            return v / 100.0 if v > 1.0 else v

        if action == "remove_peer":
            if is_primary:
                cfg["Usb4PeerIp"] = ""
                cfg["LanPeerIp"] = ""
                cfg["TailscalePeerIp"] = ""
            elif is_pixel:
                cfg["PixelEnabled"] = False
                cfg["PixelLanIp"] = ""
                cfg["PixelTailscaleIp"] = ""
            else:
                before = len(cfg.get("ExtraPeers", []))
                cfg["ExtraPeers"] = [
                    p for p in cfg.get("ExtraPeers", [])
                    if str(p.get("Id", "")).lower() != peer_key and str(p.get("Name", "")).lower() != peer_key
                ]
                if len(cfg["ExtraPeers"]) == before:
                    return False, {"ok": False, "error": "peer_not_found", "peer": peer_key}
            save_config(cfg)
            self.broadcast_status()
            return True, {"ok": True, "action": action, "peer": peer_key}

        if action in ("upsert_peer", "set_routes", "set_edge_layout"):
            if is_primary:
                if args.get("name"):
                    cfg["PrimaryPeerName"] = str(args["name"]).strip()
                if "usb4_ip" in args:
                    cfg["Usb4PeerIp"] = str(args["usb4_ip"]).strip()
                if "lan_ip" in args:
                    cfg["LanPeerIp"] = str(args["lan_ip"]).strip()
                if "tailscale_ip" in args:
                    cfg["TailscalePeerIp"] = str(args["tailscale_ip"]).strip()
                if args.get("edge"):
                    cfg["CrossingEdge"] = str(args["edge"]).strip().capitalize()
                portal = dict(cfg.get("MacPortal", {}))
                if "position" in args:
                    portal["Position"] = round(max(0.0, min(1.0, norm_frac(float(args["position"])))), 3)
                if "span" in args:
                    portal["Span"] = round(max(0.06, min(1.0, norm_frac(float(args["span"])))), 3)
                if "physical_inches" in args:
                    portal["PhysicalInches"] = max(0.0, float(args["physical_inches"]))
                cfg["MacPortal"] = portal
            elif is_pixel:
                if args.get("name"):
                    cfg["PixelPeerName"] = str(args["name"]).strip()
                if "enabled" in args:
                    cfg["PixelEnabled"] = bool(args["enabled"])
                if "lan_ip" in args:
                    cfg["PixelLanIp"] = str(args["lan_ip"]).strip()
                if "tailscale_ip" in args:
                    cfg["PixelTailscaleIp"] = str(args["tailscale_ip"]).strip()
                if args.get("edge"):
                    cfg["PixelEdge"] = str(args["edge"]).strip().capitalize()
                portal = dict(cfg.get("PixelPortal", {}))
                if "position" in args:
                    portal["Position"] = round(max(0.0, min(1.0, norm_frac(float(args["position"])))), 3)
                if "span" in args:
                    portal["Span"] = round(max(0.06, min(1.0, norm_frac(float(args["span"])))), 3)
                if "physical_inches" in args:
                    portal["PhysicalInches"] = max(0.0, float(args["physical_inches"]))
                cfg["PixelPortal"] = portal
            else:
                extras: List[Dict[str, Any]] = list(cfg.get("ExtraPeers", []))
                found = next((p for p in extras if str(p.get("Id", "")).lower() == peer_key or str(p.get("Name", "")).lower() == peer_key), None)
                if found is None:
                    found = {
                        "Id": peer_key,
                        "Name": str(args.get("name") or peer_key).strip(),
                        "Os": str(args.get("os") or "linux").strip(),
                        "Enabled": True,
                        "Edge": "off",
                        "Usb4Ip": "",
                        "LanIp": "",
                        "TailscaleIp": "",
                        "Port": WKM_DEFAULT_PORT,
                        "Portal": {"Position": 0.5, "Span": 0.5, "PhysicalInches": 0.0},
                    }
                    extras.append(found)
                if args.get("name"):
                    found["Name"] = str(args["name"]).strip()
                if args.get("os"):
                    found["Os"] = str(args["os"]).strip()
                if "enabled" in args:
                    found["Enabled"] = bool(args["enabled"])
                if "usb4_ip" in args:
                    found["Usb4Ip"] = str(args["usb4_ip"]).strip()
                if "lan_ip" in args:
                    found["LanIp"] = str(args["lan_ip"]).strip()
                if "tailscale_ip" in args:
                    found["TailscaleIp"] = str(args["tailscale_ip"]).strip()
                if "port" in args:
                    found["Port"] = max(1, min(65535, int(args["port"])))
                if args.get("edge"):
                    found["Edge"] = str(args["edge"]).strip().lower()
                portal = dict(found.get("Portal", {}))
                if "position" in args:
                    portal["Position"] = round(max(0.0, min(1.0, norm_frac(float(args["position"])))), 3)
                if "span" in args:
                    portal["Span"] = round(max(0.06, min(1.0, norm_frac(float(args["span"])))), 3)
                if "physical_inches" in args:
                    portal["PhysicalInches"] = max(0.0, float(args["physical_inches"]))
                found["Portal"] = portal
                cfg["ExtraPeers"] = extras

            save_config(cfg)
            self.broadcast_status()
            return True, {"ok": True, "action": action, "peer": peer_key, "portal_conflict": self._portal_overlaps(cfg), "peers": self.build_peers(True)}

        return False, {"ok": False, "error": "unknown_action", "action": action}

    def _probe_all_routes(self, cfg: Dict[str, Any], peer_filter: str, samples: int, timeout_ms: int) -> Dict[str, Any]:
        targets: List[Tuple[str, str, int, List[Tuple[str, str]]]] = []

        def add(pid: str, pname: str, port: int, usb4: str, lan: str, ts: str) -> None:
            if peer_filter and peer_filter != "all" and peer_filter not in (pid.lower(), pname.lower()):
                return
            rts: List[Tuple[str, str]] = []
            if usb4.strip():
                rts.append(("usb4", usb4.strip()))
            if lan.strip():
                rts.append(("lan", lan.strip()))
            if ts.strip():
                rts.append(("tailscale", ts.strip()))
            targets.append((pid, pname, port, rts))

        add("primary", str(cfg.get("PrimaryPeerName", "studio-mac")), WKM_DEFAULT_PORT, str(cfg.get("Usb4PeerIp", "")), str(cfg.get("LanPeerIp", "")), str(cfg.get("TailscalePeerIp", "")))
        if cfg.get("PixelEnabled", True):
            add("pixel", str(cfg.get("PixelPeerName", "phone-peer")), WKM_DEFAULT_PORT, "", str(cfg.get("PixelLanIp", "")), str(cfg.get("PixelTailscaleIp", "")))
        for ep in cfg.get("ExtraPeers", []):
            if ep.get("Enabled", True):
                add(str(ep.get("Id", "")), str(ep.get("Name") or ep.get("Id")), int(ep.get("Port") or WKM_DEFAULT_PORT), str(ep.get("Usb4Ip", "")), str(ep.get("LanIp", "")), str(ep.get("TailscaleIp", "")))

        out_peers: List[Dict[str, Any]] = []
        for pid, pname, port, rts in targets:
            rows = [wkm_probe_route(label, ip, port, samples, timeout_ms) for label, ip in rts]
            reachable = [r for r in rows if r["reachable"] and r["p50_ms"] is not None]
            reachable.sort(key=lambda r: float(r["p50_ms"]))
            best = reachable[0] if reachable else None
            out_peers.append({
                "id": pid,
                "name": pname,
                "optimal_route": best["transport"] if best else "none",
                "optimal_rtt_ms": best["p50_ms"] if best else None,
                "routes": rows,
            })
        return {"ok": True, "samples": samples, "timeout_ms": timeout_ms, "peers": out_peers}

    def _execute_send_input(self, cfg: Dict[str, Any], args: Dict[str, Any]) -> Tuple[bool, Dict[str, Any]]:
        target = str(args.get("target", "")).strip()
        action = str(args.get("action", "")).strip().lower()
        ip, port, peer_name = self._resolve_peer_route(cfg, target)
        if not ip:
            return False, {"ok": False, "error": "unknown_or_unrouted_peer", "target": target}
        sid = random.randint(1, 0xFFFFFFFF)

        if action == "release_all":
            wkm_send_udp(ip, port, wkm_encode_header(MSG_RELEASE_ALL, 1, time.monotonic_ns(), sid))
            self.tx_packets += 1
            return True, {"ok": True, "action": action, "target": peer_name}

        if action == "mouse_move":
            dx = max(-2000, min(2000, int(args.get("dx", 0))))
            dy = max(-2000, min(2000, int(args.get("dy", 0))))
            pkt = wkm_encode_header(MSG_MOUSE_REL, 1, time.monotonic_ns(), sid) + struct.pack("<hhBB", dx, dy, 0, 0)
            wkm_send_udp(ip, port, pkt)
            self.tx_packets += 1
            return True, {"ok": True, "action": action, "target": peer_name, "dx": dx, "dy": dy}

        if action == "mouse_click":
            btn = BTN_MAP.get(str(args.get("button", "left")).strip().lower(), 0)
            wkm_send_udp(ip, port, wkm_encode_header(MSG_MOUSE_BTN, 1, time.monotonic_ns(), sid) + struct.pack("<BB", btn, 1))
            time.sleep(0.015)
            wkm_send_udp(ip, port, wkm_encode_header(MSG_MOUSE_BTN, 2, time.monotonic_ns(), sid) + struct.pack("<BB", btn, 0))
            self.tx_packets += 2
            return True, {"ok": True, "action": action, "target": peer_name, "button": btn}

        if action == "mouse_wheel":
            dx = max(-1200, min(1200, int(args.get("dx", 0))))
            dy = max(-1200, min(1200, int(args.get("dy", 0))))
            pkt = wkm_encode_header(MSG_MOUSE_WHEEL, 1, time.monotonic_ns(), sid) + struct.pack("<hhB", dx, dy, 0)
            wkm_send_udp(ip, port, pkt)
            self.tx_packets += 1
            return True, {"ok": True, "action": action, "target": peer_name, "dx": dx, "dy": dy}

        if action == "key_chord":
            keys = args.get("keys") or []
            if not isinstance(keys, list) or not keys:
                return False, {"ok": False, "error": "missing_keys"}
            hids: List[int] = []
            for k in keys:
                h = resolve_key_hid(str(k))
                if h is None:
                    return False, {"ok": False, "error": "unknown_key_name", "key": k}
                hids.append(h)
            seq = 0
            for h in hids:
                seq += 1
                wkm_send_udp(ip, port, wkm_encode_header(MSG_KEY, seq, time.monotonic_ns(), sid) + struct.pack("<HBB", h, 1, 0))
            time.sleep(0.015)
            for h in reversed(hids):
                seq += 1
                wkm_send_udp(ip, port, wkm_encode_header(MSG_KEY, seq, time.monotonic_ns(), sid) + struct.pack("<HBB", h, 0, 0))
            self.tx_packets += seq
            return True, {"ok": True, "action": action, "target": peer_name, "hids_sent": [f"0x{h:02X}" for h in hids]}

        if action == "type_text":
            txt = str(args.get("text", ""))[:256]
            if not txt:
                return False, {"ok": False, "error": "missing_text"}
            seq = 0
            emitted = 0
            for ch in txt:
                mapped = char_to_hid(ch)
                if not mapped:
                    continue
                hid, shift = mapped
                if shift:
                    seq += 1
                    wkm_send_udp(ip, port, wkm_encode_header(MSG_KEY, seq, time.monotonic_ns(), sid) + struct.pack("<HBB", 0xE1, 1, 0))
                seq += 1
                wkm_send_udp(ip, port, wkm_encode_header(MSG_KEY, seq, time.monotonic_ns(), sid) + struct.pack("<HBB", hid, 1, 0))
                time.sleep(0.003)
                seq += 1
                wkm_send_udp(ip, port, wkm_encode_header(MSG_KEY, seq, time.monotonic_ns(), sid) + struct.pack("<HBB", hid, 0, 0))
                if shift:
                    seq += 1
                    wkm_send_udp(ip, port, wkm_encode_header(MSG_KEY, seq, time.monotonic_ns(), sid) + struct.pack("<HBB", 0xE1, 0, 0))
                emitted += 1
            self.tx_packets += seq
            return True, {"ok": True, "action": action, "target": peer_name, "chars_sent": emitted}

        return False, {"ok": False, "error": "unknown_input_action", "action": action}

    def handle_jsonrpc(self, req: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        method = str(req.get("method", ""))
        if "id" not in req or method.startswith("notifications/"):
            return None
        rid = req["id"]
        params = req.get("params") or {}

        if method == "initialize":
            ver = str(params.get("protocolVersion", "2025-11-25"))
            return {
                "jsonrpc": "2.0",
                "id": rid,
                "result": {
                    "protocolVersion": ver if ver in SUPPORTED_PROTOCOLS else "2025-11-25",
                    "capabilities": {
                        "tools": {"listChanged": False},
                        "resources": {"subscribe": False, "listChanged": False},
                        "prompts": {"listChanged": False},
                    },
                    "serverInfo": {
                        "name": SERVER_NAME,
                        "title": "WARP Unified Desk Control (Inputs · Displays · Sound · Room)",
                        "version": SERVER_VERSION,
                    },
                    "instructions": (
                        "Controls WARP across 4 isolated pillars: Inputs (26B WKM1 UDP :48890), Displays (calibrated nits + keep-awake off/wake), "
                        "Sound (Sonos Beam UPnP :1400 + 4ms BLNK :18422), and Room Lights/Plugs + atomic Whole-Room Scenes (Focus/Cinema/Sleep). "
                        "Call warp_status first; warp_send_input requires agent_allow_input_injection=true and confirm=true; safety-locked plugs refuse power-off."
                    ),
                },
            }
        if method == "ping":
            return {"jsonrpc": "2.0", "id": rid, "result": {}}
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": rid, "result": {"tools": TOOLS_SPEC}}
        if method == "tools/call":
            ok, payload = self.execute_tool(str(params.get("name", "")), params.get("arguments") or {})
            return {
                "jsonrpc": "2.0",
                "id": rid,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(payload, indent=2)}],
                    "structuredContent": payload,
                    "isError": not ok,
                },
            }
        if method == "resources/list":
            return {"jsonrpc": "2.0", "id": rid, "result": {"resources": RESOURCES_SPEC}}
        if method == "resources/read":
            uri = str(params.get("uri", ""))
            if uri in ("warpkm://status", "warp://status"):
                data = self.build_status()
            elif uri in ("warpkm://peers", "warp://peers"):
                data = self.build_peers(True)
            elif uri in ("warpkm://topology", "warp://topology"):
                data = self.build_topology()
            elif uri in ("warpkm://config", "warp://config"):
                data = self.build_sanitized_config()
            elif uri == "warp://displays":
                data = self.build_display_status()
            elif uri == "warp://audio":
                data = sonos_get_status(load_config())
            elif uri == "warp://room":
                data = ha_get_room_state(load_config())
            else:
                return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": f"Unknown resource URI: {uri}"}}
            return {
                "jsonrpc": "2.0",
                "id": rid,
                "result": {"contents": [{"uri": uri, "mimeType": "application/json", "text": json.dumps(data, indent=2)}]},
            }
        if method == "prompts/list":
            return {"jsonrpc": "2.0", "id": rid, "result": {"prompts": PROMPTS_SPEC}}
        if method == "prompts/get":
            pname = str(params.get("name", ""))
            prompt_res = build_prompt_result(pname)
            if prompt_res is None:
                return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": f"Unknown prompt: {pname}"}}
            return {"jsonrpc": "2.0", "id": rid, "result": prompt_res}
        return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": f"Method not found: {method}"}}


# ---------------------------------------------------------------------------
# Fast-Path Live HTTP MCP Proxy (Used in Stdio Mode)
# ---------------------------------------------------------------------------

def proxy_to_live_mcp(raw_line: str) -> Optional[Tuple[int, str]]:
    port = resolve_mcp_port()
    base_url = (os.environ.get("WARP_URL") or os.environ.get("WARPKM_URL") or f"http://127.0.0.1:{port}").rstrip("/")
    token = resolve_remote_token()
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(
        f"{base_url}/mcp",
        data=raw_line.encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=4.0) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        if e.code in (400, 403, 503):
            return e.code, body
        return None
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Embedded Streamable HTTP + REST API v1 + OpenAPI 3.1 + SSE Server (--http)
# ---------------------------------------------------------------------------

class _ThreadingHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def make_http_handler(engine: WarpKMStandaloneEngine):
    class WarpKMHTTPHandler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:
            pass

        def _send_json(self, code: int, payload: Any, extra_headers: Optional[Dict[str, str]] = None) -> None:
            raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(raw)))
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.send_header("Connection", "close")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(raw)

        def _check_security(self) -> Optional[Dict[str, Any]]:
            if self.headers.get("Origin"):
                self._send_json(403, {"ok": False, "error": "browser_origin_forbidden"})
                return None
            cfg = load_config()
            remote_ip = self.client_address[0]
            expected = resolve_remote_token(cfg)
            provided = ""
            auth = (self.headers.get("Authorization") or "").strip()
            if auth.lower().startswith("bearer "):
                provided = auth[7:].strip()
            if self.headers.get("X-Warp-Token"):
                provided = self.headers.get("X-Warp-Token", "").strip()
            elif self.headers.get("X-WarpKM-Token"):
                provided = self.headers.get("X-WarpKM-Token", "").strip()
            is_loopback = remote_ip in ("127.0.0.1", "::1", "localhost")
            if is_loopback:
                if expected and provided and not constant_time_eq(provided, expected):
                    self._send_json(403, {"ok": False, "error": "invalid_token"})
                    return None
                return cfg
            if not expected or not constant_time_eq(provided, expected):
                self._send_json(403, {"ok": False, "error": "loopback_or_token_required"})
                return None
            return cfg

        def _route_key(self) -> str:
            return self.path.split("?", 1)[0].strip("/").lower()

        def do_HEAD(self) -> None:
            self.do_GET()

        def do_DELETE(self) -> None:
            cfg = self._check_security()
            if cfg is None:
                return
            if self._route_key() == "mcp":
                self.send_response(204)
                self.send_header("Mcp-Session-Id", engine.session_id)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", "0")
                self.send_header("Connection", "close")
                self.end_headers()
                return
            self._send_json(404, {"ok": False, "error": "not_found"})

        def do_GET(self) -> None:
            cfg = self._check_security()
            if cfg is None:
                return
            route = self._route_key()
            if route == ".well-known/agent.json":
                self._send_json(200, engine.build_agent_manifest())
                return
            if route == "openapi.json":
                self._send_json(200, engine.build_openapi_schema())
                return
            if not bool(cfg.get("agent_mcp_enabled", True)):
                self._send_json(503, {"ok": False, "error": "agent_mcp_disabled"})
                return
            if route == "mcp":
                self._send_json(200, {
                    "name": SERVER_NAME,
                    "version": SERVER_VERSION,
                    "transport": "streamable-http",
                    "endpoint": f"http://127.0.0.1:{engine.port}/mcp",
                    "events_sse": f"http://127.0.0.1:{engine.port}/api/v1/events",
                    "openapi": f"http://127.0.0.1:{engine.port}/openapi.json",
                }, {"Mcp-Session-Id": engine.session_id})
                return
            if route == "api/v1/status":
                self._send_json(200, engine.build_status())
                return
            if route == "api/v1/peers":
                self._send_json(200, engine.build_peers(True))
                return
            if route == "api/v1/topology":
                self._send_json(200, engine.build_topology())
                return
            if route == "api/v1/config":
                self._send_json(200, engine.build_sanitized_config())
                return
            if route == "api/v1/diagnostics":
                self._send_json(200, engine.build_diagnostics(True))
                return
            if route in ("api/v1/display/status", "api/v1/displays"):
                self._send_json(200, engine.build_display_status(cfg))
                return
            if route in ("api/v1/audio/status", "api/v1/sound"):
                self._send_json(200, sonos_get_status(cfg))
                return
            if route in ("api/v1/room/status", "api/v1/room/lights", "api/v1/room/plugs"):
                self._send_json(200, ha_get_room_state(cfg))
                return
            if route in ("api/v1/scene", "api/v1/scenes"):
                self._send_json(200, {"ok": True, "scenes": list(WHOLE_ROOM_SCENES.values())})
                return
            if route == "api/v1/events":
                q = engine.subscribe_sse()
                if q is None:
                    self._send_json(503, {"ok": False, "error": "too_many_sse_clients"})
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache, no-transform")
                self.send_header("Connection", "keep-alive")
                self.send_header("X-Accel-Buffering", "no")
                self.end_headers()
                try:
                    init_json = json.dumps(engine.build_status(), separators=(",", ":"))
                    self.wfile.write(f"event: status\ndata: {init_json}\n\n".encode("utf-8"))
                    self.wfile.flush()
                    while True:
                        try:
                            frame = q.get(timeout=20.0)
                            self.wfile.write(frame.encode("utf-8"))
                        except queue.Empty:
                            self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
                except Exception:
                    pass
                finally:
                    engine.unsubscribe_sse(q)
                return
            self._send_json(404, {"ok": False, "error": "not_found", "path": self.path})

        def do_POST(self) -> None:
            cfg = self._check_security()
            if cfg is None:
                return
            if not bool(cfg.get("agent_mcp_enabled", True)):
                self._send_json(503, {"ok": False, "error": "agent_mcp_disabled"})
                return
            cl = max(0, min(262144, int(self.headers.get("Content-Length") or "0")))
            raw_body = self.rfile.read(cl) if cl > 0 else b""
            route = self._route_key()

            if route == "mcp":
                extra = {"Mcp-Session-Id": engine.session_id}
                try:
                    req = json.loads(raw_body.decode("utf-8"))
                except Exception as e:
                    self._send_json(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(e)}}, extra)
                    return
                resp = engine.handle_jsonrpc(req)
                if resp is None:
                    self.send_response(202)
                    self.send_header("Mcp-Session-Id", engine.session_id)
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", "0")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    return
                self._send_json(200, resp, extra)
                return

            route_to_tool = {
                "api/v1/switch": "warp_switch_target",
                "api/v1/control": "warp_control",
                "api/v1/clipboard": "warp_clipboard",
                "api/v1/peers": "warp_peers_config",
                "api/v1/preferences": "warp_preferences",
                "api/v1/probe": "warp_probe_routes",
                "api/v1/input": "warp_send_input",
                "api/v1/display/nits": "warp_display_set_nits",
                "api/v1/brightness": "warp_display_set_nits",
                "api/v1/display/off": "warp_displays_off",
                "api/v1/displays/off": "warp_displays_off",
                "api/v1/audio/volume": "warp_audio_volume",
                "api/v1/audio/mode": "warp_audio_mode",
                "api/v1/room/lights": "warp_room_lights",
                "api/v1/room/plugs": "warp_room_plugs",
                "api/v1/room/scene": "warp_room_scene",
                "api/v1/scene": "warp_scene_apply",
            }
            tool_name = route_to_tool.get(route)
            if tool_name is None and route.startswith("api/v1/tool/"):
                tool_name = route[len("api/v1/tool/"):]
            if tool_name:
                try:
                    args = json.loads(raw_body.decode("utf-8")) if raw_body.strip() else {}
                except Exception as e:
                    self._send_json(400, {"ok": False, "error": "invalid_json", "detail": str(e)})
                    return
                ok, payload = engine.execute_tool(tool_name, args if isinstance(args, dict) else {})
                self._send_json(200 if ok else 400, payload)
                return

            self._send_json(404, {"ok": False, "error": "not_found", "path": self.path})

    return WarpKMHTTPHandler


def serve_http(host: str, port: int) -> int:
    cfg = load_config()
    if host not in ("127.0.0.1", "localhost", "::1") and not resolve_remote_token(cfg):
        sys.stderr.write("Refusing non-loopback bind without WARPKM_MCP_TOKEN / agent_remote_token; using 127.0.0.1\n")
        host = "127.0.0.1"
    engine = WarpKMStandaloneEngine(port=port)
    srv = _ThreadingHTTPServer((host, port), make_http_handler(engine))
    engine.port = srv.server_address[1]
    sys.stderr.write(f"[warpkm-mcp] Streamable HTTP MCP + REST + SSE listening on http://{host}:{engine.port}/mcp\n")
    sys.stderr.flush()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


# ---------------------------------------------------------------------------
# Client Config Generator, Stdio Server & Isolated Self-Test
# ---------------------------------------------------------------------------

def print_client_config(client: str) -> None:
    script_path = str(Path(__file__).resolve())
    port = resolve_mcp_port()
    c = client.strip().lower()
    if c == "vscode":
        out: Any = {"servers": {"warpkm": {"type": "http", "url": f"http://127.0.0.1:{port}/mcp"}}}
    elif c in ("stdio", "claude"):
        out = {"mcpServers": {"warpkm": {"command": "python3", "args": [script_path]}}}
    else:
        out = {"mcpServers": {"warpkm": {"url": f"http://127.0.0.1:{port}/mcp"}}}
    print(json.dumps(out, indent=2))


def serve_stdio() -> int:
    engine = WarpKMStandaloneEngine()
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        proxied = proxy_to_live_mcp(line)
        if proxied is not None:
            status, body = proxied
            if status == 202 or not body.strip():
                continue
            sys.stdout.write(body.strip() + "\n")
            sys.stdout.flush()
            continue

        try:
            req = json.loads(line)
        except Exception as e:
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(e)}}) + "\n")
            sys.stdout.flush()
            continue

        resp = engine.handle_jsonrpc(req)
        if resp is not None:
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()
    return 0


def run_self_test() -> int:
    """Isolated self-test using a temporary config.json (zero mutation to user's real config)."""
    orig_cfg_env = os.environ.get("WARPKM_CONFIG_PATH")
    orig_warp_cfg_env = os.environ.get("WARP_CONFIG_PATH")
    orig_tok_env = os.environ.get("WARPKM_MCP_TOKEN")
    orig_warp_tok_env = os.environ.get("WARP_MCP_TOKEN")
    orig_ignore_env = os.environ.get("WARP_IGNORE_HOST_PREFS")
    orig_ha_url = os.environ.get("HA_URL")
    orig_ha_tok = os.environ.get("HA_TOKEN")

    with tempfile.TemporaryDirectory(prefix="warp-mcp-selftest-") as tmpdir:
        tmp_cfg = Path(tmpdir) / "config.json"
        os.environ["WARP_CONFIG_PATH"] = str(tmp_cfg)
        os.environ["WARPKM_CONFIG_PATH"] = str(tmp_cfg)
        os.environ["WARP_IGNORE_HOST_PREFS"] = "1"
        os.environ.pop("WARPKM_MCP_TOKEN", None)
        os.environ.pop("WARP_MCP_TOKEN", None)
        os.environ.pop("HA_URL", None)
        os.environ.pop("HA_TOKEN", None)
        try:
            # Mock Sonos UPnP :1400 server
            sonos_state = {"vol": 24, "mute": 0, "night": 0, "speech": 1, "uri": "x-sonos-htastream:RINCON_MOCK01:spdif"}

            class MockSonosHandler(http.server.BaseHTTPRequestHandler):
                def log_message(self, fmt: str, *args: Any) -> None:
                    pass

                def do_GET(self) -> None:
                    if self.path == "/status/zp":
                        body = b"<ZPSupportInfo><ZPInfo><ZoneName>Desk Beam</ZoneName><SoftwareVersion>85.0</SoftwareVersion><LocalUID>RINCON_MOCK01</LocalUID><HTAudioInCode>2</HTAudioInCode></ZPInfo></ZPSupportInfo>"
                        self.send_response(200)
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                        return
                    self.send_response(404)
                    self.end_headers()

                def do_POST(self) -> None:
                    cl = int(self.headers.get("Content-Length") or "0")
                    body = self.rfile.read(cl).decode("utf-8", errors="replace") if cl > 0 else ""
                    act = self.headers.get("SOAPACTION") or ""
                    out = "<ok/>"
                    if "#GetVolume" in act:
                        out = f"<CurrentVolume>{sonos_state['vol']}</CurrentVolume>"
                    elif "#SetVolume" in act:
                        v = _xml_extract(body, "DesiredVolume")
                        if v and v.isdigit():
                            sonos_state["vol"] = int(v)
                    elif "#GetMute" in act:
                        out = f"<CurrentMute>{sonos_state['mute']}</CurrentMute>"
                    elif "#SetMute" in act:
                        v = _xml_extract(body, "DesiredMute")
                        if v and v.isdigit():
                            sonos_state["mute"] = int(v)
                    elif "#GetTransportInfo" in act:
                        out = "<CurrentTransportState>PLAYING</CurrentTransportState>"
                    elif "#GetMediaInfo" in act:
                        out = f"<CurrentURI>{sonos_state['uri']}</CurrentURI>"
                    elif "#GetEQ" in act:
                        out = f"<CurrentValue>{sonos_state['night'] if 'NightMode' in body else sonos_state['speech']}</CurrentValue>"
                    elif "#SetEQ" in act:
                        v = _xml_extract(body, "DesiredValue")
                        if v and v.isdigit():
                            if "NightMode" in body:
                                sonos_state["night"] = int(v)
                            elif "DialogLevel" in body:
                                sonos_state["speech"] = int(v)
                    elif "#GetLoudness" in act:
                        out = "<CurrentLoudness>1</CurrentLoudness>"
                    elif "#GetBass" in act:
                        out = "<CurrentBass>0</CurrentBass>"
                    elif "#GetTreble" in act:
                        out = "<CurrentTreble>0</CurrentTreble>"
                    raw = out.encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)

            sonos_srv = _ThreadingHTTPServer(("127.0.0.1", 0), MockSonosHandler)
            sonos_port = sonos_srv.server_address[1]
            threading.Thread(target=sonos_srv.serve_forever, daemon=True).start()

            # Mock Home Assistant REST server
            ha_calls: List[Tuple[str, Any]] = []

            class MockHAHandler(http.server.BaseHTTPRequestHandler):
                def log_message(self, fmt: str, *args: Any) -> None:
                    pass

                def do_GET(self) -> None:
                    if self.headers.get("Authorization") != "Bearer selftest-ha-token":
                        self.send_response(401)
                        self.end_headers()
                        return
                    if self.path == "/api/states":
                        states = [
                            {"entity_id": "light.desk_lamp", "state": "on", "attributes": {"friendly_name": "Desk Lamp", "brightness": 180, "color_temp_kelvin": 3000, "color_mode": "color_temp"}},
                            {"entity_id": "switch.ups_plug", "state": "on", "attributes": {"friendly_name": "Desk UPS"}},
                            {"entity_id": "sensor.ups_plug_power", "state": "120.5", "attributes": {}},
                            {"entity_id": "number.ups_plug_blue_led_brightness", "state": "40", "attributes": {}},
                            {"entity_id": "switch.strip_plug", "state": "on", "attributes": {"friendly_name": "Accent Strip"}},
                            {"entity_id": "sensor.strip_plug_power", "state": "9.2", "attributes": {}},
                        ]
                        raw = json.dumps(states).encode("utf-8")
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(raw)))
                        self.end_headers()
                        self.wfile.write(raw)
                        return
                    self.send_response(404)
                    self.end_headers()

                def do_POST(self) -> None:
                    if self.headers.get("Authorization") != "Bearer selftest-ha-token":
                        self.send_response(401)
                        self.end_headers()
                        return
                    cl = int(self.headers.get("Content-Length") or "0")
                    body = json.loads(self.rfile.read(cl).decode("utf-8")) if cl > 0 else {}
                    ha_calls.append((self.path, body))
                    raw = b"[]"
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)

            ha_srv = _ThreadingHTTPServer(("127.0.0.1", 0), MockHAHandler)
            ha_port = ha_srv.server_address[1]
            threading.Thread(target=ha_srv.serve_forever, daemon=True).start()

            seed = default_config()
            seed["LanPeerIp"] = "192.168.1.20"
            seed["TailscalePeerIp"] = "100.64.0.20"
            seed["agent_remote_token"] = "selftest-secret-token"
            seed["sonos_ip"] = f"http://127.0.0.1:{sonos_port}"
            seed["agent_max_volume"] = 40
            seed["ha_url"] = f"http://127.0.0.1:{ha_port}"
            seed["ha_token"] = "selftest-ha-token"
            seed["locked_plugs"] = ["switch.ups_plug"]
            save_config(seed)

            engine = WarpKMStandaloneEngine(port=0)
            srv = _ThreadingHTTPServer(("127.0.0.1", 0), make_http_handler(engine))
            port = srv.server_address[1]
            engine.port = port
            threading.Thread(target=srv.serve_forever, daemon=True).start()

            # Start ephemeral local WKM1 UDP pong responder to test real warp_probe_routes
            udp_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            udp_sock.bind(("127.0.0.1", 0))
            udp_port = udp_sock.getsockname()[1]
            udp_stop = threading.Event()

            def udp_pong_loop() -> None:
                udp_sock.settimeout(0.2)
                while not udp_stop.is_set():
                    try:
                        data, addr = udp_sock.recvfrom(256)
                        dec = wkm_decode_header(data)
                        if dec and dec[0] == MSG_PING and len(data) >= 32:
                            bench_id, send_ns = struct.unpack_from("<IQ", data, 20)
                            resp = wkm_encode_header(MSG_PONG, dec[1], time.monotonic_ns(), 42) + struct.pack("<IQI", bench_id, send_ns, 15)
                            udp_sock.sendto(resp, addr)
                    except socket.timeout:
                        continue
                    except OSError:
                        break

            threading.Thread(target=udp_pong_loop, daemon=True).start()

            base = f"http://127.0.0.1:{port}"

            def http_call(method: str, path: str, body: Optional[Dict[str, Any]] = None, headers: Optional[Dict[str, str]] = None) -> Tuple[int, Dict[str, str], Any]:
                hdrs = {"Accept": "application/json"}
                data = None
                if body is not None:
                    data = json.dumps(body).encode("utf-8")
                    hdrs["Content-Type"] = "application/json"
                if headers:
                    hdrs.update(headers)
                req = urllib.request.Request(base + path, data=data, headers=hdrs, method=method)
                try:
                    with urllib.request.urlopen(req, timeout=5.0) as r:
                        raw = r.read().decode("utf-8", errors="replace")
                        return r.status, dict(r.headers.items()), json.loads(raw) if raw.strip() else {}
                except urllib.error.HTTPError as e:
                    raw = e.read().decode("utf-8", errors="replace")
                    return e.code, dict(e.headers.items()), json.loads(raw) if raw.strip() else {}

            def check(name: str, cond: bool, detail: Any = "") -> None:
                print(f"[{'PASS' if cond else 'FAIL'}] {name}")
                if not cond:
                    raise AssertionError(f"{name} failed: {detail}")

            # 1. Discovery & Cache-Control
            st, hdrs, manifest = http_call("GET", "/.well-known/agent.json")
            check("GET /.well-known/agent.json (warp v1.0.0)", st == 200 and manifest.get("name") == "warp" and manifest.get("version") == "1.0.0" and hdrs.get("Cache-Control") == "no-store", (st, hdrs, manifest))
            st, _, oapi = http_call("GET", "/openapi.json")
            check("GET /openapi.json (OpenAPI 3.1.0)", st == 200 and oapi.get("openapi") == "3.1.0", oapi)

            # 2. Security guardrails: Origin CSRF 403 + wrong Bearer token 403
            st, _, err_o = http_call("GET", "/api/v1/status", headers={"Origin": "https://evil.example"})
            check("Origin CSRF block (403)", st == 403 and err_o.get("error") == "browser_origin_forbidden", (st, err_o))
            st, _, err_t = http_call("GET", "/api/v1/status", headers={"Authorization": "Bearer wrong-token"})
            check("Wrong Bearer token rejected (403)", st == 403, (st, err_t))

            # 3. Secret redaction in /api/v1/config (both agent_remote_token and ha_token)
            st, _, scfg = http_call("GET", "/api/v1/config")
            check("GET /api/v1/config redacts tokens", st == 200 and scfg.get("agent_remote_token") == "***REDACTED***" and scfg.get("ha_token") == "***REDACTED***", scfg)

            # 4. MCP JSON-RPC handshake, ping, notifications/initialized, tools/resources/prompts
            st, _, init_r = http_call("POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2026-01-26"}})
            check("MCP initialize (2026-01-26)", st == 200 and init_r["result"]["protocolVersion"] == "2026-01-26", init_r)
            st, _, _ = http_call("POST", "/mcp", {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
            check("MCP notifications/initialized -> 202", st == 202, st)
            st, _, ping_r = http_call("POST", "/mcp", {"jsonrpc": "2.0", "id": 2, "method": "ping", "params": {}})
            check("MCP ping", st == 200 and "result" in ping_r, ping_r)
            st, _, tlist = http_call("POST", "/mcp", {"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": {}})
            check("MCP tools/list == 20 tools (4 pillars)", st == 200 and len(tlist["result"]["tools"]) == 20, len(tlist["result"]["tools"]))
            st, _, rlist = http_call("POST", "/mcp", {"jsonrpc": "2.0", "id": 4, "method": "resources/list", "params": {}})
            check("MCP resources/list == 4 resources", st == 200 and len(rlist["result"]["resources"]) == 4, rlist)
            st, _, plist = http_call("POST", "/mcp", {"jsonrpc": "2.0", "id": 5, "method": "prompts/list", "params": {}})
            check("MCP prompts/list == 3 prompts", st == 200 and len(plist["result"]["prompts"]) == 3, plist)

            # 5. Pillar 1 (Inputs): peers_config, probe_routes, control, switch, clipboard, send_input gate
            st, _, r_up = http_call("POST", "/mcp", {
                "jsonrpc": "2.0", "id": 6, "method": "tools/call",
                "params": {"name": "warp_peers_config", "arguments": {"action": "upsert_peer", "peer": "loopback-node", "name": "loopback-node", "lan_ip": "127.0.0.1", "port": udp_port, "edge": "left"}},
            })
            check("warp_peers_config upsert_peer", st == 200 and not r_up["result"]["isError"], r_up)

            st, _, r_pr = http_call("POST", "/mcp", {
                "jsonrpc": "2.0", "id": 7, "method": "tools/call",
                "params": {"name": "warp_probe_routes", "arguments": {"peer": "loopback-node", "samples": 2, "timeout_ms": 400}},
            })
            probe_data = r_pr["result"]["structuredContent"]
            check("warp_probe_routes real WKM1 UDP ping/pong", st == 200 and probe_data["peers"][0]["optimal_route"] == "lan" and probe_data["peers"][0]["optimal_rtt_ms"] is not None, probe_data)

            st, _, r_ctl = http_call("POST", "/mcp", {"jsonrpc": "2.0", "id": 8, "method": "tools/call", "params": {"name": "warp_control", "arguments": {"action": "lock_to_current"}}})
            check("warp_control lock_to_current", st == 200 and r_ctl["result"]["structuredContent"]["status"]["locked_to_current"] is True, r_ctl)

            st, _, r_sw_blk = http_call("POST", "/mcp", {"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "warp_switch_target", "arguments": {"target": "loopback-node"}}})
            check("warp_switch_target blocked while locked_to_current", st == 200 and r_sw_blk["result"]["isError"] is True, r_sw_blk)

            http_call("POST", "/mcp", {"jsonrpc": "2.0", "id": 10, "method": "tools/call", "params": {"name": "warp_control", "arguments": {"action": "unlock_screen_edge"}}})
            st, _, r_sw = http_call("POST", "/mcp", {"jsonrpc": "2.0", "id": 11, "method": "tools/call", "params": {"name": "warp_switch_target", "arguments": {"target": "loopback-node"}}})
            check("warp_switch_target -> loopback-node", st == 200 and not r_sw["result"]["isError"], r_sw)

            st, _, r_clip = http_call("POST", "/mcp", {"jsonrpc": "2.0", "id": 12, "method": "tools/call", "params": {"name": "warp_clipboard", "arguments": {"action": "push_to_peer", "peer": "loopback-node", "text": "hello-warp"}}})
            check("warp_clipboard push_to_peer", st == 200 and not r_clip["result"]["isError"], r_clip)

            st, _, r_inj1 = http_call("POST", "/mcp", {"jsonrpc": "2.0", "id": 13, "method": "tools/call", "params": {"name": "warp_send_input", "arguments": {"target": "loopback-node", "action": "key_chord", "keys": ["ctrl", "c"], "confirm": True}}})
            check("warp_send_input blocked by default", st == 200 and r_inj1["result"]["isError"] is True and r_inj1["result"]["structuredContent"]["error"] == "input_injection_disabled", r_inj1)

            http_call("POST", "/mcp", {"jsonrpc": "2.0", "id": 14, "method": "tools/call", "params": {"name": "warp_preferences", "arguments": {"action": "set", "agent_allow_input_injection": True}}})
            st, _, r_inj3 = http_call("POST", "/mcp", {"jsonrpc": "2.0", "id": 16, "method": "tools/call", "params": {"name": "warp_send_input", "arguments": {"target": "loopback-node", "action": "key_chord", "keys": ["ctrl", "c"], "confirm": True}}})
            check("warp_send_input succeeds when opted in + confirm=true", st == 200 and r_inj3["result"]["isError"] is False, r_inj3)

            # 6. Pillar 2 (Displays): status, set_nits (preset + clamp), displays_off
            st, _, r_ds = http_call("POST", "/mcp", {"jsonrpc": "2.0", "id": 20, "method": "tools/call", "params": {"name": "warp_display_status", "arguments": {}}})
            check("warp_display_status", st == 200 and r_ds["result"]["structuredContent"]["target_nits"] == 240.0, r_ds)
            st, _, r_dn = http_call("POST", "/mcp", {"jsonrpc": "2.0", "id": 21, "method": "tools/call", "params": {"name": "warp_display_set_nits", "arguments": {"preset": "night"}}})
            check("warp_display_set_nits preset=night (90 nits)", st == 200 and r_dn["result"]["structuredContent"]["target_nits"] == 90.0, r_dn)
            st, _, r_doff = http_call("POST", "/mcp", {"jsonrpc": "2.0", "id": 22, "method": "tools/call", "params": {"name": "warp_displays_off", "arguments": {"action": "off", "keep_awake": True}}})
            check("warp_displays_off keep_awake=true", st == 200 and r_doff["result"]["structuredContent"]["off"] is True, r_doff)

            # 7. Pillar 3 (Sound): Sonos UPnP status, volume ceiling cap, mode
            st, _, r_as = http_call("POST", "/mcp", {"jsonrpc": "2.0", "id": 23, "method": "tools/call", "params": {"name": "warp_audio_status", "arguments": {}}})
            check("warp_audio_status (mock Sonos UPnP)", st == 200 and r_as["result"]["structuredContent"]["online"] is True and r_as["result"]["structuredContent"]["volume"] == 24, r_as)
            st, _, r_av = http_call("POST", "/mcp", {"jsonrpc": "2.0", "id": 24, "method": "tools/call", "params": {"name": "warp_audio_volume", "arguments": {"volume": 85, "muted": False}}})
            check("warp_audio_volume enforces agent_max_volume=40", st == 200 and r_av["result"]["structuredContent"]["volume"] == 40 and sonos_state["vol"] == 40, r_av)
            st, _, r_am = http_call("POST", "/mcp", {"jsonrpc": "2.0", "id": 25, "method": "tools/call", "params": {"name": "warp_audio_mode", "arguments": {"night_mode": True, "eq_preset": "night"}}})
            check("warp_audio_mode night_mode + eq_preset=night", st == 200 and not r_am["result"]["isError"] and sonos_state["night"] == 1, r_am)

            # 8. Pillar 4 (Room Lights, Safety-Locked Plugs & Atomic Whole-Room Scenes)
            st, _, r_rl = http_call("POST", "/mcp", {"jsonrpc": "2.0", "id": 26, "method": "tools/call", "params": {"name": "warp_room_lights", "arguments": {"action": "preset", "preset": "cozy"}}})
            check("warp_room_lights preset=cozy", st == 200 and not r_rl["result"]["isError"], r_rl)
            st, _, r_pl_blk = http_call("POST", "/mcp", {"jsonrpc": "2.0", "id": 27, "method": "tools/call", "params": {"name": "warp_room_plugs", "arguments": {"action": "off", "entity_id": "switch.ups_plug"}}})
            check("warp_room_plugs blocks power-off on safety-locked plug", st == 200 and r_pl_blk["result"]["isError"] is True and r_pl_blk["result"]["structuredContent"]["error"] == "safety_lock_blocked", r_pl_blk)
            st, _, r_pl_ok = http_call("POST", "/mcp", {"jsonrpc": "2.0", "id": 28, "method": "tools/call", "params": {"name": "warp_room_plugs", "arguments": {"action": "off", "entity_id": "switch.strip_plug"}}})
            check("warp_room_plugs allows power-off on unlocked plug", st == 200 and not r_pl_ok["result"]["isError"], r_pl_ok)
            st, _, r_sc_list = http_call("POST", "/mcp", {"jsonrpc": "2.0", "id": 29, "method": "tools/call", "params": {"name": "warp_room_scene", "arguments": {"action": "list"}}})
            check("warp_room_scene list == 3 scenes", st == 200 and len(r_sc_list["result"]["structuredContent"]["scenes"]) == 3, r_sc_list)
            st, _, r_sc_sleep = http_call("POST", "/mcp", {"jsonrpc": "2.0", "id": 30, "method": "tools/call", "params": {"name": "warp_scene_apply", "arguments": {"scene": "sleep"}}})
            sc_data = r_sc_sleep["result"]["structuredContent"]
            check("warp_scene_apply sleep coordinates Displays+Sound+Room & preserves locked plug", st == 200 and sc_data["display_ok"] and sc_data["audio_ok"] and sc_data["room_ok"] and sonos_state["mute"] == 1 and not any(p == "/api/services/switch/turn_off" and b.get("entity_id") == "switch.ups_plug" for p, b in ha_calls), (sc_data, ha_calls))

            # 9. Resources & Prompts read
            st, _, r_cfg = http_call("POST", "/mcp", {"jsonrpc": "2.0", "id": 31, "method": "resources/read", "params": {"uri": "warpkm://config"}})
            check("resources/read warpkm://config redacted", st == 200 and "***REDACTED***" in r_cfg["result"]["contents"][0]["text"], r_cfg)
            st, _, p_get = http_call("POST", "/mcp", {"jsonrpc": "2.0", "id": 32, "method": "prompts/get", "params": {"name": "optimize-kvm-routing"}})
            check("prompts/get optimize-kvm-routing", st == 200 and len(p_get["result"]["messages"]) == 1, p_get)

            # 10. Kill switch agent_mcp_enabled=false -> 503
            http_call("POST", "/mcp", {"jsonrpc": "2.0", "id": 33, "method": "tools/call", "params": {"name": "warp_preferences", "arguments": {"action": "set", "agent_mcp_enabled": False}}})
            st, _, err_off = http_call("GET", "/api/v1/status")
            check("agent_mcp_enabled=false kill switch -> 503", st == 503 and err_off.get("error") == "agent_mcp_disabled", (st, err_off))

            udp_stop.set()
            udp_sock.close()
            sonos_srv.shutdown()
            sonos_srv.server_close()
            ha_srv.shutdown()
            ha_srv.server_close()
            srv.shutdown()
            srv.server_close()
            print("ALL 4-PILLAR SELF-TESTS PASSED (isolated temp config, zero mutation to user config).")
            return 0
        finally:
            for k, orig in (
                ("WARPKM_CONFIG_PATH", orig_cfg_env),
                ("WARP_CONFIG_PATH", orig_warp_cfg_env),
                ("WARPKM_MCP_TOKEN", orig_tok_env),
                ("WARP_MCP_TOKEN", orig_warp_tok_env),
                ("WARP_IGNORE_HOST_PREFS", orig_ignore_env),
                ("HA_URL", orig_ha_url),
                ("HA_TOKEN", orig_ha_tok),
            ):
                if orig is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = orig


def main() -> None:
    parser = argparse.ArgumentParser(description="WARP Universal Zero-Dependency MCP Server (Stdio & Streamable HTTP)")
    parser.add_argument("--http", action="store_true", help="Run Streamable HTTP MCP + REST v1 + OpenAPI 3.1 + SSE server")
    parser.add_argument("--host", default=os.environ.get("WARP_MCP_HOST") or os.environ.get("WARPKM_MCP_HOST") or "127.0.0.1", help="HTTP bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=resolve_mcp_port(), help="HTTP bind port (default: 18433 / WARP_MCP_PORT)")
    parser.add_argument("--print-config", choices=["http", "stdio", "claude", "cursor", "antigravity", "codex", "vscode"])
    parser.add_argument("--self-test", action="store_true", help="Run isolated end-to-end self-test suite")
    args = parser.parse_args()

    if args.print_config:
        print_client_config(args.print_config)
        return
    if args.self_test:
        sys.exit(run_self_test())
    if args.http:
        sys.exit(serve_http(args.host, args.port))
    sys.exit(serve_stdio())


if __name__ == "__main__":
    main()
