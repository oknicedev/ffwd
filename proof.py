#!/usr/bin/env python3
"""Render proof sheets (PNG) from the built TTFs, plus sanity checks."""
import os
import sys

from fontTools.pens.areaPen import AreaPen
from fontTools.ttLib import TTFont
from PIL import Image, ImageDraw, ImageFont

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "proofs")
os.makedirs(OUT, exist_ok=True)
STYLES = ["Light", "Regular", "Medium", "Bold"]
TTF = lambda s: os.path.join(ROOT, f"fonts/ttf/FFWDMono-{s}.ttf")


def check(style):
    f = TTFont(TTF(style))
    gs = f.getGlyphSet()
    glyf = f["glyf"]
    for name in f.getGlyphOrder():
        g = glyf[name]
        if not g.numberOfContours:
            continue
        if g.yMax > 980 or g.yMin < -270 or g.xMin < -5 or g.xMax > 605:
            print(f"  {style} bounds {name}: x {g.xMin}..{g.xMax} y {g.yMin}..{g.yMax}")
        ap = AreaPen(gs)
        gs[name].draw(ap)
        if ap.value > 0:
            print(f"  {style} counter-clockwise outer contour? {name} area={ap.value:.0f}")


def sheet(style, path, size=64):
    font = ImageFont.truetype(TTF(style), size)
    f = TTFont(TTF(style))
    chars = sorted(f.getBestCmap())
    cols = 24
    cw, ch = int(size * 0.6) + 14, int(size * 1.35)
    rows = (len(chars) + cols - 1) // cols
    img = Image.new("L", (cols * cw + 40, rows * ch + 40), 255)
    dr = ImageDraw.Draw(img)
    for i, u in enumerate(chars):
        x, y = 20 + (i % cols) * cw, 20 + (i // cols) * ch
        dr.text((x + 7, y), chr(u), font=font, fill=0)
    img.save(path)


def text_sheet(path, lines, size=40, styles=STYLES, bg=255, fg=0, features=None):
    pad = 30
    lh = int(size * 1.3)
    h = pad * 2 + len(styles) * (len(lines) * lh + 20)
    img = Image.new("L", (1800, h), bg)
    dr = ImageDraw.Draw(img)
    y = pad
    for s in styles:
        font = ImageFont.truetype(TTF(s), size, layout_engine=ImageFont.Layout.RAQM)
        for ln in lines:
            dr.text((pad, y), ln, font=font, fill=fg, features=features)
            y += lh
        y += 20
    img.save(path)


if __name__ == "__main__":
    for s in STYLES:
        if os.path.exists(TTF(s)):
            check(s)
    sheet("Regular", os.path.join(OUT, "charset-regular.png"))
    if os.path.exists(TTF("Bold")):
        sheet("Bold", os.path.join(OUT, "charset-bold.png"))
    styles = [s for s in STYLES if os.path.exists(TTF(s))]
    text_sheet(os.path.join(OUT, "text.png"), [
        "Hamburgefonstiv 0123456789 {[(<=>)]}",
        "00:42:17.250  1920x1080 @ 60fps  0x1F",
        "The quick brown fox jumps over 13 lazy dogs?",
        "illegal1 = O0o Il1| rn m  ▶ ⏸ ⏹ ⏺ ● LIVE",
    ], styles=styles)
