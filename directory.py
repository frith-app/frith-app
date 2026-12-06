"""Where Connectors finds things to install: MCP servers, skills and Claude-style plugins.

- MCP servers: a curated list of well-known remote servers, and the official MCP Registry
  (registry.modelcontextprotocol.io) for search.
- Skills: a featured list from anthropics/skills, and skills.sh for search.
- Plugins: Claude plugin marketplaces (marketplace.json in a GitHub repo).
- GitHub: parsing links, listing a repo's files (one trees API call) and reading files (raw).

Only public, fixed services are contacted, through fetch_url's opener (public addresses only).
Results are cached in memory for a few minutes.
"""
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import tools

UA = "frith-connectors/1.0"
REGISTRY = "https://registry.modelcontextprotocol.io/v0.1/servers"
SKILLS_SEARCH = "https://skills.sh/api/search"
MARKETPLACES = [
    {"id": "claude-plugins-official", "repo": "anthropics/claude-plugins-official", "ref": "main",
     "title": "Claude plugins (official directory)"},
    {"id": "anthropic-agent-skills", "repo": "anthropics/skills", "ref": "main", "title": "Anthropic skills"},
]
GITHUB_TOKEN = (os.environ.get("FRITH_GITHUB_TOKEN") or os.environ.get("QWEN4_GITHUB_TOKEN")) or ""

# Remote MCP servers people use most, each answered an MCP initialize on 2026-12-05.
# auth: "none" works as is; "oauth" signs in from the window; "token" needs a key or token in a header.
FEATURED_MCP = [
    {"id": "notion", "title": "Notion", "url": "https://mcp.notion.com/mcp", "auth": "oauth", "site": "notion.so",
     "description": "Search, read and edit pages and databases in your Notion workspace."},
    {"id": "linear", "title": "Linear", "url": "https://mcp.linear.app/mcp", "auth": "oauth", "site": "linear.app",
     "description": "Find, create and update issues, projects and comments in Linear."},
    {"id": "github", "title": "GitHub", "url": "https://api.githubcopilot.com/mcp/", "auth": "token", "site": "github.com",
     "token_hint": "A GitHub personal access token (Settings → Developer settings → Personal access tokens).",
     "description": "Repositories, issues, pull requests, code search and Actions on GitHub."},
    {"id": "atlassian", "title": "Atlassian", "url": "https://mcp.atlassian.com/v1/mcp", "auth": "oauth",
     "site": "atlassian.com", "description": "Jira issues and Confluence pages: search, create and update."},
    {"id": "sentry", "title": "Sentry", "url": "https://mcp.sentry.dev/mcp", "auth": "oauth", "site": "sentry.io",
     "description": "Look into errors, issues and releases in your Sentry projects."},
    {"id": "asana", "title": "Asana", "url": "https://mcp.asana.com/v2/mcp", "auth": "oauth", "site": "asana.com",
     "description": "Tasks, projects and goals in Asana."},
    {"id": "huggingface", "title": "Hugging Face", "url": "https://huggingface.co/mcp", "auth": "none",
     "site": "huggingface.co", "description": "Search models, datasets, Spaces and papers on the Hugging Face Hub."},
    {"id": "context7", "title": "Context7", "url": "https://mcp.context7.com/mcp", "auth": "none", "site": "context7.com",
     "description": "Up-to-date documentation and code examples for thousands of libraries."},
    {"id": "deepwiki", "title": "DeepWiki", "url": "https://mcp.deepwiki.com/mcp", "auth": "none", "site": "deepwiki.com",
     "description": "Ask questions about any public GitHub repository and read its generated wiki."},
    {"id": "cloudflare-docs", "title": "Cloudflare Docs", "url": "https://docs.mcp.cloudflare.com/mcp", "auth": "none",
     "site": "cloudflare.com", "description": "Search Cloudflare's developer documentation."},
    {"id": "exa", "title": "Exa", "url": "https://mcp.exa.ai/mcp", "auth": "none", "site": "exa.ai",
     "description": "Neural web search and page contents from Exa."},
    {"id": "gitmcp-docs", "title": "GitMCP", "url": "https://gitmcp.io/docs", "auth": "none", "site": "gitmcp.io",
     "description": "Documentation of any GitHub project, fetched on demand."},
    {"id": "stripe", "title": "Stripe", "url": "https://mcp.stripe.com", "auth": "oauth", "site": "stripe.com",
     "description": "Customers, payments, invoices and Stripe's docs."},
    {"id": "vercel", "title": "Vercel", "url": "https://mcp.vercel.com", "auth": "oauth", "site": "vercel.com",
     "description": "Projects, deployments and logs on Vercel."},
    {"id": "supabase", "title": "Supabase", "url": "https://mcp.supabase.com/mcp", "auth": "oauth", "site": "supabase.com",
     "description": "Databases, tables, SQL and edge functions in your Supabase projects."},
    {"id": "canva", "title": "Canva", "url": "https://mcp.canva.com/mcp", "auth": "oauth", "site": "canva.com",
     "description": "Find, create and export Canva designs."},
    {"id": "monday", "title": "monday.com", "url": "https://mcp.monday.com/mcp", "auth": "oauth", "site": "monday.com",
     "description": "Boards, items and updates in monday.com."},
    {"id": "intercom", "title": "Intercom", "url": "https://mcp.intercom.com/mcp", "auth": "oauth", "site": "intercom.com",
     "description": "Conversations, contacts and help-center articles in Intercom."},
    {"id": "webflow", "title": "Webflow", "url": "https://mcp.webflow.com/mcp", "auth": "oauth", "site": "webflow.com",
     "description": "Sites, pages and CMS collections in Webflow."},
    {"id": "box", "title": "Box", "url": "https://mcp.box.com", "auth": "oauth", "site": "box.com",
     "description": "Search and read files and folders in Box."},
]

