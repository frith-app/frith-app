"""Privacy-respecting usage counts: payload builders and a local queue. Nothing here sends anything.

Status: built, tested and NOT wired in. Founder decision 4 (approve the anonymous count and the
opt-in diagnostics) is pending, and no collector or privacy policy exists yet. This module has no
network code at all (a test asserts it never imports urllib, http.client, socket or requests); the
only sender is NullSender. Design and rollout: docs/superpowers/specs/2026-12-10-diagnostics-design.md.
This is unrelated to ops/telemetry.py, which is the admin dashboard's local database.

Two channels
  (a) Update-check count: the daily update request may carry update_check_params(): version, OS
      family, arch and a RAM bucket. No ID, nothing stored on the machine.
  (b) Opt-in diagnostics: events (install outcome, crash/OOM category, D1/D7/D30 pings) tagged with a
      random install ID, appended to a local queue the user can read and delete.

Config keys (webui.json, nested object; defaults all off)
  {"diagnostics": {"update_check_count": false, "opt_in": false}}
  diagnostics.update_check_count  add the four count fields to the update check
  diagnostics.opt_in              record diagnostics events in the local queue
  SHIEL_NO_DIAGNOSTICS=1          environment kill switch; overrides both keys and turns everything off

On disk (folder `diagnostics/` inside the config dir, created 0700; files 0600 where the OS has modes)
  install-id     one line: a UUID4. Created on first use by an opted-in install; rotate() replaces it,
                 delete() removes it. Never created while diagnostics are off.
  queue.jsonl    JSON lines, oldest first, one event per line, capped at max_bytes (oldest dropped):
                 {"v": 1, "event": "crash:server", "id": "<uuid4>", "day": "2026-12-10",
                  "app": "0.1.0", "os": "macos", "arch": "arm64", "ram": "16-31", "channel": "desktop"}
  Event names: install_ok, install_failed:<cat>, crash:<cat>, oom, ping_d1, ping_d7, ping_d30.
  Every value is checked against an allow-list; free text, paths, emails and names are rejected.

Never collected: prompts, replies, file names or paths, emails, user or host names, IP addresses,
model inputs, error messages or any other free text.

Standard library only.
"""
import json
import os
import re
import tempfile
import time
import uuid

SCHEMA = 1
ENV_KILL = "SHIEL_NO_DIAGNOSTICS"
DEFAULT_MAX_BYTES = 64 * 1024

OS_FAMILIES = ("macos", "windows", "linux")
ARCHES = ("arm64", "x86_64")
CHANNELS = ("desktop", "script")
RAM_TIERS = ("<8", "8-15", "16-31", "32-63", "64+")
INSTALL_FAILED_CATEGORIES = ("download", "disk_space", "permission", "network", "runtime", "model", "unknown")
CRASH_CATEGORIES = ("server", "desktop", "engine", "installer", "unknown")
PLAIN_KINDS = ("install_ok", "oom", "ping_d1", "ping_d7", "ping_d30")
_CATEGORIZED = {"install_failed": INSTALL_FAILED_CATEGORIES, "crash": CRASH_CATEGORIES}
_VERSION = re.compile(r"^\d{1,4}\.\d{1,4}\.\d{1,4}(-[0-9A-Za-z]{1,12}(\.\d{1,4})?)?$")
_UUID4 = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_GB = 1024 ** 3


class DiagnosticsError(ValueError):
    """A value is not on the allow-list (nothing is ever sent or stored when this is raised)."""


class DiagnosticsSettings:
    def __init__(self, update_check_count=False, opt_in=False, killed=False):
        self.killed = bool(killed)
        self.update_check_count = bool(update_check_count) and not self.killed
        self.opt_in = bool(opt_in) and not self.killed

    def __repr__(self):
        return f"DiagnosticsSettings(update_check_count={self.update_check_count}, opt_in={self.opt_in}, killed={self.killed})"


def settings(cfg, environ=None):
    """Read the diagnostics keys from a webui.json dict. Off unless a key is exactly true; SHIEL_NO_DIAGNOSTICS wins."""
    environ = os.environ if environ is None else environ
    killed = str(environ.get(ENV_KILL, "")).strip().lower() not in ("", "0", "false", "no")
    d = (cfg or {}).get("diagnostics") if isinstance(cfg, dict) else None
    d = d if isinstance(d, dict) else {}
    return DiagnosticsSettings(d.get("update_check_count") is True, d.get("opt_in") is True, killed)


def ram_tier(ram_bytes):
    """The coarse RAM bucket for a byte count; a bad or missing value is the lowest bucket."""
    try:
        gb = float(ram_bytes) / _GB
    except (TypeError, ValueError):
        return RAM_TIERS[0]
    if gb < 8:
        return "<8"
    if gb < 16:
        return "8-15"
    if gb < 32:
        return "16-31"
    if gb < 64:
        return "32-63"
    return "64+"


def _os_family(v):
    v = str(v or "").lower()
    if v in ("darwin", "mac", "macos"):
        return "macos"
    if v.startswith("win"):
        return "windows"
    return "linux" if v.startswith("linux") else "other"


def _arch(v):
    v = str(v or "").lower()
    if v in ("arm64", "aarch64"):
        return "arm64"
    return "x86_64" if v in ("x86_64", "amd64", "x64") else "other"


def _version(v):
    v = str(v or "").strip().lstrip("v")
    if not _VERSION.match(v):
        raise DiagnosticsError("version is not a plain semantic version")
    return v


