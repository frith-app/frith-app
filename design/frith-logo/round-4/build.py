#!/usr/bin/env python3
"""Frith logo, round 4: line art.

The parent session's original stroke motifs (ring with a gate, frith-stool,
woven hedge, linked rings, thorn, hearth) redrawn as line art, in round 2's
palette. One rule: every line ends at the light, a vermilion dot where the
line arrives.

Each mark is drawn twice: a display weight, and a heavier small-size cut used
for favicons and small icons (optical sizing), so 16 px stays legible.
The wordmark is a monoline version of round 2's constructed lowercase.

Run:  python3 design/frith-logo/round-4/build.py
"""
import importlib.util
import json
import math
import pathlib

HERE = pathlib.Path(__file__).parent
_spec = importlib.util.spec_from_file_location("r2", HERE.parent / "round-2" / "build.py")
r2 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(r2)

INK, WHITE, VERM, ULTRA, ACID = r2.INK, r2.WHITE, r2.VERM, r2.ULTRA, r2.ACID
ctx = r2.ctx


def pol(r, deg, cx=50, cy=50):
    a = math.radians(deg)
    return cx + r * math.cos(a), cy + r * math.sin(a)


def xy(p):
    return f"{p[0]:.2f},{p[1]:.2f}"


def L(d, w, color="var(--fg)", cap="round"):
    return (f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{w}" '
            f'stroke-linecap="{cap}" stroke-linejoin="round"/>')


def dot(x, y, r):
    return f'<circle cx="{x:.2f}" cy="{y:.2f}" r="{r}" fill="var(--ac)"/>'


def ring_arc(r, a0, a1, sweep=1, cx=50, cy=50):
    """Arc from angle a0 to a1 (degrees), going clockwise if sweep=1."""
    span = (a1 - a0) % 360 if sweep else (a0 - a1) % 360
    large = 1 if span > 180 else 0
    return f"M{xy(pol(r, a0, cx, cy))} A{r},{r} 0 {large} {sweep} {xy(pol(r, a1, cx, cy))}"


# ------------------------------------------------------------ marks: fn(sw) -> svg
def way_in(sw):
    """Two walls of a sanctuary, gates on opposite sides: the way in is a path, not a straight line."""
    return (L(ring_arc(38, -72, -108), sw)          # outer wall, gate at the top
            + L(ring_arc(22, 108, 72), sw)          # inner wall, gate at the bottom
            + dot(50, 50, 4 + sw * 0.55))


def triple_gate(sw):
    """Three concentric walls sharing one gate, like a ripple or a track plan."""
    out = []
    for r in ((40, 30, 20) if sw < 8 else (38, 21)):
        out.append(L(ring_arc(r, 70, 20), sw, cap="butt"))
    return "".join(out) + dot(50, 50, 4 + sw * 0.4)


def hearth_line(sw):
    """One line: round the enclosure, back in through the gate, up into a flame, home to the light."""
    a, b = pol(38, 117), pol(38, 63)
    d = (f"M{xy(a)} A38,38 0 1 1 {xy(b)} "
         f"C62,76 68,62 61,49 C57,41 51,35 50,24 C43,34 36,44 37,56 C38,65 44,68 50,66")
    return L(d, sw) + dot(50, 66, 3 + sw * 0.55)


def stool_line(sw):
    """The frith-stool in one contour: legs, arms, arched back; someone sitting in it."""
    d = "M16,90 V58 H32 V42 A18,18 0 0 1 68,42 V58 H84 V90"
    return L(d, sw) + dot(50, 44, 4 + sw * 0.6)


def wattle(sw):
    """One withy woven back and forth through three stakes, ending at the light."""
    stakes = (32, 50, 68)
    ys = (30, 50, 70)
    out = [L(f"M{x},14 V86", sw) for x in stakes]
    if sw >= 8:  # small cut: two passes, so 16 px is not a knot
        ys = (34, 66)
        withy = "M14,34 H72 A16,16 0 0 1 72,66 H22"
        front = [(50, 34), (32, 66), (68, 66)]
        end = (12, 66)
    else:
        withy = "M16,30 H74 A10,10 0 0 1 74,50 H26 A10,10 0 0 0 26,70 H80"
        front = [(50, ys[0]), (32, ys[1]), (68, ys[1]), (50, ys[2])]   # stake over withy
        end = (86, 70)
    out.append(L(withy, sw + 7, "var(--bg)", cap="butt"))
    out.append(L(withy, sw))
    for x, y in front:
        out.append(L(f"M{x},{y - sw / 2 - 3} V{y + sw / 2 + 3}", sw + 7, "var(--bg)", cap="butt"))
        out.append(L(f"M{x},{y - sw / 2 - 6} V{y + sw / 2 + 6}", sw, cap="butt"))
    out.append(dot(end[0], end[1], 3 + sw * 0.55))
    return "".join(out)


