#!/usr/bin/env python3
"""Shiel Desktop runtime/size regression check.

Collects:
  * Rust release benchmarks (desktop/src-tauri/tests/runtime_bench.rs): gateway boot,
    200-chat FTS5 search p50/p95, setup wizard pre-warm -> ready, /api/setup/state proxy overhead
  * hwprobe.probe_machine() latency (cold = first call in a fresh process, warm = median)
  * setup_server.py time-to-ready and idle RSS
  * release binary / .app / .dmg / .deb sizes when they exist
  * optional (--with-app): idle RSS of the shiel-desktop binary itself (needs a display)

and compares them with ceilings in scripts/bench_baseline.json (per platform, falling back
to "default"). Exits 1 if any metric is over its ceiling.

  python3 scripts/bench_desktop.py                 # measure + check
  python3 scripts/bench_desktop.py --skip-rust     # Python-side numbers only (fast)
  python3 scripts/bench_desktop.py --json out.json # also write the report
  python3 scripts/bench_desktop.py --write-baseline  # set ceilings = measured x headroom

Stdlib only.
"""
import argparse
import json
import os
import platform
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TAURI = os.path.join(ROOT, "desktop", "src-tauri")
BASELINE = os.path.join(ROOT, "scripts", "bench_baseline.json")

# Headroom used by --write-baseline: timings are noisy and CI runners are slower than a dev
# Mac, sizes are stable.
HEADROOM = {"ms": 3.0, "bytes": 1.08, "kb": 1.5}


def plat():
    s = platform.system()
    return {"Darwin": "macos", "Linux": "linux", "Windows": "windows"}.get(s, s.lower())


def unit_of(metric):
    if metric.endswith("_bytes"):
        return "bytes"
    if metric.endswith("_kb"):
        return "kb"
    return "ms"


def find_cargo():
    c = shutil.which("cargo")
    if c:
        return c
    try:
        out = subprocess.run(["rustup", "which", "cargo"], capture_output=True, text=True, timeout=10)
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def rust_benches(results):
    cargo = find_cargo()
    if not cargo:
        print("! cargo not found; skipping Rust benchmarks", file=sys.stderr)
        return
    env = dict(os.environ)
    env["PATH"] = os.path.dirname(cargo) + os.pathsep + env.get("PATH", "")
    cmd = [cargo, "test", "--release", "--test", "runtime_bench", "--",
           "--ignored", "--nocapture", "--test-threads", "1"]
    p = subprocess.run(cmd, cwd=TAURI, capture_output=True, text=True, env=env)
    found = 0
    for line in (p.stdout + p.stderr).splitlines():
        i = line.find("BENCH_JSON ")
        if i >= 0:
            results.update(json.loads(line[i + len("BENCH_JSON "):])["values"])
            found += 1
    if p.returncode != 0 or found == 0:
        sys.stderr.write((p.stdout + p.stderr)[-4000:])
        raise SystemExit("Rust benchmarks failed")


HWPROBE_SNIPPET = r"""
import json, sys, time
sys.path.insert(0, sys.argv[1])
import hwprobe
t = time.perf_counter(); hwprobe.probe_machine(); cold = time.perf_counter() - t
warm = []
for _ in range(int(sys.argv[2])):
    t = time.perf_counter(); hwprobe.probe_machine(); warm.append(time.perf_counter() - t)
print(json.dumps({"cold": cold * 1000, "warm": [w * 1000 for w in warm]}))
"""


def hwprobe_bench(results, procs=3, warm=5):
    colds, warms = [], []
    for i in range(procs):
        p = subprocess.run([sys.executable, "-I", "-c", HWPROBE_SNIPPET, ROOT, str(warm if i == 0 else 0)],
                           capture_output=True, text=True, timeout=60)
        if p.returncode != 0:
            raise SystemExit("hwprobe benchmark failed:\n" + p.stderr[-2000:])
        d = json.loads(p.stdout.strip().splitlines()[-1])
        colds.append(d["cold"])
        warms.extend(d["warm"])
    results["hwprobe_cold_ms_median"] = statistics.median(colds)
    results["hwprobe_warm_ms_median"] = statistics.median(warms)


