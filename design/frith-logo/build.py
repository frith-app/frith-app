#!/usr/bin/env python3
"""Builds the Frith logo exploration: one SVG sheet per concept + index.html.

Every mark is drawn on a 100x100 grid and coloured only through three CSS
custom properties, so the same geometry renders on any background:
  --fg  the mark's main ink
  --ac  the accent (the "light at home": dot, flame, withies)
  --bg  the surface behind the mark (used for over/under knockouts)

Run:  python3 design/frith-logo/build.py
"""
import json
import math
import pathlib

HERE = pathlib.Path(__file__).parent

# App palette (static/app.css)
PAPER, INK, ACCENT = "#F4F1EC", "#26221E", "#4A3FB0"
D_PAPER, D_INK, D_ACCENT = "#1D1B19", "#ECE6DC", "#A89DF6"
D_RAISED = "#262321"
AMBER = "#F2B84B"
SERIF = "'Iowan Old Style', 'Charter', 'Bitstream Charter', 'Source Serif 4', Georgia, serif"


def pt(cx, cy, r, deg):
    a = math.radians(deg)
    return cx + r * math.cos(a), cy + r * math.sin(a)


def arc(cx, cy, r, a0, a1):
    """Clockwise arc (SVG y-down) from angle a0 to a1, degrees."""
    x0, y0 = pt(cx, cy, r, a0)
    x1, y1 = pt(cx, cy, r, a1)
    large = 1 if (a1 - a0) % 360 > 180 else 0
    return f"M{x0:.2f},{y0:.2f} A{r},{r} 0 {large} 1 {x1:.2f},{y1:.2f}"


def S(d, w, color="var(--fg)", cap="round", join="round", extra=""):
    return (f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{w}" '
            f'stroke-linecap="{cap}" stroke-linejoin="{join}"{extra}/>')


def dot(x, y, r, color="var(--ac)"):
    return f'<circle cx="{x}" cy="{y}" r="{r}" fill="{color}"/>'


def wave(y0, amp, x0=15, x1=85, phase=1):
    pts = []
    for i in range(61):
        x = x0 + (x1 - x0) * i / 60
        y = y0 - phase * amp * math.cos(2 * math.pi * (x - 28) / 44)
        pts.append(f"{x:.2f},{y:.2f}")
    return "M" + " L".join(pts)


# ---------------------------------------------------------------- concepts
def gate_ring():
    gap, mid = 50, 45  # gate opens to the lower right
    return S(arc(50, 50, 34, mid + gap / 2, mid - gap / 2 + 360), 11) + dot(50, 50, 9)


def frith_stool():
    return (S("M32,54 V38 A18,18 0 0 1 68,38 V54", 9)
            + S("M16,54 H84", 9)
            + S("M25,54 V82 M75,54 V82", 9)
            + dot(50, 40, 7))


def woven_hedge():
    out = [S(f"M{x},14 V86", 9) for x in (28, 50, 72)]
    for y in (38, 62):
        d = f"M14,{y} H86"
        out.append(S(d, 15, "var(--bg)", cap="butt"))
        out.append(S(d, 8, "var(--ac)"))
    # where a stake passes in front: halo shorter than the redraw, so no seam
    for x, y in ((50, 38), (28, 62), (72, 62)):
        out.append(S(f"M{x},{y - 7} V{y + 7}", 15, "var(--bg)", cap="butt"))
        out.append(S(f"M{x},{y - 10} V{y + 10}", 9, cap="butt"))
    return "".join(out)


def linked_rings():
    a = f'<circle cx="37" cy="50" r="23" fill="none" stroke="var(--fg)" stroke-width="9"/>'
    b = (f'<circle cx="63" cy="50" r="23" fill="none" stroke="var(--bg)" stroke-width="15"/>'
         f'<circle cx="63" cy="50" r="23" fill="none" stroke="var(--ac)" stroke-width="9"/>')
    over = arc(37, 50, 23, 38, 74)  # ring A back on top at the lower crossing
    return a + b + S(over, 15, "var(--bg)", cap="butt") + S(over, 9, cap="butt")


def thorn():
    return (S("M34,10 V90", 11, cap="butt")
            + S("M34,32 H50 A19,19 0 0 1 50,70 H34", 11, cap="butt", join="miter")
            + dot(51, 51, 6))


def hearth_ring():
    gap, mid = 56, 90  # door at the bottom, like a hearth mouth
    flame = ('<path d="M50,27 C57,37 63,45 63,57 A13,13 0 0 1 37,57 '
             'C37,45 43,37 50,27 Z" fill="var(--warm, var(--ac))"/>')
    return S(arc(50, 50, 36, mid + gap / 2, mid - gap / 2 + 360), 10) + flame


