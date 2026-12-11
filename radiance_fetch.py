"""Run the Radiance engine (AMD GPUs) without Docker.

Radiance ships as a Docker image that is `FROM scratch` plus one root filesystem layer: the binaries, a
glibc and every library they need (ROCm/HIP, LLVM, OpenBLAS, ...) and the GPU kernels. Setup downloads
that image's layers straight from Docker Hub over HTTPS, unpacks them into Shiel's engines folder and
runs the binary through the image's own dynamic loader. No docker, no root, nothing from the host.

On disk (`<app_dir>/engines/radiance-rocm/`):

    root/            the unpacked image filesystem (opt/radiance/bin/radiance, lib64/ld-linux-x86-64.so.2, ...)
    root.prev/       the previous root, kept after an update so `rollback()` can swap it back
    engine.json      {image, tag, digest, manifest, version, gfx_targets, size, installed, vulkan, home_in_yaml}
    blobs/           download cache (resumable); removed after a successful install
    root.new/        staging folder; only ever renamed into place after the post-install check passed

The pinned release is in catalog.json (`inference_engines.radiance-rocm`): `image`, `tag` and `digest`.
`digest` is what the tag pointed at when it was recorded (the OCI index digest). Install fetches the
manifest by that digest and checks the bytes against it, so a moved or replaced tag cannot change what
is installed. `tag_moved()` fetches the tag and says whether it points elsewhere now.

Registry traffic: an anonymous pull token from auth.docker.io, then manifests and blobs from
registry-1.docker.io. Blob requests redirect to a CDN; the downloader (setup_apply.download_file) drops
the Authorization header on a cross-host redirect, resumes with HTTP Range and verifies the sha256 that
the manifest lists. Every digest is `sha256:<hex>` and is verified here too.

Launch command (nothing is taken from the host):

    <root>/lib64/ld-linux-x86-64.so.2 --library-path <root>/usr/lib/x86_64-linux-gnu[:...] \
        <root>/opt/radiance/bin/radiance --config FILE

The binary's own RPATH (/opt/rocm/lib) does not exist outside the image, hence the explicit
--library-path. `LD_LIBRARY_PATH` must stay unset: a host ROCm would be mixed with the bundled one.

Public entry points: `install_native`, `update_available`, `update`, `rollback`, `native_meta`,
`launch_argv`, `launch_env`, `gfx_supported`, `native_candidate_ok`, `tag_moved`, `extract_layer`.
"""
import errno
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import tarfile
import time
import urllib.error
import urllib.parse
import urllib.request

USER_AGENT = "Shiel-Setup/1.0"
AUTH_URL = "https://auth.docker.io/token?service=registry.docker.io&scope=repository:{repo}:pull"
REGISTRY = "https://registry-1.docker.io"
# Hosts the image download may touch. The catalog's allowed_hosts list is for GitHub/Hugging Face; this
# one is private to the Docker Hub flow (every blob is checked against its sha256 anyway).
ALLOWED_HOSTS = {"allowed_hosts": [
    # Layer blobs redirect to a CDN: production.cloudfront.docker.com (seen 2026-12-10); Docker Hub has
    # also served them from Cloudflare, so both stay allowed.
    "auth.docker.io", "registry-1.docker.io", "production.cloudfront.docker.com", "production.cloudflare.docker.com",
    "docker-images-prod.6aa30f8b08e16409b46e0173d6de2f56.r2.cloudflarestorage.com",
    "r2.cloudflarestorage.com", "cloudflarestorage.com",
]}
MANIFEST_ACCEPT = ",".join([
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
])
_INDEX_TYPES = ("application/vnd.oci.image.index.v1+json",
                "application/vnd.docker.distribution.manifest.list.v2+json")
MAX_JSON_BYTES = 4 * 1024 * 1024
HELP_TIMEOUT = 60
CHECK_TIMEOUT = 60

_DIGEST_RE = re.compile(r"^sha256:([0-9a-f]{64})$")

# The image names gfx11-generic / gfx12-generic: code objects that run on every member of the family.
GENERIC_TARGETS = {
    "gfx11-generic": ("gfx1100", "gfx1101", "gfx1102", "gfx1103", "gfx1150", "gfx1151", "gfx1152", "gfx1153"),
    "gfx12-generic": ("gfx1200", "gfx1201"),
}
# Used when the catalog does not list `gfx_targets`: the label of the 2.9.0 image.
DEFAULT_GFX_TARGETS = ("gfx1201", "gfx12-generic", "gfx11-generic", "gfx1151")


