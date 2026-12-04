"""Internet tools for the Qwen web UI: web search and page reading.

web_search: tries, in order: a local SearXNG instance (127.0.0.1:8888), the
            Brave Search API if ~/.config/qwen4/brave-api-key exists, then
            keyless metasearch through the `ddgs` library. SafeSearch is set by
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
import socket
import ssl
import urllib.error
import urllib.parse
import urllib.request

import trafilatura
from ddgs import DDGS
from pypdf import PdfReader

BRAVE_KEY_PATH = os.path.expanduser("~/.config/qwen4/brave-api-key")
SEARXNG_URL = "http://127.0.0.1:8888/search"
ENGINES = ["bing", "yahoo", "duckduckgo", "brave", "yandex", "mojeek", "google"]
NEWS_ENGINES = ["bing", "duckduckgo", "yahoo"]
TIMELIMIT = {"day": "d", "week": "w", "month": "m", "year": "y"}
MAX_DOWNLOAD = 15 * 1024 * 1024
PAGE_CHARS = 12000
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")

TOOLS = [
    {"type": "function", "function": {
        "name": "web_search",
        "description": "Search the internet. Returns titles, URLs and snippets. Use it for anything "
                       "current, niche, or that you are not sure about, and search again with "
                       "different wording if results are poor. Read promising results with fetch_url.",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "description": "The search query."},
            "type": {"type": "string", "enum": ["web", "news"], "description": "web (default) or news."},
            "time_range": {"type": "string", "enum": ["day", "week", "month", "year"],
                           "description": "Only results from this recent period."},
            "max_results": {"type": "integer", "minimum": 1, "maximum": 15, "description": "Default 8."},
        }, "required": ["query"]},
    }},
    {"type": "function", "function": {
        "name": "fetch_url",
        "description": "Read a web page or PDF and return its main text as Markdown. Long documents "
                       "come in parts: call again with start set to next_start to continue reading.",
        "parameters": {"type": "object", "properties": {
            "url": {"type": "string", "description": "An http or https URL."},
            "start": {"type": "integer", "minimum": 0, "description": "Character offset to read from. Default 0."},
        }, "required": ["url"]},
    }},
]


class ToolError(Exception):
    pass


# ---------------------------------------------------------------- search
def _searxng(query, kind, max_results, time_range, safesearch):
    params = {"q": query, "format": "json", "safesearch": safesearch,
              "categories": "news" if kind == "news" else "general"}
    if time_range:
        params["time_range"] = time_range
    req = urllib.request.Request(f"{SEARXNG_URL}?{urllib.parse.urlencode(params)}",
                                 headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=12) as r:
        data = json.load(r)
    seen, out = set(), []
    for i in data.get("results", []):
        url = i.get("url")
        if not url or url in seen:
            continue
        seen.add(url)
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


def web_search(query, type="web", time_range=None, max_results=8, safesearch=1, **_):
    query = str(query or "").strip()
    if not query:
        raise ToolError("query is empty")
    kind = "news" if type == "news" else "web"
    n = max(1, min(15, int(max_results or 8)))
    tl = TIMELIMIT.get(time_range)
    errors = []
    try:
        res = _searxng(query, kind, n, time_range, safesearch)
        if res:
            return {"engine": "searxng", "results": res}
    except Exception as e:
        errors.append(f"searxng: {str(e)[:60]}")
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
        if getattr(ip, "ipv4_mapped", None):
            ip = ip.ipv4_mapped
        if not ip.is_global or ip.is_multicast:
            raise ToolError(f"{host} points to a private or local address, which is not allowed")
        ips.append(str(ip))
    return ips[0]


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


def _download(url):
    req = urllib.request.Request(url, headers={
        "User-Agent": UA, "Accept": "text/html,application/xhtml+xml,application/pdf,text/plain,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9"})
    try:
        with _OPENER.open(req, timeout=20) as r:
            data = r.read(MAX_DOWNLOAD + 1)
            return r.geturl(), r.headers.get_content_type(), r.headers.get_content_charset(), data
    except urllib.error.HTTPError as e:
        raise ToolError(f"the site answered {e.code} {e.reason}")
    except urllib.error.URLError as e:
        reason = e.reason if isinstance(e.reason, (str, ToolError)) else str(e.reason)
        raise ToolError(f"could not load the page: {reason}")
    except (socket.timeout, TimeoutError):
        raise ToolError("the site took too long to respond")


def fetch_url(url, start=0, **_):
    url = str(url or "").strip()
    if not urllib.parse.urlsplit(url).scheme:
        url = "https://" + url
    if urllib.parse.urlsplit(url).scheme not in ("http", "https"):
        raise ToolError("only http and https URLs can be read")
    final, ctype, charset, data = _download(url)
    truncated = len(data) > MAX_DOWNLOAD
    title = None
    if ctype == "application/pdf" or data[:5] == b"%PDF-":
        reader = PdfReader(io.BytesIO(data))
        title = (reader.metadata or {}).get("/Title") if reader.metadata else None
        text = "\n\n".join(f"[page {i + 1}]\n{(p.extract_text() or '').strip()}" for i, p in enumerate(reader.pages))
    elif ctype in ("text/html", "application/xhtml+xml") or data.lstrip()[:15].lower().startswith((b"<!doctype", b"<html")):
        text = trafilatura.extract(data, output_format="markdown", include_links=True, include_tables=True,
                                   include_comments=False, favor_recall=True, url=final)
        meta = trafilatura.extract_metadata(data)
        title = meta.title if meta else None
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
    return {"url": final, "title": title, "total_chars": len(text), "start": start, "next_start": nxt,
            "download_truncated": truncated, "content": part}


# ---------------------------------------------------------------- dispatch
def run_tool(name, args, safesearch=1):
    """Returns (text_for_model, ui_info). safesearch comes from the user's settings, not the model."""
    args = {k: v for k, v in args.items() if k != "safesearch"}
    try:
        if name == "web_search":
            out = web_search(**args, safesearch=0 if safesearch == 0 else 1)
            text = json.dumps(out, ensure_ascii=False)
            ui = {"summary": f"{len(out['results'])} results",
                  "sources": [{"title": r.get("title") or r["url"], "url": r["url"]} for r in out["results"]]}
        elif name == "fetch_url":
            out = fetch_url(**args)
            head = (f"URL: {out['url']}\nTitle: {out['title'] or '-'}\n"
                    f"Characters {out['start']}–{out['start'] + len(out['content'])} of {out['total_chars']}"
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
