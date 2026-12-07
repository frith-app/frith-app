"""Shiel's server-side library: the modules server.py, api_proxy.py and shielctl.py import.

The entry points (server.py, api_proxy.py, setup_server.py, shielctl.py, mlx_engine.py) and the
files the desktop wizard bundles flat (setup_*.py, hwprobe.py, hostos.py, gguf_header.py,
version.py) stay at the repo root, where installers, service units and the desktop app look for
them. Everything else lives here, grouped by what it is for:

  accounts/   sign-in, SSO, per-account API keys, the admin routes
  chat/       chats and notes (store), profiles, compaction, media, web search / fetch
  code/       Code mode: agents, ACP bridge, approvals policy, sandbox, subagents
  image/      Image mode and the model's image skill
  importers/  bring chats, notes, skills and servers in from other apps
  mcp/        MCP servers, skills and plugins per account
  ops/        telemetry, system stats, push notifications, update and uninstall
"""
import os
import sys

# The repo root: where static/, data/, VERSION and the root-level modules (hostos, ...) live.
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:      # entry points run with -I, which leaves the script's folder off sys.path
    sys.path.insert(0, ROOT)
