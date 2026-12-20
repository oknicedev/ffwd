#!/usr/bin/env python3
"""
FFWD Sans — the proportional companion to FFWD Mono.

Same construction family as the mono (squircle curves, skeleton coordinates that
scale linearly with weight) but drawn as filled shapes rather than one round pen:
curves are bands between an outer and an inner squircle, so they carry gentle
stroke contrast (thinner at top and bottom), terminals are cut flat, diagonals
have horizontal ends, and arches leave their stems with a real crotch.

Each glyph is drawn anywhere; make() measures its ink, applies sidebearings
from its spacing class and returns the glyph with its advance width.

    .venv/bin/python sans.py            # static fonts -> fonts/ttf + fonts/woff2
    .venv/bin/python sans_italic.py     # the italics, same outputs
    .venv/bin/python vf.py sans sans-italic   # variable fonts -> fonts/variable

The italic is this same module with set_italic() called (sans_italic.py loads a
separate copy of it): every glyph is slanted 9 degrees about half the x-height
after spacing, so spacing stays balanced, and a and ae switch to the
single-storey italic forms. Kerning is measured again from the slanted shapes.
"""
import math
import os

from fontTools.agl import UV2AGL
from fontTools.feaLib.builder import addOpenTypeFeaturesFromString
from fontTools.fontBuilder import FontBuilder
from fontTools.ttLib import newTable
from fontTools.ttLib.tables.O_S_2f_2 import Panose

import build as M          # shared geometry, pens and outline pipeline
from build import arc_segs, pt

# ---------------------------------------------------------------- metrics --
UPM = 1000
CAP = 700
XH = 512             # 0.73 of cap height: open and calm, not shouty
ASC = 742
DESC = -200
OV = 12
LINE_ASC = 950
LINE_DESC = -250
KO = 0.60            # outer squircle tension: a little softer than the mono
KD = 0.62            # dots
VERSION = M.VERSION
FAMILY = "FFWD Sans"
PSNAME = "FFWDSans"
DESCRIPTION = "FFWD Sans: a calm, open sans for streaming interfaces, companion to FFWD Mono."
FIXED_PITCH = False
REF_SW = 76
ITALIC = False
SLANT = 9.0          # italic angle in degrees
VF_FILE = "FFWDSans"         # variable font file name (before [wght])
VF_PSPREFIX = "FFWDSans"     # variations PostScript name prefix (name ID 25)
ITALIC_AXIS = True           # STAT carries an ital axis linking roman and italic

WEIGHTS = [  # style, usWeightClass, stem width, panose weight
    ("Light", 300, 50, 3),
    ("Regular", 400, 76, 5),
    ("Medium", 500, 96, 6),
    ("Bold", 700, 122, 8),
    ("ExtraBold", 800, 146, 9),
    ("Black", 900, 172, 10),
]
HEAVY_FROM, BLACK_SW = 122, 172   # optical corrections ramp in from Bold to Black
HEAVY_WIDEN = 0.35                # extra width per unit of stem past Bold
# variable font: masters and user-weight -> stem-width map
MASTERS = [("Light", 300, 50), ("Regular", 400, 76), ("Bold", 700, 122), ("Black", 900, 172)]
DEFAULT_SW = 76
AXIS_MAP = [(300, 50), (400, 76), (500, 96), (700, 122), (800, 146), (900, 172)]
INSTANCES = [("Light", 300), ("Regular", 400), ("Medium", 500), ("Bold", 700),
             ("ExtraBold", 800), ("Black", 900)]

ROOT = os.path.dirname(os.path.abspath(__file__))
OUTDIR = os.environ.get("FFWD_OUT", ROOT)


class D:
    """Design context for one stem width."""

    def __init__(s, sw):
        s.sw = s.s = sw
        # past Bold the drawing needs optical help, ramping in to full at Black:
        # thinner horizontals (more contrast) keep counters open, crotches cut
        # deeper, m stems lighten and letters widen faster than the stem grows
        hv = s.hv = min(1.0, max(0.0, (sw - HEAVY_FROM) / (BLACK_SW - HEAVY_FROM)))
        s.so = sw * 1.04                  # vertical sides of curves: optically heavier
        s.t = sw * (0.86 - 0.10 * hv)     # horizontals
        s.tc = sw * (0.84 - 0.10 * hv)    # top / bottom of curves
        s.td = sw * (0.94 - 0.04 * hv)    # diagonals
        s.cr = sw * (0.20 + 0.10 * hv)    # crotch: how much an arch thins inside its stem
        s.wm = sw * (0.92 - 0.07 * hv)    # m stems
        s.ary = (XH + OV) * 0.54          # arch radius (n h m u r)
        s.rd = sw * (0.64 - 0.06 * hv) + 8   # dot radius
        s.MA = 330                        # math axis

    def gw(s, base, k=1.0):
        """A width at Regular that grows k units per unit of extra stem."""
        return base + k * (s.sw - REF_SW + HEAVY_WIDEN * max(0.0, s.sw - HEAVY_FROM))


# ------------------------------------------------------------- registry ----
REG, ORDER, SPACE, UNIS = {}, [], {}, {}


def glyph(name, *uni, sp="HH"):
    def deco(fn):
        register(name, list(uni), fn, sp)
        return fn
    return deco


def register(name, uni, fn, sp="HH"):
    REG[name] = fn
    us = [uni] if isinstance(uni, int) else list(uni)
    ORDER.append((name, us))
    UNIS[name] = us
    SPACE[name] = sp


def also(name, *cps):
    """Map more code points to an existing glyph: Greek and Cyrillic letters
    that look exactly like a Latin one share its drawing, spacing and kerning."""
    for i, (n_, us) in enumerate(ORDER):
        if n_ == name:
            ORDER[i] = (n_, us + list(cps))
            UNIS[name] = us + list(cps)
            return
    raise KeyError(name)


def is_upper(name):
    """Capital letter? From the code points where there are any (glyph names
    like uni0416 say nothing), else from the name."""
    us = UNIS.get(name)
    if us:
        return any(chr(u_).isupper() for u_ in us)
    return name[:1].isupper()


def uname(u):
    return UV2AGL.get(u, "uni%04X" % u)


# ----------------------------------------------------------- primitives ----
def unit(v):
    L = math.hypot(*v)
    return (v[0] / L, v[1] / L)


def inner_k(rx, ry, rxi, ryi, wx, wy, k):
    """Inner tension that keeps the diagonal of a band as thick as its sides."""
    f = (4 + 3 * k) / 8
    r, ri = (rx + ry) / 2, (rxi + ryi) / 2
    T = (wx + wy) / 2 * 0.99
    fi = (r * f - T / math.sqrt(2)) / ri
    return min(0.8, max(0.5, (fi * 8 - 4) / 3))


def band_geo(cx, cy, rx, ry, e, n, w=None, s=None, k=KO):
    w = e if w is None else w
    s = n if s is None else s
    cxi, cyi = cx + (w - e) / 2, cy + (s - n) / 2
    rxi, ryi = rx - (e + w) / 2, ry - (n + s) / 2
    ki = inner_k(rx, ry, rxi, ryi, (e + w) / 2, (n + s) / 2, k)
    return (cx, cy, rx, ry, k), (cxi, cyi, rxi, ryi, ki)


def band(g, cx, cy, rx, ry, a0, a1, e, n, w=None, s=None, k=KO):
    """Filled curve between an outer squircle and an inner one; e/n/w/s are the
    thicknesses at east, north, west and south."""
    o, i = band_geo(cx, cy, rx, ry, e, n, w, s, k)
    p = g.fpen()
    p.arc(*o[:4], a0, a1, o[4])
    p.arc(*i[:4], a1, a0, i[4])
    p.Z()
    return o, i


def ring(g, cx, cy, rx, ry, e, n, w=None, s=None, k=KO):
    band(g, cx, cy, rx, ry, 0, 2, e, n, w, s, k)
    band(g, cx, cy, rx, ry, 2, 4, e, n, w, s, k)


def poly(g, pts):
    """Filled polygon, wound clockwise like every other part, so overlapping
    parts add up under non-zero filling in the (unmerged) variable font."""
    a = sum(p[0] * q[1] - q[0] * p[1] for p, q in zip(pts, pts[1:] + pts[:1]))
    if a > 0:
        pts = pts[::-1]
    pen = g.fpen().M(*pts[0])
    for p_ in pts[1:]:
        pen.L(*p_)
    pen.Z()


def rect(g, x0, y0, x1, y1):
    g.fpen().M(x0, y0).L(x0, y1).L(x1, y1).L(x1, y0).Z()


# FFWD Sans' signature: every lowercase stem that rises above the x-height
# (b d h k l t and the letters built on them) ends in a cut that climbs
# forward, the slope of the edge of a play button. Quiet at text sizes, it
# leans each word ahead; large, it is the family's mark.
SHEAR = 0.5         # rise of the cut per unit of stem width


def stem(g, d, x0, y0, x1, y1, rev=False):
    """A rising stem with the signature cut; rev for a stem that will be mirrored."""
    c = (x1 - x0) * SHEAR
    if rev:
        g.fpen().M(x0, y0).L(x0, y1).L(x1, y1 - c).L(x1, y0).Z()
    else:
        g.fpen().M(x0, y0).L(x0, y1 - c).L(x1, y1).L(x1, y0).Z()


HZ, VT = (1.0, 0.0), (0.0, 1.0)


def diag(g, p0, p1, t, c0=HZ, c1=HZ):
    """Straight stroke from p0 to p1, thickness t, ends cut along c0 / c1."""
    u = unit((p1[0] - p0[0], p1[1] - p0[1]))
    nn = (-u[1], u[0])

    def ends(P, c):
        q = (t / 2) / (c[0] * nn[0] + c[1] * nn[1])
        return (P[0] + c[0] * q, P[1] + c[1] * q), (P[0] - c[0] * q, P[1] - c[1] * q)

    a0, b0 = ends(p0, c0)
    a1, b1 = ends(p1, c1)
    g.fpen().M(*a0).L(*a1).L(*b1).L(*b0).Z()


def hx_of(t, dx, dy):
    """Half the horizontal width of a stroke of thickness t along (dx, dy)."""
    return (t / 2) * math.hypot(dx, dy) / abs(dy)


def diag_in(g, xa, ya, xb, yb, t, sa=0, sb=0, ea=0, eb=0):
    """Diagonal whose horizontal end-cuts start at ink edge xa / xb.
    sa/sb: +1 the edge is the left corner, -1 the right corner, 0 centre.
    ea/eb: run that end this far on into the bar it meets, the outer side cut
    off flush with the bar's end (x = xa / xb), so the two overlap instead of
    sharing an edge, which some rasterizers draw as a hairline seam."""
    ca, cb = xa, xb
    for _ in range(30):
        h = hx_of(t, cb - ca, yb - ya)
        ca, cb = xa + sa * h, xb + sb * h
    diag(g, (ca, ya), (cb, yb), t)
    k = (cb - ca) / (yb - ya)
    for (c, y, x, sd, e, dirn) in ((ca, ya, xa, sa, ea, -1), (cb, yb, xb, sb, eb, 1)):
        if not e:
            continue
        y2 = y + e * dirn * (1 if yb > ya else -1)
        L, R = c - h, c + h
        L2, R2 = L + k * (y2 - y), R + k * (y2 - y)
        if sd > 0:
            L, L2 = x, max(L2, x)
        elif sd < 0:
            R, R2 = x, min(R2, x)
        poly(g, [(L, y), (R, y), (R2, y2), (L2, y2)])
    return ca, cb


def x_at_y(cx, cy, rx, ry, y, k=KO):
    """x on the right half of a squircle (upper quadrant) at height y."""
    lo, hi = 0.0, 1.0
    for _ in range(50):
        m_ = (lo + hi) / 2
        if pt(cx, cy, rx, ry, m_, k)[1] < y:
            lo = m_
        else:
            hi = m_
    return pt(cx, cy, rx, ry, lo, k)[0]


def dot(g, x, y, r):
    g.fpen().arc(x, y, r, r, 0, 4, KD).Z()


def lerp(a, b, f):
    return (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f)


def tangent_param(geo, target, lo, hi):
    """Parameter in [lo, hi] where the mid-curve of a band heads straight at target."""
    o, i = geo
    mid = lambda a: lerp(pt(*o[:4], a, o[4]), pt(*i[:4], a, i[4]), 0.5)

    def f(a):
        p, q = mid(a), mid(a + 1e-4)
        tg = (q[0] - p[0], q[1] - p[1])
        to = (target[0] - p[0], target[1] - p[1])
        return tg[0] * to[1] - tg[1] * to[0]

    a, b = lo, hi
    fa = f(a)
    for _ in range(60):
        m = (a + b) / 2
        fm = f(m)
        if (fm > 0) == (fa > 0):
            a, fa = m, fm
        else:
            b = m
    return (a + b) / 2


def neck(g, geo, ty, x, lo, hi, corner=False, ext=0):
    """Straight stroke leaving a band tangent to its outer edge and ending on the
    horizontal line y=ty, either centred on x or with its inner corner at x.
    Returns the band parameter where it leaves (draw the band up to there)."""
    o, i = geo
    P_ = lambda a: pt(*o[:4], a, o[4])
    Q_ = lambda a: pt(*i[:4], a, i[4])
    To = (x, ty)
    for _ in range(4):
        def f(a):
            p_, q_ = P_(a), P_(a + 1e-4)
            tg = (q_[0] - p_[0], q_[1] - p_[1])
            return tg[0] * (To[1] - p_[1]) - tg[1] * (To[0] - p_[0])
        A, B_ = lo, hi
        fa = f(A)
        for _ in range(60):
            m_ = (A + B_) / 2
            fm = f(m_)
            if (fm > 0) == (fa > 0):
                A, fa = m_, fm
            else:
                B_ = m_
        a = (A + B_) / 2
        P, Q = P_(a), Q_(a)
        u_ = unit((To[0] - P[0], To[1] - P[1]))
        nn = (-u_[1], u_[0])
        if (P[0] - Q[0]) * nn[0] + (P[1] - Q[1]) * nn[1] < 0:
            nn = (-nn[0], -nn[1])
        t = (P[0] - Q[0]) * nn[0] + (P[1] - Q[1]) * nn[1]
        hxw = t / abs(nn[0])        # horizontal distance between the two edges
        # outer corner on the cut line
        side = 1 if nn[0] > 0 else -1
        if corner:
            To = (x + side * hxw, ty)
        else:
            To = (x + side * hxw / 2, ty)
    Ti = (To[0] - side * hxw, ty)
    g.fpen().M(*P).L(*To).L(*Ti).L(*Q).Z()
    if ext:     # run on into the bar below, cut flush with its end at x
        y2 = ty - ext
        def on(A, B):
            return (B[0] + (B[0] - A[0]) * (y2 - B[1]) / (B[1] - A[1]), y2)
        o2, i2 = on(P, To), on(Q, Ti)
        # the bar runs away from x on the side the stroke lies on
        if Ti[0] <= To[0]:
            clip = lambda p_: (max(p_[0], min(Ti[0], To[0])), p_[1])
        else:
            clip = lambda p_: (min(p_[0], max(Ti[0], To[0])), p_[1])
        poly(g, [To, Ti, clip(i2), clip(o2)])
    return a


def band_to(g, geo, a, target, c1=HZ):
    """Continue a band that ends at parameter a with a straight stroke to target."""
    o, i = geo
    P, Q = pt(*o[:4], a, o[4]), pt(*i[:4], a, i[4])
    mid = lerp(P, Q, 0.5)
    u = unit((target[0] - mid[0], target[1] - mid[1]))
    nn = (-u[1], u[0])
    t = abs((P[0] - Q[0]) * nn[0] + (P[1] - Q[1]) * nn[1])
    diag(g, mid, target, t, unit((P[0] - Q[0], P[1] - Q[1])), c1)


def xform(g, f, start=0, ws=None):
    for it in g.items[start:]:
        it[1].map(f)
        if ws is not None and it[0] == "S":
            it[2] *= ws


def rot180(g, cx, cy, start=0):
    xform(g, lambda x, y: (2 * cx - x, 2 * cy - y), start)


def mirror(g, start=0):
    xform(g, lambda x, y: (-x, y), start)


def arch(g, d, x0, x1, top, ry=None, w=None, n=None):
    """Shoulder from a stem whose left edge is x0 to a right side ending at x1;
    returns the y where the right side becomes straight."""
    ry = d.ary if ry is None else ry
    w = d.s if w is None else w
    n = d.tc if n is None else n
    rx = (x1 - x0) / 2
    cy = top - ry
    band(g, x0 + rx, cy, rx, ry, 2, 0, w, n, w - 2 * d.cr * w / d.s, n)
    return cy


def s_curve(g, d, x0, x1, bot, top, rxf=0.96, spine=None, ysp=0.53):
    """S / s / $ : two bands sharing a spine."""
    H = top - bot
    spine = d.s * 0.96 if spine is None else spine
    yc = bot + H * ysp
    rx = (x1 - x0) / 2
    cx = (x0 + x1) / 2
    ryu = (top - (yc - spine / 2)) / 2
    ryl = ((yc + spine / 2) - bot) / 2
    rxu = rx * rxf
    band(g, cx, top - ryu, rxu, ryu, 0.30, 3, d.so, d.tc, d.so, spine)
    band(g, cx, bot + ryl, rx, ryl, 1, -1.70, d.so, spine, d.so, d.tc)


# ============================================================== GLYPHS =====
# spacing classes, one letter per side (see SB below):
#   H straight   O round   V diagonal   C open curve   T overhang   A small
#   lowercase vs uppercase sets are picked from the glyph's case.

@glyph(".notdef", sp="HH")
def notdef(g, d):
    rect(g, 0, 0, 460, CAP)
    t = max(40, d.s * 0.6)
    p = g.cut(); p.M(t, t).L(t, CAP - t).L(460 - t, CAP - t).L(460 - t, t).Z()


@glyph("space", 0x20, 0xA0, sp="--")
def space(g, d):
    g.box = (0, d.gw(230, 0.3))


# ------------------------------------------------------------ lowercase ----
@glyph("n", 0x6E, sp="HH")
def n(g, d):
    W = d.gw(404)
    rect(g, 0, 0, d.s, XH)
    cy = arch(g, d, 0, W, XH + OV)
    rect(g, W - d.s, 0, W, cy)
    g.anchor = W / 2


@glyph("h", 0x68, sp="HH")
def h(g, d):
    W = d.gw(404)
    stem(g, d, 0, 0, d.s, ASC)
    cy = arch(g, d, 0, W, XH + OV)
    rect(g, W - d.s, 0, W, cy)
    g.anchor = d.s / 2


@glyph("m", 0x6D, sp="HH")
def m(g, d):
    w = d.wm
    W = d.gw(648, 2.2)
    xm = W / 2 - w / 2
    rect(g, 0, 0, w, XH)
    arch(g, d, 0, xm + w, XH + OV, w=w, n=d.tc * 0.96)
    cy = arch(g, d, xm, W, XH + OV, w=w, n=d.tc * 0.96)
    rect(g, xm, 0, xm + w, cy)
    rect(g, W - w, 0, W, cy)
    g.anchor = W / 2


@glyph("u", 0x75, sp="HH")
def u(g, d):
    W = d.gw(404)
    n(g, d)
    rot180(g, W / 2, XH / 2)
    g.anchor = W / 2


@glyph("r", 0x72, sp="HA")
def r(g, d):
    rect(g, 0, 0, d.s, XH)
    rx = d.gw(150, 0.55)
    cy = XH + OV - d.ary
    band(g, rx, cy, rx, d.ary, 2, 0.60, d.s, d.tc, d.s - 2 * d.cr, d.tc)
    g.anchor = d.s / 2 + 30


@glyph("o", 0x6F, sp="OO")
def o(g, d):
    W = d.gw(464, 1.2)
    ring(g, W / 2, XH / 2, W / 2, XH / 2 + OV, d.so, d.tc)
    g.anchor = W / 2


def b_shape(g, d, top, bot, rev=False):
    W = d.gw(456, 1.1)
    if top > XH:
        stem(g, d, 0, bot, d.s, top, rev)
    else:
        rect(g, 0, bot, d.s, top)
    cy, ry, rx = XH / 2, XH / 2 + OV, W / 2
    wthin = d.so - 2 * d.cr
    band(g, rx, cy, rx, ry, 2, 0, d.so, d.tc, wthin, d.tc)
    band(g, rx, cy, rx, ry, 0, -2, d.so, d.tc, wthin, d.tc)
    return W


@glyph("b", 0x62, sp="HO")
def b(g, d):
    W = b_shape(g, d, ASC, 0)
    g.anchor = W / 2


@glyph("p", 0x70, sp="HO")
def p(g, d):
    W = b_shape(g, d, XH, DESC)
    g.anchor = W / 2


@glyph("d", 0x64, sp="OH")
def d_(g, d):
    W = b_shape(g, d, ASC, 0, rev=True)
    mirror(g)
    g.anchor = -W / 2


@glyph("q", 0x71, sp="OH")
def q(g, d):
    W = b_shape(g, d, XH, DESC)
    mirror(g)
    g.anchor = -W / 2


@glyph("c", 0x63, sp="OC")
def c(g, d):
    W = d.gw(414, 1.1)
    band(g, W / 2, XH / 2, W / 2, XH / 2 + OV, 0.38, 3.64, d.so, d.tc)
    g.anchor = W / 2


def bowl_meets_bar(cx, cy, rx, ry, e, n, ybot, k=KO):
    """Where a bowl (squircle band, thickness e at the east) should start so its
    outer curve runs down to exactly the bottom edge of a bar, ybot(x).
    Returns (start, outer point, mid-stroke x). Starting the bowl there makes
    its outer curve the bar's right end, with no seam or step to line up."""
    lo, hi = -0.5, 0.5
    for _ in range(50):
        m_ = (lo + hi) / 2
        x_, y_ = pt(cx, cy, rx, ry, m_, k)
        if y_ < ybot(x_):
            lo = m_
        else:
            hi = m_
    po = pt(cx, cy, rx, ry, lo, k)
    return lo, po


@glyph("e", 0x65, sp="OC")
def e(g, d):
    W = d.gw(440, 1.1)
    cy = XH / 2 - d.t * 0.15
    ry = XH / 2 + OV
    m_, (xo, yo) = bowl_meets_bar(W / 2, XH / 2, W / 2, ry, d.so, d.tc, lambda x_: cy)
    band(g, W / 2, XH / 2, W / 2, ry, m_, 3.66, d.so, d.tc)
    xm = x_at_y(W / 2, XH / 2, W / 2, ry, cy + d.t) - d.so * 0.5    # inside the stroke
    poly(g, [(d.so * 0.5, cy), (d.so * 0.5, cy + d.t), (xm, cy + d.t), (xo, yo)])
    g.anchor = W / 2


@glyph("a", 0x61, sp="AH")
def a(g, d):
    W = d.gw(404, 1.0)
    s = d.s
    # shoulder
    rxt = (W - d.gw(40, 0.2)) / 2
    ryt = (XH + OV) * 0.33
    cyt = XH + OV - ryt
    band(g, W - rxt, cyt, rxt, ryt, 1.74, 0, s, d.tc, d.tc, d.tc)
    rect(g, W - s, 0, W, cyt)
    # bowl, attached to the stem with crotches
    ybt = XH * 0.585
    ryb = (ybt + OV) / 2
    rxb = W / 2
    eth = s * 0.55
    ring(g, rxb, ybt - ryb, rxb, ryb, eth, d.tc, d.so, d.tc)
    g.anchor = W / 2 + 8


@glyph("g", 0x67, sp="OH")
def g_(g, d):
    W = d.gw(446, 1.1)
    s = d.s
    cy, ry, rx = XH / 2 + 8, XH / 2 + OV - 8, W / 2
    ring(g, rx, cy, rx, ry, s * 0.55, d.tc, d.so, d.tc)
    ryh = d.gw(150, 0.3)
    cyh = DESC - OV + ryh
    rxh = W / 2
    band(g, W - rxh, cyh, rxh, ryh, 0, -1.72, s, d.tc, s, d.tc)
    rect(g, W - s, cyh, W, XH)
    g.anchor = W / 2


@glyph("dotlessi", 0x131, sp="HH")
def dotlessi(g, d):
    rect(g, 0, 0, d.s, XH)
    g.anchor = d.s / 2


def idot(g, d, x):
    # the i and j dot keeps a clear gap over the stem at every weight, so on a
    # compressed stream the two never smear into one bar (i read as l): from
    # Regular on the dot rises a little above the ascender and grows more slowly
    # than the stem, holding about a quarter of the x-height of white at Regular
    # and still a sixth at Black
    lift = 0.35 * max(0.0, d.sw - 76)
    gap = 124 + max(0.0, 76 - d.sw) - 0.5 * max(0.0, d.sw - 76)
    r = min(d.rd, (ASC + lift - XH - gap) / 2)
    dot(g, x, ASC + lift - r, r)


@glyph("i", 0x69, sp="HH")
def i_(g, d):
    dotlessi(g, d); idot(g, d, d.s / 2)


@glyph("uni0237", 0x237, sp="AH")
def dotlessj(g, d):
    s = d.s
    ryj = d.gw(118, 0.3)
    rxj = d.gw(112, 0.6)
    cyj = DESC - OV + ryj
    band(g, s - rxj, cyj, rxj, ryj, 0, -1.62, s, d.tc, s, d.tc)
    rect(g, 0, cyj, s, XH)
    g.box = (-d.gw(24, 0.2), s)
    g.anchor = s / 2


@glyph("j", 0x6A, sp="AH")
def j(g, d):
    dotlessj(g, d); idot(g, d, d.s / 2)


@glyph("l", 0x6C, sp="HC")
def l(g, d):
    # a long, open tail: at a few pixels on a stream it is all that tells l from I
    s = d.s
    ry = d.gw(120, 0.3)
    rx = d.gw(150, 0.7)
    cy = ry - OV
    stem(g, d, 0, cy, s, ASC)
    band(g, rx, cy, rx, ry, 2, 3.5, d.tc, d.tc, s, d.tc)
    g.anchor = s / 2


@glyph("t", 0x74, sp="TC")
def t(g, d):
    s = d.s
    ox = d.gw(92, 0.9)
    ry = d.gw(112, 0.3)
    rx = d.gw(104, 0.7)
    cy = ry - OV
    stem(g, d, ox, cy, ox + s, XH + 168)
    band(g, ox + rx, cy, rx, ry, 2, 3.44, d.tc, d.tc, s, d.tc)
    rect(g, 0, XH - d.t, ox + s + d.gw(132, 0.5), XH)
    g.anchor = ox + s / 2


@glyph("f", 0x66, sp="TA")
def f(g, d):
    s = d.s
    ox = d.gw(84, 0.9)
    rx = d.gw(136, 0.6)
    ry = d.gw(128, 0.3)
    cy = ASC + 4 - ry
    rect(g, ox, 0, ox + s, cy)
    band(g, ox + rx, cy, rx, ry, 2, 0.58, s, d.tc, s, d.tc)
    rect(g, 0, XH - d.t, ox + s + d.gw(130, 0.5), XH)
    g.anchor = ox + s / 2


@glyph("k", 0x6B, sp="HV")
def k(g, d):
    s = d.s
    W = d.gw(410, 1.2)
    stem(g, d, 0, 0, s, ASC)
    yj = XH * 0.30
    hx = hx_of(d.td, W - s / 2, XH - yj)
    pa, pb = (W - hx, XH), (s / 2, yj)
    diag(g, pa, pb, d.td, HZ, VT)
    am = lerp(pb, pa, 0.40)
    ua = unit((pa[0] - pb[0], pa[1] - pb[1]))
    _, xr = 0, W
    for _ in range(5):
        hl = hx_of(d.td, xr - am[0], am[1])
        xr = W - hl
    diag(g, am, (xr, 0), d.td, ua, HZ)
    g.anchor = s / 2


