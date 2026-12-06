"""Hardware and installed-software probe for Frith's setup wizard and `frith doctor`.

Standard library only. Works on macOS (Apple Silicon and Intel), Linux (NVIDIA, AMD, CPU),
and Windows (NVIDIA, Vulkan/AMD, CPU). Every external command has a short timeout and fails
softly so the probe never blocks or crashes when a tool or network service is absent.
"""
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import urllib.error
import urllib.request

import hostos

HERE = os.path.dirname(os.path.abspath(__file__))
CATALOG_PATH = os.path.join(HERE, "catalog.json")


def load_catalog(path=CATALOG_PATH):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _run(args, timeout=3):
    try:
        env = dict(os.environ)
        env["LC_ALL"] = "C"
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout, env=env)
        return p.returncode, (p.stdout or "").strip(), (p.stderr or "").strip()
    except (OSError, subprocess.SubprocessError):
        return -1, "", ""


def _http_json(url, headers=None, timeout=1.5):
    req = urllib.request.Request(url, headers=headers or {})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", errors="replace"))
    except (OSError, ValueError, urllib.error.URLError):
        return None


def _which(name, extra_dirs=None):
    dirs = list(extra_dirs or [])
    home = os.path.expanduser("~")
    if sys.platform != "win32":
        dirs.extend([
            os.path.join(home, ".local", "share", "frith-app", "bin"),
            os.path.join(home, ".local", "bin"),
            *hostos.tool_dirs(),
        ])
    else:
        local_app = os.environ.get("LOCALAPPDATA", os.path.join(home, "AppData", "Local"))
        dirs.extend([
            os.path.join(local_app, "Frith", "bin"),
            os.path.join(local_app, "Frith", "app", "bin"),
        ])
    found = shutil.which(name)
    if found:
        return found
    exts = ("", ".exe", ".cmd", ".bat") if sys.platform == "win32" else ("",)
    for d in dirs:
        for ext in exts:
            cand = os.path.join(d, name + ext)
            if os.path.isfile(cand) and os.access(cand, os.X_OK):
                return cand
    return None


# ------------------------------------------------------------------ parsers (pure, unit-tested)

def parse_nvidia_smi(text):
    """Parse `nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader,nounits`."""
    gpus = []
    for line in (text or "").splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 2:
            continue
        try:
            vram_gb = round(float(parts[1]) / 1024.0, 1)
        except ValueError:
            continue
        gpus.append({
            "vendor": "nvidia",
            "name": parts[0],
            "vram_gb": vram_gb,
            "driver": parts[2] if len(parts) > 2 else "",
        })
    return gpus


def parse_cuda_version(text):
    m = re.search(r"CUDA Version:\s*([\d.]+)", text or "")
    return m.group(1) if m else ""


def parse_ioreg_gpu_info(text):
    """Extract Apple Silicon GPU name and core count from `ioreg -r -d 1 -w 0 -c IOAccelerator`."""
    for block in re.split(r"\n(?=\+-o )", text or ""):
        model = re.search(r'"model"\s*=\s*"([^"]+)"', block)
        cores = re.search(r'"gpu-core-count"\s*=\s*(\d+)', block)
        if model or cores:
            return {
                "vendor": "apple",
                "name": model.group(1) if model else "Apple GPU",
                "cores": int(cores.group(1)) if cores else None,
            }
    return None


def parse_amd_rocm_version(text):
    m = re.search(r"(\d+\.\d+(?:\.\d+)?)", text or "")
    return m.group(1) if m else ""


def parse_vulkaninfo(text):
    """Parse `vulkaninfo --summary` for discrete GPU names."""
    devices = []
    cur = {}
    for line in (text or "").splitlines():
        m_name = re.search(r"deviceName\s*=\s*(.+)$", line)
        m_type = re.search(r"deviceType\s*=\s*(\S+)", line)
        if m_name:
            cur["name"] = m_name.group(1).strip()
        if m_type:
            cur["type"] = m_type.group(1).strip()
            if cur.get("name"):
                devices.append(cur)
                cur = {}
    return devices