def f_shelter():
    return (S("M74,17 H30 V84", 11, join="miter")
            + S("M30,50 H60", 11)
            + dot(57, 33, 7))


def doorway():
    return S("M26,86 V48 A24,24 0 0 1 74,48 V86", 10) + dot(50, 60, 8)


CONCEPTS = [
    ("gate-ring", "Ring with a gate", "from the brief",
     "The frithgeard: an enclosed sanctuary. One machine, a protected circle, one way in. "
     "The dot is whoever is home, and can double as the app's activity light.", gate_ring),
    ("frith-stool", "Frith-stool", "from the brief",
     "The stone peace-seat of Beverley and Hexham, reduced to arched back, seat and legs, "
     "with a light where the sitter would be.", frith_stool),
    ("woven-hedge", "Woven hedge", "from the brief",
     "Wattle fencing: three stakes for Chat, Image and Code, two withies woven over and under to hold them. "
     "Frith in its second sense, hedged land.", woven_hedge),
    ("linked-rings", "Linked rings", "from the brief",
     "The peace-weaver (freoðuwebbe): two rings woven over and under. You and the people you share with.",
     linked_rings),
    ("thorn", "Thorn", "from the brief",
     "þ, from the Old English spelling friþ. A letter nobody else owns; the dot in the bowl "
     "helps it read as a mark, not a p.", thorn),
    ("hearth-ring", "Hearth in the ring", "new",
     "The gated ring with the door turned down into a hearth mouth and a flame where the dot was. "
     "Warmer, says 'home' faster.", hearth_ring),
    ("f-shelter", "F that shelters", "new",
     "A plain F whose two arms roof over a small light. Letter-led like a monogram, "
     "but the counter carries the meaning.", f_shelter),
    ("doorway", "Lit doorway", "new",
     "A round-headed doorway, open at the foot, with a lamp inside: the porch of sanctuary, "
     "and the one way in seen from the front.", doorway),
]


# ---------------------------------------------------------------- per-concept SVG sheet
def sheet_svg(key, title, inner):
    def panel(x, bg, fg, ac, tile, tile_fg, tile_ac, label_c, name, warm):
        v = f"--fg:{fg};--ac:{ac};--bg:{bg};--warm:{warm}"
        tv = f"--fg:{tile_fg};--ac:{tile_ac};--bg:{tile};--warm:{tile_ac}"
        return f'''
  <g transform="translate({x},0)">
    <rect width="560" height="380" fill="{bg}"/>
    <text x="28" y="34" font-family="system-ui, sans-serif" font-size="13" fill="{label_c}">{name}</text>
    <use href="#mark" x="28" y="56" width="150" height="150" style="{v}"/>
    <g transform="translate(220,98)">
      <use href="#mark" x="0" y="0" width="66" height="66" style="{v}"/>
      <text x="80" y="52" font-family="{SERIF}" font-size="58" letter-spacing="-0.5" fill="{fg}">Frith</text>
    </g>
    <g transform="translate(28,250)">
      <rect width="96" height="96" rx="22" fill="{tile}"/>
      <use href="#mark" x="14" y="14" width="68" height="68" style="{tv}"/>
      <rect x="140" y="40" width="48" height="48" rx="11" fill="{tile}"/>
      <use href="#mark" x="147" y="47" width="34" height="34" style="{tv}"/>
      <use href="#mark" x="230" y="48" width="32" height="32" style="{v}"/>
      <use href="#mark" x="290" y="64" width="16" height="16" style="{v}"/>
      <text x="230" y="104" font-family="system-ui, sans-serif" font-size="11" fill="{label_c}">32 px</text>
      <text x="290" y="104" font-family="system-ui, sans-serif" font-size="11" fill="{label_c}">16</text>
    </g>
  </g>'''
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1120 380" width="1120" height="380">
  <title>Frith: {title}</title>
  <defs><symbol id="mark" viewBox="0 0 100 100">{inner}</symbol></defs>
  {panel(0, PAPER, INK, ACCENT, ACCENT, PAPER, AMBER, "#6B645B", "Light", "#B4622A")}
  {panel(560, D_PAPER, D_INK, D_ACCENT, D_RAISED, D_INK, D_ACCENT, "#A1998E", "Dark", "#D98A52")}
</svg>
'''


def main():
    data = []
    for key, title, origin, story, fn in CONCEPTS:
        inner = fn()
        (HERE / f"{key}.svg").write_text(sheet_svg(key, title, inner))
        data.append({"key": key, "title": title, "origin": origin, "story": story, "svg": inner})
    tpl = (HERE / "index.template.html").read_text()
    (HERE / "index.html").write_text(tpl.replace("/*CONCEPTS*/[]", json.dumps(data, ensure_ascii=False)))
    print(f"wrote {len(data)} concepts")


if __name__ == "__main__":
    main()