def vee(g, d, x0, x1, top, bot, t=None, mid=None):
    """V: ink from x0 to x1 at the top, flat point at bot."""
    t = d.td if t is None else t
    xm = (x0 + x1) / 2 if mid is None else mid
    diag_in(g, x0, top, xm, bot, t, 1, 0)
    diag_in(g, xm, bot, x1, top, t, 0, -1)


@glyph("v", 0x76, sp="VV")
def v(g, d):
    W = d.gw(452, 1.6)
    vee(g, d, 0, W, XH, 0)
    g.anchor = W / 2


@glyph("w", 0x77, sp="VV")
def w(g, d):
    W = d.gw(690, 2.6)
    t = d.td * 0.94
    x1, x3 = W * 0.255, W * 0.745
    diag_in(g, 0, XH, x1, 0, t, 1, 0)
    diag_in(g, x1, 0, W / 2, XH, t, 0, 0)
    diag_in(g, W / 2, XH, x3, 0, t, 0, 0)
    diag_in(g, x3, 0, W, XH, t, 0, -1)
    g.anchor = W / 2


@glyph("y", 0x79, sp="VV")
def y(g, d):
    W = d.gw(452, 1.6)
    xm = W / 2 + d.gw(8, 0.1)
    # right arm runs straight down into the descender
    cr = W
    for _ in range(6):
        hr = hx_of(d.td, cr - xm, XH)
        cr = W - hr
    sl = (cr - xm) / XH
    pb = (xm + sl * DESC, DESC)
    diag(g, (cr, XH), pb, d.td)
    pj = (xm, 0)
    ur = unit((cr - xm, XH))
    cl = 0
    for _ in range(6):
        hl = hx_of(d.td, xm - cl, XH)
        cl = hl
    diag(g, (cl, XH), pj, d.td, HZ, ur)
    g.anchor = W / 2


@glyph("x", 0x78, sp="VV")
def x(g, d):
    W = d.gw(432, 1.5)
    diag_in(g, 0, XH, W, 0, d.td, 1, -1)
    diag_in(g, W, XH, 0, 0, d.td, -1, 1)
    g.anchor = W / 2


@glyph("z", 0x7A, sp="AA")
def z(g, d):
    W = d.gw(384, 1.2)
    t = d.t
    rect(g, d.gw(10), XH - t, W - 6, XH)
    rect(g, 0, 0, W, t)
    diag_in(g, W - 6, XH - t, 0, t, d.td, -1, 1, t / 2, t / 2)
    g.anchor = W / 2


@glyph("s", 0x73, sp="AA")
def s_(g, d):
    W = d.gw(366, 1.2)
    s_curve(g, d, 0, W, -OV, XH + OV, rxf=0.95, spine=d.s * 0.92)
    g.anchor = W / 2


# ------------------------------------------------------------ uppercase ----
@glyph("H", 0x48, sp="HH")
def H(g, d):
    W = d.gw(568, 1.2)
    rect(g, 0, 0, d.s, CAP); rect(g, W - d.s, 0, W, CAP)
    ym = CAP * 0.5
    rect(g, d.s / 2, ym - d.t / 2, W - d.s / 2, ym + d.t / 2)
    g.anchor = W / 2


@glyph("I", 0x49, sp="HH")
def I(g, d):
    rect(g, 0, 0, d.s, CAP)
    g.anchor = d.s / 2


@glyph("E", 0x45, sp="HC")
def E(g, d):
    W = d.gw(462, 0.8)
    t = d.t
    rect(g, 0, 0, d.s, CAP)
    rect(g, 0, CAP - t, W - 8, CAP)
    ym = CAP * 0.505
    rect(g, 0, ym - t / 2, W - 34, ym + t / 2)
    rect(g, 0, 0, W, t)
    g.anchor = W / 2 + 10


@glyph("F", 0x46, sp="HC")
def F(g, d):
    W = d.gw(446, 0.8)
    t = d.t
    rect(g, 0, 0, d.s, CAP)
    rect(g, 0, CAP - t, W, CAP)
    ym = CAP * 0.485
    rect(g, 0, ym - t / 2, W - 30, ym + t / 2)
    g.anchor = W / 2


@glyph("L", 0x4C, sp="HA")
def L(g, d):
    W = d.gw(424, 0.8)
    rect(g, 0, 0, d.s, CAP)
    rect(g, 0, 0, W, d.t)
    g.anchor = d.s / 2 + 40


@glyph("T", 0x54, sp="TT")
def T(g, d):
    W = d.gw(548, 1.0)
    rect(g, 0, CAP - d.t, W, CAP)
    rect(g, W / 2 - d.s / 2, 0, W / 2 + d.s / 2, CAP)
    g.anchor = W / 2


@glyph("J", 0x4A, sp="AH")
def J(g, d):
    W = d.gw(424, 1.0)
    s = d.s
    ry = CAP * 0.30
    cy = ry - OV
    band(g, W / 2, cy, W / 2, ry, 0, -1.66, s, d.tc, s, d.tc)
    rect(g, W - s, cy, W, CAP)
    g.anchor = W - s / 2 - 20


@glyph("U", 0x55, sp="HH")
def U(g, d):
    W = d.gw(578, 1.2)
    s = d.s
    ry = W * 0.43
    cy = ry - OV
    band(g, W / 2, cy, W / 2, ry, 2, 4, s, d.tc, s, d.tc)
    rect(g, 0, cy, s, CAP); rect(g, W - s, cy, W, CAP)
    g.anchor = W / 2


@glyph("O", 0x4F, sp="OO")
def O(g, d):
    W = d.gw(694, 1.2)
    ring(g, W / 2, CAP / 2, W / 2, CAP / 2 + OV, d.so, d.tc)
    g.anchor = W / 2


@glyph("Q", 0x51, sp="OO")
def Q(g, d):
    W = d.gw(694, 1.2)
    O(g, d)
    g.nsp = len(g.items)
    p0, p1 = (W * 0.60, CAP * 0.20), (W + d.gw(30, 0.4), -d.gw(118, 0.3))
    u_ = unit((p1[0] - p0[0], p1[1] - p0[1]))
    nn = (-u_[1], u_[0])
    diag(g, p0, p1, d.td, nn, nn)
    g.anchor = W / 2


@glyph("C", 0x43, sp="OC")
def C(g, d):
    W = d.gw(606, 1.2)
    band(g, W / 2, CAP / 2, W / 2, CAP / 2 + OV, 0.32, 3.70, d.so, d.tc)
    g.anchor = W / 2


@glyph("G", 0x47, sp="OH")
def G(g, d):
    W = d.gw(646, 1.2)
    cy = CAP / 2
    band(g, W / 2, cy, W / 2, CAP / 2 + OV, 0.34, 4, d.so, d.tc)
    # the bar ends inside the bowl's stroke, not at its outer edge: below cy the bowl curves in,
    # so a bar running out to W would poke past it, more and more as the weight (and the bar) grows
    rect(g, W * 0.53, cy - d.t, W - d.so / 2, cy)
    g.anchor = W / 2


def dbowl(g, d, x0, x1, y0, y1, e=None):
    """Right half-bowl of B/D/P/R between y0 and y1 (outer), joined by flat bars."""
    e = d.so if e is None else e
    ry = (y1 - y0) / 2
    rx = min(ry * 1.02, x1 - x0)
    xc = x1 - rx
    band(g, xc, y0 + ry, rx, ry, 1, -1, e, d.tc, e, d.tc)
    rect(g, x0, y1 - d.tc, xc, y1)
    rect(g, x0, y0, xc, y0 + d.tc)
    return xc


@glyph("D", 0x44, sp="HO")
def D_(g, d):
    W = d.gw(600, 1.2)
    rect(g, 0, 0, d.s, CAP)
    dbowl(g, d, d.s / 2, W, 0, CAP)
    g.anchor = W / 2 - 20


@glyph("P", 0x50, sp="HC")
def P(g, d):
    W = d.gw(504, 1.1)
    rect(g, 0, 0, d.s, CAP)
    dbowl(g, d, d.s / 2, W, CAP * 0.40, CAP)
    g.anchor = W / 2 - 20


@glyph("R", 0x52, sp="HV")
def R(g, d):
    W = d.gw(530, 1.2)
    rect(g, 0, 0, d.s, CAP)
    yb = CAP * 0.42
    xc = dbowl(g, d, d.s / 2, W - d.gw(14, 0.2), yb, CAP)
    xs = xc - d.gw(6)
    xr = W
    for _ in range(5):
        h_ = hx_of(d.td, xr - xs, yb)
        xr = W - h_
    diag(g, (xs, yb + d.tc / 2), (xr, 0), d.td)
    g.anchor = W / 2 - 20


@glyph("B", 0x42, sp="HO")
def B(g, d):
    W = d.gw(534, 1.1)
    rect(g, 0, 0, d.s, CAP)
    ym = CAP * 0.535
    dbowl(g, d, d.s / 2, W - d.gw(34, 0.3), ym - d.tc, CAP)
    dbowl(g, d, d.s / 2, W, 0, ym)
    g.anchor = W / 2 - 20


@glyph("K", 0x4B, sp="HV")
def K(g, d):
    s = d.s
    W = d.gw(548, 1.4)
    rect(g, 0, 0, s, CAP)
    yj = CAP * 0.30
    hx = hx_of(d.td, W - s / 2, CAP - yj)
    pa, pb = (W - hx - d.gw(6), CAP), (s / 2, yj)
    diag(g, pa, pb, d.td, HZ, VT)
    am = lerp(pb, pa, 0.38)
    ua = unit((pa[0] - pb[0], pa[1] - pb[1]))
    xr = W
    for _ in range(5):
        hl = hx_of(d.td, xr - am[0], am[1])
        xr = W - hl
    diag(g, am, (xr, 0), d.td, ua, HZ)
    g.anchor = W / 2 - 20


@glyph("M", 0x4D, sp="HH")
def M_(g, d):
    W = d.gw(730, 1.6)
    s = d.s
    rect(g, 0, 0, s, CAP); rect(g, W - s, 0, W, CAP)
    t = d.td * 0.96
    diag_in(g, 0, CAP, W / 2, 0, t, 1, 0)
    diag_in(g, W / 2, 0, W, CAP, t, 0, -1)
    g.anchor = W / 2


@glyph("N", 0x4E, sp="HH")
def N(g, d):
    W = d.gw(596, 1.2)
    s = d.s
    rect(g, 0, 0, s, CAP); rect(g, W - s, 0, W, CAP)
    diag_in(g, 0, CAP, W, 0, d.td * 0.98, 1, -1)
    g.anchor = W / 2


@glyph("V", 0x56, sp="VV")
def V(g, d):
    W = d.gw(628, 1.7)
    vee(g, d, 0, W, CAP, 0)
    g.anchor = W / 2


@glyph("A", 0x41, sp="VV")
def A(g, d):
    W = d.gw(648, 1.7)
    la, lb = diag_in(g, 0, 0, W / 2, CAP, d.td, 1, 0)
    ra, rb = diag_in(g, W / 2, CAP, W, 0, d.td, 0, -1)
    yb = CAP * 0.27
    f = yb / CAP
    # the bar ends on each leg's centre line, so its corners stay inside the stroke
    rect(g, la + (lb - la) * f, yb - d.t / 2, rb + (ra - rb) * f, yb + d.t / 2)
    g.anchor = W / 2


@glyph("W", 0x57, sp="VV")
def W_(g, d):
    W = d.gw(920, 2.8)
    t = d.td * 0.96
    x1, x3 = W * 0.245, W * 0.755
    diag_in(g, 0, CAP, x1, 0, t, 1, 0)
    diag_in(g, x1, 0, W / 2, CAP, t, 0, 0)
    diag_in(g, W / 2, CAP, x3, 0, t, 0, 0)
    diag_in(g, x3, 0, W, CAP, t, 0, -1)
    g.anchor = W / 2


@glyph("X", 0x58, sp="VV")
def X(g, d):
    W = d.gw(608, 1.6)
    diag_in(g, 0, CAP, W, 0, d.td, 1, -1)
    diag_in(g, W, CAP, 0, 0, d.td, -1, 1)
    g.anchor = W / 2


@glyph("Y", 0x59, sp="VV")
def Y(g, d):
    W = d.gw(604, 1.6)
    s = d.s
    ym = CAP * 0.43
    xm = W / 2
    cl, cr = 0, W
    for _ in range(6):
        cl = hx_of(d.td, xm - cl, CAP - ym)
        cr = W - hx_of(d.td, cr - xm, CAP - ym)
    diag(g, (cl, CAP), (xm, ym), d.td, HZ, VT)
    diag(g, (cr, CAP), (xm, ym), d.td, HZ, VT)
    rect(g, xm - s / 2, 0, xm + s / 2, ym)
    g.anchor = W / 2


@glyph("Z", 0x5A, sp="AA")
def Z(g, d):
    W = d.gw(556, 1.2)
    t = d.t
    rect(g, d.gw(14), CAP - t, W - 8, CAP)
    rect(g, 0, 0, W, t)
    diag_in(g, W - 8, CAP - t, 0, t, d.td, -1, 1, t / 2, t / 2)
    g.anchor = W / 2


@glyph("S", 0x53, sp="AA")
def S(g, d):
    W = d.gw(538, 1.2)
    s_curve(g, d, 0, W, -OV, CAP + OV, rxf=0.94, spine=d.s * 0.96, ysp=0.535)
    g.anchor = W / 2


# --------------------------------------------------------------- figures ---
def TAB(d):
    return round(d.gw(584, 1.2))


def zero_sk(g, d):
    W = d.gw(452, 1.1)
    ring(g, W / 2, CAP / 2, W / 2, CAP / 2 + OV, d.so, d.tc)
    return W


@glyph("zero", 0x30, sp="FF")
def zero(g, d):
    zero_sk(g, d)


@glyph("zero.slash", sp="FF")
def zero_slash(g, d):
    W = zero_sk(g, d)
    # the slash runs into the oval at every weight: kept inside the counter it stopped a
    # hairline short of it at Regular and grazed it, leaving slivers, from Bold on
    cx, cy = W / 2, CAP / 2
    u_ = unit((W * 0.40, CAP * 0.56)); nn = (-u_[1], u_[0])
    rx, ry = W / 2 - d.so * 0.45, CAP / 2 + OV - d.tc * 0.45     # into the stroke, short of its outside
    r_ = 1 / math.hypot(u_[0] / rx, u_[1] / ry)
    p0, p1 = (cx - u_[0] * r_, cy - u_[1] * r_), (cx + u_[0] * r_, cy + u_[1] * r_)
    diag(g, p0, p1, d.td * 0.86, nn, nn)


@glyph("one", 0x31, sp="FF")
def one(g, d):
    s = d.s
    x1 = d.gw(150, 0.4)
    rect(g, x1, 0, x1 + s, CAP)
    fl = (0, CAP - d.gw(150, 0.2))
    xt = x1 + s
    for _ in range(6):
        h_ = hx_of(d.td * 0.96, xt - fl[0], CAP - fl[1])
        xt = x1 + s - h_
    u_ = unit((xt - fl[0], CAP - fl[1])); nn = (-u_[1], u_[0])
    diag(g, fl, (xt, CAP), d.td * 0.96, nn, HZ)
    g.tabshift = -d.gw(14, 0.1)


@glyph("two", 0x32, sp="FF")
def two(g, d):
    W = d.gw(440, 1.1 + 0.4 * d.hv)
    ry = CAP * (0.31 + 0.06 * d.hv)
    rx = W / 2 - d.gw(4)
    cy = CAP + OV - ry
    ww = d.so * (1 - 0.35 * d.hv)
    geo = band_geo(W / 2, cy, rx, ry, d.so, d.tc, ww, d.so)
    a = neck(g, geo, d.t, 0, -0.95, -0.05, corner=True, ext=d.t / 2)
    band(g, W / 2, cy, rx, ry, 1.86, a, d.so, d.tc, ww, d.so)
    rect(g, 0, 0, W, d.t)


def three_sk(g, d, end=-1.64):
    """The 3; end is where its lower bowl stops (ξ stops it at the bottom, to run into its tail)."""
    W = d.gw(436, 1.1)
    t = d.t
    ym = CAP * 0.565
    ryu = (CAP + OV - ym + t / 2) / 2
    rxu = W / 2 - d.gw(20, 0.1)
    cxu = W - rxu - d.gw(10, 0.1)
    band(g, cxu, CAP + OV - ryu, rxu, ryu, 1.76, -1, d.so, d.tc, d.so, t)
    ryl = (ym + t / 2 + OV) / 2
    band(g, W / 2, ryl - OV, W / 2, ryl, 1, end, d.so, t, d.so, d.tc)
    rect(g, W * 0.30, ym - t / 2, max(cxu, W / 2), ym + t / 2)


@glyph("three", 0x33, sp="FF")
def three(g, d):
    three_sk(g, d)


@glyph("four", 0x34, sp="FF")
def four(g, d):
    W = d.gw(468, 1.2)
    xs1 = W - d.gw(96, 0.3)
    rect(g, xs1 - d.s, 0, xs1, CAP)
    yb = CAP * 0.27
    rect(g, 0, yb - d.t / 2, W, yb + d.t / 2)
    diag_in(g, xs1, CAP, 0, yb + d.t / 2, d.td, -1, 1, 0, d.t / 2)


@glyph("five", 0x35, sp="FF")
def five(g, d):
    W = d.gw(436, 1.1)
    t = d.t
    xs = d.gw(26, 0.3)
    ybt = CAP * 0.605
    ry = (ybt + OV) / 2
    rx = (W - xs * 0.3) / 2
    cx = W - rx
    band(g, cx, ybt - ry, rx, ry, 1, -1.64, d.so, t, d.so, d.tc)
    rect(g, xs, ybt - t, cx, ybt)
    rect(g, xs, ybt - t, xs + d.s, CAP)
    rect(g, xs, CAP - t, W - d.gw(12), CAP)


def six_sk(g, d):
    W = d.gw(456, 1.1)
    ryb = CAP * 0.315
    cyb = ryb - OV
    ring(g, W / 2, cyb, W / 2, ryb, d.so, d.tc)
    cyh = CAP * 0.5
    band(g, W / 2, cyh, W / 2, CAP + OV - cyh, 0.40, 2, d.so, d.tc, d.so, d.tc)
    rect(g, 0, cyb, d.so, cyh)
    return W


@glyph("six", 0x36, sp="FF")
def six(g, d):
    six_sk(g, d)


@glyph("nine", 0x39, sp="FF")
def nine(g, d):
    W = six_sk(g, d)
    rot180(g, W / 2, CAP / 2)


@glyph("seven", 0x37, sp="FF")
def seven(g, d):
    W = d.gw(436, 1.0)
    rect(g, 0, CAP - d.t, W, CAP)
    diag_in(g, W, CAP - d.t, W * 0.32, 0, d.td, -1, 0, d.t / 2)


@glyph("eight", 0x38, sp="FF")
def eight(g, d):
    W = d.gw(452, 1.1)
    tw = d.t
    yw = CAP * 0.555
    ryl = (yw + tw / 2 + OV) / 2
    ring(g, W / 2, ryl - OV, W / 2, ryl, d.so, tw, d.so, d.tc)
    ryu = (CAP + OV - yw + tw / 2) / 2
    ring(g, W / 2, CAP + OV - ryu, W / 2 - d.gw(26, 0.15), ryu, d.so, d.tc, d.so, tw)


# ----------------------------------------------------------- punctuation ---
def pdot(d):
    return d.s * (0.62 - 0.06 * d.hv) + 6     # dots grow slower than stems in the heavy weights


def comma_sk(g, d, x, y):
    """Comma with its dot centred on (x, y + r)."""
    r = pdot(d)
    dot(g, x, y + r, r)
    p0 = (x + r * 0.30, y + r)
    p1 = (x - r * 0.55, y - d.gw(128, 0.4))
    u_ = unit((p1[0] - p0[0], p1[1] - p0[1])); nn = (-u_[1], u_[0])
    diag(g, p0, p1, r * 1.02, nn, nn)


@glyph("period", 0x2E, sp="PP")
def period(g, d):
    r = pdot(d); dot(g, r, r, r)


@glyph("comma", 0x2C, sp="PP")
def comma(g, d):
    comma_sk(g, d, pdot(d), 0)


@glyph("colon", 0x3A, sp="PP")
def colon(g, d):
    r = pdot(d); dot(g, r, r, r); dot(g, r, XH - r, r)


@glyph("colon.tc", sp="PP")
def colon_tc(g, d):
    r = pdot(d)
    half = (XH - 2 * r) / 2
    dot(g, r, CAP / 2 - half, r); dot(g, r, CAP / 2 + half, r)


@glyph("semicolon", 0x3B, sp="PP")
def semicolon(g, d):
    r = pdot(d); comma_sk(g, d, r, 0); dot(g, r, XH - r, r)


@glyph("exclam", 0x21, sp="PP")
def exclam(g, d):
    r = pdot(d)
    rect(g, r - d.s * 0.52, 2 * r + d.gw(104, 0.3), r + d.s * 0.52, CAP)
    dot(g, r, r, r)


@glyph("question", 0x3F, sp="PP")
def question(g, d):
    W = d.gw(380, 1.0)
    r = pdot(d)
    ry = CAP * (0.27 - 0.012 * d.hv)
    rx = W / 2
    cy = CAP + OV - ry
    xq = W * 0.46
    geo = band_geo(W / 2, cy, rx, ry, d.so, d.tc, d.so, d.so)
    a = neck(g, geo, 2 * r + d.gw(104, 0.3) - 44 * d.hv, xq, -1.0, -0.25)
    band(g, W / 2, cy, rx, ry, 1.84, a, d.so, d.tc, d.so, d.so)
    dot(g, xq, r, r)


def qmark(g, d, x, w=None):
    w = d.s if w is None else w
    rect(g, x, CAP - d.gw(250, 0.3), x + w, CAP + 30)


@glyph("quotesingle", 0x27, sp="QQ")
def quotesingle(g, d):
    qmark(g, d, 0)


@glyph("quotedbl", 0x22, sp="QQ")
def quotedbl(g, d):
    qmark(g, d, 0); qmark(g, d, d.s + d.gw(70, 0.3))


def quote_r(g, d, x):
    """Raised comma: top of its dot at cap height + 30."""
    r = pdot(d)
    comma_sk(g, d, x, CAP + 30 - 2 * r)


def quote_l(g, d, x):
    r = pdot(d)
    st = len(g.items)
    comma_sk(g, d, x, CAP + 30 - 2 * r)
    yc = CAP + 30 - r - d.gw(64, 0.2)
    rot180(g, x, yc, st)


@glyph("quoteright", 0x2019, 0x2BC, sp="QQ")
def quoteright(g, d):
    quote_r(g, d, 0)


@glyph("quoteleft", 0x2018, 0x2BB, sp="QQ")
def quoteleft(g, d):
    quote_l(g, d, 0)


@glyph("quotedblright", 0x201D, sp="QQ")
def quotedblright(g, d):
    quote_r(g, d, 0); quote_r(g, d, 2 * pdot(d) + d.gw(52, 0.3))


@glyph("quotedblleft", 0x201C, sp="QQ")
def quotedblleft(g, d):
    quote_l(g, d, 0); quote_l(g, d, 2 * pdot(d) + d.gw(52, 0.3))


@glyph("quotesinglbase", 0x201A, sp="PP")
def quotesinglbase(g, d):
    comma_sk(g, d, 0, 0)


@glyph("quotedblbase", 0x201E, sp="PP")
def quotedblbase(g, d):
    comma_sk(g, d, 0, 0); comma_sk(g, d, 2 * pdot(d) + d.gw(52, 0.3), 0)


HY = 272


@glyph("hyphen", 0x2D, 0xAD, sp="PP")
def hyphen(g, d):
    rect(g, 0, HY - d.t / 2, d.gw(240, 0.6), HY + d.t / 2)


@glyph("endash", 0x2013, sp="AA")
def endash(g, d):
    rect(g, 0, HY - d.t / 2, 500, HY + d.t / 2)


@glyph("emdash", 0x2014, sp="AA")
def emdash(g, d):
    rect(g, 0, HY - d.t / 2, 948, HY + d.t / 2)


@glyph("underscore", 0x5F, sp="--")
def underscore(g, d):
    rect(g, 0, -120 - d.t / 2, 520, -120 + d.t / 2)


PT, PB = 770, -170          # parentheses, brackets, braces


@glyph("parenleft", 0x28, sp="PP")
def parenleft(g, d):
    ry = (PT - PB) / 2
    rx = d.gw(330, 0.6)
    band(g, rx, PB + ry, rx, ry, 1.30, 2.70, d.so, d.s * 0.9, d.so, d.s * 0.9, k=0.58)


@glyph("parenright", 0x29, sp="PP")
def parenright(g, d):
    parenleft(g, d); mirror(g)


@glyph("bracketleft", 0x5B, sp="PP")
def bracketleft(g, d):
    w = d.gw(150, 0.6)
    rect(g, 0, PB, d.s, PT); rect(g, 0, PT - d.t, w, PT); rect(g, 0, PB, w, PB + d.t)


@glyph("bracketright", 0x5D, sp="PP")
def bracketright(g, d):
    bracketleft(g, d); mirror(g)


@glyph("braceleft", 0x7B, sp="PP")
def braceleft(g, d):
    w = d.s * 0.95
    R = d.gw(64, 0.4)
    xm = R + w / 2
    ym = (PT + PB) / 2
    yt, yb = PT - w / 2, PB + w / 2
    (g.pen(w, "butt").M(xm + R + d.gw(56, 0.4), yt).L(xm + R, yt).arc(xm + R, yt - R, R, R, 1, 2, KO)
     .L(xm, ym + R).arc(xm - R, ym + R, R, R, 0, -1, KO))
    (g.pen(w, "butt").M(xm - R, ym).arc(xm - R, ym - R, R, R, 1, 0, KO)
     .L(xm, yb + R).arc(xm + R, yb + R, R, R, 2, 3, KO).L(xm + R + d.gw(56, 0.4), yb))


@glyph("braceright", 0x7D, sp="PP")
def braceright(g, d):
    braceleft(g, d); mirror(g)


@glyph("slash", 0x2F, sp="AA")
def slash(g, d):
    W = d.gw(340, 0.6)
    diag_in(g, 0, PB + 20, W, PT - 20, d.td * 0.92, 1, -1)


@glyph("backslash", 0x5C, sp="AA")
def backslash(g, d):
    slash(g, d); mirror(g)


@glyph("bar", 0x7C, sp="HH")
def bar(g, d):
    rect(g, 0, -200, d.s * 0.92, 800)


@glyph("brokenbar", 0xA6, sp="HH")
def brokenbar(g, d):
    rect(g, 0, -200, d.s * 0.92, 250); rect(g, 0, 350, d.s * 0.92, 800)


MA = 340


def mathw(d):
    return d.gw(440, 0.6)


def mth(fn):
    def wrapped(g, d):
        fn(g, d)
        g.tab = TAB(d)
    return wrapped


@glyph("plus", 0x2B, sp="MM")
@mth
def plus(g, d):
    W = mathw(d); t = d.t
    rect(g, 0, MA - t / 2, W, MA + t / 2); rect(g, W / 2 - t / 2, MA - W / 2, W / 2 + t / 2, MA + W / 2)


