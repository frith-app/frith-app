"""Internet tools for Shiel: web search and page reading.

web_search: tries, in order: SearXNG (webui.json "searxng_url", else 127.0.0.1:8888), the
            Brave Search API if ~/.config/shiel/brave-api-key exists, then
            keyless metasearch through the `ddgs` library. SearXNG gets a short
            first deadline and a normal-deadline retry if it returns no results.
            SafeSearch is set by
            the server per reply (0 = off, 1 = moderate), never by the model.
fetch_url:  reads a web page (main text as Markdown via trafilatura), a PDF
            (via pypdf) or plain text/JSON.

fetch_url only connects to public internet addresses: every hop (including
redirects) is resolved, checked, and then connected to that exact address, so
a page cannot steer the model into the local network or this Mac's services.
"""
import http.client
import io
import ipaddress
import json
import os
import re
import socket
import time
import ssl
import urllib.error
import urllib.parse
import urllib.request

import trafilatura
from ddgs import DDGS
from pypdf import PdfReader

import hostos

BRAVE_KEY_PATH = hostos.config_path("brave-api-key")
DEFAULT_SEARXNG_URL = "http://127.0.0.1:8888/search"
SEARXNG_URL = DEFAULT_SEARXNG_URL   # webui.json "searxng_url" overrides it (configure, at server start)
SEARXNG_FAST_TIMEOUT_S = 2.5
ENGINES = ["bing", "yahoo", "duckduckgo", "brave", "yandex", "mojeek", "google"]
NEWS_ENGINES = ["bing", "duckduckgo", "yahoo"]
TIMELIMIT = {"day": "d", "week": "w", "month": "m", "year": "y"}
MAX_DOWNLOAD = 15 * 1024 * 1024
DOWNLOAD_DEADLINE_S = 30            # whole download, however slowly the site sends it
MAX_PDF_PAGES = 400
MAX_TEXT_CHARS = 2_000_000
PAGE_CHARS = 12000
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")

TOOLS = [
    {"type": "function", "function": {
        "name": "web_search",
        "description": "Search the internet. Returns titles, URLs and snippets. Use it for anything "
                       "current, niche, or that you are not sure about, and search again with "
                       "different wording if results are poor. Read promising results with fetch_url. "
                       "Use type images when a picture would help the user (places, products, people, "
                       "animals, art, how something looks) and type videos for tutorials, talks and clips; "
                       "the user sees those results as a gallery.",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "description": "The search query."},
            "type": {"type": "string", "enum": ["web", "news", "images", "videos"],
                     "description": "web (default), news, images (photos you can show the user) or videos."},
            "time_range": {"type": "string", "enum": ["day", "week", "month", "year"],
                           "description": "Only results from this recent period."},
            "max_results": {"type": "integer", "minimum": 1, "maximum": 15, "description": "Default 8."},
        }, "required": ["query"]},
    }},
    {"type": "function", "function": {
        "name": "fetch_url",
        "description": "Read a web page or PDF and return its main text as Markdown. Long documents "
                       "come in parts: call again with start set to next_start to continue reading. "
                       "Only addresses from the user, from search results or from pages you have read "
                       "can be opened, so search first rather than guessing URLs.",
        "parameters": {"type": "object", "properties": {
            "url": {"type": "string", "description": "An http or https URL."},
            "start": {"type": "integer", "minimum": 0, "description": "Character offset to read from. Default 0."},
        }, "required": ["url"]},
    }},
]


class ToolError(Exception):
    pass


# ---------------------------------------------------------------- media helpers
def _web_url(u):
    if not isinstance(u, str):
        return False
    try:
        parts = urllib.parse.urlsplit(u)
        return parts.scheme in ("http", "https") and bool(parts.netloc)
    except ValueError:
        return False