class RadianceError(RuntimeError):
    """A failure with a message that is fit to show a person."""


# ------------------------------------------------------------------ Small helpers

def _sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def _digest_hex(digest):
    m = _DIGEST_RE.match(str(digest or ""))
    if not m:
        raise RadianceError(f"unsupported digest in the image manifest: {digest!r}")
    return m.group(1)


def expand_gfx_targets(targets):
    """The concrete gfx targets covered by an image label's list (`gfx12-generic` -> gfx1200, gfx1201)."""
    if isinstance(targets, str):
        targets = [t for t in re.split(r"[;,\s]+", targets) if t]
    out = []
    for t in targets or ():
        t = str(t).strip().lower()
        for x in GENERIC_TARGETS.get(t, (t,)):
            if x not in out:
                out.append(x)
    return out


def gfx_supported(gfx, targets=DEFAULT_GFX_TARGETS):
    """True when the image's kernels cover `gfx` (an unknown/empty gfx is given the benefit of the doubt)."""
    gfx = str(gfx or "").strip().lower()
    if not gfx:
        return True
    return gfx in expand_gfx_targets(targets)


def native_candidate_ok(probe, spec):
    """Whether Radiance can run natively here: x86-64 Linux, a usable /dev/kfd and a gfx the image covers."""
    if not spec or not spec.get("image") or (probe or {}).get("osKind") != "linux":
        return False
    if (probe.get("arch") or "x64") != "x64":
        return False
    gpu = probe.get("gpuInfo") or {}
    kfd_ok = gpu.get("kfd_ok")
    if kfd_ok is None:
        kfd_ok = True       # synthetic probes that don't say: assume yes, like eligible_engines
    if not kfd_ok:
        return False
    return gfx_supported(gpu.get("gfx_target"), spec.get("gfx_targets") or DEFAULT_GFX_TARGETS)


def _engine_dir(paths, engine_id="radiance-rocm"):
    return os.path.join(paths["app_dir"], "engines", engine_id)


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json_atomic(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, sort_keys=True)
        f.write("\n")
    os.replace(tmp, path)


def _file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _tree_size(path):
    total = 0
    for base, _, files in os.walk(path):
        for fn in files:
            try:
                total += os.lstat(os.path.join(base, fn)).st_size
            except OSError:
                pass
    return total


# ------------------------------------------------------------------ Registry access

class _DropAuthRedirect(urllib.request.HTTPRedirectHandler):
    """Follow redirects over HTTPS only, and never send the registry token to another host (the CDN)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urllib.parse.urlsplit(newurl).scheme != "https":
            raise urllib.error.HTTPError(newurl, 403, "redirect to a non-HTTPS address", headers, fp)
        new_req = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new_req is not None and urllib.parse.urlsplit(req.full_url).hostname != urllib.parse.urlsplit(newurl).hostname:
            for h in [h for h in new_req.headers if h.lower() == "authorization"]:
                del new_req.headers[h]
        return new_req


def _http_get(url, headers=None, timeout=30):
    """GET `url`; return `(body_bytes, response_headers_dict)`. Tests replace this. Small JSON only."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **(headers or {})})
    with urllib.request.build_opener(_DropAuthRedirect()).open(req, timeout=timeout) as r:
        body = r.read(MAX_JSON_BYTES + 1)
        hdrs = {k.lower(): v for k, v in r.headers.items()}
    if len(body) > MAX_JSON_BYTES:
        raise RadianceError("the registry sent an unexpectedly large manifest")
    return body, hdrs


def _get_token(repo):
    body, _ = _http_get(AUTH_URL.format(repo=repo))
    doc = json.loads(body.decode("utf-8"))
    tok = doc.get("token") or doc.get("access_token")
    if not tok:
        raise RadianceError("Docker Hub did not hand out a pull token")
    return tok


