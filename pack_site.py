"""Prepares site/ (the page at ffwd.oknice.dev) from a finished font build.

    .venv/bin/python pack_site.py

- copies the variable WOFF2 fonts the page itself uses into site/fonts/
- packs site/FFWD.zip, the download: variable, static TTF and static WOFF2
- draws site/og.jpg, the 1200 x 630 social preview, in FFWD Sans

Run it after sans.py, sans_italic.py, build.py and vf.py.
"""
import os
import shutil
import zipfile

from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
FONTS, SITE = os.path.join(HERE, "fonts"), os.path.join(HERE, "site")

WEB = {"FFWDSans[wght].woff2": "FFWDSans-VF.woff2",
       "FFWDSans-Italic[wght].woff2": "FFWDSans-Italic-VF.woff2",
       "FFWDMono[wght].woff2": "FFWDMono-VF.woff2"}

READ_ME = """FFWD: a type family for video streaming. Version 0.100.
https://ffwd.oknice.dev

variable/  FFWD Sans, FFWD Sans Italic and FFWD Mono, weight 300-700 (TTF for
           desktop and apps, WOFF2 for the web). Use these where you can.
ttf/       Static Light, Regular, Medium and Bold, autohinted, for platforms
           without variable-font support.
woff2/     The same static fonts for the web.

Licensed under the SIL Open Font License 1.1.
"""


def web_fonts():
    for src, dst in WEB.items():
        shutil.copyfile(os.path.join(FONTS, "variable", src), os.path.join(SITE, "fonts", dst))


def pack():
    out = os.path.join(SITE, "FFWD.zip")
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        z.writestr("FFWD/README.txt", READ_ME)
        for sub in ("variable", "ttf", "woff2"):
            for f in sorted(os.listdir(os.path.join(FONTS, sub))):
                if f.endswith((".ttf", ".woff2")):
                    z.write(os.path.join(FONTS, sub, f), f"FFWD/{sub}/{f}")
        lic = os.path.join(HERE, "OFL.txt")
        if os.path.exists(lic):
            z.write(lic, "FFWD/OFL.txt")
    return out


def og():
    W, H = 1200, 630
    im = Image.new("RGB", (W, H), "#2233ff")
    dr = ImageDraw.Draw(im)
    ttf = lambda n, s: ImageFont.truetype(os.path.join(FONTS, "ttf", n), s)
    big = ttf("FFWDSans-Medium.ttf", 330)
    for dx, col in ((-44, "#4d57ff"), (-22, "#ff5b3a"), (0, "#ffffff")):
        dr.text((70 + dx + 44, 60), "FFWD", font=big, fill=col)
    dr.text((70, 440), "Type that keeps up.", font=ttf("FFWDSans-Bold.ttf", 60), fill="#ffffff")
    dr.text((70, 520), "Sans · Sans Italic · Mono  ·  free, variable 300–700", font=ttf("FFWDSans-Regular.ttf", 32), fill="#a6ecff")
    tc = ttf("FFWDMono-Medium.ttf", 30)
    dr.text((W - 70, 532), "ffwd.oknice.dev", font=tc, fill="#ffffff", anchor="ra")
    out = os.path.join(SITE, "og.jpg")
    im.save(out, quality=86, optimize=True, progressive=True)
    return out


if __name__ == "__main__":
    web_fonts()
    for f in (pack(), og()):
        print(os.path.relpath(f, HERE), os.path.getsize(f), "bytes")
