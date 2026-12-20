"""Prepares site/ (the page at ffwd.oknice.dev) from a finished font build.

    .venv/bin/python pack_site.py

- copies the variable WOFF2 fonts the pages use into site/fonts/ and specimen/fonts/,
  and stamps each @font-face URL with ?v=<hash of the file>, so browsers fetch new fonts
- packs site/FFWD.zip, the download: variable, static TTF and static WOFF2
- draws site/og.jpg, the 1200 x 630 social preview, in FFWD Sans
- writes site/morph.json, the outlines of the morphing glyph (morph_data.py)

Run it after sans.py, sans_italic.py, build.py and vf.py.
"""
import hashlib
import math
import os
import re
import shutil
import zipfile

from PIL import Image, ImageDraw, ImageFont

import morph_data
from build import VERSION

HERE = os.path.dirname(os.path.abspath(__file__))
FONTS, SITE = os.path.join(HERE, "fonts"), os.path.join(HERE, "site")

WEB = {"FFWDSans[wght].woff2": "FFWDSans-VF.woff2",
       "FFWDSans-Italic[wght].woff2": "FFWDSans-Italic-VF.woff2",
       "FFWDMono[wght].woff2": "FFWDMono-VF.woff2"}

READ_ME = f"""FFWD: a type family for video streaming. Version {VERSION}.
https://ffwd.oknice.dev

variable/  FFWD Sans and FFWD Sans Italic, weight 300-900, and FFWD Mono,
           weight 300-700 (TTF for desktop and apps, WOFF2 for the web).
           Use these where you can.
ttf/       Static Light, Regular, Medium and Bold, plus ExtraBold and Black for
           Sans, autohinted, for platforms without variable-font support.
woff2/     The same static fonts for the web.

Licensed under the SIL Open Font License 1.1.
"""


def web_fonts():
    for page in ("site", "specimen"):
        root = os.path.join(HERE, page)
        html_path = os.path.join(root, "index.html")
        html = open(html_path, encoding="utf-8").read()
        for src, dst in WEB.items():
            data = open(os.path.join(FONTS, "variable", src), "rb").read()
            with open(os.path.join(root, "fonts", dst), "wb") as f:
                f.write(data)
            v = hashlib.sha256(data).hexdigest()[:8]
            html = re.sub(r"fonts/" + re.escape(dst) + r"(\?v=[^)\"']*)?", f"fonts/{dst}?v={v}", html)
        open(html_path, "w", encoding="utf-8").write(html)


def pack():
    out = os.path.join(SITE, "FFWD.zip")
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        # fixed dates, so the zip only changes when a font does
        put = lambda name, data: z.writestr(zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0)), data, zipfile.ZIP_DEFLATED)
        put("FFWD/README.txt", READ_ME)
        for sub in ("variable", "ttf", "woff2"):
            for f in sorted(os.listdir(os.path.join(FONTS, sub))):
                if f.endswith((".ttf", ".woff2")):
                    put(f"FFWD/{sub}/{f}", open(os.path.join(FONTS, sub, f), "rb").read())
        lic = os.path.join(HERE, "OFL.txt")
        if os.path.exists(lic):
            put("FFWD/OFL.txt", open(lic, "rb").read())
    return out


def rounded_tri(pts, r, steps=10):
    """A triangle with circular fillets of radius r, as a polygon."""
    out = []
    n = len(pts)
    for i in range(n):
        P, A, B = pts[i], pts[i - 1], pts[(i + 1) % n]
        u = lambda a, b: ((a[0] - b[0]) / math.dist(a, b), (a[1] - b[1]) / math.dist(a, b))
        u1, u2 = u(A, P), u(B, P)
        th = math.acos(u1[0] * u2[0] + u1[1] * u2[1])
        bis = ((u1[0] + u2[0]), (u1[1] + u2[1]))
        L = math.hypot(*bis)
        c = (P[0] + bis[0] / L * r / math.sin(th / 2), P[1] + bis[1] / L * r / math.sin(th / 2))
        t = r / math.tan(th / 2)
        p1, p2 = (P[0] + u1[0] * t, P[1] + u1[1] * t), (P[0] + u2[0] * t, P[1] + u2[1] * t)
        a1, a2 = math.atan2(p1[1] - c[1], p1[0] - c[0]), math.atan2(p2[1] - c[1], p2[0] - c[0])
        da = (a2 - a1 + math.pi) % (2 * math.pi) - math.pi
        out += [(c[0] + r * math.cos(a1 + da * k / steps), c[1] + r * math.sin(a1 + da * k / steps)) for k in range(steps + 1)]
    return out


def mark(size):
    """The FFWD mark (two play triangles, orange then white, rounded), RGBA."""
    S = 4 * size
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    dr = ImageDraw.Draw(im)
    k = S / 60                      # drawn in a 60-unit box: triangles 30 wide, 44 tall
    r = 3.6 * k
    th = 2 * math.atan(22 / 30)
    pb = (r / math.sin(th / 2) - r) / k
    tri = lambda x0: [(x0 * k, 8 * k), ((x0 + 30) * k, 30 * k), (x0 * k, 52 * k)]
    dr.polygon(rounded_tri(tri(30), r), fill="#ffffff")
    dr.polygon(rounded_tri(tri(pb), r), fill="#ff5b3a")
    return im.resize((size, size), Image.LANCZOS)


def og():
    W, H = 1200, 630
    im = Image.new("RGB", (W, H), "#2233ff")
    dr = ImageDraw.Draw(im)
    ttf = lambda n, s: ImageFont.truetype(os.path.join(FONTS, "ttf", n), s)
    big = ttf("FFWDSans-Medium.ttf", 330)
    for dx, col in ((-44, "#4d57ff"), (-22, "#ff5b3a"), (0, "#ffffff")):
        dr.text((70 + dx + 44, 60), "FFWD", font=big, fill=col)
    head = ttf("FFWDSans-Bold.ttf", 60)
    base = 440 + head.getmetrics()[0]         # baseline of the headline
    dr.text((70, base), "Type that keeps up.", font=head, fill="#ffffff", anchor="ls")
    dr.text((70, 520), "Sans · Sans Italic · Mono  ·  free, variable 300–900", font=ttf("FFWDSans-Regular.ttf", 32), fill="#a6ecff")
    # the URL sits on the headline's baseline, its right edge flush with the wordmark's D
    right = dr.textbbox((70 + 44, 60), "FFWD", font=big)[2]
    tc = ttf("FFWDMono-Medium.ttf", 30)
    dr.text((right, base), "ffwd.oknice.dev", font=tc, fill="#ffffff", anchor="rs")
    cap = -dr.textbbox((0, 0), "H", font=tc, anchor="ls")[1]
    url_w = dr.textlength("ffwd.oknice.dev", font=tc)
    size = round(cap * 1.3 * 60 / 44)         # the triangles a little taller than the caps
    m = mark(size)
    im.paste(m, (round(right - url_w - 14 - size), round(base - cap / 2 - size / 2)), m)
    out = os.path.join(SITE, "og.jpg")
    im.save(out, quality=86, optimize=True, progressive=True)
    return out


if __name__ == "__main__":
    web_fonts()
    for f in (pack(), og(), morph_data.build()):
        print(os.path.relpath(f, HERE), os.path.getsize(f), "bytes")