def inline_thorn(sw):
    """þ in three lines, its bowl rippling out from the light like sound or heat."""
    gap = sw + 3.2
    n = 3 if sw < 8 else 2
    out = [L(f"M{24 + i * gap:.2f},8 V92", sw, cap="butt") for i in range(n)]
    x0 = 24 + (n - 1) * gap
    for i, r in enumerate([26 - k * gap for k in range(n)]):
        out.append(L(f"M{x0:.2f},{50 - r:.2f} H{x0 + 6:.2f} A{r:.2f},{r:.2f} 0 0 1 {x0 + 6:.2f},{50 + r:.2f} H{x0:.2f}",
                     sw, cap="butt"))
    return "".join(out) + dot(x0 + 6, 50, 2.5 + sw * 0.35)


def linked_line(sw):
    """Two rings woven over and under; the light sits in the space they share."""
    a = f'<circle cx="38" cy="50" r="25" fill="none" stroke="var(--fg)" stroke-width="{sw}"/>'
    b = (f'<circle cx="62" cy="50" r="25" fill="none" stroke="var(--bg)" stroke-width="{sw + 7}"/>'
         f'<circle cx="62" cy="50" r="25" fill="none" stroke="var(--fg)" stroke-width="{sw}"/>')
    over = "M" + xy(pol(25, 35, 38, 50)) + " A25,25 0 0 1 " + xy(pol(25, 80, 38, 50))
    return (a + b + L(over, sw + 7, "var(--bg)", cap="butt") + L(over, sw, cap="butt")
            + dot(50, 50, 3 + sw * 0.5))


CONCEPTS = [
    dict(key="way-in", title="The way in", fn=way_in,
         story="Ring with a gate, from the brief, with a second wall inside whose gate faces the other way. "
               "You don't walk straight in, you go round: an enclosure that is also a path, ending at the light.",
         light=ctx(INK, VERM, WHITE), dark=ctx(WHITE, VERM, INK),
         tile=dict(color=INK, **ctx(WHITE, VERM, INK)),
         hero=dict(color=ULTRA, crop="2 2 96 96", **ctx(WHITE, VERM, ULTRA))),
    dict(key="triple-gate", title="Triple gate", fn=triple_gate,
         story="The same ring drawn three times, one shared gate cut through all three walls. Reads as ripples, "
               "or as a track plan; the lines also run on as a pattern across a page.",
         light=ctx(INK, VERM, WHITE), dark=ctx(WHITE, VERM, INK),
         tile=dict(color=VERM, **ctx(INK, WHITE, VERM)),
         hero=dict(color=VERM, crop="30 30 70 70", **ctx(INK, WHITE, VERM))),
    dict(key="hearth-line", title="Hearth, one line", fn=hearth_line,
         story="A single unbroken line: round the enclosure, back in through the gate at its foot, up into a flame, "
               "and home to the light. The line is the story.",
         light=ctx(INK, VERM, WHITE), dark=ctx(WHITE, VERM, INK),
         tile=dict(color=INK, **ctx(WHITE, VERM, INK)),
         hero=dict(color=INK, crop="8 8 84 84", **ctx(WHITE, VERM, INK))),
    dict(key="stool-line", title="Frith-stool, one line", fn=stool_line,
         story="The peace-seat of Beverley and Hexham in one contour: legs, arms, the arched back, and someone "
               "sitting in it. The line drawing makes the chair read as a chair, which the solid version did not.",
         light=ctx(INK, VERM, WHITE), dark=ctx(WHITE, VERM, INK),
         tile=dict(color=ULTRA, **ctx(WHITE, VERM, ULTRA)),
         hero=dict(color=ULTRA, crop="6 10 88 88", **ctx(WHITE, VERM, ULTRA))),
    dict(key="wattle", title="Wattle", fn=wattle,
         story="The woven hedge as it is actually made: one withy threaded back and forth through three stakes "
               "(Chat, Image, Code), over and under, ending at the light.",
         light=ctx(INK, VERM, WHITE), dark=ctx(WHITE, VERM, INK),
         tile=dict(color=ACID, **ctx(INK, VERM, ACID)),
         hero=dict(color=ACID, crop="20 10 60 60", **ctx(INK, VERM, ACID))),
    dict(key="inline-thorn", title="Inline thorn", fn=inline_thorn,
         story="þ, from the Old English friþ, drawn in three parallel lines like an inline display letter, "
               "its bowl rippling out from the light. The ripples stop it reading as a plain p.",
         light=ctx(ULTRA, VERM, WHITE), dark=ctx(WHITE, VERM, INK),
         tile=dict(color=ULTRA, **ctx(WHITE, VERM, ULTRA)),
         hero=dict(color=INK, crop="20 20 60 60", **ctx(WHITE, VERM, INK))),
    dict(key="linked-line", title="Peace-weave", fn=linked_line,
         story="The linked rings of the peace-weaver, woven over and under, with the light in the space the two "
               "rings share: what you and the people you share Frith with have in common.",
         light=ctx(INK, VERM, WHITE), dark=ctx(WHITE, VERM, INK),
         tile=dict(color=INK, **ctx(WHITE, VERM, INK)),
         hero=dict(color=VERM, crop="10 10 80 80", **ctx(INK, WHITE, VERM))),
]