@glyph("minus", 0x2212, sp="MM")
@mth
def minus(g, d):
    W = mathw(d); rect(g, 0, MA - d.t / 2, W, MA + d.t / 2)


@glyph("equal", 0x3D, sp="MM")
@mth
def equal(g, d):
    W = mathw(d); t = d.t; gap = d.gw(140, 0.6)
    rect(g, 0, MA + gap / 2 - t / 2, W, MA + gap / 2 + t / 2)
    rect(g, 0, MA - gap / 2 - t / 2, W, MA - gap / 2 + t / 2)


@glyph("plusminus", 0xB1, sp="MM")
@mth
def plusminus(g, d):
    W = mathw(d); t = d.t
    hl, gp = W / 2 - 30, 0.5 * t + 14       # the gap under the plus grows with the stroke: a fixed
    y = MA + 50 + (gp + t - 70) / 2         # one closed up from Bold on; recentred on the math axis
    rect(g, 0, y - t / 2, W, y + t / 2); rect(g, W / 2 - t / 2, y - hl, W / 2 + t / 2, y + hl)
    rect(g, 0, y - hl - gp - t, W, y - hl - gp)


@glyph("multiply", 0xD7, sp="MM")
@mth
def multiply(g, d):
    W = mathw(d) * 0.78
    a, b = (0, MA - W / 2), (W, MA + W / 2)
    u_ = unit((W, W)); nn = (-u_[1], u_[0])
    diag(g, a, b, d.td * 0.92, nn, nn)
    nn2 = (u_[1], u_[0])
    diag(g, (0, MA + W / 2), (W, MA - W / 2), d.td * 0.92, nn2, nn2)


@glyph("divide", 0xF7, sp="MM")
@mth
def divide(g, d):
    W = mathw(d); r = pdot(d)
    rect(g, 0, MA - d.t / 2, W, MA + d.t / 2)
    dot(g, W / 2, MA + d.gw(150, 0.5), r); dot(g, W / 2, MA - d.gw(150, 0.5), r)


def chevron(g, d, x, y, w, h, t, miter=False):
    """< shape: point at (x, y), arms to (x + w, y +- h), ends cut vertically.
    miter: for steep ones (⟨ ⟩), whose inner corner otherwise cuts the point to half
    the stroke; the outer corner is mitred and blunted so the point is a full stroke thick."""
    if not miter:
        diag(g, (x, y), (x + w, y + h), t, VT, VT)
        diag(g, (x, y), (x + w, y - h), t, VT, VT)
        return
    al = math.atan2(h, w)
    e, v = t / 2 / math.sin(al), t / 2 / math.cos(al)
    xc = max(x - e, x + e - t)          # blunt the point to a full stroke across
    yc = (xc - (x - e)) * math.tan(al)  # half-height of the blunt end
    poly(g, [(xc, y + yc), (x + w, y + h + v), (x + w, y + h - v), (x + e, y),
             (x + w, y - h + v), (x + w, y - h - v), (xc, y - yc)])


@glyph("less", 0x3C, sp="MM")
@mth
def less(g, d):
    W = mathw(d)
    chevron(g, d, 0, MA, W, W * 0.42, d.td * 0.92)


@glyph("greater", 0x3E, sp="MM")
@mth
def greater(g, d):
    less(g, d); mirror(g)


@glyph("logicalnot", 0xAC, sp="MM")
@mth
def logicalnot(g, d):
    W = mathw(d)
    rect(g, 0, MA - d.t / 2 + 40, W, MA + d.t / 2 + 40)
    rect(g, W - d.s, MA - 120, W, MA + 40)


@glyph("asciicircum", 0x5E, sp="AA")
def asciicircum(g, d):
    W = d.gw(400, 0.8)
    diag_in(g, 0, CAP * 0.42, W / 2, CAP, d.td * 0.9, 1, 0)
    diag_in(g, W / 2, CAP, W, CAP * 0.42, d.td * 0.9, 0, -1)


@glyph("asciitilde", 0x7E, sp="AA")
def asciitilde(g, d):
    W = d.gw(440, 0.6)
    aa = d.gw(54, 0.3)
    (g.pen(d.s * (0.92 - 0.10 * d.hv), "butt").M(0, MA - aa * 0.5).C(W * 0.12, MA + aa * 1.3, W * 0.36, MA + aa * 1.3, W / 2, MA)
     .C(W * 0.64, MA - aa * 1.3, W * 0.88, MA - aa * 1.3, W, MA + aa * 0.5))


@glyph("asterisk", 0x2A, sp="AA")
def asterisk(g, d):
    L = d.gw(150, 0.3)
    cx, cy = L, CAP - L - 10
    t = d.s * 0.86
    for k_ in range(5):
        a_ = math.radians(90 + 72 * k_)
        p1 = (cx + L * math.cos(a_), cy + L * math.sin(a_))
        u_ = unit((p1[0] - cx, p1[1] - cy)); nn = (-u_[1], u_[0])
        diag(g, (cx, cy), p1, t, nn, nn)


@glyph("numbersign", 0x23, sp="AA")
def numbersign(g, d):
    W = d.gw(520, 0.8)
    t = d.t
    y1, y2 = 220, 460
    rect(g, 0, y1 - t / 2, W, y1 + t / 2); rect(g, 0, y2 - t / 2, W, y2 + t / 2)
    for x0 in (W * 0.28, W * 0.62):
        diag(g, (x0 - 40, 0), (x0 + 40, CAP), d.s * 0.92)


PCT_RR, PCT_RY, PCT_W = 124, 0.235, 0.9   # % ‰ rings: ~47% of cap height, near stem weight


@glyph("percent", 0x25, sp="AA")
def percent(g, d):
    # rings at 40% of the cap height in a lighter stroke read as superiors beside full figures
    # ("100°/o"); larger and nearer stem weight, they hold up in UI sizes like "98%"
    W = d.gw(700, 1.6)
    rr, ry = d.gw(PCT_RR, 0.4), CAP * PCT_RY
    w_ = d.s * PCT_W
    ring(g, rr, CAP - ry, rr, ry, w_, w_ * 0.92)
    ring(g, W - rr, ry - OV, rr, ry, w_, w_ * 0.92)
    diag_in(g, W - rr * 1.1, CAP, rr * 1.1, 0, d.td * 0.86, -1, 1)


@glyph("ampersand", 0x26, sp="OA")
def ampersand(g, d):
    W = d.gw(610, 1.4)
    w = d.s * 0.98
    h = w / 2
    rxu, ryu = d.gw(118, 0.4), CAP * 0.19
    cxu, cyu = d.gw(250, 0.6), CAP + OV - h - ryu
    rxl, ryl = d.gw(205, 0.5), CAP * 0.30
    cxl, cyl = rxl + h, ryl - OV + h
    p0 = pt(cxu, cyu, rxu, ryu, 2.62)
    pen = g.pen(w, "butt")
    pen.M(W - h * 0.2, 0 + h * 0.0).L(*p0).arc(cxu, cyu, rxu, ryu, 2.62, -0.42)
    p1 = pt(cxl, cyl, rxl, ryl, 1.70)
    pen.L(*p1).arc(cxl, cyl, rxl, ryl, 1.70, 3.58)
    pen.L(W - h * 0.2, CAP * 0.42)


@glyph("at", 0x40, sp="OO")
def at(g, d):
    W = d.gw(900, 1.6)
    w = d.s * 0.86
    cy = 280
    ry = 430
    band(g, W / 2, cy, W / 2, ry, 0, 3.64, w, w * 0.9)
    rxi, ryi = d.gw(140, 0.3), d.gw(168, 0.2)
    xr = W * 0.66                      # right edge of the inner stem
    ring(g, xr - rxi, cy, rxi, ryi, w * 0.5, w * 0.9, w, w * 0.9)
    rect(g, xr - w, cy - ryi, xr, cy + ryi - OV)
    xm = xr - w / 2
    band(g, xm, cy, W - xm, ryi, 3, 4, w, w * 0.9, w, w * 0.9)


@glyph("dollar", 0x24, sp="AA")
def dollar(g, d):
    W = d.gw(470, 1.1)
    s_curve(g, d, 0, W, 50 - OV, CAP - 50 + OV, rxf=0.95, spine=d.s * 0.94)
    w = d.s * 0.80
    rect(g, W / 2 - w / 2, -90, W / 2 + w / 2, 50); rect(g, W / 2 - w / 2, CAP - 60, W / 2 + w / 2, CAP + 90)
    g.tab = TAB(d)


@glyph("cent", 0xA2, sp="AA")
def cent(g, d):
    W = d.gw(400, 1.0)
    band(g, W / 2, XH / 2 + 40, W / 2, XH / 2 + OV, 0.40, 3.62, d.so, d.tc)
    w = d.s * 0.80
    rect(g, W / 2 - w / 2, 40 - 110, W / 2 + w / 2, XH + 40 + 110)
    g.tab = TAB(d)


@glyph("sterling", 0xA3, sp="AA")
def sterling(g, d):
    W = d.gw(470, 1.1)
    xs = d.gw(80, 0.5)
    rx, ry = d.gw(150, 0.5), CAP * 0.26
    cy = CAP + OV - ry
    band(g, xs + rx, cy, rx, ry, 2, 0.40, d.s, d.tc, d.s, d.tc)
    rect(g, xs, d.t * 0.5, xs + d.s, cy)
    rect(g, 0, CAP * 0.43 - d.t / 2, xs + d.s + d.gw(150, 0.3), CAP * 0.43 + d.t / 2)
    rect(g, 0, 0, W, d.t)
    g.tab = TAB(d)


@glyph("yen", 0xA5, sp="AA")
def yen(g, d):
    W = d.gw(560, 1.4)
    s = d.s
    ym = CAP * 0.46
    xm = W / 2
    cl, cr = 0, W
    for _ in range(6):
        cl = hx_of(d.td, xm - cl, CAP - ym)
        cr = W - hx_of(d.td, cr - xm, CAP - ym)
    diag(g, (cl, CAP), (xm, ym), d.td, HZ, VT)
    diag(g, (cr, CAP), (xm, ym), d.td, HZ, VT)
    rect(g, xm - s / 2, 0, xm + s / 2, ym)
    for yy in (CAP * 0.36, CAP * 0.18):
        rect(g, W * 0.17, yy - d.t * 0.45, W * 0.83, yy + d.t * 0.45)
    g.tab = TAB(d)


@glyph("Euro", 0x20AC, sp="AA")
def euro(g, d):
    W = d.gw(560, 1.2)
    band(g, W / 2 + 40, CAP / 2, W / 2, CAP / 2 + OV, 0.32, 3.70, d.so, d.tc)
    for yy in (CAP * 0.42, CAP * 0.58):
        rect(g, 0, yy - d.t * 0.45, W * 0.62, yy + d.t * 0.45)
    g.tab = TAB(d)


@glyph("currency", 0xA4, sp="AA")
def currency(g, d):
    R = d.gw(160, 0.5)
    c_ = R + 80
    w = d.s * 0.82
    ring(g, c_, MA, R, R, w, w)
    for a_ in (45, 135, 225, 315):
        u_ = (math.cos(math.radians(a_)), math.sin(math.radians(a_)))
        nn = (-u_[1], u_[0])
        p0 = (c_ + u_[0] * (R - w / 2), MA + u_[1] * (R - w / 2))
        p1 = (c_ + u_[0] * (R + 70), MA + u_[1] * (R + 70))
        diag(g, p0, p1, w, nn, nn)
    g.tab = TAB(d)


@glyph("degree", 0xB0, sp="AA")
def degree(g, d):
    R = d.gw(96, 0.3)
    w_ = d.s * (0.78 - 0.18 * d.hv)
    ring(g, R, CAP - R, R, R, w_, w_ * 0.95)


@glyph("periodcentered", 0xB7, sp="PP")
def periodcentered(g, d):
    r = pdot(d); dot(g, r, HY, r)


@glyph("bullet", 0x2022, sp="PP")
def bullet(g, d):
    r = pdot(d) * 1.45; dot(g, r, HY, r)


@glyph("ellipsis", 0x2026, sp="PP")
def ellipsis(g, d):
    r = pdot(d)
    gap = d.gw(120, 0.2)
    for k_ in range(3):
        dot(g, r + k_ * (2 * r + gap), r, r)


def guil(g, d, x, rev=False):
    st = len(g.items)
    w, h = d.gw(150, 0.4), d.gw(150, 0.2)
    chevron(g, d, x, XH / 2, w, h, d.td * 0.86, miter=True)
    if rev:
        xform(g, lambda x_, y_: (2 * x + w - x_, y_), st)


@glyph("guilsinglleft", 0x2039, sp="PP")
def guilsinglleft(g, d):
    guil(g, d, 0)


@glyph("guilsinglright", 0x203A, sp="PP")
def guilsinglright(g, d):
    guil(g, d, 0, True)


@glyph("guillemotleft", 0xAB, sp="PP")
def guillemotleft(g, d):
    guil(g, d, 0); guil(g, d, d.gw(170, 0.9))


@glyph("guillemotright", 0xBB, sp="PP")
def guillemotright(g, d):
    guil(g, d, 0, True); guil(g, d, d.gw(170, 0.9), True)


@glyph("exclamdown", 0xA1, sp="PP")
def exclamdown(g, d):
    exclam(g, d); rot180(g, pdot(d), XH / 2 + (CAP - XH) / 2 - 90)


@glyph("questiondown", 0xBF, sp="PP")
def questiondown(g, d):
    question(g, d); rot180(g, d.gw(380, 1.0) / 2, XH / 2 + (CAP - XH) / 2 - 90)


@glyph("dagger", 0x2020, sp="AA")
def dagger(g, d):
    W = d.gw(400, 0.8)
    rect(g, W / 2 - d.s / 2, -120, W / 2 + d.s / 2, CAP)
    rect(g, 0, CAP * 0.66 - d.t / 2, W, CAP * 0.66 + d.t / 2)


@glyph("daggerdbl", 0x2021, sp="AA")
def daggerdbl(g, d):
    dagger(g, d)
    W = d.gw(400, 0.8)
    rect(g, 0, CAP * 0.10 - d.t / 2, W, CAP * 0.10 + d.t / 2)


@glyph("section", 0xA7, sp="AA")
def section(g, d):
    W = d.gw(420, 1.0)

    def sk(g_, d_):
        s_curve(g_, d_, 0, W, CAP * 0.24, CAP + OV, rxf=0.95, spine=d_.s * 0.9)
        s_curve(g_, d_, 0, W, -OV - 100, CAP * 0.76 - 100, rxf=0.95, spine=d_.s * 0.9)
    # the two interlocking S's get lighter past Regular: at full weight their counters closed
    # into a blot from Bold on
    small(g, d, sk, 1, 0, 0, 1 - 0.2 * min(1, max(0, (d.sw - 76) / 46)))


@glyph("paragraph", 0xB6, sp="HH")
def paragraph(g, d):
    W = d.gw(500, 0.8)
    x1, x2 = W * 0.52, W - d.s
    rect(g, x1, -120, x1 + d.s * 0.9, CAP); rect(g, x2, -120, W, CAP)
    rect(g, x1, CAP - d.t, W, CAP)
    ry = CAP * 0.24
    g.fpen().M(x1 + 1, CAP).arc(x1, CAP - ry, x1, ry, 1, 3, KO).Z()


def arrow(g, d, W):
    t = d.t
    hd = d.gw(200, 0.3)
    rect(g, 0, MA - t / 2, W - t * 0.5, MA + t / 2)
    diag(g, (W, MA), (W - hd, MA + hd), d.td * 0.92, VT, unit((1, 1)))
    diag(g, (W, MA), (W - hd, MA - hd), d.td * 0.92, VT, unit((1, -1)))


@glyph("arrowright", 0x2192, sp="AA")
def arrowright(g, d):
    arrow(g, d, d.gw(620, 0.6))


@glyph("arrowleft", 0x2190, sp="AA")
def arrowleft(g, d):
    arrow(g, d, d.gw(620, 0.6)); mirror(g)


@glyph("arrowup", 0x2191, sp="AA")
def arrowup(g, d):
    W = d.gw(620, 0.6)
    arrow(g, d, W)
    xform(g, lambda x_, y_: (MA - y_, x_ - W / 2 + MA + 20))


@glyph("arrowdown", 0x2193, sp="AA")
def arrowdown(g, d):
    W = d.gw(620, 0.6)
    arrow(g, d, W)
    xform(g, lambda x_, y_: (y_ - MA, W / 2 - x_ + MA - 20))


# --------------------------------------------------- small and raised forms --
def small(g, d, name, sc, dx, dy, swf=1.35, sw=None):
    # small forms are drawn heavier, then scaled down (the figures pass their own stroke: see fig_sw)
    d2 = D(sw if sw is not None else d.sw * swf * (1 - 0.18 * d.hv))
    sub = M.G(d2)
    (REG[name] if isinstance(name, str) else name)(sub, d2)
    st = len(g.items)
    g.items.extend(sub.items)
    xform(g, lambda x_, y_: (x_ * sc + dx, y_ * sc + dy), st, ws=sc)
    return ink(g.items[st:])


SUPS, SUPY = 0.60, CAP * 0.40


def fig_sw(d):
    """Stroke the superior, inferior and fraction figures are drawn at before they are scaled down: 1.35 times
    the text's up to about Regular, then rising a third as fast, so their counters stay open in the heavy
    weights (drawn at 1.35 times all the way, the Bold superiors were already as heavy as Black)."""
    x = d.sw * 1.35
    return x if x <= 110 else 110 + (x - 110) * 0.35


@glyph("onesuperior", 0xB9, sp="AA")
def onesuperior(g, d):
    small(g, d, "one", SUPS, 0, SUPY, sw=fig_sw(d))


@glyph("twosuperior", 0xB2, sp="AA")
def twosuperior(g, d):
    small(g, d, "two", SUPS, 0, SUPY, sw=fig_sw(d))


@glyph("threesuperior", 0xB3, sp="AA")
def threesuperior(g, d):
    small(g, d, "three", SUPS, 0, SUPY, sw=fig_sw(d))


def fraction(nu, de):
    def fn(g, d):
        b1 = small(g, d, nu, SUPS, 0, SUPY, sw=fig_sw(d))
        x0 = b1[1] + d.gw(20, 0.2)
        diag_in(g, x0, 0, x0 + d.gw(300, 0.3), CAP, d.td * 0.8, 1, -1)
        st = len(g.items)
        small(g, d, de, SUPS, 0, 0, sw=fig_sw(d))
        b2 = ink(g.items[st:])
        sh = x0 + d.gw(300, 0.3) + d.gw(20, 0.2) - b2[0]
        xform(g, lambda x_, y_: (x_ + sh, y_), st)
    return fn


register("onequarter", 0xBC, fraction("one", "four"), "AA")
register("onehalf", 0xBD, fraction("one", "two"), "AA")
register("threequarters", 0xBE, fraction("three", "four"), "AA")


@glyph("ordfeminine", 0xAA, sp="AA")
def ordfeminine(g, d):
    b_ = small(g, d, "a", 0.62, 0, CAP - XH * 0.62, 1.3)
    ord_rule(g, d, b_, CAP - XH * 0.62)


@glyph("ordmasculine", 0xBA, sp="AA")
def ordmasculine(g, d):
    b_ = small(g, d, "o", 0.62, 0, CAP - XH * 0.62, 1.3)
    ord_rule(g, d, b_, CAP - XH * 0.62)


def ord_rule(g, d, b_, y0, sh=0):
    """The rule under ª º №: its gap grows with the stroke (a fixed one nearly closed at ExtraBold)."""
    top = y0 - OV * 0.62 - (0.36 * d.s + 20)
    rect(g, b_[0] + sh, top - d.t * 0.8, b_[1] + sh, top)


@glyph("copyright", 0xA9, sp="OO")
def copyright_(g, d):
    R = d.gw(372, 0.5)
    w = d.s * 0.72
    ring(g, R, CAP / 2, R, R + OV, w, w * 0.94)
    st = len(g.items)
    b_ = small(g, d, "C", 0.48, 0, 0, 1.1)
    sh = (R - (b_[0] + b_[1]) / 2, CAP / 2 - CAP * 0.48 / 2)
    xform(g, lambda x_, y_: (x_ + sh[0], y_ + sh[1]), st)


@glyph("registered", 0xAE, sp="OO")
def registered(g, d):
    R = d.gw(372, 0.5)
    w = d.s * 0.72
    ring(g, R, CAP / 2, R, R + OV, w, w * 0.94)
    st = len(g.items)
    b_ = small(g, d, "R", 0.48, 0, 0, 1.1)
    sh = (R - (b_[0] + b_[1]) / 2 + 8, CAP / 2 - CAP * 0.48 / 2)
    xform(g, lambda x_, y_: (x_ + sh[0], y_ + sh[1]), st)


@glyph("trademark", 0x2122, sp="AA")
def trademark(g, d):
    sc = 0.42
    b_ = small(g, d, "T", sc, 0, CAP * (1 - sc), 1.35)
    st = len(g.items)
    b2 = small(g, d, "M", sc, 0, CAP * (1 - sc), 1.35)
    sh = b_[1] + d.gw(40, 0.3) - b2[0]
    xform(g, lambda x_, y_: (x_ + sh, y_), st)


@glyph("mu", 0xB5, sp="HH")
def mu(g, d):
    u(g, d)
    rect(g, 0, DESC, d.s, XH * 0.5)


# ------------------------------------------------------------- accents ----
def acc_t(d):
    return d.s * (0.86 - 0.12 * d.hv)     # accents lighten past Bold so they don't blot


def accent(g, d, kind, cx, case="lower", base=""):
    if "+" in kind:
        return stacked(g, d, kind, cx, case, base)
    t = acc_t(d)
    if case == "upper":
        y0, hgt, sc = CAP + 66, 118, 0.78
    elif case == "asc":
        y0, hgt, sc = ASC + 50, 112, 0.74
    else:
        y0, hgt, sc = XH + 86, 156, 1.0
    r = pdot(d) * 0.94
    if kind in ("acute", "grave"):
        sg = 1 if kind == "acute" else -1
        p0, p1 = (cx - sg * 50 * sc, y0), (cx + sg * 64 * sc, y0 + hgt)
        u_ = unit((p1[0] - p0[0], p1[1] - p0[1])); nn = (-u_[1], u_[0])
        diag(g, p0, p1, t * 1.02, HZ, nn)
    elif kind == "hungarumlaut":
        for dx in (-74 - 18 * d.hv, 74 + 18 * d.hv):
            p0, p1 = (cx + dx - 46 * sc, y0), (cx + dx + 58 * sc, y0 + hgt)
            u_ = unit((p1[0] - p0[0], p1[1] - p0[1])); nn = (-u_[1], u_[0])
            diag(g, p0, p1, t, HZ, nn)
    elif kind in ("circumflex", "caron"):
        wc = d.gw(122, 0.4)
        hh = hgt * 0.86
        if kind == "circumflex":
            diag_in(g, cx - wc, y0, cx, y0 + hh, t, 1, 0); diag_in(g, cx, y0 + hh, cx + wc, y0, t, 0, -1)
        else:
            diag_in(g, cx - wc, y0 + hh, cx, y0, t, 1, 0); diag_in(g, cx, y0, cx + wc, y0 + hh, t, 0, -1)
    elif kind == "dieresis":
        sep = r + d.gw(62, 0.4)
        dot(g, cx - sep, y0 + r, r); dot(g, cx + sep, y0 + r, r)
    elif kind == "dotaccent":
        dot(g, cx, y0 + r, r)
    elif kind == "ring":
        rx = d.gw(86 if case == "lower" else 80, 0.42)
        ry = rx * (1 if case == "lower" else 0.84)
        w_ = t * 0.62
        ring(g, cx, y0 + ry - 4, rx, ry, w_, w_ * 0.9)
    elif kind == "tilde":
        aa = 40 * sc
        wt = d.gw(130, 0.4)
        yy = y0 + (46 + 16 * d.hv) * sc
        (g.pen(t * 0.92, "butt").M(cx - wt, yy - aa * 0.5).C(cx - wt * 0.75, yy + aa * 1.3, cx - wt * 0.28, yy + aa * 1.3, cx, yy)
         .C(cx + wt * 0.28, yy - aa * 1.3, cx + wt * 0.75, yy - aa * 1.3, cx + wt, yy + aa * 0.5))
    elif kind == "macron":
        rect(g, cx - d.gw(120, 0.3), y0 + 30 * sc, cx + d.gw(120, 0.3), y0 + 30 * sc + t * 0.92)
    elif kind == "breve":
        rx = d.gw(110, 0.3)
        ry = 76 * sc + t * 0.4
        band(g, cx, y0 + ry, rx, ry, 2.06, 3.94, t, t * 0.9)
    elif kind == "cedilla":
        w_ = t * 0.84
        rect(g, cx - w_ / 2, -70, cx + w_ / 2, 6)
        band(g, cx - 6, -128, 82, 66 + w_ / 2, 1, -1.74, w_, w_ * 0.9)
    elif kind == "ogonek":
        # the curl grows with its stroke (a fixed one folded shut from Medium on), and its
        # top runs a good part of the stroke into the letter (it only grazed round bottoms: ę)
        w_ = t * (0.84 - 0.14 * d.hv)
        rx, ry = max(82, w_ * 1.15 + 12), max(110, w_ * 1.25 + 30)
        band(g, cx, w_ * 0.6 - ry, rx, ry, 1.0, 3.52, w_, w_ * 0.9)
    elif kind == "commabelow":
        st = len(g.items)
        comma_sk(g, d, cx, -54 - pdot(d) * 2)
        xform(g, lambda x_, y_: (cx + (x_ - cx) * 0.68, -54 + (y_ + 54) * 0.68), st)
    elif kind == "commaabove":
        st = len(g.items)
        comma_sk(g, d, cx, -54 - pdot(d) * 2)
        xform(g, lambda x_, y_: (cx - (x_ - cx) * 0.68, y0 - 10 - (y_ + 54) * 0.68), st)
    elif kind == "tonos":        # Greek: steeper than the acute
        p0, p1 = (cx - 20 * sc, y0), (cx + 40 * sc, y0 + hgt)
        u_ = unit((p1[0] - p0[0], p1[1] - p0[1])); nn = (-u_[1], u_[0])
        diag(g, p0, p1, t * 1.02, HZ, nn)
    elif kind == "dialytikatonos":
        sep = r + d.gw(92, 0.4)
        dot(g, cx - sep, y0 + r, r); dot(g, cx + sep, y0 + r, r)
        accent(g, d, "tonos", cx, case, base)
    elif kind == "hookabove":    # Vietnamese
        # the curl grows with its stroke, or its counter closes up from Medium on;
        # where it outgrows the accent height it rises, keeping a short stem below
        w_ = t * 0.74
        rx = max(d.gw(60, 0.3), w_ * 1.5) * (1 if case == "lower" else 0.92)
        ry = rx * (0.9 if case == "lower" else 0.8)
        yc = y0 + max(hgt - ry, ry + w_ * 0.36)
        band(g, cx, yc, rx, ry, 1.70, -1, w_, w_ * 0.9)
        rect(g, cx - w_ / 2, y0, cx + w_ / 2, yc - ry + w_ * 0.9)   # level with the inside of the curl
    elif kind == "dotbelow":
        dot(g, cx, -d.gw(62, 0.2) - r, r)
    elif kind == "horn":
        horn(g, d, cx, 0)
    elif kind == "caronalt":     # apostrophe-like caron after d l t L
        st = len(g.items)
        top = (ASC if case != "upper" else CAP) + 30
        comma_sk(g, d, cx, top - 2 * pdot(d))
        xform(g, lambda x_, y_: (cx + (x_ - cx) * 0.86, top + (y_ - top) * 0.86), st)


