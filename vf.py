#!/usr/bin/env python3
"""
FFWD Mono / FFWD Sans — variable font build (wght 300–900).

build.py expands skeletons with Skia and removes overlaps, which is ideal for
static fonts but gives every weight a different point structure. Here each
stroke is expanded by our own offsetter whose output has the same structure
for any stroke width: every point is a fixed function of the skeleton plus
(width/2) along a fixed direction. Strokes stay as separate, overlapping
contours (normal for variable fonts; OVERLAP_SIMPLE is set). Structural choices
(joins, caps, degenerate cases) are made once on the default master and replayed
on the others, so the masters are always point-compatible.

    .venv/bin/python vf.py                    # every family -> fonts/variable/
    .venv/bin/python vf.py sans sans-italic   # FFWDSans[wght] and FFWDSans-Italic[wght]
"""
import math
import os

from fontTools.cu2qu import curves_to_quadratic
from fontTools.designspaceLib import (AxisDescriptor, DesignSpaceDocument, InstanceDescriptor,
                                      SourceDescriptor)
from fontTools.feaLib.builder import addOpenTypeFeaturesFromString
from fontTools.fontBuilder import FontBuilder
from fontTools.ttLib import TTFont, newTable
from fontTools.ttLib.tables import ttProgram
from fontTools.ttLib.tables._g_l_y_f import Glyph, GlyphCoordinates, flagOnCurve, flagOverlapSimple
from fontTools.ttLib.tables.O_S_2f_2 import Panose
from fontTools import varLib
from fontTools.otlLib.builder import buildStatTable

import importlib

from build import LEGAL

B = None          # the family module (build = mono, sans = sans), set by main()
MAX_ERR = 0.8


# --------------------------------------------------------------- helpers ---
class Decider:
    """Records structural decisions on the reference master; replays them on others."""

    def __init__(self, rec=None):
        self.replay = rec is not None
        self.rec = [] if rec is None else rec
        self.i = 0

    def __call__(self, fn):
        if self.replay:
            v = self.rec[self.i]
            self.i += 1
            return v
        v = fn()
        self.rec.append(v)
        return v


def sub(a, b):
    return (a[0] - b[0], a[1] - b[1])


def add(a, b, s=1.0):
    return (a[0] + b[0] * s, a[1] + b[1] * s)


def unit(v):
    L = math.hypot(*v)
    return (v[0] / L, v[1] / L) if L > 1e-9 else None


def lnorm(t):
    return (-t[1], t[0])


def cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


def t_start(seg):
    p0 = seg[1]
    for q in seg[2:]:
        t = unit(sub(q, p0))
        if t:
            return t
    return (1.0, 0.0)


def t_end(seg):
    p3 = seg[-1]
    for q in reversed(seg[1:-1]):
        t = unit(sub(p3, q))
        if t:
            return t
    return (1.0, 0.0)


def split_half(seg):
    p0, p1, p2, p3 = seg[1:]
    m = lambda a, b: ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
    a, b, c = m(p0, p1), m(p1, p2), m(p2, p3)
    d, e = m(a, b), m(b, c)
    f = m(d, e)
    return ("C", p0, a, d, f), ("C", f, e, c, p3)


def rev(seg):
    return (seg[0],) + tuple(reversed(seg[1:]))


def rev_chain(chain):
    return [rev(s) for s in reversed(chain)]


def subpaths(cmds, dec):
    """Pen commands -> [(segments, closed)]; cubics are split in half for accuracy."""
    out, segs, cur, start = [], None, None, None
    for c in cmds:
        if c[0] == "M":
            if segs:
                out.append((segs, False))
            segs, cur, start = [], c[1], c[1]
        elif c[0] == "L":
            segs.append(("L", cur, c[1])); cur = c[1]
        elif c[0] == "C":
            segs.extend(split_half(("C", cur, c[1], c[2], c[3]))); cur = c[3]
        elif c[0] == "Z":
            if dec(lambda: math.dist(cur, start) > 1e-6):
                segs.append(("L", cur, start))
            out.append((segs, True)); segs, cur = None, start
    if segs:
        out.append((segs, False))
    # drop zero-length segments (decided on the reference)
    res = []
    for segs, closed in out:
        keep = [s for s in segs if dec(lambda s=s: math.dist(s[1], s[-1]) > 1e-6
                                       or (s[0] == "C" and max(math.dist(s[1], q) for q in s[2:]) > 1e-6))]
        res.append((keep, closed))
    return res


