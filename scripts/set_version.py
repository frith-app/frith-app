#!/usr/bin/env python3
"""Set or check Frith's version everywhere it is written.

    python3 scripts/set_version.py 0.1.0-beta.2   # write VERSION and every copy
    python3 scripts/set_version.py --check        # exit 1 if any copy differs from VERSION
    python3 scripts/set_version.py --check v0.1.0-beta.1   # ...and VERSION must equal this tag

VERSION is the source of truth. Copies: desktop/package.json, desktop/package-lock.json (root
package), desktop/src-tauri/tauri.conf.json, desktop/src-tauri/Cargo.toml and Cargo.lock. The
Windows MSI (WiX) only takes numeric versions, so tauri.conf.json also gets
bundle.windows.wix.version = MAJOR.MINOR.PATCH.BUILD, where BUILD encodes the pre-release:
alpha.N -> N, beta.N -> 100+N, rc.N -> 200+N, final -> 300.
"""
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SEMVER = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:-(alpha|beta|rc)\.(\d+))?$")
DESKTOP = os.path.join(ROOT, "desktop")
TAURI = os.path.join(DESKTOP, "src-tauri")


def wix_version(v):
    m = SEMVER.match(v)
    if not m:
        raise ValueError(f"{v!r} is not MAJOR.MINOR.PATCH[-alpha|beta|rc.N]")
    major, minor, patch, pre, n = m.groups()
    build = 300 if not pre else {"alpha": 0, "beta": 100, "rc": 200}[pre] + int(n)
    if int(n or 0) >= 100:
        raise ValueError("pre-release number must be below 100")
    return f"{major}.{minor}.{patch}.{build}"


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def _write(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def current():
    return _read(os.path.join(ROOT, "VERSION")).strip()


def copies():
    """{label: version found} for every copy of the version."""
    out = {}
    pkg = json.loads(_read(os.path.join(DESKTOP, "package.json")))
    out["desktop/package.json"] = pkg.get("version")
    lock_path = os.path.join(DESKTOP, "package-lock.json")
    if os.path.exists(lock_path):
        lock = json.loads(_read(lock_path))
        out["desktop/package-lock.json"] = lock.get("version")
        out["desktop/package-lock.json packages[\"\"]"] = (lock.get("packages", {}).get("") or {}).get("version")
    conf = json.loads(_read(os.path.join(TAURI, "tauri.conf.json")))
    out["tauri.conf.json"] = conf.get("version")
    out["tauri.conf.json wix"] = (((conf.get("bundle") or {}).get("windows") or {}).get("wix") or {}).get("version")
    m = re.search(r'^\[package\][^\[]*?^version\s*=\s*"([^"]+)"', _read(os.path.join(TAURI, "Cargo.toml")), re.M | re.S)
    out["Cargo.toml"] = m and m.group(1)
    m = re.search(r'name = "frith-desktop"\nversion = "([^"]+)"', _read(os.path.join(TAURI, "Cargo.lock")))
    out["Cargo.lock"] = m and m.group(1)
    return out


def expected(v):
    exp = {k: v for k in copies()}
    exp["tauri.conf.json wix"] = wix_version(v)
    return exp


def set_version(v):
    wix = wix_version(v)
    _write(os.path.join(ROOT, "VERSION"), v + "\n")

    p = os.path.join(DESKTOP, "package.json")
    pkg = json.loads(_read(p))
    pkg["version"] = v
    _write(p, json.dumps(pkg, indent=2, ensure_ascii=False) + "\n")

    p = os.path.join(DESKTOP, "package-lock.json")
    if os.path.exists(p):
        lock = json.loads(_read(p))
        lock["version"] = v
        if "" in lock.get("packages", {}):
            lock["packages"][""]["version"] = v
        _write(p, json.dumps(lock, indent=2, ensure_ascii=False) + "\n")

    p = os.path.join(TAURI, "tauri.conf.json")
    conf = json.loads(_read(p))
    conf["version"] = v
    conf.setdefault("bundle", {}).setdefault("windows", {}).setdefault("wix", {})["version"] = wix
    _write(p, json.dumps(conf, indent=2, ensure_ascii=False) + "\n")

    p = os.path.join(TAURI, "Cargo.toml")
    text = _read(p)
    text = re.sub(r'(^\[package\][^\[]*?^version\s*=\s*")[^"]+(")', lambda m: m.group(1) + v + m.group(2), text, count=1, flags=re.M | re.S)
    _write(p, text)

    p = os.path.join(TAURI, "Cargo.lock")
    text = _read(p)
    text = re.sub(r'(name = "frith-desktop"\nversion = ")[^"]+(")', lambda m: m.group(1) + v + m.group(2), text, count=1)
    _write(p, text)


def check(tag=None):
    v = current()
    bad = [f"{k}: {got!r} (want {want!r})" for (k, got), want in zip(copies().items(), expected(v).values()) if got != want]
    if tag is not None and tag.lstrip("v") != v:
        bad.append(f"tag {tag!r} does not match VERSION {v!r}")
    for line in bad:
        print("version mismatch:", line, file=sys.stderr)
    return not bad


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    if argv[0] == "--check":
        ok = check(argv[1] if len(argv) > 1 else None)
        if ok:
            print(current())
        return 0 if ok else 1
    v = argv[0].lstrip("v")
    set_version(v)
    print(f"Frith {v} (MSI {wix_version(v)})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