def stacked(g, d, kind, cx, case, base):
    """Two accents on one letter (Vietnamese): the second sits above the
    first, or, beside a circumflex, to its upper right (acute, hook) or upper
    left (grave), a little smaller."""
    k1, k2 = kind.split("+")
    accent(g, d, k1, cx, case, base)
    if k2 == "dotbelow":
        return accent(g, d, k2, cx, case, base)
    st = len(g.items)
    accent(g, d, k2, cx, case, base)
    up = case == "upper"
    y0 = CAP + 66 if up else XH + 86
    sc = 0.78 if up else 1.0
    if k1 == "circumflex":
        hh = (118 if up else 156) * 0.86
        wc = d.gw(122, 0.4)
        if k2 == "tilde":
            dx, dy, k_ = 0, hh + d.gw(26, 0.2), 0.92
        else:
            side = -1 if k2 == "grave" else 1
            dx, dy, k_ = side * (wc + d.gw(36, 0.3)), hh * 0.42, 0.84
    else:                                   # breve
        dx, dy, k_ = 0, 76 * sc + acc_t(d) * 0.4 + d.gw(28, 0.2), 0.92
    xform(g, lambda x_, y_: (cx + dx + (x_ - cx) * k_, y0 + dy + (y_ - y0) * k_), st, ws=k_)
    # then clear of the first: placed by numbers alone the two came within a few units
    ux = 0 if dx == 0 else (0.5 if dx > 0 else -0.5)
    M.keep_clear(g, st, 0.22 * d.s + 12, ux, math.sqrt(1 - ux * ux), step=2)


def horn(g, d, x, y):
    """Vietnamese horn: a short curved stroke leaving a letter at (x, y) and
    rising to the right."""
    r = d.gw(74, 0.3)
    # never thicker than its radius: an inside-out inner edge left slivers in the VF past Bold
    e_, n_ = min(d.so * 0.86, r - 6), min(d.tc * 0.86, r - 6)
    band(g, x, y + r, r, r, -1, 0.70, e_, n_, e_, n_)


def ink_center(g, n):
    b_ = ink(g.items[:n])
    return (b_[0] + b_[1]) / 2


def acc_x(g, d, base, kind, bx):
    """Where an accent of this kind centres on a base drawn in g (ink bx)."""
    cx = getattr(g, "anchor", None)
    if cx is None:
        cx = (bx[0] + bx[1]) / 2
    if kind == "ogonek":
        # e: under the flatter part of its bowl, where the ogonek can run well into it
        cx = bx[1] - (d.gw(130, 0.5) if base == "e" else d.gw(90, 0.5) if base == "E" else d.s * 0.45)
        if base in ("U",):
            cx = (bx[0] + bx[1]) / 2 + 40
    return cx


def composite(base, kind, where=None):
    def fn(g, d):
        REG[base](g, d)
        n0 = len(g.items)
        if not hasattr(g, "nsp"):
            g.nsp = n0
        bx = ink(g.items[:n0])
        cx = acc_x(g, d, base, kind, bx)
        case = "upper" if is_upper(base) else ("asc" if base in ("l", "h", "k", "b", "d") else "lower")
        if kind == "caronalt":
            cx = bx[1] + d.gw(70, 0.3)
            if base == "t":
                cx = g.anchor + d.s / 2 + d.gw(60, 0.3)
            if base == "l":
                cx = d.s + d.gw(60, 0.3)
            if base == "L":
                cx = d.s + d.gw(70, 0.3)
        if kind == "cedilla" and base in ("T", "t"):
            cx = g.anchor
        if kind == "tonoscap":
            # placed by its right edge, clear of the letter: placed by its centre line,
            # half its stroke landed on the capital's top-left corner
            t_ = acc_t(d) * 1.02
            dx_, dy_ = d.gw(66, 0.2), d.gw(150, 0.2) + 20
            x1 = bx[0] - d.gw(34, 0.3) - t_ / 2 * math.hypot(dx_, dy_) / dy_
            p0, p1 = (x1 - dx_, CAP + 20 - dy_), (x1, CAP + 20)
            u_ = unit((p1[0] - p0[0], p1[1] - p0[1])); nn = (-u_[1], u_[0])
            diag(g, p0, p1, acc_t(d) * 1.02, HZ, nn)
            g.nsp = len(g.items)
            return
        accent(g, d, kind, cx, case, base)
        if kind == "caronalt":
            # clear of the stem at every weight: at Black it ran within a few units of ľ
            M.keep_clear(g, n0, 0.28 * d.s + 12)
            g.nsp = len(g.items)
    return fn


_COMP = [
    ("A", [("grave", 0xC0), ("acute", 0xC1), ("circumflex", 0xC2), ("tilde", 0xC3), ("dieresis", 0xC4),
           ("ring", 0xC5), ("macron", 0x100), ("breve", 0x102), ("ogonek", 0x104)]),
    ("C", [("cedilla", 0xC7), ("acute", 0x106), ("caron", 0x10C), ("dotaccent", 0x10A)]),
    ("D", [("caron", 0x10E)]),
    ("E", [("grave", 0xC8), ("acute", 0xC9), ("circumflex", 0xCA), ("dieresis", 0xCB), ("macron", 0x112),
           ("dotaccent", 0x116), ("ogonek", 0x118), ("caron", 0x11A)]),
    ("G", [("breve", 0x11E), ("commabelow", 0x122), ("dotaccent", 0x120)]),
    ("I", [("grave", 0xCC), ("acute", 0xCD), ("circumflex", 0xCE), ("dieresis", 0xCF), ("macron", 0x12A),
           ("ogonek", 0x12E), ("dotaccent", 0x130)]),
    ("K", [("commabelow", 0x136)]),
    ("L", [("acute", 0x139), ("commabelow", 0x13B), ("caronalt", 0x13D)]),
    ("N", [("tilde", 0xD1), ("acute", 0x143), ("commabelow", 0x145), ("caron", 0x147)]),
    ("O", [("grave", 0xD2), ("acute", 0xD3), ("circumflex", 0xD4), ("tilde", 0xD5), ("dieresis", 0xD6),
           ("macron", 0x14C), ("hungarumlaut", 0x150)]),
    ("R", [("acute", 0x154), ("commabelow", 0x156), ("caron", 0x158)]),
    ("S", [("acute", 0x15A), ("cedilla", 0x15E), ("caron", 0x160), ("commabelow", 0x218)]),
    ("T", [("cedilla", 0x162), ("caron", 0x164), ("commabelow", 0x21A)]),
    ("U", [("grave", 0xD9), ("acute", 0xDA), ("circumflex", 0xDB), ("dieresis", 0xDC), ("macron", 0x16A),
           ("ring", 0x16E), ("hungarumlaut", 0x170), ("ogonek", 0x172)]),
    ("W", [("circumflex", 0x174)]),
    ("Y", [("acute", 0xDD), ("dieresis", 0x178), ("circumflex", 0x176)]),
    ("Z", [("acute", 0x179), ("dotaccent", 0x17B), ("caron", 0x17D)]),
    ("a", [("grave", 0xE0), ("acute", 0xE1), ("circumflex", 0xE2), ("tilde", 0xE3), ("dieresis", 0xE4),
           ("ring", 0xE5), ("macron", 0x101), ("breve", 0x103), ("ogonek", 0x105)]),
    ("c", [("cedilla", 0xE7), ("acute", 0x107), ("caron", 0x10D), ("dotaccent", 0x10B)]),
    ("d", [("caronalt", 0x10F)]),
    ("e", [("grave", 0xE8), ("acute", 0xE9), ("circumflex", 0xEA), ("dieresis", 0xEB), ("macron", 0x113),
           ("dotaccent", 0x117), ("ogonek", 0x119), ("caron", 0x11B)]),
    ("g", [("breve", 0x11F), ("commaabove", 0x123), ("dotaccent", 0x121)]),
    ("dotlessi", [("grave", 0xEC), ("acute", 0xED), ("circumflex", 0xEE), ("dieresis", 0xEF), ("macron", 0x12B)]),
    ("i", [("ogonek", 0x12F)]),
    ("k", [("commabelow", 0x137)]),
    ("l", [("acute", 0x13A), ("commabelow", 0x13C), ("caronalt", 0x13E)]),
    ("n", [("tilde", 0xF1), ("acute", 0x144), ("commabelow", 0x146), ("caron", 0x148)]),
    ("o", [("grave", 0xF2), ("acute", 0xF3), ("circumflex", 0xF4), ("tilde", 0xF5), ("dieresis", 0xF6),
           ("macron", 0x14D), ("hungarumlaut", 0x151)]),
    ("r", [("acute", 0x155), ("commabelow", 0x157), ("caron", 0x159)]),
    ("s", [("acute", 0x15B), ("cedilla", 0x15F), ("caron", 0x161), ("commabelow", 0x219)]),
    ("t", [("cedilla", 0x163), ("caronalt", 0x165), ("commabelow", 0x21B)]),
    ("u", [("grave", 0xF9), ("acute", 0xFA), ("circumflex", 0xFB), ("dieresis", 0xFC), ("macron", 0x16B),
           ("ring", 0x16F), ("hungarumlaut", 0x171), ("ogonek", 0x173)]),
    ("w", [("circumflex", 0x175)]),
    ("y", [("acute", 0xFD), ("dieresis", 0xFF), ("circumflex", 0x177)]),
    ("z", [("acute", 0x17A), ("dotaccent", 0x17C), ("caron", 0x17E)]),
]
# the rest of Latin Extended-A (Esperanto, Maltese, Sami, Guarani ...), Welsh
# w and y accents, and the Danish / Faroese accented AE and O slash
_COMP += [
    ("C", [("circumflex", 0x108)]), ("c", [("circumflex", 0x109)]),
    ("E", [("breve", 0x114), ("tilde", 0x1EBC)]), ("e", [("breve", 0x115), ("tilde", 0x1EBD)]),
    ("G", [("circumflex", 0x11C)]), ("g", [("circumflex", 0x11D)]),
    ("H", [("circumflex", 0x124)]), ("h", [("circumflex", 0x125)]),
    ("I", [("tilde", 0x128), ("breve", 0x12C)]), ("dotlessi", [("tilde", 0x129), ("breve", 0x12D)]),
    ("J", [("circumflex", 0x134)]), ("uni0237", [("circumflex", 0x135)]),
    ("O", [("breve", 0x14E)]), ("o", [("breve", 0x14F)]),
    ("S", [("circumflex", 0x15C)]), ("s", [("circumflex", 0x15D)]),
    ("U", [("tilde", 0x168), ("breve", 0x16C)]), ("u", [("tilde", 0x169), ("breve", 0x16D)]),
    ("W", [("grave", 0x1E80), ("acute", 0x1E82), ("dieresis", 0x1E84)]),
    ("w", [("grave", 0x1E81), ("acute", 0x1E83), ("dieresis", 0x1E85)]),
    ("Y", [("grave", 0x1EF2), ("tilde", 0x1EF8)]), ("y", [("grave", 0x1EF3), ("tilde", 0x1EF9)]),
    ("AE", [("acute", 0x1FC)]), ("ae", [("acute", 0x1FD)]),
    ("Oslash", [("acute", 0x1FE)]), ("oslash", [("acute", 0x1FF)]),
]
BASE_OF = {}


def _register_composites():
    for base, accs in _COMP:
        for kind, cp in accs:
            nm = uname(cp)
            register(nm, cp, composite(base, kind), SPACE[base])
            b_ = {"uni0237": "j", "i": "dotlessi"}.get(base, base)     # kerned with j, ı
            BASE_OF[nm] = BASE_OF.get(b_, b_)


# spacing accents
def spacing_accent(kind, case="lower"):
    def fn(g, d):
        accent(g, d, kind, 0, case)
        if kind in ("cedilla", "ogonek"):
            pass
    return fn


for _nm, _u, _k in [("grave", 0x60, "grave"), ("acute", 0xB4, "acute"), ("dieresis", 0xA8, "dieresis"),
                    ("macron", 0xAF, "macron"), ("cedilla", 0xB8, "cedilla"), ("circumflex", 0x2C6, "circumflex"),
                    ("caron", 0x2C7, "caron"), ("breve", 0x2D8, "breve"), ("dotaccent", 0x2D9, "dotaccent"),
                    ("ring", 0x2DA, "ring"), ("ogonek", 0x2DB, "ogonek"), ("tilde", 0x2DC, "tilde"),
                    ("hungarumlaut", 0x2DD, "hungarumlaut")]:
    register(_nm, [_u, 0x2C9] if _nm == "macron" else _u, spacing_accent(_k), "AA")


# ------------------------------------------------------- special letters ---
@glyph("AE", 0xC6, sp="VC")
def AE(g, d):
    W = d.gw(860, 1.8)
    s, t = d.s, d.t
    xs = W * 0.44
    la, lb = diag_in(g, 0, 0, xs + s / 2, CAP, d.td, 1, 0)
    rect(g, xs, 0, xs + s, CAP)
    rect(g, xs, CAP - t, W - 8, CAP)
    ym = CAP * 0.505
    rect(g, xs, ym - t / 2, W - 34, ym + t / 2)
    rect(g, xs, 0, W, t)
    yb = CAP * 0.27
    rect(g, la + (lb - la) * yb / CAP, yb - t / 2, xs + s / 2, yb + t / 2)
    g.anchor = W / 2


def a_parts(g, d, W, stem=True, right=None):
    """right: where the shoulder ends, if not at the stem (æ ends it inside the e)."""
    s = d.s
    rxt = (W - d.gw(40, 0.2)) / 2
    ryt = (XH + OV) * 0.33
    cyt = XH + OV - ryt
    Wb = W
    if right is not None:
        x0 = W - 2 * rxt
        rxt = (right - x0) / 2
        W = right
    band(g, W - rxt, cyt, rxt, ryt, 1.74, 0, s, d.tc, d.tc, d.tc)
    if stem:
        rect(g, W - s, 0, W, cyt)
    W = Wb
    ybt = XH * 0.585
    ryb = (ybt + OV) / 2
    ring(g, W / 2, ybt - ryb, W / 2, ryb, s * 0.55, d.tc, d.so, d.tc)


@glyph("ae", 0xE6, sp="AC")
def ae(g, d):
    Wa = d.gw(404, 1.0)
    sh = Wa - d.s * 1.02
    # end the a's shoulder inside the e's left stroke, at the height where it stops
    We, ry = d.gw(440, 1.1), XH / 2 + OV
    cyt = XH + OV - (XH + OV) * 0.33
    xo = sh + We - x_at_y(We / 2, XH / 2, We / 2, ry, cyt)      # e's outer edge there
    a_parts(g, d, Wa, stem=False, right=xo + d.so)
    st = len(g.items)
    e(g, d)
    xform(g, lambda x_, y_: (x_ + sh, y_), st)
    g.anchor = (Wa + sh + d.gw(440, 1.1)) / 2 - 60


@glyph("OE", 0x152, sp="OC")
def OE(g, d):
    s, t = d.s, d.t
    # a whole O whose right side runs into the E's stem: its outer curve reaches the stem's right edge at
    # mid-height and leaves it higher up, so it meets the stem with a notch at the top and base, as an O
    # touching an E would. Its east side is thinner than the stem, so the counter's curve runs into the stem
    # and the stem shows as a straight stretch inside it.
    Wo = d.gw(620, 1.2)
    xs = Wo - s
    W = xs + d.gw(410, 0.9)
    ring(g, Wo / 2, CAP / 2, Wo / 2, CAP / 2 + OV, s * 0.7, d.tc, d.so, d.tc)
    rect(g, xs, 0, xs + s, CAP)
    rect(g, xs, CAP - t, W - 8, CAP)
    ym = CAP * 0.505
    rect(g, xs, ym - t / 2, W - 34, ym + t / 2)
    rect(g, xs, 0, W, t)
    g.anchor = W / 2


@glyph("oe", 0x153, sp="OC")
def oe(g, d):
    o(g, d)
    Wo = d.gw(464, 1.2)
    st = len(g.items)
    e(g, d)
    # the e's left stroke lies exactly on the o's right one (both d.so thick): shifted any further left,
    # the e's outer curve bulges into the o's counter at mid-height
    sh = Wo - d.so
    xform(g, lambda x_, y_: (x_ + sh, y_), st)


def slash_through(g, d, W, top, bot):
    p0, p1 = (W * 0.06, bot - 30), (W * 0.94, top + 30)
    u_ = unit((p1[0] - p0[0], p1[1] - p0[1])); nn = (-u_[1], u_[0])
    diag(g, p0, p1, d.td * 0.88, nn, nn)


@glyph("Oslash", 0xD8, sp="OO")
def Oslash(g, d):
    O(g, d); slash_through(g, d, d.gw(694, 1.2), CAP, 0)


@glyph("oslash", 0xF8, sp="OO")
def oslash(g, d):
    o(g, d); slash_through(g, d, d.gw(464, 1.2), XH, 0)


@glyph("germandbls", 0xDF, sp="HA")
def germandbls(g, d):
    s, t = d.s, d.t
    ym = XH * 0.70
    rxu = d.gw(168, 0.55)
    ryu = (ASC + OV - ym + t / 2) / 2
    cyu = ASC + OV - ryu
    band(g, rxu, cyu, rxu, ryu, 2, -1, d.so, d.tc, s, t)
    rect(g, 0, 0, s, cyu + 2)   # into the arch: stopped flush, the two left a seam in the outline
    rxl = d.gw(186, 0.55)
    ryl = (ym + t / 2 + OV) / 2
    cxl = rxu + d.gw(26, 0.2)
    band(g, cxl, ryl - OV, rxl, ryl, 1, -1.42, d.so, t, d.so, d.tc)
    rect(g, min(rxu, cxl), ym - t / 2, max(rxu, cxl), ym + t / 2)
    g.anchor = rxu


@glyph("Eth", 0xD0, sp="TO")
def Eth(g, d):
    D_(g, d)
    rect(g, -d.gw(60, 0.3), CAP * 0.48 - d.t / 2, d.s + d.gw(120, 0.3), CAP * 0.48 + d.t / 2)


@glyph("eth", 0xF0, sp="OO")
def eth(g, d):
    W = d.gw(458, 1.2)
    ry = (XH * 0.96 + OV) / 2
    cyb = ry - OV
    ring(g, W / 2, cyb, W / 2, ry, d.so, d.tc)
    ryh = ASC - cyb
    band(g, W / 2, cyb, W / 2, ryh, 0, 1.52, d.so, d.tc, d.so, d.tc)
    c_ = pt(W / 2, cyb, W / 2 - d.so / 2, ryh - d.tc / 2, 0.62)
    q0, q1 = (c_[0] - 118, c_[1] - 62), (c_[0] + 96, c_[1] + 50)
    uq = unit((q1[0] - q0[0], q1[1] - q0[1])); nq = (-uq[1], uq[0])
    diag(g, q0, q1, d.t * 0.86, nq, nq)
    g.anchor = W / 2


@glyph("Thorn", 0xDE, sp="HC")
def Thorn(g, d):
    W = d.gw(500, 1.1)
    rect(g, 0, 0, d.s, CAP)
    dbowl(g, d, d.s / 2, W, CAP * 0.17, CAP * 0.83)


@glyph("thorn", 0xFE, sp="HO")
def thorn(g, d):
    b_shape(g, d, ASC, DESC)


@glyph("Dcroat", 0x110, sp="TO")
def Dcroat(g, d):
    Eth(g, d)


@glyph("dcroat", 0x111, sp="OT")
def dcroat(g, d):
    W = b_shape(g, d, ASC, 0, rev=True)
    mirror(g)
    g.nsp = len(g.items)
    rect(g, -d.s - d.gw(70, 0.3), 606 - d.t * 0.45, d.gw(70, 0.3), 606 + d.t * 0.45)
    g.anchor = -W / 2


@glyph("Lslash", 0x141, sp="TA")
def Lslash(g, d):
    L(g, d)
    p0, p1 = (-d.gw(56, 0.3), CAP * 0.34), (d.s + d.gw(150, 0.3), CAP * 0.56)
    u_ = unit((p1[0] - p0[0], p1[1] - p0[1])); nn = (-u_[1], u_[0])
    diag(g, p0, p1, d.t * 0.92, nn, nn)


@glyph("lslash", 0x142, sp="TT")
def lslash(g, d):
    l(g, d)
    p0, p1 = (-d.gw(70, 0.3), 330), (d.s + d.gw(70, 0.3), 470)
    u_ = unit((p1[0] - p0[0], p1[1] - p0[1])); nn = (-u_[1], u_[0])
    diag(g, p0, p1, d.t * 0.92, nn, nn)


# ------------------------------------------------- more Latin letters ---
def hook_down(g, d, xr):
    """j's descender hook below a stem whose right edge is xr; returns the y
    where the stem should stop."""
    ryj = d.gw(118, 0.3)
    rxj = d.gw(112, 0.6)
    cyj = DESC - OV + ryj
    band(g, xr - rxj, cyj, rxj, ryj, 0, -1.62, d.s, d.tc, d.s, d.tc)
    return cyj


def bar_across(g, d, x0, x1, y, f=0.90):
    rect(g, x0, y - d.t * f / 2, x1, y + d.t * f / 2)


@glyph("Hbar", 0x126, sp="TT")
def Hbar(g, d):
    W = d.gw(568, 1.2)
    H(g, d)
    o_ = d.gw(56, 0.3)
    bar_across(g, d, -o_, W + o_, CAP * 0.755)


@glyph("hbar", 0x127, sp="TH")
def hbar(g, d):
    h(g, d)
    bar_across(g, d, -d.gw(64, 0.3), d.s + d.gw(150, 0.3), XH + d.gw(124, 0.2))


@glyph("Tbar", 0x166, sp="TT")
def Tbar(g, d):
    W = d.gw(548, 1.0)
    T(g, d)
    w_ = d.gw(150, 0.5)
    bar_across(g, d, W / 2 - w_, W / 2 + w_, CAP * 0.46)


@glyph("tbar", 0x167, sp="TC")
def tbar(g, d):
    t(g, d)
    ox = d.gw(92, 0.9)
    bar_across(g, d, 0, ox + d.s + d.gw(110, 0.5), XH * 0.52)


@glyph("kgreenlandic", 0x138, sp="HV")
def kgreenlandic(g, d):
    """kra: a small-capital k, the arm and leg of k on an x-height stem."""
    s = d.s
    W = d.gw(400, 1.2)
    rect(g, 0, 0, s, XH)
    yj = XH * 0.36
    hx = hx_of(d.td, W - s / 2, XH - yj)
    pa, pb = (W - hx, XH), (s / 2, yj)
    diag(g, pa, pb, d.td, HZ, VT)
    am = lerp(pb, pa, 0.40)
    ua = unit((pa[0] - pb[0], pa[1] - pb[1]))
    xr = W
    for _ in range(5):
        xr = W - hx_of(d.td, xr - am[0], am[1])
    diag(g, am, (xr, 0), d.td, ua, HZ)
    g.anchor = W / 2


@glyph("Ldot", 0x13F, sp="HA")
def Ldot(g, d):
    L(g, d)
    r = pdot(d)
    dot(g, d.s + d.gw(96, 0.3) + r, CAP * 0.46, r)


@glyph("ldot", 0x140, sp="HP")
def ldot(g, d):
    l(g, d)
    r = pdot(d)
    dot(g, d.s + d.gw(86, 0.3) + r, XH * 0.58, r)


@glyph("Eng", 0x14A, sp="HH")
def Eng(g, d):
    """N whose right stem runs on below the baseline into j's hook (Sami)."""
    W = d.gw(596, 1.2)
    s = d.s
    rect(g, 0, 0, s, CAP)
    cyj = hook_down(g, d, W)
    rect(g, W - s, cyj, W, CAP)
    diag_in(g, 0, CAP, W, 0, d.td * 0.98, 1, -1)
    g.anchor = W / 2


@glyph("eng", 0x14B, sp="HH")
def eng(g, d):
    W = d.gw(404)
    rect(g, 0, 0, d.s, XH)
    cy = arch(g, d, 0, W, XH + OV)
    cyj = hook_down(g, d, W)
    rect(g, W - d.s, cyj, W, cy)
    g.anchor = W / 2


def follow(g, d, fn, x, st=None):
    """Draw fn after what g holds, its ink starting at x."""
    st = len(g.items) if st is None else st
    fn(g, d)
    b_ = ink(g.items[st:])
    xform(g, lambda x_, y_: (x_ + x - b_[0], y_), st)
    return x - b_[0]


@glyph("IJ", 0x132, sp="HH")
def IJ(g, d):
    I(g, d)
    follow(g, d, J, d.s + d.gw(84, 0.3))
    b_ = ink(g.items)
    g.anchor = (b_[0] + b_[1]) / 2


@glyph("ij", 0x133, sp="HH")
def ij(g, d):
    i_(g, d)
    st = len(g.items)
    j(g, d)
    sh = d.s + d.gw(84, 0.3)
    xform(g, lambda x_, y_: (x_ + sh, y_), st)
    g.box = None
    g.anchor = (d.s + sh) / 2


@glyph("napostrophe", 0x149, sp="QH")
def napostrophe(g, d):
    quote_r(g, d, 0)
    x0 = ink(g.items)[1] + d.gw(40, 0.2)
    sh = follow(g, d, n, x0)
    g.anchor += sh


@glyph("longs", 0x17F, sp="HA")
def longs(g, d):
    """Long s: the f without its crossbar (the italic keeps f's tail)."""
    REG["f"](g, d)
    g.items.pop()
    g.box = None
    if ITALIC:      # spaced on the stem, so hook and tail reach over, like f
        ox = d.gw(84, 0.9)
        g.box = (ox - d.gw(30, 0.2), ox + d.s + d.gw(50, 0.3))


@glyph(uname(0x1E9E), 0x1E9E, sp="HO")
def Germandbls(g, d):
    """Capital sharp s: a flat top, a diagonal down to the waist, and a bowl."""
    W = d.gw(560, 1.2)
    s, t = d.s, d.t
    rect(g, 0, 0, s, CAP)
    xt = W - d.gw(36, 0.2)
    rect(g, 0, CAP - t, xt, CAP)
    ym = CAP * (0.56 - 0.05 * d.hv)   # heavy: a lower waist keeps the diagonal steep
    ryl = (ym + t / 2 + OV) / 2
    rxl = W * 0.40
    cxl = W - rxl
    band(g, cxl, ryl - OV, rxl, ryl, 1, -1.62, d.so, t, d.so, d.tc)
    xd = W * 0.38
    rect(g, xd, ym - t / 2, cxl, ym + t / 2)
    diag_in(g, xt, CAP - t, xd, ym + t / 2, d.td * (1 - 0.18 * d.hv), -1, 1, t / 2, t / 2)
    g.anchor = W / 2


@glyph(uname(0x259), 0x259, sp="CO")
def schwa(g, d):
    REG["e"](g, d)
    b_ = ink(g.items)
    rot180(g, (b_[0] + b_[1]) / 2, XH / 2)
    g.anchor = (b_[0] + b_[1]) / 2


@glyph(uname(0x18F), 0x18F, sp="CO")
def Schwa(g, d):
    """Capital schwa: a cap-height e turned round."""
    W = cap_e(g, d)
    rot180(g, W / 2, CAP / 2)
    g.anchor = W / 2


