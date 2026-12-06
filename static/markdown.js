// Safe Markdown -> HTML for chat replies, with math, code highlighting, diagrams,
// images and video embeds.
//
// Safety rule: model text is never inserted as HTML. Inline syntax is cut out of the raw
// text into "slots" holding finished HTML (every value escaped when the slot is built);
// only plain text is left between slots, which is escaped and then given emphasis.
// No pattern is ever run over HTML this file generated.
(function () {
  "use strict";
  const esc = (s) => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  const SLOT = "\u0000";
  const COPY_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V6a2 2 0 00-2-2H6a2 2 0 00-2 2v8a2 2 0 002 2h2"/></svg>';
  const MAX_DEPTH = 6;

  // ---------------------------------------------------------------- urls & embeds
  function webUrl(u) {
    const url = String(u || "").trim();
    return /^https?:\/\/[^\s]+$/i.test(url) ? url : null;
  }
  function safeHref(u) {
    const url = String(u || "").trim();
    return /^(https?:|mailto:)/i.test(url) ? url : null;
  }
  const YT = /^(?:https?:\/\/)?(?:www\.|m\.|music\.)?(?:youtube(?:-nocookie)?\.com\/(?:watch\?(?:[^#\s]*&)?v=|embed\/|shorts\/|live\/)|youtu\.be\/)([\w-]{11})/i;
  const VIMEO = /^(?:https?:\/\/)?(?:www\.|player\.)?vimeo\.com\/(?:video\/)?(\d{6,12})(?:[/?#]|$)/i;
  function embedFor(u) {
    let m = YT.exec(u || "");
    if (m) return { provider: "YouTube", embed: `https://www.youtube-nocookie.com/embed/${m[1]}`, thumb: `https://i.ytimg.com/vi/${m[1]}/hqdefault.jpg` };
    m = VIMEO.exec(u || "");
    if (m) return { provider: "Vimeo", embed: `https://player.vimeo.com/video/${m[1]}?dnt=1`, thumb: null };
    return null;
  }
  // the same address however it is percent-encoded (models often write "(" where results had "%28")
  function urlKey(u) {
    let s = String(u || "").trim();
    try { s = decodeURI(s); } catch {}
    return s.replace(/%2[89]/gi, (m) => (m.toLowerCase() === "%28" ? "(" : ")"));
  }
  const imgSrc = (url, w) => (window.Api ? window.Api.imgUrl(url, w) : "");
  // Signed proxy addresses for the pictures this reply's tools returned (set per render).
  let images = null;

  // ---------------------------------------------------------------- memos (rendering repeats while streaming)
  function memo(limit) {
    const m = new Map();
    return (key, make) => {
      if (m.has(key)) return m.get(key);
      const v = make();
      m.set(key, v);
      if (m.size > limit) m.delete(m.keys().next().value);
      return v;
    };
  }
  const mathMemo = memo(500), codeMemo = memo(200);

  function math(tex, display) {
    if (!window.katex) return `<code class="math-src">${esc(tex)}</code>`;
    return mathMemo((display ? "D" : "I") + tex, () => {
      try {
        return window.katex.renderToString(tex, { displayMode: display, throwOnError: false, strict: "ignore", trust: false, maxSize: 20, maxExpand: 500, output: "htmlAndMathml" });
      } catch { return `<code class="math-src">${esc(tex)}</code>`; }
    });
  }

  function highlight(code, lang) {
    const h = window.hljs;
    if (!h || !lang || !h.getLanguage(lang) || code.length > 60000) return esc(code);
    return codeMemo(lang + "\u0001" + code, () => {
      try { return h.highlight(code, { language: lang, ignoreIllegals: true }).value; } catch { return esc(code); }
    });
  }

  // ---------------------------------------------------------------- inline
  // Finds "[text](url "title")" starting at s[i] === "[". Allows balanced parentheses in
  // the URL, as in Wikipedia links. Returns {text, url, end} or null.
  function parseLink(s, i) {
    let depth = 0, j = i;
    for (; j < s.length; j++) {
      const ch = s[j];
      if (ch === "\\") { j++; continue; }
      if (ch === "\n" && s[j + 1] === "\n") return null;
      if (ch === "[") depth++;
      else if (ch === "]" && --depth === 0) break;
    }
    if (j >= s.length || s[j + 1] !== "(") return null;
    const text = s.slice(i + 1, j);
    let k = j + 2, par = 0, url = "";
    while (k < s.length && s[k] === " ") k++;
    if (s[k] === "<") {                       // [x](<url with spaces>)
      const close = s.indexOf(">", k);
      if (close < 0) return null;
      url = s.slice(k + 1, close); k = close + 1;
    } else {
      const startUrl = k;
      for (; k < s.length; k++) {
        const ch = s[k];
        if (ch === "(") par++;
        else if (ch === ")") { if (par === 0) break; par--; }
        else if (/\s/.test(ch)) break;
      }
      url = s.slice(startUrl, k);
    }
    while (k < s.length && s[k] === " ") k++;
    if (s[k] === '"' || s[k] === "'") {       // optional title: skipped
      const q = s[k], close = s.indexOf(q, k + 1);
      if (close < 0) return null;
      k = close + 1;
      while (k < s.length && s[k] === " ") k++;
    }
    if (s[k] !== ")") return null;
    return { text, url, end: k + 1 };
  }

  // Bare URL at s[i]: stops at whitespace/quotes/angle brackets, drops trailing punctuation
  // and closing parentheses that have no matching opening one inside the URL.
  function bareUrlAt(s, i) {
    const m = /^https?:\/\/[^\s<>"'`\u0000]+/i.exec(s.slice(i, i + 3000));
    if (!m) return null;
    let url = m[0];
    for (;;) {
      const last = url[url.length - 1];
      if (/[.,;:!?*_~]/.test(last)) { url = url.slice(0, -1); continue; }
      if (last === ")" && (url.match(/\(/g) || []).length < (url.match(/\)/g) || []).length) { url = url.slice(0, -1); continue; }
      if (last === "]" && !url.includes("[")) { url = url.slice(0, -1); continue; }
      break;
    }
    return url.length > 10 ? url : null;
  }

  // Only pictures a tool returned (and the server signed) are loaded. Any other image URL in a
  // reply becomes a link, so a reply can't make the page fetch an address with data in it.
  function figure(alt, url, opts = {}) {
    const src = webUrl(url);
    if (!src) return esc(alt || "");
    const signed = images?.get(urlKey(src));
    if (!signed) {
      return `<a class="md-img-link" href="${esc(src)}" target="_blank" rel="noopener noreferrer">${esc(alt || "Image")}</a>`;
    }
    return `<span class="md-figure${opts.inline ? " inline" : ""}"><img src="${esc(imgSrc(signed, opts.w || 900))}" data-full="${esc(signed)}" data-orig="${esc(src)}" alt="${esc(alt || "")}" loading="lazy" decoding="async">${
      alt ? `<span class="md-cap">${esc(alt)}</span>` : ""}</span>`;
  }

  function inline(src, depth = 0) {
    const slots = [];
    const put = (html) => { slots.push(html); return SLOT + (slots.length - 1) + SLOT; };
    let out = "", i = 0;
    const s = src;
    while (i < s.length) {
      const ch = s[i];
      // inline math \( ... \)
      if (ch === "\\" && s[i + 1] === "(") {
        const close = s.indexOf("\\)", i + 2);
        if (close > 0) { out += put(math(s.slice(i + 2, close), false)); i = close + 2; continue; }
      }
      // escaped punctuation
      if (ch === "\\" && /[\\`*_{}\[\]()#+\-.!|$~<>]/.test(s[i + 1] || "")) { out += put(esc(s[i + 1])); i += 2; continue; }
      // code span
      if (ch === "`") {
        const run = /^`+/.exec(s.slice(i))[0];
        const close = s.indexOf(run, i + run.length);
        if (close > 0) {
          const code = s.slice(i + run.length, close).replace(/^ (.*) $/s, "$1");
          out += put(`<code>${esc(code)}</code>`); i = close + run.length; continue;
        }
        out += run; i += run.length; continue;
      }
      // $$...$$ inside a line
      if (ch === "$" && s[i + 1] === "$") {
        const close = s.indexOf("$$", i + 2);
        if (close > i + 2) { out += put(math(s.slice(i + 2, close), true)); i = close + 2; continue; }
      }
      // inline math $...$ (pandoc rule: no space inside the delimiters, closing $ not followed by a digit)
      if (ch === "$" && s[i + 1] && !/[\s$]/.test(s[i + 1])) {
        let j = i + 1;
        for (; j < s.length; j++) {
          if (s[j] === "\\") { j++; continue; }
          if (s[j] === "\n") { j = s.length; break; }
          if (s[j] === "$") break;
        }
        if (j < s.length && !/\s/.test(s[j - 1]) && !/\d/.test(s[j + 1] || "")) {
          out += put(math(s.slice(i + 1, j), false)); i = j + 1; continue;
        }
      }
      // image
      if (ch === "!" && s[i + 1] === "[") {
        const l = parseLink(s, i + 1);
        if (l) { out += put(figure(l.text, l.url, { inline: true })); i = l.end; continue; }
      }
      // link
      if (ch === "[" && depth < 2) {
        const l = parseLink(s, i);
        if (l) {
          const href = safeHref(l.url);
          const cite = /^\[?\d{1,3}\]?$/.test(l.text.trim());
          if (href) {
            out += put(`<a href="${esc(href)}" target="_blank" rel="noopener noreferrer"${cite ? ' class="cite"' : ""}>${
              cite ? esc(l.text.trim().replace(/[\[\]]/g, "")) : inline(l.text, depth + 1)}</a>`);
          } else out += put(inline(l.text, depth + 1));
          i = l.end; continue;
        }
      }
      // autolink <https://...>
      if (ch === "<") {
        const m = /^<(https?:\/\/[^\s<>]+)>/i.exec(s.slice(i, i + 3000));
        if (m) { out += put(`<a href="${esc(m[1])}" target="_blank" rel="noopener noreferrer">${esc(m[1])}</a>`); i += m[0].length; continue; }
      }
      // bare URL
      if ((ch === "h" || ch === "H") && (i === 0 || /[\s(\[{>"'*_]/.test(s[i - 1]))) {
        const url = bareUrlAt(s, i);
        if (url) { out += put(`<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(url)}</a>`); i += url.length; continue; }
      }
      out += ch; i++;
    }
    // only plain text and slot markers remain
    const h = esc(out)
      .replace(/\*\*\*(?=\S)([^*\n]*?\S)\*\*\*/g, "<strong><em>$1</em></strong>")
      .replace(/\*\*(?=\S)([^*\n]*?\S)\*\*/g, "<strong>$1</strong>")
      .replace(/(^|[^\w])__(?=\S)([^_\n]*?\S)__(?!\w)/g, "$1<strong>$2</strong>")
      .replace(/(^|[^*\w])\*(?=[^*\s])([^*\n]*?[^*\s]|[^*\s])\*(?!\w)/g, "$1<em>$2</em>")
      .replace(/(^|[^_\w])_(?=[^_\s])([^_\n]*?[^_\s]|[^_\s])_(?!\w)/g, "$1<em>$2</em>")
      .replace(/~~(?=\S)([^~\n]*?\S)~~/g, "<del>$1</del>");
    return h.replace(/\u0000(\d+)\u0000/g, (_, n) => slots[+n] ?? "");
  }

  // ---------------------------------------------------------------- blocks
  const isTableSep = (l) => l.includes("|") && /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/.test(l);
  const splitRow = (l) => {
    // split on | that is not inside `code` or escaped
    const cells = []; let cur = "", tick = false;
    const t = l.trim().replace(/^\|/, "").replace(/\|$/, "");
    for (let i = 0; i < t.length; i++) {
      const c = t[i];
      if (c === "\\" && t[i + 1] === "|") { cur += "\\|"; i++; continue; }
      if (c === "`") tick = !tick;
      if (c === "|" && !tick) { cells.push(cur.trim()); cur = ""; continue; }
      cur += c;
    }
    cells.push(cur.trim());
    return cells;
  };
  const listRe = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/;
  const imageLineRe = /^\s*!\[/;

  function renderList(items) {
    let html = "";
    const stack = [];
    for (const it of items) {
      while (stack.length && it.indent < stack[stack.length - 1].indent) html += `</li></${stack.pop().tag}>`;
      const top = stack[stack.length - 1];
      if (!top || it.indent > top.indent) {
        const tag = it.ordered ? "ol" : "ul";
        const start = it.ordered && it.num !== 1 && !top ? ` start="${it.num}"` : "";
        html += `<${tag}${start}><li>`;
        stack.push({ indent: it.indent, tag });
      } else html += "</li><li>";
      const task = /^\[([ xX])\]\s+(.*)$/.exec(it.text);
      html += task ? `<span class="task${task[1] !== " " ? " done" : ""}" aria-hidden="true"></span>${inline(task[2])}` : inline(it.text);
    }
    while (stack.length) html += `</li></${stack.pop().tag}>`;
    return html;
  }

  // A paragraph that is only a video link becomes a player; one made only of images becomes a gallery.
  function specialParagraph(lines) {
    if (lines.length === 1) {
      const t = lines[0].trim().replace(/^<(.*)>$/, "$1");
      const md = /^\[([^\]]*)\]\((\S+)\)$/.exec(t);
      const url = md ? md[2] : t;
      const e = webUrl(url) && embedFor(url);
      if (e) return videoBlock(url, e, md ? md[1] : "");
    }
    if (lines.every((l) => imageLineRe.test(l))) {
      const figs = [];
      for (const l of lines) {
        const t = l.trim();
        const p = parseLink(t, 1);
        if (!p || p.end !== t.length) return null;
        figs.push(figure(p.text, p.url, { w: lines.length > 1 ? 640 : 1000 }));
      }
      return `<div class="md-gallery n${Math.min(figs.length, 4)}">${figs.join("")}</div>`;
    }
    return null;
  }

  function videoBlock(url, e, label) {
    const t = e.thumb ? imgSrc(e.thumb, 640) : "";
    const thumb = t ? `<img src="${esc(t)}" alt="" loading="lazy" decoding="async">` : "";
    return `<div class="md-video" data-embed="${esc(e.embed)}">` +
      `<button type="button" class="md-play" aria-label="Play video${label ? ": " + esc(label) : ""}">${thumb}<span class="play-ico" aria-hidden="true"></span></button>` +
      `<a class="md-video-link" href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(label || "Watch on " + e.provider)}</a></div>`;
  }

  function render(src, depth = 0) {
    const lines = String(src || "").replace(/\r\n?/g, "\n").replace(/[\u0000-\u0008\u000B\u000C\u000E-\u001F]/g, "").split("\n");
    const out = [];
    let i = 0;
    let para = [];
    const flush = () => {
      if (!para.length) return;
      out.push(specialParagraph(para) ?? `<p>${para.map((l) => inline(l)).join("<br>")}</p>`);
      para = [];
    };

    while (i < lines.length) {
      const line = lines[i];

      const fence = line.match(/^\s*(`{3,}|~{3,})\s*([\w+#.-]*)/);
      if (fence) {
        flush();
        const marker = fence[1];
        const lang = (fence[2] || "").toLowerCase();
        const body = [];
        i++;
        let closed = false;
        while (i < lines.length) {
          if (lines[i].trim().startsWith(marker)) { closed = true; i++; break; }
          body.push(lines[i++]);
        }
        const code = body.join("\n");
        if (lang === "mermaid") {
          out.push(`<div class="mermaid-block${closed ? "" : " open"}"><pre class="mermaid-src">${esc(code)}</pre></div>`);
        } else if ((lang === "math" || lang === "latex") && closed) {
          out.push(`<div class="math-block">${math(code, true)}</div>`);
        } else {
          out.push(`<div class="code"><div class="code-head"><span class="code-lang">${esc(lang || "code")}</span><button type="button" data-copy aria-label="Copy code">${COPY_ICON}Copy</button></div><pre><code class="hljs">${highlight(code, lang)}</code></pre></div>`);
        }
        continue;
      }

      // display math: $$ ... $$ or \[ ... \] starting a line
      const dm = /^\s*(\$\$|\\\[)(.*)$/.exec(line);
      if (dm) {
        const close = dm[1] === "$$" ? "$$" : "\\]";
        const rest = dm[2];
        const endSame = rest.indexOf(close);
        if (endSame >= 0 && rest.slice(endSame + close.length).trim() === "") {
          flush(); out.push(`<div class="math-block">${math(rest.slice(0, endSame), true)}</div>`); i++; continue;
        }
        if (endSame < 0) {
          let j = i + 1;
          while (j < lines.length && !lines[j].includes(close)) j++;
          if (j < lines.length && j - i < 200) {
            flush();
            const tail = lines[j].slice(0, lines[j].indexOf(close));
            out.push(`<div class="math-block">${math([rest, ...lines.slice(i + 1, j), tail].join("\n"), true)}</div>`);
            i = j + 1; continue;
          }
        }
      }

      if (!line.trim()) { flush(); i++; continue; }

      const h = line.match(/^(#{1,6})\s+(.*?)\s*#*\s*$/);
      if (h) { flush(); const n = Math.min(h[1].length, 4); out.push(`<h${n}>${inline(h[2])}</h${n}>`); i++; continue; }

      if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(line)) { flush(); out.push("<hr>"); i++; continue; }

      if (/^\s*>/.test(line)) {
        flush();
        const q = [];
        while (i < lines.length && /^\s*>/.test(lines[i])) q.push(lines[i++].replace(/^\s*>\s?/, ""));
        out.push(depth < MAX_DEPTH ? `<blockquote>${render(q.join("\n"), depth + 1)}</blockquote>`
                                   : `<blockquote><p>${q.map((l) => inline(l)).join("<br>")}</p></blockquote>`);
        continue;
      }

      if (line.includes("|") && i + 1 < lines.length && isTableSep(lines[i + 1])) {
        flush();
        const head = splitRow(line);
        const aligns = splitRow(lines[i + 1]).map((c) => (/^:-+:$/.test(c) ? "center" : /-:$/.test(c) ? "right" : ""));
        i += 2;
        const rows = [];
        while (i < lines.length && lines[i].includes("|") && lines[i].trim()) rows.push(splitRow(lines[i++]));
        const al = (j) => (aligns[j] ? ` class="al-${aligns[j]}"` : "");
        out.push(`<div class="table-wrap"><table><thead><tr>${head.map((c, j) => `<th${al(j)}>${inline(c)}</th>`).join("")}</tr></thead><tbody>${
          rows.map((r) => `<tr>${head.map((_, j) => `<td${al(j)}>${inline(r[j] || "")}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`);
        continue;
      }

      if (listRe.test(line)) {
        flush();
        const items = [];
        while (i < lines.length) {
          const m = lines[i].match(listRe);
          if (m) {
            items.push({ indent: m[1].replace(/\t/g, "    ").length, ordered: /\d/.test(m[2]), num: parseInt(m[2], 10), text: m[3] });
            i++;
          } else if (lines[i].trim() && /^\s{2,}/.test(lines[i]) && items.length) {
            items[items.length - 1].text += " " + lines[i].trim();
            i++;
          } else if (!lines[i].trim() && i + 1 < lines.length && listRe.test(lines[i + 1])) {
            i++;
          } else break;
        }
        out.push(renderList(items));
        continue;
      }

      para.push(line);
      i++;
    }
    flush();
    return out.join("");
  }

  // opts.images: Map of image URL -> signed proxy address (from the reply's tool results)
  function safeRender(src, opts = {}) {
    images = opts.images instanceof Map ? opts.images : null;
    try { return render(src); }
    catch (e) { console.error("markdown", e); return `<p>${esc(src).replace(/\n/g, "<br>")}</p>`; }
    finally { images = null; }
  }

  // ---------------------------------------------------------------- after insertion
  let mermaidLoading = null, mermaidN = 0;
  const drawn = new Map();   // theme + source -> svg
  function loadMermaid() {
    if (window.mermaid) return Promise.resolve(window.mermaid);
    if (!mermaidLoading) {
      mermaidLoading = new Promise((res, rej) => {
        const s = document.createElement("script");
        s.src = "vendor/mermaid-12.4.1.min.js";
        s.onload = () => res(window.mermaid);
        s.onerror = () => { mermaidLoading = null; rej(new Error("diagram library failed to load")); };
        document.head.append(s);
      });
    }
    return mermaidLoading;
  }
  const cssVar = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
  const themeKey = () => (document.documentElement.dataset.resolvedTheme === "dark" ? "d" : "l");

  let queue = Promise.resolve();   // mermaid renders one diagram at a time
  function drawMermaid(block) {
    block.classList.add("drawing");
    queue = queue.then(async () => {
      const src = block.querySelector(".mermaid-src")?.textContent || "";
      const key = themeKey() + src;
      try {
        let svg = drawn.get(key);
        if (!svg) {
          const mm = await loadMermaid();
          const dark = themeKey() === "d";
          mm.initialize({
            startOnLoad: false, securityLevel: "strict", theme: "base", fontFamily: cssVar("--font"),
            // hex tokens only: mermaid derives its other colours from these
            themeVariables: {
              darkMode: dark, background: cssVar("--tile"), primaryColor: cssVar("--raised"), primaryBorderColor: cssVar("--faint"),
              primaryTextColor: cssVar("--ink"), lineColor: cssVar("--muted"), secondaryColor: cssVar("--tile-2"),
              tertiaryColor: cssVar("--sunk"), edgeLabelBackground: cssVar("--tile"), clusterBkg: cssVar("--tile-2"), fontSize: "14px",
            },
          });
          ({ svg } = await mm.render(`mmd${++mermaidN}`, src));
          drawn.set(key, svg);
          if (drawn.size > 60) drawn.delete(drawn.keys().next().value);
        }
        if (block.isConnected) { block.innerHTML = svg; block.classList.add("drawn"); }
      } catch {
        block.classList.add("failed");
        if (!block.querySelector(".mermaid-err")) {
          const p = document.createElement("p");
          p.className = "mermaid-err"; p.textContent = "This diagram couldn't be drawn, so its source is shown instead.";
          block.append(p);
        }
      } finally { block.classList.remove("drawing"); }
    });
  }

  // Call after inserting rendered HTML. final = the message is complete.
  function enhance(root, { final = true } = {}) {
    for (const img of root.querySelectorAll(".md-figure img:not([data-wired])")) {
      img.dataset.wired = "1";
      const fig = img.closest(".md-figure");
      const fail = () => {
        // show a plain link to the image instead of a broken picture
        const a = document.createElement("a");
        a.href = img.dataset.orig; a.target = "_blank"; a.rel = "noopener noreferrer";
        a.textContent = img.alt || "Image";
        a.className = "md-img-failed";
        if (fig.isConnected) fig.replaceWith(a);
      };
      const sized = () => { if (img.naturalWidth) fig.style.setProperty("--ar", (img.naturalWidth / img.naturalHeight).toFixed(3)); };
      if (img.complete) { if (img.naturalWidth) sized(); else if (img.currentSrc) fail(); }
      img.addEventListener("error", fail, { once: true });
      img.addEventListener("load", sized, { once: true });
    }
    for (const block of root.querySelectorAll(".mermaid-block:not(.drawn):not(.failed):not(.open):not(.drawing)")) {
      const hit = drawn.get(themeKey() + (block.querySelector(".mermaid-src")?.textContent || ""));
      if (hit) { block.innerHTML = hit; block.classList.add("drawn"); continue; }
      if (final) drawMermaid(block);
    }
  }

  // Video facades turn into players when clicked (one listener for the whole page).
  document.addEventListener("click", (e) => {
    const btn = e.target.closest(".md-play, .vcard-play");
    if (!btn) return;
    const box = btn.closest("[data-embed]");
    const embed = box?.dataset.embed;
    if (!embed || !/^https:\/\/(www\.youtube-nocookie\.com|player\.vimeo\.com)\//.test(embed)) return;
    e.preventDefault();
    const f = document.createElement("iframe");
    f.src = embed + (embed.includes("?") ? "&" : "?") + "autoplay=1";
    f.allow = "autoplay; encrypted-media; picture-in-picture; fullscreen";
    f.allowFullscreen = true;
    f.referrerPolicy = "strict-origin-when-cross-origin";
    f.title = box.querySelector("a, .vcard-title")?.textContent || "Video";
    f.className = "md-frame";
    btn.replaceWith(f);
    box.classList.add("playing");
  });

  window.renderMarkdown = safeRender;
  window.enhanceMarkdown = enhance;
  window.Embeds = { embedFor, webUrl, esc, urlKey };
})();
