#!/usr/bin/env python3
"""
FFWD Mono — build script.

Every glyph is drawn as a centre-line skeleton (lines + "squircle" arcs) and
expanded into an outline with round caps and joins (Skia via skia-pathops).
Overlaps are removed and the result is compiled to TrueType with fontTools.
Because the skeleton is independent of stroke width, each weight is the same
drawing expanded with a different pen.

    .venv/bin/python build.py            # builds fonts/ttf + fonts/woff2
"""
import math
import os

import pathops
from fontTools.agl import UV2AGL
from fontTools.feaLib.builder import addOpenTypeFeaturesFromString
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.cu2quPen import Cu2QuPen
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import newTable
from fontTools.ttLib.tables.O_S_2f_2 import Panose

# ---------------------------------------------------------------- metrics --
UPM = 1000
ADV = 600            # every glyph, always
CAP = 700
XH = 528             # big x-height: 0.754 of cap height, reads at TV distance
ASC = 760
DESC = -210
OV = 10              # overshoot for round shapes
LINE_ASC = 960       # hhea / typo / block elements top
LINE_DESC = -260     # hhea / typo / block elements bottom
K = 0.62             # squircle tension (a true circle is 0.5523)
KC = 0.5523
VERSION = "0.100"
FAMILY = "FFWD Mono"

WEIGHTS = [  # style, usWeightClass, stroke width, panose weight
    ("Light", 300, 56, 3),
    ("Regular", 400, 84, 5),
    ("Medium", 500, 104, 6),
    ("Bold", 700, 126, 8),
]

PSNAME = "FFWDMono"
DESCRIPTION = "FFWD Mono: a monospace for video streaming UIs, subtitles, timecodes and stats overlays."
FIXED_PITCH = True
# variable font: masters and user-weight -> stroke-width map
MASTERS = [("Light", 300, 56), ("Regular", 400, 84), ("Bold", 700, 126)]
DEFAULT_SW = 84
AXIS_MAP = [(300, 56), (400, 84), (500, 104), (700, 126)]
INSTANCES = [("Light", 300), ("Regular", 400), ("Medium", 500), ("Bold", 700)]

ROOT = os.path.dirname(os.path.abspath(__file__))
OUTDIR = os.environ.get("FFWD_OUT", ROOT)


class D:
    """Design context: skeleton coordinates for a given stroke width."""

    def __init__(s, sw):
        s.sw = sw
        h = s.h = sw / 2
        s.B, s.X, s.C, s.A, s.Dn = h, XH - h, CAP - h, ASC - h, DESC + h
        s.o = OV
        s.l, s.r = 86 + h, 514 - h        # lowercase, straight sides
        s.rl, s.rr = 78 + h, 522 - h      # lowercase, round sides
        s.Cl, s.Cr = 80 + h, 520 - h      # caps, straight
        s.Ol, s.Or = 68 + h, 532 - h      # caps, round
        s.dl, s.dr = 92 + h, 508 - h      # figures
        s.cy, s.ry = (s.X + s.B) / 2, (s.X - s.B) / 2 + OV
        s.ccy, s.cry = (s.C + s.B) / 2, (s.C - s.B) / 2 + OV
        s.rd = sw * 0.62 + 6              # dot radius (heavier than stem)
        s.pr = s.rd * 1.3                 # punctuation dot: . , : ; (holds up in code)
        s.MA = 280                        # math axis
        s.idot = XH + (ASC - XH) * 0.62
        s.wm = sw if sw <= 90 else 90 + (sw - 90) * 0.45   # m / w stroke


# ------------------------------------------------------------ geometry -----
def quad_cubic(cx, cy, rx, ry, q, k):
    U = [(1, 0), (0, 1), (-1, 0), (0, -1)]
    u0, u1 = U[q % 4], U[(q + 1) % 4]
    S = (cx + rx * u0[0], cy + ry * u0[1])
    E = (cx + rx * u1[0], cy + ry * u1[1])
    P1 = (S[0] + k * rx * u1[0], S[1] + k * ry * u1[1])
    P2 = (E[0] + k * rx * u0[0], E[1] + k * ry * u0[1])
    return [S, P1, P2, E]


