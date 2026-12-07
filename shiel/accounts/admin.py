"""Admin dashboard routes (/admin and /api/admin/...), open only to telemetry.is_admin accounts.
Everyone else gets 404, so other accounts don't learn the dashboard exists.

  GET /api/admin/overview?days=N     headline figures, what's running now, service health
  GET /api/admin/usage?days=N[&owner=]  tokens over time (by source), by account, source and model
  GET /api/admin/users?days=N        every account: sessions, requests, replies, images, tokens
  GET /api/admin/sessions[?owner=&active=1]   sign-in sessions with device, address, last seen
  GET /api/admin/activity[?owner=&kind=&before=ID&limit=N]   the activity log, newest first
  GET /api/admin/telemetry?days=N    requests over time, per-route counts, errors and timing
  GET /api/admin/system?window=S     this computer: CPU, GPU, memory, network, disks, and S s of history
  GET /api/admin/export?table=usage|activity|sessions|requests&days=N   CSV download
"""
import csv
import io
import json
import os
import re
import shutil
import time
import urllib.request

from shiel.accounts import auth
from shiel.ops import sysstats
from shiel.ops import telemetry

# Requests that change something become activity entries: (method, route pattern, kind).
# Replies, uploads and queued images are recorded where they happen, with more detail.
ACTIONS = [
    ("POST", r"/api/jobs/:id/cancel", "chat.stop"),
    ("DELETE", r"/api/chats/:id", "chat.delete"),
    ("DELETE", r"/api/chats", "chat.delete_all"),
    ("GET", r"/api/export", "data.export"),
    ("PUT", r"/api/settings", "settings.update"),
    ("POST", r"/api/profiles/:id/memories", "memory.add"),
    ("DELETE", r"/api/profiles/:id/memories(/:id)?", "memory.delete"),
    ("DELETE", r"/api/profiles/:id", "profile.delete"),
    ("POST", r"/api/image/jobs/:id/cancel", "image.cancel"),
    ("POST", r"/api/image/queue/clear", "image.queue_clear"),
    ("POST", r"/api/image/loras", "image.lora_add"),
    ("DELETE", r"/api/image/loras/:name", "image.lora_delete"),
    ("DELETE", r"/api/image/gallery/:id", "image.delete"),
    ("POST", r"/api/image/civitai-key", "settings.civitai_key"),
    ("DELETE", r"/api/image/civitai-key", "settings.civitai_key"),
    ("POST", r"/api/code/sessions", "code.session_new"),
    ("DELETE", r"/api/code/sessions/:id", "code.session_delete"),
    ("POST", r"/api/code/sessions/:id/prompt", "code.prompt"),
    ("POST", r"/api/code/sessions/:id/answer", "code.approval"),
    ("POST", r"/api/code/sessions/:id/cancel", "code.stop"),
    ("POST", r"/api/code/repos", "code.repo_clone"),
    ("DELETE", r"/api/code/repos", "code.repo_remove"),
    ("DELETE", r"/api/code/plugins/:name", "code.plugin_remove"),
    ("PUT", r"/api/code/projects", "code.projects"),
]
_ACTIONS = [(m, re.compile("^" + p + "$"), k) for m, p, k in ACTIONS]


def action_kind(method, route):
    for m, pat, kind in _ACTIONS:
        if m == method and pat.match(route):
            return kind
    return None


def area_of(path):
    """Which part of the app a request belongs to, for "where are they now"."""
    for prefix, area in (("/api/code/", "Code"), ("/api/image/", "Image"), ("/api/jobs", "Chat"),
                         ("/api/chats", "Chat"), ("/api/settings", "Settings"), ("/api/profiles", "Settings"),
                         ("/api/admin/", "Admin")):
        if path.startswith(prefix):
            return area
    return None


def _ping(url, headers=None, timeout=2):
    t0 = time.time()
    try:
        req = urllib.request.Request(url, headers=headers or {})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=timeout) as r:
            body = r.read(200000)
            return {"ok": True, "ms": round((time.time() - t0) * 1000), "status": r.status, "body": body}
    except Exception as e:  # noqa: BLE001  (any failure means "down")
        status = getattr(e, "code", None)
        return {"ok": False, "ms": round((time.time() - t0) * 1000), "status": status,
                "error": type(e).__name__}