FEATURED_SKILLS = [
    ("anthropics/skills", "pdf", "Read, fill, merge and split PDF files."),
    ("anthropics/skills", "docx", "Create and edit Word documents with tracked changes and comments."),
    ("anthropics/skills", "xlsx", "Spreadsheets: formulas, formatting, charts and data analysis."),
    ("anthropics/skills", "pptx", "Build and edit PowerPoint decks."),
    ("anthropics/skills", "frontend-design", "Distinctive, production-grade web interfaces."),
    ("anthropics/skills", "skill-creator", "Write new skills and improve existing ones."),
    ("anthropics/skills", "mcp-builder", "Design and build MCP servers."),
    ("anthropics/skills", "doc-coauthoring", "Co-write documents in structured passes."),
    ("anthropics/skills", "internal-comms", "Status reports, newsletters and company updates."),
    ("anthropics/skills", "brand-guidelines", "Apply brand colors and type to anything you make."),
    ("anthropics/skills", "canvas-design", "Posters and visual art with a design philosophy."),
    ("anthropics/skills", "algorithmic-art", "Generative art with p5.js."),
    ("anthropics/skills", "theme-factory", "Ready-made themes for slides, docs and pages."),
    ("anthropics/skills", "webapp-testing", "Test local web apps with Playwright."),
]


class DirectoryError(Exception):
    pass


_cache = {}
_cache_lock = threading.Lock()


def _cached(key, ttl, fn):
    now = time.time()
    with _cache_lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
    val = fn()
    with _cache_lock:
        if len(_cache) > 500:
            _cache.clear()
        _cache[key] = (now, val)
    return val


def _get(url, accept="application/json", limit=4 * 1024 * 1024, headers=None):
    h = {"Accept": accept, "User-Agent": UA, **(headers or {})}
    req = urllib.request.Request(url, headers=h)
    try:
        with tools._OPENER.open(req, timeout=20) as r:
            data = r.read(limit + 1)
    except urllib.error.HTTPError as e:
        if e.code == 403 and "api.github.com" in url:
            raise DirectoryError("GitHub's hourly limit for this server is used up. Try again later.")
        if e.code == 404:
            raise DirectoryError("not found")
        raise DirectoryError(f"{urllib.parse.urlsplit(url).hostname} answered {e.code}")
    except (urllib.error.URLError, tools.ToolError, OSError) as e:
        raise DirectoryError(f"couldn't reach {urllib.parse.urlsplit(url).hostname} ({type(e).__name__})")
    if len(data) > limit:
        raise DirectoryError("the file is too large")
    return data


def _json(url, **kw):
    try:
        return json.loads(_get(url, **kw))
    except ValueError:
        raise DirectoryError(f"{urllib.parse.urlsplit(url).hostname} didn't answer with JSON")


# ---------------------------------------------------------------- MCP servers
def _transport(t):
    return "sse" if t == "sse" else "http"


