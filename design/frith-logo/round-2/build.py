#!/usr/bin/env python3
"""Frith logo, round 2: bold geometric marks + a constructed wordmark.

Leaves the app's paper/serif look behind. References: the Unimark/Vignelli
NYCTA system (solid route bullets, black sign band with a white rule, flat
signal colour), and Kurppa Hosk-style identities built from a few geometric
primitives (Soundation's polygon "s").

Every mark sits on a 100x100 grid and is coloured through CSS variables:
  --fg  main shape   --ac  accent   --bg  surface (for knockouts)
  --wd  the wordmark's i-dot

Run:  python3 design/frith-logo/round-2/build.py
"""
import json
import math
import pathlib

HERE = pathlib.Path(__file__).parent

INK, WHITE = "#111111", "#FFFFFF"
VERM = "#FF4B1F"     # signal vermilion
ULTRA = "#2433FF"    # ultramarine
ACID = "#D4FF3A"     # acid lime

W = 14  # wordmark stroke weight on a 75-unit ascender


# ------------------------------------------------------------ constructed letters
def P(d, w=W, color="var(--fg)"):
    return (f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{w}" '
            f'stroke-linecap="butt" stroke-linejoin="miter"/>')


def glyph_f(x):
    s = x + 15
    return P(f"M{s},100 V48 A16,16 0 0 1 {s + 16},32 H{s + 26}") + P(f"M{x},57 H{s + 21}"), s + 26


def glyph_r(x):
    s = x + 7
    return P(f"M{s},100 V50") + P(f"M{s},71 A14,14 0 0 1 {s + 14},57 H{s + 22}"), s + 22


def glyph_i(x, dot="var(--wd, var(--ac))"):
    s = x + 7
    return P(f"M{s},100 V50") + f'<circle cx="{s}" cy="34" r="9" fill="{dot}"/>', s + 7


def glyph_t(x):
    s = x + 14
    return P(f"M{s},32 V100") + P(f"M{x},57 H{s + 18}"), s + 18


def glyph_h(x):
    s = x + 7
    return P(f"M{s},25 V100") + P(f"M{s + 28},100 V71 A14,14 0 0 0 {s},71"), s + 35


def wordmark():
    out, x = [], 0
    for g in (glyph_f, glyph_r, glyph_i, glyph_t, glyph_h):
        m, right = g(x)
        out.append(m)
        x = right + 10
    return "".join(out), x - 10  # markup, width; spans y 25..100


WORD, WORD_W = wordmark()


# ------------------------------------------------------------ marks (100x100)
def centered(inner, bbox, scale, cx=50, cy=50):
    x0, y0, x1, y1 = bbox
    return (f'<g transform="translate({cx},{cy}) scale({scale}) '
            f'translate({-(x0 + x1) / 2},{-(y0 + y1) / 2})">{inner}</g>')


F_GLYPH = P("M15,100 V48 A16,16 0 0 1 31,32 H41", color="var(--on)") + P("M0,57 H36", color="var(--on)")


def bullet():
    return ('<circle cx="50" cy="50" r="47" fill="var(--ac)"/>'
            + centered(F_GLYPH, (0, 25, 41, 100), 0.78, 51, 50))


def person_i():
    return ('<rect x="38" y="44" width="24" height="48" fill="var(--fg)"/>'
            '<circle cx="50" cy="21" r="15" fill="var(--ac)"/>')


def heavy_thorn():
    return ('<rect x="24" y="6" width="22" height="88" fill="var(--fg)"/>'
            '<path d="M46,27 H52 A23,23 0 0 1 52,73 H46 Z" fill="var(--fg)"/>'
            '<circle cx="53" cy="50" r="8" fill="var(--ac)"/>')


def gate():
    r, w, gap, mid = 33, 26, 42, -45  # gate opens to the upper right
    a0, a1 = math.radians(mid + gap / 2), math.radians(mid - gap / 2 + 360)
    x0, y0 = 50 + r * math.cos(a0), 50 + r * math.sin(a0)
    x1, y1 = 50 + r * math.cos(a1), 50 + r * math.sin(a1)
    return (f'<path d="M{x0:.2f},{y0:.2f} A{r},{r} 0 1 1 {x1:.2f},{y1:.2f}" fill="none" '
            f'stroke="var(--fg)" stroke-width="{w}" stroke-linecap="butt"/>'
            '<circle cx="50" cy="50" r="10" fill="var(--ac)"/>')


def corner_room():
    return ('<path d="M10,10 H52 A38,38 0 0 0 90,48 V90 H10 Z" fill="var(--fg)"/>'
            '<circle cx="77" cy="23" r="13" fill="var(--ac)"/>')