def update_check_params(version, os_family, arch, ram_bytes):
    """The only fields the update check may carry (channel a): version, os, arch, ram. No ID. Pure."""
    return {"v": _version(version), "os": _os_family(os_family), "arch": _arch(arch), "ram": ram_tier(ram_bytes)}


def _event_name(kind, category):
    if kind in PLAIN_KINDS:
        if category is not None:
            raise DiagnosticsError(f"{kind} takes no category")
        return kind
    if kind in _CATEGORIZED:
        if category not in _CATEGORIZED[kind]:
            raise DiagnosticsError(f"{kind} category must be one of {', '.join(_CATEGORIZED[kind])}")
        return f"{kind}:{category}"
    raise DiagnosticsError("unknown event type")


def build_event(kind, category=None, *, install_id, version, os_family, arch, ram_bytes, channel, now=None):
    """A validated event dict (channel b). Every field is checked against its allow-list; anything else raises."""
    if not isinstance(install_id, str) or not _UUID4.match(install_id):
        raise DiagnosticsError("install id must be a UUID4")
    if channel not in CHANNELS:
        raise DiagnosticsError("channel must be desktop or script")
    day = time.strftime("%Y-%m-%d", time.gmtime(time.time() if now is None else now))   # day only, never a time
    p = update_check_params(version, os_family, arch, ram_bytes)
    return {"v": SCHEMA, "event": _event_name(kind, category), "id": install_id, "day": day,
            "app": p["v"], "os": p["os"], "arch": p["arch"], "ram": p["ram"], "channel": channel}


def validate_event(ev):
    """Raise unless ev is exactly an event build_event could have made (used before queueing and when reading back)."""
    keys = {"v", "event", "id", "day", "app", "os", "arch", "ram", "channel"}
    if not isinstance(ev, dict) or set(ev) != keys or ev["v"] != SCHEMA:
        raise DiagnosticsError("not an event")
    kind, _, cat = str(ev["event"]).partition(":")
    _event_name(kind, cat or None)
    if not (isinstance(ev["id"], str) and _UUID4.match(ev["id"])) or not (isinstance(ev["day"], str) and _DAY.match(ev["day"])):
        raise DiagnosticsError("bad id or day")
    if (not isinstance(ev["app"], str) or ev["app"] != _version(ev["app"]) or ev["os"] not in OS_FAMILIES + ("other",)
            or ev["arch"] not in ARCHES + ("other",) or ev["ram"] not in RAM_TIERS or ev["channel"] not in CHANNELS):
        raise DiagnosticsError("field off the allow-list")
    return ev


def _private_dir(path):
    os.makedirs(path, mode=0o700, exist_ok=True)


def _write_private(path, text):
    """Write text to path through a 0600 temp file and a rename, so a reader never sees half a file."""
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


class InstallId:
    """The random install ID (channel b only): a UUID4 in <dir>/install-id. Rotatable and deletable."""

    def __init__(self, directory):
        self.path = os.path.join(directory, "install-id")

    def get(self):
        """The stored ID, or None when there is none (or the file is not a UUID4)."""
        try:
            with open(self.path, encoding="utf-8") as f:
                v = f.read().strip()
        except OSError:
            return None
        return v if _UUID4.match(v) else None

    def get_or_create(self):
        v = self.get()
        return v or self.rotate()

    def rotate(self):
        """Replace the ID with a new random one; the old one can no longer be linked to this install."""
        _private_dir(os.path.dirname(self.path))
        v = str(uuid.uuid4())
        _write_private(self.path, v + "\n")
        return v

    def delete(self):
        try:
            os.unlink(self.path)
            return True
        except FileNotFoundError:
            return False


class LocalQueue:
    """The on-disk event queue (queue.jsonl). Appends only while opt-in is on; the user can read and clear it."""

    def __init__(self, path, max_bytes=DEFAULT_MAX_BYTES, enabled=lambda: False):
        self.path, self.max_bytes, self._enabled = path, int(max_bytes), enabled

    def append(self, ev):
        """Queue a validated event. Returns False (and writes nothing) when diagnostics are off."""
        if not self._enabled():
            return False
        line = json.dumps(validate_event(ev), separators=(",", ":"), sort_keys=True) + "\n"
        lines = [json.dumps(e, separators=(",", ":"), sort_keys=True) + "\n" for e in self.read_all()] + [line]
        while len(lines) > 1 and sum(len(x.encode()) for x in lines) > self.max_bytes:
            lines.pop(0)   # drop the oldest
        if len(line.encode()) > self.max_bytes:
            return False
        _private_dir(os.path.dirname(self.path))
        _write_private(self.path, "".join(lines))
        return True

    def read_all(self):
        """Every valid queued event, oldest first ("Show what would be sent"). Unreadable lines are skipped."""
        out = []
        try:
            with open(self.path, encoding="utf-8") as f:
                for raw in f:
                    try:
                        out.append(validate_event(json.loads(raw)))
                    except (ValueError, DiagnosticsError):
                        continue
        except OSError:
            pass
        return out

    def clear(self):
        try:
            os.unlink(self.path)
            return True
        except FileNotFoundError:
            return False


class Sender:
    """What a real sender must do: take a list of validated events and return True when they were delivered."""

    def send(self, events):
        raise NotImplementedError


class NullSender(Sender):
    """The default and, until decision 4, the only sender: records nothing, sends nothing."""

    def send(self, events):
        return False