def _fetch_manifest(repo, ref, token):
    """Fetch manifest `ref` (a tag or `sha256:...`). Returns `(parsed, digest, content_type)`; the digest
    is that of the bytes received, and for a digest `ref` it must match."""
    url = f"{REGISTRY}/v2/{repo}/manifests/{ref}"
    body, hdrs = _http_get(url, {"Authorization": f"Bearer {token}", "Accept": MANIFEST_ACCEPT})
    digest = "sha256:" + _sha256_bytes(body)
    if _DIGEST_RE.match(ref) and digest != ref:
        raise RadianceError(f"the image manifest does not match its digest (expected {ref[:19]}..., got {digest[:19]}...)")
    try:
        doc = json.loads(body.decode("utf-8"))
    except ValueError as e:
        raise RadianceError("the image manifest is not valid JSON") from e
    ctype = doc.get("mediaType") or (hdrs.get("content-type") or "").split(";")[0]
    return doc, digest, ctype


def pick_platform_manifest(index, os_name="linux", arch="amd64"):
    """The digest of the `linux/amd64` image in an index (attestation manifests carry platform unknown)."""
    for m in index.get("manifests") or ():
        p = m.get("platform") or {}
        if p.get("os") == os_name and p.get("architecture") == arch and (p.get("variant") or "") in ("", None):
            return m.get("digest")
    raise RadianceError(f"the Radiance image has no {os_name}/{arch} build")


def resolve_image(spec, token=None):
    """Resolve the pinned image to `{manifest, manifest_digest, index_digest, config_digest, layers}`.
    Fetches by the catalog `digest` when present (checked against the bytes), otherwise by tag."""
    repo = spec.get("image")
    ref = spec.get("digest") or spec.get("tag")
    if not repo or not ref:
        raise RadianceError("the catalog has no Radiance image to download")
    token = token or _get_token(repo)
    doc, digest, ctype = _fetch_manifest(repo, ref, token)
    index_digest = digest
    if ctype in _INDEX_TYPES or "manifests" in doc:
        doc, digest, _ = _fetch_manifest(repo, pick_platform_manifest(doc), token)
    if not doc.get("layers") or not doc.get("config"):
        raise RadianceError("the Radiance image manifest lists no layers")
    return {"token": token, "repo": repo, "manifest": doc, "manifest_digest": digest,
            "index_digest": index_digest, "config_digest": doc["config"]["digest"], "layers": doc["layers"]}


def tag_moved(spec, http_get=None):
    """True when the catalog's tag now points at a different digest than the one pinned (None if unknown)."""
    if not spec.get("digest") or not spec.get("tag"):
        return None
    try:
        _, digest, _ = _fetch_manifest(spec["image"], spec["tag"], _get_token(spec["image"]))
    except Exception:
        return None
    return digest != spec["digest"]


def _blob_url(repo, digest):
    return f"{REGISTRY}/v2/{repo}/blobs/{digest}"


def _download_blob(downloader, repo, digest, dest, token_box, on_progress=None):
    """Download one blob with sha256 verification. A pull token lives about 5 minutes: on a 401 (a resume
    after a long download) fetch a new one and go on from the .part file."""
    last = None
    for _ in range(3):
        try:
            path = downloader(_blob_url(repo, digest), dest, expected_sha256=_digest_hex(digest),
                              token=token_box[0], on_progress=on_progress, catalog=ALLOWED_HOSTS)
            if _file_sha256(dest) != _digest_hex(digest):   # the downloader checks too; never unpack unchecked bytes
                _rm(dest)
                raise RadianceError(f"the downloaded layer {digest[7:19]} does not match its digest")
            return path
        except urllib.error.HTTPError as e:
            if e.code != 401:
                raise
            last = e
            token_box[0] = _get_token(repo)
    raise last


# ------------------------------------------------------------------ Layer extraction

