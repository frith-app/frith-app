import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"
DESKTOP_UI = ROOT / "desktop" / "ui"

# Both Uncut Sans (ascent 965, descent -235 => 1.20em; 'g' yMin -0.216em) and
# Inter (ascent 1984, descent -494 => 1.21em; 'g' yMin -0.216em) clip descenders
# and diacritics whenever a box has overflow: hidden / text-overflow: ellipsis
# and line-height < 1.25.
MIN_CLIPPED_LINE_HEIGHT = 1.25

# Single-character / numeric-only micro badges or non-text rules that intentionally
# center a glyph or digit inside a fixed box without truncation clipping.
EXEMPT_SELECTORS = {
    ".md-cite",
    ".vdur",
    ".gal-plus",
    ".chip .fav.blank",
    ".cx-ico.letter, .slash-ico.letter, .approve-ico.letter",
    ".cx-ico.big.letter",
    ".step summary span.step-app",
    ".chart text",
    "#view-settings .notify-steps li::before",
    "#view-settings .imp-n",
    ".kpi .value",
    ".work-group h3 .n",
}


def _strip_comments(css: str) -> str:
    return re.sub(r"/\*.*?\*/", "", css, flags=re.S)


def _iter_css_blocks(css: str):
    """Yield (selector, body) pairs for leaf rule blocks (flattening @media/@container)."""
    css = _strip_comments(css)
    i = 0
    n = len(css)
    while i < n:
        brace = css.find("{", i)
        if brace == -1:
            break
        sel = css[i:brace].strip()
        depth = 1
        j = brace + 1
        while j < n and depth > 0:
            if css[j] == "{":
                depth += 1
            elif css[j] == "}":
                depth -= 1
            j += 1
        body = css[brace + 1 : j - 1]
        if sel.startswith("@"):
            if not sel.startswith("@keyframes") and not sel.startswith("@font-"):
                yield from _iter_css_blocks(body)
        else:
            yield sel, body
        i = j


def _extract_line_heights(body: str):
    vals = []
    for m in re.finditer(r"line-height\s*:\s*([0-9.]+)\s*(?:;|!|$)", body):
        vals.append(float(m.group(1)))
    for m in re.finditer(r"(?:^|[;\s])font\s*:[^;{}]+?/([0-9.]+)(?=\s)", body):
        vals.append(float(m.group(1)))
    return vals


class TextClippingTest(unittest.TestCase):
    def test_no_tight_line_height_with_text_truncation(self):
        css_files = sorted(STATIC.glob("*.css")) + sorted(DESKTOP_UI.glob("*.css"))
        for path in css_files:
            if "vendor" in path.parts:
                continue
            css = path.read_text(encoding="utf-8")
            for sel, body in _iter_css_blocks(css):
                if sel in EXEMPT_SELECTORS:
                    continue
                truncates = bool(
                    re.search(r"text-overflow\s*:\s*ellipsis|line-clamp\s*:|overflow-y\s*:\s*hidden", body)
                )
                if not truncates:
                    continue
                for lh in _extract_line_heights(body):
                    self.assertGreaterEqual(
                        lh,
                        MIN_CLIPPED_LINE_HEIGHT,
                        f"{path.name}: selector {sel!r} truncates/clips text with line-height {lh} < {MIN_CLIPPED_LINE_HEIGHT}",
                    )

    def test_shared_and_header_controls_do_not_inherit_clipping_line_height(self):
        shiel = (STATIC / "shiel.css").read_text(encoding="utf-8")
        checked = {
            ".title",
            ".btn, .btn-primary, .btn-quiet, .btn-danger, .btn-accent",
            ".btn-ground, .btn-ground-quiet",
            ".pill",
            ".chip",
            ".segmented span, .segmented button",
            ".toast-action",
        }
        found = set()
        for sel, body in _iter_css_blocks(shiel):
            if sel in checked:
                found.add(sel)
                for lh in _extract_line_heights(body):
                    self.assertGreaterEqual(
                        lh,
                        MIN_CLIPPED_LINE_HEIGHT,
                        f"shiel.css: {sel!r} has line-height {lh} < {MIN_CLIPPED_LINE_HEIGHT}",
                    )
        self.assertEqual(found, checked)

        settings = (STATIC / "settings.css").read_text(encoding="utf-8")
        for sel, body in _iter_css_blocks(settings):
            if sel == "#view-settings .set-head h1":
                for lh in _extract_line_heights(body):
                    self.assertGreaterEqual(
                        lh,
                        MIN_CLIPPED_LINE_HEIGHT,
                        f"settings.css: {sel!r} has line-height {lh} < {MIN_CLIPPED_LINE_HEIGHT}",
                    )

        sidepanel = (STATIC / "sidepanel.css").read_text(encoding="utf-8")
        for sel, body in _iter_css_blocks(sidepanel):
            if sel == ".sp-chip":
                for lh in _extract_line_heights(body):
                    self.assertGreaterEqual(lh, MIN_CLIPPED_LINE_HEIGHT)

        connectors = (STATIC / "connectors.css").read_text(encoding="utf-8")
        for sel, body in _iter_css_blocks(connectors):
            if sel == ".slash-hint":
                for lh in _extract_line_heights(body):
                    self.assertGreaterEqual(lh, MIN_CLIPPED_LINE_HEIGHT)

        chat = (STATIC / "chat.css").read_text(encoding="utf-8")
        for sel, body in _iter_css_blocks(chat):
            if sel in (".actions", ".versions .vmodel", ".gal-src"):
                for lh in _extract_line_heights(body):
                    self.assertGreaterEqual(lh, MIN_CLIPPED_LINE_HEIGHT)