def hearth_arch():
    return ('<path d="M18,92 V52 A32,32 0 0 1 82,52 V92 Z" fill="var(--ac)"/>'
            '<circle cx="50" cy="66" r="11" fill="var(--bg)"/>')


def ctx(fg, ac, bg, wd=None, on=WHITE):
    return {"fg": fg, "ac": ac, "bg": bg, "wd": wd or ac, "on": on}


CONCEPTS = [
    dict(key="bullet", title="Route bullet", fn=bullet,
         story="Frith as a station and its modes as lines. A solid disc with a constructed lowercase f, "
               "the way the subway marks a line, and the same bullet grammar extends to Chat, Image and Code. "
               "Deliberately not an orange disc with a capital F: that one is the F train's.",
         light=ctx(INK, VERM, WHITE), dark=ctx(WHITE, VERM, INK),
         tile=dict(color=INK, **ctx(WHITE, VERM, INK)),
         hero=dict(color=INK, crop="8 8 84 84", **ctx(WHITE, VERM, INK)),
         band=True),
    dict(key="person-i", title="Someone home", fn=person_i,
         story="The i from the wordmark, lifted out: a body and a lit head. Reads as a person at once, "
               "and the head is the light that is on when Frith is working. Its lockup is the wordmark alone, since the i already is the mark.",
         light=ctx(INK, VERM, WHITE), dark=ctx(WHITE, VERM, INK),
         tile=dict(color=VERM, **ctx(INK, WHITE, VERM, wd=WHITE)),
         hero=dict(color=VERM, crop="20 4 60 60", **ctx(INK, WHITE, VERM, wd=WHITE)),
         word_only=True),
    dict(key="heavy-thorn", title="Heavy thorn", fn=heavy_thorn,
         story="þ built from two primitives, a bar and a half-disc, with a hole punched in the bowl. "
               "At this weight it stops reading as a p and starts reading as a door with a keyhole, or a flag.",
         light=ctx(ULTRA, WHITE, WHITE, wd=ULTRA), dark=ctx(WHITE, ULTRA, INK, wd=ULTRA),
         tile=dict(color=ULTRA, **ctx(WHITE, ULTRA, ULTRA, wd=WHITE)),
         hero=dict(color=ULTRA, crop="14 14 72 72", **ctx(WHITE, ULTRA, ULTRA, wd=WHITE))),
    dict(key="gate", title="Supergraphic gate", fn=gate,
         story="The ring with a gate, pushed to poster weight: a fat arc, square cut ends, the gate turned "
               "up and out. Built to be cropped and bled off edges, so it works as pattern as well as logo.",
         light=ctx(INK, INK, WHITE), dark=ctx(ACID, WHITE, INK, wd=ACID),
         tile=dict(color=INK, **ctx(ACID, WHITE, INK, wd=ACID)),
         hero=dict(color=ACID, crop="30 -4 64 64", **ctx(INK, INK, ACID))),
    dict(key="corner-room", title="Lit window", fn=corner_room,
         story="A solid block with a quarter-circle bitten from one corner and a light sitting in the bite: "
               "a house at night, one window lit. One primitive, one cut, one dot.",
         light=ctx(INK, VERM, WHITE), dark=ctx(WHITE, VERM, INK),
         tile=dict(color=ULTRA, **ctx(WHITE, VERM, ULTRA)),
         hero=dict(color=ULTRA, crop="34 -6 70 70", **ctx(WHITE, VERM, ULTRA))),
    dict(key="hearth-arch", title="Hearth arch", fn=hearth_arch,
         story="A round-headed block, the shape of a doorway, a hearth, a sanctuary niche, with a light low "
               "inside it. The warmest of the set, still only two shapes.",
         light=ctx(INK, VERM, WHITE), dark=ctx(WHITE, VERM, INK),
         tile=dict(color=INK, **ctx(WHITE, VERM, INK)),
         hero=dict(color=INK, crop="14 20 72 72", **ctx(WHITE, VERM, INK))),
]


def style(c):
    return f"--fg:{c['fg']};--ac:{c['ac']};--bg:{c['bg']};--wd:{c['wd']};--on:{c['on']}"


# ------------------------------------------------------------ mode bullets (concept 1 system)
def mode_bullets():
    c = P("M58,36 A17,17 0 1 0 58,64", 14, "var(--on)")
    i = P("M50,72 V46", 14, "var(--on)") + '<circle cx="50" cy="31" r="9" fill="var(--on)"/>'
    k = P("M38,34 L56,50 L38,66", 14, "var(--on)") + P("M58,68 H70", 12, "var(--on)")
    f = centered(F_GLYPH, (0, 25, 41, 100), 0.78, 51, 50)
    return [("Frith", VERM, WHITE, f), ("Chat", ULTRA, WHITE, c), ("Image", ACID, INK, i), ("Code", INK, WHITE, k)]


