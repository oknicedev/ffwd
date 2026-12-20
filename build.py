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
VERSION = "1.100"    # the family's version: raise it with every change to the fonts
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


def _outline_of(items):
    t = G(None)
    t.items = items
    return outline(t)


def keep_clear(g, n0, gap, dx=1.0, dy=0.0, step=3, tries=80):
    """Move the parts drawn after item n0 (an accent) along (dx, dy) until they keep
    at least `gap` units clear of the parts before it (the letter). Returns the shift."""
    base = _outline_of(g.items[:n0])
    fat = pathops.op(base, pathops.Path(), pathops.PathOp.UNION)
    fat.stroke(2 * gap, CAPS["round"], pathops.LineJoin.ROUND_JOIN, 4)
    fat.convertConicsToQuads(0.1)
    fat = pathops.op(fat, base, pathops.PathOp.UNION)
    for i in range(tries):
        if pathops.op(fat, _outline_of(g.items[n0:]), pathops.PathOp.INTERSECTION).area < 1:
            return i * step
        g.xform(lambda x_, y_: (x_ + dx * step, y_ + dy * step), n0)
    return tries * step


def small_holes(items, max_area):
    """Counters of the merged outline smaller than max_area (pinholes)."""
    out = []
    for c in _outline_of(items).contours:
        if not c.clockwise and abs(c.area) < max_area:
            out.append(c)
    return out


