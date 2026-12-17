#!/usr/bin/env python3
"""
warp_mcp.py — Canonical WARP v1.0.0 MCP entrypoint (thin alias delegating to warpkm_mcp.py).

Both `mcp/warp_mcp.py` and `mcp/warpkm_mcp.py` expose the identical 20-tool, 4-pillar
(Inputs · Displays · Sound · Room Lights & Plugs) MCP server over Stdio & Streamable HTTP.
"""
from __future__ import annotations

import sys
from pathlib import Path

_THIS_DIR = str(Path(__file__).resolve().parent)
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

from warpkm_mcp import *  # noqa: F401,F403
from warpkm_mcp import main

if __name__ == "__main__":
    main()
