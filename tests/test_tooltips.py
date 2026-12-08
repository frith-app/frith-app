import pathlib
import re
import unittest
from html.parser import HTMLParser

ROOT = pathlib.Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"
DESKTOP_UI = ROOT / "desktop" / "ui"


class _ButtonAuditParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.elements = []

    def handle_starttag(self, tag, attrs):
        attr_map = dict(attrs)
        node = {
            "tag": tag.lower(),
            "attrs": attr_map,
            "has_svg": False,
            "text_parts": [],
        }
        self.stack.append(node)
        self.elements.append(node)
        if tag.lower() == "svg":
            for parent in self.stack[:-1]:
                parent["has_svg"] = True

    def handle_endtag(self, tag):
        tag = tag.lower()
        while self.stack:
            top = self.stack.pop()
            if top["tag"] == tag:
                break

    def handle_data(self, data):
        if not self.stack:
            return
        # Ignore text inside <svg> or hidden/sr-only/new-top-label spans
        for node in self.stack:
            cls = node["attrs"].get("class", "").split()
            if node["tag"] == "svg" or "sr-only" in cls or "new-top-label" in cls:
                return
            if node["attrs"].get("aria-hidden") == "true":
                return
        stripped = data.strip()
        if stripped:
            for node in self.stack:
                node["text_parts"].append(stripped)


class TooltipStandardTest(unittest.TestCase):
    def test_tooltip_css_uses_defined_island_tokens_and_disables_touch(self):
        shiel_css = (STATIC / "shiel.css").read_text(encoding="utf-8")
        defined_vars = set(re.findall(r"--([a-zA-Z0-9_-]+)\s*:", shiel_css))

        tip_css = (STATIC / "tooltip.css").read_text(encoding="utf-8")
        used_vars = set(re.findall(r"var\(--([a-zA-Z0-9_-]+)\)", tip_css))
        self.assertTrue(used_vars, "tooltip.css should use design tokens")
        missing = used_vars - defined_vars
        self.assertFalse(missing, f"tooltip.css references undefined CSS vars: {sorted(missing)}")

        self.assertIn("island", used_vars)
        self.assertIn("on-island", used_vars)
        self.assertNotIn("bg", used_vars)
        self.assertRegex(
            tip_css,
            r"@media\s*\(hover:\s*none\)\s*,\s*\(pointer:\s*coarse\)\s*\{[^}]*\.tooltip\s*\{[^}]*display:\s*none",
        )

    def test_tooltip_js_enforces_icon_only_and_touch_disable(self):
        tip_js = (STATIC / "tooltip.js").read_text(encoding="utf-8")
        self.assertIn("isIconOnlyButton", tip_js)
        self.assertIn("hasVisibleText", tip_js)
        self.assertIn("(hover: none), (pointer: coarse)", tip_js)
        self.assertIn("data-tooltip", tip_js)
        self.assertIn("touchstart", tip_js)

    def test_index_html_buttons_follow_tooltip_standard(self):
        html = (STATIC / "index.html").read_text(encoding="utf-8")
        parser = _ButtonAuditParser()
        parser.feed(html)

        for el in parser.elements:
            tag = el["tag"]
            attrs = el["attrs"]
            cls = attrs.get("class", "").split()
            is_button_like = (
                tag == "button"
                or attrs.get("role") == "button"
                or (tag in ("a", "label") and ("icon-btn" in cls or "attach" in cls))
            )
            if not is_button_like:
                continue

            # Never use native `title` on buttons in index.html
            self.assertNotIn(
                "title",
                attrs,
                f"Button <{tag} id={attrs.get('id')!r} class={attrs.get('class')!r}> must not have `title`",
            )

            has_label = bool(el["text_parts"])
            tip = attrs.get("data-tooltip")
            if has_label:
                self.assertIsNone(
                    tip,
                    f"Labeled button <{tag} id={attrs.get('id')!r}> with text {el['text_parts']} must not have data-tooltip",
                )
            elif "icon-btn" in cls or "send" in cls:
                self.assertTrue(
                    tip and tip.strip(),
                    f"Icon-only button <{tag} id={attrs.get('id')!r} class={attrs.get('class')!r}> must define data-tooltip",
                )
                self.assertTrue(
                    attrs.get("aria-label"),
                    f"Icon-only button <{tag} id={attrs.get('id')!r}> must define aria-label",
                )

            if tip is not None:
                words = tip.strip().split()
                self.assertLessEqual(len(words), 3, f"Tooltip {tip!r} is too long (>3 words)")
                self.assertLessEqual(len(tip.strip()), 24, f"Tooltip {tip!r} exceeds 24 chars")
                self.assertFalse(tip.strip().endswith("."), f"Tooltip {tip!r} should not end with a period")

    def test_js_tooltip_literals_are_concise_and_no_title_on_labeled_buttons(self):
        js_files = sorted(STATIC.glob("*.js")) + sorted(DESKTOP_UI.glob("*.js"))
        # Literal data-tooltip / Tooltip.set(..., "...") checks
        literal_patterns = [
            re.compile(r"""["']data-tooltip["']\s*:\s*["']([^"'`$]+)["']"""),
            re.compile(r"""\.dataset\.tooltip\s*=\s*["']([^"'`$]+)["']"""),
            re.compile(r"""Tooltip\.set\([^,]+,\s*["']([^"'`$]+)["']\)"""),
        ]
        for path in js_files:
            if path.name == "tooltip.js" or "vendor" in path.parts:
                continue
            text = path.read_text(encoding="utf-8")
            for pat in literal_patterns:
                for m in pat.finditer(text):
                    val = m.group(1).strip()
                    words = val.split()
                    self.assertLessEqual(len(words), 3, f"{path.name}: tooltip {val!r} exceeds 3 words")
                    self.assertLessEqual(len(val), 24, f"{path.name}: tooltip {val!r} exceeds 24 chars")
                    self.assertFalse(val.endswith("."), f"{path.name}: tooltip {val!r} should not end with '.'")

        # Labeled / icon buttons in app UI JS should not set `.title =` or `title:`
        for path in sorted(STATIC.glob("*.js")) + sorted(DESKTOP_UI.glob("*.js")):
            if path.name in ("admin.js", "setup.js", "tooltip.js") or "vendor" in path.parts:
                continue
            lines = path.read_text(encoding="utf-8").splitlines()
            for lineno, line in enumerate(lines, 1):
                # Catch button helpers or direct button assignments using `title`
                if re.search(r"\b(btn|iconBtn|actBtn)\s*\(", line) and re.search(r"""\btitle\s*[:=]""", line):
                    self.fail(f"{path.name}:{lineno}: button helper should use data-tooltip, not title: {line.strip()}")
                if re.search(r"""h\(\s*["']button["'].*\btitle\s*:""", line):
                    self.fail(f"{path.name}:{lineno}: button element must not define `title:`: {line.strip()}")
                if re.search(r"""\.(titleBtn|profilePill|effortPill|modePill|wherePill|branchPill|agentPill|headProt|newChatTop|send)\s*\.title\s*=""", line):
                    self.fail(f"{path.name}:{lineno}: button must not assign `.title =`: {line.strip()}")