_YT = re.compile(r"^(?:https?://)?(?:www\.|m\.|music\.)?(?:youtube(?:-nocookie)?\.com/(?:watch\?(?:.*&)?v=|embed/|shorts/|live/)|youtu\.be/)([\w-]{11})")
_VIMEO = re.compile(r"^(?:https?://)?(?:www\.|player\.)?vimeo\.com/(?:video/)?(\d{6,12})")


def embed_url(u):
    """Privacy-friendly player URL for a YouTube or Vimeo link, else None."""
    if not isinstance(u, str):
        return None
    m = _YT.match(u.strip())
    if m:
        return f"https://www.youtube-nocookie.com/embed/{m.group(1)}"
    m = _VIMEO.match(u.strip())
    if m:
        return f"https://player.vimeo.com/video/{m.group(1)}?dnt=1"
    return None


def _duration(v):
    """SearXNG gives '04:58', '5066.0' (seconds) or None. Returns 'm:ss' / 'h:mm:ss' or None."""
    if v in (None, "", "None"):
        return None
    v = str(v)
    if ":" in v:
        return v
    try:
        t = int(float(v))
    except ValueError:
        return None
    h, m, sec = t // 3600, t % 3600 // 60, t % 60
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


# ---------------------------------------------------------------- search
def configure(cfg):
    """Takes the SearXNG address from webui.json ("searxng_url", which setup saves); an address that
    isn't http(s) keeps the default. A base address gets /search added."""
    global SEARXNG_URL
    url = str((cfg or {}).get("searxng_url") or "").strip()
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        parts = urllib.parse.urlsplit("")
    if parts.scheme.lower() in ("http", "https") and parts.netloc:
        SEARXNG_URL = url if parts.path.rstrip("/").endswith("/search") else url.rstrip("/") + "/search"
    else:
        SEARXNG_URL = DEFAULT_SEARXNG_URL
    return SEARXNG_URL


def _searxng(query, kind, max_results, time_range, safesearch, timeout_limit=SEARXNG_FAST_TIMEOUT_S):
    params = {"q": query, "format": "json", "safesearch": safesearch,
              "categories": {"news": "news", "images": "images", "videos": "videos"}.get(kind, "general")}
    if time_range:
        params["time_range"] = time_range
    if timeout_limit is not None:
        params["timeout_limit"] = timeout_limit
    def request():
        req = urllib.request.Request(f"{SEARXNG_URL}?{urllib.parse.urlencode(params)}",
                                     headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=12) as r:
            return json.load(r)
    try:
        data = request()
    except urllib.error.HTTPError as e:
        if timeout_limit is None or e.code not in (400, 422):
            raise
        # Some instances reject the optional parameter; retain their normal behavior.
        del params["timeout_limit"]
        data = request()
    seen, out = set(), []
    for i in data.get("results", []):
        if not isinstance(i, dict):
            continue
        url = i.get("url")
        if not _web_url(url) or url in seen:
            continue
        seen.add(url)
        if kind == "images":
            src = i.get("img_src")
            if not _web_url(src):
                continue
            out.append({"title": i.get("title"), "url": url, "image": src,
                        "thumbnail": i.get("thumbnail_src") if _web_url(i.get("thumbnail_src")) else None,
                        "size": (i.get("resolution") or "").replace(" ", "").replace("×", "x") or None,
                        "source": i.get("source") or None})
        elif kind == "videos":
            out.append({"title": i.get("title"), "url": url, "snippet": (i.get("content") or "")[:300] or None,
                        "thumbnail": next((t for t in (i.get("thumbnail"), i.get("img_src")) if _web_url(t)), None),
                        "embed": embed_url(i.get("iframe_src") or url),
                        "duration": _duration(i.get("length")), "author": i.get("author") or None,
                        "date": i.get("publishedDate") if i.get("publishedDate") not in (None, "None") else None})
        else:
            out.append({"title": i.get("title"), "url": url, "snippet": i.get("content"),
                        "date": i.get("publishedDate")})
        if len(out) >= max_results:
            break
    return out