def services(cfg, api_key, codemode, imagegen):
    """Health of the pieces the app runs on."""
    auth = {"Authorization": f"Bearer {api_key}"}
    up = cfg["upstream"].rstrip("/")
    out = []
    h = _ping(up + "/health", auth)
    model = {"name": "Model server", "detail": "llama-server", "ok": h["ok"], "ms": h["ms"]}
    s = _ping(up + "/slots", auth)
    if s["ok"]:
        try:
            slots = json.loads(s["body"])
            model["slots"] = len(slots)
            model["busy"] = sum(1 for x in slots if x.get("is_processing"))
            model["detail"] = f"{model['busy']} of {len(slots)} slots busy"
            model["ctx"] = slots[0].get("n_ctx") if slots else None
        except (ValueError, AttributeError, TypeError):
            pass
    out.append(model)
    if cfg.get("api_models_from"):
        p = _ping(cfg["api_models_from"].rstrip("/") + "/v1/models", auth)
        out.append({"name": "API proxy", "detail": "coding agents and public API", "ok": p["ok"], "ms": p["ms"]})
    c = _ping(imagegen.CFG["comfy"].rstrip("/") + "/system_stats")
    img = {"name": "Image engine", "detail": "ComfyUI", "ok": c["ok"], "ms": c["ms"]}
    if c["ok"]:
        try:
            dev = (json.loads(c["body"]).get("devices") or [{}])[0]
            if dev.get("vram_total"):
                img["detail"] = f"ComfyUI · {dev['vram_free'] / 2**30:.0f} of {dev['vram_total'] / 2**30:.0f} GB free"
        except (ValueError, AttributeError, TypeError, IndexError):
            pass
    out.append(img)
    try:
        st, _ = codemode.hub().daemon.call("GET", "/health", timeout=2)
        code_ok = st == 200
    except Exception:  # noqa: BLE001
        code_ok = False
    out.append({"name": "Qwen Code", "detail": "qwen serve", "ok": code_ok})
    return out


def disk(data_dir, imagegen):
    total, used, free = shutil.disk_usage(data_dir)
    size = 0
    for root, _dirs, files in os.walk(data_dir):
        for f in files:
            try:
                size += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return {"free_gb": round(free / 2**30, 1), "total_gb": round(total / 2**30, 1),
            "data_mb": round(size / 2**20, 1), "image_free_gb": round(imagegen.free_gb(), 1)}


def live_work(jobs, jobs_lock, imagegen, codemode):
    """Replies being written, images queued or rendering, Code sessions open."""
    with jobs_lock:
        replies = [{"id": j.id, "owner": j.account, "chat": j.chat_id, "started": j.created,
                    "tokens": j.tokens[2], "tools": len(j.tools_used)} for j in jobs.values() if not j.done]
    svc = imagegen.SERVICE
    with svc.cond:
        images = [{"id": j.id, "owner": j.owner, "status": j.status, "source": j.source, "created": j.created,
                   "step": j.step, "steps": j.params.get("steps")} for j in svc.jobs if j.status in ("queued", "running")]
    code = []
    try:
        h = codemode.hub()
        with h.lock:
            sessions = list(h.sessions.values())
        for s in sessions:
            if getattr(s, "alive", False) and not getattr(s, "closed", False):
                code.append({"id": s.id, "owner": codemode._owners.get(s.id), "busy": bool(s.busy),
                             "project": os.path.basename(str(s.project or "")), "pending": len(s.pending)})
    except Exception:  # noqa: BLE001  (Code mode is optional)
        pass
    return {"replies": replies, "images": images, "code": code}


def _days(q, default=30, most=365):
    try:
        return max(1, min(most, int((q.get("days") or [default])[0])))
    except ValueError:
        return default


def _tz(q):
    """The browser's UTC offset in seconds (so days start at the viewer's midnight)."""
    try:
        return max(-14 * 3600, min(14 * 3600, int((q.get("tz") or ["0"])[0])))
    except ValueError:
        return 0


def _q1(q, k):
    v = (q.get(k) or [None])[0]
    return v.strip().lower() if isinstance(v, str) and v.strip() else None