def parse_ollama_tags(payload):
    """Parse Ollama `/api/tags` JSON into [{tag, gb}]."""
    out = []
    for m in (payload or {}).get("models") or []:
        if not isinstance(m, dict) or not isinstance(m.get("name"), str):
            continue
        size = m.get("size") or 0
        out.append({"tag": m["name"], "gb": round(size / (1024 ** 3), 1)})
    return out


def parse_node_version(text):
    m = re.search(r"v?(\d+)\.(\d+)\.(\d+)", text or "")
    if not m:
        return None
    major, minor, patch = int(m.group(1)), int(m.group(2)), int(m.group(3))
    return {"version": f"{major}.{minor}.{patch}", "major": major, "ok": major >= 20}


def parse_tailscale_status(payload):
    if not isinstance(payload, dict):
        return {"installed": False, "logged_in": False, "dns_name": ""}
    state = payload.get("BackendState") or ""
    self_node = payload.get("Self") or {}
    dns = (self_node.get("DNSName") or "").rstrip(".")
    return {
        "installed": True,
        "logged_in": state == "Running" and bool(dns),
        "state": state,
        "dns_name": dns,
    }


def parse_drawthings_version(text):
    m = re.search(r"(\d+\.\d+(?:\.\d+)?)", text or "")
    return m.group(1) if m else ""


def parse_meminfo_total_gb(text):
    m = re.search(r"^MemTotal:\s+(\d+)\s+kB", text or "", re.M)
    return round(int(m.group(1)) / (1024 * 1024), 1) if m else 0.0


def parse_windows_wmi_gpus(text):
    """Parse PowerShell `Get-CimInstance Win32_VideoController | ConvertTo-Json` output."""
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        return []
    if isinstance(data, dict):
        data = [data]
    gpus = []
    for item in data or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("Name") or "").strip()
        ram = int(item.get("AdapterRAM") or 0)
        if not name:
            continue
        low = name.lower()
        vendor = "nvidia" if "nvidia" in low else "amd" if ("amd" in low or "radeon" in low) else "intel" if "intel" in low else "other"
        gpus.append({"vendor": vendor, "name": name, "vram_gb": round(ram / (1024 ** 3), 1)})
    return gpus


# ------------------------------------------------------------------ live system probes

def _lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def _disk_free(path=None):
    target = path or os.path.expanduser("~")
    if not os.path.exists(target):
        target = os.path.sep
    try:
        usage = shutil.disk_usage(target)
        free_gb = round(usage.free / (1024 ** 3), 1)
    except OSError:
        free_gb = 0.0
    label = target
    if sys.platform == "darwin":
        label = "Macintosh HD"
        try:
            for n in os.listdir("/Volumes"):
                p = os.path.join("/Volumes", n)
                if os.path.islink(p) and os.path.realpath(p) == "/":
                    label = n
                    break
        except OSError:
            pass
    elif sys.platform == "win32":
        label = os.path.splitdrive(os.path.abspath(target))[0] or "C:"
    else:
        label = "/home" if target.startswith("/home") else "/"
    return free_gb, label