DISPLAY_SW, SMALL_SW = 6, 10


# ------------------------------------------------------------ monoline wordmark
def mono_wordmark(sw=6, gap=9):
    """Round 2's constructed lowercase, as a monoline with round ends. Spans y 24..100."""
    out, x = [], 0

    def add(markup, width):
        nonlocal x
        out.append(f'<g transform="translate({x:.2f},0)">{markup}</g>')
        x += width + gap

    h = sw / 2
    s = 8 + h  # f: stem centre
    add(L(f"M{s},100 V46 A16,16 0 0 1 {s + 16},30 H{s + 24}", sw) + L(f"M{h},56 H{s + 12}", sw), s + 24 + h)
    add(L(f"M{h},100 V52", sw) + L(f"M{h},72 A16,16 0 0 1 {h + 16},56 H{h + 20}", sw),
        h + 20 + h)
    add(L(f"M{h},100 V54", sw) + f'<circle cx="{h}" cy="38" r="{sw * 0.95:.2f}" fill="var(--wd, var(--ac))"/>', sw)
    add(L(f"M{9 + h},34 V100", sw) + L(f"M{h},56 H{20 + h}", sw), 20 + sw)
    add(L(f"M{h},24 V100", sw) + L(f"M{h},72 A15,15 0 0 1 {h + 30},72 V100", sw), 30 + sw)
    return "".join(out), x - gap


WORD, WORD_W = mono_wordmark()


def lockup(inner, band=False, word_only=False):
    g = 18
    body = (f'<svg x="0" y="12" viewBox="0 0 100 100" width="88" height="88">{inner}</svg>'
            f'<g transform="translate({88 + g},0)">{WORD}</g>')
    return f"0 18 {88 + g + WORD_W:.1f} 86", body


def main():
    r2.lockup = lockup  # sheet_svg looks lockup up in its own module
    data = []
    for c in CONCEPTS:
        inner, small = c["fn"](DISPLAY_SW), c["fn"](SMALL_SW)
        (HERE / f"{c['key']}.svg").write_text(
            r2.sheet_svg(c, inner).replace("Frith, round 2:", "Frith, round 4:"))
        lv, lb = lockup(inner)
        item = {k: c[k] for k in ("key", "title", "story", "light", "dark", "tile", "hero")}
        item.update(svg=inner, svg_small=small, lockup_vb=lv, lockup=lb)
        data.append(item)

    (HERE / "wordmark.svg").write_text(
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="-6 18 {WORD_W + 12:.1f} 88" '
        f'style="--fg:{INK};--wd:{VERM}"><title>Frith wordmark, monoline</title>{WORD}</svg>\n')

    tpl = (HERE / "index.template.html").read_text()
    out = tpl.replace("/*CONCEPTS*/[]", json.dumps(data, ensure_ascii=False))
    out = out.replace("<!--WORDMARK-->", f'<svg viewBox="-4 20 {WORD_W + 8:.1f} 84" aria-label="Frith">{WORD}</svg>')
    (HERE / "index.html").write_text(out)
    print(f"wrote {len(data)} concepts, wordmark width {WORD_W:.1f}")


if __name__ == "__main__":
    main()