def registry_search(q, allow_stdio=False):
    q = str(q or "").strip()[:100]
    params = {"limit": "40", "version": "latest"}
    if q:
        params["search"] = q

    def fetch():
        return _json(f"{REGISTRY}?{urllib.parse.urlencode(params)}")
    data = _cached(("registry", q), 600, fetch)
    out, seen = [], set()
    for item in (data or {}).get("servers") or []:
        s = (item or {}).get("server") or {}
        meta = ((item or {}).get("_meta") or {}).get("io.modelcontextprotocol.registry/official") or {}
        if meta.get("status") not in (None, "active"):
            continue
        remotes = [r for r in s.get("remotes") or [] if isinstance(r, dict) and r.get("type") in ("streamable-http", "sse")
                   and str(r.get("url") or "").startswith("https://") and "{" not in str(r.get("url"))]
        pkgs = [p for p in s.get("packages") or [] if isinstance(p, dict) and p.get("registryType") == "npm"
                and (p.get("transport") or {}).get("type") == "stdio"] if allow_stdio else []
        if not remotes and not pkgs:
            continue
        key = remotes[0]["url"] if remotes else pkgs[0].get("identifier")
        if key in seen:
            continue
        seen.add(key)
        entry = {"id": str(s.get("name") or "")[:120], "title": str(s.get("title") or s.get("name", "").split("/")[-1])[:80],
                 "description": str(s.get("description") or "")[:400], "website": s.get("websiteUrl"),
                 "repo": (s.get("repository") or {}).get("url"), "version": s.get("version"), "source": "registry"}
        if remotes:
            r = remotes[0]
            entry.update(url=r["url"], transport=_transport(r["type"]),
                         headers=[{"name": h.get("name"), "description": str(h.get("description") or "")[:200],
                                   "required": bool(h.get("isRequired")), "secret": bool(h.get("isSecret")),
                                   "value": h.get("value") if not h.get("isSecret") else None}
                                  for h in r.get("headers") or [] if isinstance(h, dict) and h.get("name")])
            entry["auth"] = "token" if any(h["required"] for h in entry["headers"]) else "auto"
            entry["site"] = urllib.parse.urlsplit(s.get("websiteUrl") or r["url"]).hostname
        else:
            p = pkgs[0]
            entry.update(stdio={"command": "npx", "args": ["-y", f"{p['identifier']}@{p.get('version') or 'latest'}"]},
                         env=[{"name": v.get("name"), "description": str(v.get("description") or "")[:200],
                               "required": bool(v.get("isRequired")), "secret": bool(v.get("isSecret"))}
                              for v in p.get("environmentVariables") or [] if isinstance(v, dict) and v.get("name")],
                         auth="stdio", site=urllib.parse.urlsplit(s.get("websiteUrl") or "https://npmjs.com").hostname)
        out.append(entry)
    return out


def featured_mcp(q=""):
    q = str(q or "").strip().lower()
    return [dict(f, source="featured") for f in FEATURED_MCP
            if not q or q in f["title"].lower() or q in f["description"].lower() or q in f["id"]]


# ---------------------------------------------------------------- skills
def skills_search(q):
    q = str(q or "").strip()[:100]
    if not q:
        return featured_skills()

    def fetch():
        return _json(f"{SKILLS_SEARCH}?{urllib.parse.urlencode({'q': q, 'limit': 30})}")
    data = _cached(("skills", q), 600, fetch)
    out = []
    for s in (data or {}).get("skills") or []:
        src, sid = str(s.get("source") or ""), str(s.get("skillId") or "")
        if not re.fullmatch(r"[\w.-]+/[\w.-]+", src) or not sid:
            continue   # not on GitHub
        out.append({"source": src, "skill": sid, "name": str(s.get("name") or sid)[:80],
                    "installs": s.get("installs"), "url": f"https://github.com/{src}"})
    return out


def featured_skills():
    return [{"source": s, "skill": k, "name": k, "description": d, "url": f"https://github.com/{s}", "featured": True}
            for s, k, d in FEATURED_SKILLS]


# ---------------------------------------------------------------- GitHub
GH_LINK = re.compile(r"^https?://(?:www\.)?github\.com/([\w.-]+)/([\w.-]+?)(?:\.git)?(?:/(?:tree|blob)/([^/]+)(?:/(.*))?)?/?$")


