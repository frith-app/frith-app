"""Shiel's version, read from the VERSION file at the repo root.

VERSION is the one place the version is written; scripts/set_version.py copies it into the
desktop app's package.json, tauri.conf.json and Cargo.toml. Releases are tagged v<VERSION>.
"""
import os

_HERE = os.path.dirname(os.path.realpath(__file__))


def _read():
    try:
        with open(os.path.join(_HERE, "VERSION"), encoding="utf-8") as f:
            v = f.read().strip()
        return v or "0.0.0-dev"
    except OSError:
        return "0.0.0-dev"


__version__ = _read()