def cap_e(g, d):
    W = d.gw(640, 1.2)
    cy = CAP / 2 - d.t * 0.15
    ry = CAP / 2 + OV
    m_, (xo, yo) = bowl_meets_bar(W / 2, CAP / 2, W / 2, ry, d.so, d.tc, lambda x_: cy)
    band(g, W / 2, CAP / 2, W / 2, ry, m_, 3.70, d.so, d.tc)
    xm = x_at_y(W / 2, CAP / 2, W / 2, ry, cy + d.t) - d.so * 0.5
    poly(g, [(d.so * 0.5, cy), (d.so * 0.5, cy + d.t), (xm, cy + d.t), (xo, yo)])
    return W


# ===================================================== EXTENDED COVERAGE ====
# Latin Plus symbols, Vietnamese, Cyrillic and Greek (Google Fonts' Latin Plus,
# Latin Vietnamese, Cyrillic Core and Greek Core sets). Letters that look the
# same as a Latin one share its glyph (see also() below); lowercase Cyrillic is
# drawn as small capitals, scaled from the capitals with the stroke kept.
EXTRA_KERN = []          # new letters, kerned like the Latin ones


def letter(name, *uni, sp="HH"):
    EXTRA_KERN.append(name)
    return glyph(name, *uni, sp=sp)


def U_(cp):
    return "uni%04X" % cp


def small_caps(cap):
    """A lowercase drawn as a small capital: the capital scaled to the x-height
    with its stems kept as heavy as the lowercase ones."""
    def fn(g, d):
        small(g, d, cap, XH / CAP, 0, 0, CAP / XH)
    return fn


def lc(cp, cap, sp=None):
    nm = U_(cp)
    register(nm, cp, small_caps(cap), sp or SPACE[cap])
    EXTRA_KERN.append(nm)
    return nm


def tail(g, d, xr):
    """Cyrillic descender (Ц Щ Ҷ Ң Қ Җ Ҳ): a short spur below the right foot."""
    e = d.gw(40, 0.4)
    dd = d.gw(150, 0.3)
    rect(g, xr - d.s, 0, xr + e, d.t)
    rect(g, xr + e - d.s * 0.92, -dd, xr + e, d.t)


def tail_hook(g, d, x0, x1, t=None, y0=-OV):
    """Greek ζ ξ ς: the stroke runs along the baseline and turns down. t and y0 are the
    thickness and bottom of the bowl it runs out of, so the two meet without a step."""
    # the turn must stay wider than the stroke, or its inner curve folds back on itself at heavy weights
    rx, ry = max(d.gw(80, 0.4), d.s + 4), d.gw(126, 0.3)
    t = d.tc if t is None else t
    rect(g, x0, y0, x1 - rx, y0 + t)
    band(g, x1 - rx, y0 + t - ry, rx, ry, 1, -0.86, d.s, t, d.s, t)


def turn(g, f, cx, cy, a, start=0):
    ca, sa = math.cos(math.radians(a)), math.sin(math.radians(a))
    xform(g, lambda x_, y_: (cx + (x_ - cx) * ca - (y_ - cy) * sa, cy + (x_ - cx) * sa + (y_ - cy) * ca), start)


# ------------------------------------------------------- Latin Plus: text --
def sup_inf(base, dy):
    def fn(g, d):
        small(g, d, base, SUPS, 0, dy, sw=fig_sw(d))
    return fn


INFY = -120
for _b, _sup, _inf in [("one", None, 0x2081), ("two", None, 0x2082), ("three", None, 0x2083),
                       ("four", 0x2074, 0x2084), ("five", 0x2075, 0x2085), ("six", 0x2076, 0x2086),
                       ("seven", 0x2077, 0x2087), ("eight", 0x2078, 0x2088), ("nine", 0x2079, 0x2089)]:
    if _sup:
        register(uname(_sup), _sup, sup_inf(_b, SUPY), "AA")
    register(uname(_inf), _inf, sup_inf(_b, INFY), "AA")
register("onethird", 0x2153, fraction("one", "three"), "AA")
register("twothirds", 0x2154, fraction("two", "three"), "AA")


@glyph("fraction", 0x2044, sp="--")
def fraction_slash(g, d):
    diag_in(g, 0, 0, d.gw(300, 0.3), CAP, d.td * 0.8, 1, -1)


def prime_sk(g, d, x):
    diag(g, (x, CAP - d.gw(230, 0.3)), (x + d.gw(70, 0.2), CAP + 30), d.s * 0.9)


@glyph("minute", 0x2032, sp="QQ")
def minute(g, d):
    prime_sk(g, d, 0)


@glyph("second", 0x2033, sp="QQ")
def second(g, d):
    prime_sk(g, d, 0); prime_sk(g, d, d.s + d.gw(60, 0.3))


@glyph(U_(0x374), 0x374, sp="QQ")
def numeralsign(g, d):
    prime_sk(g, d, 0)


@glyph(U_(0x375), 0x375, sp="QQ")
def lownumeralsign(g, d):
    diag(g, (d.gw(60, 0.2), 20), (0, -d.gw(190, 0.3)), d.s * 0.9)


@glyph(U_(0x2016), 0x2016, sp="HH")
def dblverticalbar(g, d):
    w = d.s * 0.92
    rect(g, 0, -200, w, 800); rect(g, w + d.gw(80, 0.4), -200, 2 * w + d.gw(80, 0.4), 800)


@glyph("perthousand", 0x2030, sp="AA")
def perthousand(g, d):
    percent(g, d)
    W = d.gw(700, 1.6)
    rr, ry = d.gw(PCT_RR, 0.4), CAP * PCT_RY
    w_ = d.s * PCT_W
    ring(g, W + rr + d.gw(40, 0.3), ry - OV, rr, ry, w_, w_ * 0.92)


@letter("pi", 0x3C0, sp="TT")
def pi_(g, d):
    W = d.gw(520, 1.2)
    s, t = d.s, d.t
    rect(g, 0, XH - t, W, XH)
    x1, x2 = W * 0.17, W * 0.64
    rect(g, x1, 0, x1 + s, XH)
    ry, rx = d.gw(112, 0.3), d.gw(104, 0.7)
    cy = ry - OV
    rect(g, x2, cy, x2 + s, XH)
    band(g, x2 + rx, cy, rx, ry, 2, 3.44, d.tc, d.tc, s, d.tc)
    g.anchor = W / 2


@glyph(U_(0x2113), 0x2113, sp="HC")
def litre(g, d):
    w = d.s * (0.9 - 0.22 * d.hv)
    f = d.gw(300, 0.6) / 300
    X = lambda v: v * f
    yb, yt = -OV + w / 2, ASC - w / 2
    (g.pen(w, "butt").M(X(10), 250).C(X(120), 320, X(240), 470, X(240), 600)
     .C(X(240), 690, X(195), yt, X(150), yt).C(X(100), yt, X(70), 690, X(70), 600)
     .L(X(70), 150).C(X(70), 40, X(120), yb, X(180), yb).C(X(232), yb, X(270), 30, X(300), 96))


@glyph(U_(0x2116), 0x2116, sp="HA")
def numero(g, d):
    N(g, d)
    W = d.gw(596, 1.2)
    st = len(g.items)
    y0 = CAP - XH * 0.62
    b_ = small(g, d, "o", 0.62, 0, y0, 1.3)
    sh = W + d.gw(50, 0.3) - b_[0]
    xform(g, lambda x_, y_: (x_ + sh, y_), st)
    ord_rule(g, d, b_, y0, sh)


@letter("Omega", 0x2126, 0x3A9, sp="AA")
def Omega(g, d):
    W = d.gw(680, 1.3)
    t = d.t
    cy = CAP * 0.56
    ry = CAP + OV - cy
    a0, a1 = -0.58, 2.58
    o_, i_ = band(g, W / 2, cy, W / 2 - d.gw(36, 0.2), ry, a0, a1, d.so, d.tc)
    legs = []
    for a in (a0, a1):
        P, Q = pt(*o_[:4], a, o_[4]), pt(*i_[:4], a, i_[4])
        x0_, x1_ = min(P[0], Q[0]), max(P[0], Q[0])
        rect(g, x0_, 0, x1_, max(P[1], Q[1]))
        legs.append((x0_, x1_))
    rect(g, 0, 0, legs[1][1], t)
    rect(g, legs[0][0], 0, W, t)
    g.anchor = W / 2


@letter("Delta", 0x2206, 0x394, sp="VV")
def Delta(g, d):
    W = d.gw(640, 1.7)
    diag_in(g, 0, 0, W / 2, CAP, d.td, 1, 0)
    diag_in(g, W / 2, CAP, W, 0, d.td, 0, -1)
    rect(g, 0, 0, W, d.t)
    g.anchor = W / 2


@glyph("product", 0x220F, sp="HH")
def product(g, d):
    W = d.gw(640, 1.2)
    s, t = d.s, d.t
    rect(g, 0, -140, s, CAP); rect(g, W - s, -140, W, CAP); rect(g, 0, CAP - t, W, CAP)


def sigma_cap(g, d, top, bot, W):
    t = d.t
    rect(g, 0, top - t, W, top); rect(g, 0, bot, W, bot + t)
    ym, xm = (top + bot) / 2, W * 0.50
    diag_in(g, 0, top - t, xm, ym, d.td, 1, -1, t / 2, 0)
    diag_in(g, xm, ym, 0, bot + t, d.td, -1, 1, 0, t / 2)


@glyph("summation", 0x2211, sp="AA")
def summation(g, d):
    sigma_cap(g, d, CAP, -140, d.gw(560, 1.0))


@glyph("radical", 0x221A, sp="AA")
def radical(g, d):
    W = d.gw(560, 1.0)
    t = d.td * 0.9
    xb, xc, yt = d.gw(170, 0.4), d.gw(380, 0.6), CAP + 60
    diag_in(g, 0, CAP * 0.46, xb, 0, t * 0.86, 1, 0)
    diag_in(g, xb, 0, xc, yt, t, 0, -1)
    rect(g, xc - d.s * 0.5, yt - d.t, W, yt)


@glyph("infinity", 0x221E, sp="AA")
def infinity(g, d):
    a, b = d.gw(236, 0.5), d.gw(150, 0.3)
    cx = a + d.s / 2
    (g.pen(d.s * 0.86, "butt").M(cx, MA)
     .C(cx + a * 0.35, MA + b, cx + a, MA + b, cx + a, MA).C(cx + a, MA - b, cx + a * 0.35, MA - b, cx, MA)
     .C(cx - a * 0.35, MA + b, cx - a, MA + b, cx - a, MA).C(cx - a, MA - b, cx - a * 0.35, MA - b, cx, MA).Z())


@glyph("integral", 0x222B, sp="AA")
def integral(g, d):
    s = d.s * 0.92
    ox, rx, ry = d.gw(100, 0.5), d.gw(110, 0.5), d.gw(110, 0.3)
    cy, cyb = CAP + 80 - ry, -180 + ry
    rect(g, ox, cyb, ox + s, cy)
    band(g, ox + rx, cy, rx, ry, 2, 0.58, s, d.tc, s, d.tc)
    band(g, ox + s - rx, cyb, rx, ry, 0, -1.42, s, d.tc, s, d.tc)


@glyph("partialdiff", 0x2202, sp="OO")
def partialdiff(g, d):
    six_sk(g, d); mirror(g)


@glyph("emptyset", 0x2205, sp="OO")
def emptyset(g, d):
    R = d.gw(300, 0.6)
    cy = CAP / 2
    ring(g, R, cy, R, R, d.so * 0.92, d.so * 0.86)
    p0, p1 = (R - R * 1.02, cy - R * 1.12), (R + R * 1.02, cy + R * 1.12)
    u_ = unit((p1[0] - p0[0], p1[1] - p0[1])); nn = (-u_[1], u_[0])
    diag(g, p0, p1, d.td * 0.86, nn, nn)


def tilde_sk(g, d, W, y):
    aa = d.gw(54, 0.3)
    (g.pen(d.s * (0.92 - 0.10 * d.hv), "butt").M(0, y - aa * 0.5).C(W * 0.12, y + aa * 1.3, W * 0.36, y + aa * 1.3, W / 2, y)
     .C(W * 0.64, y - aa * 1.3, W * 0.88, y - aa * 1.3, W, y + aa * 0.5))


@glyph("approxequal", 0x2248, sp="MM")
@mth
def approxequal(g, d):
    W, gap = mathw(d), d.gw(150, 0.6) + 64 * d.hv     # more air past Bold: the waves nearly met
    tilde_sk(g, d, W, MA - gap / 2)
    st = len(g.items)
    tilde_sk(g, d, W, MA + gap / 2)
    up = M.keep_clear(g, st, 0.42 * d.s + 8, 0, 1, step=2)    # and never closer than this
    xform(g, lambda x_, y_: (x_, y_ - up / 2))


@glyph("notequal", 0x2260, sp="MM")
@mth
def notequal(g, d):
    equal(g, d)
    W = mathw(d)
    p0, p1 = (W * 0.22, MA - d.gw(230, 0.3)), (W * 0.78, MA + d.gw(230, 0.3))
    u_ = unit((p1[0] - p0[0], p1[1] - p0[1])); nn = (-u_[1], u_[0])
    diag(g, p0, p1, d.td * 0.86, nn, nn)


def less_eq(g, d, flip):
    W = mathw(d)
    h = W * 0.34
    yc = MA + d.gw(64, 0.2)
    st = len(g.items)
    chevron(g, d, 0, yc, W, h, d.td * 0.92)
    if flip:
        xform(g, lambda x_, y_: (W - x_, y_), st)
    yb = yc - h - d.td * 0.6 - d.gw(70, 0.2)
    rect(g, 0, yb - d.t, W, yb)


@glyph("lessequal", 0x2264, sp="MM")
@mth
def lessequal(g, d):
    less_eq(g, d, False)


@glyph("greaterequal", 0x2265, sp="MM")
@mth
def greaterequal(g, d):
    less_eq(g, d, True)


@glyph(U_(0x24B9), 0x24B9, sp="OO")
def circledD(g, d):
    R = d.gw(372, 0.5)
    w = d.s * 0.72
    ring(g, R, CAP / 2, R, R + OV, w, w * 0.94)
    st = len(g.items)
    b_ = small(g, d, "D", 0.48, 0, 0, 1.1)
    sh = (R - (b_[0] + b_[1]) / 2, CAP / 2 - CAP * 0.48 / 2)
    xform(g, lambda x_, y_: (x_ + sh[0], y_ + sh[1]), st)


@glyph(U_(0x27E8), 0x27E8, sp="PP")
def angleleft(g, d):
    chevron(g, d, 0, (PT + PB) / 2, d.gw(190, 0.5), (PT - PB) / 2, d.td * 0.86, miter=True)


@glyph(U_(0x27E9), 0x27E9, sp="PP")
def angleright(g, d):
    angleleft(g, d); mirror(g)


# ---------------------------------------------------------------- arrows --
def arrow_both(g, d, W):
    t, hd = d.t, d.gw(200, 0.3)
    rect(g, t * 0.5, MA - t / 2, W - t * 0.5, MA + t / 2)
    for x0, sg in ((W, 1), (0, -1)):
        diag(g, (x0, MA), (x0 - sg * hd, MA + hd), d.td * 0.92, VT, unit((sg, 1)))
        diag(g, (x0, MA), (x0 - sg * hd, MA - hd), d.td * 0.92, VT, unit((sg, -1)))


@glyph("arrowboth", 0x2194, sp="AA")
def arrowboth(g, d):
    arrow_both(g, d, d.gw(720, 0.6))


@glyph("arrowupdn", 0x2195, sp="AA")
def arrowupdn(g, d):
    W = d.gw(720, 0.6)
    arrow_both(g, d, W)
    turn(g, None, W / 2, MA, 90)


for _nm, _cp, _a in [("uni2196", 0x2196, 135), ("uni2197", 0x2197, 45),
                     ("uni2198", 0x2198, -45), ("uni2199", 0x2199, -135)]:
    def _fn(g, d, a=_a):
        W = d.gw(600, 0.6)
        arrow(g, d, W)
        turn(g, None, W / 2, MA, a)
    register(_nm, _cp, _fn, "AA")


# ------------------------------------------------------- geometric shapes --
def incircle(pts):
    if len(pts) == 3:
        A, B, C = pts
        a, b, c = math.dist(B, C), math.dist(A, C), math.dist(A, B)
        P = a + b + c
        ctr = ((a * A[0] + b * B[0] + c * C[0]) / P, (a * A[1] + b * B[1] + c * C[1]) / P)
        area = abs((B[0] - A[0]) * (C[1] - A[1]) - (C[0] - A[0]) * (B[1] - A[1])) / 2
        return ctr, 2 * area / P
    ctr = (sum(p_[0] for p_ in pts) / len(pts), sum(p_[1] for p_ in pts) / len(pts))
    (x0, y0), (x1, y1) = pts[0], pts[1]
    r = abs((x1 - x0) * (y0 - ctr[1]) - (x0 - ctr[0]) * (y1 - y0)) / math.dist(pts[0], pts[1])
    return ctr, r


def shape(g, pts, t=None):
    """Filled polygon, or outlined t thick (inset about its incircle)."""
    poly(g, pts)
    if t:
        (cx, cy), r = incircle(pts)
        t = min(t, r * 0.58)    # past the incircle the counter turned inside out and filled in
        k_ = (r - t) / r
        inner = [(cx + (x_ - cx) * k_, cy + (y_ - cy) * k_) for x_, y_ in pts]
        p_ = g.cut().M(*inner[0])
        for q_ in inner[1:]:
            p_.L(*q_)
        p_.Z()


def tri(H, W, a):
    """Triangle pointing at angle a (90 = up), H along the point, W across,
    its box centred on the maths axis."""
    pts = [(0, H / 2), (-W / 2, -H / 2), (W / 2, -H / 2)]
    ca, sa = math.cos(math.radians(a - 90)), math.sin(math.radians(a - 90))
    return [(x_ * ca - y_ * sa, MA + x_ * sa + y_ * ca) for x_, y_ in pts]


def geo(name, cp, fn):
    register(name, cp, fn, "AA")


BIG, SMALL_ = 640, 360
for _cp, _a, _sz, _open in [(0x25B2, 90, BIG, 0), (0x25B3, 90, BIG, 1), (0x25B4, 90, SMALL_, 0), (0x25B5, 90, SMALL_, 1),
                            (0x25B6, 0, BIG, 0), (0x25B7, 0, BIG, 1), (0x25B8, 0, SMALL_, 0), (0x25B9, 0, SMALL_, 1),
                            (0x25BC, 270, BIG, 0), (0x25BD, 270, BIG, 1), (0x25BE, 270, SMALL_, 0), (0x25BF, 270, SMALL_, 1),
                            (0x25C0, 180, BIG, 0), (0x25C1, 180, BIG, 1), (0x25C2, 180, SMALL_, 0), (0x25C3, 180, SMALL_, 1)]:
    def _fn(g, d, a=_a, sz=_sz, op=_open):
        shape(g, tri(sz * 0.90, sz, a), d.s * 0.86 if op else None)
    geo(uname(_cp), _cp, _fn)

for _cp, _sz, _open in [(0x25A0, 600, 0), (0x25A1, 600, 1), (0x25AA, 320, 0), (0x25AB, 320, 1)]:
    def _fn(g, d, sz=_sz, op=_open):
        h = sz / 2
        shape(g, [(0, MA - h), (0, MA + h), (sz, MA + h), (sz, MA - h)], d.s * 0.86 if op else None)
    geo(uname(_cp), _cp, _fn)

for _cp, _w, _h, _open in [(0x25C6, 620, 620, 0), (0x25C7, 620, 620, 1), (0x25CA, 420, 760, 1)]:
    def _fn(g, d, w=_w, h=_h, op=_open):
        shape(g, [(0, MA), (w / 2, MA + h / 2), (w, MA), (w / 2, MA - h / 2)], d.s * 0.80 if op else None)
    geo(uname(_cp), _cp, _fn)


@glyph(uname(0x25CB), 0x25CB, sp="AA")
def whitecircle(g, d):
    # true circles (○ ● and the record key ⏺), not the squircle of the dots
    ring(g, 320, MA, 320, 320, d.s * 0.86, d.s * 0.86, k=M.KC)


@glyph(uname(0x25CF), 0x25CF, sp="AA")
def blackcircle(g, d):
    g.fpen().arc(320, MA, 320, 320, 0, 4, M.KC).Z()


# ------------------------------------------------------------- stream marks
# The marks streams and overlays use: ✓ and ✗ for polls and goals, ♥ and ★ for
# follows and subs (☆ for an unfilled rating), ⏱ for timers. Sharp like the shapes above, on the maths axis.
def polyline(g, pts, t):
    """An open stroke t thick through pts, mitred at the joints, butt ends."""
    h = t / 2
    us = [unit((b[0] - a[0], b[1] - a[1])) for a, b in zip(pts, pts[1:])]
    ns = [(-u_[1], u_[0]) for u_ in us]
    side = []
    for sg in (1, -1):
        out = [(pts[0][0] + sg * h * ns[0][0], pts[0][1] + sg * h * ns[0][1])]
        for k_ in range(1, len(pts) - 1):
            m_ = unit((ns[k_ - 1][0] + ns[k_][0], ns[k_ - 1][1] + ns[k_][1]))
            q = h / (m_[0] * ns[k_][0] + m_[1] * ns[k_][1])
            out.append((pts[k_][0] + sg * q * m_[0], pts[k_][1] + sg * q * m_[1]))
        out.append((pts[-1][0] + sg * h * ns[-1][0], pts[-1][1] + sg * h * ns[-1][1]))
        side.append(out)
    poly(g, side[0] + side[1][::-1])


def check_mark(g, d):
    polyline(g, [(30, MA + 40), (230, MA - 190), (630, MA + 300)], d.s * 1.1 + 10)


def x_mark(g, d):
    t = d.s * 1.1 + 10
    for p0, p1 in (((60, MA - 260), (580, MA + 260)), ((60, MA + 260), (580, MA - 260))):
        u_ = unit((p1[0] - p0[0], p1[1] - p0[1])); nn = (-u_[1], u_[0])
        diag(g, p0, p1, t, nn, nn)


def star_pts():
    R, r = 340, 340 * 0.40
    pts = []
    for k_ in range(10):
        a = math.radians(90 + 36 * k_)
        rr = R if k_ % 2 == 0 else r
        pts.append((340 + rr * math.cos(a), MA - 20 + rr * math.sin(a)))
    return pts


def star(g, d):
    poly(g, star_pts())


def white_star(g, d):
    """☆: the ★ silhouette with a star-shaped counter. The rim stops thickening
    at Bold, so the counter stays open at 900."""
    pts = star_pts()
    poly(g, pts)
    cut_poly(g, M.inset_poly(pts, min(d.s * 0.86, 74)))


def cut_poly(g, pts):
    p_ = g.cut().M(*pts[0])
    for q_ in pts[1:]:
        p_.L(*q_)
    p_.Z()


def cdot(g, x, y, r):
    """A true circle: the round end of a stroke at any angle, where the squarer dot would bulge off its sides."""
    g.fpen().arc(x, y, r, r, 0, 4, M.KC).Z()


def heart(g, d):
    # two true circles and the lines tangent to them at 45 degrees: the squarer dots stuck out past the lines
    r, a = 180, 130
    c = math.sqrt(0.5)
    x, y = 310, MA + 102
    cdot(g, x - a, y, r); cdot(g, x + a, y, r)
    poly(g, [(x - a - r * c, y - r * c), (x - a, y + 4), (x + a, y + 4), (x + a + r * c, y - r * c),
             (x, y - r * c - (a + r * c))])


def stopwatch(g, d):
    t = min(d.s * 0.86, 104)    # the face stays open in the heavy weights
    R, cx, cy = 270, 300, MA - 40
    ring(g, cx, cy, R, R, t, t, k=KD)
    stem_t = t
    rect(g, cx - stem_t / 2, cy + R - t / 2, cx + stem_t / 2, cy + R + 70)
    rect(g, cx - 110, cy + R + 70, cx + 110, cy + R + 70 + d.t)
    hand = R - t - 56
    ht = t * 0.8
    rect(g, cx - ht / 2, cy - ht / 2, cx + ht / 2, cy + hand)


geo(uname(0x2713), [0x2713, 0x2714], check_mark)
geo(uname(0x2715), [0x2715, 0x2716, 0x2717, 0x2718], x_mark)
geo(uname(0x2605), [0x2605], star)
geo(uname(0x2606), [0x2606], white_star)
geo(uname(0x2665), [0x2665, 0x2764], heart)
geo(uname(0x23F1), [0x23F1], stopwatch)


# ---------------------------------------------------------- media controls
# The player keys, as in FFWD Mono: softly rounded corners, centred on the
# maths axis. The bars thicken with the weight; the triangles keep their size.
RK, RB = 34, 26     # corner radius of the triangles and of the bars


def rtri(x0, w, h, flip=False, cy=MA):
    pts = [(x0, cy - h / 2), (x0, cy + h / 2), (x0 + w, cy)]
    return [(-x_, y_) for x_, y_ in pts] if flip else pts


def rpoly(g, pts, r):
    """Filled convex polygon with each corner rounded to radius r."""
    a = sum(p[0] * q[1] - q[0] * p[1] for p, q in zip(pts, pts[1:] + pts[:1]))
    if a > 0:
        pts = pts[::-1]
    n = len(pts)
    cs = []
    for i in range(n):
        P, A, B = pts[i], pts[i - 1], pts[(i + 1) % n]
        u1, u2 = unit((A[0] - P[0], A[1] - P[1])), unit((B[0] - P[0], B[1] - P[1]))
        th = math.acos(max(-1.0, min(1.0, u1[0] * u2[0] + u1[1] * u2[1])))
        t = r / math.tan(th / 2)                    # from the corner to where the curve starts
        h = 4 / 3 * math.tan((math.pi - th) / 4) * r  # handle of a circular arc
        p1, p2 = (P[0] + u1[0] * t, P[1] + u1[1] * t), (P[0] + u2[0] * t, P[1] + u2[1] * t)
        c1 = (p1[0] - u1[0] * h, p1[1] - u1[1] * h)
        c2 = (p2[0] - u2[0] * h, p2[1] - u2[1] * h)
        cs.append((p1, c1, c2, p2))
    pen = g.fpen().M(*cs[0][3])
    for i in list(range(1, n)) + [0]:
        p1, c1, c2, p2 = cs[i]
        pen.L(*p1).C(*c1, *c2, *p2)
    pen.Z()


def media_bar(g, x0, w, h, cy=MA):
    rpoly(g, [(x0, cy - h / 2), (x0, cy + h / 2), (x0 + w, cy + h / 2), (x0 + w, cy - h / 2)], min(RB, w * 0.3))


def mirror_x(fn):
    def f(g, d):
        n0 = len(g.items)
        fn(g, d)
        g.xform(lambda x_, y_: (-x_, y_), n0)
    return f


@glyph(uname(0x23F8), 0x23F8, sp="AA")
def pause(g, d):
    bw = d.gw(150, 1.0)
    media_bar(g, 0, bw, 600)
    media_bar(g, bw + 130, bw, 600)


def ffwd_(g, d):
    rpoly(g, rtri(0, 330, 480), RK)
    rpoly(g, rtri(300, 330, 480), RK)


def next_(g, d):
    rpoly(g, rtri(0, 290, 440), RK)
    rpoly(g, rtri(265, 290, 440), RK)
    media_bar(g, 555 - 2, d.gw(96, 1.0), 440)


register(uname(0x23E9), [0x23E9], ffwd_, "AA")
register(uname(0x23EA), [0x23EA], mirror_x(ffwd_), "AA")
register(uname(0x23ED), [0x23ED], next_, "AA")
register(uname(0x23EE), [0x23EE], mirror_x(next_), "AA")