def parse_github(url):
    """(owner, repo, ref, path) from a github.com link or "owner/repo[/path]"; None if it isn't one."""
    url = str(url or "").strip()
    m = GH_LINK.match(url)
    if m:
        path = (m.group(4) or "").strip("/")
        if path.endswith("SKILL.md"):
            path = path[:-len("SKILL.md")].rstrip("/")
        return m.group(1), m.group(2), m.group(3) or "HEAD", path
    m = re.fullmatch(r"([\w.-]+)/([\w.-]+)(?:/(.+))?", url)
    if m:
        return m.group(1), m.group(2), "HEAD", (m.group(3) or "").strip("/")
    return None


def _gh_headers():
    return {"Authorization": f"Bearer {GITHUB_TOKEN}"} if GITHUB_TOKEN else {}


def tree(owner, repo, ref="HEAD"):
    """[(path, size)] of every file in the repo at ref."""
    def fetch():
        d = _json(f"https://api.github.com/repos/{owner}/{repo}/git/trees/{urllib.parse.quote(ref, safe='')}?recursive=1",
                  accept="application/vnd.github+json", headers=_gh_headers())
        return [(t["path"], t.get("size") or 0) for t in d.get("tree") or [] if t.get("type") == "blob"]
    try:
        return _cached(("tree", owner, repo, ref), 600, fetch)
    except DirectoryError as e:
        if str(e) == "not found":
            raise DirectoryError(f"github.com/{owner}/{repo} wasn't found (or is private)")
        raise


def raw(owner, repo, ref, path, limit=512 * 1024):
    return _get(f"https://raw.githubusercontent.com/{owner}/{repo}/{urllib.parse.quote(ref, safe='')}/"
                f"{urllib.parse.quote(path)}", accept="*/*", limit=limit)


def find_skill_dir(files, skill):
    """The folder in a repo that holds the skill named `skill` (by folder name)."""
    dirs = [p[:-len("SKILL.md")].rstrip("/") for p, _ in files if p == "SKILL.md" or p.endswith("/SKILL.md")]
    for d in dirs:
        if d.rsplit("/", 1)[-1] == skill:
            return d
    return dirs[0] if len(dirs) == 1 else None


# ---------------------------------------------------------------- plugins
def marketplace(mid):
    mp = next((m for m in MARKETPLACES if m["id"] == mid), None)
    if not mp:
        raise DirectoryError("no such marketplace")
    owner, repo = mp["repo"].split("/")
    data = _cached(("market", mid), 3600, lambda: _json(
        f"https://raw.githubusercontent.com/{owner}/{repo}/{mp['ref']}/.claude-plugin/marketplace.json"))
    return mp, (data or {}).get("plugins") or []


def plugin_source(mp, entry):
    """(owner, repo, ref, path) of a marketplace entry's files, or None when they aren't on GitHub."""
    src = entry.get("source")
    owner, repo = mp["repo"].split("/")
    if isinstance(src, str):
        if src.startswith("./") or src == ".":
            return owner, repo, mp["ref"], src[2:].strip("/") if src != "." else ""
        return None
    if not isinstance(src, dict):
        return None
    kind = src.get("source")
    ref = src.get("sha") or src.get("ref") or "HEAD"
    if kind == "github" and re.fullmatch(r"[\w.-]+/[\w.-]+", str(src.get("repo") or "")):
        o, r = src["repo"].split("/")
        return o, r, ref, str(src.get("path") or "").strip("/")
    if kind in ("url", "git-subdir"):
        g = parse_github(str(src.get("url") or ""))
        if g:
            return g[0], g[1], ref, str(src.get("path") or g[3] or "").strip("/")
    return None


def plugins_search(q, mid=None):
    q = str(q or "").strip().lower()
    out = []
    for mp in MARKETPLACES:
        if mid and mp["id"] != mid:
            continue
        try:
            _mp, entries = marketplace(mp["id"])
        except DirectoryError:
            continue
        for e in entries:
            if not isinstance(e, dict) or not e.get("name"):
                continue
            text = f"{e.get('name')} {e.get('description') or ''} {e.get('category') or ''}".lower()
            if q and q not in text:
                continue
            author = e.get("author") if isinstance(e.get("author"), dict) else {}
            out.append({"marketplace": mp["id"], "marketplace_title": mp["title"], "name": str(e["name"])[:80],
                        "description": str(e.get("description") or "")[:400], "category": e.get("category"),
                        "author": author.get("name"), "homepage": e.get("homepage"),
                        "installable": plugin_source(mp, e) is not None})
    return out[:200]