# -------------------------------------------------------------- offsetter --
def offset_seg(seg, s, dec):
    if seg[0] == "L":
        n = lnorm(t_start(seg))
        return ("L", add(seg[1], n, s), add(seg[2], n, s))
    p0, p1, p2, p3 = seg[1:]
    t0, t3 = t_start(seg), t_end(seg)
    n0, n3 = lnorm(t0), lnorm(t3)
    M = ((p0[0] + 3 * p1[0] + 3 * p2[0] + p3[0]) / 8, (p0[1] + 3 * p1[1] + 3 * p2[1] + p3[1]) / 8)
    dm = (p3[0] + p2[0] - p1[0] - p0[0], p3[1] + p2[1] - p1[1] - p0[1])
    nm = lnorm(unit(dm) or t0)
    A, D = add(p0, n0, s), add(p3, n3, s)
    Mo = add(M, nm, s)
    rhs = ((8 * Mo[0] - 4 * A[0] - 4 * D[0]) / 3, (8 * Mo[1] - 4 * A[1] - 4 * D[1]) / 3)
    det = -t0[0] * t3[1] + t0[1] * t3[0]
    if dec(lambda: abs(det) > 0.03):
        a = (rhs[0] * (-t3[1]) - (-t3[0]) * rhs[1]) / det
        b = (t0[0] * rhs[1] - t0[1] * rhs[0]) / det
        return ("C", A, add(A, t0, a), add(D, t3, -b), D)
    return ("C", A, add(p1, n0, s), add(p2, n3, s), D)


def arc_pieces(v, r, a0, phi, m):
    out = []
    d = phi / m
    k = 4 / 3 * math.tan(d / 4)
    for j in range(m):
        a, b = a0 + j * d, a0 + (j + 1) * d
        P0 = (v[0] + r * math.cos(a), v[1] + r * math.sin(a))
        P3 = (v[0] + r * math.cos(b), v[1] + r * math.sin(b))
        P1 = (P0[0] - k * r * math.sin(a), P0[1] + k * r * math.cos(a))
        P2 = (P3[0] + k * r * math.sin(b), P3[1] - k * r * math.cos(b))
        out.append(("C", P0, P1, P2, P3))
    return out


def chain(segs, s, closed, dec):
    offs = [offset_seg(sg, s, dec) for sg in segs]
    n = len(segs)
    out = []
    pairs = list(range(1, n)) + ([0] if closed else [])
    joins = {}
    for i in pairs:
        prev, cur = segs[i - 1], segs[i]
        t1, t2 = t_end(prev), t_start(cur)
        phi = math.atan2(cross(t1, t2), t1[0] * t2[0] + t1[1] * t2[1])
        v = cur[1]
        kind = dec(lambda: "none" if abs(phi) < math.radians(2)
                   else ("outer" if (s > 0) == (phi < 0) else "inner"))
        A, Bp = offs[i - 1][-1], offs[i][1]
        if kind == "none":
            offs[i] = (offs[i][0], A) + offs[i][2:]
            joins[i] = []
        elif kind == "outer":
            m = dec(lambda: max(1, math.ceil(abs(phi) / (math.pi / 2) - 1e-6)))
            u = lnorm(t1)
            if s < 0:
                u = (-u[0], -u[1])
            joins[i] = arc_pieces(v, abs(s), math.atan2(u[1], u[0]), phi, m)
        else:
            joins[i] = [("L", A, v), ("L", v, Bp)]
    for i in range(n):
        if i in joins and i > 0:
            out.extend(joins[i])
        out.append(offs[i])
    if closed:
        out.extend(joins[0])
        # make the closing join land exactly on the first point
        if not joins[0]:
            out[0] = (out[0][0], out[-1][-1]) + out[0][2:]
    return out