@glyph(uname(0x23EF), 0x23EF, sp="AA")
def playpause(g, d):
    rpoly(g, rtri(0, 330, 480), RK)
    bw = d.gw(84, 0.8)
    media_bar(g, 400, bw, 480)
    media_bar(g, 400 + bw + 72, bw, 480)


@glyph(uname(0x23CF), 0x23CF, sp="AA")
def eject(g, d):
    bh = d.gw(120, 1.0)
    lo = MA - 300
    media_bar(g, 0, 600, bh, lo + bh / 2)
    rpoly(g, [(0, lo + bh + 80), (600, lo + bh + 80), (300, MA + 300)], RK)


# The player's play, stop and arrow keys: the shapes of ▶ ◀ ▲ ▼ ■, rounded.
for _cp, _a in [(0x23F5, 0), (0x23F4, 180), (0x23F6, 90), (0x23F7, 270)]:
    register(uname(_cp), [_cp], lambda g, d, a=_a: rpoly(g, tri(BIG * 0.90, BIG, a), RK), "AA")
register(uname(0x23F9), [0x23F9], lambda g, d: rpoly(g, [(0, MA - 300), (0, MA + 300), (600, MA + 300), (600, MA - 300)], RB + 10), "AA")


# -------------------------------------------------------------- app icons --
# The rest of a player and a TV app: volume, ratings, search, settings, menus.
# Same build as the player keys: rounded corners, centred on the maths axis,
# 600 high; strokes thicken with the weight but stop where a counter would shut.
def iname(u):
    return uname(u) if u <= 0xFFFF else "u%05X" % u


def icon(cps, fn):
    register(iname(cps[0]), cps, fn, "AA")


def it_(d):
    """Stroke of the outlined icons."""
    return min(d.s * 0.86 + 8, 96)


def cut_circle(g, cx, cy, r):
    g.cut().arc(cx, cy, r, r, 0, 4, M.KC).Z()


def ring_c(g, cx, cy, r, t):
    g.fpen().arc(cx, cy, r, r, 0, 4, M.KC).Z()
    cut_circle(g, cx, cy, r - t)


def arcband(g, cx, cy, r, t, a0, a1):
    """A circular arc t thick, round-ended, from a0 to a1 (quadrants, 0 = east)."""
    ro, ri = r + t / 2, r - t / 2
    pieces = [(a0, min(a1, 4.0))] + ([(0.0, a1 - 4.0)] if a1 > 4.0 else [])
    p = g.fpen()
    for b0, b1 in pieces:
        p.arc(cx, cy, ro, ro, b0, b1, M.KC)
    for b0, b1 in pieces[::-1]:
        p.arc(cx, cy, ri, ri, b1, b0, M.KC)
    p.Z()
    for a in (a0, a1):
        x_, y_ = M.pt(cx, cy, r, r, a % 4.0, M.KC)
        cdot(g, x_, y_, t / 2)


def bar(g, p0, p1, t, round_end=True, round_start=None):
    u_ = unit((p1[0] - p0[0], p1[1] - p0[1])); nn = (-u_[1], u_[0])
    diag(g, p0, p1, t, nn, nn)
    if round_start is None:
        round_start = round_end
    if round_start:
        cdot(g, *p0, t / 2)
    if round_end:
        cdot(g, *p1, t / 2)


def rrect_(g, x0, y0, x1, y1, r):
    rpoly(g, [(x0, y0), (x0, y1), (x1, y1), (x1, y0)], r)


def frame(g, x0, y0, x1, y1, r, t):
    """Outlined rounded rectangle."""
    rrect_(g, x0, y0, x1, y1, r)
    ri = max(r - t, 6)
    pts = [(x0 + t, y0 + t), (x0 + t, y1 - t), (x1 - t, y1 - t), (x1 - t, y0 + t)]
    # cut with rounded corners: a rounded polygon drawn as a cut
    n0 = len(g.items)
    rpoly(g, pts, ri)
    for it in g.items[n0:]:
        it[0] = "X"


def speaker(g, d):
    rrect_(g, 0, MA - 115, 150, MA + 115, RB)
    rpoly(g, [(110, MA - 115), (110, MA + 115), (320, MA + 295), (320, MA - 295)], RK)


def waves(g, d, n):
    t = it_(d) * 0.9
    r1, r2, a = 190, 330, 0.52
    # the first wave's round ends come closest to the cone (its straight right edge is x = 320): centre the
    # waves so those ends stand as far clear of it as the white between the two waves, at every weight
    gap = r2 - r1 - t
    cx = 320 + gap + t / 2 - M.pt(0, 0, r1, r1, a, M.KC)[0]
    for r in (r1, r2)[:n]:
        arcband(g, cx, MA, r, t, -a, a)


icon([0x1F508], lambda g, d: speaker(g, d))
icon([0x1F509], lambda g, d: (speaker(g, d), waves(g, d, 1)))
icon([0x1F50A], lambda g, d: (speaker(g, d), waves(g, d, 2)))


def mute(g, d):
    speaker(g, d)
    t = it_(d) * 0.9
    bar(g, (420, MA - 120), (640, MA + 120), t)
    bar(g, (420, MA + 120), (640, MA - 120), t)


icon([0x1F507], mute)


def thumb(g, d):
    rrect_(g, 0, MA - 280, 120, MA + 60, 30)                        # the cuff
    rpoly(g, [(175, MA - 280), (175, MA + 70), (640, MA + 70), (575, MA - 280)], 64)  # the hand
    rpoly(g, [(180, MA + 30), (300, MA + 320), (430, MA + 300), (430, MA + 30)], 66)  # the thumb


def flip_y(fn):
    def f(g, d):
        n0 = len(g.items)
        fn(g, d)
        g.xform(lambda x_, y_: (x_, 2 * MA - y_), n0)
    return f


icon([0x1F44D], thumb)
icon([0x1F44E], flip_y(thumb))


def gear(g, d):
    cx, cy = 300, MA
    dot(g, cx, cy, 225)
    for k_ in range(8):
        a = math.radians(22.5 + 45 * k_)
        ux, uy = math.cos(a), math.sin(a); vx, vy = -uy, ux
        w2 = 62
        pts = [(cx + ux * r_ + vx * s_, cy + uy * r_ + vy * s_) for r_, s_ in ((170, -w2), (300, -w2 * 0.8), (300, w2 * 0.8), (170, w2))]
        rpoly(g, pts, 18)
    cut_circle(g, cx, cy, max(70, 118 - (d.s - 76) * 0.35))


icon([0x2699], gear)


def magnifier(g, d):
    t = it_(d)
    cx, cy, r = 250, MA + 70, 230
    ring_c(g, cx, cy, r, t)
    a = math.radians(-45)
    # the handle starts square in the middle of the rim: a round start stuck out into the lens
    p0 = (cx + (r - t / 2) * math.cos(a), cy + (r - t / 2) * math.sin(a))
    p1 = (cx + 470 * math.cos(a), cy + 470 * math.sin(a))
    bar(g, p0, p1, t * 1.15, round_start=False)


icon([0x1F50D], magnifier)
icon([0x1F50E], mirror_x(magnifier))


def menu(g, d):
    h = min(d.gw(96, 0.9), 132)
    for y_ in (MA - 220, MA, MA + 220):
        media_bar(g, 0, 600, h, y_)


icon([0x2630], menu)


def dots3(g, d, vertical):
    r = min(d.rd * 1.12, 82)
    for k_ in (-1, 0, 1):
        dot(g, (0 if vertical else k_ * 230 + 230) + r, MA + (k_ * 230 if vertical else 0), r)


icon([0x22EE], lambda g, d: dots3(g, d, True))
icon([0x22EF], lambda g, d: dots3(g, d, False))


def house(g, d):
    dw = 150 + d.s * 0.1                      # the door: walls and a lintel round it
    rpoly(g, [(-20, MA + 40), (310, MA + 320), (640, MA + 40)], 26)
    rrect_(g, 0, MA - 290, 310 - dw / 2, MA + 60, 26)
    rrect_(g, 310 + dw / 2, MA - 290, 620, MA + 60, 26)
    rrect_(g, 310 - dw / 2 - 20, MA - 50, 310 + dw / 2 + 20, MA + 60, 8)


icon([0x2302], house)


def info(g, d):
    t = min(d.s * 0.86, 104)
    ring_c(g, 320, MA, 320, t)
    sw = min(d.s * 1.05, 118)
    rrect_(g, 320 - sw / 2, MA - 200, 320 + sw / 2, MA + 40, min(18, sw / 3))
    dot(g, 320, MA + 140, min(max(sw * 0.6, 48), 60))


icon([0x24D8], info)


def fullscreen(g, d):
    t = it_(d); a = t / 2; L = 200
    for sx, sy in ((0, 1), (1, 1), (0, -1), (1, -1)):
        x_ = 0 + a if sx == 0 else 640 - a
        y_ = MA + sy * (300 - a)
        dx = L if sx == 0 else -L
        polyline(g, [(x_, y_ - sy * (L - a)), (x_, y_), (x_ + dx, y_)], t)


icon([0x26F6], fullscreen)


def pip(g, d):
    t = it_(d)
    frame(g, 0, MA - 260, 660, MA + 260, 56, t)
    rrect_(g, 330, MA - 260 + t + 40, 660 - t - 40, MA + 10, 22)


icon([0x29C9], pip)


def tv(g, d):
    t = it_(d)
    frame(g, 0, MA - 160, 660, MA + 300, 56, t)
    h = d.gw(84, 0.8)
    media_bar(g, 190, 280, h, MA - 300 + h / 2)


icon([0x1F4FA], tv)


def bell(g, d):
    cx = 300
    dot(g, cx, MA + 70, 200)
    rpoly(g, [(cx - 200, MA + 70), (cx + 200, MA + 70), (cx + 250, MA - 170), (cx - 250, MA - 170)], 30)
    media_bar(g, cx - 290, 580, 80, MA - 190)
    dot(g, cx, MA - 285, 62)
    dot(g, cx, MA + 285, 44)


icon([0x1F514], bell)


def eye(g, d):
    # the eye opens a little taller as the rim thickens, and the pupil (a true circle) shrinks to keep white
    # all round it: with a fixed eye and pupil the white shut to slivers from Medium up
    t = it_(d)
    co = 250 + max(0.0, t - 60) * 1.1           # control height of the outline; the curve peaks at 3/4 of it
    g.fpen().M(0, MA).C(170, MA + co, 470, MA + co, 640, MA).C(470, MA - co, 170, MA - co, 0, MA).Z()
    hh = co - t * 1.33
    a = t * 1.45
    g.cut().M(a, MA).C(170 + a * 0.3, MA + hh, 470 - a * 0.3, MA + hh, 640 - a, MA).C(470 - a * 0.3, MA - hh, 170 + a * 0.3, MA - hh, a, MA).Z()
    cdot(g, 320, MA, min(118, hh * 0.75 - t * 0.55))


icon([0x1F441], eye)


def power(g, d):
    t = it_(d)
    arcband(g, 300, MA - 30, 270 - t / 2, t, 1.42, 4.58)
    bar(g, (300, MA + 70), (300, MA + 300 - t / 2), t)


icon([0x23FB], power)


def replay(g, d):
    """↺: a circle run anticlockwise from the upper left, arrowhead at the top
    pointing on round; ↻ is its mirror."""
    t = it_(d)
    cx, cy, r = 300, MA, 270 - t / 2
    arcband(g, cx, cy, r, t, 1.62, 5.0)
    x_, y_ = cx, cy + r                       # the end, at the top
    tx, ty = -1.0, 0.0                         # anticlockwise there: to the left
    h = 170 + t * 0.55
    rpoly(g, [(x_ + tx * h * 0.62, y_), (x_ - tx * h * 0.38, y_ + h * 0.6), (x_ - tx * h * 0.38, y_ - h * 0.6)], RK * 0.7)


icon([0x21BB], mirror_x(replay))
icon([0x21BA], replay)


def bubble(g, d):
    rrect_(g, 0, MA - 170, 640, MA + 290, 90)
    rpoly(g, [(110, MA - 120), (110, MA - 310), (300, MA - 120)], 24)


icon([0x1F4AC], bubble)


def download(g, d):
    t = it_(d)
    bar(g, (320, MA + 300 - t / 2), (320, MA - 20), t)
    rpoly(g, [(110, MA + 20), (530, MA + 20), (320, MA - 165)], RK)
    media_bar(g, 40, 560, d.gw(84, 0.8), MA - 270)


icon([0x2913], download)


@glyph(uname(0x25E6), 0x25E6, sp="PP")
def whitebullet(g, d):
    r = pdot(d) * 1.45
    ring(g, r, HY, r, r, d.s * 0.6, d.s * 0.6, k=KD)


# --------------------------------------------------------------- currency --
def cur(name, cp, sp="AA"):
    def deco(fn):
        def wrapped(g, d):
            fn(g, d)
            g.tab = None
        register(name, cp, wrapped, sp)
        return fn
    return deco


def vstroke(g, d, x, lo=-100, hi=CAP + 100, f=0.80):
    rect(g, x - d.s * f / 2, lo, x + d.s * f / 2, hi)


@cur(uname(0x20A1), 0x20A1, "OC")
def colonsign(g, d):
    C(g, d)
    W = d.gw(606, 1.2)
    for x in (W * 0.36, W * 0.58):
        diag(g, (x - d.gw(40, 0.1), -80), (x + d.gw(40, 0.1), CAP + 80), d.s * 0.72)


@cur(uname(0x20A6), 0x20A6, "TT")
def naira(g, d):
    N(g, d)
    W = d.gw(596, 1.2)
    for y in (CAP * 0.38, CAP * 0.62):
        bar_across(g, d, -d.gw(50, 0.3), W + d.gw(50, 0.3), y, 0.8 - 0.24 * d.hv)   # lighter past Bold: the bars crowded out the counters
        M.nudge_off_holes(g, len(g.items) - 1, 0.3 * d.s * d.s)   # off crotch tips: they made pinholes


@cur(uname(0x20A8), 0x20A8, "HA")
def rupeesign(g, d):
    R(g, d)
    follow(g, d, s_, d.gw(530, 1.2) + d.gw(44, 0.4))


@cur(uname(0x20A9), 0x20A9, "TT")
def won(g, d):
    W_(g, d)
    W = d.gw(920, 2.8)
    for y in (CAP * 0.38, CAP * 0.62):
        bar_across(g, d, -d.gw(30, 0.3), W + d.gw(30, 0.3), y, 0.8 - 0.24 * d.hv)   # lighter past Bold: the bars crowded out the counters
        M.nudge_off_holes(g, len(g.items) - 1, 0.3 * d.s * d.s)   # off crotch tips: they made pinholes


@cur(uname(0x20AA), 0x20AA, "HH")
def sheqel(g, d):
    s = d.s
    W = d.gw(720, 1.6)
    H = CAP * 0.84
    xb1, xa2, xb2 = W * 0.27, W * 0.57, W - s
    rect(g, 0, 0, s, H)
    cy = arch(g, d, 0, xa2 + s, H + OV)
    rect(g, xa2, H * 0.34, xa2 + s, cy)
    rect(g, xb2, 0, W, H)
    st = len(g.items)
    cy2 = arch(g, d, xb1, W, H + OV)
    rot180(g, (xb1 + W) / 2, H / 2, st)
    rect(g, xb1, H - cy2, xb1 + s, H * 0.66)


@cur(uname(0x20AB), 0x20AB, "AA")
def dong(g, d):
    b_ = small(g, d, "dcroat", 0.76, 0, 150, 1.25)
    rect(g, b_[0], 0, b_[1], d.t * 0.9)


@cur(uname(0x20AD), 0x20AD, "TV")
def kip(g, d):
    K(g, d)
    bar_across(g, d, -d.gw(60, 0.3), d.gw(548, 1.4) * 0.52, CAP * 0.5, 0.8)
    M.nudge_off_holes(g, len(g.items) - 1, 0.3 * d.s * d.s)   # off the junction: it made a pinhole


@cur(uname(0x20AE), 0x20AE, "TT")
def tugrik(g, d):
    T(g, d)
    W = d.gw(548, 1.0)
    for y in (CAP * 0.30, CAP * 0.52):
        p0, p1 = (W / 2 - d.gw(120, 0.3), y - d.gw(44, 0.1)), (W / 2 + d.gw(120, 0.3), y + d.gw(44, 0.1))
        u_ = unit((p1[0] - p0[0], p1[1] - p0[1])); nn = (-u_[1], u_[0])
        diag(g, p0, p1, d.t * 0.86, nn, nn)


@cur(uname(0x20B1), 0x20B1, "TC")
def peso(g, d):
    P(g, d)
    W = d.gw(504, 1.1)
    for y in (CAP * 0.62, CAP * 0.80):
        bar_across(g, d, -d.gw(60, 0.3), W + d.gw(20, 0.2), y, 0.76)


@cur(uname(0x20B2), 0x20B2, "OH")
def guarani(g, d):
    G(g, d)
    vstroke(g, d, d.gw(646, 1.2) * 0.5)


@cur(uname(0x20B4), 0x20B4, "TT")
def hryvnia(g, d):
    S(g, d)
    mirror(g)
    W = d.gw(538, 1.2)
    for y in (CAP * 0.40, CAP * 0.60):
        bar_across(g, d, -W - d.gw(40, 0.3), d.gw(40, 0.3), y, 0.8)


@cur(uname(0x20B5), 0x20B5, "OC")
def cedi(g, d):
    C(g, d)
    vstroke(g, d, d.gw(606, 1.2) * 0.5)


@cur(uname(0x20B8), 0x20B8, "TT")
def tenge(g, d):
    W = d.gw(560, 1.0)
    t, s = d.t, d.s
    rect(g, 0, CAP - t, W, CAP)
    y2 = CAP - t - d.gw(76, 0.2)
    rect(g, 0, y2 - t, W, y2)
    rect(g, W / 2 - s / 2, 0, W / 2 + s / 2, y2)


@cur(uname(0x20B9), 0x20B9, "TV")
def rupee(g, d):
    W = d.gw(520, 1.2)
    t = d.t
    rect(g, 0, CAP - t, W, CAP)
    yb = CAP * 0.40
    dbowl(g, d, 0, W * 0.80, yb, CAP)
    rect(g, 0, CAP * 0.70 - t / 2, W, CAP * 0.70 + t / 2)
    xs, xr = W * 0.24, W
    for _ in range(5):
        xr = W - hx_of(d.td, xr - xs, yb)
    diag(g, (xs, yb + d.tc / 2), (xr, 0), d.td)


@cur(uname(0x20BA), 0x20BA, "TO")
def lira(g, d):
    s = d.s
    x0 = d.gw(110, 0.4)
    rx, ry = d.gw(190, 0.6), CAP * 0.40
    cy = ry - OV
    band(g, x0 + rx, cy, rx, ry, 2, 4.12, s, d.tc, s, d.tc)
    rect(g, x0, cy, x0 + s, CAP)
    for y in (CAP * 0.40, CAP * 0.58):
        p0, p1 = (x0 - d.gw(80, 0.3), y - d.gw(40, 0.1)), (x0 + s + d.gw(150, 0.3), y + d.gw(50, 0.1))
        u_ = unit((p1[0] - p0[0], p1[1] - p0[1])); nn = (-u_[1], u_[0])
        diag(g, p0, p1, d.t * 0.86, nn, nn)


@cur(uname(0x20BC), 0x20BC, "HH")
def manat(g, d):
    W = d.gw(580, 1.2)
    H = CAP * 0.80
    ry = H * 0.56
    cy = H + OV - ry
    band(g, W / 2, cy, W / 2, ry, 0, 2, d.so, d.tc)
    rect(g, 0, 0, d.so, cy); rect(g, W - d.so, 0, W, cy)
    vstroke(g, d, W / 2, 0, CAP, 1.0)


@cur(uname(0x20BD), 0x20BD, "TC")
def ruble(g, d):
    P(g, d)
    bar_across(g, d, -d.gw(60, 0.3), d.gw(504, 1.1) * 0.66, CAP * 0.20, 0.86)


@cur(uname(0x20BE), 0x20BE, "OO")
def lari(g, d):
    W = d.gw(600, 1.3)
    ry = CAP * 0.36
    cy = ry - OV + d.t
    band(g, W / 2, cy, W / 2, ry, 2, 4.35, d.so, d.tc)
    rect(g, 0, cy, d.so, CAP * 0.58)
    for x in (W * 0.36, W * 0.62):
        vstroke(g, d, x, cy - ry + d.tc / 2, CAP, 0.8)
    rect(g, 0, 0, W, d.t)


@cur(uname(0x20BF), 0x20BF, "HO")
def bitcoin(g, d):
    B(g, d)
    W = d.gw(534, 1.1)
    for x in (W * 0.30, W * 0.56):
        vstroke(g, d, x, CAP - 10, CAP + 100, 0.72); vstroke(g, d, x, -100, 10, 0.72)


@cur(U_(0x0E3F), 0x0E3F, "HO")
def baht(g, d):
    B(g, d)
    vstroke(g, d, d.gw(534, 1.1) * 0.44, f=0.72)


@glyph("estimated", 0x212E, sp="OC")
def estimated(g, d):
    cap_e(g, d)


# ------------------------------------------------------------ Vietnamese --
def horn_on_bowl(g, d, W, cy, ry):
    P = pt(W / 2, cy, W / 2, ry, 0.36)
    r = d.gw(74, 0.3)
    horn(g, d, P[0] - r * 0.45, P[1] - d.tc * 0.55)


@glyph("Ohorn", 0x1A0, sp="OA")
def Ohorn(g, d):
    O(g, d)
    horn_on_bowl(g, d, d.gw(694, 1.2), CAP / 2, CAP / 2 + OV)


@glyph("ohorn", 0x1A1, sp="OA")
def ohorn(g, d):
    o(g, d)
    horn_on_bowl(g, d, d.gw(464, 1.2), XH / 2, XH / 2 + OV)


@glyph("Uhorn", 0x1AF, sp="HA")
def Uhorn(g, d):
    U(g, d)
    W = d.gw(578, 1.2)
    horn(g, d, W - d.s * 0.55, CAP - d.tc)


@glyph("uhorn", 0x1B0, sp="HA")
def uhorn(g, d):
    u(g, d)
    W = d.gw(404)
    horn(g, d, W - d.s * 0.55, XH - d.tc)


# --------------------------------------------------------------- Cyrillic --
@letter(U_(0x411), 0x411, sp="HO")
def Be(g, d):
    W = d.gw(530, 1.1)
    rect(g, 0, 0, d.s, CAP)
    rect(g, 0, CAP - d.t, W - d.gw(24, 0.2), CAP)
    dbowl(g, d, d.s / 2, W, 0, CAP * 0.56)


@letter(U_(0x413), 0x413, 0x393, sp="HT")
def Ge(g, d):
    rect(g, 0, 0, d.s, CAP)
    rect(g, 0, CAP - d.t, d.gw(430, 0.8), CAP)


@letter(U_(0x490), 0x490, sp="HT")
def Geupturn(g, d):
    W = d.gw(430, 0.8)
    Ge(g, d)
    rect(g, W - d.s * 0.92, CAP - d.t, W, CAP + d.gw(140, 0.2))


@letter(U_(0x492), 0x492, sp="TT")
def Gestroke(g, d):
    Ge(g, d)
    bar_across(g, d, -d.gw(56, 0.3), d.s + d.gw(160, 0.3), CAP * 0.47)


@letter(U_(0x414), 0x414, sp="AA")
def De(g, d):
    W = d.gw(650, 1.4)
    s, t = d.s, d.t
    ox = d.gw(52, 0.3)
    xl, xr = ox + W * 0.17, W - ox
    dd = d.gw(150, 0.3)
    diag_in(g, ox, t, xl, CAP - t, d.td, 1, 1, t / 2, t / 2)
    rect(g, xl, CAP - t, xr, CAP)
    rect(g, xr - s, 0, xr, CAP)
    rect(g, 0, 0, W, t)
    rect(g, 0, -dd, s * 0.92, t); rect(g, W - s * 0.92, -dd, W, t)


def zhe_half(g, d, xm, W):
    s = d.s
    yj = CAP * 0.30
    hx = hx_of(d.td, W - xm, CAP - yj)
    pa, pb = (W - hx - d.gw(6), CAP), (xm, yj)
    diag(g, pa, pb, d.td, HZ, VT)
    am = lerp(pb, pa, 0.38)
    ua = unit((pa[0] - pb[0], pa[1] - pb[1]))
    xr = W
    for _ in range(5):
        xr = W - hx_of(d.td, xr - am[0], am[1])
    diag(g, am, (xr, 0), d.td, ua, HZ)


@letter(U_(0x416), 0x416, sp="VV")
def Zhe(g, d):
    W = d.gw(860, 2.2)
    xm = W / 2
    rect(g, xm - d.s / 2, 0, xm + d.s / 2, CAP)
    zhe_half(g, d, xm, W)
    st = len(g.items)
    zhe_half(g, d, xm, W)
    xform(g, lambda x_, y_: (2 * xm - x_, y_), st)
    g.anchor = xm


@letter(U_(0x417), 0x417, sp="CO")
def Ze(g, d):
    REG["three"](g, d)


@letter(U_(0x418), 0x418, sp="HH")
def Ii(g, d):
    W = d.gw(596, 1.2)
    s = d.s
    rect(g, 0, 0, s, CAP); rect(g, W - s, 0, W, CAP)
    diag_in(g, 0, 0, W, CAP, d.td * 0.98, 1, -1)
    g.anchor = W / 2


@letter(U_(0x41B), 0x41B, sp="VH")
def El(g, d):
    W = d.gw(580, 1.3)
    s, t = d.s, d.t
    xl = W * 0.20
    diag_in(g, 0, 0, xl, CAP - t, d.td, 1, 1, 0, t / 2)
    rect(g, xl, CAP - t, W, CAP)
    rect(g, W - s, 0, W, CAP)


@letter(U_(0x41F), 0x41F, 0x3A0, sp="HH")
def Pe(g, d):
    W = d.gw(568, 1.2)
    s = d.s
    rect(g, 0, 0, s, CAP); rect(g, W - s, 0, W, CAP); rect(g, 0, CAP - d.t, W, CAP)
    g.anchor = W / 2


@letter(U_(0x423), 0x423, sp="VV")
def Uk(g, d):
    W = d.gw(600, 1.6)
    xb = W * 0.22
    yj = CAP * 0.34
    cr = W
    for _ in range(6):
        cr = W - hx_of(d.td, cr - xb, CAP)
    diag(g, (cr, CAP), (xb, 0), d.td)
    xj = xb + (cr - xb) * yj / CAP
    ur = unit((cr - xb, CAP))
    cl = 0
    for _ in range(6):
        cl = hx_of(d.td, xj - cl, CAP - yj)
    diag(g, (cl, CAP), (xj, yj), d.td, HZ, ur)
    g.anchor = W / 2


@letter(U_(0x424), 0x424, 0x3A6, sp="OO")
def Ef(g, d):
    W = d.gw(720, 1.4)
    rect(g, W / 2 - d.s / 2, 0, W / 2 + d.s / 2, CAP)
    ring(g, W / 2, CAP * 0.52, W / 2, CAP * 0.31, d.so, d.tc)
    g.anchor = W / 2


@letter(U_(0x426), 0x426, sp="HH")
def Tse(g, d):
    W = d.gw(580, 1.2)
    s = d.s
    rect(g, 0, 0, s, CAP); rect(g, W - s, 0, W, CAP); rect(g, 0, 0, W, d.t)
    tail(g, d, W)
    g.anchor = W / 2