def _os_and_cpu():
    arch = platform.machine().lower()
    if arch in ("x86_64", "amd64"):
        arch_norm = "x64"
    elif arch in ("arm64", "aarch64"):
        arch_norm = "arm64"
    else:
        arch_norm = arch

    cores = os.cpu_count() or 1
    cpu = platform.processor() or platform.machine()
    host = socket.gethostname().split(".")[0] or "localhost"

    if sys.platform == "darwin":
        os_kind = "mac"
        ver = platform.mac_ver()[0] or ""
        os_name = f"macOS {ver}".strip()
        _, brand, _ = _run(["sysctl", "-n", "machdep.cpu.brand_string"])
        if brand:
            cpu = brand
        _, mem_s, _ = _run(["sysctl", "-n", "hw.memsize"])
        ram_gb = round(int(mem_s) / (1024 ** 3), 1) if mem_s.isdigit() else 16.0
    elif sys.platform == "win32":
        os_kind = "windows"
        os_name = f"Windows {platform.release()}"
        rc, out, _ = _run([
            "powershell", "-NoProfile", "-Command",
            "(Get-CimInstance Win32_Processor | Select-Object -First 1 -ExpandProperty Name)"
        ], timeout=4)
        if rc == 0 and out:
            cpu = out.splitlines()[0].strip()
        rc, mem_out, _ = _run([
            "powershell", "-NoProfile", "-Command",
            "(Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory"
        ], timeout=4)
        ram_gb = round(int(mem_out.strip()) / (1024 ** 3), 1) if rc == 0 and mem_out.strip().isdigit() else 16.0
    else:
        os_kind = "linux"
        os_name = f"Linux {platform.release()}"
        try:
            with open("/etc/os-release", encoding="utf-8") as f:
                m = re.search(r'^PRETTY_NAME="?([^"\n]+)', f.read(), re.M)
                if m:
                    os_name = m.group(1)
        except OSError:
            pass
        try:
            with open("/proc/cpuinfo", encoding="utf-8") as f:
                m = re.search(r"^model name\s*:\s*(.+)$", f.read(), re.M)
                if m:
                    cpu = m.group(1).strip()
        except OSError:
            pass
        try:
            with open("/proc/meminfo", encoding="utf-8") as f:
                ram_gb = parse_meminfo_total_gb(f.read()) or 16.0
        except OSError:
            ram_gb = 16.0

    return {
        "os_kind": os_kind,
        "os_name": os_name,
        "arch": arch_norm,
        "cpu": cpu,
        "cores": cores,
        "ram_gb": ram_gb,
        "host": host,
    }