def nudge_off_holes(g, idx, max_area, step=3, reach=60, dx=0.0, dy=1.0):
    """Move item idx (a bar) up or down by the least amount, within reach, that leaves
    the glyph without pinhole counters: where a crotch tip sits just past the bar's
    edge, the bar cuts off a sliver of counter. Returns the shift."""
    if not small_holes(g.items, max_area):
        return 0

    def big():      # the real counters, which must all stay open
        return sum(1 for c in _outline_of(g.items).contours if not c.clockwise and abs(c.area) >= max_area)
    want = big()
    it = g.items[idx]
    for k in range(1, reach // step + 1):
        for sg in (-1, 1):
            m = sg * k * step
            it[1].map(lambda x_, y_: (x_ + m * dx, y_ + m * dy))
            if not small_holes(g.items, max_area) and big() >= want:
                return m
            it[1].map(lambda x_, y_: (x_ - m * dx, y_ - m * dy))
    return 0


def fit_x(g, xmin=40, xmax=560):
    """Squeeze the whole glyph horizontally (skeleton only) to sit inside xmin..xmax."""
    b = _outline_of(g.items).bounds
    if b[0] >= xmin and b[2] <= xmax:
        return
    k = min(1.0, (xmax - xmin) / (b[2] - b[0]))
    x0 = max(xmin, b[0]) if b[2] - b[0] <= xmax - xmin else xmin
    g.xform(lambda x, y: (x0 + (x - b[0]) * k, y), 0)


def fig_w(d, k, gr=0.35):
    """Pen for small figures (superiors, fractions, ordinals): k*sw up to Regular, then
    only a third of the growth, so their tiny counters stay open at Bold."""
    return k * min(d.sw, 84) + k * gr * max(0.0, d.sw - 84)


def bar_w(d):
    """Pen for currency bars: lighter at Bold so they don't choke the letter's counters."""
    return d.sw * (0.8 - 0.2 * min(1.0, max(0.0, (d.sw - 84) / 42)))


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
    square_back(g, d, d.Cl, d.C, d.B)


@glyph("C", 0x43)
def C(g, d):
    g.pen().arc(300, d.ccy, (d.Or - d.Ol) / 2, d.cry, 0.40, 3.60)


def square_back(g, d, x, *ys):
    """Square outer corners where a bowl meets the stem (B, D): round, they let a
    small B blur into 8 and D into O on a compressed stream."""
    h = d.sw / 2
    for y in ys:
        g.rect(x - h, y - h, x + h, y + h)


def d_shape(g, d, x0):
    # a straight right side between two corner curves, so the D stays a D, not an O
    r = (d.C - d.B) * 0.34
    rx = min(r * 1.1, (d.Or - x0) * 0.55)
    xd = d.Or - rx
    (g.pen().M(x0, d.C).L(xd, d.C).arc(xd, d.C - r, rx, r, 1, 0).L(d.Or, d.B + r)
     .arc(xd, d.B + r, rx, r, 0, -1).L(x0, d.B).Z())


@glyph("D", 0x44)
def D_(g, d):
    d_shape(g, d, d.Cl)
    square_back(g, d, d.Cl, d.C, d.B)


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
    # the slash runs into the ring at every weight (as in the Sans): a floating slash
    # pinched the counter from Regular up; its round ends sit on the ring's centre line
    ix, iy = (digit_rx(d) + 8) * 0.69, d.cry * 0.69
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
    # the hook hangs low on the left, so the round top reads apart from Z's corner
    g.pen().arc(300, d.C + d.o - ry, rx, ry, 1.98, -0.45).L(d.dl, d.B).L(d.dr + 8, d.B)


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
    # the stroke lands well left of centre, so a small 7 never stands up like a T
    g.line((d.dl, d.C), (d.dr + 6, d.C), (212, d.B))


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
    nudge_off_holes(g, len(g.items) - 1, 0.3 * d.sw * d.sw, step=2, reach=30, dx=1, dy=0)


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
        # a lighter pen and a curl that grows with it: at full weight it closed into a pinhole at Bold
        w = min(d.sw, 104)
        ry = max(65, w * 0.5 + 30)
        g.line((cx, d.B), (cx, -60), w=w)
        g.pen(w).arc(cx - 8, -60 - ry, max(85, w * 0.5 + 44), ry, 1, -1.7)


def composite(base, kind, cap):
    def fn(g, d):
        REG[base](g, d)
        n0 = len(g.items)
        accent(g, d, kind, cap=cap)
        if kind in ABOVE:
            keep_clear(g, n0, d.sw * 0.2 + 12, 0, 1, step=2)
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
    yb = d.B + (d.C - d.B) * (0.30 - 0.12 * min(1, max(0, (d.sw - 56) / 70)))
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
    square_back(g, d, d.Cl + 10, d.C, d.B)


@glyph("eth", 0xF0)
def eth(g, d):
    cy, ry = d.cy - 12, d.ry - 12
    g.ell(300, cy, (d.rr - d.rl) / 2, ry)
    g.pen().M(d.rr, cy).C(d.rr, cy + 240, 410, d.A - 30, 225, d.A)
    up = 0.6 * max(0, d.sw - 84)
    g.line((270, d.A - 215 + up), (425, d.A - 115 + up))
    nudge_off_holes(g, len(g.items) - 1, 0.3 * d.sw * d.sw, step=2, reach=40)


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
    w = fig_w(d, 0.72)
    build_into(g, d, "a", lambda x, y: (300 + (x - 300) * sc, base + y * sc), w)
    g.line((170, base - 80 - 0.3 * max(0, d.sw - 84)), (430, base - 80 - 0.3 * max(0, d.sw - 84)), w=w)


@glyph("guillemotleft", 0xAB)
def guillemotleft(g, d):
    sp = 75 + 0.6 * max(0, d.sw - 84)
    for dx in (-sp, sp):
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
    hl = 160 - 0.4 * max(0, d.sw - 56)          # shorter arm and a wider gap as the pen grows
    gp = max(44, d.sw * 0.5 + 16)
    g.line((140, yy), (460, yy)); g.line((300, yy - hl), (300, yy + hl))
    g.line((140, yy - hl - d.sw - gp), (460, yy - hl - d.sw - gp))


def sup_digit(name):
    def fn(g, d):
        sc = 0.56
        build_into(g, d, name, lambda x, y: (300 + (x - 300) * sc, CAP * (1 - sc) + y * sc), fig_w(d, 0.72))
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
    accent(g, d, "cedilla", 300)


@glyph("ordmasculine", 0xBA)
def ordmasculine(g, d):
    sc = 0.56
    base = CAP - XH * sc
    w = fig_w(d, 0.72)
    build_into(g, d, "o", lambda x, y: (300 + (x - 300) * sc, base + y * sc), w)
    g.line((170, base - 80 - 0.3 * max(0, d.sw - 84)), (430, base - 80 - 0.3 * max(0, d.sw - 84)), w=w)


def fraction(num, den):
    def fn(g, d):
        sc = 0.44
        w = fig_w(d, 0.66, 0.15)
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
    xr = 275 - w / 2                      # T bar end; the M starts a clear gap after it
    x0 = xr + w + max(30, w * 0.45)
    g.line((45, top), (xr, top), w=w); g.line(((45 + xr) / 2, top), ((45 + xr) / 2, bot), w=w)
    g.line((x0, bot), (x0, top), ((x0 + 550) / 2, top - 160), (550, top), (550, bot), w=w)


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


@glyph("uni2713", 0x2713, 0x2714)
def check(g, d):
    g.line((95, 330), (235, 160), (505, 620))


@glyph("uni2715", 0x2715, 0x2716, 0x2717, 0x2718)
def cross(g, d):
    g.line((130, 520), (470, 180)); g.line((130, 180), (470, 520))


def star_pts():
    R, r = 270, 270 * 0.40
    pts = []
    for k_ in range(10):
        a = math.radians(90 + 36 * k_)
        rr = R if k_ % 2 == 0 else r
        pts.append((300 + rr * math.cos(a), IC - 20 + rr * math.sin(a)))
    return pts


@glyph("uni2605", 0x2605)
def star(g, d):
    pts = star_pts()
    p = g.fpen().M(*pts[-1])
    for q in pts[::-1][1:]:
        p.L(*q)
    p.Z()
    p = g.pen(30).M(*pts[0])
    for q in pts[1:]:
        p.L(*q)
    p.Z()


@glyph("uni2606", 0x2606)
def white_star(g, d):
    # ☆: the ★ with an inset star cut out; the rim stops thickening so the counter stays open
    pts = star_pts()
    star(g, d)
    ins = inset_poly(pts, min(d.sw * 0.55, 42))
    p = g.cut().M(*ins[0])
    for q in ins[1:]:
        p.L(*q)
    p.Z()


# ------------------------------------------------------------ app icons ----
# Volume, ratings, search, settings and menus: the round pen of the player keys.
def iname(u):
    return "uni%04X" % u if u <= 0xFFFF else "u%05X" % u


def wi(d):
    return min(d.sw * 0.9, 96)


def arc_pen(g, w, cx, cy, r, a0, a1):
    p = g.pen(w)
    for b0, b1 in [(a0, min(a1, 4.0))] + ([(0.0, a1 - 4.0)] if a1 > 4.0 else []):
        p.arc(cx, cy, r, r, b0, b1, KC)
    return p


def m_speaker(g, d):
    g.rrect(40, IC - 92, 160, IC + 92, 20)
    g.rpoly([(120, IC - 92), (120, IC + 92), (290, IC + 240), (290, IC - 240)], 24)


def m_waves(g, d, n):
    for r in (150, 260)[:n]:
        p = g.pen(min(d.sw * 0.8, 80))
        p.arc(250, IC, r, r, 3.5, 4.0, KC).arc(250, IC, r, r, 0.0, 0.5, KC)


@glyph(iname(0x1F508), 0x1F508)
def vol0(g, d):
    m_speaker(g, d)


@glyph(iname(0x1F509), 0x1F509)
def vol1(g, d):
    m_speaker(g, d); m_waves(g, d, 1)


@glyph(iname(0x1F50A), 0x1F50A)
def vol2(g, d):
    m_speaker(g, d); m_waves(g, d, 2)


@glyph(iname(0x1F507), 0x1F507)
def mute(g, d):
    m_speaker(g, d)
    w = min(d.sw * 0.8, 80)
    g.line((380, IC - 95), (540, IC + 95), w=w); g.line((380, IC + 95), (540, IC - 95), w=w)


def m_thumb(g, d):
    g.rrect(40, IC - 235, 135, IC + 45, 22)                         # the cuff
    g.rpoly([(180, IC - 235), (180, IC + 55), (565, IC + 55), (510, IC - 235)], 50)  # the hand
    g.rpoly([(185, IC + 25), (283, IC + 262), (390, IC + 246), (390, IC + 25)], 52)  # the thumb


@glyph(iname(0x1F44D), 0x1F44D)
def thumbup(g, d):
    m_thumb(g, d)


@glyph(iname(0x1F44E), 0x1F44E)
def thumbdown(g, d):
    m_thumb(g, d)
    g.xform(lambda x_, y_: (x_, 2 * IC - y_))


@glyph(iname(0x2699), 0x2699)
def gear(g, d):
    cx, cy = 300, IC
    g.dot(cx, cy, 190)
    for k_ in range(8):
        a = math.radians(22.5 + 45 * k_)
        ux, uy = math.cos(a), math.sin(a); vx, vy = -uy, ux
        g.rpoly([(cx + ux * r_ + vx * s_, cy + uy * r_ + vy * s_) for r_, s_ in ((140, -52), (255, -42), (255, 42), (140, 52))], 14)
    rh = max(58, 100 - (d.sw - 84) * 0.35)
    g.cut().arc(cx, cy, rh, rh, 0, 4, KC).Z()


def m_mag(g, d):
    w = wi(d)
    cx, cy, r = 250, IC + 60, 175
    g.ell(cx, cy, r, r, w=w, k=KC)
    a = math.radians(-45)
    # the handle starts square in the middle of the rim: a round start stuck out into the lens
    p1 = (cx + 370 * math.cos(a), cy + 370 * math.sin(a))
    g.line((cx + r * math.cos(a), cy + r * math.sin(a)), p1, w=w * 1.15, cap="butt")
    g.dot(*p1, w * 1.15 / 2)


@glyph(iname(0x1F50D), 0x1F50D)
def magleft(g, d):
    m_mag(g, d)


@glyph(iname(0x1F50E), 0x1F50E)
def magright(g, d):
    m_mag(g, d)
    g.xform(lambda x_, y_: (600 - x_, y_))


@glyph("uni2630", 0x2630)
def menu(g, d):
    w = min(d.sw * 1.1, 120)
    for y_ in (IC - 190, IC, IC + 190):
        g.line((70, y_), (530, y_), w=w)


@glyph("uni22EE", 0x22EE)
def vellipsis(g, d):
    r = min(d.rd, 70)
    for k_ in (-1, 0, 1):
        g.dot(300, IC + k_ * 200, r)


@glyph("uni22EF", 0x22EF)
def hellipsis(g, d):
    r = min(d.rd, 70)
    for k_ in (-1, 0, 1):
        g.dot(300 + k_ * 190, IC, r)


@glyph("uni2302", 0x2302)
def house(g, d):
    dw = 120 + d.sw * 0.12                    # walls and a lintel round the door: no cut-outs
    g.rpoly([(50, IC + 40), (300, IC + 268), (550, IC + 40)], 30)
    g.rrect(50, IC - 250, 300 - dw / 2, IC + 70, 22)
    g.rrect(300 + dw / 2, IC - 250, 550, IC + 70, 22)
    g.rrect(300 - dw / 2 - 15, IC - 40, 300 + dw / 2 + 15, IC + 70, 6)


@glyph("uni24D8", 0x24D8)
def info(g, d):
    w = min(d.sw * 0.9, 96)
    g.ell(300, IC, 255 - w / 2, 255 - w / 2, w=w, k=KC)
    sw = min(d.sw * 1.05, 104)
    g.line((300, IC - 150), (300, IC + 5), w=sw)
    g.dot(300, IC + 112, min(sw * 0.56, 50))


@glyph("uni26F6", 0x26F6)
def fullscreen(g, d):
    w = wi(d); a = w / 2; L = 140
    for sx in (0, 1):
        for sy in (1, -1):
            x_ = 50 + a if sx == 0 else 550 - a
            y_ = IC + sy * (250 - a)
            dx = L if sx == 0 else -L
            g.line((x_, y_ - sy * (L - a)), (x_, y_), (x_ + dx, y_), w=w)


@glyph("uni29C9", 0x29C9)
def pip(g, d):
    outline_poly(g, d, [(30, IC - 220), (570, IC - 220), (570, IC + 220), (30, IC + 220)], wi(d))
    w = wi(d)
    g.rrect(300, IC - 220 + w + 36, 570 - w - 36, IC + 20, 16)


@glyph(iname(0x1F4FA), 0x1F4FA)
def tv(g, d):
    outline_poly(g, d, [(30, IC - 150), (570, IC - 150), (570, IC + 250), (30, IC + 250)], wi(d))
    g.line((190, IC - 245), (410, IC - 245), w=min(d.sw, 96))


@glyph(iname(0x1F514), 0x1F514)
def bell(g, d):
    g.dot(300, IC + 60, 165)
    g.rpoly([(135, IC + 60), (465, IC + 60), (505, IC - 150), (95, IC - 150)], 24)
    g.line((65, IC - 168), (535, IC - 168), w=64)
    g.dot(300, IC - 245, 52)
    g.dot(300, IC + 238, 36)


@glyph(iname(0x1F441), 0x1F441)
def eye(g, d):
    w = wi(d)
    g.pen(w).M(40, IC).C(180, IC + 225, 420, IC + 225, 560, IC).C(420, IC - 225, 180, IC - 225, 40, IC).Z()
    g.dot(300, IC, 92)


@glyph("uni23FB", 0x23FB)
def power(g, d):
    w = wi(d)
    arc_pen(g, w, 300, IC - 25, 225 - w / 2 + 20, 1.42, 4.58)
    g.line((300, IC + 50), (300, IC + 250), w=w)


def m_replay(g, d):
    w = wi(d)
    r = 230 - w / 2
    arc_pen(g, w, 300, IC, r, 1.62, 5.0)
    x_, y_ = 300, IC + r
    h = 150 + w * 0.5
    g.rpoly([(x_ - h * 0.62, y_), (x_ + h * 0.38, y_ + h * 0.6), (x_ + h * 0.38, y_ - h * 0.6)], 18)


@glyph("uni21BA", 0x21BA)
def acw(g, d):
    m_replay(g, d)


@glyph("uni21BB", 0x21BB)
def cw(g, d):
    m_replay(g, d)
    g.xform(lambda x_, y_: (600 - x_, y_))


@glyph(iname(0x1F4AC), 0x1F4AC)
def bubble(g, d):
    g.rrect(40, IC - 140, 560, IC + 250, 70)
    g.rpoly([(120, IC - 100), (120, IC - 265), (275, IC - 100)], 18)


@glyph("uni2913", 0x2913)
def download(g, d):
    w = wi(d)
    g.line((300, IC + 255), (300, IC - 40), w=w)
    g.rpoly([(125, IC - 10), (475, IC - 10), (300, IC - 175)], 24)
    g.line((80, IC - 245), (520, IC - 245), w=min(d.sw, 96))


@glyph("uni2665", 0x2665, 0x2764)
def heart(g, d):
    r, a = 140, 100
    c = math.sqrt(0.5)
    x, y = 300, IC + 80
    g.dot(x - a, y, r); g.dot(x + a, y, r)
    pts = [(x - a - r * c, y - r * c), (x, y - r * c - (a + r * c)), (x + a + r * c, y - r * c),
           (x + a, y + 4), (x - a, y + 4)]
    p = g.fpen().M(*pts[0])
    for q in pts[1:]:
        p.L(*q)
    p.Z()


@glyph("uni23F1", 0x23F1)
def stopwatch(g, d):
    R, cy = 230, IC - 40
    wr = min(d.sw, 96)          # the face stays open in the heavy weights
    g.ell(300, cy, R, R, w=wr, k=KC)
    wc = wr * 0.9
    top = cy + R + wr * 0.5 + 40 + wc / 2
    g.line((300, cy + R), (300, top), w=wr * 0.8, cap="butt")
    g.line((300 - 70, top), (300 + 70, top), w=wc)
    wh = wr * 0.8
    g.line((300, cy), (300, cy + R - wr / 2 - 56 - wh / 2), w=wh)


# ===================================================== extended coverage ====
# Every character FFWD Sans has, drawn here as skeletons for the round pen:
# Latin Extended-A and the Vietnamese, Romanian and Welsh letters, Greek,
# Cyrillic (Russian, Ukrainian, Belarusian, Serbian, Macedonian, Kazakh ...),
# the combining marks, currencies, maths, arrows and shapes.
def also(name, *cps):
    """More code points for an existing glyph (Greek and Cyrillic letters that
    are the Latin drawing)."""
    for i, (n_, us) in enumerate(ORDER):
        if n_ == name:
            ORDER[i] = (n_, us + list(cps))
            return
    raise KeyError(name)


def U_(u):
    return "uni%04X" % u


class Fr:
    """The frame a letter is drawn in: cap height or x-height."""

    def __init__(s, d, cap):
        s.cap = cap
        s.T = d.C if cap else d.X
        s.B = d.B
        s.l, s.r = (d.Cl, d.Cr) if cap else (d.l, d.r)
        s.ol, s.or_ = (d.Ol, d.Or) if cap else (d.rl, d.rr)
        s.cy = (s.T + s.B) / 2
        s.ry = (s.T - s.B) / 2 + d.o
        s.tail = d.B - 165                  # descender of Ц Щ Д Қ ...


def pair(cap_name, cap_cps, low_name, low_cps, fn):
    """Register a cap and a lowercase drawn by one function in two frames."""
    if cap_name:
        register(cap_name, cap_cps, lambda g, d: fn(g, d, Fr(d, True)))
    if low_name:
        register(low_name, low_cps, lambda g, d: fn(g, d, Fr(d, False)))


def bowl_r(g, d, x0, top, bot, xr):
    """A bowl leaving a stem at x0 along the top line, round on the right
    (reaching xr), and back along the bottom line."""
    ry = (top - bot) / 2
    rx = min(ry * 1.08, xr - x0 - 40)
    g.pen().M(x0, top).L(xr - rx, top).arc(xr - rx, (top + bot) / 2, rx, ry, 1, -1).L(x0, bot)


def xmap(g, st, f):
    g.xform(f, st)


def squash_to(f, d):
    """Map a cap-height drawing's centre lines onto the frame's."""
    k = (f.T - d.B) / (d.C - d.B)
    return lambda x, y: (x, d.B + (y - d.B) * k)


def tail_r(g, d, x, y=None):
    """Descender tail at the right foot of Ц Щ Қ Ң ..."""
    y = d.B if y is None else y
    g.line((x, y), (x, d.B - 165))


# ----------------------------------------------------------------- marks ---
def mark(g, d, kind, cx=300, case="lower"):
    """Accents beyond Latin-1. case: lower, upper (on a capital) or asc (on an
    ascender); every kind keeps to the cell."""
    if "+" in kind:
        return stacked(g, d, kind, cx, case)
    up = case != "lower"
    s = 0.62 if up else 1.0
    y0 = {"lower": XH + 62, "upper": CAP + 56, "asc": ASC + 36}[case] + d.h
    if kind in ("grave", "acute", "circumflex", "caron", "dieresis", "ring", "tilde", "macron"):
        st = len(g.items)
        accent(g, d, kind, cx, cap=up)
        if case == "asc":
            g.xform(lambda x, y: (x, y + (ASC + 36) - (CAP + 56)), st)
    elif kind == "breve":
        ry = 92 * s + 8
        g.pen().arc(cx, y0 + ry, 108, ry, 2, 4)
    elif kind == "dotaccent":
        g.dot(cx, y0 - d.h + d.rd, d.rd)
    elif kind == "hungarumlaut":
        dxs = max(68, d.sw * 0.7 + 20)     # apart enough that the two strokes never merge
        for dx in (-dxs, dxs):
            g.line((cx + dx - 40, y0), (cx + dx + 50, y0 + 150 * s))
    elif kind == "hookabove":
        # lighter, with a curl that grows with its pen: at full weight it closed up from Medium on
        w = min(d.sw, 92)
        ry = max(36 + 18 * s, w * 0.5 + 24)
        cyh = y0 + max(150 * s - ry, ry * 0.5)
        g.pen(w).arc(cx, cyh, max(62, w * 0.5 + 34), ry, 1.72, -0.95).L(cx - 6, y0)
    elif kind == "commaabove":           # the turned comma over g
        rc = d.rd * 0.95
        st = len(g.items)
        comma_sk(g, d, cx, y0 - d.h, rc)
        c0 = (cx, y0 - d.h + rc)
        g.xform(lambda x, y: (c0[0] - (x - c0[0]) * 0.72, c0[1] - (y - c0[1]) * 0.72), st)
    elif kind == "tonos":
        g.line((cx - 22, y0), (cx + 40, y0 + 160 * s))
    elif kind == "dialytikatonos":
        rr = d.rd
        n_ = len(g.items)
        g.line((cx - 20, y0 - 6), (cx + 30, y0 + 150 * s))
        for sg in (-1, 1):
            n1 = len(g.items)
            g.dot(cx + sg * 128, y0 - d.h + rr, rr)
            keep_clear(g, n1, d.sw * 0.2 + 12, sg, 0, step=2)
    elif kind == "cedilla":
        accent(g, d, "cedilla", cx)
    elif kind == "ogonek":
        g.pen().M(cx, d.B + 10).C(cx - 92, -50, cx - 72, -190, cx + 52, -176)
    elif kind == "commabelow":
        rc = d.rd
        st = len(g.items)
        comma_sk(g, d, cx, -46 - 2 * rc, rc)
        g.xform(lambda x, y: (cx + (x - cx) * 0.66, -46 + (y + 46) * 0.66), st)
    elif kind == "dotbelow":
        g.dot(cx, -58 - d.rd, d.rd)
    elif kind == "caronalt":             # the apostrophe-like caron after d l t L
        rc = d.rd
        top = (CAP if case == "upper" else ASC) + 14
        st = len(g.items)
        comma_sk(g, d, cx, top - 2 * rc, rc)
        g.xform(lambda x, y: (cx + (x - cx) * 0.8, top + (y - top) * 0.8), st)
    else:
        raise KeyError(kind)


def stacked(g, d, kind, cx, case):
    """Vietnamese: the second accent above the first, or, beside a circumflex,
    to its upper right (acute, hook) or upper left (grave), a little smaller."""
    k1, k2 = kind.split("+")
    up = case == "upper"
    s = 0.62 if up else 1.0
    y0 = (CAP + 56 if up else XH + 62) + d.h
    if k2 == "dotbelow":
        mark(g, d, k1, cx, case); mark(g, d, k2, cx, case)
        return
    if k1 == "circumflex" and k2 != "tilde":
        side = -1 if k2 == "grave" else 1
        st = len(g.items)
        mark(g, d, k1, cx, case)
        g.xform(lambda x, y: (cx - side * 42 + (x - cx) * 0.8, y), st)
        st = len(g.items)
        mark(g, d, k2, cx, case)
        dx, dy = cx + side * 118, 70 * s + 20
        k_ = 1.0 if k2 == "hookabove" else 0.78       # a shrunk hook curls shut
        g.xform(lambda x, y: (dx + (x - cx) * k_, y0 + dy + (y - y0) * k_), st)
        keep_clear(g, st, d.sw * 0.2 + 12, side * 0.5, 0.866, step=2)
        return
    mark(g, d, k1, cx, case)
    st = len(g.items)
    mark(g, d, k2, cx, case)
    dy = (140 if k1 == "circumflex" else 110) * s + d.sw * 0.6 + 24
    k_ = 1.0 if k2 == "hookabove" else 0.86      # a shrunk hook curls shut
    g.xform(lambda x, y: (cx + (x - cx) * k_, y0 + dy + (y - y0) * k_), st)
    keep_clear(g, st, d.sw * 0.2 + 12, 0, 1, step=2)


def horn_at(g, d, x, y):
    """Vietnamese horn: a short stroke leaving the letter at (x, y), rising right."""
    g.pen().M(x, y).C(x + 52, y + 6, x + 74, y + 40, x + 70, y + 98)


# where an accent centres, when not on the cell's middle
MARK_X = {
    ("A", "ogonek"): lambda d: d.Cr - 4, ("a", "ogonek"): lambda d: d.r,
    ("E", "ogonek"): lambda d: d.Cr - 30, ("e", "ogonek"): lambda d: 372,
    ("I", "ogonek"): lambda d: 372, ("i", "ogonek"): lambda d: 392,
    ("U", "ogonek"): lambda d: 352, ("u", "ogonek"): lambda d: d.r,
    ("K", "commabelow"): lambda d: d.Cl, ("k", "commabelow"): lambda d: d.l,
    ("L", "commabelow"): lambda d: d.Cl + 10, ("l", "commabelow"): lambda d: 340,
    ("t", "cedilla"): lambda d: 362, ("t", "commabelow"): lambda d: 362,
    ("r", "commabelow"): lambda d: 290,
    ("h", None): lambda d: 172, ("l", None): lambda d: 284, ("dotlessi", None): lambda d: 300,
    ("y", "dotbelow"): lambda d: 410, ("Y", "dotbelow"): lambda d: 300,
    ("d", "caronalt"): lambda d: d.r + 32, ("l", "caronalt"): lambda d: 408,
    ("t", "caronalt"): lambda d: 372, ("L", "caronalt"): lambda d: 300,
    (U_(0x3B9), None): lambda d: 284,
}
CAP_BASES = {"AE", "Oslash", "Ohorn", "Uhorn", "Omega", U_(0x418), U_(0x423)}
ASC_BASES = {"h", "l", "k", "b"}


def base_case(base):
    if base in CAP_BASES or (base[:1].isupper() and not base.startswith("uni")):
        return "upper"
    return "asc" if base in ASC_BASES else "lower"


def comp(base, kind):
    def fn(g, d):
        st = len(g.items)
        REG[base](g, d)
        if kind == "caronalt" and base == "d":       # make room for the apostrophe
            g.xform(lambda x, y: (x - 38, y), st)
        f = MARK_X.get((base, kind)) or MARK_X.get((base, None))
        cx = f(d) if f else 300
        if kind == "caronalt" and base == "d":
            cx -= 38
        if kind == "tonoscap":                       # Greek capitals: tonos to the left
            g.xform(lambda x, y: (150 + (x - 40) * 0.8, y), st)
            n0 = len(g.items)
            g.line((62, CAP - 130), (108, CAP + 34))
            keep_clear(g, n0, d.sw * 0.25 + 16, -1, 0, step=2)
            return
        n0 = len(g.items)
        mark(g, d, kind, cx, base_case(base))
        # every mark keeps clear of its letter: placed by numbers alone, heavy pens ran
        # them into it (ľ Ľ ĺ ť) or within a hairline of it
        if kind == "caronalt":
            keep_clear(g, n0, d.sw * 0.3 + 12, 1, 0, step=2)
        elif kind in ABOVE:
            keep_clear(g, n0, d.sw * 0.2 + 12, 0, 1, step=2)
    return fn


ABOVE = {"grave", "acute", "circumflex", "caron", "dieresis", "ring", "tilde", "macron", "breve",
         "dotaccent", "hungarumlaut", "hookabove", "tonos", "dialytikatonos"}


# ------------------------------------------------- Latin special letters ---
also("Eth", 0x110)


@glyph("dcroat", 0x111)
def dcroat(g, d):
    st = len(g.items)
    d_(g, d)
    g.xform(lambda x, y: (x - 20, y), st)
    g.line((d.r - 170, 632), (d.r + 50, 632))


@glyph("Hbar", 0x126)
def Hbar(g, d):
    H(g, d); g.line((d.Cl - 46, CAP * 0.78), (d.Cr + 46, CAP * 0.78))


@glyph("hbar", 0x127, 0x45B)
def hbar(g, d):
    h(g, d); g.line((d.l - 62, 632), (d.l + 168, 632))


@glyph("Ldot", 0x13F)
def Ldot(g, d):
    L_(g, d); g.dot(d.Cr - 70, d.ccy, d.rd)


@glyph("ldot", 0x140)
def ldot(g, d):
    st = len(g.items)
    l(g, d)
    g.xform(lambda x, y: (x - 50, y), st)
    g.dot(470, XH * 0.62, d.rd)


@glyph("Lslash", 0x141)
def Lslash(g, d):
    L_(g, d); g.line((d.Cl - 54, CAP * 0.32), (d.Cl + 176, CAP * 0.58))


@glyph("lslash", 0x142)
def lslash(g, d):
    l(g, d); g.line((170, 300), (400, 478))


@glyph("Eng", 0x14A)
def Eng(g, d):
    g.line((d.Cl, d.B), (d.Cl, d.C))
    arch(g, d, d.Cl, d.Cr, bot=d.B + 60, top=d.C + d.o, rfac=0.5)
    g.pen().M(d.Cr, d.B + 60).L(d.Cr, d.B - 60).arc(d.Cr - 100, d.B - 60, 100, 110, 0, -1).L(d.Cr - 190, d.B - 170)


@glyph("eng", 0x14B)
def eng(g, d):
    g.line((d.l, d.X), (d.l, d.B))
    arch(g, d, d.l, d.r, bot=d.B + 40)
    rj, rjx = 125, 130
    g.pen().M(d.r, d.B + 40).L(d.r, d.Dn + rj).arc(d.r - rjx, d.Dn + rj, rjx, rj, 0, -1).L(d.r - rjx - 60, d.Dn)


@glyph("kgreenlandic", 0x138, 0x43A, 0x3BA)
def kgreenlandic(g, d):
    g.line((d.l, d.X), (d.l, d.B))
    yk = d.B + (d.X - d.B) * 0.40
    g.line((d.r, d.X), (d.l, yk))
    f = 0.44
    g.line((d.l + f * (d.r - d.l), yk + f * (d.X - yk)), (d.r + 8, d.B))


@glyph("IJ", 0x132)
def IJ(g, d):
    xi = d.Cl - 10 - 0.4 * max(0, d.sw - 84)
    g.line((xi, d.C), (xi, d.B))
    rx = (d.Cr - 250) / 2
    ry = (d.C - d.B) * 0.30
    cy = d.B - d.o + ry
    g.pen().M(d.Cr, d.C).L(d.Cr, cy).arc(d.Cr - rx, cy, rx, ry, 0, -1.8 + 0.25 * min(1, max(0, (d.sw - 84) / 42)))


@glyph("ij", 0x133)
def ij(g, d):
    g.line((165, d.X), (165, d.B)); g.dot(165, d.idot, d.rd)
    rj, rjx = 115, 105
    g.pen().M(430, d.X).L(430, d.Dn + rj).arc(430 - rjx, d.Dn + rj, rjx, rj, 0, -1).L(250, d.Dn)
    g.dot(430, d.idot, d.rd)


@glyph("napostrophe", 0x149)
def napostrophe(g, d):
    st = len(g.items)
    n(g, d)
    g.xform(lambda x, y: (232 + (x - d.l) * 0.78, y), st)
    st = len(g.items)
    comma_sk(g, d, 120, ASC - 2 * d.rd)
    g.xform(lambda x, y: (120 + (x - 120) * 0.85, ASC + (y - ASC) * 0.85), st)


@glyph("longs", 0x17F)
def longs(g, d):
    fs, rf = 262, 125
    g.pen().M(fs, d.B).L(fs, d.A - rf).arc(fs + rf, d.A - rf, rf, rf, 2, 1).L(d.r + 20, d.A)


@glyph("Tbar", 0x166)
def Tbar(g, d):
    T(g, d); g.line((170, CAP * 0.48), (430, CAP * 0.48))


@glyph("tbar", 0x167)
def tbar(g, d):
    t(g, d); g.line((150, 282), (350, 282))


@glyph(uname(0x18F), 0x18F, 0x4D8)
def Schwa(g, d):
    rx = (d.Or - d.Ol) / 2
    st = len(g.items)
    g.pen().M(d.Ol, d.ccy).L(d.Or, d.ccy).arc(300, d.ccy, rx, d.cry, 0, 3.6)
    g.xform(lambda x, y: (600 - x, 2 * d.ccy - y), st)


@glyph(uname(0x259), 0x259, 0x4D9)
def schwa(g, d):
    st = len(g.items)
    e(g, d)
    g.xform(lambda x, y: (600 - x, 2 * d.cy - y), st)


@glyph("Ohorn", 0x1A0)
def Ohorn(g, d):
    st = len(g.items)
    O(g, d)
    g.xform(lambda x, y: (d.Ol + (x - d.Ol) * 0.88, y), st)
    rx = (d.Or - d.Ol) / 2 * 0.88
    p = pt(d.Ol + rx, d.ccy, rx, d.cry, 0.42)
    horn_at(g, d, p[0] - 8, p[1])


@glyph("ohorn", 0x1A1)
def ohorn(g, d):
    st = len(g.items)
    o(g, d)
    g.xform(lambda x, y: (d.rl + (x - d.rl) * 0.88, y), st)
    rx = (d.rr - d.rl) / 2 * 0.88
    p = pt(d.rl + rx, d.cy, rx, d.ry, 0.42)
    horn_at(g, d, p[0] - 8, p[1])


@glyph("Uhorn", 0x1AF)
def Uhorn(g, d):
    st = len(g.items)
    U(g, d)
    g.xform(lambda x, y: (d.Cl + (x - d.Cl) * 0.92, y), st)
    horn_at(g, d, d.Cl + (d.Cr - d.Cl) * 0.92, d.C - 60)


@glyph("uhorn", 0x1B0)
def uhorn(g, d):
    st = len(g.items)
    u(g, d)
    g.xform(lambda x, y: (d.l + (x - d.l) * 0.92, y), st)
    horn_at(g, d, d.l + (d.r - d.l) * 0.92, d.X - 50)


@glyph(uname(0x1E9E), 0x1E9E)
def Germandbls(g, d):
    ym = d.B + (d.C - d.B) * 0.56
    xd = d.Cl + 150
    g.line((d.Cl, d.B), (d.Cl, d.C), (d.Cr - 10, d.C), (xd, ym))
    ry = (ym - d.B) / 2 + d.o / 2
    rx = min(ry * 1.15, d.Cr + 5 - xd - 6)      # keep a short flat: a zero-length one breaks the VF
    xb = d.Cr + 5 - rx
    g.pen().M(xd, ym).L(xb, ym).arc(xb, ym - ry, rx, ry, 1, -1).L(d.Cl, ym - 2 * ry)


# ---------------------------------------------------------------- Greek ---
@glyph("Delta", 0x394, 0x2206)
def Delta(g, d):
    g.pen().M(d.Ol, d.B).L(300, d.C).L(d.Or, d.B).Z()


@glyph(U_(0x398), 0x398)
def Theta(g, d):
    O(g, d); g.line((d.Cl + 70, d.ccy), (d.Cr - 70, d.ccy))


@glyph(U_(0x39B), 0x39B)
def Lambda(g, d):
    g.line((d.Ol - 4, d.B), (300, d.C), (d.Or + 4, d.B))


@glyph(U_(0x39E), 0x39E)
def Xi(g, d):
    g.line((d.Cl, d.C), (d.Cr, d.C)); g.line((d.Cl + 50, d.ccy), (d.Cr - 50, d.ccy))
    g.line((d.Cl, d.B), (d.Cr, d.B))


@glyph(U_(0x3A3), 0x3A3)
def Sigma(g, d):
    g.line((d.Cr, d.C), (d.Cl, d.C), (285, d.ccy), (d.Cl, d.B), (d.Cr, d.B))


@glyph(U_(0x3A8), 0x3A8)
def Psi(g, d):
    ry = (d.C - d.B) * 0.32
    cy = d.B + (d.C - d.B) * 0.30 + ry
    g.pen().M(d.Ol, d.C).L(d.Ol, cy).arc(300, cy, (d.Or - d.Ol) / 2, ry, 2, 4).L(d.Or, d.C)
    g.line((300, d.C), (300, d.B))


@glyph("Omega", 0x3A9, 0x2126)
def Omega(g, d):
    rx = (d.Or - d.Ol) / 2
    cy = d.ccy + 36
    ry = d.C + d.o - cy
    p0, p1 = pt(300, cy, rx, ry, 2.7), pt(300, cy, rx, ry, -0.7)
    g.pen().M(d.Cl - 30, d.B).L(p0[0] + 30, d.B).L(*p0).arc(300, cy, rx, ry, 2.7, -0.7).L(p1[0] - 30, d.B).L(d.Cr + 30, d.B)


@glyph(U_(0x3B1), 0x3B1)
def alpha(g, d):
    bowl_o(g, d, d.rl, d.r - 6)
    g.pen().M(d.r, d.X + 10).L(d.r, d.B + 80).C(d.r, d.B + 16, d.r + 20, d.B, d.r + 56, d.B)


@glyph(U_(0x3B2), 0x3B2)
def beta(g, d):
    ym = 470
    rxu = (d.r - 30 - d.l) / 2
    cyu, ryu = (d.A + ym) / 2, (d.A - ym) / 2
    g.pen().M(d.l, d.Dn).L(d.l, cyu).arc(d.l + rxu, cyu, rxu, ryu, 2, -1).L(d.l + 60, ym)
    ryl = (ym - d.B) / 2 + d.o / 2
    rxl = min(ryl * 1.15, d.rr - d.l - 60)
    xl = d.rr - rxl
    g.pen().M(d.l + 60, ym).L(xl, ym).arc(xl, ym - ryl, rxl, ryl, 1, -1).L(d.l + 20, d.B)


@glyph(U_(0x3B3), 0x3B3)
def gamma(g, d):
    g.line((d.rl - 6, d.X), (300, d.B + 30), (d.rr + 6, d.X)); g.line((300, d.B + 30), (300, d.Dn))


@glyph(U_(0x3B4), 0x3B4)
def delta(g, d):
    bowl_o(g, d)
    g.pen().M(262, d.X + d.o - 4).C(150, d.X + 90, 168, d.A, 300, d.A).L(d.rr - 30, d.A)


@glyph(U_(0x3B5), 0x3B5)
def epsilon(g, d):
    ym = d.B + (d.X - d.B) * 0.55
    rx = (d.rr - d.rl) / 2
    ryu = (d.X + d.o - ym) / 2
    g.pen().arc(310, ym + ryu, rx - 22, ryu, 0.42, 3).L(360, ym)
    ryl = (ym - (d.B - d.o)) / 2
    g.pen().M(360, ym).L(300, ym).arc(300, ym - ryl, rx, ryl, 1, 3.6)


@glyph(U_(0x3B6), 0x3B6)
def zeta(g, d):
    g.line((d.rl + 40, d.A), (d.rr, d.A))
    g.pen().M(d.rr, d.A).C(d.rl - 10, d.X + 40, d.rl - 40, d.B + 40, 300, d.B + 6).C(d.rr + 10, d.B - 26, d.rr, d.Dn + 50, 370, d.Dn)


@glyph(U_(0x3B7), 0x3B7)
def eta(g, d):
    g.line((d.l, d.X), (d.l, d.B)); arch(g, d, d.l, d.r, bot=d.Dn)


@glyph(U_(0x3B8), 0x3B8)
def theta(g, d):
    mid = (d.A + d.B) / 2
    g.ell(300, mid, (d.rr - d.rl) / 2 - 10, (d.A - d.B) / 2 + d.o)
    g.line((d.rl + 6, mid), (d.rr - 6, mid))


@glyph(U_(0x3B9), 0x3B9)
def iota(g, d):
    sx, rl = 270, 112
    g.pen().M(sx, d.X).L(sx, d.B + rl).arc(sx + rl, d.B + rl, rl, rl, 2, 3).L(d.r + 10, d.B)


@glyph(U_(0x3BB), 0x3BB)
def lambda_(g, d):
    p0, p1 = (d.l - 20, d.A), (d.r + 20, d.B)
    g.line(p0, p1)
    m = (p0[0] + (p1[0] - p0[0]) * 0.52, p0[1] + (p1[1] - p0[1]) * 0.52)
    g.line(m, (d.l - 16, d.B))


@glyph(U_(0x3BE), 0x3BE)
def xi(g, d):
    g.line((d.rl + 40, d.A), (d.rr, d.A))
    ym = d.B + (d.A - d.B) * 0.52
    ryu = (d.A - 40 - ym) / 2
    ryl = (ym - d.B) / 2
    rxl = (d.rr - d.rl) / 2
    g.pen().arc(320, ym + ryu, 118, ryu, 1, 3).L(345, ym)
    (g.pen().M(345, ym).L(300, ym).arc(300, ym - ryl, rxl, ryl, 1, 3)
     .C(d.rr + 10, d.B - d.o - 30, d.rr, d.Dn + 50, 370, d.Dn))


@glyph("pi", 0x3C0)
def pi(g, d):
    g.line((d.l - 44, d.X), (d.r + 44, d.X))
    g.line((200, d.X), (200, d.B)); g.line((410, d.X), (410, d.B))


@glyph(U_(0x3C1), 0x3C1)
def rho(g, d):
    bowl_o(g, d, d.l, d.rr); g.line((d.l, d.cy), (d.l, d.Dn))


@glyph(U_(0x3C2), 0x3C2)
def finalsigma(g, d):
    rx = (d.rr - d.rl) / 2
    g.pen().arc(300, d.cy, rx, d.ry, 0.40, 3).C(d.rr + 10, d.B - d.o - 20, d.rr, d.Dn + 50, 380, d.Dn)


@glyph(U_(0x3C3), 0x3C3)
def sigma(g, d):
    bowl_o(g, d, d.rl, d.rr - 34); g.line((290, d.X + d.o - 2), (d.rr + 30, d.X + d.o - 2))


@glyph(U_(0x3C4), 0x3C4)
def tau(g, d):
    g.line((d.l - 30, d.X), (d.r + 20, d.X))
    g.pen().M(296, d.X).L(296, d.B + 110).arc(406, d.B + 110, 110, 110, 2, 3).L(d.r + 20, d.B)


def upsilon_sk(g, d, x0, x1):
    bot = d.B - d.o
    rx = (x1 - x0) / 2
    ry = (d.X - bot) * 0.56
    cy = bot + ry
    g.pen().M(x0, d.X).L(x0, cy).arc((x0 + x1) / 2, cy, rx, ry, 2, 4).L(x1, d.X)


@glyph(U_(0x3C5), 0x3C5)
def upsilon(g, d):
    upsilon_sk(g, d, d.l, d.r)


@glyph(U_(0x3C6), 0x3C6)
def phi(g, d):
    g.ell(300, d.cy, (d.rr - d.rl) / 2 + 12, d.ry); g.line((300, d.X + 130), (300, d.Dn))


@glyph(U_(0x3C7), 0x3C7)
def chi(g, d):
    g.line((d.l - 10, d.X), (d.r + 10, d.Dn)); g.line((d.r + 10, d.X), (d.l - 10, d.Dn))


@glyph(U_(0x3C8), 0x3C8)
def psi(g, d):
    upsilon_sk(g, d, d.rl - 10, d.rr + 10); g.line((300, d.A), (300, d.Dn))


@glyph(U_(0x3C9), 0x3C9)
def omega(g, d):
    w = d.wm
    hb = w / 2
    X = XH - hb
    x0, x1 = 64 + hb, 536 - hb
    rx = (300 - x0) / 2
    ry = (X - hb) * 0.62
    cy = hb - d.o + ry
    g.pen(w).M(x0, X).L(x0, cy).arc(x0 + rx, cy, rx, ry, 2, 4).L(300, X * 0.56)
    g.pen(w).M(x1, X).L(x1, cy).arc(x1 - rx, cy, rx, ry, 4, 2).L(300, X * 0.56)


@glyph(U_(0x3CF), 0x3CF)
def Kai(g, d):
    K_(g, d); g.line((d.Cr + 8, d.B), (d.Cr - 40, d.B - 165))


@glyph(U_(0x3D7), 0x3D7)
def kai(g, d):
    kgreenlandic(g, d); g.line((d.r + 8, d.B), (d.r - 40, d.B - 165))


@glyph(U_(0x374), 0x374, 0x2B9)
def numeralsign(g, d):
    g.line((334, d.C + 14), (282, d.C - 156))


@glyph(U_(0x375), 0x375)
def lownumeralsign(g, d):
    g.line((334, -12), (282, -182))


also("A", 0x410, 0x391)
also("B", 0x412, 0x392)
also("E", 0x415, 0x395)
also("K", 0x41A, 0x39A)
also("M", 0x41C, 0x39C)
also("H", 0x41D, 0x397)
also("O", 0x41E, 0x39F)
also("P", 0x420, 0x3A1)
also("C", 0x421)
also("T", 0x422, 0x3A4)
also("X", 0x425, 0x3A7)
also("Z", 0x396)
also("I", 0x406, 0x399)
also("J", 0x408)
also("N", 0x39D)
also("Y", 0x4AE, 0x3A5)
also("a", 0x430)
also("e", 0x435)
also("o", 0x43E, 0x3BF)
also("p", 0x440)
also("c", 0x441)
also("y", 0x443)
also("x", 0x445)
also("i", 0x456)
also("j", 0x458)
also("h", 0x4BB)
also("v", 0x3BD)
also("mu", 0x3BC)
also("semicolon", 0x37E)
also("periodcentered", 0x387)
also("quoteleft", 0x2BB)
also("quoteright", 0x2BC)
also("macron", 0x2C9)
also(uname(0xCB), 0x401)
also(uname(0xCF), 0x407, 0x3AA)
also(uname(0x178), 0x3AB)
also(uname(0xEB), 0x451)
also(uname(0xEF), 0x457)


# ------------------------------------------------------------- Cyrillic ---
@glyph(U_(0x411), 0x411)
def Be(g, d):
    ym = d.B + (d.C - d.B) * 0.56
    g.line((d.Cr - 6, d.C), (d.Cl, d.C), (d.Cl, d.B))
    bowl_r(g, d, d.Cl, ym, d.B, d.Cr + 6)


@glyph(U_(0x431), 0x431)
def be(g, d):
    bowl_o(g, d)
    g.pen().M(d.rl, d.cy).L(d.rl, d.X - 20).C(d.rl, d.A - 70, 320, d.A - 28, d.rr + 10, d.A)


@glyph(U_(0x432), 0x432)
def ve(g, d):
    ym = d.B + (d.X - d.B) * 0.54
    g.line((d.l, d.X), (d.l, d.B))
    bowl_r(g, d, d.l, d.X, ym, d.r - 24); bowl_r(g, d, d.l, ym, d.B, d.r + 8)


def ghe(g, d, f):
    g.line((f.r + 4, f.T), (f.l, f.T), (f.l, f.B))


pair(U_(0x413), [0x413, 0x393], U_(0x433), [0x433], ghe)


def gheup(g, d, f):
    g.line((f.r + 4, f.T + (150 if f.cap else 130)), (f.r + 4, f.T), (f.l, f.T), (f.l, f.B))


pair(U_(0x490), [0x490], U_(0x491), [0x491], gheup)


def ghestroke(g, d, f):
    ghe(g, d, f); g.line((f.l - 56, f.cy), (f.l + 176, f.cy))


pair(U_(0x492), [0x492], U_(0x493), [0x493], ghestroke)


def de(g, d, f):
    g.line((f.l - 44, f.tail), (f.l - 44, f.B), (f.r + 44, f.B), (f.r + 44, f.tail))
    g.line((f.l + 20, f.B), (f.l + 104, f.T), (f.r - 24, f.T), (f.r - 24, f.B))


pair(U_(0x414), [0x414], U_(0x434), [0x434], de)


def zhe(g, d, f):
    ym = f.cy
    g.line((300, f.T), (300, f.B))
    g.line((f.or_ + 6, f.T), (312, ym), (f.or_ + 12, f.B))
    g.line((f.ol - 6, f.T), (288, ym), (f.ol - 12, f.B))


pair(U_(0x416), [0x416], U_(0x436), [0x436], zhe)


def zhetail(g, d, f):
    zhe(g, d, f); tail_r(g, d, f.or_ + 12)


pair(U_(0x496), [0x496], U_(0x497), [0x497], zhetail)


def ze(g, d, f):
    st = len(g.items)
    three(g, d)
    g.xform(squash_to(f, d), st)


pair(U_(0x417), [0x417], U_(0x437), [0x437], ze)


def ii(g, d, f):
    g.line((f.l, f.T), (f.l, f.B), (f.r, f.T), (f.r, f.B))


pair(U_(0x418), [0x418], U_(0x438), [0x438], ii)


def el(g, d, f):
    g.line((f.l - 24, f.B), (f.l + 96, f.T), (f.r, f.T), (f.r, f.B))


pair(U_(0x41B), [0x41B], U_(0x43B), [0x43B], el)


def pe(g, d, f):
    g.line((f.l, f.B), (f.l, f.T), (f.r, f.T), (f.r, f.B))


pair(U_(0x41F), [0x41F, 0x3A0], U_(0x43F), [0x43F], pe)


@glyph(U_(0x423), 0x423)
def Ucyr(g, d):
    p0, p1 = (d.Or + 4, d.C), (d.Cl + 50, d.B)
    g.line(p0, p1)
    t = 0.60
    g.line((d.Ol - 4, d.C), (p0[0] + (p1[0] - p0[0]) * t, p0[1] + (p1[1] - p0[1]) * t))


@glyph(U_(0x424), 0x424, 0x3A6)
def Ef(g, d):
    g.ell(300, d.ccy, (d.Or - d.Ol) / 2, 168); g.line((300, d.C), (300, d.B))


@glyph(U_(0x444), 0x444)
def ef(g, d):
    g.ell(300, d.cy, (d.rr - d.rl) / 2 + 16, d.ry); g.line((300, d.A), (300, d.Dn))


def tse(g, d, f):
    g.line((f.l, f.T), (f.l, f.B), (f.r + 44, f.B), (f.r + 44, f.tail))
    g.line((f.r - 22, f.T), (f.r - 22, f.B))


pair(U_(0x426), [0x426], U_(0x446), [0x446], tse)


def che(g, d, f):
    ry = (f.T - f.B) * 0.20
    cy = f.B + (f.T - f.B) * 0.40 + ry
    g.pen().M(f.l, f.T).L(f.l, cy).arc(f.l + 90, cy, 90, ry, 2, 3).L(f.r, cy - ry)
    g.line((f.r, f.T), (f.r, f.B))


pair(U_(0x427), [0x427], U_(0x447), [0x447], che)


def chetail(g, d, f):
    che(g, d, f); tail_r(g, d, f.r)


pair(U_(0x4B6), [0x4B6], U_(0x4B7), [0x4B7], chetail)


def sha(g, d, f, tail=False):
    w = d.wm
    hb = w / 2
    T_ = f.T + d.h - hb
    x0, x2 = (54 + hb, 492 - hb) if tail else (64 + hb, 536 - hb)
    x1 = (x0 + x2) / 2
    if tail:
        g.line((x0, T_), (x0, hb), (556 - hb, hb), (556 - hb, f.tail), w=w)
    else:
        g.line((x0, T_), (x0, hb), (x2, hb), w=w)
    g.line((x2, T_), (x2, hb), w=w); g.line((x1, T_), (x1, hb), w=w)


pair(U_(0x428), [0x428], U_(0x448), [0x448], sha)
pair(U_(0x429), [0x429], U_(0x449), [0x449], lambda g, d, f: sha(g, d, f, True))


def soft(g, d, f, x0=None, xr=None):
    x0 = f.l + 14 if x0 is None else x0
    xr = f.r + 8 if xr is None else xr
    ym = f.B + (f.T - f.B) * (0.56 if f.cap else 0.60)
    g.line((x0, f.T), (x0, f.B)); bowl_r(g, d, x0, ym, f.B, xr)


pair(U_(0x42C), [0x42C], U_(0x44C), [0x44C], soft)


def hard(g, d, f):
    x0 = f.l + 66
    g.line((f.l - 54, f.T), (x0, f.T)); soft(g, d, f, x0, f.r + 34)


pair(U_(0x42A), [0x42A], U_(0x44A), [0x44A], hard)


def yeru(g, d, f):
    w = d.wm
    soft(g, d, f, 58 + w / 2, 382)
    g.line((548 - w / 2, f.T), (548 - w / 2, f.B))


pair(U_(0x42B), [0x42B], U_(0x44B), [0x44B], yeru)


def ereversed(g, d, f):
    rx = (f.or_ - f.ol) / 2
    st = len(g.items)
    g.pen().arc(300, f.cy, rx, f.ry, 0.40, 3.60)
    g.xform(lambda x, y: (600 - x, y), st)
    g.line((300 - rx * 0.30, f.cy), (f.or_, f.cy))


pair(U_(0x42D), [0x42D], U_(0x44D), [0x44D], ereversed)


def ie_ukr(g, d, f):
    rx = (f.or_ - f.ol) / 2
    g.pen().arc(300, f.cy, rx, f.ry, 0.40, 3.60)
    g.line((f.ol, f.cy), (300 + rx * 0.30, f.cy))


pair(U_(0x404), [0x404], U_(0x454), [0x454], ie_ukr)


def thin_frame(d, f, w):
    """Top and bottom centre lines for a stroke of width w (three-part letters
    use the lighter m stroke), and the bowl's centre and radius between them."""
    top, bot = f.T + d.h - w / 2, w / 2
    return top, bot, (top + bot) / 2, (top - bot) / 2 + d.o


def yu(g, d, f):
    w = d.wm
    top, bot, cy, ry = thin_frame(d, f, w)
    x0 = 56 + w / 2
    g.line((x0, top), (x0, bot), w=w); g.line((x0, cy), (236, cy), w=w)
    g.ell(392, cy, 544 - w / 2 - 392, ry, w=w)


pair(U_(0x42E), [0x42E], U_(0x44E), [0x44E], yu)


def ya(g, d, f):
    st = len(g.items)
    R(g, d)
    g.xform(lambda x, y: (600 - x, d.B + (y - d.B) * (f.T - d.B) / (d.C - d.B)), st)


pair(U_(0x42F), [0x42F], U_(0x44F), [0x44F], ya)


def dje_arch(g, d, f, x0, hook):
    top = f.B + (f.T - f.B) * 0.66
    rx = (f.r - x0) / 2
    ry = (top - f.B) * 0.5
    cy = top - ry
    p = g.pen().arc(x0 + rx, cy, rx, ry, 2, 0)
    if hook:
        p.L(f.r, d.B - 40).arc(f.r - 100, d.B - 40, 100, 120, 0, -1).L(f.r - 160, d.B - 160)
    else:
        p.L(f.r, f.B)


@glyph(U_(0x402), 0x402)
def Dje(g, d):
    x0 = 200
    g.line((d.Cl - 40, d.C), (400, d.C)); g.line((x0, d.C), (x0, d.B))
    dje_arch(g, d, Fr(d, True), x0, True)


@glyph(U_(0x40B), 0x40B)
def Tshe(g, d):
    x0 = 200
    g.line((d.Cl - 40, d.C), (400, d.C)); g.line((x0, d.C), (x0, d.B))
    dje_arch(g, d, Fr(d, True), x0, False)


@glyph(U_(0x452), 0x452)
def dje(g, d):
    g.line((d.l, d.A), (d.l, d.B)); g.line((d.l - 62, 632), (d.l + 168, 632))
    arch(g, d, d.l, d.r, bot=d.B + 40)
    rj, rjx = 125, 130
    g.pen().M(d.r, d.B + 40).L(d.r, d.Dn + rj).arc(d.r - rjx, d.Dn + rj, rjx, rj, 0, -1).L(d.r - rjx - 60, d.Dn)


def lje(g, d, f):
    w = d.wm
    top, bot, _, _ = thin_frame(d, f, w)
    xs = 292
    g.line((44 + w / 2, bot), (118, top), (xs, top), (xs, bot), w=w)
    ym = bot + (top - bot) * 0.56
    g.pen(w).M(xs, ym).L(410, ym).arc(410, (ym + bot) / 2, 552 - w / 2 - 410, (ym - bot) / 2, 1, -1).L(xs, bot)


pair(U_(0x409), [0x409], U_(0x459), [0x459], lje)


def nje(g, d, f):
    w = d.wm
    top, bot, _, _ = thin_frame(d, f, w)
    x0, xs = 56 + w / 2, 292
    ym = bot + (top - bot) * 0.56
    g.line((x0, top), (x0, bot), w=w); g.line((xs, top), (xs, bot), w=w); g.line((x0, ym), (xs, ym), w=w)
    g.pen(w).M(xs, ym).L(410, ym).arc(410, (ym + bot) / 2, 552 - w / 2 - 410, (ym - bot) / 2, 1, -1).L(xs, bot)


pair(U_(0x40A), [0x40A], U_(0x45A), [0x45A], nje)


def dzhe(g, d, f):
    g.line((f.l, f.T), (f.l, f.B), (f.r, f.B), (f.r, f.T)); g.line((300, f.B), (300, f.tail))


pair(U_(0x40F), [0x40F], U_(0x45F), [0x45F], dzhe)


def ka_tail(g, d, f):
    if f.cap:
        K_(g, d)
    else:
        kgreenlandic(g, d)
    tail_r(g, d, f.r + 8)


pair(U_(0x49A), [0x49A], U_(0x49B), [0x49B], ka_tail)


def en(g, d, f):
    g.line((f.l, f.T), (f.l, f.B)); g.line((f.r, f.T), (f.r, f.B)); g.line((f.l, f.cy), (f.r, f.cy))


register(U_(0x43D), 0x43D, lambda g, d: en(g, d, Fr(d, False)))


def en_tail(g, d, f):
    g.line((f.l, f.T), (f.l, f.B)); g.line((f.l, f.cy), (f.r - 20, f.cy))
    g.line((f.r - 20, f.T), (f.r - 20, f.B), (f.r + 44, f.B), (f.r + 44, f.tail))


pair(U_(0x4A2), [0x4A2], U_(0x4A3), [0x4A3], en_tail)


def ha_tail(g, d, f):
    g.line((f.l, f.T), (f.r - 10, f.B)); g.line((f.r - 10, f.T), (f.l, f.B))
    g.line((f.r - 10, f.B), (f.r + 44, f.B), (f.r + 44, f.tail))


pair(U_(0x4B2), [0x4B2], U_(0x4B3), [0x4B3], ha_tail)


@glyph(U_(0x43C), 0x43C)
def em(g, d):
    x0, x1 = d.l - 34, d.r + 34
    g.line((x0, d.B), (x0, d.X), (300, d.B + (d.X - d.B) * 0.30), (x1, d.X), (x1, d.B))


@glyph(U_(0x442), 0x442)
def te(g, d):
    g.line((d.l - 34, d.X), (d.r + 34, d.X)); g.line((300, d.X), (300, d.B))


@glyph(U_(0x4AF), 0x4AF)
def ustraight(g, d):
    g.line((d.rl - 6, d.X), (300, d.B), (d.rr + 6, d.X)); g.line((300, d.B), (300, d.Dn))


@glyph(U_(0x4B0), 0x4B0)
def Ustraightbar(g, d):
    Y(g, d); g.line((176, CAP * 0.30), (424, CAP * 0.30))


@glyph(U_(0x4B1), 0x4B1)
def ustraightbar(g, d):
    ustraight(g, d); g.line((186, -78), (414, -78))


@glyph(U_(0x4BA), 0x4BA)
def Shha(g, d):
    g.line((d.Cl, d.C), (d.Cl, d.B)); arch(g, d, d.Cl, d.Cr, top=d.B + (d.C - d.B) * 0.64)


def obarred(g, d, f):
    g.ell(300, f.cy, (f.or_ - f.ol) / 2, f.ry); g.line((f.ol, f.cy), (f.or_, f.cy))


pair(U_(0x4E8), [0x4E8], U_(0x4E9), [0x4E9], obarred)


# ------------------------------------------------------- accented letters ---
_COMP = [
    ("A", [("macron", 0x100), ("breve", 0x102), ("ogonek", 0x104)]),
    ("C", [("acute", 0x106), ("caron", 0x10C), ("dotaccent", 0x10A), ("circumflex", 0x108)]),
    ("D", [("caron", 0x10E)]),
    ("E", [("macron", 0x112), ("dotaccent", 0x116), ("ogonek", 0x118), ("caron", 0x11A), ("breve", 0x114),
           ("tilde", 0x1EBC)]),
    ("G", [("breve", 0x11E), ("commabelow", 0x122), ("dotaccent", 0x120), ("circumflex", 0x11C)]),
    ("H", [("circumflex", 0x124)]),
    ("I", [("macron", 0x12A), ("ogonek", 0x12E), ("dotaccent", 0x130), ("tilde", 0x128), ("breve", 0x12C)]),
    ("J", [("circumflex", 0x134)]),
    ("K", [("commabelow", 0x136)]),
    ("L", [("acute", 0x139), ("commabelow", 0x13B), ("caronalt", 0x13D)]),
    ("N", [("acute", 0x143), ("commabelow", 0x145), ("caron", 0x147)]),
    ("O", [("macron", 0x14C), ("hungarumlaut", 0x150), ("breve", 0x14E)]),
    ("R", [("acute", 0x154), ("commabelow", 0x156), ("caron", 0x158)]),
    ("S", [("acute", 0x15A), ("cedilla", 0x15E), ("commabelow", 0x218), ("circumflex", 0x15C)]),
    ("T", [("cedilla", 0x162), ("caron", 0x164), ("commabelow", 0x21A)]),
    ("U", [("macron", 0x16A), ("ring", 0x16E), ("hungarumlaut", 0x170), ("ogonek", 0x172), ("tilde", 0x168),
           ("breve", 0x16C)]),
    ("W", [("circumflex", 0x174), ("grave", 0x1E80), ("acute", 0x1E82), ("dieresis", 0x1E84)]),
    ("Y", [("circumflex", 0x176), ("grave", 0x1EF2), ("tilde", 0x1EF8)]),
    ("Z", [("acute", 0x179), ("dotaccent", 0x17B)]),
    ("a", [("macron", 0x101), ("breve", 0x103), ("ogonek", 0x105)]),
    ("c", [("acute", 0x107), ("caron", 0x10D), ("dotaccent", 0x10B), ("circumflex", 0x109)]),
    ("d", [("caronalt", 0x10F)]),
    ("e", [("macron", 0x113), ("dotaccent", 0x117), ("ogonek", 0x119), ("caron", 0x11B), ("breve", 0x115),
           ("tilde", 0x1EBD)]),
    ("g", [("breve", 0x11F), ("commaabove", 0x123), ("dotaccent", 0x121), ("circumflex", 0x11D)]),
    ("h", [("circumflex", 0x125)]),
    ("dotlessi", [("macron", 0x12B), ("tilde", 0x129), ("breve", 0x12D)]),
    ("i", [("ogonek", 0x12F)]),
    ("uni0237", [("circumflex", 0x135)]),
    ("k", [("commabelow", 0x137)]),
    ("l", [("acute", 0x13A), ("commabelow", 0x13C), ("caronalt", 0x13E)]),
    ("n", [("acute", 0x144), ("commabelow", 0x146), ("caron", 0x148)]),
    ("o", [("macron", 0x14D), ("hungarumlaut", 0x151), ("breve", 0x14F)]),
    ("r", [("acute", 0x155), ("commabelow", 0x157), ("caron", 0x159)]),
    ("s", [("acute", 0x15B), ("cedilla", 0x15F), ("commabelow", 0x219), ("circumflex", 0x15D)]),
    ("t", [("cedilla", 0x163), ("caronalt", 0x165), ("commabelow", 0x21B)]),
    ("u", [("macron", 0x16B), ("ring", 0x16F), ("hungarumlaut", 0x171), ("ogonek", 0x173), ("tilde", 0x169),
           ("breve", 0x16D)]),
    ("w", [("circumflex", 0x175), ("grave", 0x1E81), ("acute", 0x1E83), ("dieresis", 0x1E85)]),
    ("y", [("circumflex", 0x177), ("grave", 0x1EF3), ("tilde", 0x1EF9)]),
    ("z", [("acute", 0x17A), ("dotaccent", 0x17C)]),
    ("AE", [("acute", 0x1FC)]), ("ae", [("acute", 0x1FD)]),
    ("Oslash", [("acute", 0x1FE)]), ("oslash", [("acute", 0x1FF)]),
    # Vietnamese
    ("A", [("dotbelow", 0x1EA0), ("hookabove", 0x1EA2), ("circumflex+acute", 0x1EA4), ("circumflex+grave", 0x1EA6),
           ("circumflex+hookabove", 0x1EA8), ("circumflex+tilde", 0x1EAA), ("circumflex+dotbelow", 0x1EAC),
           ("breve+acute", 0x1EAE), ("breve+grave", 0x1EB0), ("breve+hookabove", 0x1EB2), ("breve+tilde", 0x1EB4),
           ("breve+dotbelow", 0x1EB6)]),
    ("a", [("dotbelow", 0x1EA1), ("hookabove", 0x1EA3), ("circumflex+acute", 0x1EA5), ("circumflex+grave", 0x1EA7),
           ("circumflex+hookabove", 0x1EA9), ("circumflex+tilde", 0x1EAB), ("circumflex+dotbelow", 0x1EAD),
           ("breve+acute", 0x1EAF), ("breve+grave", 0x1EB1), ("breve+hookabove", 0x1EB3), ("breve+tilde", 0x1EB5),
           ("breve+dotbelow", 0x1EB7)]),
    ("E", [("dotbelow", 0x1EB8), ("hookabove", 0x1EBA), ("circumflex+acute", 0x1EBE), ("circumflex+grave", 0x1EC0),
           ("circumflex+hookabove", 0x1EC2), ("circumflex+tilde", 0x1EC4), ("circumflex+dotbelow", 0x1EC6)]),
    ("e", [("dotbelow", 0x1EB9), ("hookabove", 0x1EBB), ("circumflex+acute", 0x1EBF), ("circumflex+grave", 0x1EC1),
           ("circumflex+hookabove", 0x1EC3), ("circumflex+tilde", 0x1EC5), ("circumflex+dotbelow", 0x1EC7)]),
    ("I", [("hookabove", 0x1EC8), ("dotbelow", 0x1ECA)]),
    ("dotlessi", [("hookabove", 0x1EC9)]), ("i", [("dotbelow", 0x1ECB)]),
    ("O", [("dotbelow", 0x1ECC), ("hookabove", 0x1ECE), ("circumflex+acute", 0x1ED0), ("circumflex+grave", 0x1ED2),
           ("circumflex+hookabove", 0x1ED4), ("circumflex+tilde", 0x1ED6), ("circumflex+dotbelow", 0x1ED8)]),
    ("o", [("dotbelow", 0x1ECD), ("hookabove", 0x1ECF), ("circumflex+acute", 0x1ED1), ("circumflex+grave", 0x1ED3),
           ("circumflex+hookabove", 0x1ED5), ("circumflex+tilde", 0x1ED7), ("circumflex+dotbelow", 0x1ED9)]),
    ("Ohorn", [("acute", 0x1EDA), ("grave", 0x1EDC), ("hookabove", 0x1EDE), ("tilde", 0x1EE0), ("dotbelow", 0x1EE2)]),
    ("ohorn", [("acute", 0x1EDB), ("grave", 0x1EDD), ("hookabove", 0x1EDF), ("tilde", 0x1EE1), ("dotbelow", 0x1EE3)]),
    ("U", [("dotbelow", 0x1EE4), ("hookabove", 0x1EE6)]), ("u", [("dotbelow", 0x1EE5), ("hookabove", 0x1EE7)]),
    ("Uhorn", [("acute", 0x1EE8), ("grave", 0x1EEA), ("hookabove", 0x1EEC), ("tilde", 0x1EEE), ("dotbelow", 0x1EF0)]),
    ("uhorn", [("acute", 0x1EE9), ("grave", 0x1EEB), ("hookabove", 0x1EED), ("tilde", 0x1EEF), ("dotbelow", 0x1EF1)]),
    ("Y", [("dotbelow", 0x1EF4), ("hookabove", 0x1EF6)]), ("y", [("dotbelow", 0x1EF5), ("hookabove", 0x1EF7)]),
    # Cyrillic
    (U_(0x418), [("breve", 0x419), ("macron", 0x4E2)]), (U_(0x438), [("breve", 0x439), ("macron", 0x4E3)]),
    (U_(0x423), [("breve", 0x40E), ("macron", 0x4EE)]), ("y", [("breve", 0x45E), ("macron", 0x4EF)]),
    # Greek
    ("A", [("tonoscap", 0x386)]), ("E", [("tonoscap", 0x388)]), ("H", [("tonoscap", 0x389)]),
    ("I", [("tonoscap", 0x38A)]), ("O", [("tonoscap", 0x38C)]), ("Y", [("tonoscap", 0x38E)]),
    ("Omega", [("tonoscap", 0x38F)]),
    (U_(0x3B1), [("tonos", 0x3AC)]), (U_(0x3B5), [("tonos", 0x3AD)]), (U_(0x3B7), [("tonos", 0x3AE)]),
    (U_(0x3B9), [("tonos", 0x3AF), ("dieresis", 0x3CA), ("dialytikatonos", 0x390)]),
    ("o", [("tonos", 0x3CC)]),
    (U_(0x3C5), [("tonos", 0x3CD), ("dieresis", 0x3CB), ("dialytikatonos", 0x3B0)]),
    (U_(0x3C9), [("tonos", 0x3CE)]),
]
for _base, _accs in _COMP:
    for _kind, _u in _accs:
        register(uname(_u), _u, comp(_base, _kind))


# spacing and combining marks
def spacing_mark(kind):
    return lambda g, d: mark(g, d, kind)


for _nm, _u, _k in [("breve", 0x2D8, "breve"), ("dotaccent", 0x2D9, "dotaccent"), ("ogonek", 0x2DB, "ogonek"),
                    ("hungarumlaut", 0x2DD, "hungarumlaut"), (U_(0x384), 0x384, "tonos"),
                    (U_(0x385), 0x385, "dialytikatonos")]:
    register(_nm, _u, spacing_mark(_k))


def combining(kind):
    """Zero-width mark that sits over the preceding cell."""
    def fn(g, d):
        st = len(g.items)
        if kind == "horn":
            horn_at(g, d, -86, XH - 60)
        else:
            mark(g, d, kind)
            g.xform(lambda x, y: (x - ADV, y), st)
        g.adv = 0
    return fn


for _u, _k in [(0x300, "grave"), (0x301, "acute"), (0x302, "circumflex"), (0x303, "tilde"), (0x304, "macron"),
               (0x306, "breve"), (0x307, "dotaccent"), (0x308, "dieresis"), (0x309, "hookabove"), (0x30A, "ring"),
               (0x30B, "hungarumlaut"), (0x30C, "caron"), (0x312, "commaabove"), (0x31B, "horn"),
               (0x323, "dotbelow"), (0x326, "commabelow"), (0x327, "cedilla"), (0x328, "ogonek")]:
    register(uname(_u), _u, combining(_k))


# ------------------------------------------------------------ currencies ---
@glyph("colonmonetary", 0x20A1)
def colonmonetary(g, d):
    C(g, d)
    w = d.sw * 0.8
    g.line((232, d.B - 56), (318, d.C + 56), w=w); g.line((336, d.B - 56), (422, d.C + 56), w=w)


@glyph(U_(0x20A6), 0x20A6)
def naira(g, d):
    N(g, d)
    for f in (0.36, 0.64):
        g.line((d.Cl - 46, CAP * f), (d.Cr + 46, CAP * f), w=bar_w(d))
        nudge_off_holes(g, len(g.items) - 1, 0.3 * d.sw * d.sw, reach=90)


@glyph(U_(0x20A8), 0x20A8)
def rupeesign(g, d):
    st = len(g.items)
    R(g, d)
    g.xform(lambda x, y: (d.Cl - 30 + (x - d.Cl) * 0.56, y), st)
    st = len(g.items)
    s(g, d)
    g.xform(lambda x, y: (430 + (x - 300) * 0.5, y * 0.9), st)
    keep_clear(g, st, d.sw * 0.25 + 14, 1, 0, step=2)
    fit_x(g, 50, 560)


@glyph(U_(0x20A9), 0x20A9)
def won(g, d):
    W(g, d)
    for f in (0.36, 0.60):
        g.line((30 + d.h, CAP * f), (570 - d.h, CAP * f), w=bar_w(d))
        nudge_off_holes(g, len(g.items) - 1, 0.3 * d.sw * d.sw, reach=90)


@glyph(U_(0x20AA), 0x20AA)
def sheqel(g, d):
    x0, x3 = 70 + d.h, 530 - d.h
    g.line((x0, d.B), (x0, d.C), (330, d.C), (408, d.C - 40), (408, d.B + 250))
    g.line((x3, d.C), (x3, d.B), (270, d.B), (192, d.B + 40), (192, d.C - 250))


@glyph("dong", 0x20AB)
def dong(g, d):
    st = len(g.items)
    dcroat(g, d)
    g.xform(lambda x, y: (300 + (x - 300) * 0.86, 90 + y * 0.84), st)
    g.line((d.rl + 10, -60), (d.r + 10, -60))


@glyph(U_(0x20AD), 0x20AD)
def kip(g, d):
    K_(g, d); g.line((d.Cl - 50, d.ccy + 24), (d.Cr - 20, d.ccy + 24), w=bar_w(d))
    nudge_off_holes(g, len(g.items) - 1, 0.3 * d.sw * d.sw, reach=90)


@glyph(U_(0x20AE), 0x20AE)
def tugrik(g, d):
    T(g, d)
    g.line((196, 236), (404, 330), w=d.sw * 0.8); g.line((196, 380), (404, 474), w=d.sw * 0.8)


@glyph(U_(0x20B1), 0x20B1)
def peso(g, d):
    P(g, d)
    for yy in (d.C - 120, d.C - 250):
        g.line((d.Cl - 50, yy), (d.Cr + 30, yy), w=bar_w(d))
        nudge_off_holes(g, len(g.items) - 1, 0.3 * d.sw * d.sw, reach=90)


@glyph(U_(0x20B2), 0x20B2)
def guarani(g, d):
    G_(g, d); g.line((300, d.C + 76), (300, d.B - 76))


@glyph(U_(0x20B4), 0x20B4)
def hryvnia(g, d):
    st = len(g.items)
    S(g, d)
    g.xform(lambda x, y: (600 - x, y), st)
    for f in (0.38, 0.62):
        g.line((d.Cl - 30, CAP * f), (d.Cr + 30, CAP * f), w=d.sw * 0.8)


@glyph(U_(0x20B5), 0x20B5)
def cedi(g, d):
    C(g, d); g.line((300, d.C + 76), (300, d.B - 76))


@glyph(U_(0x20B8), 0x20B8)
def tenge(g, d):
    g.line((d.Cl - 15, d.C), (d.Cr + 15, d.C)); g.line((d.Cl - 15, d.C - 150), (d.Cr + 15, d.C - 150))
    g.line((300, d.C - 150), (300, d.B))


@glyph(U_(0x20B9), 0x20B9)
def rupee(g, d):
    top2 = d.C - 168
    ym = CAP * 0.40
    g.line((d.Cl - 10, d.C), (d.Cr + 20, d.C)); g.line((d.Cl - 10, top2), (d.Cr + 20, top2))
    ry = (d.C - ym) / 2
    g.pen().M(d.Cl - 10, d.C).L(250, d.C).arc(250, d.C - ry, 140, ry, 1, -1).L(d.Cl, ym).L(d.Cr, d.B)


@glyph(U_(0x20BA), 0x20BA)
def lira(g, d):
    x0 = 220
    g.line((x0, d.C), (x0, d.B + 40))
    rx, ry = 240, 300
    g.pen().M(x0, d.B + 40).L(x0, d.B).L(300, d.B).arc(300, d.B - d.o + ry, rx, ry, 3, 4.28)
    w = d.sw * 0.8
    g.line((120, 292), (400, 394), w=w); g.line((120, 432), (400, 534), w=w)


@glyph(U_(0x20BC), 0x20BC)
def manat(g, d):
    rx = (d.Or - d.Ol) / 2
    ry = CAP * 0.40
    cy = d.B + CAP * 0.30
    g.pen().M(d.Ol, d.B).L(d.Ol, cy).arc(300, cy, rx, ry, 2, 0).L(d.Or, d.B)
    g.line((300, d.C), (300, d.B))


@glyph(U_(0x20BD), 0x20BD)
def ruble(g, d):
    P(g, d); g.line((d.Cl - 50, CAP * 0.22), (d.Cl + 230, CAP * 0.22))


@glyph(U_(0x20BE), 0x20BE)
def lari(g, d):
    # matches the Sans: bowl open at the upper right, left stem, two verticals
    rx = (d.Or - d.Ol) / 2
    ry = CAP * 0.25
    # the bowl stays clear of the base bar and the right vertical at every weight: gaps
    # that closed between masters left slits in the VF
    cy = d.B + d.sw + max(44, d.sw * 0.4 + 20) + ry
    g.pen().M(d.Ol, cy + 24 + 0.4 * (d.sw - 56)).L(d.Ol, cy).arc(300, cy, rx, ry, 2, 4.35 - 0.28 * (d.sw - 56) / 70)
    t = min(1, max(0, (d.sw - 84) / 42))      # lighter, inset verticals at Bold: they ran into the stem
    for x in (232 + 18 * t, 368 - 18 * t):
        g.line((x, d.C), (x, cy - ry * 0.25 + 0.6 * (d.sw - 56)), w=d.sw * (0.7 - 0.15 * t))
    g.line((d.Cl - 30, d.B), (d.Cr + 30, d.B))


@glyph(U_(0x20BF), 0x20BF)
def bitcoin(g, d):
    B(g, d)
    for xx in (236, 344):
        g.line((xx, d.C + 80), (xx, d.C)); g.line((xx, d.B), (xx, d.B - 80))


@glyph(U_(0xE3F), 0xE3F)
def baht(g, d):
    # clear of the stem at every weight: a gap that closes between masters leaves a slit in the VF
    x = max(262, d.Cl + d.sw * 1.3 + 14)
    B(g, d); g.line((x, d.C + 84), (x, d.B - 84))


# --------------------------------------------------------- symbols, maths ---
@glyph(U_(0x2016), 0x2016)
def dblverticalbar(g, d):
    g.line((216, d.A + 40), (216, d.Dn - 20)); g.line((384, d.A + 40), (384, d.Dn - 20))


@glyph("minute", 0x2032)
def minute(g, d):
    g.line((334, d.C + 14), (276, d.C - 196))


@glyph("second", 0x2033)
def second(g, d):
    g.line((258, d.C + 14), (200, d.C - 196)); g.line((418, d.C + 14), (360, d.C - 196))


@glyph("fraction", 0x2044)
def fractionslash(g, d):
    g.line((120, 40), (480, 660))


for _nm, _u in [("four", 0x2074), ("five", 0x2075), ("six", 0x2076), ("seven", 0x2077), ("eight", 0x2078),
                ("nine", 0x2079)]:
    register(U_(_u), _u, sup_digit(_nm))


def sub_digit(name):
    def fn(g, d):
        sc = 0.56
        build_into(g, d, name, lambda x, y: (300 + (x - 300) * sc, -132 + y * sc), fig_w(d, 0.72))
    return fn


for _i, _nm in enumerate(["one", "two", "three", "four", "five", "six", "seven", "eight", "nine"]):
    register(U_(0x2081 + _i), 0x2081 + _i, sub_digit(_nm))

register("onethird", 0x2153, fraction("one", "three"))
register("twothirds", 0x2154, fraction("two", "three"))


@glyph(U_(0x2113), 0x2113)
def litre(g, d):
    yb = d.B - d.o + 10
    (g.pen().M(160, 250).C(290, 330, 420, 480, 420, 600).C(420, 690, 380, d.A, 322, d.A)
     .C(262, d.A, 232, 690, 232, 600).L(232, 160).C(232, 50, 280, yb, 344, yb).C(402, yb, 440, 34, 470, 100))


@glyph(U_(0x2116), 0x2116)
def numero(g, d):
    st = len(g.items)
    N(g, d)
    g.xform(lambda x, y: (d.Cl - 30 + (x - d.Cl) * 0.66, y), st)
    w = fig_w(d, 0.72)
    n0 = len(g.items)
    g.ell(470, d.C - 128, 72, 104, w=w)
    yl = d.C - 316 - 0.6 * max(0, d.sw - 84)
    g.line((390, yl), (550, yl), w=w)
    keep_clear(g, n0, d.sw * 0.25 + 14, 1, 0, step=2)
    fit_x(g, 50, 560)


@glyph("estimated", 0x212E)
def estimated(g, d):
    cy = d.ccy
    rx = (d.Or - d.Ol) / 2
    ry = d.cry - 30
    g.pen().M(d.Ol, cy).L(d.Or, cy).arc(300, cy, rx, ry, 0, 3.62)


@glyph("arrowupdn", 0x2195)
def arrowupdn(g, d):
    g.line((300, 10), (300, 690))
    g.line((150, 540), (300, 690), (450, 540)); g.line((150, 160), (300, 10), (450, 160))


def diag_arrow(fx, fy):
    def fn(g, d):
        P0, P1 = (130, 180), (466, 516)
        H0, H1 = (266, 516), (466, 316)
        tr = lambda p: (600 - p[0] if fx else p[0], 700 - p[1] if fy else p[1])
        g.line(tr(P0), tr(P1)); g.line(tr(H0), tr(P1), tr(H1))
    return fn


register(U_(0x2197), 0x2197, diag_arrow(False, False))
register(U_(0x2196), 0x2196, diag_arrow(True, False))
register(U_(0x2198), 0x2198, diag_arrow(False, True))
register(U_(0x2199), 0x2199, diag_arrow(True, True))


@glyph("partialdiff", 0x2202)
def partialdiff(g, d):
    cy, ry = d.B + 215, 215 + d.o
    rx = (d.rr - d.rl) / 2
    g.ell(300, cy, rx, ry)
    g.pen().M(d.rr, cy).C(d.rr, cy + 330, 430, d.C + 10, 220, d.C - 20)


@glyph("emptyset", 0x2205)
def emptyset(g, d):
    g.ell(300, 350, 200, 200, k=KC); g.line((96, 86), (504, 614))


@glyph("product", 0x220F)
def product(g, d):
    g.line((d.Cl - 30, d.A + 10), (d.Cr + 30, d.A + 10))
    g.line((d.Cl, d.A + 10), (d.Cl, d.Dn + 30)); g.line((d.Cr, d.A + 10), (d.Cr, d.Dn + 30))


@glyph("summation", 0x2211)
def summation(g, d):
    mid = (d.A + d.Dn) / 2 + 10
    g.line((d.Cr + 10, d.A + 10), (d.Cl, d.A + 10), (280, mid), (d.Cl, d.Dn + 30), (d.Cr + 10, d.Dn + 30))


@glyph("minus", 0x2212)
def minus(g, d):
    g.line((125, d.MA), (475, d.MA))


@glyph("radical", 0x221A)
def radical(g, d):
    g.line((70, 330), (156, 356), (276, d.B), (420, d.A + 10), (560 - d.h, d.A + 10))


@glyph("infinity", 0x221E)
def infinity(g, d):
    w = d.sw * 0.86
    g.ell(186, d.MA, 106, 92, w=w); g.ell(414, d.MA, 106, 92, w=w)


@glyph("integral", 0x222B)
def integral(g, d):
    (g.pen().M(440, d.A).C(350, d.A + 16, 300, d.A - 50, 300, d.A - 160).L(300, d.Dn + 160)
     .C(300, d.Dn + 50, 250, d.Dn - 16, 160, d.Dn))


def tilde_line(g, d, yy):
    aa = 50
    (g.pen().M(120, yy - aa * 0.6).C(170, yy + aa * 1.4, 250, yy + aa * 1.4, 300, yy)
     .C(350, yy - aa * 1.4, 430, yy - aa * 1.4, 480, yy + aa * 0.6))


@glyph("approxequal", 0x2248)
def approxequal(g, d):
    o = 96 + 0.7 * max(0, d.sw - 100)
    tilde_line(g, d, d.MA + o); tilde_line(g, d, d.MA - o)


@glyph("notequal", 0x2260)
def notequal(g, d):
    equal(g, d); g.line((200, d.MA - 230), (400, d.MA + 230))


@glyph("lessequal", 0x2264)
def lessequal(g, d):
    gp = max(54, d.sw * 0.5 + 26) - 54
    g.line((465, d.MA + 250 + gp / 2), (135, d.MA + 80 + gp / 2), (465, d.MA - 90 + gp / 2))
    g.line((135, d.MA - 200 - gp / 2), (465, d.MA - 200 - gp / 2))


@glyph("greaterequal", 0x2265)
def greaterequal(g, d):
    gp = max(54, d.sw * 0.5 + 26) - 54
    g.line((135, d.MA + 250 + gp / 2), (465, d.MA + 80 + gp / 2), (135, d.MA - 90 + gp / 2))
    g.line((135, d.MA - 200 - gp / 2), (465, d.MA - 200 - gp / 2))


@glyph(U_(0x24B9), 0x24B9)
def circledD(g, d):
    w = d.sw * 0.7
    g.ell(300, 350, 250 - w / 2, 250 - w / 2, w=w, k=0.6)
    st = len(g.items); D_(g, d)
    g.xform(lambda x, y: (300 + (x - 300) * 0.48, 350 + (y - d.ccy) * 0.48), st, w)


# ---------------------------------------------------------------- shapes ---
def outline_poly(g, d, pts, w=None):
    """A shape drawn as its outline: the pen runs just inside the edge."""
    ins = inset_poly(pts, (w or d.sw) / 2)
    p = g.pen(w).M(*ins[0])
    for q in ins[1:]:
        p.L(*q)
    p.Z()


def tri_pts(cx, cy, hgt, direction, wf=0.88):
    w = hgt * wf
    x0 = cx - w * 0.45
    pts = [(x0, cy + hgt / 2), (x0, cy - hgt / 2), (x0 + w, cy)]
    rot = {"right": lambda p: p, "left": lambda p: (2 * cx - p[0], p[1]),
           "up": lambda p: (cx - (p[1] - cy), cy + (p[0] - cx)),
           "down": lambda p: (cx + (p[1] - cy), cy - (p[0] - cx))}[direction]
    pts = [rot(p) for p in pts]
    a = sum(p[0] * q[1] - q[0] * p[1] for p, q in zip(pts, pts[1:] + pts[:1]))
    return pts if a > 0 else pts[::-1]


for _u, _dir, _size, _white in [(0x25B3, "up", 470, True), (0x25B4, "up", 260, False), (0x25B5, "up", 260, True),
                                (0x25B7, "right", 500, True), (0x25B8, "right", 280, False),
                                (0x25B9, "right", 280, True), (0x25BD, "down", 470, True),
                                (0x25BE, "down", 260, False), (0x25BF, "down", 260, True),
                                (0x25C1, "left", 500, True), (0x25C2, "left", 280, False),
                                (0x25C3, "left", 280, True)]:
    def _fn(g, d, _dir=_dir, _size=_size, _white=_white):
        small = _size < 300
        pts = tri_pts(300, IC, _size + 40 * small, _dir)
        if _white:
            # small outlines get a lighter pen so the counter stays open at Bold
            outline_poly(g, d, pts, d.sw * 0.5 if small else min(d.sw, 100))
        else:
            g.rpoly(pts, 24)
    register(U_(_u), _u, _fn)


@glyph("H18543", 0x25AA)
def blacksmallsquare(g, d):
    g.rrect(178, IC - 122, 422, IC + 122, 20)


@glyph("H18551", 0x25AB)
def whitesmallsquare(g, d):
    outline_poly(g, d, [(178, IC - 122), (422, IC - 122), (422, IC + 122), (178, IC + 122)], d.sw * 0.6)


@glyph(U_(0x25C6), 0x25C6)
def blackdiamond(g, d):
    g.rpoly([(300, IC - 270), (540, IC), (300, IC + 270), (60, IC)], 30)


@glyph(U_(0x25C7), 0x25C7)
def whitediamond(g, d):
    outline_poly(g, d, [(300, IC - 270), (540, IC), (300, IC + 270), (60, IC)])


@glyph("lozenge", 0x25CA)
def lozenge(g, d):
    outline_poly(g, d, [(300, IC - 300), (480, IC), (300, IC + 300), (120, IC)])


@glyph("openbullet", 0x25E6)
def openbullet(g, d):
    r0 = d.rd * 1.7
    g.ell(300, 310, r0 - d.h * 0.6, r0 - d.h * 0.6, w=d.sw * 0.6, k=KC)


@glyph(U_(0x27E8), 0x27E8)
def angleleft(g, d):
    g.line((400, d.A + 30), (216, (d.A + d.Dn) / 2 + 10), (400, d.Dn - 10))


register(U_(0x27E9), 0x27E9, mirrored(angleleft))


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
    return g, getattr(g, "adv", ADV)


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
        metrics[name] = (getattr(g, "adv", ADV), lsb)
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
    fb.font["head"].fontRevision = float(VERSION)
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