def _brave(query, kind, max_results, time_range, safesearch):
    with open(BRAVE_KEY_PATH) as f:
        key = f.readline().strip()
    params = {"q": query, "count": max_results, "safesearch": "off" if safesearch == 0 else "moderate"}
    if time_range:
        params["freshness"] = {"day": "pd", "week": "pw", "month": "pm", "year": "py"}[time_range]
    path = "news/search" if kind == "news" else "web/search"
    req = urllib.request.Request(f"https://api.search.brave.com/res/v1/{path}?{urllib.parse.urlencode(params)}",
                                 headers={"X-Subscription-Token": key, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as r:
        data = json.load(r)
    items = data.get("results") if kind == "news" else (data.get("web") or {}).get("results")
    return [{"title": i.get("title"), "url": i.get("url"), "snippet": i.get("description"),
             "date": i.get("age") or i.get("page_age")} for i in (items or [])]


def _ddgs_media(query, kind, n, tl, safesearch, errors):
    ss = "off" if safesearch == 0 else "moderate"
    try:
        d = DDGS(timeout=10)
        if kind == "images":
            raw = d.images(query, max_results=n, safesearch=ss)
            res = [{"title": r.get("title"), "url": r.get("url") if _web_url(r.get("url")) else r.get("image"),
                    "image": r.get("image"),
                    "thumbnail": r.get("thumbnail") if _web_url(r.get("thumbnail")) else None,
                    "size": f"{r['width']}x{r['height']}" if r.get("width") and r.get("height") else None,
                    "source": r.get("source")} for r in raw if _web_url(r.get("image"))]
        else:
            raw = d.videos(query, max_results=n, safesearch=ss, timelimit=tl)
            res = []
            for r in raw:
                url = r.get("content") or r.get("embed_url")
                if not _web_url(url):
                    continue
                img = r.get("images") or {}
                res.append({"title": r.get("title"), "url": url, "snippet": (r.get("description") or "")[:300] or None,
                            "thumbnail": next((t for t in (img.get("medium"), img.get("small")) if _web_url(t)), None),
                            "embed": embed_url(url),
                            "duration": r.get("duration") or None, "author": r.get("publisher") or None,
                            "date": r.get("published")})
        if res:
            return {"engine": "ddgs", "results": res[:n]}
    except Exception as e:
        errors.append(f"ddgs {kind}: {str(e)[:80]}")
    raise ToolError(f"no {kind} found (" + "; ".join(errors[:3]) + ")")


def web_search(query, type="web", time_range=None, max_results=8, safesearch=1, **_):
    query = str(query or "").strip()
    if not query:
        raise ToolError("query is empty")
    kind = type if type in ("news", "images", "videos") else "web"
    n = max(1, min(24 if kind == "images" else 15, int(max_results or (12 if kind == "images" else 8))))
    tl = TIMELIMIT.get(time_range)
    errors = []
    try:
        res = _searxng(query, kind, n, time_range, safesearch)
        if not res:
            # Slow but working engines deserve their full deadline before fallback.
            res = _searxng(query, kind, n, time_range, safesearch, timeout_limit=None)
        if res:
            return {"engine": "searxng", "results": res}
    except Exception as e:
        errors.append(f"searxng: {str(e)[:60]}")
    if kind in ("images", "videos"):
        return _ddgs_media(query, kind, n, tl, safesearch, errors)
    if os.path.exists(BRAVE_KEY_PATH):
        try:
            res = _brave(query, kind, n, time_range, safesearch)
            if res:
                return {"engine": "brave-api", "results": res}
        except Exception as e:
            errors.append(f"brave-api: {e}")
    ddg_ss = "off" if safesearch == 0 else "moderate"
    for engine in (NEWS_ENGINES if kind == "news" else ENGINES):
        try:
            d = DDGS(timeout=10)
            if kind == "news":
                raw = d.news(query, max_results=n, backend=engine, timelimit=tl, safesearch=ddg_ss)
                res = [{"title": r.get("title"), "url": r.get("url"), "snippet": r.get("body"),
                        "date": r.get("date"), "source": r.get("source")} for r in raw]
            else:
                raw = d.text(query, max_results=n, backend=engine, timelimit=tl, safesearch=ddg_ss)
                res = [{"title": r.get("title"), "url": r.get("href"), "snippet": r.get("body")} for r in raw]
            res = [r for r in res if r.get("url")]
            if res:
                return {"engine": engine, "results": res[:n]}
        except Exception as e:
            errors.append(f"{engine}: {str(e)[:80]}")
    raise ToolError("no results from any search engine (" + "; ".join(errors[:4]) + ")")


# ---------------------------------------------------------------- fetching
def _public_ip(host, port):
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror:
        raise ToolError(f"could not resolve {host}")
    ips = []
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        for inner in _embedded_v4(ip):
            if not inner.is_global or inner.is_multicast:
                raise ToolError(f"{host} points to a private or local address, which is not allowed")
        if not ip.is_global or ip.is_multicast or (ip.version == 6 and ip not in _V6_GLOBAL):
            raise ToolError(f"{host} points to a private or local address, which is not allowed")
        ips.append(str(ip))
    return ips[0]


_V6_GLOBAL = ipaddress.ip_network("2000::/3")


def _embedded_v4(ip):
    """IPv4 addresses hidden inside an IPv6 one (mapped, compatible, 6to4, Teredo, NAT64, SIIT)."""
    if ip.version != 6:
        return []
    out = []
    if ip.ipv4_mapped:
        out.append(ip.ipv4_mapped)
    if ip.sixtofour:
        out.append(ip.sixtofour)
    if ip.teredo:
        out.extend(ip.teredo)
    n = int(ip)
    if ip in ipaddress.ip_network("::/96") or ip in ipaddress.ip_network("64:ff9b::/96") \
            or ip in ipaddress.ip_network("::ffff:0:0:0/96") or ip in ipaddress.ip_network("64:ff9b:1::/48"):
        out.append(ipaddress.IPv4Address(n & 0xFFFFFFFF))
    return out


class _PinnedHTTP(http.client.HTTPConnection):
    def connect(self):
        self.sock = socket.create_connection((_public_ip(self.host, self.port), self.port), self.timeout)


class _PinnedHTTPS(http.client.HTTPSConnection):
    def connect(self):
        sock = socket.create_connection((_public_ip(self.host, self.port), self.port), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


class _HTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(_PinnedHTTP, req)


class _HTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self):
        super().__init__(context=ssl.create_default_context())

    def https_open(self, req):
        return self.do_open(_PinnedHTTPS, req, context=self._context)


class _Redirects(urllib.request.HTTPRedirectHandler):
    max_redirections = 8

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urllib.parse.urlsplit(newurl).scheme not in ("http", "https"):
            raise ToolError("redirected to a non-web address")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _HTTPHandler(),
                                      _HTTPSHandler(), _Redirects())


def _download(url, should_stop=None):
    req = urllib.request.Request(url, headers={
        "User-Agent": UA, "Accept": "text/html,application/xhtml+xml,application/pdf,text/plain,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9"})
    deadline = time.monotonic() + DOWNLOAD_DEADLINE_S
    try:
        with _OPENER.open(req, timeout=20) as r:
            chunks, size = [], 0
            while size <= MAX_DOWNLOAD:
                if should_stop and should_stop():
                    raise ToolError("stopped")
                if time.monotonic() > deadline:
                    if not chunks:
                        raise ToolError("the site took too long to respond")
                    break  # use what arrived in time
                chunk = r.read1(65536) if hasattr(r, "read1") else r.read(65536)
                if not chunk:
                    break
                chunks.append(chunk)
                size += len(chunk)
            data = b"".join(chunks)
            return r.geturl(), r.headers.get_content_type(), r.headers.get_content_charset(), data
    except urllib.error.HTTPError as e:
        raise ToolError(f"the site answered {e.code} {e.reason}")
    except urllib.error.URLError as e:
        reason = e.reason if isinstance(e.reason, (str, ToolError)) else str(e.reason)
        raise ToolError(f"could not load the page: {reason}")
    except (socket.timeout, TimeoutError):
        raise ToolError("the site took too long to respond")


def _norm(u):
    p = urllib.parse.urlsplit(u.strip())
    return urllib.parse.urlunsplit((p.scheme.lower(), p.netloc.lower(), p.path.rstrip("/") or "/", p.query, ""))


def urls_in(text, base=None):
    """Absolute http(s) URLs in text, including Markdown links (resolved against base)."""
    text = str(text or "")
    out = set()
    for u in re.findall(r"https?://[^\s\"'<>\]\\]+", text):
        out.add(u.rstrip(".,;:!?)"))
        out.add(u.rstrip(".,;:!?"))
    if base:
        for u in re.findall(r"\]\(([^)\s]+)\)", text):
            if not u.startswith(("http://", "https://", "#", "mailto:", "javascript:", "data:")):
                out.add(urllib.parse.urljoin(base, u))
    return {u for u in out if urllib.parse.urlsplit(u).scheme in ("http", "https")}


class LinkPolicy:
    """Which addresses fetch_url may open, so a prompt-injected page can't make the model send
    conversation text somewhere by building a URL out of it. Allowed: any page on a site the
    user typed, and exact links that came from the user, a search result or a page already read."""

    def __init__(self, user_texts=()):
        self.hosts, self.urls = set(), set()
        for t in user_texts:
            self.hosts |= hosts_in(t)
            self.urls |= {_norm(u) for u in urls_in(t)}

    def learn(self, text, base=None):
        self.urls |= {_norm(u) for u in urls_in(text, base)}

    def allows(self, url):
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
        return _known(host, self.hosts) or _norm(url) in self.urls


def hosts_in(text):
    """Host names mentioned in text (full URLs or bare domains like example.com)."""
    text = str(text or "")
    hosts = {h.lower().split(":")[0].strip(".") for h in re.findall(r"https?://([^/\s\"'<>)\]\\]+)", text)}
    hosts |= {h.lower() for h in re.findall(r"\b((?:[a-z0-9-]+\.)+[a-z]{2,24})\b", text, re.I)}
    return {h for h in hosts if h and "." in h}


def _known(host, allowed):
    host = host.lower().strip(".")
    return any(host == h or host.endswith("." + h) or h.endswith("." + host) for h in allowed)


def fetch_url(url, start=0, should_stop=None, links=None, **_):
    url = str(url or "").strip()
    if not urllib.parse.urlsplit(url).scheme:
        url = "https://" + url
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise ToolError("only http and https URLs can be read")
    url = urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, parts.query, ""))
    if links is not None and not links.allows(url):
        raise ToolError("this address didn't come from the user, a search result or a page you read, so it "
                        "can't be opened. Search for the page first, then open a link from the results")
    note = None
    final, ctype, charset, data = _download(url, should_stop)
    truncated = len(data) > MAX_DOWNLOAD
    title = None
    if ctype == "application/pdf" or data[:5] == b"%PDF-":
        reader = PdfReader(io.BytesIO(data))
        try:
            title = str(reader.metadata.title or "") or None if reader.metadata else None
        except Exception:
            title = None
        pages, total = [], 0
        for i, p in enumerate(reader.pages):
            if i >= MAX_PDF_PAGES or total > MAX_TEXT_CHARS or (should_stop and should_stop()):
                pages.append(f"[stopped reading after page {i}]")
                break
            t = f"[page {i + 1}]\n{(p.extract_text() or '').strip()}"
            pages.append(t)
            total += len(t)
        text = "\n\n".join(pages)
    elif ctype in ("text/html", "application/xhtml+xml") or data.lstrip()[:15].lower().startswith((b"<!doctype", b"<html")):
        text = trafilatura.extract(data, output_format="markdown", include_links=True, include_tables=True,
                                   include_comments=False, favor_recall=True, url=final)
        meta = trafilatura.extract_metadata(data)
        title = str(meta.title) if meta and meta.title else None
        if not text:
            text = trafilatura.html2txt(data) or ""
    elif ctype.startswith("text/") or ctype in ("application/json", "application/xml", "application/rss+xml"):
        text = data.decode(charset or "utf-8", errors="replace")
    else:
        raise ToolError(f"can't read {ctype} content")
    text = (text or "").strip()
    if not text:
        raise ToolError("the page has no readable text (it may need JavaScript)")
    start = max(0, int(start or 0))
    part = text[start:start + PAGE_CHARS]
    nxt = start + PAGE_CHARS if start + PAGE_CHARS < len(text) else None
    out = {"url": final, "title": title, "total_chars": len(text), "start": start, "next_start": nxt,
           "download_truncated": truncated, "content": part}
    if note:
        out["note"] = note
    return out