def _probe_gpu(sysinfo):
    os_kind = sysinfo["os_kind"]
    arch = sysinfo["arch"]
    ram_gb = sysinfo["ram_gb"]

    # 1. Apple Silicon
    if os_kind == "mac" and arch == "arm64":
        _, ioreg_out, _ = _run(["ioreg", "-r", "-d", "1", "-w", "0", "-c", "IOAccelerator"])
        g = parse_ioreg_gpu_info(ioreg_out) or {"vendor": "apple", "name": "Apple GPU", "cores": None}
        desc = f"{g['cores']}-core GPU (Metal)" if g.get("cores") else "Apple GPU (Metal)"
        sys_res = round(min(8.0, max(3.5, ram_gb * 0.14)), 1)
        return {
            "accel": "mac",
            "gpu_desc": desc,
            "gpus": [g],
            "pools": [{"id": "main", "label": "Unified memory", "gb": ram_gb, "sys": sys_res}],
            "llama_target": "mac-arm64",
            "torch": "PyTorch for Apple Silicon (MPS)",
            "rocm_found": False,
            "rocm_version": "",
        }

    # 2. NVIDIA (Linux or Windows)
    nv = _which("nvidia-smi")
    if nv:
        rc, out, _ = _run([nv, "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader,nounits"])
        gpus = parse_nvidia_smi(out) if rc == 0 else []
        if gpus:
            _, full_out, _ = _run([nv])
            cuda = parse_cuda_version(full_out)
            best = max(gpus, key=lambda x: x["vram_gb"])
            extra = []
            if cuda:
                extra.append(f"CUDA {cuda}")
            if best.get("driver"):
                extra.append(f"driver {best['driver'].split('.')[0]}")
            suffix = f" ({', '.join(extra)})" if extra else ""
            sys_ram = round(min(6.0, max(3.0, ram_gb * 0.12)), 1)
            return {
                "accel": "cuda",
                "gpu_desc": f"{best['name']}, {int(round(best['vram_gb']))} GB{suffix}",
                "gpus": gpus,
                "pools": [
                    {"id": "vram", "label": "GPU memory", "gb": round(best["vram_gb"], 1), "sys": 0.8},
                    {"id": "ram", "label": "System RAM", "gb": ram_gb, "sys": sys_ram},
                ],
                "llama_target": "win-cuda" if os_kind == "windows" else "linux-cuda",
                "torch": f"PyTorch for CUDA {cuda or '12.4'}",
                "rocm_found": False,
                "rocm_version": "",
            }

    # 3. Linux AMD (sysfs + ROCm/Vulkan)
    if os_kind == "linux":
        amd_vram_gb = 0.0
        base = "/sys/class/drm"
        try:
            for c in sorted(os.listdir(base)):
                if not re.fullmatch(r"card\d+", c):
                    continue
                v_path = os.path.join(base, c, "device", "vendor")
                m_path = os.path.join(base, c, "device", "mem_info_vram_total")
                if os.path.exists(v_path):
                    with open(v_path, encoding="utf-8") as f:
                        if f.read().strip().lower() != "0x1002":
                            continue
                    if os.path.exists(m_path):
                        with open(m_path, encoding="utf-8") as f:
                            gb = int(f.read().strip()) / (1024 ** 3)
                            if gb > amd_vram_gb:
                                amd_vram_gb = round(gb, 1)
        except (OSError, ValueError):
            pass

        vk_name = ""
        if _which("vulkaninfo"):
            rc, vk_out, _ = _run(["vulkaninfo", "--summary"])
            if rc == 0:
                for d in parse_vulkaninfo(vk_out):
                    if "DISCRETE" in d.get("type", "") or "radeon" in d.get("name", "").lower():
                        vk_name = d["name"]
                        break

        rocm_ver = ""
        if os.path.isfile("/opt/rocm/.info/version"):
            try:
                with open("/opt/rocm/.info/version", encoding="utf-8") as f:
                    rocm_ver = parse_amd_rocm_version(f.read())
            except OSError:
                pass
        if not rocm_ver and _which("rocminfo"):
            rc, out, _ = _run(["rocminfo"])
            if rc == 0 and "gfx" in out.lower():
                rocm_ver = "6.2"

        if amd_vram_gb >= 4.0:
            gpu_name = vk_name or "AMD Radeon GPU"
            backend_tag = f"ROCm {rocm_ver}" if rocm_ver else "Vulkan"
            sys_ram = round(min(6.0, max(3.0, ram_gb * 0.12)), 1)
            return {
                "accel": "rocm",
                "gpu_desc": f"{gpu_name}, {int(round(amd_vram_gb))} GB ({backend_tag})",
                "gpus": [{"vendor": "amd", "name": gpu_name, "vram_gb": amd_vram_gb}],
                "pools": [
                    {"id": "vram", "label": "GPU memory", "gb": amd_vram_gb, "sys": 0.8},
                    {"id": "ram", "label": "System RAM", "gb": ram_gb, "sys": sys_ram},
                ],
                "llama_target": "linux-vulkan",
                "torch": f"PyTorch for ROCm {rocm_ver or '6.2'}",
                "rocm_found": bool(rocm_ver),
                "rocm_version": rocm_ver,
            }

    # 4. Windows non-NVIDIA (AMD/Vulkan via WMI)
    if os_kind == "windows":
        rc, out, _ = _run([
            "powershell", "-NoProfile", "-Command",
            "Get-CimInstance Win32_VideoController | Select-Object Name,AdapterRAM | ConvertTo-Json"
        ], timeout=4)
        if rc == 0 and out:
            wgpus = [g for g in parse_windows_wmi_gpus(out) if g["vendor"] == "amd" and g["vram_gb"] >= 4.0]
            if wgpus:
                best = max(wgpus, key=lambda x: x["vram_gb"])
                sys_ram = round(min(6.0, max(3.0, ram_gb * 0.12)), 1)
                return {
                    "accel": "cpu",
                    "gpu_desc": f"{best['name']}, {int(round(best['vram_gb']))} GB (Vulkan)",
                    "gpus": wgpus,
                    "pools": [
                        {"id": "vram", "label": "GPU memory", "gb": best["vram_gb"], "sys": 0.8},
                        {"id": "ram", "label": "System RAM", "gb": ram_gb, "sys": sys_ram},
                    ],
                    "llama_target": "win-vulkan",
                    "torch": "PyTorch for CPU",
                    "rocm_found": False,
                    "rocm_version": "",
                }

    # 5. CPU fallback (Intel Mac, Linux CPU, Windows CPU)
    target = "mac-x64" if os_kind == "mac" else ("win-cpu" if os_kind == "windows" else "linux-cpu")
    sys_ram = round(min(5.0, max(3.0, ram_gb * 0.2)), 1)
    return {
        "accel": "cpu",
        "gpu_desc": "Integrated or none (models run on the processor)",
        "gpus": [],
        "pools": [{"id": "ram", "label": "System RAM", "gb": ram_gb, "sys": sys_ram}],
        "llama_target": target,
        "torch": "PyTorch for CPU",
        "rocm_found": False,
        "rocm_version": "",
    }