def che(g, d, W):
    s = d.s
    rect(g, W - s, 0, W, CAP)
    yb = CAP * 0.36
    ry = d.gw(190, 0.3)
    cy = yb + ry
    band(g, W / 2, cy, W / 2, ry, 2, 4, s, d.tc, s, d.tc)
    rect(g, 0, cy, s, CAP)


@letter(U_(0x427), 0x427, sp="HH")
def Che(g, d):
    che(g, d, d.gw(540, 1.2))


@letter(U_(0x428), 0x428, sp="HH")
def Sha(g, d):
    W = d.gw(800, 2.2)
    s = d.s
    for x in (0, W / 2 - s / 2, W - s):
        rect(g, x, 0, x + s, CAP)
    rect(g, 0, 0, W, d.t)
    g.anchor = W / 2


@letter(U_(0x429), 0x429, sp="HH")
def Shcha(g, d):
    Sha(g, d)
    tail(g, d, d.gw(800, 2.2))


@letter(U_(0x42C), 0x42C, sp="HO")
def Soft(g, d):
    rect(g, 0, 0, d.s, CAP)
    dbowl(g, d, d.s / 2, d.gw(500, 1.1), 0, CAP * 0.56)


@letter(U_(0x42A), 0x42A, sp="TO")
def Hard(g, d):
    xs = d.gw(140, 0.4)
    rect(g, 0, CAP - d.t, xs + d.s, CAP)
    st = len(g.items)
    Soft(g, d)
    xform(g, lambda x_, y_: (x_ + xs, y_), st)


@letter(U_(0x42B), 0x42B, sp="HH")
def Yeru(g, d):
    Soft(g, d)
    x2 = d.gw(500, 1.1) + d.gw(110, 0.6)
    rect(g, x2, 0, x2 + d.s, CAP)


@letter(U_(0x42D), 0x42D, sp="CO")
def Ereversed(g, d):
    W = d.gw(606, 1.2)
    band(g, W / 2, CAP / 2, W / 2, CAP / 2 + OV, 0.32, 3.70, d.so, d.tc)
    rect(g, d.so * 0.5, CAP / 2 - d.t / 2, W * 0.64, CAP / 2 + d.t / 2)
    mirror(g)
    g.anchor = -W / 2


@letter(U_(0x404), 0x404, sp="OC")
def Eukr(g, d):
    W = d.gw(606, 1.2)
    C(g, d)
    rect(g, d.so * 0.5, CAP / 2 - d.t / 2, W * 0.64, CAP / 2 + d.t / 2)


@letter(U_(0x42E), 0x42E, sp="HO")
def Yu(g, d):
    s = d.s
    R = d.gw(300, 0.6)
    xo = s + d.gw(70, 0.3)
    rect(g, 0, 0, s, CAP)
    rect(g, s / 2, CAP / 2 - d.t / 2, xo + d.so / 2, CAP / 2 + d.t / 2)
    ring(g, xo + R, CAP / 2, R, CAP / 2 + OV, d.so, d.tc)


@letter(U_(0x42F), 0x42F, sp="VH")
def Ya(g, d):
    R(g, d)
    mirror(g)


def dje_tshe(g, d, hook):
    s = d.s
    xs = d.gw(140, 0.5)
    W = d.gw(620, 1.4)
    rect(g, 0, CAP - d.t, xs + s + d.gw(180, 0.4), CAP)
    rect(g, xs, 0, xs + s, CAP)
    cy = arch(g, d, xs, W, CAP * 0.62 + OV)
    if hook:
        cyj = hook_down(g, d, W)
        rect(g, W - s, cyj, W, cy)
    else:
        rect(g, W - s, 0, W, cy)


@letter(U_(0x402), 0x402, sp="TH")
def Dje(g, d):
    dje_tshe(g, d, True)


@letter(U_(0x40B), 0x40B, sp="TH")
def Tshe(g, d):
    dje_tshe(g, d, False)


@letter(U_(0x409), 0x409, sp="VO")
def Lje(g, d):
    El(g, d)
    xr = d.gw(580, 1.3)
    dbowl(g, d, xr - d.s / 2, xr + d.gw(260, 0.6), 0, CAP * 0.56)


@letter(U_(0x40A), 0x40A, sp="HO")
def Nje(g, d):
    s = d.s
    x2 = d.gw(420, 1.0)
    ym = CAP * 0.56
    rect(g, 0, 0, s, CAP)
    rect(g, s / 2, ym - d.tc, x2 + s / 2, ym)
    rect(g, x2, 0, x2 + s, CAP)
    dbowl(g, d, x2 + s / 2, x2 + s + d.gw(250, 0.5), 0, ym)


@letter(U_(0x40F), 0x40F, sp="HH")
def Dzhe(g, d):
    W = d.gw(568, 1.2)
    s = d.s
    rect(g, 0, 0, s, CAP); rect(g, W - s, 0, W, CAP); rect(g, 0, 0, W, d.t)
    rect(g, W / 2 - s / 2, -d.gw(150, 0.3), W / 2 + s / 2, d.t)
    g.anchor = W / 2


@letter(U_(0x496), 0x496, sp="VV")
def Zhetail(g, d):
    Zhe(g, d); tail(g, d, d.gw(860, 2.2))


@letter(U_(0x49A), 0x49A, sp="HV")
def Katail(g, d):
    K(g, d); tail(g, d, d.gw(548, 1.4))


@letter(U_(0x4A2), 0x4A2, sp="HH")
def Entail(g, d):
    H(g, d); tail(g, d, d.gw(568, 1.2))


@letter(U_(0x4B2), 0x4B2, sp="VV")
def Hatail(g, d):
    X(g, d); tail(g, d, d.gw(608, 1.6))


@letter(U_(0x4B6), 0x4B6, sp="HH")
def Chetail(g, d):
    W = d.gw(540, 1.2)
    che(g, d, W); tail(g, d, W)


@letter(U_(0x4B0), 0x4B0, sp="VV")
def Ustraightstroke(g, d):
    Y(g, d)
    W = d.gw(604, 1.6)
    bar_across(g, d, W * 0.20, W * 0.80, CAP * 0.27)


@letter(U_(0x4BA), 0x4BA, sp="HH")
def Shha(g, d):
    W = d.gw(560, 1.2)
    rect(g, 0, 0, d.s, CAP)
    cy = arch(g, d, 0, W, CAP * 0.62 + OV)
    rect(g, W - d.s, 0, W, cy)


@letter(U_(0x4E8), 0x4E8, sp="OO")
def Obarred(g, d):
    O(g, d)
    W = d.gw(694, 1.2)
    rect(g, d.so * 0.5, CAP / 2 - d.t / 2, W - d.so * 0.5, CAP / 2 + d.t / 2)


@letter(U_(0x4E9), 0x4E9, sp="OO")
def obarred(g, d):
    o(g, d)
    W = d.gw(464, 1.2)
    rect(g, d.so * 0.5, XH / 2 - d.t / 2, W - d.so * 0.5, XH / 2 + d.t / 2)


# lowercase: small capitals of the drawings above
for _cpl, _cap in [(0x431, None), (0x432, "B"), (0x433, U_(0x413)), (0x434, U_(0x414)),
                   (0x436, U_(0x416)), (0x437, U_(0x417)), (0x438, U_(0x418)), (0x43B, U_(0x41B)),
                   (0x43C, "M"), (0x43D, "H"), (0x43F, U_(0x41F)), (0x442, "T"),
                   (0x446, U_(0x426)), (0x447, U_(0x427)), (0x448, U_(0x428)), (0x449, U_(0x429)),
                   (0x44A, U_(0x42A)), (0x44B, U_(0x42B)), (0x44C, U_(0x42C)), (0x44D, U_(0x42D)),
                   (0x44E, U_(0x42E)), (0x44F, U_(0x42F)), (0x454, U_(0x404)), (0x459, U_(0x409)),
                   (0x45A, U_(0x40A)), (0x45F, U_(0x40F)), (0x491, U_(0x490)), (0x493, U_(0x492)),
                   (0x497, U_(0x496)), (0x4A3, U_(0x4A2)), (0x4B7, U_(0x4B6))]:
    if _cap:
        lc(_cpl, _cap)


@letter(U_(0x431), 0x431, sp="OO")
def be(g, d):
    """б: a bowl whose left side rises to the ascender and turns right."""
    W = d.gw(470, 1.2)
    ring(g, W / 2, XH / 2, W / 2, XH / 2 + OV, d.so, d.tc)
    band(g, W / 2, XH / 2, W / 2, ASC + OV - XH / 2, 1, 2, d.so, d.tc, d.so, d.tc)
    rect(g, W / 2 - 1, ASC + OV - d.tc, W * 0.90, ASC + OV)
    g.anchor = W / 2


@letter(U_(0x444), 0x444, sp="OO")
def ef(g, d):
    """ф: a stem from descender to ascender between two bowls."""
    W = d.gw(640, 1.6)
    rect(g, W / 2 - d.s / 2, DESC, W / 2 + d.s / 2, ASC)
    ring(g, W / 2, XH / 2, W / 2, XH / 2 + OV, d.so, d.tc)
    g.anchor = W / 2


@letter(U_(0x452), 0x452, sp="TH")
def dje(g, d):
    hbar(g, d)
    W = d.gw(404)
    g.items.pop(2)          # h's right stem: it runs on into a hook instead
    cy = XH + OV - d.ary
    cyj = hook_down(g, d, W)
    rect(g, W - d.s, cyj, W, cy)


@letter(U_(0x49B), 0x49B, sp="HV")
def katail(g, d):
    kgreenlandic(g, d); tail(g, d, d.gw(400, 1.2))


@letter(U_(0x4B3), 0x4B3, sp="VV")
def hatail(g, d):
    x(g, d); tail(g, d, d.gw(432, 1.5))


def y_straight(g, d, W, top, ym, bot):
    s = d.s
    xm = W / 2
    cl, cr = 0, W
    for _ in range(6):
        cl = hx_of(d.td, xm - cl, top - ym)
        cr = W - hx_of(d.td, cr - xm, top - ym)
    diag(g, (cl, top), (xm, ym), d.td, HZ, VT)
    diag(g, (cr, top), (xm, ym), d.td, HZ, VT)
    rect(g, xm - s / 2, bot, xm + s / 2, ym)


@letter(U_(0x4AF), 0x4AF, sp="VV")
def ustraight(g, d):
    y_straight(g, d, d.gw(452, 1.6), XH, 0, DESC)


@letter(U_(0x4B1), 0x4B1, sp="VV")
def ustraightstroke(g, d):
    W = d.gw(452, 1.6)
    y_straight(g, d, W, XH, 0, DESC)
    bar_across(g, d, W / 2 - d.gw(120, 0.4), W / 2 + d.gw(120, 0.4), DESC * 0.42)


# ------------------------------------------------------------------ Greek --
@letter(U_(0x398), 0x398, sp="OO")
def Theta(g, d):
    O(g, d)
    W = d.gw(694, 1.2)
    rect(g, W * 0.30, CAP / 2 - d.t / 2, W * 0.70, CAP / 2 + d.t / 2)


@letter(U_(0x39B), 0x39B, sp="VV")
def Lambda(g, d):
    W = d.gw(620, 1.7)
    diag_in(g, 0, 0, W / 2, CAP, d.td, 1, 0)
    diag_in(g, W / 2, CAP, W, 0, d.td, 0, -1)
    g.anchor = W / 2


@letter(U_(0x39E), 0x39E, sp="AA")
def Xi(g, d):
    W = d.gw(540, 1.0)
    t = d.t
    rect(g, 0, CAP - t, W, CAP)
    rect(g, W * 0.12, CAP / 2 - t / 2, W * 0.88, CAP / 2 + t / 2)
    rect(g, 0, 0, W, t)


@letter(U_(0x3A3), 0x3A3, sp="AA")
def Sigma(g, d):
    sigma_cap(g, d, CAP, 0, d.gw(540, 1.0))


def psi(g, d, W, top, yb, stem_lo, stem_hi):
    s = d.s
    ry = (top - yb) * 0.5
    cy = yb + ry
    rect(g, W / 2 - s / 2, stem_lo, W / 2 + s / 2, stem_hi)
    band(g, W / 2, cy, W / 2, ry, 2, 4, s, d.tc, s, d.tc)
    rect(g, 0, cy, s, top); rect(g, W - s, cy, W, top)
    g.anchor = W / 2


@letter(U_(0x3A8), 0x3A8, sp="HH")
def Psi(g, d):
    psi(g, d, d.gw(720, 1.6), CAP, CAP * 0.26, 0, CAP)


@letter(U_(0x3CF), 0x3CF, sp="HV")
def Kai(g, d):
    K(g, d); tail(g, d, d.gw(548, 1.4))


@letter(U_(0x3B1), 0x3B1, sp="OH")
def alpha(g, d):
    W = b_shape(g, d, XH, 0)
    mirror(g)
    g.anchor = -W / 2


@letter(U_(0x3B2), 0x3B2, sp="HA")
def beta(g, d):
    germandbls(g, d)
    rect(g, 0, DESC, d.s, 20)


@letter(U_(0x3B3), 0x3B3, sp="VV")
def gamma(g, d):
    # arms meet on the baseline and a stem drops into the descender: a v with its point
    # merely lowered read as ν at text sizes
    W = d.gw(452, 1.6)
    vee(g, d, 0, W, XH, 0)
    s = d.s
    rect(g, W / 2 - s / 2, DESC * 0.86, W / 2 + s / 2, d.t)
    g.anchor = W / 2


@letter(U_(0x3B4), 0x3B4, sp="OO")
def delta(g, d):
    W = d.gw(464, 1.2)
    ring(g, W / 2, XH / 2, W / 2, XH / 2 + OV, d.so, d.tc)
    ry = (ASC + OV - XH + d.tc * 0.5) / 2
    band(g, W * 0.48, ASC + OV - ry, W * 0.36, ry, 0.5, 3.0, d.so, d.tc)
    g.anchor = W / 2


@letter(U_(0x3B5), 0x3B5, sp="OC")
def epsilon(g, d):
    small(g, d, "three", XH / CAP, 0, 0, CAP / XH)
    mirror(g)


@letter(U_(0x3B6), 0x3B6, sp="AA")
def zeta(g, d):
    # a bar over a tall curved spine that ends in the ς / ξ tail; drawn as a straight
    # diagonal it was a Latin Z, and read as capital Ζ in running Greek
    W = d.gw(400, 1.2)
    t = d.t
    # the bar runs out of the top of the spine, at the spine's thickness: started further left
    # its square corner stuck out past the curve, and the step under it showed
    rect(g, W / 2, ASC - d.tc, W, ASC)
    cy, ry = (ASC - OV) / 2, (ASC + OV) / 2
    band(g, W / 2, cy, W / 2, ry, 1.0, 3.0, d.so, d.tc)
    tail_hook(g, d, W / 2, W * 0.86)


@letter(U_(0x3B7), 0x3B7, sp="HH")
def eta(g, d):
    W = d.gw(404)
    rect(g, 0, 0, d.s, XH)
    cy = arch(g, d, 0, W, XH + OV)
    rect(g, W - d.s, DESC, W, cy)
    g.anchor = W / 2


@letter(U_(0x3B8), 0x3B8, sp="OO")
def theta(g, d):
    W = d.gw(452, 1.1)
    ring(g, W / 2, ASC / 2, W / 2, ASC / 2 + OV, d.so, d.tc)
    rect(g, d.so * 0.5, ASC / 2 - d.t / 2, W - d.so * 0.5, ASC / 2 + d.t / 2)


@letter(U_(0x3B9), 0x3B9, sp="HC")
def iota(g, d):
    s = d.s
    ry, rx = d.gw(112, 0.3), d.gw(104, 0.7)
    cy = ry - OV
    rect(g, 0, cy, s, XH)
    band(g, rx, cy, rx, ry, 2, 3.44, d.tc, d.tc, s, d.tc)
    g.anchor = s / 2


@letter(U_(0x3BB), 0x3BB, sp="VV")
def lambda_(g, d):
    W = d.gw(480, 1.5)
    ca, cb = diag_in(g, 0, ASC, W, 0, d.td, 1, -1)
    ym = XH * 0.60
    pm = (ca + (cb - ca) * (ASC - ym) / ASC, ym)
    ua = unit((cb - ca, -ASC))
    xl = 0
    for _ in range(5):
        xl = hx_of(d.td, pm[0] - xl, ym)
    diag(g, pm, (xl, 0), d.td, ua, HZ)


@letter(U_(0x3BE), 0x3BE, sp="AA")
def xi(g, d):
    W = d.gw(400, 1.1)
    t = d.t
    rect(g, d.gw(24), ASC - t, W, ASC)
    hgt = ASC - t - d.gw(36, 0.2)
    sc, swf = hgt / CAP, CAP / hgt
    small(g, d, lambda g_, d_: three_sk(g_, d_, -1), sc, 0, 0, swf)
    b_ = ink(g.items[1:])
    xform(g, lambda x_, y_: (b_[0] + b_[1] - x_, y_), 1)
    # from the bottom of the lower bowl, at that bowl's own (scaled) thickness
    tb = D(d.sw * swf * (1 - 0.18 * d.hv)).tc * sc
    tail_hook(g, d, (b_[0] + b_[1]) / 2, W, tb, -OV * sc)


@letter(U_(0x3C1), 0x3C1, sp="HO")
def rho(g, d):
    o(g, d)
    rect(g, 0, DESC, d.so, XH / 2)


@letter(U_(0x3C2), 0x3C2, sp="OC")
def sigmafinal(g, d):
    W = d.gw(414, 1.1)
    band(g, W / 2, XH / 2, W / 2, XH / 2 + OV, 0.38, 3.0, d.so, d.tc)
    tail_hook(g, d, W / 2, W * 0.86)
    g.anchor = W / 2


@letter(U_(0x3C3), 0x3C3, sp="OT")
def sigma(g, d):
    W = d.gw(464, 1.2)
    ring(g, W / 2, XH / 2, W / 2, XH / 2 + OV, d.so, d.tc)
    rect(g, W / 2, XH + OV - d.tc, W + d.gw(90, 0.5), XH + OV)
    g.anchor = W / 2


@letter(U_(0x3C4), 0x3C4, sp="TT")
def tau(g, d):
    W = d.gw(400, 0.8)
    s = d.s
    ox = W / 2 - s / 2
    ry, rx = d.gw(112, 0.3), d.gw(104, 0.7)
    cy = ry - OV
    rect(g, ox, cy, ox + s, XH)
    band(g, ox + rx, cy, rx, ry, 2, 3.44, d.tc, d.tc, s, d.tc)
    rect(g, 0, XH - d.t, W, XH)
    g.anchor = W / 2


@letter(U_(0x3C5), 0x3C5, sp="HH")
def upsilon(g, d):
    W = d.gw(430, 1.2)
    s = d.s
    ry = XH * 0.46
    cy = ry - OV
    band(g, W / 2, cy, W / 2, ry, 2, 4, d.so, d.tc, d.so, d.tc)
    rect(g, 0, cy, d.so, XH); rect(g, W - d.so, cy, W, XH)
    g.anchor = W / 2


@letter(U_(0x3C6), 0x3C6, sp="OO")
def phi(g, d):
    W = d.gw(600, 1.4)
    ring(g, W / 2, XH / 2, W / 2, XH / 2 + OV, d.so, d.tc)
    rect(g, W / 2 - d.s / 2, DESC, W / 2 + d.s / 2, ASC)
    g.anchor = W / 2


@letter(U_(0x3C7), 0x3C7, sp="VV")
def chi(g, d):
    W = d.gw(470, 1.5)
    diag_in(g, 0, XH, W, DESC, d.td, 1, -1)
    diag_in(g, W, XH, 0, DESC, d.td, -1, 1)
    g.anchor = W / 2


@letter(U_(0x3C8), 0x3C8, sp="HH")
def psi_(g, d):
    psi(g, d, d.gw(560, 1.4), XH, 0, DESC, ASC)


@letter(U_(0x3C9), 0x3C9, sp="HH")
def omega(g, d):
    W = d.gw(650, 2.0)
    s = d.s
    xm = W / 2
    ry = XH * 0.46
    cy = ry - OV
    rx = (xm + s / 2) / 2
    # each bowl's sides are as thick as the stems they run into: d.so at the outer stems, s at the middle one,
    # so the stems' edges land exactly on the bowls' inner and outer curves (no step at the joins)
    band(g, rx, cy, rx, ry, 2, 4, s, d.tc, d.so, d.tc)
    band(g, W - rx, cy, rx, ry, 2, 4, d.so, d.tc, s, d.tc)
    rect(g, 0, cy, d.so, XH); rect(g, W - d.so, cy, W, XH)
    rect(g, xm - s / 2, cy, xm + s / 2, XH * 0.64)
    g.anchor = W / 2


@letter(U_(0x3D7), 0x3D7, sp="HV")
def kai(g, d):
    kgreenlandic(g, d); tail(g, d, d.gw(400, 1.2))


for _nm, _u, _k in [(U_(0x384), 0x384, "tonos"), (U_(0x385), 0x385, "dialytikatonos")]:
    register(_nm, _u, spacing_accent(_k), "AA")

# accented letters
_COMP += [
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

BASE_OF.update({"Ohorn": "O", "ohorn": "o", "Uhorn": "U", "uhorn": "u"})

_register_composites()

# Greek and Cyrillic letters that are the Latin drawing
for _nm, _cps in [("A", (0x410, 0x391)), ("B", (0x412, 0x392)), ("E", (0x415, 0x395)), ("K", (0x41A, 0x39A)),
                  ("M", (0x41C, 0x39C)), ("H", (0x41D, 0x397)), ("O", (0x41E, 0x39F)), ("P", (0x420, 0x3A1)),
                  ("C", (0x421,)), ("T", (0x422, 0x3A4)), ("X", (0x425, 0x3A7)), ("Z", (0x396,)),
                  ("I", (0x406, 0x399)), ("J", (0x408,)), ("N", (0x39D,)), ("Y", (0x4AE, 0x3A5)),
                  ("Edieresis", (0x401,)), ("Idieresis", (0x407, 0x3AA)), ("Ydieresis", (0x3AB,)),
                  (uname(0x18F), (0x4D8,)), ("a", (0x430,)), ("e", (0x435,)), ("o", (0x43E, 0x3BF)),
                  ("p", (0x440,)), ("c", (0x441,)), ("y", (0x443,)), ("x", (0x445,)), ("i", (0x456,)),
                  ("j", (0x458,)), ("edieresis", (0x451,)), ("idieresis", (0x457,)),
                  ("kgreenlandic", (0x43A, 0x3BA)), ("h", (0x4BB,)), ("hbar", (0x45B,)),
                  (uname(0x259), (0x4D9,)), ("v", (0x3BD,)), ("mu", (0x3BC,)),
                  ("semicolon", (0x37E,)), ("periodcentered", (0x387,))]:
    also(_nm, *_cps)
also(U_(0x374), 0x2B9)       # the Greek numeral sign decomposes to the modifier prime
also(uname(0x25CF), 0x23FA)

# ------------------------------------------------------- combining marks ---
# Zero-width accents for any letter + accent sequence without its own glyph
# (Guarani g̃, Lithuanian ė̃ ...). The mark feature attaches them to every base
# letter; after a capital, ccmp swaps in flatter capital (.case) forms, and i and
# j lose their dots.
COMB = [(0x300, "grave", "top"), (0x301, "acute", "top"), (0x302, "circumflex", "top"),
        (0x303, "tilde", "top"), (0x304, "macron", "top"), (0x306, "breve", "top"),
        (0x307, "dotaccent", "top"), (0x308, "dieresis", "top"), (0x30A, "ring", "top"),
        (0x30B, "hungarumlaut", "top"), (0x30C, "caron", "top"), (0x312, "commaabove", "top"),
        (0x326, "commabelow", "bottom"), (0x327, "cedilla", "bottom"), (0x328, "ogonek", "ogonek"),
        (0x309, "hookabove", "top"), (0x31B, "horn", "horn"), (0x323, "dotbelow", "bottom")]
MARKS = {}      # glyph name -> (anchor class, case)


def _register_marks():
    for cp, kind, cls in COMB:
        cases = ("lower", "upper") if cls == "top" else ("lower",)
        for case in cases:
            def fn(g, d, kind=kind, case=case):
                accent(g, d, kind, 0, case)
                g.box = (0, 0)          # no advance: the ink hangs on the origin
            nm = uname(cp) + (".case" if case == "upper" else "")
            register(nm, cp if case == "lower" else [], fn, "--")
            MARKS[nm] = (cls, case)


_register_marks()

# ------------------------------------------------------------------ figures --
# The default figures are tabular: every one centred on one fixed width, so
# clocks, counters, scores and timecodes never jitter, also where an app (an OBS
# text source, a chat overlay) can't turn OpenType features on. They are never
# kerned. The proportional figures (.pf, through pnum) are the same drawings
# spaced from their ink like letters, and kerned, for years and numbers in text.
# Regular left/right sidebearings of the proportional figures, scaled with weight
# like the letter classes.
FIGS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "zero.slash"]
FIGSET = set(FIGS)
PFIGS = [f + ".pf" for f in FIGS]
PFIGSET = set(PFIGS)
PNUM_SB = {"zero": (48, 48), "one": (54, 72), "two": (40, 40), "three": (34, 46), "four": (24, 44),
           "five": (52, 44), "six": (48, 42), "seven": (36, 22), "eight": (46, 46), "nine": (42, 48),
           "zero.slash": (48, 48)}


# Shape of each side, as letter spacing classes, so kerning knows which sides
# are open (the 7's underside, the 4's diagonal, the 1's flag) and which are not.
PNUM_KIND = {"zero": "OO", "one": "HH", "two": "AA", "three": "CO", "four": "AA", "five": "CO",
             "six": "OC", "seven": "HT", "eight": "OO", "nine": "CO", "zero.slash": "OO"}


def _register_figs():
    for base in FIGS:
        register(base + ".pf", [], REG[base], PNUM_KIND[base])


_register_figs()


# ================================================================ BUILD ====
SB = {  # Regular sidebearings and kerning reference distance per class
    "lower": {"H": (60, 60), "O": (44, 44), "V": (12, 56), "C": (34, 50), "A": (26, 50),
              "T": (20, 56), "P": (46, 44), "Q": (40, 46), "F": (0, 0), "M": (0, 0), "-": (0, 0)},
    "upper": {"H": (78, 78), "O": (46, 46), "V": (8, 62), "C": (40, 56), "A": (30, 56),
              "T": (16, 62), "P": (46, 44), "Q": (40, 46), "F": (0, 0), "M": (0, 0), "-": (0, 0)},
}


def case_of(name):
    if name.split(".")[0] in ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"):
        return "upper"      # figures stand at cap height
    return "upper" if is_upper(name) else "lower"


def sb_at(v, sw):
    """Sidebearings tighten as the stem grows, more gently past Bold so the
    heavy weights don't clot."""
    k = min(sw, HEAVY_FROM) - REF_SW + 0.6 * max(0.0, sw - HEAVY_FROM)
    return v - k * 0.16 * (v / 60)


def sidebearing(name, side, sw):
    kind = SPACE[name][side]
    if kind.isdigit() or kind == "-":
        return 0
    v = SB[case_of(name)][kind][0]
    return sb_at(v, sw)


def ink(items):
    xs = []
    for it in items:
        if it[0] == "X":
            continue
        hw = it[2] / 2 if it[0] == "S" else 0
        cur = None
        for c in it[1].cmds:
            if c[0] in "ML":
                xs += [c[1][0] - hw, c[1][0] + hw]; cur = c[1]
            elif c[0] == "C":
                p0, p1, p2, p3 = cur, c[1], c[2], c[3]
                for j in range(1, 17):
                    tt = j / 16
                    mt = 1 - tt
                    x_ = mt ** 3 * p0[0] + 3 * mt * mt * tt * p1[0] + 3 * mt * tt * tt * p2[0] + tt ** 3 * p3[0]
                    xs += [x_ - hw, x_ + hw]
                cur = p3
    return (min(xs), max(xs)) if xs else (0, 0)