# ---------------------------------------------------------------- dispatch
def run_tool(name, args, safesearch=1, should_stop=None, links=None):
    """Returns (text_for_model, ui_info). safesearch comes from the user's settings, not the model;
    should_stop lets a long download end when the user presses Stop; links (a LinkPolicy) limits
    which addresses fetch_url may open, and learns the links each result offers (None = no limit)."""
    args = {k: v for k, v in args.items() if k not in ("safesearch", "should_stop", "links")}
    try:
        if name == "web_search":
            out = web_search(**args, safesearch=0 if safesearch == 0 else 1)
            text = json.dumps(out, ensure_ascii=False)
            if links is not None:
                links.learn(text)
            kind = args.get("type") if args.get("type") in ("images", "videos") else None
            ui = {"summary": f"{len(out['results'])} {kind or 'results'}",
                  "sources": [{"title": r.get("title") or r["url"], "url": r["url"]} for r in out["results"]]}
            if kind:
                ui["media"] = [{"type": kind[:-1], **{k: r.get(k) for k in
                                ("title", "url", "image", "thumbnail", "size", "embed", "duration", "author")
                                if r.get(k)}} for r in out["results"]]
                del ui["sources"]
                text += ("\n\nTo show the user one of these in your answer, write ![short caption](image URL) "
                         "for a photo, or put the video URL alone on its own line. The user can already "
                         "see all of these results as a gallery above your answer, so only embed the few "
                         "that best support what you are saying.") 
        elif name == "fetch_url":
            out = fetch_url(**args, should_stop=should_stop, links=links)
            if links is not None:
                links.learn(out["url"])
                links.learn(out["content"], base=out["url"])
            head = (f"URL: {out['url']}\nTitle: {out['title'] or '-'}\n"
                    + (f"Note: {out['note']}\n" if out.get("note") else "")
                    + f"Characters {out['start']}–{out['start'] + len(out['content'])} of {out['total_chars']}"
                    + (f" (more: call fetch_url with start={out['next_start']})" if out["next_start"] else "")
                    + "\n\n")
            text = head + out["content"]
            ui = {"summary": f"{out['total_chars']:,} characters",
                  "sources": [{"title": out["title"] or out["url"], "url": out["url"]}]}
        else:
            raise ToolError(f"unknown tool {name}")
        return text, {"ok": True, **ui}
    except ToolError as e:
        return f"Error: {e}", {"ok": False, "error": str(e)}
    except TypeError as e:
        return f"Error: bad arguments: {e}", {"ok": False, "error": "bad arguments"}
    except Exception as e:
        return f"Error: {type(e).__name__}: {e}", {"ok": False, "error": f"{type(e).__name__}"}