# ------------------------------------------------------------ lockups
def lockup(inner, band=False, word_only=False):
    """Mark + wordmark on one baseline, as an SVG fragment with its viewBox."""
    gap = 20
    if word_only:
        return f"-6 20 {WORD_W + 12} 82", WORD
    if band:
        h, pad = 140, 26
        w = pad + 100 + gap + WORD_W + pad + 10
        body = (f'<rect width="{w}" height="{h}" fill="{INK}"/>'
                f'<rect y="10" width="{w}" height="5" fill="{WHITE}"/>'
                f'<g transform="translate({pad},28)" style="--ac:{VERM};--on:{WHITE}">'
                f'<svg viewBox="0 0 100 100" width="100" height="100">{inner}</svg></g>'
                f'<g transform="translate({pad + 100 + gap},12) " style="--fg:{WHITE};--wd:{WHITE}">{WORD}</g>')
        return f"0 0 {w} {h}", body
    w = 100 + gap + WORD_W
    body = (f'<svg x="0" y="10" viewBox="0 0 100 100" width="90" height="90">{inner}</svg>'
            f'<g transform="translate({90 + gap},0)">{WORD}</g>')
    return f"0 20 {90 + gap + WORD_W} 82", body


# ------------------------------------------------------------ per-concept SVG sheet
def sheet_svg(c, inner):
    lv, lb = lockup(inner, c.get("band", False), c.get("word_only", False))
    vw = float(lv.split()[2])
    vh = float(lv.split()[3])
    lw = 380
    lh = lw * vh / vw
    hero = c["hero"]
    tile = c["tile"]

    def panel(x, cc, bg, title):
        return f'''
  <g transform="translate({x},0)">
    <rect width="460" height="460" fill="{bg}"/>
    <text x="28" y="40" font-family="Helvetica Neue, Arial, sans-serif" font-weight="700" font-size="13" fill="{cc['fg'] if cc['fg'] != WHITE or bg == INK else INK}" opacity=".55">{title}</text>
    <svg x="40" y="{150 - lh / 2:.1f}" width="{lw}" height="{lh:.1f}" viewBox="{lv}" style="{style(cc)}">{lb}</svg>
    <rect x="40" y="300" width="112" height="112" rx="26" fill="{tile['color']}"/>
    <svg x="56" y="316" width="80" height="80" viewBox="0 0 100 100" style="{style(tile)}">{inner}</svg>
    <svg x="200" y="340" width="32" height="32" viewBox="0 0 100 100" style="{style(cc)}">{inner}</svg>
    <svg x="260" y="356" width="16" height="16" viewBox="0 0 100 100" style="{style(cc)}">{inner}</svg>
  </g>'''

    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1380 460" width="1380" height="460">
  <title>Frith, round 2: {c['title']}</title>
  <rect width="460" height="460" fill="{hero['color']}"/>
  <svg width="460" height="460" viewBox="{hero['crop']}" style="{style(hero)}">{inner}</svg>
  {panel(460, c['light'], WHITE, 'Light')}
  {panel(920, c['dark'], INK, 'Dark')}
</svg>
'''


def main():
    data = []
    for c in CONCEPTS:
        inner = c["fn"]()
        (HERE / f"{c['key']}.svg").write_text(sheet_svg(c, inner))
        lv, lb = lockup(inner, c.get("band", False), c.get("word_only", False))
        item = {k: c[k] for k in ("key", "title", "story", "light", "dark", "tile", "hero")}
        item.update(svg=inner, lockup_vb=lv, lockup=lb)
        if c.get("band"):
            item["system"] = [{"name": n, "color": col, "on": on, "svg": g} for n, col, on, g in mode_bullets()]
        data.append(item)

    wm = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="-10 15 {WORD_W + 20} 95" '
          f'style="--fg:{INK};--wd:{VERM}"><title>Frith wordmark</title>{WORD}</svg>\n')
    (HERE / "wordmark.svg").write_text(wm)

    tpl = (HERE / "index.template.html").read_text()
    out = tpl.replace("/*CONCEPTS*/[]", json.dumps(data, ensure_ascii=False))
    out = out.replace("<!--WORDMARK-->", f'<svg viewBox="0 25 {WORD_W} 75" aria-label="Frith">{WORD}</svg>')
    (HERE / "index.html").write_text(out)
    print(f"wrote {len(data)} concepts, wordmark width {WORD_W}")


if __name__ == "__main__":
    main()