def probe_tools(accel="cpu", os_kind="linux", rocm_found=False, rocm_version=""):
    """Probe already-installed tools and local services."""
    home = os.path.expanduser("~")
    has = {}
    details = {}
    found = []

    # Ollama
    ollama_data = _http_json("http://127.0.0.1:11434/api/tags", timeout=1.0)
    ollama_tags = parse_ollama_tags(ollama_data)
    if ollama_data is not None:
        has["ollama"] = True
        details["ollama_tags"] = ollama_tags
        n = len(ollama_tags)
        found.append({
            "ok": True,
            "k": "ollama",
            "t": "Ollama is running",
            "d": f"Port 11434, with {n} model{'s' if n != 1 else ''}" if n else "Port 11434, no models pulled yet",
        })
    else:
        details["ollama_tags"] = []

    # Existing llama-server
    llama_bin = _which("llama-server")
    llama_live = _http_json("http://127.0.0.1:8080/health", timeout=0.8) is not None
    if llama_bin or llama_live:
        has["llama"] = True
        details["llama_bin"] = llama_bin or ""
        found.append({
            "ok": True,
            "k": "llama",
            "t": "llama-server found",
            "d": "Running on port 8080" if llama_live else llama_bin,
        })
    else:
        found.append({"ok": False, "t": "No llama.cpp yet", "d": "Setup downloads it for you"})

    # ComfyUI
    comfy_stats = _http_json("http://127.0.0.1:8188/system_stats", timeout=0.8)
    comfy_dir = os.path.join(home, "ComfyUI")
    comfy_exists = os.path.isfile(os.path.join(comfy_dir, "main.py"))
    if comfy_stats is not None:
        has["comfy"] = True
        details["comfy_url"] = "http://127.0.0.1:8188"
        found.append({
            "ok": True,
            "k": "comfy",
            "t": "ComfyUI is running",
            "d": f"Port 8188{', installed in ~/ComfyUI' if comfy_exists else ''}",
        })
    elif comfy_exists:
        details["comfy_dir"] = comfy_dir

    # Draw Things CLI (macOS Apple Silicon)
    if os_kind == "mac" and accel == "mac":
        dt_bin = _which("draw-things-cli")
        if dt_bin:
            _, dt_v, _ = _run([dt_bin, "--version"])
            ver = parse_drawthings_version(dt_v)
            has["drawthings"] = True
            details["drawthings_bin"] = dt_bin
            details["drawthings_version"] = ver
            found.append({
                "ok": True,
                "k": "drawthings",
                "t": f"draw-things-cli{(' ' + ver) if ver else ''}",
                "d": f"Found at {dt_bin}",
            })
        else:
            found.append({
                "ok": False,
                "t": "No Draw Things CLI",
                "d": "Setup can install it for images",
            })

        # Xcode / Swift (for optional Draw Things LoRA converter)
        swift_bin = _which("swift")
        if swift_bin:
            rc, _, _ = _run(["xcode-select", "-p"])
            if rc == 0:
                has["xcode"] = True

    # ROCm (Linux AMD)
    if accel == "rocm":
        if rocm_found:
            has["rocm"] = True
            found.append({
                "ok": True,
                "k": "rocm",
                "t": f"ROCm {rocm_version}",
                "d": "Image generation can use the GPU",
            })
        else:
            found.append({
                "ok": False,
                "k": "rocm",
                "t": "No ROCm",
                "d": "Image generation on this GPU needs it",
                "fixT": "ROCm",
                "fixD": "Image generation can use the GPU",
            })

    # Node.js
    node_bin = _which("node")
    node_info = None
    if node_bin:
        rc, out, _ = _run([node_bin, "-v"])
        if rc == 0:
            node_info = parse_node_version(out)
    if node_info and node_info["ok"]:
        has["node"] = True
        details["node_version"] = node_info["version"]
        found.append({
            "ok": True,
            "k": "node",
            "t": f"Node.js {node_info['version']}",
            "d": "Ready for Code mode",
        })
    else:
        found.append({
            "ok": False,
            "k": "node",
            "t": f"Node.js {node_info['version']} (too old)" if node_info else "No Node.js",
            "d": "Code mode needs Node.js 20 or newer",
            "fixT": "Node.js 22",
            "fixD": "Ready for Code mode",
        })

    # Tailscale
    ts_bin = _which("tailscale", ["/Applications/Tailscale.app/Contents/MacOS"])
    ts_info = {"installed": False, "logged_in": False, "dns_name": ""}
    if ts_bin:
        rc, out, _ = _run([ts_bin, "status", "--json"], timeout=2)
        if rc == 0 and out:
            try:
                ts_info = parse_tailscale_status(json.loads(out))
            except ValueError:
                pass
    details["tailscale"] = ts_info
    if ts_info["logged_in"]:
        has["tailscale"] = True
        found.append({
            "ok": True,
            "k": "tailscale",
            "t": "Tailscale",
            "d": f"Signed in as {ts_info['dns_name']}",
        })

    # Docker
    docker_bin = _which("docker")
    docker_ok = False
    docker_ver = ""
    if docker_bin:
        rc, out, _ = _run([docker_bin, "info", "--format", "{{.ServerVersion}}"], timeout=2)
        if rc == 0 and out:
            docker_ok = True
            docker_ver = out.splitlines()[0].strip()
    if docker_ok:
        has["docker"] = True
        details["docker_version"] = docker_ver
        found.append({
            "ok": True,
            "k": "docker",
            "t": f"Docker {docker_ver}",
            "d": "Setup can run SearXNG search in it",
        })
    else:
        found.append({
            "ok": False,
            "k": "docker",
            "t": "No Docker",
            "d": "Only needed to run SearXNG web search here",
            "fixT": "Docker",
            "fixD": "Setup can run SearXNG search in it",
        })

    # CPU-only note
    if accel == "cpu":
        found.insert(0, {"ok": False, "t": "No GPU for models", "d": "Models run on the processor"})

    return has, details, found