def cap(v, t, h, kind, start):
    n = lnorm(t)
    if kind == "butt":
        a, b = (add(v, n, -h), add(v, n, h)) if start else (add(v, n, h), add(v, n, -h))
        return [("L", a, b)]
    u = (-n[0], -n[1]) if start else n
    return arc_pieces(v, h, math.atan2(u[1], u[0]), -math.pi, 2)


def stroke_contours(cmds, w, capkind, dec):
    h = w / 2
    res = []
    for segs, closed in subpaths(cmds, dec):
        if not segs:
            continue
        left = chain(segs, h, closed, dec)
        right = chain(segs, -h, closed, dec)
        if closed:
            res += [left, rev_chain(right)]
        else:
            c = left + cap(segs[-1][-1], t_end(segs[-1]), h, capkind, False)
            c += rev_chain(right) + cap(segs[0][1], t_start(segs[0]), h, capkind, True)
            res.append(c)
    return res


def area(ch):
    pts = [p for sg in ch for p in sg[1:]]
    return sum(cross(pts[i], pts[(i + 1) % len(pts)]) for i in range(len(pts))) / 2


def fill_contours(cmds, hole, dec):
    res = []
    for segs, _ in subpaths(cmds, dec):
        if not segs:
            continue
        a = area(segs)
        # TrueType: filled contours clockwise (negative area), holes counter-clockwise
        if dec(lambda: (a > 0) != hole):
            segs = rev_chain(segs)
        res.append(segs)
    return res


def glyph_contours(g, dec):
    out = []
    for it in g.items:
        if it[0] == "S":
            out += stroke_contours(it[1].cmds, it[2], it[3], dec)
        else:
            out += fill_contours(it[1].cmds, it[0] == "X", dec)
    return out


# ------------------------------------------------------- glyph assembly ----
def compatible_glyphs(name):
    """Return {sw: Glyph} with identical structure for every master."""
    gs, advs = {}, {}
    for _, _, sw in B.MASTERS:
        gs[sw], advs[sw] = B.make(name, sw)
    DEFAULT_SW = B.DEFAULT_SW
    ref = gs[DEFAULT_SW]
    sig = lambda g: [(it[0], it[3] if it[0] == "S" else None, [c[0] for c in it[1].cmds]) for it in g.items]
    for sw, g in gs.items():
        assert sig(g) == sig(ref), f"{name}: skeleton structure differs at sw={sw}"
    d0 = Decider()
    conts = {DEFAULT_SW: glyph_contours(ref, d0)}
    rec = d0.rec
    for sw, g in gs.items():
        if sw != DEFAULT_SW:
            conts[sw] = glyph_contours(g, Decider(list(rec)))
            own = Decider()
            glyph_contours(g, own)
            if own.rec != rec:
                print(f"  warning: {name} makes different structural choices at sw={sw}")
    order = [sw for _, _, sw in B.MASTERS]
    for sw in order:
        assert len(conts[sw]) == len(conts[DEFAULT_SW]), name
        for a, b in zip(conts[sw], conts[DEFAULT_SW]):
            assert [s[0] for s in a] == [s[0] for s in b], f"{name}: contour structure differs"

    pts = {sw: [] for sw in order}
    flags, ends = [], []
    for ci in range(len(conts[DEFAULT_SW])):
        ch = {sw: conts[sw][ci] for sw in order}
        for sw in order:
            pts[sw].append(ch[sw][0][1])
        flags.append(flagOnCurve)
        nseg = len(ch[DEFAULT_SW])
        for si in range(nseg):
            kind = ch[DEFAULT_SW][si][0]
            last = si == nseg - 1
            if kind == "L":
                if not last:
                    for sw in order:
                        pts[sw].append(ch[sw][si][2])
                    flags.append(flagOnCurve)
            else:
                qs = curves_to_quadratic([ch[sw][si][1:] for sw in order], [MAX_ERR] * len(order))
                for sw, q in zip(order, qs):
                    pts[sw].extend(q[1:-1] if last else q[1:])
                k = len(qs[0]) - 2
                flags.extend([0] * k)
                if not last:
                    flags.append(flagOnCurve)
        ends.append(len(flags) - 1)

    out = {}
    for sw in order:
        gl = Glyph()
        if not ends:
            gl.numberOfContours = 0
        else:
            gl.numberOfContours = len(ends)
            gl.coordinates = GlyphCoordinates([(round(x), round(y)) for x, y in pts[sw]])
            fl = bytearray(flags)
            fl[0] |= flagOverlapSimple
            gl.flags = fl
            gl.endPtsOfContours = ends
            gl.program = ttProgram.Program()
            gl.program.fromBytecode(b"")
        gl.adv = advs[sw]
        out[sw] = gl
    return out


