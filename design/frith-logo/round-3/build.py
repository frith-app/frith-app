#!/usr/bin/env python3
"""Frith logo, round 3: the Roman arch.

Same world as round 2 (flat signal colour, solid primitives, the constructed
lowercase wordmark). The keystone is always the accent: the one stone that
locks the rest in place, and the light that is on when someone is home.

Reuses round 2's wordmark, lockup and sheet code.
Run:  python3 design/frith-logo/round-3/build.py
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


def pol(cx, cy, r, deg):
    a = math.radians(deg)
    return cx + r * math.cos(a), cy + r * math.sin(a)


def wedge(cx, cy, r0, r1, a0, a1, fill, extra=""):
    """Annular sector between radii r0<r1 and angles a0->a1 (clockwise, SVG degrees)."""
    p = [pol(cx, cy, r1, a0), pol(cx, cy, r1, a1), pol(cx, cy, r0, a1), pol(cx, cy, r0, a0)]
    large = 1 if (a1 - a0) % 360 > 180 else 0
    d = (f"M{p[0][0]:.2f},{p[0][1]:.2f} A{r1},{r1} 0 {large} 1 {p[1][0]:.2f},{p[1][1]:.2f} "
         f"L{p[2][0]:.2f},{p[2][1]:.2f} A{r0},{r0} 0 {large} 0 {p[3][0]:.2f},{p[3][1]:.2f} Z")
    return f'<path d="{d}" fill="{fill}"{extra}/>'


def joint(cx, cy, r0, r1, a, w=3.5):
    (x0, y0), (x1, y1) = pol(cx, cy, r0, a), pol(cx, cy, r1, a)
    return (f'<path d="M{x0:.2f},{y0:.2f} L{x1:.2f},{y1:.2f}" stroke="var(--bg)" '
            f'stroke-width="{w}" stroke-linecap="butt"/>')


def keystone(cx, cy, r0, r1, half=10, halo=3.5):
    """Accent keystone at the crown, with a surface-coloured halo separating it from the ring."""
    return (wedge(cx, cy, r0, r1, 270 - half, 270 + half, "var(--bg)",
                  f' stroke="var(--bg)" stroke-width="{halo * 2}" stroke-linejoin="miter"')
            + wedge(cx, cy, r0, r1, 270 - half, 270 + half, "var(--ac)"))


# ------------------------------------------------------------ marks (100x100)
def surround():
    """Archivolt on two piers, imposts at the springing line, keystone proud of the ring."""
    ring = ('<path d="M10,60 A40,40 0 0 1 90,60 L74,60 A24,24 0 0 0 26,60 Z" fill="var(--fg)"/>'
            '<rect x="10" y="60" width="16" height="32" fill="var(--fg)"/>'
            '<rect x="74" y="60" width="16" height="32" fill="var(--fg)"/>'
            '<rect x="5" y="57" width="26" height="7" fill="var(--fg)"/>'
            '<rect x="69" y="57" width="26" height="7" fill="var(--fg)"/>')
    return ring + keystone(50, 60, 21, 45, halo=2.5)


def voussoirs():
    """Nine voussoirs with open joints, the middle one the keystone, on two piers."""
    cx, cy, r0, r1 = 50, 62, 22, 42
    out = [wedge(cx, cy, r0, r1, 180, 360, "var(--fg)"),
           '<rect x="8" y="65" width="20" height="27" fill="var(--fg)"/>',
           '<rect x="72" y="65" width="20" height="27" fill="var(--fg)"/>']
    step = 180 / 9
    out += [joint(cx, cy, r0 - 1, r1 + 1, 180 + step * k) for k in range(1, 9)]
    out.append(keystone(cx, cy, 18, 47, half=step / 2, halo=1.75))
    return "".join(out)


def triumph():
    """A triumphal arch reduced to a block: attic, one round-headed opening, keystone."""
    return ('<rect x="8" y="12" width="84" height="80" fill="var(--fg)"/>'
            '<rect x="8" y="27" width="84" height="4" fill="var(--bg)"/>'
            '<path d="M33,92 V62 A17,17 0 0 1 67,62 V92 Z" fill="var(--bg)"/>'
            + keystone(50, 62, 16, 31, half=15, halo=0))


def archivolts():
    """A Romanesque portal: arches receding into the wall, a lit door at the centre."""
    def band(r):
        return (f'<path d="M{50 - r},92 V58 A{r},{r} 0 0 1 {50 + r},58 V92" fill="none" '
                f'stroke="var(--fg)" stroke-width="10" stroke-linecap="butt"/>')
    return band(39) + band(25) + '<path d="M39,92 V58 A11,11 0 0 1 61,58 V92 Z" fill="var(--ac)"/>'


def arcade():
    """An aqueduct arcade: three bays for Chat, Image and Code, one of them lit."""
    out = ['<rect x="6" y="18" width="88" height="74" fill="var(--fg)"/>',
           '<rect x="6" y="30" width="88" height="3.5" fill="var(--bg)"/>']
    for i, x in enumerate((13, 40, 67)):
        fill = "var(--ac)" if i == 1 else "var(--bg)"
        out.append(f'<path d="M{x},92 V56 A10,10 0 0 1 {x + 20},56 V92 Z" fill="{fill}"/>')
    return "".join(out)


def half_arch_f():
    """Half an arch is a lowercase f: pier, quarter ring, impost as crossbar, keystone at the crown."""
    cx, cy = 62, 46
    return ('<rect x="26" y="46" width="20" height="46" fill="var(--fg)"/>'
            + wedge(cx, cy, 16, 36, 180, 262, "var(--fg)")
            + '<rect x="12" y="50" width="48" height="11" fill="var(--fg)"/>'
            + keystone(cx, cy, 15, 38, half=8, halo=1.75))


CONCEPTS = [
    dict(key="surround", title="Keystone surround", fn=surround,
         story="The full Roman surround in its fewest parts: a thick archivolt, two piers, imposts at the "
               "springing line, and a keystone standing proud of the ring. The imposts and keystone are what "
               "stop it reading as a magnet.",
         light=ctx(INK, VERM, WHITE), dark=ctx(WHITE, VERM, INK),
         tile=dict(color=INK, **ctx(WHITE, VERM, INK)),
         hero=dict(color=ULTRA, crop="14 2 72 72", **ctx(WHITE, VERM, ULTRA))),
    dict(key="voussoirs", title="Voussoirs", fn=voussoirs,
         story="Nine wedge stones with open joints, so you can see how it is built: every piece leans on the "
               "next and the keystone locks them. People holding each other up. Also half a sunrise, "
               "if you want the nod.",
         light=ctx(INK, VERM, WHITE), dark=ctx(WHITE, VERM, INK),
         tile=dict(color=VERM, **ctx(INK, WHITE, VERM)),
         hero=dict(color=ACID, crop="0 14 100 100", **ctx(INK, VERM, ACID))),
    dict(key="triumph", title="Triumphal block", fn=triumph,
         story="A Roman triumphal arch reduced to a solid: the attic band, one round-headed opening, the "
               "keystone over it. Monumental at any size, and the opening is the 'one way in'.",
         light=ctx(INK, VERM, WHITE), dark=ctx(WHITE, VERM, INK),
         tile=dict(color=ULTRA, **ctx(WHITE, VERM, ULTRA)),
         hero=dict(color=INK, crop="22 30 56 56", **ctx(VERM, WHITE, INK))),
    dict(key="archivolts", title="Portal", fn=archivolts,
         story="Arches stepping back into the wall, as on a Romanesque church door, with a lit door at the "
               "centre. Layers of shelter around one light; the bands work as a pattern too.",
         light=ctx(INK, VERM, WHITE), dark=ctx(WHITE, VERM, INK),
         tile=dict(color=INK, **ctx(WHITE, VERM, INK)),
         hero=dict(color=VERM, crop="6 10 88 88", **ctx(INK, WHITE, VERM))),
    dict(key="arcade", title="Arcade", fn=arcade,
         story="An aqueduct's run of arches: three bays, one for each mode, the middle one lit. "
               "The most systematic of the set: bays can light up for whichever mode is working.",
         light=ctx(INK, VERM, WHITE), dark=ctx(WHITE, VERM, INK),
         tile=dict(color=ACID, **ctx(INK, VERM, ACID)),
         hero=dict(color=INK, crop="30 30 50 50", **ctx(ACID, VERM, INK))),
    dict(key="half-arch-f", title="Half-arch f", fn=half_arch_f,
         story="Half an arch is already a lowercase f: a pier, a quarter ring, an impost for the crossbar, "
               "and the keystone where the f's hook ends. The letter and the building are the same drawing.",
         light=ctx(INK, VERM, WHITE), dark=ctx(WHITE, VERM, INK),
         tile=dict(color=ULTRA, **ctx(WHITE, VERM, ULTRA)),
         hero=dict(color=ULTRA, crop="4 2 80 80", **ctx(WHITE, VERM, ULTRA))),
]


# ------------------------------------------------------------ arch anatomy diagram
def anatomy():
    cx, cy, r0, r1 = 300, 230, 88, 168
    parts = [wedge(cx, cy, r0, r1, 180, 360, "#FFFFFF"),
             f'<rect x="{cx - r1}" y="{cy + 12}" width="{r1 - r0}" height="120" fill="#FFFFFF"/>',
             f'<rect x="{cx + r0}" y="{cy + 12}" width="{r1 - r0}" height="120" fill="#FFFFFF"/>',
             f'<rect x="{cx - r1 - 14}" y="{cy}" width="{r1 - r0 + 28}" height="12" fill="#FFFFFF"/>',
             f'<rect x="{cx + r0 - 14}" y="{cy}" width="{r1 - r0 + 28}" height="12" fill="#FFFFFF"/>']
    step = 180 / 9
    parts += [joint(cx, cy, r0 - 2, r1 + 2, 180 + step * k, 7).replace("var(--bg)", "#111111") for k in range(1, 9)]
    parts.append(wedge(cx, cy, r0 - 12, r1 + 14, 270 - step / 2, 270 + step / 2, VERM))

    def label(x, y, tx, ty, text, anchor="start"):
        return (f'<path d="M{x},{y} L{tx},{ty}" stroke="#9A9A9A" stroke-width="1.5" fill="none"/>'
                f'<circle cx="{x}" cy="{y}" r="4" fill="#9A9A9A"/>'
                f'<text x="{tx + (8 if anchor == "start" else -8)}" y="{ty + 5}" text-anchor="{anchor}" '
                f'font-family="Helvetica Neue, Arial, sans-serif" font-weight="700" font-size="16" fill="#FFFFFF">{text}</text>')
    vx, vy = pol(cx, cy, 128, 210)
    parts += [label(cx, cy - r1 - 4, cx + 150, 24, "Keystone"),
              label(vx, vy, 90, 70, "Voussoir", "end"),
              label(cx + r1 - 20, cy + 6, 540, 200, "Impost"),
              label(cx + r1 - 30, cy + 90, 540, 300, "Pier"),
              label(cx - 62, cy - 62, cx - 6, cy + 70, "Intrados", "end"),
              label(cx + 140, cy - 100, 540, 100, "Archivolt")]
    return f'<svg viewBox="0 0 620 380" role="img" aria-label="Parts of a Roman arch">{"".join(parts)}</svg>'


def main():
    data = []
    for c in CONCEPTS:
        inner = c["fn"]()
        (HERE / f"{c['key']}.svg").write_text(
            r2.sheet_svg(c, inner).replace("Frith, round 2:", "Frith, round 3:"))
        lv, lb = r2.lockup(inner)
        item = {k: c[k] for k in ("key", "title", "story", "light", "dark", "tile", "hero")}
        item.update(svg=inner, lockup_vb=lv, lockup=lb)
        data.append(item)

    tpl = (HERE / "index.template.html").read_text()
    out = tpl.replace("/*CONCEPTS*/[]", json.dumps(data, ensure_ascii=False))
    out = out.replace("<!--ANATOMY-->", anatomy())
    (HERE / "index.html").write_text(out)
    print(f"wrote {len(data)} concepts")


if __name__ == "__main__":
    main()