def recommend_defaults(probe, catalog=None):
    """Pick sensible, safe one-click defaults tailored to the probed hardware."""
    accel = probe["accel"]
    pools = probe["pools"]
    has = probe.get("has") or {}
    vram = next((p["gb"] for p in pools if p["id"] == "vram"), 0.0)
    main = next((p["gb"] for p in pools if p["id"] == "main"), 0.0)
    ram = next((p["gb"] for p in pools if p["id"] == "ram"), main)

    comfy_def = "existing" if has.get("comfy") else "install"
    if accel == "mac":
        if main >= 48:
            return {"model": "qwen4-35b-a3b", "ctx": 128, "parallel": 2, "images": ["wai", "flux2"], "comfy": comfy_def}
        if main >= 28:
            return {"model": "qwen4-35b-a3b", "ctx": 64, "parallel": 2, "images": [], "comfy": comfy_def}
        if main >= 16:
            return {"model": "qwen3-8b", "ctx": 32, "parallel": 1, "images": [], "comfy": comfy_def}
        return {"model": "qwen3-4b", "ctx": 16, "parallel": 1, "images": [], "comfy": comfy_def}

    if accel in ("cuda", "rocm"):
        if vram >= 20:
            imgs = ["wai", "flux2"] if (accel == "cuda" and vram >= 24) else (["wai"] if (accel == "cuda" or has.get("rocm")) else [])
            return {
                "model": "qwen4-35b-a3b" if (vram + ram >= 48) else "qwen3-8b",
                "ctx": 64,
                "parallel": 2,
                "images": imgs,
                "comfy": "existing" if has.get("comfy") else "install",
            }
        if vram >= 10:
            imgs = ["wai"] if (accel == "cuda" or has.get("rocm")) else []
            return {
                "model": "qwen3-8b",
                "ctx": 32,
                "parallel": 1,
                "images": imgs,
                "comfy": "existing" if has.get("comfy") else "install",
            }
        return {"model": "qwen3-4b", "ctx": 16, "parallel": 1, "images": [], "comfy": "install"}

    # CPU only
    if ram >= 14:
        return {"model": "qwen3-8b", "ctx": 16, "parallel": 1, "images": [], "comfy": "install"}
    return {"model": "qwen3-4b", "ctx": 16, "parallel": 1, "images": [], "comfy": "install"}