def _split(c, t):
    p0, p1, p2, p3 = c
    lerp = lambda a, b: (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
    a, b, cc = lerp(p0, p1), lerp(p1, p2), lerp(p2, p3)
    dd, e = lerp(a, b), lerp(b, cc)
    f = lerp(dd, e)
    return [p0, a, dd, f], [f, e, cc, p3]


def _sub(c, t0, t1):
    if t1 < 1:
        c, _ = _split(c, t1)
    if t0 > 0:
        _, c = _split(c, t0 / t1)
    return c


def bez(c, t):
    return _split(c, t)[0][3] if t > 0 else c[0]


def arc_segs(cx, cy, rx, ry, a0, a1, k=K):
    """Squircle arc in 'quadrant units': 0=E, 1=N, 2=W, 3=S. a1>a0 is CCW."""
    segs = []
    a = a0
    if a1 > a0:
        while a < a1 - 1e-9:
            q = math.floor(a + 1e-9)
            end = min(a1, q + 1)
            segs.append(_sub(quad_cubic(cx, cy, rx, ry, q, k), a - q, end - q))
            a = end
    else:
        while a > a1 + 1e-9:
            q = math.ceil(a - 1e-9) - 1
            start = max(a1, q)
            s = _sub(quad_cubic(cx, cy, rx, ry, q, k), start - q, a - q)
            segs.append(s[::-1])
            a = start
    return segs


def pt(cx, cy, rx, ry, a, k=K):
    q = math.floor(a)
    return bez(quad_cubic(cx, cy, rx, ry, q, k), a - q)


def inset_poly(pts, r):
    n = len(pts)
    area = sum(pts[i][0] * pts[(i + 1) % n][1] - pts[(i + 1) % n][0] * pts[i][1]
               for i in range(n))
    lines = []
    for i in range(n):
        a, b = pts[i], pts[(i + 1) % n]
        dx, dy = b[0] - a[0], b[1] - a[1]
        L = math.hypot(dx, dy)
        nx, ny = ((-dy / L, dx / L) if area > 0 else (dy / L, -dx / L))
        lines.append(((a[0] + nx * r, a[1] + ny * r), (dx, dy)))
    out = []
    for i in range(n):
        (p1, d1), (p2, d2) = lines[i - 1], lines[i]
        den = d1[0] * d2[1] - d1[1] * d2[0]
        t = ((p2[0] - p1[0]) * d2[1] - (p2[1] - p1[1]) * d2[0]) / den
        out.append((p1[0] + t * d1[0], p1[1] + t * d1[1]))
    return out


# ---------------------------------------------------------- drawing API ----
class Pen:
    def __init__(s):
        s.cmds, s.cur = [], None

    def M(s, x, y):
        s.cmds.append(["M", (x, y)]); s.cur = (x, y); return s

    def L(s, x, y):
        s.cmds.append(["L", (x, y)]); s.cur = (x, y); return s

    def C(s, a, b, c, d, e, f):
        s.cmds.append(["C", (a, b), (c, d), (e, f)]); s.cur = (e, f); return s

    def Z(s):
        s.cmds.append(["Z"]); return s

    def arc(s, cx, cy, rx, ry, a0, a1, k=K):
        segs = arc_segs(cx, cy, rx, ry, a0, a1, k)
        st = segs[0][0]
        if s.cur is None:
            s.M(*st)
        elif math.dist(s.cur, st) > 0.01:
            s.L(*st)
        for c in segs:
            s.C(*c[1], *c[2], *c[3])
        return s

    def map(s, f):
        s.cmds = [[c[0]] + [f(*p) for p in c[1:]] for c in s.cmds]


class G:
    """A glyph under construction: stroked skeletons, fills and cut-outs."""

    def __init__(s, d):
        s.d, s.items = d, []

    def pen(s, w=None, cap="round"):
        p = Pen(); s.items.append(["S", p, w or s.d.sw, cap]); return p

    def fpen(s):
        p = Pen(); s.items.append(["F", p]); return p

    def cut(s):
        p = Pen(); s.items.append(["X", p]); return p

    def line(s, *pts, w=None, cap="round"):
        p = s.pen(w, cap); p.M(*pts[0])
        for q in pts[1:]:
            p.L(*q)
        return p

    def ell(s, cx, cy, rx, ry, w=None, k=K):
        return s.pen(w).arc(cx, cy, rx, ry, 0, 4, k).Z()

    def dot(s, x, y, r):
        s.fpen().arc(x, y, r, r, 0, 4, KC).Z()

    def rect(s, x0, y0, x1, y1, cut=False):
        (s.cut() if cut else s.fpen()).M(x0, y0).L(x0, y1).L(x1, y1).L(x1, y0).Z()

    def rpoly(s, pts, r):
        """Filled convex polygon with corners rounded by radius r."""
        ins = inset_poly(pts, r)
        p = s.fpen(); p.M(*ins[0])
        for q in ins[1:]:
            p.L(*q)
        p.Z()
        p = s.pen(2 * r); p.M(*ins[0])
        for q in ins[1:]:
            p.L(*q)
        p.Z()

    def rrect(s, x0, y0, x1, y1, r):
        s.rpoly([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], r)

    def xform(s, f, start=0, w=None):
        for it in s.items[start:]:
            it[1].map(f)
            if w is not None and it[0] == "S":
                it[2] = w


# ---------------------------------------------------- outline pipeline -----
CAPS = {"round": pathops.LineCap.ROUND_CAP, "butt": pathops.LineCap.BUTT_CAP,
        "square": pathops.LineCap.SQUARE_CAP}


def to_skia(pen):
    p = pathops.Path()
    for c in pen.cmds:
        if c[0] == "M":
            p.moveTo(*c[1])
        elif c[0] == "L":
            p.lineTo(*c[1])
        elif c[0] == "C":
            p.cubicTo(*c[1], *c[2], *c[3])
        else:
            p.close()
    return p


def outline(g):
    acc = pathops.Path()
    for it in g.items:
        p = to_skia(it[1])
        if it[0] == "S":
            p.stroke(it[2], CAPS[it[3]], pathops.LineJoin.ROUND_JOIN, 4)
            p.convertConicsToQuads(0.1)
        p.simplify()
        op = pathops.PathOp.DIFFERENCE if it[0] == "X" else pathops.PathOp.UNION
        acc = pathops.op(acc, p, op)
    acc.simplify(clockwise=True)
    return acc


def tt_glyph(path):
    pen = TTGlyphPen(None)
    path.draw(Cu2QuPen(pen, max_err=0.6, reverse_direction=False))
    return pen.glyph()


# ------------------------------------------------------------- registry ----
REG, ORDER = {}, []


def glyph(name, *uni):
    def deco(fn):
        REG[name] = fn
        ORDER.append((name, list(uni)))
        return fn
    return deco


def uname(u):
    return UV2AGL.get(u, "uni%04X" % u)


def mirrored(fn):
    def m(g, d):
        st = len(g.items); fn(g, d)
        g.xform(lambda x, y: (ADV - x, y), st)
    return m


def register(name, uni, fn):
    REG[name] = fn
    ORDER.append((name, [uni] if isinstance(uni, int) else list(uni)))


# ============================================================== GLYPHS =====
@glyph(".notdef")
def notdef(g, d):
    g.rect(70, 0, 530, CAP)
    t = max(40, d.sw * 0.6)
    g.rect(70 + t, t, 530 - t, CAP - t, cut=True)


@glyph("space", 0x20, 0xA0)
def space(g, d):
    pass


# ------------------------------------------------------------ helpers ------
def bowl_o(g, d, x0=None, x1=None, w=None):
    x0 = d.rl if x0 is None else x0
    x1 = d.rr if x1 is None else x1
    g.ell((x0 + x1) / 2, d.cy, (x1 - x0) / 2, d.ry, w=w)


def arch(g, d, x0, x1, w=None, bot=None, top=None, rfac=0.56):
    """n-shoulder from a stem at x0 to a right stem at x1 ending on baseline."""
    top = d.X + d.o if top is None else top
    bot = d.B if bot is None else bot
    rx = (x1 - x0) / 2
    ry = (top - bot) * rfac
    cy = top - ry
    g.pen(w).arc(x0 + rx, cy, rx, ry, 2, 0).L(x1, bot)


def cup(g, d, x0, x1, w=None, rfac=0.56):
    bot = d.B - d.o
    rx = (x1 - x0) / 2
    ry = (d.X - bot) * rfac
    cy = bot + ry
    g.pen(w).M(x0, d.X).L(x0, cy).arc(x0 + rx, cy, rx, ry, 2, 4)


def s_shape(g, d, x0, x1, bot, top, w=None):
    H = top - bot
    ryu = H * 0.235
    ryl = H / 2 - ryu
    rx = (x1 - x0) / 2
    cx = (x0 + x1) / 2
    g.pen(w).arc(cx, top - ryu, rx - 16, ryu, 0.36, 3).arc(cx, bot + ryl, rx, ryl, 1, -1.64)


def digit_rx(d):
    return (d.dr - d.dl) / 2


# ----------------------------------------------------------- lowercase -----
@glyph("a", 0x61)
def a(g, d):
    rxs = (d.r - d.rl - 14) / 2
    cxs = d.r - rxs
    rys = (d.X + d.o - d.B) * 0.30
    g.pen().arc(cxs, d.X + d.o - rys, rxs, rys, 1.62, 0).L(d.r, d.B)
    yb = d.B + (d.X - d.B) * 0.56
    rxb = (d.r - d.rl) / 2
    cxb = d.rl + rxb
    ryb = (yb - (d.B - d.o)) / 2
    g.pen().M(d.r, yb).L(cxb, yb).arc(cxb, d.B - d.o + ryb, rxb, ryb, 1, 4)


@glyph("b", 0x62)
def b(g, d):
    g.line((d.l, d.A), (d.l, d.B)); bowl_o(g, d, d.l, d.rr)


@glyph("c", 0x63)
def c(g, d):
    g.pen().arc(300, d.cy, (d.rr - d.rl) / 2, d.ry, 0.40, 3.60)


@glyph("d", 0x64)
def d_(g, d):
    g.line((d.r, d.A), (d.r, d.B)); bowl_o(g, d, d.rl, d.r)


@glyph("e", 0x65)
def e(g, d):
    g.pen().M(d.rl, d.cy).L(d.rr, d.cy).arc(300, d.cy, (d.rr - d.rl) / 2, d.ry, 0, 3.62)


@glyph("f", 0x66)
def f(g, d):
    fs, rf = 250, 125
    g.pen().M(fs, d.B).L(fs, d.A - rf).arc(fs + rf, d.A - rf, rf, rf, 2, 1).L(d.r + 20, d.A)
    g.line((d.l - 30, d.X), (d.r, d.X))


@glyph("g", 0x67)
def g_(g, d):
    bowl_o(g, d, d.rl, d.r)
    rxg = (d.r - d.rl) / 2
    ryg = 135
    cyg = d.Dn - d.o + ryg
    g.pen().M(d.r, d.X).L(d.r, cyg).arc(d.rl + rxg, cyg, rxg, ryg, 0, -1.75)


@glyph("h", 0x68)
def h(g, d):
    g.line((d.l, d.A), (d.l, d.B)); arch(g, d, d.l, d.r)


@glyph("dotlessi", 0x131)
def dotlessi(g, d):
    g.line((d.l + 10, d.X), (300, d.X), (300, d.B))
    g.line((d.l - 10, d.B), (d.r + 10, d.B))


@glyph("i", 0x69)
def i(g, d):
    dotlessi(g, d); g.dot(300, d.idot, d.rd)


@glyph("uni0237", 0x237)
def dotlessj(g, d):
    jx, rjx, rj = 350, 135, 125
    (g.pen().M(d.l + 20, d.X).L(jx, d.X).L(jx, d.Dn + rj)
     .arc(jx - rjx, d.Dn + rj, rjx, rj, 0, -1).L(d.l - 20, d.Dn))


@glyph("j", 0x6A)
def j(g, d):
    dotlessj(g, d); g.dot(350, d.idot, d.rd)


@glyph("k", 0x6B)
def k(g, d):
    g.line((d.l, d.A), (d.l, d.B))
    yk = d.B + (d.X - d.B) * 0.36
    g.line((d.r, d.X), (d.l, yk))
    f = 0.42
    g.line((d.l + f * (d.r - d.l), yk + f * (d.X - yk)), (d.r + 8, d.B))


@glyph("l", 0x6C)
def l(g, d):
    sx, rl = 280, 120
    (g.pen().M(d.l - 10, d.A).L(sx, d.A).L(sx, d.B + rl)
     .arc(sx + rl, d.B + rl, rl, rl, 2, 3).L(d.r + 20, d.B))


@glyph("m", 0x6D)
def m(g, d):
    w = d.wm
    hb = w / 2
    X = XH - hb
    m1, m3 = 62 + hb, 538 - hb
    g.line((m1, X), (m1, hb), w=w)
    arch(g, d, m1, 300, w=w, bot=hb, top=X + d.o)
    arch(g, d, 300, m3, w=w, bot=hb, top=X + d.o)


@glyph("n", 0x6E)
def n(g, d):
    g.line((d.l, d.X), (d.l, d.B)); arch(g, d, d.l, d.r)


@glyph("o", 0x6F)
def o(g, d):
    bowl_o(g, d)


@glyph("p", 0x70)
def p(g, d):
    g.line((d.l, d.X), (d.l, d.Dn)); bowl_o(g, d, d.l, d.rr)


@glyph("q", 0x71)
def q(g, d):
    g.line((d.r, d.X), (d.r, d.Dn)); bowl_o(g, d, d.rl, d.r)


@glyph("r", 0x72)
def r(g, d):
    rs = 220
    g.line((d.l - 10, d.X), (rs, d.X), (rs, d.B))
    rx = (d.r + 30 - rs) / 2
    ry = (d.X + d.o - d.B) * 0.56
    g.pen().arc(rs + rx, d.X + d.o - ry, rx, ry, 2, 0.55)
    g.line((d.l - 10, d.B), (d.r - 20, d.B))


@glyph("s", 0x73)
def s(g, d):
    s_shape(g, d, d.rl + 6, d.rr - 6, d.B - d.o, d.X + d.o)


@glyph("t", 0x74)
def t(g, d):
    ts, rt = 250, 120
    g.pen().M(ts, d.X + 165).L(ts, d.B + rt).arc(ts + rt, d.B + rt, rt, rt, 2, 3).L(d.r + 20, d.B)
    g.line((d.l - 30, d.X), (d.r, d.X))


@glyph("u", 0x75)
def u(g, d):
    cup(g, d, d.l, d.r); g.line((d.r, d.X), (d.r, d.B))


@glyph("v", 0x76)
def v(g, d):
    g.line((d.rl - 6, d.X), (300, d.B), (d.rr + 6, d.X))


@glyph("w", 0x77)
def w(g, d):
    ww = d.wm
    hb = ww / 2
    X = XH - hb
    g.line((50 + hb, X), (170, hb), (300, X - (X - hb) * 0.3), (430, hb), (550 - hb, X), w=ww)


@glyph("x", 0x78)
def x(g, d):
    g.line((d.l, d.X), (d.r, d.B)); g.line((d.r, d.X), (d.l, d.B))


@glyph("y", 0x79)
def y(g, d):
    x0, x1 = d.rl - 6, d.rr + 6
    sl = (d.X - d.B) / (x1 - 300)
    g.line((x0, d.X), (300, d.B))
    g.line((x1, d.X), (300 - (d.B - d.Dn) / sl, d.Dn))


@glyph("z", 0x7A)
def z(g, d):
    g.line((d.l, d.X), (d.r, d.X), (d.l, d.B), (d.r, d.B))


# ------------------------------------------------------------ uppercase ----
@glyph("A", 0x41)
def A(g, d):
    x0, x1 = d.Cl - 12, d.Cr + 12
    g.line((x0, d.B), (300, d.C), (x1, d.B))
    yb = d.B + (d.C - d.B) * 0.30
    t = (yb - d.B) / (d.C - d.B)
    g.line((x0 + (300 - x0) * t, yb), (x1 - (x1 - 300) * t, yb))


def b_bowls(g, d, ym, x_top, x_bot):
    ry1 = (d.C - ym) / 2
    rx1 = min(ry1 * 1.08, x_top - d.Cl - 40)
    g.pen().M(d.Cl, d.C).L(x_top - rx1, d.C).arc(x_top - rx1, (d.C + ym) / 2, rx1, ry1, 1, -1).L(d.Cl, ym)
    ry2 = (ym - d.B) / 2
    rx2 = min(ry2 * 1.08, x_bot - d.Cl - 40)
    g.pen().M(d.Cl, ym).L(x_bot - rx2, ym).arc(x_bot - rx2, (ym + d.B) / 2, rx2, ry2, 1, -1).L(d.Cl, d.B)


@glyph("B", 0x42)
def B(g, d):
    g.line((d.Cl, d.C), (d.Cl, d.B))
    b_bowls(g, d, d.B + (d.C - d.B) * 0.53, d.Cr - 25, d.Cr + 5)


@glyph("C", 0x43)
def C(g, d):
    g.pen().arc(300, d.ccy, (d.Or - d.Ol) / 2, d.cry, 0.40, 3.60)


def d_shape(g, d, x0):
    rx = (d.Or - x0) * 0.6
    xd = d.Or - rx
    g.pen().M(x0, d.C).L(xd, d.C).arc(xd, d.ccy, rx, (d.C - d.B) / 2, 1, -1).L(x0, d.B).Z()


@glyph("D", 0x44)
def D_(g, d):
    d_shape(g, d, d.Cl)


@glyph("E", 0x45)
def E(g, d):
    g.line((d.Cr, d.C), (d.Cl, d.C), (d.Cl, d.B), (d.Cr, d.B))
    ym = d.B + (d.C - d.B) * 0.52
    g.line((d.Cl, ym), (d.Cr - 30, ym))


@glyph("F", 0x46)
def F(g, d):
    g.line((d.Cr, d.C), (d.Cl, d.C), (d.Cl, d.B))
    ym = d.B + (d.C - d.B) * 0.50
    g.line((d.Cl, ym), (d.Cr - 40, ym))


@glyph("G", 0x47)
def G_(g, d):
    g.pen().arc(300, d.ccy, (d.Or - d.Ol) / 2, d.cry, 0.40, 4.0).L(315, d.ccy)


@glyph("H", 0x48)
def H(g, d):
    g.line((d.Cl, d.C), (d.Cl, d.B)); g.line((d.Cr, d.C), (d.Cr, d.B))
    ym = d.B + (d.C - d.B) * 0.52
    g.line((d.Cl, ym), (d.Cr, ym))


@glyph("I", 0x49)
def I(g, d):
    g.line((d.Cl + 45, d.C), (d.Cr - 45, d.C))
    g.line((300, d.C), (300, d.B))
    g.line((d.Cl + 45, d.B), (d.Cr - 45, d.B))


@glyph("J", 0x4A)
def J(g, d):
    rx = (d.Cr - d.Cl) / 2
    ry = (d.C - d.B) * 0.32
    cy = d.B - d.o + ry
    g.pen().M(d.Cl + 60, d.C).L(d.Cr, d.C).L(d.Cr, cy).arc(d.Cl + rx, cy, rx, ry, 0, -2)


@glyph("K", 0x4B)
def K_(g, d):
    g.line((d.Cl, d.C), (d.Cl, d.B))
    yk = d.B + (d.C - d.B) * 0.33
    g.line((d.Cr, d.C), (d.Cl, yk))
    f = 0.40
    g.line((d.Cl + f * (d.Cr - d.Cl), yk + f * (d.C - yk)), (d.Cr + 8, d.B))


@glyph("L", 0x4C)
def L_(g, d):
    g.line((d.Cl + 10, d.C), (d.Cl + 10, d.B), (d.Cr, d.B))


@glyph("M", 0x4D)
def M_(g, d):
    x0, x1 = d.Ol + 4, d.Or - 4
    g.line((x0, d.B), (x0, d.C), (300, d.B + (d.C - d.B) * 0.36), (x1, d.C), (x1, d.B))


@glyph("N", 0x4E)
def N(g, d):
    g.line((d.Cl, d.B), (d.Cl, d.C), (d.Cr, d.B), (d.Cr, d.C))


@glyph("O", 0x4F)
def O(g, d):
    g.ell(300, d.ccy, (d.Or - d.Ol) / 2, d.cry)


def p_bowl(g, d, ym):
    ry = (d.C - ym) / 2
    rx = min(ry * 1.1, d.Cr - d.Cl - 60)
    xp = d.Cr - rx
    g.pen().M(d.Cl, d.B).L(d.Cl, d.C).L(xp, d.C).arc(xp, (d.C + ym) / 2, rx, ry, 1, -1).L(d.Cl, ym)
    return xp


@glyph("P", 0x50)
def P(g, d):
    p_bowl(g, d, d.B + (d.C - d.B) * 0.45)


@glyph("Q", 0x51)
def Q(g, d):
    O(g, d); g.line((335, d.B + 150), (d.Or + 12, d.Dn + 60))


@glyph("R", 0x52)
def R(g, d):
    ym = d.B + (d.C - d.B) * 0.45
    xp = p_bowl(g, d, ym)
    g.line((xp - 20, ym), (d.Cr + 8, d.B))


@glyph("S", 0x53)
def S(g, d):
    s_shape(g, d, d.Ol + 4, d.Or - 4, d.B - d.o, d.C + d.o)


@glyph("T", 0x54)
def T(g, d):
    g.line((d.Cl - 15, d.C), (d.Cr + 15, d.C)); g.line((300, d.C), (300, d.B))


@glyph("U", 0x55)
def U(g, d):
    rx = (d.Cr - d.Cl) / 2
    ry = (d.C - d.B) * 0.42
    cy = d.B - d.o + ry
    g.pen().M(d.Cl, d.C).L(d.Cl, cy).arc(300, cy, rx, ry, 2, 4).L(d.Cr, d.C)


@glyph("V", 0x56)
def V(g, d):
    g.line((d.Ol - 4, d.C), (300, d.B), (d.Or + 4, d.C))


@glyph("W", 0x57)
def W(g, d):
    ww = d.wm
    hb = ww / 2
    Cc = CAP - hb
    g.line((42 + hb, Cc), (165, hb), (300, hb + (Cc - hb) * 0.66), (435, hb), (558 - hb, Cc), w=ww)


@glyph("X", 0x58)
def X(g, d):
    g.line((d.Cl, d.C), (d.Cr, d.B)); g.line((d.Cr, d.C), (d.Cl, d.B))


@glyph("Y", 0x59)
def Y(g, d):
    ym = d.B + (d.C - d.B) * 0.44
    g.line((d.Ol - 4, d.C), (300, ym), (d.Or + 4, d.C)); g.line((300, ym), (300, d.B))


@glyph("Z", 0x5A)
def Z(g, d):
    g.line((d.Cl + 5, d.C), (d.Cr, d.C), (d.Cl, d.B), (d.Cr + 5, d.B))


# --------------------------------------------------------------- figures ---
def zero_ring(g, d):
    g.ell(300, d.ccy, digit_rx(d) + 8, d.cry)


@glyph("zero", 0x30)
def zero(g, d):
    """Signature zero: a play-button counter. Reads as a dotted zero when small."""
    zero_ring(g, d)
    irx = digit_rx(d) + 8 - d.h
    tw = min(1.5 * d.sw + 60, irx * 2 * 0.62)
    th = tw * 1.15
    x0 = 300 - tw * 0.36
    g.rpoly([(x0, d.ccy + th / 2), (x0, d.ccy - th / 2), (x0 + tw, d.ccy)], tw * 0.13)


@glyph("zero.slash")
def zero_slash(g, d):
    zero_ring(g, d)
    ix = (digit_rx(d) + 8 - d.h) * 0.55
    iy = (d.cry - d.h) * 0.55
    g.line((300 + ix, d.ccy + iy), (300 - ix, d.ccy - iy), w=d.sw * 0.92)


@glyph("zero.dot")
def zero_dot(g, d):
    zero_ring(g, d); g.dot(300, d.ccy, d.rd * 1.05)


@glyph("one", 0x31)
def one(g, d):
    x1 = 320
    g.line((x1 - 165, d.C - 140), (x1, d.C), (x1, d.B))
    g.line((d.dl + 5, d.B), (d.dr + 10, d.B))


@glyph("two", 0x32)
def two(g, d):
    rx = digit_rx(d)
    ry = (d.C - d.B) * 0.29
    g.pen().arc(300, d.C + d.o - ry, rx, ry, 1.74, -0.45).L(d.dl, d.B).L(d.dr + 8, d.B)


@glyph("three", 0x33)
def three(g, d):
    ym = d.B + (d.C - d.B) * 0.60       # shallow top bowl
    rxu = digit_rx(d) - 16
    ryu = (d.C + d.o - ym) / 2
    cxu = 294
    g.pen().arc(cxu, ym + ryu, rxu, ryu, 1.74, -1).L(cxu - 55, ym)
    rxl = digit_rx(d) + 4
    ryl = (ym - (d.B - d.o)) / 2
    g.pen().M(cxu - 55, ym).L(304, ym).arc(304, ym - ryl, rxl, ryl, 1, -1.45)


@glyph("four", 0x34)
def four(g, d):
    xs = d.dr - 55
    yb = d.B + (d.C - d.B) * 0.30
    g.line((d.dr + 12, yb), (d.dl - 6, yb), (xs, d.C), (xs, d.B))


@glyph("five", 0x35)
def five(g, d):
    rx = digit_rx(d) + 4
    cx = 306
    ry = (d.C - d.B) * 0.32
    cy = d.B - d.o + ry
    top = cy + ry
    g.pen().M(d.dr, d.C).L(d.dl + 14, d.C).L(d.dl + 6, top).L(cx, top).arc(cx, cy, rx, ry, 1, -1.45)


def six_sk(g, d):
    rx = digit_rx(d) + 4
    ryb = (d.C - d.B) * 0.31
    cyb = d.B - d.o + ryb
    g.ell(300, cyb, rx, ryb)
    # hook arc centred at mid-figure so its tail can run well down the right
    # side without closing onto the bowl; a straight left side joins the two
    yc = d.ccy
    g.pen().arc(300, yc, rx, d.C + d.o - yc, 0.38, 2).L(300 - rx, cyb)


@glyph("six", 0x36)
def six(g, d):
    six_sk(g, d)


@glyph("seven", 0x37)
def seven(g, d):
    g.line((d.dl, d.C), (d.dr + 6, d.C), (255, d.B))


@glyph("eight", 0x38)
def eight(g, d):
    H = d.C - d.B + 2 * d.o
    ryu = H * 0.235
    ryl = H / 2 - ryu
    rx = digit_rx(d) + 6
    g.ell(300, d.C + d.o - ryu, rx - 22, ryu)
    g.ell(300, d.B - d.o + ryl, rx, ryl)


@glyph("nine", 0x39)
def nine(g, d):
    st = len(g.items); six_sk(g, d)
    g.xform(lambda x, y: (600 - x, 2 * d.ccy - y), st)


# ----------------------------------------------------------- punctuation ---
def comma_sk(g, d, x, y, rc=None):
    rc = d.rd * 1.05 if rc is None else rc
    g.dot(x, y + rc, rc)
    g.line((x + rc * 0.4, y + rc), (x - 50, y - 150), w=rc * 1.25)


@glyph("exclam", 0x21)
def exclam(g, d):
    g.line((300, d.C), (300, 2 * d.pr + d.h + 66)); g.dot(300, d.pr, d.pr)


@glyph("quotedbl", 0x22)
def quotedbl(g, d):
    g.line((205, d.C), (205, d.C - 210)); g.line((395, d.C), (395, d.C - 210))


@glyph("numbersign", 0x23)
def numbersign(g, d):
    for xx in (205, 395):
        g.line((xx - 14, d.B + 20), (xx + 14, d.C - 20))
    for yy in (0.34, 0.66):
        g.line((88, CAP * yy), (512, CAP * yy))


@glyph("dollar", 0x24)
def dollar(g, d):
    s_shape(g, d, d.dl - 6, d.dr + 6, d.B + 40 - d.o, d.C - 40 + d.o)
    g.line((300, d.C + 60), (300, d.B - 60))


@glyph("percent", 0x25)
def percent(g, d):
    w = d.sw * 0.85
    g.ell(175, d.C - 125, 82, 125, w=w); g.ell(425, d.B + 125, 82, 125, w=w)
    g.line((d.dr + 10, d.C), (d.dl - 10, d.B))


@glyph("ampersand", 0x26)
def ampersand(g, d):
    rxu, ryu = 100, 128
    cxu, cyu = 255, d.C + d.o - ryu
    rxl, ryl = 160, 200
    cxl, cyl = 262, d.B - d.o + ryl
    p0 = pt(cxu, cyu, rxu, ryu, 2.62)
    g.pen().M(d.dr + 20, d.B).L(*p0).arc(cxu, cyu, rxu, ryu, 2.62, -0.42)
    p1 = pt(cxl, cyl, rxl, ryl, 1.72)
    g.items[-1][1].L(*p1).arc(cxl, cyl, rxl, ryl, 1.72, 3.55).L(d.dr + 15, d.B + (d.C - d.B) * 0.40)


@glyph("quotesingle", 0x27)
def quotesingle(g, d):
    g.line((300, d.C), (300, d.C - 210))


@glyph("parenleft", 0x28)
def parenleft(g, d):
    t, b = d.A + 30, d.Dn - 10
    H = t - b
    g.pen().M(395, t).C(215, t - H * 0.28, 215, b + H * 0.28, 395, b)


register("parenright", 0x29, mirrored(parenleft))


@glyph("asterisk", 0x2A)
def asterisk(g, d):
    cy, L = CAP * 0.62, 150
    for ang in (90, 30, 150):
        aa = math.radians(ang)
        dx, dy = L * math.cos(aa), L * math.sin(aa)
        g.line((300 - dx, cy - dy), (300 + dx, cy + dy), w=d.sw * 0.95)


@glyph("plus", 0x2B)
def plus(g, d):
    g.line((125, d.MA), (475, d.MA)); g.line((300, d.MA - 175), (300, d.MA + 175))


@glyph("comma", 0x2C)
def comma(g, d):
    comma_sk(g, d, 300, 0, d.pr)


@glyph("hyphen", 0x2D, 0xAD)
def hyphen(g, d):
    g.line((160, d.MA), (440, d.MA))


@glyph("period", 0x2E)
def period(g, d):
    g.dot(300, d.pr, d.pr)


@glyph("slash", 0x2F)
def slash(g, d):
    g.line((130, d.Dn + 30), (470, d.A + 10))


@glyph("colon", 0x3A)
def colon(g, d):
    g.dot(300, d.pr, d.pr); g.dot(300, XH - d.pr, d.pr)


@glyph("colon.tc")
def colon_tc(g, d):
    """Timecode colon: centred on figure height (calt between digits)."""
    g.dot(300, CAP / 2 - 165, d.pr); g.dot(300, CAP / 2 + 165, d.pr)


@glyph("semicolon", 0x3B)
def semicolon(g, d):
    g.dot(300, XH - d.pr, d.pr); comma_sk(g, d, 300, 0, d.pr)


@glyph("less", 0x3C)
def less(g, d):
    g.line((465, d.MA + 195), (135, d.MA), (465, d.MA - 195))


register("greater", 0x3E, mirrored(less))


@glyph("equal", 0x3D)
def equal(g, d):
    g.line((130, d.MA + 100), (470, d.MA + 100)); g.line((130, d.MA - 100), (470, d.MA - 100))


@glyph("question", 0x3F)
def question(g, d):
    rx = digit_rx(d) - 5
    yst = 2 * d.pr + d.h + 66          # stem foot: same gap above the dot as !
    ylow = yst + 52                    # stem top, just under the hook
    ym = ylow + 10
    ry = (d.C + d.o - ym) / 2
    g.pen().arc(300, ym + ry, rx, ry, 2.3, -0.6).L(300, ylow).L(300, yst)
    g.dot(300, d.pr, d.pr)


@glyph("at", 0x40)
def at(g, d):
    w = min(d.sw * 0.85, 70)
    cy = 300
    rxo = 258 - w / 2
    ryo = 365
    rxi, ryi = 95, 135
    xs = 285 + rxi
    g.ell(285, cy, rxi, ryi, w=w)
    xR = 300 + rxo
    (g.pen(w).M(xs, cy + ryi).L(xs, cy - ryi + 40)
     .C(xs, cy - ryi - 40, xR, cy - ryi - 40, xR, cy).arc(300, cy, rxo, ryo, 0, 3.45))


@glyph("bracketleft", 0x5B)
def bracketleft(g, d):
    g.line((395, d.A + 30), (235, d.A + 30), (235, d.Dn - 10), (395, d.Dn - 10))


register("bracketright", 0x5D, mirrored(bracketleft))


@glyph("backslash", 0x5C)
def backslash(g, d):
    g.line((130, d.A + 10), (470, d.Dn + 30))


@glyph("asciicircum", 0x5E)
def asciicircum(g, d):
    g.line((150, d.C - 230), (300, d.C), (450, d.C - 230))


@glyph("underscore", 0x5F)
def underscore(g, d):
    g.line((40 + d.h, -110), (560 - d.h, -110))


@glyph("grave", 0x60)
def grave(g, d):
    g.line((245, d.C + 10), (350, d.C - 140))


@glyph("braceleft", 0x7B)
def braceleft(g, d):
    top, bot = d.A + 30, d.Dn - 10
    mid = (top + bot) / 2
    xs, rr = 300, 80
    xl = xs - rr - 50
    (g.pen().M(410, top).L(xs + rr, top).arc(xs + rr, top - rr, rr, rr, 1, 2)
     .L(xs, mid + rr).arc(xs - rr, mid + rr, rr, rr, 0, -1).L(xl, mid))
    (g.pen().M(xl, mid).L(xs - rr, mid).arc(xs - rr, mid - rr, rr, rr, 1, 0)
     .L(xs, bot + rr).arc(xs + rr, bot + rr, rr, rr, 2, 3).L(410, bot))


register("braceright", 0x7D, mirrored(braceleft))


@glyph("bar", 0x7C)
def bar(g, d):
    g.line((300, d.A + 40), (300, d.Dn - 20))


@glyph("asciitilde", 0x7E)
def asciitilde(g, d):
    yy, aa = d.MA, 55
    (g.pen().M(120, yy - aa * 0.6).C(170, yy + aa * 1.4, 250, yy + aa * 1.4, 300, yy)
     .C(350, yy - aa * 1.4, 430, yy - aa * 1.4, 480, yy + aa * 0.6))


# ------------------------------------------------------- accents & Latin-1 --
def accent(g, d, kind, cx=300, cap=False):
    s = 0.62 if cap else 1.0
    y0 = (CAP + 56 if cap else XH + 62) + d.h
    if kind == "acute":
        g.line((cx - 55, y0), (cx + 60, y0 + 150 * s))
    elif kind == "grave":
        g.line((cx + 55, y0), (cx - 60, y0 + 150 * s))
    elif kind == "circumflex":
        g.line((cx - 118, y0), (cx, y0 + 140 * s), (cx + 118, y0))
    elif kind == "caron":
        g.line((cx - 118, y0 + 140 * s), (cx, y0), (cx + 118, y0 + 140 * s))
    elif kind == "dieresis":
        rr = d.rd
        g.dot(cx - 110, y0 - d.h + rr, rr); g.dot(cx + 110, y0 - d.h + rr, rr)
    elif kind == "ring":
        w = min(d.sw * 0.75, 66)
        rx = 64 if cap else 74
        ry = rx * (0.8 if cap else 1)
        g.ell(cx, y0 - d.h + w / 2 + ry, rx, ry, w=w)
    elif kind == "tilde":
        (g.pen().M(cx - 125, y0 + 20 * s).C(cx - 80, y0 + 120 * s, cx - 40, y0 + 120 * s, cx, y0 + 70 * s)
         .C(cx + 40, y0 + 20 * s, cx + 80, y0 + 20 * s, cx + 125, y0 + 120 * s))
    elif kind == "macron":
        g.line((cx - 120, y0 + 60 * s), (cx + 120, y0 + 60 * s))
    elif kind == "cedilla":
        g.line((cx, d.B), (cx, -60))
        g.pen().arc(cx - 8, -125, 85, 65, 1, -1.7)


def composite(base, kind, cap):
    def fn(g, d):
        REG[base](g, d); accent(g, d, kind, cap=cap)
    return fn


ACC = {"grave": "grave", "acute": "acute", "circumflex": "circumflex", "tilde": "tilde",
       "dieresis": "dieresis", "ring": "ring", "cedilla": "cedilla", "caron": "caron"}

_LAT1 = [
    # base, list of (accent, codepoint)
    ("A", [("grave", 0xC0), ("acute", 0xC1), ("circumflex", 0xC2), ("tilde", 0xC3), ("dieresis", 0xC4), ("ring", 0xC5)]),
    ("C", [("cedilla", 0xC7)]),
    ("E", [("grave", 0xC8), ("acute", 0xC9), ("circumflex", 0xCA), ("dieresis", 0xCB)]),
    ("I", [("grave", 0xCC), ("acute", 0xCD), ("circumflex", 0xCE), ("dieresis", 0xCF)]),
    ("N", [("tilde", 0xD1)]),
    ("O", [("grave", 0xD2), ("acute", 0xD3), ("circumflex", 0xD4), ("tilde", 0xD5), ("dieresis", 0xD6)]),
    ("U", [("grave", 0xD9), ("acute", 0xDA), ("circumflex", 0xDB), ("dieresis", 0xDC)]),
    ("Y", [("acute", 0xDD), ("dieresis", 0x178)]),
    ("S", [("caron", 0x160)]),
    ("Z", [("caron", 0x17D)]),
    ("a", [("grave", 0xE0), ("acute", 0xE1), ("circumflex", 0xE2), ("tilde", 0xE3), ("dieresis", 0xE4), ("ring", 0xE5)]),
    ("c", [("cedilla", 0xE7)]),
    ("e", [("grave", 0xE8), ("acute", 0xE9), ("circumflex", 0xEA), ("dieresis", 0xEB)]),
    ("dotlessi", [("grave", 0xEC), ("acute", 0xED), ("circumflex", 0xEE), ("dieresis", 0xEF)]),
    ("n", [("tilde", 0xF1)]),
    ("o", [("grave", 0xF2), ("acute", 0xF3), ("circumflex", 0xF4), ("tilde", 0xF5), ("dieresis", 0xF6)]),
    ("u", [("grave", 0xF9), ("acute", 0xFA), ("circumflex", 0xFB), ("dieresis", 0xFC)]),
    ("y", [("acute", 0xFD), ("dieresis", 0xFF)]),
    ("s", [("caron", 0x161)]),
    ("z", [("caron", 0x17E)]),
]
for _base, _accs in _LAT1:
    for _kind, _u in _accs:
        register(uname(_u), _u, composite(_base, _kind, _base[0].isupper()))


@glyph("AE", 0xC6)
def AE(g, d):
    x0 = d.Cl - 12
    g.line((x0, d.B), (300, d.C), (d.Cr, d.C))
    g.line((300, d.C), (300, d.B), (d.Cr, d.B))
    ym = d.B + (d.C - d.B) * 0.52
    g.line((300, ym), (d.Cr - 30, ym))
    yb = d.B + (d.C - d.B) * 0.30
    g.line((x0 + (300 - x0) * (yb - d.B) / (d.C - d.B), yb), (300, yb))


@glyph("ae", 0xE6)
def ae(g, d):
    w = d.wm
    hb = w / 2
    X, B = XH - hb, hb
    rl, rr, xs = 70 + hb, 530 - hb, 300
    rxs = (xs - rl - 6) / 2
    rys = (X + d.o - B) * 0.30
    g.pen(w).arc(xs - rxs, X + d.o - rys, rxs, rys, 1.62, 0).L(xs, B + 40)
    yb = B + (X - B) * 0.56
    rxb = (xs - rl) / 2
    ryb = (yb - (B - d.o)) / 2
    g.pen(w).M(xs, yb).L(rl + rxb, yb).arc(rl + rxb, B - d.o + ryb, rxb, ryb, 1, 4)
    cy = (X + B) / 2
    ry = (X - B) / 2 + d.o
    rxe = (rr - xs) / 2
    g.pen(w).M(xs, cy).L(rr, cy).arc(xs + rxe, cy, rxe, ry, 0, 3.62)


@glyph("OE", 0x152)
def OE(g, d):
    g.pen().M(d.Cr, d.C).L(300, d.C).arc(300, d.ccy, 300 - d.Ol, (d.C - d.B) / 2, 1, 3).L(d.Cr, d.B)
    g.line((300, d.C), (300, d.B))
    ym = d.B + (d.C - d.B) * 0.52
    g.line((300, ym), (d.Cr - 30, ym))


@glyph("oe", 0x153)
def oe(g, d):
    w = d.wm
    hb = w / 2
    X, B = XH - hb, hb
    rl, rr = 66 + hb, 534 - hb
    cy = (X + B) / 2
    ry = (X - B) / 2 + d.o
    g.ell((rl + 315) / 2, cy, (315 - rl) / 2, ry, w=w)
    rxe = (rr - 290) / 2
    g.pen(w).M(290, cy).L(rr, cy).arc(290 + rxe, cy, rxe, ry, 0, 3.62)


@glyph("Oslash", 0xD8)
def Oslash(g, d):
    O(g, d); g.line((d.Ol + 8, d.B - 30), (d.Or - 8, d.C + 30))


@glyph("oslash", 0xF8)
def oslash(g, d):
    bowl_o(g, d); g.line((d.rl + 10, d.B - 40), (d.rr - 10, d.X + 40))


@glyph("germandbls", 0xDF)
def germandbls(g, d):
    ym = d.B + (d.A - d.B) * 0.52
    ryt = (d.A - ym) / 2
    rxt = (d.r - 30 - d.l) / 2
    g.pen().M(d.l, d.B).L(d.l, ym + ryt).arc(d.l + rxt, ym + ryt, rxt, ryt, 2, -1).L(d.l + rxt - 50, ym)
    ryl = (ym - d.B) / 2
    rxl = min(ryl * 1.15, (d.rr - d.l - 50))
    xl = d.rr - rxl
    g.pen().M(d.l + rxt - 50, ym).L(xl, ym).arc(xl, ym - ryl, rxl, ryl, 1, -1).L(d.l + 70, d.B)


@glyph("Eth", 0xD0)
def Eth(g, d):
    d_shape(g, d, d.Cl + 10); g.line((d.Cl - 50, d.ccy), (d.Cl + 140, d.ccy))


@glyph("eth", 0xF0)
def eth(g, d):
    cy, ry = d.cy - 12, d.ry - 12
    g.ell(300, cy, (d.rr - d.rl) / 2, ry)
    g.pen().M(d.rr, cy).C(d.rr, cy + 240, 410, d.A - 30, 225, d.A)
    g.line((270, d.A - 215), (425, d.A - 115))


@glyph("Thorn", 0xDE)
def Thorn(g, d):
    g.line((d.Cl, d.C), (d.Cl, d.B))
    yt, yb = d.B + (d.C - d.B) * 0.80, d.B + (d.C - d.B) * 0.20
    ry = (yt - yb) / 2
    rx = min(ry * 1.1, d.Cr - d.Cl - 60)
    xp = d.Cr - rx
    g.pen().M(d.Cl, yt).L(xp, yt).arc(xp, (yt + yb) / 2, rx, ry, 1, -1).L(d.Cl, yb)


@glyph("thorn", 0xFE)
def thorn(g, d):
    g.line((d.l, d.A), (d.l, d.Dn)); bowl_o(g, d, d.l, d.rr)


@glyph("mu", 0xB5)
def mu(g, d):
    g.line((d.l, d.X), (d.l, d.Dn)); cup(g, d, d.l, d.r); g.line((d.r, d.X), (d.r, d.B))


# ------------------------------------------------- extra punctuation etc ---
def build_into(g, d, name, f=None, w=None):
    st = len(g.items); REG[name](g, d)
    if f:
        g.xform(f, st, w)


@glyph("exclamdown", 0xA1)
def exclamdown(g, d):
    build_into(g, d, "exclam", lambda x, y: (600 - x, CAP - y - (CAP - XH)))


@glyph("questiondown", 0xBF)
def questiondown(g, d):
    build_into(g, d, "question", lambda x, y: (600 - x, CAP - y - (CAP - XH)))


@glyph("cent", 0xA2)
def cent(g, d):
    c(g, d); g.line((300, d.X + 80), (300, d.B - 90))


@glyph("sterling", 0xA3)
def sterling(g, d):
    xs, rr = d.dl + 95, 120
    g.pen().M(xs, d.B).L(xs, d.C - rr).arc(xs + rr, d.C - rr, rr * 1.15, rr, 2, 0.45)
    g.line((d.dl - 5, d.B), (d.dr + 10, d.B))
    ym = d.B + (d.C - d.B) * 0.46
    g.line((d.dl - 5, ym), (d.dr - 70, ym))


@glyph("currency", 0xA4)
def currency(g, d):
    w = d.sw * 0.85
    r0 = 125
    g.ell(300, d.MA, r0, r0, w=w, k=KC)
    for ang in (45, 135, 225, 315):
        aa = math.radians(ang)
        g.line((300 + (r0 + 10) * math.cos(aa), d.MA + (r0 + 10) * math.sin(aa)),
               (300 + (r0 + 75) * math.cos(aa), d.MA + (r0 + 75) * math.sin(aa)), w=w)


@glyph("yen", 0xA5)
def yen(g, d):
    ym = d.B + (d.C - d.B) * 0.48
    g.line((d.Ol, d.C), (300, ym), (d.Or, d.C)); g.line((300, ym), (300, d.B))
    for f in (0.20, 0.38):
        yy = d.B + (d.C - d.B) * f
        g.line((150, yy), (450, yy))


@glyph("brokenbar", 0xA6)
def brokenbar(g, d):
    mid = (d.A + d.Dn) / 2
    g.line((300, d.A + 40), (300, mid + 70)); g.line((300, mid - 70), (300, d.Dn - 20))


@glyph("section", 0xA7)
def section(g, d):
    for cy in (450, 250):
        st = len(g.items)
        s_shape(g, d, d.dl + 10, d.dr - 10, cy - 200, cy + 200, w=d.sw * 0.9)


@glyph("dieresis", 0xA8)
def dieresis(g, d):
    accent(g, d, "dieresis")


@glyph("copyright", 0xA9)
def copyright_(g, d):
    w = d.sw * 0.7
    g.ell(300, 350, 250 - w / 2, 250 - w / 2, w=w, k=0.6)
    st = len(g.items); C(g, d)
    g.xform(lambda x, y: (300 + (x - 300) * 0.48, 350 + (y - d.ccy) * 0.48), st, w)


@glyph("ordfeminine", 0xAA)
def ordfeminine(g, d):
    sc = 0.56
    base = CAP - XH * sc
    build_into(g, d, "a", lambda x, y: (300 + (x - 300) * sc, base + y * sc), d.sw * 0.72)
    g.line((170, base - 80), (430, base - 80), w=d.sw * 0.72)


@glyph("guillemotleft", 0xAB)
def guillemotleft(g, d):
    for dx in (-75, 75):
        g.line((300 + dx + 65, d.MA + 135), (300 + dx - 65, d.MA), (300 + dx + 65, d.MA - 135))


register("guillemotright", 0xBB, mirrored(guillemotleft))


@glyph("logicalnot", 0xAC)
def logicalnot(g, d):
    g.line((130, d.MA + 90), (470, d.MA + 90), (470, d.MA - 90))


@glyph("registered", 0xAE)
def registered(g, d):
    w = d.sw * 0.7
    g.ell(300, 350, 250 - w / 2, 250 - w / 2, w=w, k=0.6)
    st = len(g.items); R(g, d)
    g.xform(lambda x, y: (306 + (x - 300) * 0.46, 350 + (y - d.ccy) * 0.46), st, w)


@glyph("macron", 0xAF)
def macron(g, d):
    accent(g, d, "macron")


@glyph("degree", 0xB0)
def degree(g, d):
    g.ell(300, d.C - 110, 100, 100, w=d.sw * 0.8, k=0.58)


@glyph("plusminus", 0xB1)
def plusminus(g, d):
    yy = d.MA + 70
    g.line((140, yy), (460, yy)); g.line((300, yy - 160), (300, yy + 160))
    g.line((140, yy - 260), (460, yy - 260))


def sup_digit(name):
    def fn(g, d):
        sc = 0.56
        build_into(g, d, name, lambda x, y: (300 + (x - 300) * sc, CAP * (1 - sc) + y * sc), d.sw * 0.72)
    return fn


register("twosuperior", 0xB2, sup_digit("two"))
register("threesuperior", 0xB3, sup_digit("three"))
register("onesuperior", 0xB9, sup_digit("one"))


@glyph("acute", 0xB4)
def acute(g, d):
    accent(g, d, "acute")


@glyph("paragraph", 0xB6)
def paragraph(g, d):
    g.line((330, d.C), (330, d.Dn + 40)); g.line((450, d.C), (450, d.Dn + 40))
    g.line((300, d.C), (470, d.C))
    rx, ry = 130, 165
    g.fpen().M(330, CAP).L(330 - rx * 0.1, CAP).arc(330 - rx * 0.1, CAP - ry, rx, ry, 1, 3).L(330, CAP - 2 * ry).Z()


@glyph("periodcentered", 0xB7)
def periodcentered(g, d):
    g.dot(300, d.MA, d.rd)


@glyph("cedilla", 0xB8)
def cedilla(g, d):
    g.line((300, 40), (300, -60)); g.pen().arc(292, -125, 85, 65, 1, -1.7)


@glyph("ordmasculine", 0xBA)
def ordmasculine(g, d):
    sc = 0.56
    base = CAP - XH * sc
    build_into(g, d, "o", lambda x, y: (300 + (x - 300) * sc, base + y * sc), d.sw * 0.72)
    g.line((170, base - 80), (430, base - 80), w=d.sw * 0.72)


def fraction(num, den):
    def fn(g, d):
        sc = 0.44
        w = d.sw * 0.66
        build_into(g, d, num, lambda x, y: (165 + (x - 300) * sc, CAP * (1 - sc) + y * sc), w)
        build_into(g, d, den, lambda x, y: (435 + (x - 300) * sc, y * sc), w)
        g.line((120, 40), (480, 660), w=w)
    return fn


register("onequarter", 0xBC, fraction("one", "four"))
register("onehalf", 0xBD, fraction("one", "two"))
register("threequarters", 0xBE, fraction("three", "four"))


@glyph("multiply", 0xD7)
def multiply(g, d):
    g.line((165, d.MA + 135), (435, d.MA - 135)); g.line((165, d.MA - 135), (435, d.MA + 135))


@glyph("x.mul")
def x_mul(g, d):
    """Resolution × (1920x1080): figure-height multiplication cross."""
    cy = CAP / 2
    g.line((165, cy + 150), (435, cy - 150)); g.line((165, cy - 150), (435, cy + 150))


@glyph("divide", 0xF7)
def divide(g, d):
    g.line((130, d.MA), (470, d.MA))
    g.dot(300, d.MA + 165, d.rd * 0.95); g.dot(300, d.MA - 165, d.rd * 0.95)


# cp1252 extras
@glyph("florin", 0x192)
def florin(g, d):
    rf = 120
    (g.pen().M(d.l - 20, d.Dn).L(300 - rf, d.Dn).arc(300 - rf, d.Dn + rf, rf, rf, 3, 4)
     .L(300, d.A - rf).arc(300 + rf, d.A - rf, rf, rf, 2, 1).L(d.r + 20, d.A))
    g.line((d.l, d.X), (d.r - 10, d.X))


@glyph("circumflex", 0x2C6)
def circumflex(g, d):
    accent(g, d, "circumflex")


@glyph("caron", 0x2C7)
def caron(g, d):
    accent(g, d, "caron")


@glyph("ring", 0x2DA)
def ring(g, d):
    accent(g, d, "ring")


@glyph("tilde", 0x2DC)
def tilde(g, d):
    accent(g, d, "tilde")


@glyph("endash", 0x2013)
def endash(g, d):
    # midway between hyphen and em dash: at 80-520 it was within 10% of the em dash and the two
    # couldn't be told apart (the em dash bleeds to the cell edges, so it can't grow instead)
    g.line((110, d.MA), (490, d.MA))


@glyph("emdash", 0x2014)
def emdash(g, d):
    g.line((10 + d.h, d.MA), (590 - d.h, d.MA))


@glyph("quoteleft", 0x2018)
def quoteleft(g, d):
    rc = d.rd * 1.05
    y0 = CAP - 2 * rc
    cy = y0 + (2 * rc - 150) / 2
    st = len(g.items)
    comma_sk(g, d, 300, y0)
    g.xform(lambda x, y: (600 - x, 2 * cy - y), st)


@glyph("quoteright", 0x2019)
def quoteright(g, d):
    comma_sk(g, d, 300, CAP - 2 * d.rd * 1.05)


@glyph("quotesinglbase", 0x201A)
def quotesinglbase(g, d):
    comma_sk(g, d, 300, 0)


@glyph("quotedblleft", 0x201C)
def quotedblleft(g, d):
    for dx in (-100, 100):
        build_into(g, d, "quoteleft", lambda x, y, dx=dx: (x + dx, y))


@glyph("quotedblright", 0x201D)
def quotedblright(g, d):
    for dx in (-100, 100):
        comma_sk(g, d, 300 + dx, CAP - 2 * d.rd * 1.05)


@glyph("quotedblbase", 0x201E)
def quotedblbase(g, d):
    for dx in (-100, 100):
        comma_sk(g, d, 300 + dx, 0)


@glyph("dagger", 0x2020)
def dagger(g, d):
    g.line((300, d.C), (300, d.Dn + 40)); g.line((140, d.C - 175), (460, d.C - 175))


@glyph("daggerdbl", 0x2021)
def daggerdbl(g, d):
    g.line((300, d.C), (300, d.Dn + 40))
    g.line((140, d.C - 175), (460, d.C - 175)); g.line((140, 40), (460, 40))


@glyph("bullet", 0x2022)
def bullet(g, d):
    g.dot(300, 350 - 40, d.rd * 1.7)


@glyph("ellipsis", 0x2026)
def ellipsis(g, d):
    r0 = min(d.pr, 78)       # matches the period up to Regular; capped so dots never touch
    for xx in (90, 300, 510):
        g.dot(xx, r0, r0)


@glyph("perthousand", 0x2030)
def perthousand(g, d):
    w = d.sw * 0.7
    g.ell(150, d.C - 115, 70, 115, w=w)
    g.ell(310, d.B + 115, 70, 115, w=w); g.ell(475, d.B + 115, 70, 115, w=w)
    g.line((440, d.C), (150, d.B), w=w)


@glyph("guilsinglleft", 0x2039)
def guilsinglleft(g, d):
    g.line((370, d.MA + 135), (230, d.MA), (370, d.MA - 135))


register("guilsinglright", 0x203A, mirrored(guilsinglleft))


@glyph("Euro", 0x20AC)
def Euro(g, d):
    g.pen().arc(330, d.ccy, (d.Or - d.Ol) / 2 - 30, d.cry, 0.40, 3.60)
    g.line((d.dl - 50, d.ccy + 75), (350, d.ccy + 75)); g.line((d.dl - 50, d.ccy - 75), (330, d.ccy - 75))


@glyph("trademark", 0x2122)
def trademark(g, d):
    w = d.sw * 0.62
    top = CAP - w / 2
    bot = top - 270
    g.line((45, top), (255, top), w=w); g.line((150, top), (150, bot), w=w)
    g.line((300, bot), (300, top), (425, top - 160), (550, top), (550, bot), w=w)


# arrows & checks
@glyph("arrowleft", 0x2190)
def arrowleft(g, d):
    g.line((520, d.MA), (80, d.MA)); g.line((230, d.MA + 150), (80, d.MA), (230, d.MA - 150))


register("arrowright", 0x2192, mirrored(arrowleft))


@glyph("arrowup", 0x2191)
def arrowup(g, d):
    g.line((300, 30), (300, 670)); g.line((150, 520), (300, 670), (450, 520))


@glyph("arrowdown", 0x2193)
def arrowdown(g, d):
    build_into(g, d, "arrowup", lambda x, y: (x, 700 - y))


@glyph("arrowboth", 0x2194)
def arrowboth(g, d):
    g.line((70, d.MA), (530, d.MA))
    g.line((200, d.MA + 130), (70, d.MA), (200, d.MA - 130))
    g.line((400, d.MA + 130), (530, d.MA), (400, d.MA - 130))


@glyph("uni2713", 0x2713)
def check(g, d):
    g.line((95, 330), (235, 160), (505, 620))


@glyph("uni2715", 0x2715)
def cross(g, d):
    g.line((130, 520), (470, 180)); g.line((130, 180), (470, 520))


# Copyright and licence, written into every font's name table.
LEGAL = {
    "copyright": "Copyright 2026 OK, Nice! (https://oknice.dev)",
    "designerURL": "https://ffwd.oknice.dev",
    "vendorURL": "https://oknice.dev",
    "licenseDescription": "This Font Software is licensed under the SIL Open Font License, Version 1.1. "
                          "This license is available with a FAQ at: https://openfontlicense.org",
    "licenseInfoURL": "https://openfontlicense.org",
}


# ------------------------------------------------------- media controls ----
IC = 350   # icon centre: middle of cap height, sits with "▶ PLAY"


def tri(g, cx, cy, hgt, direction="right", r=36, wf=0.88):
    w = hgt * wf
    if direction in ("right", "left"):
        x0 = cx - w * 0.45
        pts = [(x0, cy + hgt / 2), (x0, cy - hgt / 2), (x0 + w, cy)]
        if direction == "left":
            pts = [(2 * cx - px, py) for px, py in pts]
    else:
        y0 = cy - w * 0.45
        pts = [(cx - hgt / 2, y0), (cx + hgt / 2, y0), (cx, y0 + w)]
        if direction == "down":
            pts = [(px, 2 * cy - py) for px, py in pts]
    g.rpoly(pts, r)


def tri_at(g, x0, cy, w, hgt, flip=False, r=30):
    pts = [(x0, cy + hgt / 2), (x0, cy - hgt / 2), (x0 + w, cy)]
    if flip:
        pts = [(600 - px, py) for px, py in pts]
    g.rpoly(pts, r)


def media(name, unis, fn):
    register(name, unis, fn)


media("uni25B6", [0x25B6, 0x23F5], lambda g, d: tri(g, 300, IC, 500))
media("uni25C0", [0x25C0, 0x23F4], lambda g, d: tri(g, 300, IC, 500, "left"))
media("uni25B2", [0x25B2, 0x23F6], lambda g, d: tri(g, 300, IC, 470, "up"))
media("uni25BC", [0x25BC, 0x23F7], lambda g, d: tri(g, 300, IC, 470, "down"))


@glyph("uni23F8", 0x23F8)
def pause(g, d):
    g.rrect(122, IC - 250, 252, IC + 250, 32); g.rrect(348, IC - 250, 478, IC + 250, 32)


@glyph("uni23F9", 0x23F9)
def stop(g, d):
    g.rrect(100, IC - 200, 500, IC + 200, 48)


@glyph("uni23FA", 0x23FA)
def record(g, d):
    g.dot(300, IC, 225)


@glyph("uni23EF", 0x23EF)
def playpause(g, d):
    tri_at(g, 55, IC, 245, 380)
    g.rrect(352, IC - 190, 422, IC + 190, 22); g.rrect(478, IC - 190, 548, IC + 190, 22)


@glyph("uni23E9", 0x23E9)
def ffwd(g, d):
    tri_at(g, 55, IC, 255, 380); tri_at(g, 290, IC, 255, 380)


@glyph("uni23EA", 0x23EA)
def rewind(g, d):
    tri_at(g, 55, IC, 255, 380, True); tri_at(g, 290, IC, 255, 380, True)


@glyph("uni23ED", 0x23ED)
def nexttrack(g, d):
    tri_at(g, 50, IC, 215, 360); tri_at(g, 245, IC, 215, 360)
    g.rrect(472, IC - 180, 545, IC + 180, 24)


@glyph("uni23EE", 0x23EE)
def prevtrack(g, d):
    tri_at(g, 50, IC, 215, 360, True); tri_at(g, 245, IC, 215, 360, True)
    g.rrect(55, IC - 180, 128, IC + 180, 24)


@glyph("uni23CF", 0x23CF)
def eject(g, d):
    g.rpoly([(80, IC - 10), (520, IC - 10), (300, IC + 250)], 34)
    g.rrect(80, IC - 250, 520, IC - 120, 30)


@glyph("uni25CF", 0x25CF)
def blackcircle(g, d):
    g.dot(300, IC, 220)


@glyph("uni25CB", 0x25CB)
def whitecircle(g, d):
    g.ell(300, IC, 220 - d.h, 220 - d.h, k=KC)


@glyph("uni25A0", 0x25A0)
def blacksquare(g, d):
    g.rrect(90, IC - 210, 510, IC + 210, 30)


@glyph("uni25A1", 0x25A1)
def whitesquare(g, d):
    g.line((90 + d.h, IC - 210 + d.h), (510 - d.h, IC - 210 + d.h), (510 - d.h, IC + 210 - d.h),
           (90 + d.h, IC + 210 - d.h)).Z()


# ------------------------------------------------ box drawing & blocks -----
BY = (LINE_ASC + LINE_DESC) / 2   # 350


def box(spec):
    """spec: subset of 'lrud' arms meeting at the cell centre (light weight)."""
    def fn(g, d):
        t = max(56, d.sw * 0.85) / 2
        if "l" in spec:
            g.rect(0, BY - t, 300 + t, BY + t)
        if "r" in spec:
            g.rect(300 - t, BY - t, ADV, BY + t)
        if "u" in spec:
            g.rect(300 - t, BY - t, 300 + t, LINE_ASC)
        if "d" in spec:
            g.rect(300 - t, LINE_DESC, 300 + t, BY + t)
    return fn


for _u, _s in [(0x2500, "lr"), (0x2502, "ud"), (0x250C, "rd"), (0x2510, "ld"), (0x2514, "ru"),
               (0x2518, "lu"), (0x251C, "udr"), (0x2524, "udl"), (0x252C, "lrd"), (0x2534, "lru"),
               (0x253C, "lrud")]:
    register("uni%04X" % _u, _u, box(_s))


def round_corner(hx, vy):
    """╭╮╯╰: hx = +1 arm to the right / -1 left; vy = +1 arm up / -1 down."""
    def fn(g, d):
        t = max(56, d.sw * 0.85)
        R = 190
        p = g.pen(t, "butt")
        p.M(300 + hx * 300, BY).L(300 + hx * R, BY)
        # arc centre is offset diagonally from the cell centre
        cx, cy = 300 + hx * R, BY + vy * R
        a0 = 3 if vy > 0 else 1        # start at the bottom/top of the circle
        a1 = 2 if hx > 0 else 4        # end at its left/right
        if a1 == 4 and a0 == 1:
            a1 = 0
        p.arc(cx, cy, R, R, a0, a1, KC).L(300, LINE_ASC if vy > 0 else LINE_DESC)
    return fn


register("uni256D", 0x256D, round_corner(1, -1))
register("uni256E", 0x256E, round_corner(-1, -1))
register("uni256F", 0x256F, round_corner(-1, 1))
register("uni2570", 0x2570, round_corner(1, 1))

H8 = (LINE_ASC - LINE_DESC) / 8


def block(x0, y0, x1, y1):
    """Fractions of the full cell."""
    def fn(g, d):
        g.rect(ADV * x0, LINE_DESC + (LINE_ASC - LINE_DESC) * y0,
               ADV * x1, LINE_DESC + (LINE_ASC - LINE_DESC) * y1)
    return fn


register("uni2580", 0x2580, block(0, 0.5, 1, 1))
for _i in range(1, 8):
    register("uni%04X" % (0x2580 + _i), 0x2580 + _i, block(0, 0, 1, _i / 8))
register("uni2588", 0x2588, block(0, 0, 1, 1))
for _i in range(1, 8):
    register("uni%04X" % (0x2588 + _i), 0x2588 + _i, block(0, 0, (8 - _i) / 8, 1))
register("uni2590", 0x2590, block(0.5, 0, 1, 1))
register("uni2594", 0x2594, block(0, 7 / 8, 1, 1))
register("uni2595", 0x2595, block(7 / 8, 0, 1, 1))


def quads(*qs):
    def fn(g, d):
        for qq in qs:
            x0 = 0 if qq in ("ul", "ll") else 0.5
            y0 = 0.5 if qq in ("ul", "ur") else 0
            block(x0, y0, x0 + 0.5, y0 + 0.5)(g, d)
    return fn


for _u, _q in [(0x2596, ["ll"]), (0x2597, ["lr"]), (0x2598, ["ul"]), (0x2599, ["ul", "ll", "lr"]),
               (0x259A, ["ul", "lr"]), (0x259B, ["ul", "ur", "ll"]), (0x259C, ["ul", "ur", "lr"]),
               (0x259D, ["ur"]), (0x259E, ["ur", "ll"]), (0x259F, ["ur", "ll", "lr"])]:
    register("uni%04X" % _u, _u, quads(*_q))


def shade(level):
    TW, TH = 100, (LINE_ASC - LINE_DESC) / 10

    def cells(g, cut):
        for row in range(10):
            for col in range(6):
                x = col * TW + (TW / 2 if row % 2 else 0)
                y = LINE_DESC + row * TH
                g.rect(x, y, x + TW / 2, y + TH / 2, cut=cut)

    def fn(g, d):
        if level == 1:
            cells(g, False)
        elif level == 2:
            for row in range(20):
                for col in range(12):
                    if (row + col) % 2 == 0:
                        x, y = col * TW / 2, LINE_DESC + row * TH / 2
                        g.rect(x, y, x + TW / 2, y + TH / 2)
        else:
            g.rect(0, LINE_DESC, ADV, LINE_ASC)
            cells(g, True)
    return fn


register("uni2591", 0x2591, shade(1))
register("uni2592", 0x2592, shade(2))
register("uni2593", 0x2593, shade(3))


# ================================================================ BUILD ====
def make(name, sw):
    """Interface shared with sans.py: the drawn glyph and its advance width."""
    d = D(sw)
    g = G(d)
    REG[name](g, d)
    return g, ADV


def fea():
    return FEA


FEA = """
languagesystem DFLT dflt;
languagesystem latn dflt;

@DIGIT = [zero one two three four five six seven eight nine zero.slash zero.dot];

# Timecodes and ratios: a colon between figures centres on figure height
# (00:42:17, 16:9). Resolutions: an x between two-plus-digit numbers becomes a
# figure-height multiplication cross (1920x1080) but hex like 0x1F is untouched.
feature calt {
    sub @DIGIT colon' @DIGIT by colon.tc;
    sub @DIGIT @DIGIT x' @DIGIT @DIGIT by x.mul;
} calt;

feature zero {
    sub zero by zero.slash;
} zero;

feature ss01 {
    featureNames { name "Slashed zero"; };
    sub zero by zero.slash;
} ss01;

feature ss02 {
    featureNames { name "Dotted zero"; };
    sub zero by zero.dot;
} ss02;
"""


def build(style, weight, sw, pan_w):
    d = D(sw)
    order = [n for n, _ in ORDER]
    assert order[0] == ".notdef" and len(set(order)) == len(order), "duplicate glyph names"
    glyphs, metrics, cmap = {}, {}, {}
    ymin, ymax = 0, 0
    for name, unis in ORDER:
        g = G(d)
        REG[name](g, d)
        tg = tt_glyph(outline(g))
        tg.recalcBounds(None)
        glyphs[name] = tg
        lsb = getattr(tg, "xMin", 0) if tg.numberOfContours else 0
        metrics[name] = (ADV, lsb)
        if tg.numberOfContours:
            ymin, ymax = min(ymin, tg.yMin), max(ymax, tg.yMax)
        for u in unis:
            assert u not in cmap, hex(u)
            cmap[u] = name

    fb = FontBuilder(UPM, isTTF=True)
    fb.setupGlyphOrder(order)
    fb.setupCharacterMap(cmap)
    fb.setupGlyf(glyphs)
    fb.setupHorizontalMetrics(metrics)
    fb.setupHorizontalHeader(ascent=LINE_ASC, descent=LINE_DESC, lineGap=0)

    ribbi = style in ("Regular", "Bold")
    fam = FAMILY if ribbi else f"{FAMILY} {style}"
    sub = style if ribbi else "Regular"
    ps = f"FFWDMono-{style}"
    names = {
        "familyName": fam,
        "styleName": sub,
        "uniqueFontIdentifier": f"{VERSION};OKNC;{ps}",
        "fullName": f"{FAMILY} {style}",
        "version": f"Version {VERSION}",
        "psName": ps,
        "manufacturer": "oknice.dev",
        "description": "FFWD Mono: a monospace for video streaming UIs, subtitles, "
                       "timecodes and stats overlays.",
        "typographicFamily": FAMILY,
        "typographicSubfamily": style,
        **LEGAL,
    }
    fb.setupNameTable(names)

    pan = Panose()
    pan.bFamilyType, pan.bSerifStyle, pan.bWeight, pan.bProportion = 2, 15, pan_w, 9
    fs_sel = (0x20 if style == "Bold" else 0x40) | 0x80   # BOLD/REGULAR + USE_TYPO_METRICS
    fb.setupOS2(
        version=4, xAvgCharWidth=ADV, usWeightClass=weight, fsType=0,
        sTypoAscender=LINE_ASC, sTypoDescender=LINE_DESC, sTypoLineGap=0,
        usWinAscent=max(LINE_ASC, ymax), usWinDescent=max(-LINE_DESC, -ymin),
        sxHeight=XH, sCapHeight=CAP, achVendID="OKNC", fsSelection=fs_sel,
        panose=pan, ulCodePageRange1=1, ulCodePageRange2=0,
        yStrikeoutPosition=d.MA, yStrikeoutSize=round(sw * 0.8),
        ySubscriptXSize=650, ySubscriptYSize=600, ySubscriptYOffset=75,
        ySuperscriptXSize=650, ySuperscriptYSize=600, ySuperscriptYOffset=350,
    )
    fb.setupPost(isFixedPitch=1, underlinePosition=-130, underlineThickness=round(sw * 0.8))
    fb.font["head"].macStyle = 1 if style == "Bold" else 0
    gasp = newTable("gasp")
    gasp.gaspRange = {0xFFFF: 0x000A}   # unhinted: smooth everywhere
    fb.font["gasp"] = gasp
    addOpenTypeFeaturesFromString(fb.font, FEA)
    fb.font["OS/2"].recalcUnicodeRanges(fb.font)

    os.makedirs(os.path.join(OUTDIR, "fonts/ttf"), exist_ok=True)
    os.makedirs(os.path.join(OUTDIR, "fonts/woff2"), exist_ok=True)
    ttf = os.path.join(OUTDIR, f"fonts/ttf/{ps}.ttf")
    fb.save(ttf)
    try:   # optional: ttfautohint gives crisper stems on Windows / low-dpi panels
        if os.environ.get("FFWD_NOHINT"):
            raise ImportError
        import ttfautohint
        tmp = ttf + ".unhinted"
        os.replace(ttf, tmp)
        ttfautohint.ttfautohint(in_file=tmp, out_file=ttf, no_info=True,
                                default_script="latn", fallback_script="latn",
                                hinting_range_max=72, increase_x_height=14)
        os.remove(tmp)
    except ImportError:
        pass
    from fontTools.ttLib import TTFont
    ft = TTFont(ttf)
    ft.flavor = "woff2"
    ft.save(os.path.join(OUTDIR, f"fonts/woff2/{ps}.woff2"))
    print(f"{ps}: {len(order)} glyphs, {len(cmap)} code points, y {ymin}..{ymax}")


if __name__ == "__main__":
    import sys
    only = sys.argv[1:]
    for wt in WEIGHTS:
        if not only or wt[0] in only:
            build(*wt)
