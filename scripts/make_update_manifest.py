#!/usr/bin/env python3
"""Write the Tauri updater manifest (latest.json) from the signed installers in a release folder.

    python3 scripts/make_update_manifest.py --dist dist --tag v1.2.3 --repo owner/name [--notes notes.md]

Looks for these files in --dist, each with a sibling <file>.sig written by `tauri build` when
TAURI_SIGNING_PRIVATE_KEY is set, and lists only the platforms that have both:

    Shiel_<version>_aarch64.app.tar.gz   darwin-aarch64
    Shiel_<version>_x64.app.tar.gz       darwin-x86_64
    Shiel_<version>_x64-setup.exe        windows-x86_64   (NSIS)
    Shiel_<version>_amd64.AppImage       linux-x86_64

Exit 0 and no file when nothing is signed (the release then ships without an update manifest).
Standard library only. The manifest carries no install ID and no tracking fields.
"""
import argparse
import datetime
import json
import os
import re
import sys

PLATFORMS = (
    ("darwin-aarch64", re.compile(r"_aarch64\.app\.tar\.gz$")),
    ("darwin-x86_64", re.compile(r"_x64\.app\.tar\.gz$")),
    ("windows-x86_64", re.compile(r"_x64-setup\.exe$")),
    ("linux-x86_64", re.compile(r"_amd64\.AppImage$")),
)
NOTES_MAX = 4000


def build(dist, tag, repo, notes="", now=None):
    """Return the manifest dict, or None when no platform has a signature."""
    platforms = {}
    names = sorted(os.listdir(dist))
    for key, pat in PLATFORMS:
        for name in names:
            sig_path = os.path.join(dist, name + ".sig")
            if pat.search(name) and os.path.isfile(sig_path):
                with open(sig_path, encoding="utf-8") as f:
                    signature = f.read().strip()
                if signature:
                    platforms[key] = {
                        "signature": signature,
                        "url": f"https://github.com/{repo}/releases/download/{tag}/{name}",
                    }
                break
    if not platforms:
        return None
    when = now or datetime.datetime.now(datetime.timezone.utc)
    return {
        "version": tag.lstrip("v"),
        "notes": notes.strip()[:NOTES_MAX],
        "pub_date": when.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "platforms": platforms,
    }


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dist", required=True)
    ap.add_argument("--tag", required=True)
    ap.add_argument("--repo", required=True)
    ap.add_argument("--notes", default="")
    args = ap.parse_args(argv)
    notes = ""
    if args.notes and os.path.isfile(args.notes):
        with open(args.notes, encoding="utf-8") as f:
            notes = f.read()
    manifest = build(args.dist, args.tag, args.repo, notes)
    if manifest is None:
        print("no signed installers in", args.dist, "- not writing latest.json", file=sys.stderr)
        return 0
    out = os.path.join(args.dist, "latest.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)
        f.write("\n")
    print("wrote", out, "for", ", ".join(manifest["platforms"]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