def _paths_and_service(os_kind):
    if os_kind == "mac":
        return (
            "launchd agent",
            "~/Library/LaunchAgents/local.frith.app.plist",
            [
                ["Settings", "~/.config/frith"],
                ["App and data", "~/.local/share/frith-app"],
                ["Models", "~/.local/share/frith-app/models"],
                ["Logs", "~/Library/Logs/frith"],
            ],
        )
    if os_kind == "windows":
        return (
            "sign-in task",
            r"Task Scheduler \ Frith",
            [
                ["Settings", r"%APPDATA%\frith"],
                ["App and data", r"%LOCALAPPDATA%\Frith\app"],
                ["Models", r"%LOCALAPPDATA%\Frith\models"],
                ["Logs", r"%LOCALAPPDATA%\Frith\logs"],
            ],
        )
    return (
        "systemd user unit",
        "~/.config/systemd/user/frith-app.service",
        [
            ["Settings", "~/.config/frith"],
            ["App and data", "~/.local/share/frith-app"],
            ["Models", "~/.local/share/frith-app/models"],
            ["Logs", "journalctl --user -u frith-app"],
        ],
    )


def _fmt_disk(gb):
    return f"{gb / 1000:.1f} TB" if gb >= 1000 else f"{int(round(gb))} GB"


def probe_machine(catalog=None):
    """Run a complete probe of the local computer and return a JSON-serializable dict."""
    cat = catalog or load_catalog()
    sysinfo = _os_and_cpu()
    gpu = _probe_gpu(sysinfo)
    disk_gb, disk_label = _disk_free()
    has, details, found = probe_tools(
        accel=gpu["accel"],
        os_kind=sysinfo["os_kind"],
        rocm_found=gpu["rocm_found"],
        rocm_version=gpu["rocm_version"],
    )
    svc, svc_path, paths = _paths_and_service(sysinfo["os_kind"])
    target_info = cat["llama_cpp"]["targets"].get(gpu["llama_target"]) or {"label": gpu["llama_target"], "mb": 35}

    ram_label = (
        f"{int(round(sysinfo['ram_gb']))} GB, shared by CPU and GPU"
        if gpu["accel"] == "mac"
        else f"{int(round(sysinfo['ram_gb']))} GB RAM"
    )
    arch_pretty = "Apple Silicon" if (sysinfo["os_kind"] == "mac" and sysinfo["arch"] == "arm64") else sysinfo["arch"]
    facts = [
        ["System", f"{sysinfo['os_name']} ({arch_pretty})"],
        ["Processor", f"{sysinfo['cpu']}, {sysinfo['cores']} cores"],
        ["Memory", ram_label],
        ["Graphics", gpu["gpu_desc"]],
        ["Free disk", f"{_fmt_disk(disk_gb)} on {disk_label}"],
    ]

    short_name = f"{sysinfo['cpu'].split('(')[0].strip()}, {int(round(sysinfo['ram_gb']))} GB"
    if gpu["gpus"] and gpu["accel"] != "mac":
        short_name = f"{gpu['gpus'][0]['name']}, {int(round(sysinfo['ram_gb']))} GB RAM"

    probe = {
        "name": short_name,
        "os": sysinfo["os_name"],
        "osKind": sysinfo["os_kind"],
        "arch": sysinfo["arch"],
        "host": sysinfo["host"],
        "ip": _lan_ip(),
        "facts": facts,
        "pools": gpu["pools"],
        "disk": disk_gb,
        "diskLabel": disk_label,
        "found": found,
        "has": has,
        "details": details,
        "accel": gpu["accel"],
        "llamaTarget": gpu["llama_target"],
        "llama": {"build": target_info["label"], "mb": target_info["mb"]},
        "torch": gpu["torch"],
        "svc": svc,
        "svcPath": svc_path,
        "paths": paths,
        "ollamaTags": details.get("ollama_tags") or [],
        "tailscaleDns": (details.get("tailscale") or {}).get("dns_name") or "",
    }
    probe["defaults"] = recommend_defaults(probe, cat)
    return probe


if __name__ == "__main__":
    print(json.dumps(probe_machine(), indent=2))
