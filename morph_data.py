"""Outlines for the morphing glyph on the site (site/morph.json).

Each keyframe is a character in one style at one named weight. Its outline is
taken from the static TTF, with overlaps removed, curves flattened to polygons
and the glyph centred on x = 0 (y-up font units, baseline at 0). The page pairs
the contours of one keyframe with the next and interpolates them, so character,
style and weight all change in one continuous motion.

    .venv/bin/python morph_data.py      (pack_site.py runs it too)
"""
import json
import math
import os

import pathops
from fontTools.pens.basePen import BasePen
from fontTools.ttLib import TTFont

HERE = os.path.dirname(os.path.abspath(__file__))
TTF = os.path.join(HERE, "fonts", "ttf")
OUT = os.path.join(HERE, "site", "morph.json")

NAMES = {300: "Light", 400: "Regular", 500: "Medium", 700: "Bold", 800: "ExtraBold", 900: "Black"}
STYLES = {"sans": ("FFWDSans-{}.ttf", "FFWD Sans"), "italic": ("FFWDSans-{}Italic.ttf", "FFWD Sans Italic"),
          "mono": ("FFWDMono-{}.ttf", "FFWD Mono")}

# (character, script, style, weight): every step changes all three, and swings across the axis
KEYS = [
    ("a", "Latin", "sans", 300), ("Ж", "Cyrillic", "sans", 900), ("λ", "Greek", "italic", 300),
    ("&", "Symbol", "mono", 700), ("ẞ", "Latin", "sans", 400), ("ự", "Vietnamese", "italic", 900),
    ("g", "Latin", "mono", 300), ("Ω", "Greek", "sans", 800), ("ф", "Cyrillic", "italic", 300),
    ("7", "Figure", "mono", 700), ("ð", "Latin", "sans", 300), ("ξ", "Greek", "italic", 800),
    ("Я", "Cyrillic", "mono", 400), ("@", "Symbol", "sans", 900), ("k", "Latin", "italic", 400),
    ("ỗ", "Vietnamese", "mono", 700), ("€", "Currency", "sans", 300), ("R", "Latin", "italic", 900),
    ("ж", "Cyrillic", "mono", 300), ("ß", "Latin", "sans", 700), ("?", "Symbol", "italic", 300),
    ("þ", "Latin", "mono", 700), ("Ψ", "Greek", "sans", 300), ("₴", "Currency", "italic", 900),
]

STEP = 28  # longest flattened segment along a curve, font units


class FlatPen(BasePen):
    """Flattens a glyph into closed polygons."""

    def __init__(self):
        super().__init__(None)
        self.rings, self.cur = [], []

    def _moveTo(self, p):
        self.cur = [p]

    def _lineTo(self, p):
        self.cur.append(p)

    def _curveToOne(self, p1, p2, p3):
        p0 = self.cur[-1]
        n = max(2, math.ceil((math.dist(p0, p1) + math.dist(p1, p2) + math.dist(p2, p3)) / STEP))
        for i in range(1, n + 1):
            t = i / n; u = 1 - t
            self.cur.append((u**3 * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t**3 * p3[0],
                             u**3 * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t**3 * p3[1]))

    def _qCurveToOne(self, p1, p2):
        p0 = self.cur[-1]
        n = max(2, math.ceil((math.dist(p0, p1) + math.dist(p1, p2)) / STEP))
        for i in range(1, n + 1):
            t = i / n; u = 1 - t
            self.cur.append((u * u * p0[0] + 2 * u * t * p1[0] + t * t * p2[0],
                             u * u * p0[1] + 2 * u * t * p1[1] + t * t * p2[1]))

    def _closePath(self):
        ring = self.cur
        if len(ring) > 1 and math.dist(ring[0], ring[-1]) < 0.5:
            ring = ring[:-1]
        if len(ring) >= 3:
            self.rings.append(ring)
        self.cur = []

    _endPath = _closePath


_fonts = {}


def outline(ch, style, weight):
    fn = STYLES[style][0].format(NAMES[weight])
    if style == "italic" and weight == 400:
        fn = "FFWDSans-Italic.ttf"
    f = _fonts.setdefault(fn, TTFont(os.path.join(TTF, fn)))
    gs = f.getGlyphSet()
    path = pathops.Path()
    gs[f.getBestCmap()[ord(ch)]].draw(path.getPen(glyphSet=gs))
    path.simplify(fix_winding=True)
    pen = FlatPen()
    path.draw(pen)
    area = lambda r: abs(sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(r, r[1:] + r[:1]))) / 2
    pen.rings = [r for r in pen.rings if area(r) > 400]   # slivers left by overlap removal
    xs = [x for r in pen.rings for x, _ in r]
    cx = (min(xs) + max(xs)) / 2
    return [[v for x, y in r for v in (round(x - cx), round(y))] for r in pen.rings]


def build():
    keys = [{"c": c, "s": scr, "st": st, "f": STYLES[st][1], "w": w, "r": outline(c, st, w)} for c, scr, st, w in KEYS]
    with open(OUT, "w") as fh:
        json.dump(keys, fh, separators=(",", ":"), ensure_ascii=False)
    return OUT


if __name__ == "__main__":
    p = build()
    print(p, os.path.getsize(p), "bytes")