# ------------------------------------------------------------- the font ----
def sty(style):
    """Style name in this family: 'Light', or 'Light Italic' in an italic."""
    return B.style_name(style) if hasattr(B, "style_name") else style


def italic():
    return getattr(B, "ITALIC", False)


def master_font(style, weight, sw, glyphs, cmap, ymin, ymax, fea_text):
    order = [n for n, _ in B.ORDER]
    enc = [n for n, u in B.ORDER if u and glyphs[n].adv]
    xavg = round(sum(glyphs[n].adv for n in enc) / len(enc))
    fb = FontBuilder(B.UPM, isTTF=True)
    fb.setupGlyphOrder(order)
    fb.setupCharacterMap(cmap)
    fb.setupGlyf(glyphs)
    metrics = {}
    for n in order:
        g = glyphs[n]
        g.recalcBounds(None)
        metrics[n] = (g.adv, g.xMin if g.numberOfContours else 0)
    fb.setupHorizontalMetrics(metrics)
    fb.setupHorizontalHeader(ascent=B.LINE_ASC, descent=B.LINE_DESC, lineGap=0,
                             **(B.caret() if hasattr(B, "caret") else {}))
    ps = f"{B.PSNAME}-{sty(style).replace(' ', '')}"
    fb.setupNameTable({
        "familyName": B.FAMILY,
        "styleName": sty("Bold" if style == "Bold" else "Regular"),
        "uniqueFontIdentifier": f"{B.VERSION};OKNC;{ps}",
        "fullName": f"{B.FAMILY} {sty(style)}",
        "version": f"Version {B.VERSION}",
        "psName": ps,
        "manufacturer": "oknice.dev",
        "description": B.DESCRIPTION,
        "typographicFamily": B.FAMILY,
        "typographicSubfamily": sty(style),
        **LEGAL,
    })
    pan = Panose()
    pan.bFamilyType = 2
    pan.bSerifStyle, pan.bProportion = (15, 9) if B.FIXED_PITCH else (11, 3)
    pan.bWeight = {300: 3, 400: 5, 700: 8, 800: 9, 900: 10}[weight]
    fb.setupOS2(
        version=4, xAvgCharWidth=xavg, usWeightClass=weight, fsType=0,
        sTypoAscender=B.LINE_ASC, sTypoDescender=B.LINE_DESC, sTypoLineGap=0,
        usWinAscent=max(B.LINE_ASC, ymax), usWinDescent=max(-B.LINE_DESC, -ymin),
        sxHeight=B.XH, sCapHeight=B.CAP, achVendID="OKNC",
        fsSelection=(B.fs_selection(style) if hasattr(B, "fs_selection")
                     else (0x20 if style == "Bold" else 0x40) | 0x80),
        panose=pan, ulCodePageRange1=1, ulCodePageRange2=0,
        yStrikeoutPosition=280, yStrikeoutSize=round(sw * 0.8),
    )
    fb.setupPost(isFixedPitch=int(B.FIXED_PITCH), underlinePosition=-130,
                 underlineThickness=round(sw * 0.8),
                 italicAngle=-B.SLANT if italic() else 0)
    fb.font["head"].macStyle = (B.mac_style(style) if hasattr(B, "mac_style")
                                else (1 if style == "Bold" else 0))
    fb.font["head"].fontRevision = float(B.VERSION)
    addOpenTypeFeaturesFromString(fb.font, fea_text)
    fb.font["OS/2"].recalcUnicodeRanges(fb.font)
    return fb.font