def rss_kb(pid):
    if plat() == "linux":
        try:
            with open(f"/proc/{pid}/status") as f:
                for line in f:
                    if line.startswith("VmRSS:"):
                        return int(line.split()[1])
        except OSError:
            return None
    if plat() == "windows":
        return None
    p = subprocess.run(["ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True)
    try:
        return int(p.stdout.strip())
    except ValueError:
        return None


def setup_server_bench(results, runs=3):
    ready, rss = [], []
    for _ in range(runs):
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, SHIEL_APP_DIR=ROOT, HOME=os.environ.get("HOME", tmp))
            t0 = time.perf_counter()
            p = subprocess.Popen([sys.executable, "-I", os.path.join(ROOT, "setup_server.py"),
                                  "--listen", "127.0.0.1", "--port", "0", "--json-ready"],
                                 cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
            try:
                line = p.stdout.readline()
                ready.append((time.perf_counter() - t0) * 1000)
                json.loads(line)  # sanity: the ready line is JSON
                time.sleep(1.5)  # let the background hardware probe finish, then sit idle
                r = rss_kb(p.pid)
                if r:
                    rss.append(r)
            finally:
                p.terminate()
                try:
                    p.wait(5)
                except subprocess.TimeoutExpired:
                    p.kill()
    results["setup_server_ready_ms_median"] = statistics.median(ready)
    if rss:
        results["setup_server_idle_rss_kb"] = statistics.median(rss)


def file_size(path):
    if os.path.isfile(path):
        return os.path.getsize(path)
    if os.path.isdir(path):
        total = 0
        for dp, _, files in os.walk(path):
            for f in files:
                fp = os.path.join(dp, f)
                if not os.path.islink(fp):
                    total += os.path.getsize(fp)
        return total
    return None


def size_bench(results):
    rel = os.path.join(TAURI, "target", "release")
    exe = "shiel-desktop.exe" if plat() == "windows" else "shiel-desktop"
    bundle = os.path.join(rel, "bundle")
    # Measure the binary that ships. `cargo test --release` (run above) relinks
    # target/release/shiel-desktop without stripping, so prefer the bundled copy.
    shipped = [os.path.join(bundle, "macos", "Shiel.app", "Contents", "MacOS", exe)]
    deb_root = os.path.join(bundle, "deb")
    if os.path.isdir(deb_root):
        for name in sorted(os.listdir(deb_root)):
            shipped.append(os.path.join(deb_root, name, "data", "usr", "bin", exe))
    if plat() == "windows":
        shipped.append(os.path.join(rel, exe))  # MSVC keeps symbols in the .pdb
    for cand in shipped:
        s = file_size(cand)
        if s:
            results["binary_bytes"] = s
            break
    patterns = {"app_bundle_bytes": ("macos", r"\.app$"), "dmg_bytes": ("dmg", r"\.dmg$"),
                "deb_bytes": ("deb", r"\.deb$"), "msi_bytes": ("msi", r"\.msi$")}
    for metric, (sub, rx) in patterns.items():
        d = os.path.join(bundle, sub)
        if os.path.isdir(d):
            for name in sorted(os.listdir(d)):
                if re.search(rx, name):
                    results[metric] = file_size(os.path.join(d, name))
                    break


def app_rss_bench(results, settle=5.0):
    rel = os.path.join(TAURI, "target", "release")
    exe = os.path.join(rel, "shiel-desktop.exe" if plat() == "windows" else "shiel-desktop")
    if not os.path.isfile(exe):
        print("! no release binary; skipping app RSS", file=sys.stderr)
        return
    with tempfile.TemporaryDirectory() as home:
        env = dict(os.environ, SHIEL_DESKTOP_NO_PREWARM="1", HOME=home)
        p = subprocess.Popen([exe], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            time.sleep(settle)
            if p.poll() is not None:
                print("! shiel-desktop exited early (no display?); skipping app RSS", file=sys.stderr)
                return
            r = rss_kb(p.pid)
            if r:
                results["desktop_idle_rss_kb"] = r
        finally:
            p.terminate()
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                p.kill()


def load_baseline():
    try:
        with open(BASELINE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def ceilings_for(baseline, key):
    merged = dict(baseline.get("default", {}))
    merged.update(baseline.get(key, {}))
    return merged


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--skip-rust", action="store_true")
    ap.add_argument("--with-app", action="store_true", help="also launch the release app to read idle RSS")
    ap.add_argument("--json", help="write the report here")
    ap.add_argument("--write-baseline", action="store_true")
    ap.add_argument("--platform", default=plat(), help="baseline section to use (default: this OS)")
    a = ap.parse_args(argv)

    results = {}
    if not a.skip_rust:
        rust_benches(results)
    hwprobe_bench(results)
    setup_server_bench(results)
    size_bench(results)
    if a.with_app:
        app_rss_bench(results)

    baseline = load_baseline()
    if a.write_baseline:
        sect = baseline.setdefault(a.platform, {})
        for k, v in sorted(results.items()):
            sect[k] = round(v * HEADROOM[unit_of(k)], 3 if unit_of(k) == "ms" else 0)
        with open(BASELINE, "w") as f:
            json.dump(baseline, f, indent=2, sort_keys=True)
            f.write("\n")
        print(f"wrote {a.platform} ceilings to {os.path.relpath(BASELINE, ROOT)}")

    ceil = ceilings_for(baseline, a.platform)
    failed = []
    print(f"{'metric':38} {'value':>14} {'ceiling':>14}")
    for k in sorted(results):
        v = results[k]
        c = ceil.get(k)
        bad = c is not None and v > c
        if bad:
            failed.append(k)
        fmt = (lambda x: f"{x:,.0f}") if unit_of(k) != "ms" else (lambda x: f"{x:.3f}")
        print(f"{k:38} {fmt(v):>14} {fmt(c) if c is not None else '-':>14} {'REGRESSION' if bad else ''}")

    report = {"platform": a.platform, "results": results, "ceilings": ceil, "failed": failed}
    if a.json:
        with open(a.json, "w") as f:
            json.dump(report, f, indent=2, sort_keys=True)
    if failed and not a.write_baseline:
        print(f"\n{len(failed)} metric(s) over ceiling: {', '.join(failed)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