def _clean_member_name(name):
    """The archive path as relative components, or None for the layer root itself. Rejects `..`."""
    parts = [p for p in str(name).replace("\\", "/").split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise RadianceError(f"blocked unsafe path in the image: {name}")
    return "/".join(parts) or None


def _inside(real_root, path):
    return path == real_root or path.startswith(real_root + os.sep)


def _rm(path):
    if os.path.islink(path) or os.path.isfile(path):
        os.unlink(path)
    elif os.path.isdir(path):
        shutil.rmtree(path, ignore_errors=True)


def _open_layer_stream(path):
    with open(path, "rb") as f:
        magic = f.read(4)
    if magic[:2] == b"\x1f\x8b":
        return tarfile.open(path, "r|gz")
    if magic == b"\x28\xb5\x2f\xfd":
        raise RadianceError("this image uses zstd layers, which this Python cannot unpack")
    return tarfile.open(path, "r|")


def extract_layer(layer_path, dest_dir, log=lambda m: None):
    """Apply one image layer (tar, optionally gzip) onto `dest_dir` the way a container runtime would.

    Safety: a member whose path leaves `dest_dir`, or whose parent resolves outside it, raises. Existing
    symlinks are replaced, never written through. Absolute symlinks are image-root relative, so they are
    rewritten to a relative link inside `dest_dir` (or skipped when they would still escape). OCI whiteouts
    are applied: `.wh.NAME` deletes NAME and `.wh..wh..opq` empties the directory of what lower layers put there.
    Returns the number of entries written."""
    os.makedirs(dest_dir, exist_ok=True)
    real_root = os.path.realpath(dest_dir)
    created = set()      # paths written by THIS layer (an opaque whiteout must not remove them)
    hardlinks = []
    written = 0

    def target_for(rel):
        parent = os.path.realpath(os.path.dirname(os.path.join(real_root, rel)))
        if not _inside(real_root, parent):
            raise RadianceError(f"blocked unsafe path in the image: {rel}")
        return os.path.join(parent, os.path.basename(rel))

    with _open_layer_stream(layer_path) as tf:
        for m in tf:
            rel = _clean_member_name(m.name)
            if rel is None:
                continue
            base = os.path.basename(rel)
            if base.startswith(".wh."):
                parent = target_for(os.path.join(os.path.dirname(rel), "x"))   # resolves the directory safely
                pdir = os.path.dirname(parent)
                if base == ".wh..wh..opq":
                    if os.path.isdir(pdir):
                        for child in os.listdir(pdir):
                            cp = os.path.join(pdir, child)
                            if cp not in created:
                                _rm(cp)
                else:
                    victim = os.path.join(pdir, base[4:])
                    if victim not in created and os.path.lexists(victim):
                        _rm(victim)
                continue
            target = target_for(rel)
            if m.isdir():
                if os.path.islink(target) or (os.path.exists(target) and not os.path.isdir(target)):
                    _rm(target)
                os.makedirs(target, exist_ok=True)
                os.chmod(target, (m.mode & 0o777) | 0o700)
                created.add(target)
            elif m.isfile():
                os.makedirs(os.path.dirname(target), exist_ok=True)
                if os.path.lexists(target):
                    _rm(target)
                src = tf.extractfile(m)
                with open(target, "wb") as dst:
                    if src is not None:
                        shutil.copyfileobj(src, dst, 1024 * 1024)
                os.chmod(target, (m.mode & 0o777) | 0o600)
                created.add(target)
                written += 1
            elif m.issym():
                link = m.linkname
                if os.path.isabs(link):
                    # inside the image "/usr/bin/busybox" means <root>/usr/bin/busybox
                    pointee = os.path.normpath(os.path.join(real_root, link.lstrip("/")))
                    link = os.path.relpath(pointee, os.path.dirname(target))
                else:
                    pointee = os.path.normpath(os.path.join(os.path.dirname(target), link))
                if not _inside(real_root, pointee):
                    log(f"  skipped link that leaves the image: {rel} -> {m.linkname}")
                    continue
                os.makedirs(os.path.dirname(target), exist_ok=True)
                if os.path.lexists(target):
                    _rm(target)
                os.symlink(link, target)
                created.add(target)
                written += 1
            elif m.islnk():
                hardlinks.append((m, target))
            # devices, fifos: nothing to run, skipped
    for m, target in hardlinks:
        src_rel = _clean_member_name(m.linkname)
        src = os.path.realpath(os.path.join(real_root, src_rel or ""))
        if not _inside(real_root, src) or not os.path.isfile(src):
            raise RadianceError(f"blocked unsafe hard link in the image: {m.name} -> {m.linkname}")
        os.makedirs(os.path.dirname(target), exist_ok=True)
        if os.path.lexists(target):
            _rm(target)
        try:
            os.link(src, target)
        except OSError:
            shutil.copy2(src, target)
        written += 1
    return written


# ------------------------------------------------------------------ Launching

def native_meta(root):
    """Paths inside an unpacked image: loader, binary, library dirs and Radiance's home (kernels etc.)."""
    libdirs = [os.path.join(root, *p) for p in (
        ("usr", "lib", "x86_64-linux-gnu"), ("lib", "x86_64-linux-gnu"), ("opt", "radiance", "lib"),
        ("usr", "lib"), ("lib",), ("lib64",))]
    libdirs = [d for d in libdirs if os.path.isdir(d)]
    home = os.path.join(root, "opt", "radiance", "share", "radiance")
    if not os.path.isdir(os.path.join(home, "kernels")):
        for base, dirs, _ in os.walk(os.path.join(root, "opt", "radiance")):
            if "kernels" in dirs:
                home = base
                break
    return {
        "root": root,
        "loader": os.path.join(root, "lib64", "ld-linux-x86-64.so.2"),
        "bin": os.path.join(root, "opt", "radiance", "bin", "radiance"),
        "lib_dirs": libdirs,
        "home": home,
    }


def launch_argv(meta, config_path, extra=()):
    """argv that runs the bundled radiance through the bundled loader."""
    return [meta["loader"], "--library-path", os.pathsep.join(meta["lib_dirs"]), meta["bin"],
            "--config", config_path, *extra]


def launch_env(meta, api_key=""):
    """Environment for the bundled binary. Deliberately no LD_LIBRARY_PATH (see the module docstring)."""
    env = {
        "GPU_MAX_ALLOC_PERCENT": "100",
        "GPU_MAX_HEAP_SIZE": "100",
        "RADIANCE_HOME": meta["home"],
        "PATH": os.pathsep.join([os.path.dirname(meta["bin"]), "/usr/bin", "/bin"]),
    }
    if api_key:
        env["RADIANCE_API_KEY"] = api_key
    return env


def _engine_record(edir, root, info):
    meta = native_meta(root)
    return {
        "mode": "native", "bin": meta["bin"], "loader": meta["loader"], "root": root,
        "lib_dirs": meta["lib_dirs"], "home": meta["home"], "dir": edir,
        "home_in_yaml": bool(info.get("home_in_yaml")), "pulled_image": False,
        "version": info.get("version", ""), "digest": info.get("digest", ""),
        "env": {"GPU_MAX_ALLOC_PERCENT": "100", "GPU_MAX_HEAP_SIZE": "100", "RADIANCE_HOME": meta["home"]},
    }


def installed_info(edir):
    """engine.json of an installed native Radiance, or {} (also {} when the root is gone)."""
    info = _read_json(os.path.join(edir, "engine.json"))
    if info and os.path.isfile(native_meta(os.path.join(edir, "root"))["bin"]):
        return info
    return {}


def installed_engine(edir):
    """The engine metadata dict (what install_engine returns) for an installed native Radiance, or None."""
    info = installed_info(edir)
    return _engine_record(edir, os.path.join(edir, "root"), info) if info else None


# ------------------------------------------------------------------ Post-install check

def check_install(root, run_cmd=subprocess.run, write_yaml=None, log=lambda m: None):
    """Run the unpacked binary: `--help`, then `--config F --check`. Returns `(ok, reason, info)` where
    info has `home_in_yaml` (whether the YAML key `radiance-home` was accepted) and `vulkan`."""
    meta = native_meta(root)
    for what, p in (("loader", meta["loader"]), ("radiance binary", meta["bin"])):
        if not os.path.isfile(p):
            return False, f"the downloaded image has no {what}", {}
    for p in (meta["loader"], meta["bin"]):
        try:
            os.chmod(p, os.stat(p).st_mode | 0o111)
        except OSError:
            pass
    # A throwaway key: the YAML names `api-key-env`, and Radiance refuses to start keyless under it
    # ("RADIANCE_API_KEY is unset or empty; refusing to serve keyless"), even for --check (2.9.0).
    env = launch_env(meta, secrets.token_hex(16))

    def run(argv):
        return run_cmd(argv, capture_output=True, text=True, timeout=HELP_TIMEOUT, check=False, env=env)

    try:
        r = run(launch_argv(meta, "x")[:-2] + ["--help"])
    except (OSError, subprocess.SubprocessError) as e:
        return False, f"the Radiance binary would not start ({e})", {}
    out = (getattr(r, "stdout", "") or "") + "\n" + (getattr(r, "stderr", "") or "")
    if getattr(r, "returncode", 1) != 0 or "radiance" not in out.lower():
        tail = out.strip().splitlines()[-1:] or ["no output"]
        return False, f"the Radiance binary would not start ({tail[0][:160]})", {}
    info = {"vulkan": "vulkan" in out.lower()}
    try:
        info["vulkan"] = info["vulkan"] or any("vulkan" in f.lower() for f in os.listdir(os.path.join(meta["home"], "kernels")))
    except OSError:
        pass

    if write_yaml is None:
        import engine_bench
        write_yaml = engine_bench._write_radiance_yaml
    tmp = os.path.join(os.path.dirname(root.rstrip(os.sep)), "check.yaml")
    attempts = []
    for with_home in (True, False):
        write_yaml(tmp, "shiel-probe", "/models/shiel-probe.rad", "127.0.0.1", 8000, 4096, 1, radiance_home=meta["home"] if with_home else "")
        try:
            r = run(launch_argv(meta, tmp, ["--check"]))
        except (OSError, subprocess.SubprocessError) as e:
            return False, f"the Radiance config check could not run ({e})", {}
        if getattr(r, "returncode", 1) == 0:
            info["home_in_yaml"] = with_home
            _rm(tmp)
            return True, "", info
        msg = ((getattr(r, "stderr", "") or "") + (getattr(r, "stdout", "") or "")).strip()
        attempts.append(msg)
        log(f"  radiance --check (home in yaml: {with_home}) failed: {msg[-200:]}")
    _rm(tmp)
    last = (attempts[-1] or "no output").splitlines()[-1][:200]
    return False, f"the Radiance config check failed ({last})", {}


# ------------------------------------------------------------------ Install / update / rollback

def _stage_and_swap(spec, edir, *, downloader, run_cmd, write_yaml, log, on_progress):
    """Download the pinned image, unpack it into root.new, check it and swap it into root/.
    Returns the new engine.json dict. The running root is untouched until the check passed."""
    img = resolve_image(spec)
    token_box = [img["token"]]
    repo = img["repo"]
    os.makedirs(edir, exist_ok=True)
    blobs = os.path.join(edir, "blobs")
    os.makedirs(blobs, exist_ok=True)

    # config: labels (gfx targets), architecture
    cdig = img["config_digest"]
    body, _ = _http_get(_blob_url(repo, cdig), {"Authorization": f"Bearer {token_box[0]}", "Accept": "application/json"})
    if "sha256:" + _sha256_bytes(body) != cdig:
        raise RadianceError("the image config does not match its digest")
    cfg = json.loads(body.decode("utf-8"))
    if (cfg.get("os") or "linux") != "linux" or (cfg.get("architecture") or "amd64") != "amd64":
        raise RadianceError("the Radiance image is not for Linux x86-64")
    labels = (cfg.get("config") or {}).get("Labels") or {}
    targets = [t for t in re.split(r"[;,\s]+", labels.get("radiance.gpu-targets", "")) if t] \
        or list(spec.get("gfx_targets") or DEFAULT_GFX_TARGETS)

    layers = [l for l in img["layers"] if int(l.get("size") or 0) > 0]
    total = sum(int(l.get("size") or 0) for l in layers) or 1
    done_before = 0
    stage = os.path.join(edir, "root.new")
    _rm(stage)
    os.makedirs(stage)
    try:
        for layer in layers:
            dig = layer["digest"]
            dest = os.path.join(blobs, _digest_hex(dig))
            size = int(layer.get("size") or 0)
            base = done_before

            def prog(f, base=base, size=size):
                if on_progress:
                    on_progress(min(0.95, (base + f * size) / total))

            log(f"  radiance: downloading {size / 1e6:.0f} MB layer {dig[7:19]}")
            _download_blob(downloader, repo, dig, dest, token_box, on_progress=prog)
            log("  radiance: unpacking")
            try:
                extract_layer(dest, stage, log=log)
            except OSError as e:
                if e.errno == errno.ENOSPC:
                    raise RadianceError("the disk is full while unpacking Radiance") from e
                raise
            done_before += size
        ok, reason, cinfo = check_install(stage, run_cmd=run_cmd, write_yaml=write_yaml, log=log)
        if not ok:
            raise RadianceError(reason)
    except BaseException:
        _rm(stage)
        raise

    info = {
        "image": repo, "tag": spec.get("tag", ""), "version": spec.get("tag", ""),
        "digest": spec.get("digest") or img["index_digest"], "manifest": img["manifest_digest"],
        "gfx_targets": targets, "size": _tree_size(stage), "installed": int(time.time()),
        "vulkan": bool(cinfo.get("vulkan")), "home_in_yaml": bool(cinfo.get("home_in_yaml")),
    }
    root, prev = os.path.join(edir, "root"), os.path.join(edir, "root.prev")
    had_root = os.path.isdir(root)
    if had_root:
        _rm(prev)
        os.rename(root, prev)
    try:
        os.rename(stage, root)
    except OSError:
        if had_root:
            os.rename(prev, root)
        raise
    # the engine.json of the old root is kept beside it for rollback
    old_info = os.path.join(edir, "engine.json")
    if had_root and os.path.isfile(old_info):
        shutil.copy2(old_info, os.path.join(edir, "engine.prev.json"))
    _write_json_atomic(old_info, info)
    shutil.rmtree(blobs, ignore_errors=True)
    if on_progress:
        on_progress(1.0)
    return info


def install_native(spec, paths, engine_id="radiance-rocm", *, downloader=None, run_cmd=subprocess.run,
                   write_yaml=None, log=lambda m: None, on_progress=None):
    """Install (or reuse) the pinned Radiance image natively. Returns engine metadata for launching.
    Raises RadianceError (plain message) on failure; the previous install, if any, stays in place."""
    edir = _engine_dir(paths, engine_id)
    cur = installed_info(edir)
    want = spec.get("digest")
    if cur and (not want or cur.get("digest") == want):
        log(f"  {engine_id} already installed ({cur.get('version', '')})")
        return _engine_record(edir, os.path.join(edir, "root"), cur)
    if downloader is None:
        import setup_apply
        downloader = setup_apply.download_file
    if want and spec.get("tag") and tag_moved(spec):
        log(f"  note: Docker Hub tag {spec['tag']} now points at a newer image than the pinned one; using the pinned digest")
    try:
        info = _stage_and_swap(spec, edir, downloader=downloader, run_cmd=run_cmd, write_yaml=write_yaml,
                               log=log, on_progress=on_progress)
    except RadianceError:
        raise
    except urllib.error.URLError as e:
        raise RadianceError(f"could not download Radiance from Docker Hub ({e})") from e
    return _engine_record(edir, os.path.join(edir, "root"), info)


def update_available(spec, paths, engine_id="radiance-rocm"):
    """None when nothing is installed or it is current; else `{installed: {...}, available: {tag, digest}}`."""
    cur = installed_info(_engine_dir(paths, engine_id))
    if not cur or not spec or not spec.get("image"):
        return None
    if cur.get("digest") == spec.get("digest") and cur.get("tag") == spec.get("tag"):
        return None
    return {"installed": {"tag": cur.get("tag", ""), "digest": cur.get("digest", "")},
            "available": {"tag": spec.get("tag", ""), "digest": spec.get("digest", "")}}


def update(spec, paths, engine_id="radiance-rocm", *, downloader=None, run_cmd=subprocess.run,
           write_yaml=None, log=lambda m: None, on_progress=None):
    """Move an installed Radiance to the catalog's pinned image. The new root is downloaded, unpacked and
    checked first; only then does it replace the old one, which stays as root.prev. If anything fails the
    old root is untouched. Returns `{updated, rolled_back, reason, version}`; the caller restarts the service."""
    edir = _engine_dir(paths, engine_id)
    if not update_available(spec, paths, engine_id):
        return {"updated": False, "rolled_back": False, "reason": "already current",
                "version": installed_info(edir).get("version", "")}
    if downloader is None:
        import setup_apply
        downloader = setup_apply.download_file
    try:
        info = _stage_and_swap(spec, edir, downloader=downloader, run_cmd=run_cmd, write_yaml=write_yaml,
                               log=log, on_progress=on_progress)
    except Exception as e:
        log(f"  radiance update failed, keeping the installed version: {e}")
        return {"updated": False, "rolled_back": True, "reason": str(e),
                "version": installed_info(edir).get("version", "")}
    return {"updated": True, "rolled_back": False, "reason": "", "version": info.get("version", "")}


def rollback(paths, engine_id="radiance-rocm"):
    """Swap root.prev back in (after an update that turned out bad). True when a previous root existed."""
    edir = _engine_dir(paths, engine_id)
    root, prev = os.path.join(edir, "root"), os.path.join(edir, "root.prev")
    if not os.path.isdir(prev):
        return False
    bad = os.path.join(edir, "root.bad")
    _rm(bad)
    if os.path.isdir(root):
        os.rename(root, bad)
    os.rename(prev, root)
    prev_info = os.path.join(edir, "engine.prev.json")
    if os.path.isfile(prev_info):
        os.replace(prev_info, os.path.join(edir, "engine.json"))
    _rm(bad)
    return True