def handle(h, method, path, q, email, ctx):
    """ctx: dict with tele, cfg, api_key(), jobs, jobs_lock, imagegen, codemode, data_dir, html(path).
    Returns True when the request was an admin route (answered, or refused with 404)."""
    if not (path == "/admin" or path.startswith("/api/admin/")):
        return False
    if not telemetry.is_admin(email, ctx["cfg"]):
        if path == "/admin":
            h._send(404, b"Not found\n", "text/plain")
        else:
            h._json(404, {"error": "Not found."})
        return True
    if method != "GET":
        h._json(405, {"error": "Read only."})
        return True
    if h.headers.get("Sec-Fetch-Site") not in (None, "same-origin", "none"):
        h._json(403, {"error": "Cross-site request refused."})
        return True
    if path == "/admin":
        ctx["html"]("/admin.html")
        return True
    tele = ctx["tele"]
    tele.flush(1)
    now = time.time()
    sub = path[len("/api/admin/"):]
    days = _days(q)
    since = now - days * 86400
    tz = _tz(q)

    if sub == "overview":
        prev = tele.usage_totals(since - days * 86400, since)
        online = tele.online(now)
        work = live_work(ctx["jobs"], ctx["jobs_lock"], ctx["imagegen"], ctx["codemode"])
        users = tele.users(since, now)
        h._json(200, {
            "now": now, "days": days,
            "auth_mode": auth.auth_mode(ctx["cfg"]),
            "online": online,
            "online_people": len({s["owner"] for s in online}),
            "people": sum(1 for u in users if (u.get("last_seen") or 0) >= since),
            "people_total": len(users),
            "usage": tele.usage_totals(since), "usage_prev": prev,
            "usage_today": tele.usage_totals(now - ((now + tz) % 86400)),
            "kinds": tele.activity_kinds(since),
            "work": work,
            "services": services(ctx["cfg"], ctx["api_key"](), ctx["codemode"], ctx["imagegen"]),
            "disk": disk(ctx["data_dir"], ctx["imagegen"]),
            "recent": tele.activity_list(limit=12),
        })
        return True
    if sub == "usage":
        owner = _q1(q, "owner")
        bucket = 3600 if days <= 2 else 86400
        h._json(200, {
            "days": days, "bucket": bucket,
            "series": tele.usage_series(since, bucket, tz, owner),
            "by_owner": tele.usage_by("owner", since, owner),
            "by_source": tele.usage_by("source", since, owner),
            "by_model": tele.usage_by("model", since, owner),
            "model_id": ctx["cfg"].get("model_id") or "",
            "totals": tele.usage_totals(since, owner=owner),
        })
        return True
    if sub == "users":
        h._json(200, {"days": days, "users": tele.users(since, now), "devices": tele.device_mix(since),
                      "daily": tele.daily_people(max(since, now - telemetry.KEEP_REQUESTS_S), tz)})
        return True
    if sub == "sessions":
        mode = auth.auth_mode(ctx["cfg"])
        auth_ctl = ctx.get("auth")
        revocable = [s["id"] for s in auth_ctl.store.list_sessions(active_only=True)] if auth_ctl else []
        h._json(200, {"sessions": tele.sessions(_q1(q, "owner"), bool(_q1(q, "active")), 300, now),
                      "auth_mode": mode, "revocable": revocable})
        return True
    if sub == "activity":
        try:
            limit = max(1, min(500, int((q.get("limit") or ["100"])[0])))
            before = int((q.get("before") or ["0"])[0]) or None
        except ValueError:
            limit, before = 100, None
        kind = (q.get("kind") or [None])[0]
        h._json(200, {"activity": tele.activity_list(_q1(q, "owner"), kind, before, limit),
                      "kinds": tele.activity_kinds(now - telemetry.KEEP_HISTORY_S)})
        return True
    if sub == "telemetry":
        days = min(days, 30)
        since = now - days * 86400
        bucket = 3600 if days <= 2 else 86400
        h._json(200, {"days": days, "bucket": bucket, "series": tele.request_series(since, bucket, tz),
                      "routes": tele.routes(since)})
        return True
    if sub == "system":
        try:
            window = max(60, min(sysstats.KEEP_S, int((q.get("window") or ["3600"])[0])))
        except ValueError:
            window = 3600
        paths = {"data": ctx["data_dir"]}
        shared = getattr(ctx["imagegen"], "SHARED", None)
        if shared:
            paths["images"] = shared
        h._json(200, sysstats.get(paths).snapshot(window))
        return True
    if sub == "export":
        table = (q.get("table") or ["usage"])[0]
        if table not in ("usage", "activity", "sessions", "requests"):
            h._json(400, {"error": "Unknown table."})
            return True
        rows = tele.export(table, since)
        buf = io.StringIO()
        if rows:
            w = csv.DictWriter(buf, fieldnames=list(rows[0].keys()))
            w.writeheader()
            for r in rows:
                w.writerow({k: (time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(v))
                                if k in ("at", "first_seen", "last_seen") and isinstance(v, (int, float)) else v)
                            for k, v in r.items()})
        h._send(200, buf.getvalue().encode(), "text/csv; charset=utf-8", {
            "Cache-Control": "no-store",
            "Content-Disposition": f'attachment; filename="shiel-{table}-{time.strftime("%Y-%m-%d")}.csv"'})
        return True
    h._json(404, {"error": "Not found."})
    return True