def build_family(modname):
    global B
    B = importlib.import_module(modname)
    MASTERS, AXIS_MAP, INSTANCES = B.MASTERS, B.AXIS_MAP, B.INSTANCES
    fea_text = B.fea()
    order = [n for n, _ in B.ORDER]
    per = {sw: {} for _, _, sw in MASTERS}
    cmap = {}
    for name, unis in B.ORDER:
        for sw, gl in compatible_glyphs(name).items():
            per[sw][name] = gl
        for u in unis:
            cmap[u] = name
    ymin = ymax = 0
    for sw in per:
        for gl in per[sw].values():
            if gl.numberOfContours:
                gl.recalcBounds(None)
                ymin, ymax = min(ymin, gl.yMin), max(ymax, gl.yMax)

    doc = DesignSpaceDocument()
    ax = AxisDescriptor()
    ax.tag, ax.name = "wght", "Weight"
    wmin, wmax = AXIS_MAP[0][0], AXIS_MAP[-1][0]
    ax.minimum, ax.default, ax.maximum = wmin, 400, wmax
    ax.map = AXIS_MAP
    doc.addAxis(ax)
    for style, weight, sw in MASTERS:
        src = SourceDescriptor()
        src.font = master_font(style, weight, sw, per[sw], cmap, ymin, ymax, fea_text)
        src.location = {"Weight": sw}
        src.styleName = sty(style)
        src.familyName = B.FAMILY
        doc.addSource(src)
    for style, wt in INSTANCES:
        ins = InstanceDescriptor()
        ins.familyName, ins.styleName = B.FAMILY, sty(style)
        ins.designLocation = {"Weight": dict(AXIS_MAP)[wt]}
        ins.postScriptFontName = f"{B.PSNAME}-{sty(style).replace(' ', '')}"
        doc.addInstance(ins)

    vf, _, _ = varLib.build(doc, exclude=["MVAR", "STAT"])
    # STAT: named weights (Regular elided), plus an ital axis where the family has an
    # italic, so apps see the upright and the italic variable fonts as one family
    axes = [dict(tag="wght", name="Weight",
                 values=[dict(value=v, name=n, flags=0x2 if v == 400 else 0) for n, v in INSTANCES])]
    if getattr(B, "ITALIC_AXIS", False):
        axes.append(dict(tag="ital", name="Italic", values=[
            dict(value=1, name="Italic") if italic()
            else dict(value=0, name="Roman", flags=0x2, linkedValue=1)]))
    buildStatTable(vf, axes, elidedFallbackName="Italic" if italic() else "Regular")
    gasp = newTable("gasp")
    gasp.gaspRange = {0xFFFF: 0x000A}
    vf["gasp"] = gasp
    vf["name"].setName(getattr(B, "VF_PSPREFIX", B.PSNAME), 25, 3, 1, 0x409)   # variations PostScript name prefix

    os.makedirs(os.path.join(B.ROOT, "fonts/variable"), exist_ok=True)
    path = os.path.join(B.ROOT, f"fonts/variable/{getattr(B, 'VF_FILE', B.PSNAME)}[wght].ttf")
    vf.save(path)
    ft = TTFont(path)
    ft.flavor = "woff2"
    ft.save(path.replace(".ttf", ".woff2"))
    print(f"{getattr(B, 'VF_FILE', B.PSNAME)}[wght]: {len(order)} glyphs, wght {wmin}-{wmax}, y {ymin}..{ymax}, "
          f"{os.path.getsize(path)} bytes")


def main():
    import sys
    fams = {"mono": "build", "sans": "sans", "sans-italic": "sans_italic"}
    for f in (sys.argv[1:] or ["mono", "sans", "sans-italic"]):
        build_family(fams[f])


if __name__ == "__main__":
    main()