def make(name, sw):
    d = D(sw)
    g = M.G(d)
    REG[name](g, d)
    nsp = getattr(g, "nsp", len(g.items))
    box = getattr(g, "box", None) or ink(g.items[:nsp])
    lsb, rsb = sidebearing(name, 0, sw), sidebearing(name, 1, sw)
    if name in PFIGSET:
        lsb, rsb = (sb_at(v, sw) for v in PNUM_SB[name[:-3]])
    tab = TAB(d) if name in FIGSET else getattr(g, "tab", None)
    if tab:
        adv = tab
        shift = round((adv - (box[1] - box[0])) / 2 - box[0] + getattr(g, "tabshift", 0))
    else:
        shift = round(lsb - box[0])
        adv = round(box[1] - box[0] + lsb + rsb)
    if shift:
        xform(g, lambda x_, y_: (x_ + shift, y_))
    g.shift = shift
    if ITALIC:      # slant about half the x-height, so the spacing stays balanced
        T = math.tan(math.radians(SLANT))
        xform(g, lambda x_, y_: (x_ + (y_ - XH / 2) * T, y_))
    g.adv = adv
    return g, adv


FEA_BASE = """
languagesystem DFLT dflt;
languagesystem latn dflt;

@FIG_T = [zero one two three four five six seven eight nine zero.slash];
@FIG_P = [zero.pf one.pf two.pf three.pf four.pf five.pf six.pf seven.pf eight.pf nine.pf zero.slash.pf];
@DIGIT = [@FIG_P @FIG_T];

feature calt {
    # timecodes and clock times: a colon between figures centres on figure height
    sub @DIGIT colon' @DIGIT by colon.tc;
} calt;

feature zero {
    sub zero by zero.slash;
    sub zero.pf by zero.slash.pf;
} zero;

feature ss01 {
    featureNames { name "Slashed zero"; };
    sub zero by zero.slash;
    sub zero.pf by zero.slash.pf;
} ss01;

# figures are tabular by default, one width for clocks, counters and columns;
# pnum gives proportional figures, spaced and kerned like letters
feature tnum {
    sub @FIG_P by @FIG_T;
} tnum;

feature pnum {
    sub @FIG_T by @FIG_P;
} pnum;
"""

# ---------------------------------------------------------------- kerning --
OPEN = set("VTACPQ")
KERN_BASES = (list("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz")
              + ["dotlessi", "germandbls", "AE", "OE", "ae", "oe", "Oslash", "oslash", "Thorn", "thorn",
                 "Eth", "eth", "Lslash", "lslash", "Hbar", "hbar", "Tbar", "tbar", "kgreenlandic",
                 "Ldot", "ldot", "Eng", "eng", "IJ", "ij", "napostrophe", "longs",
                 uname(0x1E9E), uname(0x18F), uname(0x259),
                 "period", "comma", "colon", "semicolon", "hyphen", "endash", "emdash",
                 "quotesingle", "quotedbl", "quoteleft", "quoteright", "quotedblleft", "quotedblright",
                 "quotesinglbase", "quotedblbase", "parenleft", "parenright", "bracketleft", "bracketright",
                 "braceleft", "braceright", "exclam", "question", "slash", "ellipsis",
                 "guilsinglleft", "guilsinglright", "guillemotleft", "guillemotright", "ampersand"])
KERN_BASES += EXTRA_KERN
GLYPH_NAME_OF = {"A": "A"}
STEP = 10
_KERN = None


class _Segs:
    def __init__(s):
        s.segs, s.cur, s.start = [], None, None

    def moveTo(s, p):
        s.cur = s.start = p

    def lineTo(s, p):
        s.segs.append((s.cur, p)); s.cur = p

    def curveTo(s, *pts):
        p0 = s.cur
        a, b, c = pts[-3:] if len(pts) >= 3 else (pts[0], pts[0], pts[-1])
        prev = p0
        for j in range(1, 13):
            t = j / 12; m_ = 1 - t
            q = (m_ ** 3 * p0[0] + 3 * m_ * m_ * t * a[0] + 3 * m_ * t * t * b[0] + t ** 3 * c[0],
                 m_ ** 3 * p0[1] + 3 * m_ * m_ * t * a[1] + 3 * m_ * t * t * b[1] + t ** 3 * c[1])
            s.segs.append((prev, q)); prev = q
        s.cur = c

    def qCurveTo(s, *pts):
        from fontTools.pens.basePen import decomposeQuadraticSegment
        for b, c in decomposeQuadraticSegment(pts):
            p0 = s.cur
            prev = p0
            for j in range(1, 9):
                t = j / 8; m_ = 1 - t
                q = (m_ * m_ * p0[0] + 2 * m_ * t * b[0] + t * t * c[0],
                     m_ * m_ * p0[1] + 2 * m_ * t * b[1] + t * t * c[1])
                s.segs.append((prev, q)); prev = q
            s.cur = c

    def closePath(s):
        if s.cur != s.start:
            s.segs.append((s.cur, s.start))
        s.cur = s.start

    endPath = closePath


Y0, Y1 = -260, 980


def profile(path):
    n_ = (Y1 - Y0) // STEP
    L = [None] * n_
    R = [None] * n_
    pen = _Segs()
    path.draw(pen)
    for (x0, y0), (x1, y1) in pen.segs:
        lo, hi = min(y0, y1), max(y0, y1)
        i0 = max(0, int((lo - Y0) // STEP)); i1 = min(n_ - 1, int((hi - Y0) // STEP))
        for i in range(i0, i1 + 1):
            b0, b1 = Y0 + i * STEP, Y0 + (i + 1) * STEP
            if y1 == y0:
                xs = (x0, x1)
            else:
                ya, yb = max(lo, b0), min(hi, b1)
                xa = x0 + (x1 - x0) * (ya - y0) / (y1 - y0)
                xb = x0 + (x1 - x0) * (yb - y0) / (y1 - y0)
                xs = (xa, xb)
            mn, mx = min(xs), max(xs)
            L[i] = mn if L[i] is None else min(L[i], mn)
            R[i] = mx if R[i] is None else max(R[i], mx)
    return L, R


def dilate(P, r, f):
    out = []
    for i in range(len(P)):
        vals = [P[j] for j in range(max(0, i - r), min(len(P), i + r + 1)) if P[j] is not None]
        out.append(f(vals) if vals else None)
    return out


def compute_kerning():
    """Pair kerning from the Regular outlines of every glyph (accents included):
    how much more open a pair is than the reference straight pair of its case,
    closed by 45 percent, and never closer than a minimum gap anywhere."""
    # proportional figures are kerned; tabular figures (the default) never, so they keep their width
    names = (list(KERN_BASES) + [n_ for n_, b_ in BASE_OF.items() if b_ in KERN_BASES] + ["i", "j"]
             + PFIGS + ["colon.tc"])
    names = list(dict.fromkeys(names))
    info = {}
    for nm in names:
        g, adv = make(nm, REF_SW)
        L, R = profile(M.outline(g))
        ys = [i for i in range(len(L)) if L[i] is not None]
        info[nm] = dict(adv=adv, L=dilate(L, 6, min), R=dilate(R, 6, max), Lr=L, Rr=R,
                        Lc=dilate(L, 4, min), Rc=dilate(R, 4, max),
                        zone=(min(ys), max(ys)) if ys else None)

    def metric(a, b):
        A, B_ = info[a], info[b]
        if not A["zone"] or not B_["zone"]:
            return None
        # closest approach: of the shapes themselves, and of the shapes grown 40 units
        # up and down, so an accent above or below a neighbour's stroke counts too
        def closest(Rk, Lk):
            v = [(A["adv"] - A[Rk][i]) + B_[Lk][i] for i in range(len(A[Rk]))
                 if A[Rk][i] is not None and B_[Lk][i] is not None]
            return min(v) if v else 10 ** 6
        raw = (closest("Rr", "Lr"), closest("Rc", "Lc"))
        z0, z1 = max(A["zone"][0], B_["zone"][0]), min(A["zone"][1], B_["zone"][1])
        if z1 - z0 < 3:
            return None
        gaps = []
        for i in range(z0, z1 + 1):
            r_, l_ = A["R"][i], B_["L"][i]
            gaps.append(None if r_ is None or l_ is None else (A["adv"] - r_) + l_)
        real = [x_ for x_ in gaps if x_ is not None]
        if not real:
            return None
        mn = min(real)
        capd = [min(x_, mn + 140) if x_ is not None else mn + 140 for x_ in gaps]
        return sum(capd) / len(capd), raw

    ref = {"upper": metric("H", "H")[0], "lower": metric("n", "n")[0], "mixed": metric("H", "n")[0]}
    kern = {}
    for a in names:
        for b in names:
            if SPACE[a][1] not in OPEN and SPACE[b][0] not in OPEN:
                continue
            m_ = metric(a, b)
            if m_ is None:
                continue
            avg, (gap_real, gap_near) = m_
            ca, cb = case_of(a), case_of(b)
            r_ = ref["upper"] if ca == cb == "upper" else ref["lower"] if ca == cb == "lower" else ref["mixed"]
            if a in PFIGSET and b in PFIGSET:
                # figure next to figure: gentler, and more white kept, so
                # numbers stay even and the 1 never crowds its neighbour
                k_ = 0.30 * (r_ - avg)
                k_ = max(k_, 64 - gap_real, 40 - gap_near, -120)
            else:
                k_ = 0.45 * (r_ - avg)
                k_ = max(k_, 40 - gap_real, 24 - gap_near, -120)
            if k_ > 0:      # open up only where the shapes themselves would clash
                k_ = max(0, 24 - gap_real)
            k_ = int(round(k_ / 10.0)) * 10
            # tighten open pairs; open up (only) pairs whose shapes would clash,
            # such as the italic f's hook over an accented i
            if k_ <= -20 or k_ >= 10:
                kern[(a, b)] = k_
    return kern


def kern_fea():
    """Class kerning by base letter (each base with its accented forms), plus
    glyph-pair exceptions where an accent changes the result."""
    global _KERN
    if _KERN is None:
        _KERN = compute_kerning()
    base = {n_: BASE_OF.get(n_, n_) for pair in _KERN for n_ in pair}
    base.update({"i": "dotlessi", "j": "j"})
    members = {}
    for n_ in list(KERN_BASES) + list(BASE_OF) + ["i"]:
        b_ = {"i": "dotlessi"}.get(n_, BASE_OF.get(n_, n_))
        if b_ in KERN_BASES:
            members.setdefault(b_, []).append(n_)
    members = {k_: sorted(set(v)) for k_, v in members.items()}
    # i kerns with the ı class (its accented forms are built on ı), so its own pairs are exceptions
    cls = {(a_, b_): v for (a_, b_), v in _KERN.items()
           if a_ in KERN_BASES and b_ in KERN_BASES and "i" not in (a_, b_)}
    exc = {}
    for (a_, b_), v in _KERN.items():
        ba, bb = base.get(a_, a_), base.get(b_, b_)
        if (a_, b_) in cls:
            continue
        cv = cls.get((ba, bb), 0)
        if abs(v - cv) >= 20:
            exc[(a_, b_)] = v
    # pairs whose class value would apply to a composite but the composite has none
    for (ba, bb), cv in cls.items():
        for a_ in members.get(ba, [ba]):
            for b_ in members.get(bb, [bb]):
                if (a_, b_) not in _KERN and (a_, b_) not in cls and abs(cv) >= 20:
                    exc[(a_, b_)] = 0
    used_l = sorted({a_ for a_, _ in cls}); used_r = sorted({b_ for _, b_ in cls})
    lines = []
    for b_ in used_l:
        lines.append(f"@kL_{b_} = [{' '.join(members[b_])}];")
    for b_ in used_r:
        lines.append(f"@kR_{b_} = [{' '.join(members[b_])}];")
    lines.append("feature kern {")
    for (a_, b_), v in sorted(exc.items()):
        lines.append(f"    enum pos {a_} {b_} {v};" if False else f"    pos {a_} {b_} {v};")
    for (a_, b_), v in sorted(cls.items()):
        lines.append(f"    pos @kL_{a_} @kR_{b_} {v};")
    lines.append("} kern;")
    return "\n".join(lines)


def ink_y(items):
    ys = []
    for it in items:
        if it[0] == "X":
            continue
        hw = it[2] / 2 if it[0] == "S" else 0
        for c in it[1].cmds:
            for p_ in c[1:]:
                ys += [p_[1] - hw, p_[1] + hw]
    return (min(ys), max(ys)) if ys else (0, 0)


def mark_fea():
    """mark (accents on every base letter, placed as in the precomposed letters)
    and ccmp (capital accent forms; dotless i and j under a top accent)."""
    T = math.tan(math.radians(SLANT)) if ITALIC else 0.0
    A = lambda x_, y_: f"<anchor {round(x_ + (y_ - XH / 2) * T)} {round(y_)}>"
    d = D(REF_SW)
    unis = dict(ORDER)
    lines = []
    for nm, (cls, case) in MARKS.items():
        y_ = (CAP if case == "upper" else XH) if cls == "top" else 0
        lines.append(f"markClass {nm} {A(0, y_)} @M_{cls};")
    bases, upper = [], []
    for nm, us in ORDER:
        if nm in BASE_OF or nm in MARKS or not any(chr(u_).isalpha() for u_ in us):
            continue
        g0 = M.G(d)
        REG[nm](g0, d)
        n0 = getattr(g0, "nsp", len(g0.items))
        bx, (_, ytop) = ink(g0.items[:n0]), ink_y(g0.items[:n0])
        sh = make(nm, REF_SW)[0].shift
        cx = acc_x(g0, d, nm, "top", bx) + sh
        ox = acc_x(g0, d, nm, "ogonek", bx) + sh
        if any(chr(u_).isupper() for u_ in us):
            yt = CAP
            upper.append(nm)
        else:
            yt = XH if ytop < XH + 100 else ytop - 36
        hx, hy = bx[1] + sh - d.so * 0.6, (CAP if yt == CAP else XH) * 0.80
        bases.append(f"    pos base {nm} {A(cx, yt)} mark @M_top {A(cx, 0)} mark @M_bottom "
                     f"{A(ox, 0)} mark @M_ogonek {A(hx, hy)} mark @M_horn;")
    top = [n_ for n_, (c_, k_) in MARKS.items() if c_ == "top" and k_ == "lower"]
    lines.append(f"@MTOP = [{' '.join(top)}];")
    lines.append(f"@MTOP_CASE = [{' '.join(n_ + '.case' for n_ in top)}];")
    lines.append(f"@UC_BASE = [{' '.join(upper)}];")
    lines.append("feature ccmp {")
    lines.append("    sub [i j]' @MTOP by [dotlessi uni0237];")
    lines.append("    sub @UC_BASE @MTOP' by @MTOP_CASE;")
    lines.append("} ccmp;")
    lines.append("feature mark {")
    lines += bases
    lines.append("} mark;")
    return "\n".join(lines)


def fea():
    return FEA_BASE + "\n" + mark_fea() + "\n" + kern_fea()


# ---------------------------------------------------------------- italic --
def a_italic(g, d):
    """Single-storey italic a: a bowl and a stem, like d without its ascender."""
    W = b_shape(g, d, XH, 0)
    mirror(g)
    g.anchor = -W / 2


def f_italic(g, d):
    """Italic f: one stroke from a hook at the ascender to a tail below the
    baseline, crossed at the x-height. Spaced on its crossbar, so the hook and
    the tail reach over its neighbours."""
    s = d.s
    ox = d.gw(84, 0.9)
    rx = d.gw(128, 0.6)
    ry = d.gw(120, 0.3)
    cy = ASC + 4 - ry
    cyb = DESC - 4 + ry
    rect(g, ox, cyb, ox + s, cy)
    band(g, ox + rx, cy, rx, ry, 2, 0.58, s, d.tc, s, d.tc)
    band(g, ox + s - rx, cyb, rx, ry, 0, -1.42, s, d.tc, s, d.tc)
    xr = ox + s + d.gw(120, 0.5)
    rect(g, ox - d.gw(96, 0.4), XH - d.t, xr, XH)
    g.box = (ox - d.gw(96, 0.4), xr)
    g.anchor = ox + s / 2


def e_italic(g, d):
    """Italic e: a little narrower, with the bar rising to the right into the
    shoulder and a longer, more open tail: written rather than built."""
    W = d.gw(424, 1.1)
    rx, ry = W / 2, XH / 2 + OV
    rise = W * 0.13
    tv = d.t * math.hypot(W, rise) / W          # vertical thickness of the slanted bar
    yl, yr = XH / 2 - rise * 0.62, XH / 2 + rise * 0.38
    xl = d.so * 0.5
    ybot = lambda x_: yl + (yr - yl) * (x_ - xl) / (W - xl)
    m_, (xo, yo) = bowl_meets_bar(W / 2, XH / 2, rx, ry, d.so, d.tc, ybot)
    band(g, W / 2, XH / 2, rx, ry, m_, 3.6, d.so, d.tc)
    xm = x_at_y(W / 2, XH / 2, rx, ry, ybot(W) + tv) - d.so * 0.5   # inside the stroke
    poly(g, [(xl, yl), (xl, yl + tv), (xm, ybot(xm) + tv), (xo, yo)])
    g.anchor = W / 2


def k_italic(g, d):
    """Italic k: the arm becomes a loop off the stem, and the leg runs out of the
    loop's foot, the way the letter is written."""
    s = d.s
    W = d.gw(414, 1.2)
    rect(g, 0, 0, s, ASC)
    yb = XH * 0.30                                # outer bottom of the loop
    ryl = (XH + OV - yb) / 2
    cyl = yb + ryl
    rxl = (W - d.gw(30, 0.2) - s * 0.5) / 2
    cxl = s * 0.5 + rxl
    o_, i_ = band(g, cxl, cyl, rxl, ryl, 2, -1.45, d.so, d.tc, s, d.tc)
    p0 = (cxl - rxl * 0.18, yb + d.tc * 0.5)
    xr = W
    for _ in range(5):
        hl = hx_of(d.td, xr - p0[0], p0[1])
        xr = W - hl
    diag(g, p0, (xr, 0), d.td, HZ, HZ)
    # once the loop's foot reaches into the stem (Bold on) the corner between the stem, the
    # foot's end and the top of the leg pinched off a pinhole (Bold) or a notch: filled.
    # Lighter, where the foot stops short of the stem, the triangle is empty.
    P, Q = pt(*o_[:4], -1.45, o_[4]), pt(*i_[:4], -1.45, i_[4])
    Lc, u_ = (p0[0] - hl, p0[1]), unit((xr - p0[0], -p0[1]))     # the leg's left edge
    if P[0] < s:
        m = (Q[1] - P[1]) / (Q[0] - P[0])
        X = (s, P[1] + (s - P[0]) * m)                            # foot's end cut at the stem
        Z = (s, Lc[1] + (s - Lc[0]) * u_[1] / u_[0])              # leg's edge at the stem
        k_ = (P[1] - Lc[1] + m * (Lc[0] - P[0])) / (u_[1] - m * u_[0])
        I_ = (Lc[0] + u_[0] * k_, Lc[1] + u_[1] * k_)            # the two meet
    else:
        # a sliver hidden in the stem, same winding: a point would drop out of the VF
        X, I_, Z = (s - 3, p0[1] + 3), (s, p0[1]), (s - 3, p0[1] - 3)
    poly(g, [X, I_, Z])
    g.anchor = s / 2


def ae_italic(g, d):
    """Italic ae: the single-storey a with the e grown out of its stem."""
    W = b_shape(g, d, XH, 0)
    mirror(g)
    st = len(g.items)
    REG["e"](g, d)
    xform(g, lambda x_, y_: (x_ - d.s, y_), st)
    g.anchor = (-W - d.s + d.gw(440, 1.1)) / 2


# Cyrillic italic: the written forms, as in Russian and Ukrainian italics, where
# и п т д ц ш щ look like u n m ∂ and turned m rather than slanted small capitals
def cyr_i_italic(g, d):
    u(g, d)


def cyr_pe_italic(g, d):
    n(g, d)


def cyr_te_italic(g, d):
    m(g, d)


def cyr_tse_italic(g, d):
    u(g, d)
    tail(g, d, d.gw(404))


def cyr_sha_italic(g, d):
    m(g, d)
    W = d.gw(648, 2.2)
    rot180(g, W / 2, XH / 2)
    g.anchor = W / 2


def cyr_shcha_italic(g, d):
    cyr_sha_italic(g, d)
    tail(g, d, d.gw(648, 2.2))


def cyr_de_italic(g, d):
    """Italic д: the б turned round, a bowl whose right side rises and hooks back (∂)."""
    W = d.gw(470, 1.2)
    be(g, d)
    mirror(g)
    g.anchor = -W / 2


CYR_ITALIC = {0x438: (cyr_i_italic, "HH"), 0x43F: (cyr_pe_italic, "HH"), 0x442: (cyr_te_italic, "HH"),
              0x446: (cyr_tse_italic, "HH"), 0x448: (cyr_sha_italic, "HH"), 0x449: (cyr_shcha_italic, "HH"),
              0x434: (cyr_de_italic, "OO")}


def set_italic():
    """Turn this copy of the module into FFWD Sans Italic."""
    global ITALIC, VF_FILE, VF_PSPREFIX, DESCRIPTION, _KERN
    ITALIC = True
    VF_FILE, VF_PSPREFIX = "FFWDSans-Italic", "FFWDSansItalic"
    DESCRIPTION = "FFWD Sans Italic: the italic of FFWD Sans, a calm, open sans for streaming interfaces."
    REG["a"], REG["ae"] = a_italic, ae_italic
    REG["f"], REG["e"], REG["k"] = f_italic, e_italic, k_italic
    SPACE["a"], SPACE["ae"] = "OH", "OC"
    SPACE["f"] = "TT"
    for nm, base in BASE_OF.items():
        if base == "a":
            SPACE[nm] = "OH"
    for cp, (fn, sp) in CYR_ITALIC.items():
        REG[U_(cp)], SPACE[U_(cp)] = fn, sp
    _KERN = None


def style_name(style):
    """Upright 'Light' -> 'Light'; italic 'Light' -> 'Light Italic', 'Regular' -> 'Italic'."""
    if not ITALIC:
        return style
    return "Italic" if style == "Regular" else f"{style} Italic"


def ps_style(style):
    return style_name(style).replace(" ", "")


def build(style, weight, sw, pan_w):
    from fontTools.ttLib import TTFont
    order = [n_ for n_, _ in ORDER]
    assert order[0] == ".notdef" and len(set(order)) == len(order), "duplicate glyph names"
    glyphs, metrics, cmap = {}, {}, {}
    ymin = ymax = 0
    advs = []
    for name, unis in ORDER:
        g, adv = make(name, sw)
        tg = M.tt_glyph(M.outline(g))
        tg.recalcBounds(None)
        glyphs[name] = tg
        metrics[name] = (adv, tg.xMin if tg.numberOfContours else 0)
        if tg.numberOfContours:
            ymin, ymax = min(ymin, tg.yMin), max(ymax, tg.yMax)
        if unis and adv:
            advs.append(adv)
        for u_ in unis:
            assert u_ not in cmap, hex(u_)
            cmap[u_] = name

    fb = FontBuilder(UPM, isTTF=True)
    fb.setupGlyphOrder(order)
    fb.setupCharacterMap(cmap)
    fb.setupGlyf(glyphs)
    fb.setupHorizontalMetrics(metrics)
    fb.setupHorizontalHeader(ascent=LINE_ASC, descent=LINE_DESC, lineGap=0, **caret())
    ribbi = style in ("Regular", "Bold")
    ps = f"{PSNAME}-{ps_style(style)}"
    fb.setupNameTable({
        "familyName": FAMILY if ribbi else f"{FAMILY} {style}",
        "styleName": style_name(style if ribbi else "Regular"),
        "uniqueFontIdentifier": f"{VERSION};OKNC;{ps}",
        "fullName": f"{FAMILY} {style_name(style)}",
        "version": f"Version {VERSION}",
        "psName": ps,
        "manufacturer": "oknice.dev",
        "description": DESCRIPTION,
        "typographicFamily": FAMILY,
        "typographicSubfamily": style_name(style),
        **M.LEGAL,
    })
    pan = Panose()
    pan.bFamilyType, pan.bSerifStyle, pan.bWeight, pan.bProportion = 2, 11, pan_w, 3
    fb.setupOS2(
        version=4, xAvgCharWidth=round(sum(advs) / len(advs)), usWeightClass=weight, fsType=0,
        sTypoAscender=LINE_ASC, sTypoDescender=LINE_DESC, sTypoLineGap=0,
        usWinAscent=max(LINE_ASC, ymax), usWinDescent=max(-LINE_DESC, -ymin),
        sxHeight=XH, sCapHeight=CAP, achVendID="OKNC",
        fsSelection=fs_selection(style),
        panose=pan, ulCodePageRange1=1 | 2 | 0x80, ulCodePageRange2=0,
        yStrikeoutPosition=round(XH * 0.55), yStrikeoutSize=round(d_t(sw)),
        ySubscriptXSize=650, ySubscriptYSize=600, ySubscriptYOffset=75,
        ySuperscriptXSize=650, ySuperscriptYSize=600, ySuperscriptYOffset=350,
    )
    fb.setupPost(isFixedPitch=0, underlinePosition=-120, underlineThickness=round(d_t(sw)),
                 italicAngle=-SLANT if ITALIC else 0)
    fb.font["head"].macStyle = mac_style(style)
    fb.font["head"].fontRevision = float(VERSION)
    gasp = newTable("gasp")
    gasp.gaspRange = {0xFFFF: 0x000A}
    fb.font["gasp"] = gasp
    addOpenTypeFeaturesFromString(fb.font, fea())
    fb.font["OS/2"].recalcUnicodeRanges(fb.font)

    os.makedirs(os.path.join(OUTDIR, "fonts/ttf"), exist_ok=True)
    os.makedirs(os.path.join(OUTDIR, "fonts/woff2"), exist_ok=True)
    ttf = os.path.join(OUTDIR, f"fonts/ttf/{ps}.ttf")
    fb.save(ttf)
    try:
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
    ft = TTFont(ttf)
    ft.flavor = "woff2"
    ft.save(os.path.join(OUTDIR, f"fonts/woff2/{ps}.woff2"))
    print(f"{ps}: {len(order)} glyphs, {len(cmap)} code points, y {ymin}..{ymax}")


def d_t(sw):
    return sw * 0.86


def fs_selection(style):
    """OS/2 style bits: italic 0x01, bold 0x20, regular 0x40, plus USE_TYPO_METRICS."""
    bits = 0x80
    if ITALIC:
        bits |= 0x01
    if style == "Bold":
        bits |= 0x20
    elif not ITALIC and style == "Regular":
        bits |= 0x40
    return bits


def mac_style(style):
    return (1 if style == "Bold" else 0) | (2 if ITALIC else 0)


def caret():
    """hhea caret slope: upright, or along the italic angle."""
    if not ITALIC:
        return {}
    return {"caretSlopeRise": UPM, "caretSlopeRun": round(UPM * math.tan(math.radians(SLANT)))}


def main(only=()):
    for wt in WEIGHTS:
        if not only or wt[0] in only:
            build(*wt)


if __name__ == "__main__":
    import sys
    main(sys.argv[1:])
