#!/usr/bin/env python3
"""Cover art for the KI-News feed: one picture per day, one per story.

Hand-built SVG, Python standard library only, deterministic (the seed is the
date, so the same day file always gives byte-identical files).

    render_day(day, date, out_dir) -> {"hero": "DATE.svg", "items": ["DATE-1.svg", ...]}
    infer_mood(day) -> str          one of MOODS
    infer_category(item) -> str     one of CATEGORIES
    mascot_svg(expr) -> str         standalone square mascot (assets/mascot/*.svg)

CLI:
    python scripts/cover_art.py --date 2026-12-13      one day  -> covers/
    python scripts/cover_art.py --all                  every day file -> covers/
    python scripts/cover_art.py --all --out DIR        previews somewhere else
    python scripts/cover_art.py --stats                variety and XML self-check, writes nothing (exit 1 on a problem)
    python scripts/cover_art.py --mascots              rewrite assets/mascot/*.svg
    python scripts/cover_art.py --sheet DIR            all pictures + index.html contact sheet in DIR
    (--days DIR reads the day files from another folder)

A day cover: the scene follows the lead story's category, the ball's face the day's mood,
and sky, ground, side, props and the weekday motif follow the date. See plan().

The pictures carry no text and no fonts (they are shown through <img>).
Colours: brand blues and white only; the ball mascot is the one glossy object.
The ball reproduces library/mascot-ball (mascot.css .m-disc, mascot.js face).
"""
from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import math
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DAYS_DIR = ROOT / "data" / "api" / "days"
COVERS_DIR = ROOT / "covers"
MASCOT_DIR = ROOT / "assets" / "mascot"

MOODS = ("happy", "curious", "amazed", "skeptical", "alert", "calm")
CATEGORIES = ("tools", "rules", "study", "models", "security", "practice")
EXPRESSIONS = ("neutral", "happy", "curious", "amazed", "skeptical", "alert", "calm", "wink")

# brand palette
PRIMARY, DARK, INK = "#3369F2", "#254EBF", "#0E1A33"
B1, B2, B3, PALE, SURFACE = "#6F9BFF", "#8FB0FF", "#A9C4FF", "#E4ECFF", "#F4F7FF"
BORDER, WHITE = "#D9E1F2", "#FFFFFF"


# ---------------------------------------------------------------- helpers

def n(x: float) -> str:
    """Short, stable number formatting (one decimal)."""
    s = "%.1f" % x
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


class Rng:
    """Tiny deterministic generator (sha256 counter); no dependence on `random`."""

    def __init__(self, seed: str):
        self.seed, self.i = seed, 0

    def f(self) -> float:
        h = hashlib.sha256(("%s/%d" % (self.seed, self.i)).encode("utf-8")).digest()
        self.i += 1
        return int.from_bytes(h[:7], "big") / float(1 << 56)

    def r(self, a: float, b: float) -> float:
        return a + (b - a) * self.f()

    def i_(self, a: int, b: int) -> int:
        return a + int(self.f() * (b - a + 1))

    def pick(self, seq):
        return seq[int(self.f() * len(seq))]

    def chance(self, p: float) -> bool:
        return self.f() < p

    def shuffled(self, seq):
        out = list(seq)
        for k in range(len(out) - 1, 0, -1):
            j = int(self.f() * (k + 1))
            out[k], out[j] = out[j], out[k]
        return out

    def sub(self, name: str) -> "Rng":
        return Rng(self.seed + "|" + name)


def hval(*parts) -> int:
    return int.from_bytes(hashlib.sha256("|".join(str(p) for p in parts).encode("utf-8")).digest()[:6], "big")


def at(svg: str, x: float, y: float, s: float = 1.0, rot: float = 0.0, flip: bool = False) -> str:
    """Place a prop drawn around its own origin."""
    t = "translate(%s %s)" % (n(x), n(y))
    if rot:
        t += " rotate(%s)" % n(rot)
    if flip:
        t += " scale(%s %s)" % (n2(-s), n2(s))
    elif s != 1.0:
        t += " scale(%s)" % n2(s)
    return '<g transform="%s">%s</g>' % (t, svg)


def rect(x, y, w, h, r=0, fill=WHITE, extra=""):
    return '<rect x="%s" y="%s" width="%s" height="%s"%s fill="%s"%s/>' % (
        n(x), n(y), n(w), n(h), (' rx="%s"' % n(r)) if r else "", fill, (" " + extra) if extra else "")


def circ(x, y, r, fill, extra=""):
    return '<circle cx="%s" cy="%s" r="%s" fill="%s"%s/>' % (n(x), n(y), n(r), fill, (" " + extra) if extra else "")


def ell(x, y, rx, ry, fill, extra=""):
    return '<ellipse cx="%s" cy="%s" rx="%s" ry="%s" fill="%s"%s/>' % (
        n(x), n(y), n(rx), n(ry), fill, (" " + extra) if extra else "")


def path(d, fill="none", extra=""):
    return '<path d="%s" fill="%s"%s/>' % (d, fill, (" " + extra) if extra else "")


def stroke(color, w, extra=""):
    return 'stroke="%s" stroke-width="%s" stroke-linecap="round" stroke-linejoin="round"%s' % (
        color, n(w), (" " + extra) if extra else "")


def line(x1, y1, x2, y2, color, w, extra=""):
    return '<path d="M%s %sL%s %s" fill="none" %s/>' % (n(x1), n(y1), n(x2), n(y2), stroke(color, w, extra))


def pts(seq) -> str:
    return " ".join("%s,%s" % (n(x), n(y)) for x, y in seq)


def poly(seq, fill, extra=""):
    return '<polygon points="%s" fill="%s"%s/>' % (pts(seq), fill, (" " + extra) if extra else "")


def star_pts(cx, cy, ro, ri, k=5, rot=-90.0):
    out = []
    for i in range(k * 2):
        a = math.radians(rot + i * 180.0 / k)
        rr = ro if i % 2 == 0 else ri
        out.append((cx + rr * math.cos(a), cy + rr * math.sin(a)))
    return out


def sparkle(cx, cy, r, fill, extra=""):
    """Four-point soft sparkle."""
    k = r * 0.22
    d = "M%s %sQ%s %s %s %sQ%s %s %s %sQ%s %s %s %sQ%s %s %s %sZ" % (
        n(cx), n(cy - r), n(cx + k), n(cy - k), n(cx + r), n(cy), n(cx + k), n(cy + k), n(cx), n(cy + r),
        n(cx - k), n(cy + k), n(cx - r), n(cy), n(cx - k), n(cy - k), n(cx), n(cy - r))
    return path(d, fill, extra)


# ---------------------------------------------------------------- mascot
# Ball units: radius 50, centre 0,0 (the face box of mascot.js is 100 x 100 on the ball).
# In the rendered look (slides/assets/mascot-*.png) the face sits at 0.6 scale, 2 units low.

FACE_SCALE, FACE_DY = 0.6, 2.0
MOUTH = {  # mascot.js MOUTH
    "smile": "M -8.5 11 Q 0 16 8.5 11 Q 0 19.5 -8.5 11 Z",
    "grin": "M -12 10 Q 0 14.5 12 10 Q 0 23 -12 10 Z",
    "big": "M -14.5 8.5 Q 0 11.5 14.5 8.5 Q 0 33 -14.5 8.5 Z",
    "o": "M -5 12.5 Q 0 6 5 12.5 Q 0 21 -5 12.5 Z",
    # addition for the news moods (same ink, same stroke); "oh" and "tiny" are drawn as ellipses
    "soft": "M -7 11.5 Q 0 15 7 11.5 Q 0 17.5 -7 11.5 Z",
}
# eye: (kind, scaleX, scaleY); kinds: open, arc (closed, happy), rest (closed, calm), half (lidded)
EXPR = {
    "neutral": dict(l=("open", 1, 1), r=("open", 1, 1), mouth="smile", ck=(1, 0, 1), lean=0),
    "happy": dict(l=("open", 1.02, 1), r=("open", 1.02, 1), mouth="big", tongue=1, ck=(1, -0.5, 1.12), lean=0),
    "joy": dict(l=("arc", 1, 1), r=("arc", 1, 1), mouth="big", tongue=1, ck=(1, -2, 1.28), lean=0),
    "curious": dict(l=("open", 1.12, 1.14), r=("open", 1.12, 1.14), mouth="o", ck=(0.5, 0, 0.9), lean=9),
    "wink": dict(l=("open", 1.04, 1.04), r=("arc", 1, 1), mouth="grin", ck=(1, -0.5, 1.1), lean=0),
    "amazed": dict(l=("open", 1.2, 1.24), r=("open", 1.2, 1.24), mouth="oh", ck=(0.9, 1, 1.1), lean=0,
                   brows=["M -22 -21.5 Q -15.5 -28 -9 -22.5", "M 9 -22.5 Q 15.5 -28 22 -21.5"]),
    "skeptical": dict(l=("open", 1.02, 1.04), r=("half", 1, 1), mouth="line", ck=(0.55, 0, 0.9), lean=-6,
                      brows=["M -22 -20 Q -15.5 -27 -9 -21.5", "M 8 -14.5 Q 15 -17 22 -17.5"]),
    "alert": dict(l=("open", 1.06, 1.16), r=("open", 1.06, 1.16), mouth="tiny", ck=(0.45, 0, 0.9), lean=0,
                  brows=["M -21.5 -22 Q -15 -25 -9 -22.5", "M 9 -22.5 Q 15 -25 21.5 -22"]),
    "calm": dict(l=("rest", 1, 1), r=("rest", 1, 1), mouth="soft", ck=(1, 0, 1.15), lean=0),
}
MOOD_EXPR = {m: m for m in MOODS}

MASCOT_DEFS = (
    # .m-disc: radial-gradient(circle at 35% 29%, ...), farthest-corner radius = 0.9626 d
    '<radialGradient id="kfm-disc" gradientUnits="userSpaceOnUse" cx="-15" cy="-21" r="96.26">'
    '<stop offset="0" stop-color="#e4ecff"/><stop offset=".08" stop-color="#a9c4ff"/>'
    '<stop offset=".23" stop-color="#6f9bff"/><stop offset=".42" stop-color="#4479f5"/>'
    '<stop offset=".58" stop-color="#3369f2"/><stop offset=".77" stop-color="#2a58d6"/>'
    '<stop offset="1" stop-color="#1d3f9e"/></radialGradient>'
    # inset -0.07d -0.1d 0.16d rgba(8,20,58,.5): dark body shade from bottom right
    '<radialGradient id="kfm-shade" gradientUnits="userSpaceOnUse" cx="-7" cy="-10" r="66">'
    '<stop offset=".5" stop-color="#08143a" stop-opacity="0"/><stop offset=".64" stop-color="#08143a" stop-opacity=".07"/>'
    '<stop offset=".76" stop-color="#08143a" stop-opacity=".25"/><stop offset=".88" stop-color="#08143a" stop-opacity=".43"/>'
    '<stop offset="1" stop-color="#08143a" stop-opacity=".5"/></radialGradient>'
    # inset -0.025d -0.035d 0.04d rgba(165,198,255,.45): rim light
    '<radialGradient id="kfm-rim" gradientUnits="userSpaceOnUse" cx="-2.5" cy="-3.5" r="54">'
    '<stop offset=".85" stop-color="#a5c6ff" stop-opacity="0"/><stop offset=".93" stop-color="#a5c6ff" stop-opacity=".22"/>'
    '<stop offset="1" stop-color="#a5c6ff" stop-opacity=".45"/></radialGradient>'
    # .m-disc::before soft specular (CSS farthest-corner: 45% and 72% land at 0.636 and 1.018 of the ellipse)
    '<radialGradient id="kfm-spec"><stop offset="0" stop-color="#fff" stop-opacity=".9"/>'
    '<stop offset=".636" stop-color="#fff" stop-opacity=".35"/>'
    '<stop offset="1" stop-color="#fff" stop-opacity=".02"/></radialGradient>'
    # outer glow: 0 0 0.36d 0.05d rgba(51,105,242,.55)
    '<radialGradient id="kfm-glow"><stop offset=".5" stop-color="#3369f2" stop-opacity=".3"/>'
    '<stop offset=".6" stop-color="#3369f2" stop-opacity=".19"/><stop offset=".72" stop-color="#3369f2" stop-opacity=".1"/>'
    '<stop offset=".86" stop-color="#3369f2" stop-opacity=".035"/><stop offset="1" stop-color="#3369f2" stop-opacity="0"/></radialGradient>'
    # cheeks (mascot.js)
    '<radialGradient id="kfm-ck"><stop offset="0" stop-color="#ffb6d3" stop-opacity=".85"/>'
    '<stop offset=".6" stop-color="#ff9fc6" stop-opacity=".35"/><stop offset="1" stop-color="#ff9fc6" stop-opacity="0"/></radialGradient>'
)
_INK = "#0e1a33"


def _eye(kind, x, sx, sy, look):
    dx, dy = look
    cx, cy = x + dx, -5 + dy
    if kind == "arc":
        return ('<path d="M %s -2.5 Q %s -13 %s -2.5" fill="none" stroke="%s" stroke-width="4.2" stroke-linecap="round"/>'
                % (n(x - 7), n(x), n(x + 7), _INK))
    if kind == "rest":
        return ('<path d="M %s -6 Q %s 2.5 %s -6" fill="none" stroke="%s" stroke-width="4.2" stroke-linecap="round"/>'
                % (n(x - 7), n(x), n(x + 7), _INK))
    if kind == "half":  # lower part of the eye under a flat lid
        rx, ry, top = 6.9, 9.3, cy - 3.4
        hx = rx * math.sqrt(1 - ((top - cy) / ry) ** 2)
        return (path("M%s %sA%s %s 0 1 0 %s %sZ" % (n(cx - hx), n(top), n(rx), n(ry), n(cx + hx), n(top)), _INK)
                + circ(cx + 2.2, cy + 0.2, 2.2, "#fff") + line(cx - 8.2, top + 0.4, cx + 8.2, top - 0.8, _INK, 3.6))
    out = ell(cx, cy, 6.7 * sx, 9.3 * sy, _INK)
    g = min(sx, sy)
    out += circ(cx + 2.4 * sx, cy - 3.8 * sy, 2.9 * g, "#fff")
    out += circ(cx - 2.3 * sx, cy + 4.2 * sy, 1.35 * g, "#fff", 'opacity=".75"')
    return out


def mascot(expr: str = "neutral", cx: float = 0, cy: float = 0, r: float = 50, squash: float = 1.0,
           look=(0.0, 0.0), turn=(0.0, 0.0), glow: float = 0.0, tilt: float | None = None) -> str:
    """The ball as an SVG group. Needs MASCOT_DEFS in the document's <defs>.

    expr    one of EXPRESSIONS (plus "joy": closed laughing eyes)
    cx, cy  centre; r radius in px
    squash  1 = round; below 1 squashes it onto its base, above 1 stretches it
    look    eye direction in face units (about -6..6 each)
    turn    shifts the whole face on the ball, ball units (about -14..14), as if it turned its head
    glow    0..1 strength of the blue outer glow
    tilt    face lean in degrees (None = the expression's own lean)
    """
    e = EXPR.get(expr) or EXPR["neutral"]
    s = r / 50.0
    sy = squash
    sx = 1 + (1 - squash) * 0.55
    tf = "translate(%s %s)" % (n(cx), n(cy))
    if abs(sy - 1) > 0.004:
        tf += " translate(0 %s) scale(%s %s) translate(0 %s)" % (n(r), n(sx), n(sy), n(-r))
    tf += " scale(%s)" % ("%.3f" % s).rstrip("0").rstrip(".")
    o = ['<g transform="%s">' % tf]
    if glow > 0:
        o.append(circ(0, 0, 91, "url(#kfm-glow)", 'opacity="%s"' % n(min(1.0, glow))) if glow < 1 else circ(0, 0, 91, "url(#kfm-glow)"))
    o.append(circ(0, 0, 50, "url(#kfm-disc)"))
    o.append(circ(0, 0, 50, "url(#kfm-shade)"))
    o.append(circ(0, 0, 50, "url(#kfm-rim)"))
    o.append('<ellipse cx="-14" cy="-28" rx="19" ry="12" fill="url(#kfm-spec)" transform="rotate(-32 -14 -28)"/>')
    o.append(ell(-18.5, -29.5, 4.5, 3.5, "#fff", 'opacity=".95"'))
    lean = e.get("lean", 0) if tilt is None else tilt
    ft = ""
    if lean:
        ft = "rotate(%s) " % n(lean)
    ft += "translate(%s %s) scale(%s)" % (n(turn[0]), n(FACE_DY + turn[1]), n(FACE_SCALE))
    o.append('<g transform="%s">' % ft)
    op, ckdy, cks = e["ck"]
    for sgn in (-1, 1):
        o.append(ell(sgn * 25, 8.5 + ckdy, 8.5 * cks, 5.5 * cks, "url(#kfm-ck)", 'opacity="%s"' % n2(op) if op < 1 else ""))
    o.append(_eye(e["l"][0], -15, e["l"][1], e["l"][2], look))
    o.append(_eye(e["r"][0], 15, e["r"][1], e["r"][2], look))
    if e.get("brows"):
        o.append('<g transform="translate(%s %s)" fill="none" stroke="%s" stroke-width="3.4" stroke-linecap="round">%s</g>' % (
            n(look[0] * 0.5), n(look[1] * 0.5), _INK, "".join('<path d="%s"/>' % d for d in e["brows"])))
    m = e["mouth"]
    if m in ("oh", "tiny"):  # round mouths
        o.append(ell(0, 15.5 if m == "oh" else 14.5, 6.2 if m == "oh" else 4.6, 7.6 if m == "oh" else 3.6, _INK))
    elif m == "line":
        o.append('<path d="M -8.5 15 Q -3 12 2 14 Q 6 15.6 9.5 12.4" fill="none" stroke="%s" stroke-width="3.8" stroke-linecap="round"/>' % _INK)
    else:
        o.append('<path d="%s" fill="%s" stroke="%s" stroke-width="3.2" stroke-linejoin="round"/>' % (MOUTH[m], _INK, _INK))
    if e.get("tongue"):
        o.append(ell(0, 16.6 if m == "big" else 18, 5.6, 2.7, "#ff8fb5"))
    o.append("</g></g>")
    return "".join(o)


def n2(x: float) -> str:
    s = "%.2f" % x
    return s.rstrip("0").rstrip(".") if "." in s else s


def mascot_svg(expr: str = "neutral") -> str:
    """Standalone square mascot, transparent background, viewBox 0 0 400 400 (ball r 110, the glow ends at the edge)."""
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 400" role="img" aria-label="KIFlowstate Ball">'
            "<defs>%s</defs>%s</svg>\n" % (MASCOT_DEFS, mascot(expr, 200, 200, 110, glow=1.0)))


# ---------------------------------------------------------------- themes (sky variants)
# a, b, c: solid colours for free-standing shapes (strong, medium, soft); waves back to front.

THEMES = [
    dict(name="paper", bg=(SURFACE, WHITE), waves=(PALE, B3, PRIMARY), a=PRIMARY, b=B1, c=B3, deco=B3, dark=False, halo=0),
    dict(name="mist", bg=(PALE, SURFACE), waves=(B3, B1, DARK), a=PRIMARY, b=B1, c=B2, deco=WHITE, dark=False, halo=0),
    dict(name="sky", bg=(B3, PALE), waves=(B2, PRIMARY, DARK), a=PRIMARY, b=DARK, c=WHITE, deco=WHITE, dark=False, halo=0),
    dict(name="night", bg=(INK, DARK), bg_len=2.2, waves=(DARK, PRIMARY, B1), a=B1, b=PRIMARY, c=B3, deco=B1, dark=True, halo=0),
    dict(name="deep", bg=(PRIMARY, DARK), waves=(DARK, B1, PALE), a=WHITE, b=B3, c=B1, deco=B2, dark=True, halo=1),
    dict(name="dusk", bg=(PALE, WHITE), waves=(B1, PRIMARY, INK), a=PRIMARY, b=B1, c=B3, deco=B3, dark=False, halo=0),
]
K1, K2, K3, KD = PRIMARY, B3, PALE, DARK  # detail colours on white cards


def card(T, x, y, w, h, r=8, fill=WHITE):
    sh = rect(x, y + 6, w, h, r, INK if T["dark"] else DARK, 'opacity="%s"' % (".3" if T["dark"] else ".13"))
    return sh + rect(x, y, w, h, r, fill, 'stroke="%s" stroke-width="1.5"' % BORDER)


def gear_d(r, teeth=8, hole=0.38, cx=0.0, cy=0.0, rot=0.0):
    ro, ri = r, r * 0.76
    seq, step = [], 360.0 / teeth
    for i in range(teeth):
        a0 = rot + i * step
        for da, rr in ((-0.30, ri), (-0.17, ro), (0.17, ro), (0.30, ri)):
            a = math.radians(a0 + da * step)
            seq.append((cx + rr * math.cos(a), cy + rr * math.sin(a)))
    d = "M" + "L".join("%s %s" % (n(x), n(y)) for x, y in seq) + "Z"
    h = r * hole
    d += "M%s %sa%s %s 0 1 0 %s 0a%s %s 0 1 0 %s 0Z" % (n(cx - h), n(cy), n(h), n(h), n(2 * h), n(h), n(h), n(-2 * h))
    return d


def gear(r, fill, teeth=8, cx=0.0, cy=0.0, rot=0.0):
    return path(gear_d(r, teeth, 0.38, cx, cy, rot), fill, 'fill-rule="evenodd" stroke="%s" stroke-width="%s" stroke-linejoin="round"' % (fill, n(r * 0.12)))


# ---------------------------------------------------------------- prop library
# Every prop is drawn around 0,0 in a box of roughly 100 x 100 and takes the theme.

def p_toolbox(T, g):
    return (path("M-17 -12V-24Q-17 -33 -8 -33H8Q17 -33 17 -24V-12", "none", stroke(T["b"], 7))
            + rect(-42, -14, 84, 52, 9, T["a"]) + rect(-42, -14, 84, 17, 9, T["b"]) + rect(-42, -4, 84, 7, 0, T["b"])
            + rect(-8, -3, 16, 15, 4, WHITE if not T["halo"] else DARK))


def p_wrench(T, g):
    return at(rect(-6.5, -26, 13, 70, 6.5, T["a"]) + path("M-7 -46.6A18 18 0 1 0 7 -46.6L7 -31A7 7 0 0 1 -7 -31Z", T["a"])
              + circ(0, 34, 3.2, T["c"]), 0, 0, 1, 38)


def p_gear(T, g):
    return gear(34, T["a"], 9, 0, 0, 10) + circ(0, 0, 6, T["c"])


def p_gears(T, g):
    return gear(27, T["a"], 9, -16, 8, 0) + gear(17, T["b"], 7, 24, -22, 12)


def p_sliders(T, g):
    o = card(T, -44, -34, 88, 68, 10)
    for i, k in enumerate((0.7, 0.3, 0.55)):
        y = -17 + i * 17
        o += line(-30, y, 30, y, K3, 6) + line(-30, y, -30 + 60 * k, y, K2, 6) + circ(-30 + 60 * k, y, 7, K1)
    return o


def p_toggle(T, g):
    return (rect(-36, -30, 72, 26, 13, T["a"]) + circ(23, -17, 9, WHITE if not T["halo"] else PRIMARY)
            + rect(-36, 6, 72, 26, 13, T["c"]) + circ(-23, 19, 9, WHITE if not T["halo"] else PRIMARY))


def p_pricetag(T, g):
    return at(poly([(-38, -21), (12, -21), (38, 0), (12, 21), (-38, 21)], T["a"], stroke(T["a"], 9))
              + circ(20, 0, 5.5, T["c"] if not T["halo"] else PRIMARY) + rect(-32, -11, 30, 7, 3.5, T["c"] if not T["halo"] else B1)
              + rect(-32, 4, 18, 7, 3.5, T["c"] if not T["halo"] else B1), 0, 0, 1, -18)


def p_coins(T, g):
    o = ""
    for i in range(4):
        y = 30 - i * 11
        o += rect(-34, y - 9, 56, 9, 0, T["b"]) + ell(-6, y, 28, 8, T["b"]) + ell(-6, y - 9, 28, 8, T["a"])
    o += ell(-6, -12, 17, 4.5, T["c"], 'opacity=".55"')
    return o + circ(30, 22, 17, T["a"], 'stroke="%s" stroke-width="4"' % T["b"]) + circ(30, 22, 7, T["c"], 'opacity=".7"')


def p_window(T, g):
    return (card(T, -46, -34, 92, 68, 9) + path("M-46 -25A9 9 0 0 1 -37 -34H37A9 9 0 0 1 46 -25V-20H-46Z", K3)
            + circ(-37, -27, 2.6, K1) + circ(-29, -27, 2.6, K2) + circ(-21, -27, 2.6, K2)
            + rect(-38, -12, 24, 38, 4, K3) + rect(-8, -12, 46, 9, 4.5, K1) + rect(-8, 3, 38, 6, 3, K2) + rect(-8, 14, 28, 6, 3, K3))


def p_scroll(T, g):
    o = card(T, -30, -42, 60, 86, 5) + rect(-37, -49, 74, 13, 6.5, T["b"] if not T["halo"] else B1) + rect(-37, 38, 74, 13, 6.5, T["b"] if not T["halo"] else B1)
    for i, w in enumerate((40, 34, 40, 26, 38, 30)):
        o += rect(-20, -27 + i * 10.5, w, 5, 2.5, K1 if i == 3 else K2 if i % 2 == 0 else K3)
    return o


def p_scales(T, g, tip=-7.0):
    a = math.radians(tip)
    lx, ly, rx, ry = -34 * math.cos(a), -30 - 34 * math.sin(a), 34 * math.cos(a), -30 + 34 * math.sin(a)
    o = rect(-22, 36, 44, 9, 4.5, T["b"]) + line(0, 38, 0, -34, T["a"], 6) + line(lx, ly, rx, ry, T["a"], 6) + circ(0, -32, 6.5, T["b"])
    for x, y in ((lx, ly), (rx, ry)):
        o += line(x, y, x - 13, y + 26, T["c"], 2.2) + line(x, y, x + 13, y + 26, T["c"], 2.2)
        o += path("M%s %sH%sA16 12 0 0 1 %s %sZ" % (n(x - 16), n(y + 26), n(x + 16), n(x - 16), n(y + 26)), T["a"])
    return o


def p_gavel(T, g):
    return (at(rect(-22, -13, 44, 26, 6, T["a"]) + rect(-27, -15, 9, 30, 3, T["b"]) + rect(18, -15, 9, 30, 3, T["b"]), -6, -16, 1, -35)
            + line(6, -4, 34, 30, T["b"], 8) + rect(-40, 32, 46, 10, 5, T["a"]))


def p_stars(T, g):
    o = circ(0, 0, 50, PRIMARY if T["name"] == "night" else DARK)  # white stars on a brand-blue roundel
    for i in range(12):
        a = math.radians(i * 30 - 90)
        o += poly(star_pts(34 * math.cos(a), 34 * math.sin(a), 6.4, 2.7), WHITE)
    return o


def p_sealdoc(T, g):
    o = card(T, -32, -42, 60, 82, 7)
    for i, w in enumerate((36, 30, 36, 22)):
        o += rect(-22, -30 + i * 11, w, 5, 2.5, K2 if i else K1)
    return (o + poly([(12, 26), (8, 48), (17, 42), (22, 50), (24, 28)], KD) + poly([(24, 26), (28, 50), (33, 42), (41, 46), (34, 24)], KD)
            + circ(23, 22, 15, K1) + poly(star_pts(23, 22, 8, 3.6), WHITE))


def p_calendar(T, g):
    o = card(T, -38, -32, 76, 70, 9) + path("M-38 -23A9 9 0 0 1 -29 -32H29A9 9 0 0 1 38 -23V-14H-38Z", K1)
    o += rect(-22, -40, 7, 16, 3.5, KD) + rect(15, -40, 7, 16, 3.5, KD)
    mark = g.i_(2, 10) if g else 6
    for i in range(12):
        x, y = -25.5 + (i % 4) * 17, -1 + (i // 4) * 13
        o += circ(x, y, 6.6, K1) if i == mark else circ(x, y, 3.6, K2 if i < mark else K3)
    return o


def p_magnifier(T, g):
    return (line(14, 14, 38, 38, T["b"], 12) + circ(-8, -8, 27, WHITE, 'opacity=".4"')
            + circ(-8, -8, 27, "none", 'stroke="%s" stroke-width="9"' % T["a"]) + path("M-24 -12A17 17 0 0 1 -12 -24", "none", stroke(WHITE, 4, 'opacity=".85"')))


def p_bars(T, g):
    o = card(T, -42, -36, 84, 72, 9)
    hs = (18, 30, 24, 44) if not g else g.pick(((18, 30, 24, 44), (14, 22, 34, 46), (30, 20, 38, 46), (22, 36, 28, 42)))
    for i, h in enumerate(hs):
        o += rect(-31 + i * 16.5, 24 - h, 11, h, 3.5, K1 if i == 3 else K2)
    return o + line(-32, 26, 32, 26, K3, 3)


def p_linechart(T, g):
    seq = [(-32, 18), (-16, 6), (-2, 12), (14, -8), (32, -22)]
    o = card(T, -44, -36, 88, 72, 9) + poly(seq + [(32, 24), (-32, 24)], K3)
    o += '<polyline points="%s" fill="none" %s/>' % (pts(seq), stroke(K1, 4.5))
    return o + circ(32, -22, 6, K1) + circ(32, -22, 2.4, WHITE)


def p_donut(T, g):
    k = 0.62 if not g else g.r(0.35, 0.78)
    c0 = 2 * math.pi * 28
    return (circ(0, 0, 28, "none", 'stroke="%s" stroke-width="17"' % T["c"])
            + circ(0, 0, 28, "none", 'stroke="%s" stroke-width="17" stroke-dasharray="%s %s" transform="rotate(-90)"' % (T["a"], n(c0 * k), n(c0)))
            + circ(0, 0, 7, T["b"]))


def p_helpers(T, g):
    o = ell(0, 0, 40, 26, "none", 'stroke="%s" stroke-width="2" stroke-dasharray="1 7" stroke-linecap="round" transform="rotate(-18)"' % T["c"])
    for i, (ang, rr, col) in enumerate(((20, 8, "b"), (95, 6, "c"), (160, 9, "a"), (235, 6, "b"), (300, 7.5, "c"))):
        a = math.radians(ang)
        x, y = 40 * math.cos(a), 26 * math.sin(a)
        ca, sa = math.cos(math.radians(-18)), math.sin(math.radians(-18))
        o += circ(x * ca - y * sa, x * sa + y * ca, rr, T[col])
    return o + circ(0, 0, 15, T["a"]) + circ(-5, -5, 4, WHITE, 'opacity=".5"')


def p_layers(T, g):
    o = ""
    for i, col in enumerate((T["c"], T["b"], T["a"])):
        y = 22 - i * 19
        o += poly([(0, y - 17), (42, y), (0, y + 17), (-42, y)], col, stroke(col, 5))
    return o


def p_sparkles(T, g):
    return sparkle(-12, 4, 26, T["a"]) + sparkle(24, -24, 13, T["c"]) + sparkle(22, 26, 8, T["b"])


def p_shield(T, g):
    d = "M0 -44L34 -32V-4C34 20 16 36 0 44C-16 36 -34 20 -34 -4V-32Z"
    return (path(d, T["a"], stroke(T["a"], 6)) + path("M0 -44L34 -32V-4C34 20 16 36 0 44Z", T["b"], 'opacity=".55"')
            + path("M-14 0L-4 11L16 -12", "none", stroke(WHITE if not T["halo"] else PRIMARY, 7.5)))


def p_lock(T, g):
    hole = WHITE if not T["halo"] else PRIMARY
    return (path("M-16 -8V-22A16 16 0 0 1 16 -22V-8", "none", stroke(T["b"], 9)) + rect(-28, -8, 56, 46, 10, T["a"])
            + circ(0, 10, 6.5, hole) + rect(-2.8, 12, 5.6, 14, 2.8, hole))


def p_key(T, g):
    return at(circ(-24, 0, 15, "none", 'stroke="%s" stroke-width="9"' % T["a"]) + line(-9, 0, 38, 0, T["a"], 9)
              + line(22, 2, 22, 15, T["a"], 8) + line(36, 2, 36, 12, T["a"], 8), 0, 0, 1, -28)


def p_notice(T, g):
    mark = WHITE if not T["halo"] else PRIMARY
    return (poly([(0, -36), (38, 30), (-38, 30)], T["a"], stroke(T["a"], 12)) + rect(-4, -16, 8, 26, 4, mark) + circ(0, 21, 4.8, mark))


def p_desk(T, g):
    return (rect(-22, -40, 54, 38, 6, WHITE, 'stroke="%s" stroke-width="1.5"' % BORDER) + rect(-17, -35, 44, 28, 3, K3)
            + rect(-11, -28, 20, 5, 2.5, K1) + rect(-11, -19, 30, 5, 2.5, K2) + rect(1, -2, 8, 10, 0, T["b"]) + rect(-8, 6, 26, 5, 2.5, T["b"])
            + rect(-46, 11, 92, 9, 4.5, T["a"]) + rect(-38, 20, 7, 26, 3, T["b"]) + rect(31, 20, 7, 26, 3, T["b"])
            + rect(-40, -4, 12, 15, 3, T["c"]))


def p_clipboard(T, g):
    o = rect(-33, -38, 66, 82, 9, T["b"] if not T["halo"] else B1) + rect(-26, -30, 52, 68, 5, WHITE) + rect(-13, -45, 26, 14, 5, KD)
    for i in range(3):
        y = -14 + i * 16
        o += rect(-19, y - 5, 10, 10, 3, K1 if i < 2 else K3) + rect(-4, y - 2.5, 24 - i * 4, 5, 2.5, K2)
        if i < 2:
            o += path("M%s %sl2.5 2.5l4 -5" % (n(-17), n(y)), "none", stroke(WHITE, 2))
    return o


def p_book(T, g):
    return (path("M-44 -22Q-22 -30 0 -20Q22 -30 44 -22V28Q22 20 0 30Q-22 20 -44 28Z", T["a"], stroke(T["a"], 7))
            + path("M-39 -24Q-20 -31 0 -21V26Q-20 16 -39 23Z", WHITE) + path("M39 -24Q20 -31 0 -21V26Q20 16 39 23Z", K3)
            + line(-30, -12, -9, -8, K2, 3.5) + line(-30, -1, -9, 3, K2, 3.5) + line(-30, 10, -16, 13, K1, 3.5)
            + line(9, -8, 30, -12, K2, 3.5) + line(9, 3, 30, -1, K2, 3.5))


def p_envelope(T, g):
    return (card(T, -42, -28, 84, 58, 9) + path("M-40 -20L0 10L40 -20", "none", stroke(K1, 4.5))
            + path("M-40 26L-12 4M40 26L12 4", "none", stroke(K2, 3.5)) + circ(36, -26, 9, T["a"] if not T["halo"] else PRIMARY))


def p_grid(T, g):
    o = card(T, -44, -34, 88, 68, 8) + path("M-44 -26A8 8 0 0 1 -36 -34H36A8 8 0 0 1 44 -26V-18H-44Z", K1)
    for i in range(1, 4):
        o += line(-44 + i * 22, -18, -44 + i * 22, 34, K3, 2)
    for j in range(1, 3):
        o += line(-44, -18 + j * 17.3, 44, -18 + j * 17.3, K3, 2)
    return o + rect(-18, 2, 14, 9, 3, K2) + rect(4, -14, 14, 9, 3, K2) + rect(26, 19.5, 14, 9, 3, K1)


def p_sound(T, g):
    o = ""
    for i, h in enumerate((14, 30, 52, 76, 44, 62, 26, 12)):
        o += rect(-45 + i * 12, -h / 2.0, 7.5, h, 3.7, T["a"] if i in (2, 3, 5) else T["b"] if i in (1, 4, 6) else T["c"])
    return o


def p_frame(T, g):
    return (card(T, -44, -34, 88, 68, 8) + rect(-36, -26, 72, 52, 5, K3) + circ(18, -10, 8, WHITE)
            + path("M-36 26L-14 -2L4 16L14 6L36 26Z", K2) + path("M-36 26L-14 -2L4 16L-4 26Z", K1))


def p_video(T, g):
    return (card(T, -46, -34, 92, 68, 9) + rect(-38, -26, 76, 42, 6, K1) + poly([(-7, -15), (11, -5), (-7, 5)], WHITE, stroke(WHITE, 4))
            + line(-36, 25, 36, 25, K3, 4.5) + line(-36, 25, -4, 25, K2, 4.5) + circ(-4, 25, 5, K1))


def p_bubble(T, g):
    dot = WHITE if not T["halo"] else PRIMARY
    return (path("M-40 -34H22A10 10 0 0 1 32 -24V2A10 10 0 0 1 22 12H-12L-28 26V12H-40A10 10 0 0 1 -50 2V-24A10 10 0 0 1 -40 -34Z", T["a"])
            + circ(-24, -11, 4.5, dot) + circ(-9, -11, 4.5, dot) + circ(6, -11, 4.5, dot)
            + path("M6 20H38A8 8 0 0 1 46 28V38A8 8 0 0 1 38 46V54L28 46H6A8 8 0 0 1 -2 38V28A8 8 0 0 1 6 20Z", T["c"]))


def p_cloud(T, g):
    col = T.get("cloud") or (WHITE if T["halo"] else B3 if T["dark"] else B1)
    lite = T.get("cloud") or (PALE if T["halo"] else B1 if T["dark"] else B3)
    return (circ(6, -8, 25, lite) + circ(28, 9, 17, lite) + circ(-22, 8, 18, col) + circ(-2, -2, 22, col)
            + rect(-22, 4, 50, 22, 11, col))


def p_building(T, g):
    win = WHITE if not T["halo"] else PRIMARY
    o = rect(24, -40, 11, 30, 3, T["b"]) + poly([(-44, -6), (-44, -26), (-16, -6), (-16, -26), (12, -6), (12, -26), (40, -6), (40, 40), (-44, 40)], T["a"], stroke(T["a"], 5))
    for i in range(3):
        o += rect(-36 + i * 26, 6, 14, 12, 3, win)
    return o + rect(-8, 24, 16, 18, 3, T["b"])


def p_clock(T, g):
    o = circ(0, 4, 38, DARK if not T["dark"] else INK, 'opacity=".14"') + circ(0, 0, 38, WHITE, 'stroke="%s" stroke-width="7"' % (T["a"] if not T["halo"] else B1))
    for i in range(12):
        a = math.radians(i * 30)
        o += circ(27 * math.cos(a), 27 * math.sin(a), 2.6 if i % 3 == 0 else 1.5, K2)
    return o + line(0, 0, 0, -20, K1, 5) + line(0, 0, 14, 8, KD, 5) + circ(0, 0, 4, KD)


def p_bulb(T, g):
    o = ""
    for ang in (-150, -115, -65, -30):
        a = math.radians(ang)
        o += line(36 * math.cos(a), -8 + 36 * math.sin(a), 46 * math.cos(a), -8 + 46 * math.sin(a), T["c"], 4.5)
    return (o + path("M-13 16C-13 8 -25 3 -25 -11A25 25 0 0 1 25 -11C25 3 13 8 13 16Z", T["a"]) + rect(-12, 19, 24, 7, 3.5, T["b"])
            + rect(-9, 29, 18, 7, 3.5, T["b"]) + path("M-12 -14A13 13 0 0 1 -2 -25", "none", stroke(WHITE if not T["halo"] else B1, 4, 'opacity=".8"')))


def p_globe(T, g):
    ln = WHITE if not T["halo"] else PRIMARY
    return (circ(0, 0, 38, T["a"]) + ell(0, 0, 16, 38, "none", 'stroke="%s" stroke-width="3" opacity=".7"' % ln)
            + line(-37, 0, 37, 0, ln, 3, 'opacity=".7"') + path("M-32 -19Q0 -9 32 -19M-32 19Q0 9 32 19", "none", stroke(ln, 3, 'opacity=".7"')))


def p_folder(T, g):
    return (path("M-42 -26A6 6 0 0 1 -36 -32H-12L-4 -22H36A6 6 0 0 1 42 -16V28A6 6 0 0 1 36 34H-36A6 6 0 0 1 -42 28Z", T["b"])
            + rect(-30, -18, 60, 40, 4, WHITE) + rect(-22, -10, 30, 5, 2.5, K2)
            + path("M-42 -4A6 6 0 0 1 -36 -10H36A6 6 0 0 1 42 -4V28A6 6 0 0 1 36 34H-36A6 6 0 0 1 -42 28Z", T["a"]))


def p_database(T, g):
    o = ""
    for i in range(3):
        y = 26 - i * 22
        o += rect(-32, y - 14, 64, 14, 0, T["b"]) + ell(0, y, 32, 10, T["b"]) + ell(0, y - 14, 32, 10, T["a"])
    return o + ell(0, -32, 20, 5, T["c"], 'opacity=".5"')


def p_target(T, g):
    mid = WHITE if not T["halo"] else PRIMARY
    return (circ(0, 0, 40, T["a"]) + circ(0, 0, 28, mid) + circ(0, 0, 16, T["a"]) + circ(0, 0, 6, mid)
            + line(3, -3, 36, -36, T["b"], 5) + poly([(30, -44), (44, -44), (44, -30), (36, -36)], T["b"], stroke(T["b"], 3)))


def p_medal(T, g):
    return (poly([(-20, -46), (-4, -46), (6, -14), (-10, -10)], T["b"]) + poly([(20, -46), (4, -46), (-6, -14), (10, -10)], T["c"])
            + circ(0, 12, 28, T["a"]) + circ(0, 12, 20, "none", 'stroke="%s" stroke-width="2.5" opacity=".6"' % T["c"])
            + poly(star_pts(0, 12, 12, 5.2), WHITE if not T["halo"] else PRIMARY))


def p_phone(T, g):
    return (rect(-25, -44, 50, 90, 11, T["a"] if not T["halo"] else B1) + rect(-19, -36, 38, 72, 5, WHITE) + rect(-13, -27, 20, 11, 5.5, K3)
            + rect(-3, -11, 18, 11, 5.5, K1) + rect(-13, 5, 24, 11, 5.5, K3) + rect(-7, 39, 14, 3, 1.5, WHITE))


def p_code(T, g):
    return (card(T, -44, -32, 88, 64, 9) + path("M-16 -14L-30 0L-16 14M16 -14L30 0L16 14", "none", stroke(K1, 6))
            + line(6, -17, -6, 17, K2, 5.5))


def p_plant(T, g):
    return (path("M0 18Q-2 -6 6 -26", "none", stroke(T["a"], 5)) + path("M2 -2C-22 -4 -30 -20 -30 -30C-12 -30 0 -20 2 -2Z", T["a"])
            + path("M5 -18C10 -38 26 -44 38 -42C38 -28 26 -16 5 -18Z", T["b"]) + poly([(-22, 16), (22, 16), (16, 44), (-16, 44)], T["b"] if not T["halo"] else B1, stroke(T["b"] if not T["halo"] else B1, 5))
            + rect(-27, 11, 54, 10, 5, T["a"] if not T["halo"] else B3))


def p_network(T, g):
    nodes = ((-32, -22), (30, -30), (36, 22), (-20, 30), (2, 0))
    o = ""
    for i in (0, 1, 2, 3):
        o += line(nodes[i][0], nodes[i][1], 2, 0, T["c"], 3.5)
    o += line(-32, -22, 30, -30, T["c"], 3.5, 'opacity=".5"') + line(36, 22, -20, 30, T["c"], 3.5, 'opacity=".5"')
    for i, (x, y) in enumerate(nodes):
        o += circ(x, y, 14 if i == 4 else (9, 11, 8, 10)[i], T["a"] if i in (4, 1) else T["b"])
    return o


def p_hourglass(T, g):
    return (rect(-26, -44, 52, 9, 4.5, T["a"]) + rect(-26, 35, 52, 9, 4.5, T["a"])
            + path("M-20 -35H20C20 -14 5 -8 5 0C5 8 20 14 20 35H-20C-20 14 -5 8 -5 0C-5 -8 -20 -14 -20 -35Z", WHITE, 'stroke="%s" stroke-width="1.5"' % BORDER)
            + path("M-13 -22H13C10 -12 3 -8 0 -3C-3 -8 -10 -12 -13 -22Z", K2) + path("M-16 33C-14 22 -6 18 0 14C6 18 14 22 16 33Z", K1))


def p_cap(T, g):
    return (path("M-22 0V18Q0 32 22 18V0Z", T["b"]) + poly([(0, -28), (44, -8), (0, 12), (-44, -8)], T["a"], stroke(T["a"], 5))
            + line(34, -6, 34, 20, T["c"], 3.5) + circ(34, 24, 5, T["c"]))


def p_checkdoc(T, g):
    o = card(T, -32, -40, 64, 80, 8)
    for i, w in enumerate((34, 26, 34)):
        o += rect(-22, -28 + i * 11, w, 5, 2.5, K2 if i else K1)
    return o + circ(20, 24, 17, K1, 'stroke="#FFFFFF" stroke-width="4"') + path("M12 24l6 6l10 -12", "none", stroke(WHITE, 4.5))


def p_handover(T, g):  # two cards and an arrow: something moves from one place to another
    return (card(T, -46, -24, 34, 44, 7) + rect(-39, -14, 20, 5, 2.5, K2) + rect(-39, -4, 14, 5, 2.5, K3)
            + card(T, 12, -24, 34, 44, 7) + rect(19, -14, 20, 5, 2.5, K1) + rect(19, -4, 14, 5, 2.5, K2)
            + path("M-7 -2H5M0 -8L6 -2L0 4", "none", stroke(T["a"] if not T["halo"] else WHITE, 4.5)))


PROPS = {k[2:]: v for k, v in list(globals().items()) if k.startswith("p_")}


# ---------------------------------------------------------------- inference for old days
# Keyword tables, German and English. A keyword matches at the start of a word;
# a trailing "$" also demands the end of the word. Weights: tags 3, title 2, text 1.

def _kw_re(words):
    alts = []
    for w in words:
        end = w.endswith("$")
        w = w.rstrip("$")
        alts.append(re.escape(w) + (r"(?![a-zäöüß0-9])" if end else ""))
    return re.compile(r"(?<![a-zäöüß0-9])(?:" + "|".join(alts) + ")")


_CAT_WORDS = {
    "security": (3, ["security", "cybersecurity", "sicherheit", "angriff", "attack", "phishing", "betrug", "fraud", "deepfake",
                     "malware", "ransomware", "hack", "datenleck", "leak", "vulnerab", "schwachstelle", "exploit", "jailbreak",
                     "prompt injection", "prompt-injection", "scam", "missbrauch", "abuse", "red team", "red-team", "threat",
                     "bedrohung", "erpress", "passwort", "password", "incident", "vorfall"]),
    "rules": (3, ["governance", "regulat", "regulier", "policy", "ai act", "ki-verordnung", "ki verordnung", "gesetz", "law$", "court",
                  "gericht", "urteil", "klage", "lawsuit", "datenschutz", "dsgvo", "gdpr", "privacy", "copyright", "urheber",
                  "licensing", "lizenz", "compliance", "behörde", "bundesnetzagentur", "kartell", "antitrust", "verordnung",
                  "richtlinie", "aufsicht", "haftung", "liability", "responsible ai", "eu$", "eu-", "kommission", "commission",
                  "bgh", "eugh", "transparenzpflicht", "kennzeichnung", "verbot", "ban$", "sovereign", "moderation", "frist"]),
    "study": (3, ["research", "study", "studie", "umfrage", "survey", "benchmark", "evaluation", "arxiv", "paper", "report$",
                  "bericht", "index$", "statisti", "analyse", "analysis", "leaderboard", "befragung", "erhebung", "prozent",
                  "bitkom", "ifo", "mckinsey", "gartner", "untersuchung", "messung", "zahlen"]),
    "models": (2, ["model", "modell", "frontier", "open weights", "open-weights", "reasoning", "multimodal", "llm", "gpt", "claude",
                   "gemini", "grok", "qwen", "deepseek", "mistral", "glm", "llama", "gemma", "ai agents", "agents", "agenten",
                   "agent", "robot", "world model", "inference", "long context", "open source", "hugging face", "weights",
                   "sprachmodell", "release"]),
    "tools": (2, ["developer tools", "productivity", "copilot", "chatgpt", "workspace", "api$", "pricing", "preis", "price", "tarif",
                  "feature", "funktion", "integration", "automation", "automatis", "workflow", "creator tools", "coding", "codex",
                  "github", "slack", "office", "app$", "plugin", "browser", "search", "suche", "voice", "video", "image", "bild",
                  "microsoft 365", "notion", "n8n", "zapier", "make$", "teams", "excel", "outlook", "gmail", "docs", "abo",
                  "update", "connector", "mcp", "tool"]),
    "practice": (2, ["enterprise ai", "adoption", "small business", "mittelstand", "handwerk", "customer service", "kundenservice",
                     "marketing", "healthcare", "education", "schulung", "weiterbildung", "ai literacy", "ki-kompetenz", "förder",
                     "zuschuss", "case study", "einsatz", "future of work", "workforce", "banking", "finance", "sales", "vertrieb",
                     "knowledge work", "strategy", "strategie", "leitfaden", "guide", "praxis", "betrieb", "unternehmen", "kmu",
                     "ausbildung", "fachkräfte", "arbeitsplatz", "arbeitsalltag", "business ai", "customer experience",
                     "life sciences", "medical", "retail", "logistik", "industrie", "manufacturing"]),
}
_CAT_RE = {k: (w, _kw_re(words)) for k, (w, words) in _CAT_WORDS.items()}
_CAT_ORDER = ("security", "rules", "study", "tools", "models", "practice")

_MOOD_WORDS = {
    "alert": ["frist", "deadline", "stichtag", "pflicht", "warn", "risiko", "risk", "sicherheitslücke", "schwachstelle", "angriff",
              "attack", "phishing", "betrug", "fraud", "malware", "datenleck", "leak", "preiserhöhung", "teurer", "price increase",
              "verbot", "ban$", "strafe", "bußgeld", "fine$", "klage", "lawsuit", "abschalt", "eingestellt", "deprecat", "ende$",
              "security", "cybersecurity", "sicherheit", "jailbreak", "exploit", "missbrauch", "handeln", "ai security"],
    "skeptical": ["verspricht", "angeblich", "behauptet", "claims", "kritik", "critic", "zweifel", "doubt", "hype", "umstritten",
                  "controvers", "halluzin", "hallucinat", "scheiter", "fail", "bias", "fehler", "unklar", "unclear", "offen bleibt",
                  "benchmark", "leaderboard", "evaluation", "trust", "reliability", "verlässlich", "vorsicht", "caution",
                  "noch nicht", "limits", "grenzen", "lücke"],
    "amazed": ["durchbruch", "breakthrough", "rekord", "record", "erstmals", "first$", "erste", "state of the art", "frontier",
               "neue generation", "next generation", "meilenstein", "milestone", "world model", "robot", "sprung", "leap",
               "autonom", "physical ai", "embodied", "stunden", "übertrifft", "outperform"],
    "happy": ["kostenlos", "free$", "gratis", "günstiger", "cheaper", "preissenkung", "price cut", "open source", "open weights",
              "open models", "open-source", "für alle", "allgemein verfügbar", "generally available", "cost efficiency", "sparsam",
              "billiger", "mehr nutzung", "erhöht", "verdoppelt", "small business", "einfacher", "easier", "entlast", "spart",
              "inklusive", "ohne aufpreis"],
    "curious": ["preview", "vorschau", "beta", "test", "neu", "new", "launch", "startet", "start$", "experiment", "ausprobieren",
                "feature", "funktion", "update", "tool", "developer tools", "creator tools", "workflow", "automation", "voice",
                "video", "multimodal", "agent"],
}
_MOOD_RE = {k: _kw_re(v) for k, v in _MOOD_WORDS.items()}
# A mood wins when it stands out against what is usual in this feed, not by raw count
# ("neu" and "tool" appear every day): (score - usual level) / usual spread, measured on the 2026 archive.
_MOOD_BASE = {"alert": (0.6, 0.7), "skeptical": (1.0, 0.6), "amazed": (0.35, 0.7), "happy": (0.45, 0.45), "curious": (5.3, 1.3)}


def _txt(v) -> str:
    if isinstance(v, str):
        return v.lower()
    if isinstance(v, (list, tuple)):
        return " ; ".join(_txt(x) for x in v if isinstance(x, (str, int, float)))
    return ""


def _item_texts(item):
    if not isinstance(item, dict):
        return "", "", ""
    return _txt(item.get("tags")), _txt(item.get("title")), _txt(item.get("summary")) + " " + _txt(item.get("why_it_matters"))


def _items(day):
    its = day.get("items") if isinstance(day, dict) else None
    # one entry per story, whatever it is: the build expects exactly one picture per item
    return [it if isinstance(it, dict) else {} for it in its] if isinstance(its, list) else []


def infer_category(item) -> str:
    """Category of one story: its own `category` when valid, else scored from tags, title and text."""
    if isinstance(item, dict) and item.get("category") in CATEGORIES:
        return item["category"]
    tags, title, text = _item_texts(item)
    best, best_score = "tools", 0.0
    for cat in _CAT_ORDER:
        w, rx = _CAT_RE[cat]
        score = w * (3 * len(rx.findall(tags)) + 2 * len(rx.findall(title)) + min(3, len(rx.findall(text))))
        if score > best_score:
            best, best_score = cat, score
    return best


def infer_mood(day) -> str:
    """Mood of a day: its own `mood` when valid, else scored from the stories (the lead story counts double)."""
    if isinstance(day, dict) and day.get("mood") in MOODS:
        return day["mood"]
    items = _items(day)
    if not items:
        return "calm"
    scores = dict.fromkeys(_MOOD_RE, 0.0)
    for i, it in enumerate(items):
        tags, title, text = _item_texts(it)
        k = 2.0 if i == 0 else 1.0
        for mood, rx in _MOOD_RE.items():
            scores[mood] += k * (2 * len(rx.findall(tags)) + 2 * len(rx.findall(title)) + min(2, len(rx.findall(text)))) / (len(items) + 1.0)
    for mood, (base, spread) in _MOOD_BASE.items():
        scores[mood] = (scores[mood] - base) / spread
    lead = _txt(items[0].get("title"))
    top = sorted(scores, key=lambda m: (-round(scores[m], 3), hval(lead, m)))[0]
    return top if scores[top] >= 0.4 else "calm"


# ---------------------------------------------------------------- scene machinery

BOTTOM = dict(toolbox=38, scroll=51, scales=45, gavel=42, sealdoc=50, calendar=38, bars=36, desk=46, clipboard=44,
              building=42, lock=38, shield=46, layers=41, plant=46, book=30, hourglass=44, coins=38, database=36, phone=46,
              window=34, sliders=34, grid=34, linechart=36, envelope=30, frame=34, video=34, code=32, gear=38, medal=40,
              target=40, clock=38, globe=38, folder=34, bulb=36, checkdoc=42, wrench=44, notice=36, cap=30, gears=36)
GROUNDS = ("sea", "hill", "stage")


def smooth_d(points) -> str:
    d = "M%s %s" % (n(points[0][0]), n(points[0][1]))
    for i in range(1, len(points) - 1):
        mx, my = (points[i][0] + points[i + 1][0]) / 2.0, (points[i][1] + points[i + 1][1]) / 2.0
        d += "Q%s %s %s %s" % (n(points[i][0]), n(points[i][1]), n(mx), n(my))
    return d + "L%s %s" % (n(points[-1][0]), n(points[-1][1]))


def band(f, W, H, fill, extra="", step=60):
    points = [(x, f(x)) for x in range(-step, W + step + 1, step)]
    return path(smooth_d(points) + "V%sH%sZ" % (n(H + 4), n(-step)), fill, extra)


def make_ground(kind, g, base, W):
    """Three height functions, back to front; the last one is the ground things stand on."""
    def sea(b, amp):
        l1, p1, l2, p2 = g.r(0.45, 0.72) * W, g.r(0, 6.28), g.r(0.2, 0.29) * W, g.r(0, 6.28)
        return lambda x: b + amp * (0.65 * math.sin(6.283 * x / l1 + p1) + 0.35 * math.sin(6.283 * x / l2 + p2))

    def hill(b, hgt):
        xc, wd = g.r(0.38, 0.62) * W, g.r(0.3, 0.4) * W
        return lambda x: b + hgt * 0.42 - hgt * math.exp(-((x - xc) / wd) ** 2)

    k = W / 1200.0
    if kind == "sea":
        return [sea(base - 66 * k, 26 * k), sea(base - 32 * k, 20 * k), sea(base, g.r(11, 17) * k)]
    if kind == "hill":
        return [hill(base - 62 * k, 96 * k), sea(base - 26 * k, 16 * k), hill(base + 4 * k, g.r(40, 58) * k)]
    return [sea(base - 60 * k, 20 * k), sea(base - 28 * k, 9 * k), lambda x: base]


class Scene:
    """Collects one picture in unmirrored coordinates; the ball is added by the caller."""

    def __init__(self, W, H, T, g, ground, base, cat="tools", kw=()):
        self.W, self.H, self.T, self.g, self.kind, self.base = W, H, T, g, ground, base
        self.cat, self.kw, self.used, self.tag = cat, list(kw), [], ""
        self.fs = make_ground(ground, g.sub("ground"), base, W)
        self.gy = self.fs[2]
        self.layers = {"back": [], "mid": [], "front": []}
        self.occ = []
        self.focus = (W * 0.66, H * 0.45)

    def j(self, a):
        return self.g.r(-a, a)

    def slope(self, x):
        return math.degrees(math.atan((self.gy(x + 20) - self.gy(x - 20)) / 40.0))

    def add(self, svg, layer="mid"):
        self.layers[layer].append(svg)

    def extras(self, pool, count, avoid=()):
        """Up to `count` props not yet in the picture: keyword props of the lead story first, then the pool."""
        out = []
        for p in self.kw + self.g.shuffled(pool):
            if p not in avoid and p not in out and p not in self.used:
                out.append(p)
        return out[:count]

    def fly(self, name, x, y, s, rot=0.0, layer="mid", flip=False):
        self.used.append(name)
        self.add(at(PROPS[name](self.T, self.g.sub(name)), x, y, s, rot, flip), layer)
        self.occ.append((x, y, 48 * s))
        return x, y

    def stand(self, name, x, s, sink=None, rot=None, layer="mid", flip=False):
        if sink is None:
            sink = 0 if self.kind == "stage" else 10
        if rot is None:
            rot = self.slope(x) * 0.5
        y = self.gy(x) + sink - BOTTOM.get(name, 40) * s
        if self.kind == "stage" or sink <= 0:
            self.add(ell(x, self.gy(x) + 3, 44 * s, 6 + 2 * s, INK, 'opacity="%s"' % (".28" if self.T["dark"] else ".16")), layer)
        return self.fly(name, x, y, s, rot, layer, flip)

    def dots(self, seq, layer="mid"):
        """Flat helper dots: (x, y, r, colour key)."""
        for x, y, r, k in seq:
            self.add(circ(x, y, r, self.T[k]), layer)
            self.occ.append((x, y, r + 6))


def ball_on(S, x, r, lift=-7.0):
    return dict(x=x, y=S.gy(x) - r - lift, r=r, grounded=True)


# ---------------------------------------------------------------- day scenes (four per category)
# Written with the ball on the left; the caller mirrors half of them. The small props around the
# main subject come from the lead story's keywords first (S.kw), then from the category's pool.

STANDING = {"toolbox", "scroll", "scales", "gavel", "sealdoc", "desk", "clipboard", "building", "lock", "shield", "layers",
            "plant", "hourglass", "coins", "database", "phone", "checkdoc"}
FLOAT_POOL = {
    "tools": ["gear", "wrench", "toggle", "code", "sparkles", "bulb", "handover"],
    "rules": ["clock", "checkdoc", "sealdoc", "calendar", "globe"],
    "study": ["donut", "target", "medal", "magnifier", "sparkles", "bulb"],
    "models": ["sparkles", "helpers", "network", "code", "bubble", "cloud"],
    "security": ["key", "notice", "lock", "envelope", "cloud"],
    "practice": ["bulb", "gears", "cap", "bubble", "clock", "handover"],
}
SLOT_A, SLOT_B = (592, 172, 1.12), (1058, 138, 0.86)   # free places in the sky, left and right of the subject


def _floaters(S, avoid, slots=(SLOT_A, SLOT_B)):
    names = S.extras(FLOAT_POOL[S.cat], len(slots), avoid)
    for name, (x, y, s) in zip(names, slots):
        S.fly(name, x + S.j(16), y + S.j(16), s * (0.85 if name in ("scroll", "phone", "hourglass") else 1), S.j(9))


def sc_tools_toolbox(S):
    x = 795 + S.j(35)
    _floaters(S, ("toolbox",))
    S.focus = S.stand("toolbox", x, 2.5, sink=14, rot=S.slope(x) * 0.8 + S.j(3))
    return ball_on(S, 325 + S.j(25), 108 + S.j(6))


def sc_tools_panel(S):
    back, front = S.g.pick((("window", "sliders"), ("code", "sliders"), ("window", "grid"), ("video", "sliders"), ("frame", "grid")))
    S.fly(back, 910 + S.j(20), 222 + S.j(12), 2.45, 5 + S.j(2))
    S.focus = S.fly(front, 745 + S.j(20), 318 + S.j(12), 2.45, -5 + S.j(2))
    _floaters(S, (back, front, "code"), ((1068, 408, 0.9), (585, 150, 0.95)))
    return ball_on(S, 315 + S.j(22), 110 + S.j(6))


def sc_tools_gears(S):
    x = 835 + S.j(22)
    cy = S.gy(x) - 36
    S.add(at(gear(34, S.T["b"], 8, 0, 0, 0) + circ(0, 0, 6, S.T["c"]), x - 196, S.gy(x - 196) - 8, 2.0, 22), "back")
    S.add(at(gear(34, S.T["a"], 10, 0, 0, 0) + circ(0, 0, 7, S.T["c"]), x, cy, 3.3, 9), "back")
    S.occ += [(x, cy, 120), (x - 196, cy + 20, 75)]
    S.focus = S.stand("wrench", 290 + S.j(35), 2.3, rot=-12 + S.j(6))
    _floaters(S, ("gear", "gears", "wrench"), ((468, 165, 1.05), (1085, 250, 0.8)))
    r = 92 + S.j(4)
    return dict(x=x, y=cy - 112 - r + 5, r=r, grounded=False, shadow=False)


def sc_rules_scroll(S):
    S.focus = S.stand("scroll", 805 + S.j(28), 3.4, sink=26, rot=S.j(3))
    S.stand(S.g.pick(("gavel", "hourglass", "checkdoc")), 1050 + S.j(12), 1.3)
    _floaters(S, ("scroll",), (SLOT_A,))
    return ball_on(S, 330 + S.j(25), 110 + S.j(6))


def sc_rules_scales(S):
    x = 790 + S.j(28)
    cx, cy = S.stand("scales", x, 3.4, sink=8, rot=0)
    S.focus = (cx, cy - 40)
    S.stand(S.g.pick(("checkdoc", "sealdoc", "gavel")), 1062 + S.j(10), 1.4)
    _floaters(S, ("scales",), ((560, 150, 1.0),))
    return ball_on(S, 320 + S.j(25), 108 + S.j(6))


def sc_rules_deadline(S):
    S.focus = S.fly("calendar", 775 + S.j(28), 290 + S.j(12), 3.0, -4 + S.j(2))
    S.stand(S.g.pick(("hourglass", "checkdoc", "gavel")), 1030 + S.j(18), 1.6, rot=0)
    _floaters(S, ("calendar",), ((560, 150, 1.0),))
    return ball_on(S, 315 + S.j(22), 110 + S.j(6))


def sc_study_magnifier(S):
    S.focus = S.fly(S.g.pick(("bars", "bars", "linechart", "grid")), 865 + S.j(25), 290 + S.j(12), 3.2, 3 + S.j(2))
    S.fly("magnifier", 612 + S.j(12), 338 + S.j(10), 2.0, 0, "front")
    return ball_on(S, 285 + S.j(18), 108 + S.j(5))


def sc_study_podium(S):
    T, k = S.T, S.g.i_(3, 4)
    hs = [66 + S.j(12), 120 + S.j(14), 96 + S.j(12), 166 + S.j(12), 212 + S.j(10)]
    if S.g.chance(0.35):
        hs[3], hs[4] = hs[4], hs[3]
    r, bx, by = 86 + S.j(4), 0.0, 0.0
    for i, h in enumerate(hs):
        x = 548 + i * 114
        top = S.gy(x) - h
        S.add(rect(x - 40, top, 80, h + 80, 16, T["a"] if i == k else T["b"] if i % 2 else T["c"]), "back")
        S.occ.append((x, top + 60, 62))
        if i == k:
            bx, by = x, top - r + 5
        else:
            S.add(circ(x, top - 20, 7, T["a"] if not T["halo"] else WHITE), "back")
    S.focus = S.fly(S.extras(["donut", "target", "medal"], 1, ("bars",))[0], 300 + S.j(30), 245 + S.j(20), 2.0)
    return dict(x=bx, y=by, r=r, grounded=False, shadow=False)


def sc_study_trend(S):
    S.focus = S.fly("linechart", 855 + S.j(28), 302 + S.j(10), 3.0, 4 + S.j(2))
    _floaters(S, ("linechart", "bars"), ((605, 185, 1.3), (1078, 122, 0.8)))
    return ball_on(S, 315 + S.j(22), 110 + S.j(6))


def sc_models_orbit(S):
    T = S.T
    bx, by, r = 470 + S.j(40), 282 + S.j(10), 108 + S.j(5)
    for rx, ry, rot, sizes in ((285, 120, -13, (24, 13, 17, 10)), (200, 146, 17, (12, 19, 9))):
        S.add(ell(bx, by, rx, ry, "none", 'stroke="%s" stroke-width="2.5" stroke-dasharray="2 9" stroke-linecap="round" transform="rotate(%s %s %s)" opacity=".8"'
                  % (T["c"], n(rot), n(bx), n(by))), "back")
        a0 = S.g.r(0, 360)
        for i, sz in enumerate(sizes):
            a = math.radians(a0 + i * 360.0 / len(sizes) + S.j(14))
            x, y = rx * math.cos(a), ry * math.sin(a)
            ca, sa = math.cos(math.radians(rot)), math.sin(math.radians(rot))
            S.dots([(bx + x * ca - y * sa, by + x * sa + y * ca, sz, ("a", "b", "c")[(i + (rx > 250)) % 3])], "front" if math.sin(a) > 0.1 else "back")
    S.focus = S.stand(S.g.pick(("layers", "layers", "database")), 990 + S.j(18), 1.9)
    S.occ.append((bx, by, 290))
    return dict(x=bx, y=by, r=r, grounded=False, shadow=True)


def sc_models_stack(S):
    x, s = 815 + S.j(28), 3.5
    cx, cy = S.stand("layers", x, s, sink=18, rot=0)
    seq, px = [], 190 + S.j(18)
    for i, rr in enumerate((13, 18, 24, 31)):
        seq.append((px, S.gy(px) - rr + 3, rr, ("c", "b", "c", "a")[i]))
        px += rr * 2 + 44
    S.dots(seq)
    for i in range(len(seq) - 1):
        x1, x2 = seq[i][0], seq[i + 1][0]
        y1 = seq[i][1] - seq[i][2] - 8
        S.add(path("M%s %sQ%s %s %s %s" % (n(x1), n(y1), n((x1 + x2) / 2), n(y1 - 58), n(x2), n(seq[i + 1][1] - seq[i + 1][2] - 8)),
                   "none", stroke(S.T["c"], 3, 'stroke-dasharray="1 9"')))
    S.focus = (seq[2][0], seq[2][1] - 20)
    _floaters(S, ("layers",), ((330, 170, 1.0),))
    r = 88 + S.j(4)
    return dict(x=cx, y=cy - 16 * s - r + 12, r=r, grounded=False, shadow=False)


def sc_models_network(S):
    S.focus = S.fly("network", 835 + S.j(28), 258 + S.j(14), 3.0, S.j(6))
    _floaters(S, ("network", "helpers"), ((1075, 118, 0.8),))
    seq, px = [], 600 + S.j(12)
    for rr, k in ((22, "b"), (15, "c"), (10, "a")):
        seq.append((px, S.gy(px) - rr + 3, rr, k))
        px += rr * 2 + 50
    S.dots(seq)
    return ball_on(S, 320 + S.j(22), 110 + S.j(6))


def sc_security_shield(S):
    x = 560 + S.j(25)
    S.stand("shield", x, 3.4, sink=24, rot=0, layer="front")
    S.stand(S.g.pick(("folder", "database", "lock")), x + 430 + S.j(20), 1.7)
    S.focus = S.fly(S.extras(["notice", "envelope", "key"], 1, ("shield", "lock"))[0], 185 + S.j(20), 175 + S.j(18), 1.25, -8)
    _floaters(S, ("shield",), ((1060, 140, 0.85),))
    b = ball_on(S, x + 172, 112 + S.j(5))
    b["turn"] = 0.35
    return b


def sc_security_lock(S):
    S.focus = S.stand("lock", 825 + S.j(28), 3.2, sink=14, rot=S.j(2))
    S.fly("key", 575 + S.j(18), 205 + S.j(16), 1.6, 0)
    _floaters(S, ("lock", "key"), ((1068, 148, 0.85),))
    return ball_on(S, 315 + S.j(22), 110 + S.j(6))


def sc_security_sign(S):
    x = 805 + S.j(28)
    S.add(line(x, S.gy(x) + 20, x, 300, S.T["b"], 12), "back")
    S.focus = S.fly("notice", x, 215 + S.j(10), 2.6, S.j(3))
    S.stand(S.g.pick(("lock", "folder")), 1035 + S.j(18), 1.5)
    S.stand(S.g.pick(("database", "phone", "checkdoc")), 615 + S.j(12), 1.15)
    return ball_on(S, 305 + S.j(22), 110 + S.j(6))


def sc_practice_desk(S):
    S.focus = S.stand("desk", 805 + S.j(28), 3.4, sink=6, rot=0)
    _floaters(S, ("desk",), ((1035, 162, 1.2), (590, 165, 0.95)))
    S.stand("plant", 1090 + S.j(6), 1.2, rot=0)
    return ball_on(S, 320 + S.j(22), 108 + S.j(6))


def sc_practice_workshop(S):
    S.focus = S.stand("building", 820 + S.j(28), 3.3, sink=12, rot=0)
    _floaters(S, ("building",), ((572, 185, 1.4),))
    S.stand(S.g.pick(("clipboard", "plant", "toolbox")), 1086 + S.j(6), 1.2)
    return ball_on(S, 315 + S.j(22), 110 + S.j(6))


def sc_practice_learning(S):
    S.focus = S.fly("book", 805 + S.j(28), 338 + S.j(10), 3.3, -3 + S.j(2))
    S.fly("cap", 795 + S.j(40), 152 + S.j(10), 1.6, -8)
    S.stand("plant", 1075 + S.j(10), 1.5, rot=0)
    return ball_on(S, 320 + S.j(22), 110 + S.j(6))


def sc_showcase(S):
    """The lead story's own subject, large (price tag, envelope, calendar, sound waves ...)."""
    main = (S.kw + S.g.shuffled(CAT_POOL[S.cat]))[0]
    S.tag = "-" + main
    x = 805 + S.j(28)
    if main in STANDING:
        S.focus = S.stand(main, x, 3.0, sink=12, rot=0)
    else:
        S.focus = S.fly(main, x, 288 + S.j(12), 2.7 if main in ("stars", "sound") else 3.0, S.j(4))
    _floaters(S, (main,), ((585, 165, 1.05), (1078, 128, 0.8)))
    return ball_on(S, 318 + S.j(22), 110 + S.j(6))


SCENES = {c: fns + (sc_showcase,) for c, fns in {
    "tools": (sc_tools_toolbox, sc_tools_panel, sc_tools_gears),
    "rules": (sc_rules_scroll, sc_rules_scales, sc_rules_deadline),
    "study": (sc_study_magnifier, sc_study_podium, sc_study_trend),
    "models": (sc_models_orbit, sc_models_stack, sc_models_network),
    "security": (sc_security_shield, sc_security_lock, sc_security_sign),
    "practice": (sc_practice_desk, sc_practice_workshop, sc_practice_learning),
}.items()}


# ---------------------------------------------------------------- composing a picture

DISC = {"paper": (PALE, 1), "mist": (WHITE, 0.75), "sky": (WHITE, 0.38), "night": (PRIMARY, 0.24), "deep": (B1, 0.3), "dusk": (B3, 0.32)}
PANEL = {"paper": PALE, "mist": WHITE, "sky": SURFACE, "night": DARK, "deep": DARK, "dusk": WHITE}
DECO = {"paper": B3, "mist": B2, "sky": WHITE, "night": B1, "deep": B2, "dusk": B3}


_EPOCH = _dt.date(2024, 1, 1).toordinal()
_WALKS: dict = {}


def _walk(nn: int, key: str, k: int) -> int:
    """A sequence in 0..k-1 without a period that never gives the same value two days running."""
    if nn < _EPOCH:
        return (nn + hval("walk", key)) % k
    seq = _WALKS.setdefault((key, k), [hval("walk0", key) % k])
    while len(seq) <= nn - _EPOCH:
        seq.append((seq[-1] + 1 + hval("walk", key, len(seq)) % (k - 1)) % k)
    return seq[nn - _EPOCH]


def plan(date: str, category: str) -> dict:
    """Which scene, layout and sky a date gets. Neighbouring days always differ in sky and ground,
    and the same category gets another scene on the next day."""
    try:
        nn = _dt.date.fromisoformat(date).toordinal()
    except (ValueError, TypeError):
        nn = _EPOCH + hval("date", date) % 20000
    wk = nn // 7
    return dict(theme=(5 * nn + 2 * wk) % len(THEMES),             # cycles through all skies, never twice running
                ground=_walk(nn, "ground", len(GROUNDS)),
                variant=_walk(nn, "scene-" + category, len(SCENES.get(category, SCENES["tools"]))),
                flip=((nn // 2) + hval("flip", wk)) % 2, weekday=(nn + 6) % 7)


def _mirror(svg: str, W: int, flip: bool) -> str:
    return '<g transform="translate(%d 0) scale(-1 1)">%s</g>' % (W, svg) if flip and svg else svg


def ornament(wd: int, T: dict, x: float, y: float) -> str:
    """Weekday motif in the sky, Monday (0) to Sunday (6)."""
    c, soft = DECO[T["name"]], 'opacity=".75"'
    if wd == 0:  # rising half sun with rays
        o = path("M%s %sA46 46 0 0 1 %s %sZ" % (n(x - 46), n(y + 24), n(x + 46), n(y + 24)), c, soft)
        for a in (-150, -120, -90, -60, -30):
            r_ = math.radians(a)
            o += line(x + 60 * math.cos(r_), y + 24 + 60 * math.sin(r_), x + 76 * math.cos(r_), y + 24 + 76 * math.sin(r_), c, 5, soft)
        return o
    if wd == 1:  # two clouds
        k = dict(T, cloud=c)
        return '<g opacity=".8">%s%s</g>' % (at(p_cloud(k, None), x - 30, y - 6, 1.0), at(p_cloud(k, None), x + 52, y + 30, 0.55))
    if wd == 2:  # ringed planet
        return (circ(x, y, 34, c, soft) + ell(x, y, 62, 15, "none", 'stroke="%s" stroke-width="5" transform="rotate(-18 %s %s)" opacity=".75"' % (c, n(x), n(y)))
                + circ(x + 66, y - 40, 6, c, soft))
    if wd == 3:  # dot field
        return "".join(circ(x - 55 + i * 22, y - 33 + k * 22, 3.6 if (i + k) % 3 else 5.2, c, soft) for i in range(6) for k in range(4))
    if wd == 4:  # sparkles
        return sparkle(x - 22, y + 6, 34, c, soft) + sparkle(x + 36, y - 28, 17, c, soft) + sparkle(x + 34, y + 36, 10, c, soft)
    if wd == 5:  # crescent
        return path("M%s %sA44 44 0 1 0 %s %sA34 34 0 1 1 %s %sZ" % (n(x + 10), n(y - 43), n(x + 43), n(y + 12), n(x + 10), n(y - 43)), c, soft) + circ(x + 50, y - 34, 4.5, c, soft)
    return circ(x, y, 44, c, soft) + circ(x, y, 66, "none", 'stroke="%s" stroke-width="4" stroke-dasharray="2 12" stroke-linecap="round" opacity=".75"' % c)


def _clear(occ, x, y):
    return min([math.hypot(x - ox, y - oy) - orr for ox, oy, orr in occ] or [999.0])


def _decos(T, g, occ, W, top, bottom, count):
    o, c = "", DECO[T["name"]]
    for _ in range(count * 8):
        if count <= 0:
            break
        x, y = g.r(36, W - 36), g.r(top, bottom)
        if _clear(occ, x, y) < 30:
            continue
        k = g.f()
        if k < 0.55:
            o += circ(x, y, g.r(3, 6), c, 'opacity=".85"')
        elif k < 0.82:
            o += sparkle(x, y, g.r(8, 14), c, 'opacity=".9"')
        else:
            o += circ(x, y, g.r(6, 9), "none", 'stroke="%s" stroke-width="3" opacity=".85"' % c)
        occ.append((x, y, 34))
        count -= 1
    return o


def _ball(T, b, expr, focus, W, flip, glow=None):
    x = W - b["x"] if flip else b["x"]
    fx = W - focus[0] if flip else focus[0]
    dx, dy = fx - x, focus[1] - b["y"]
    d = math.hypot(dx, dy) or 1.0
    ux, uy = dx / d, dy / d
    lean = EXPR[expr].get("lean", 0)
    if expr in ("curious",):
        lean = abs(lean) * (1 if ux >= 0 else -1)
    r = b["r"]
    o = ""
    if T["halo"]:
        o += circ(x, b["y"], r * 1.8, PALE, 'opacity=".14"') + circ(x, b["y"], r * 1.38, PALE, 'opacity=".2"')
    if b.get("grounded"):
        o += ell(x, b["y"] + r - 3, r * 0.66, r * 0.1, INK, 'opacity="%s"' % (".38" if T["dark"] else ".22"))
    sq = b.get("squash", {"alert": 1.03, "amazed": 1.02, "calm": 0.965, "happy": 0.985}.get(expr, 1.0))
    tk = b.get("turn", 1.0)
    o += mascot(expr, x, b["y"], r, squash=sq, look=(ux * 4.5, uy * 3.2), turn=(ux * 9 * tk, uy * 5 * tk - 1),
                glow=(0.95 if T["dark"] else 0.5) if glow is None else glow, tilt=lean)
    mark = WHITE if T["halo"] else T["a"]
    if expr == "alert":
        for a in (-118, -90, -62):
            a_ = math.radians(a)
            o += line(x + r * 1.2 * math.cos(a_), b["y"] + r * 1.2 * math.sin(a_), x + r * 1.42 * math.cos(a_), b["y"] + r * 1.42 * math.sin(a_), mark, r * 0.07)
    elif expr == "amazed":
        s_ = -1 if ux >= 0 else 1
        o += sparkle(x + s_ * r * 1.12, b["y"] - r * 1.05, r * 0.24, mark) + sparkle(x + s_ * r * 1.5, b["y"] - r * 0.62, r * 0.13, mark)
    return o


def _open(W, H, T, label):
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" width="%d" height="%d" role="img" aria-label="%s">'
            '<defs><linearGradient id="bg" x1="0" y1="0" x2="0" y2="%s"><stop offset="0" stop-color="%s"/><stop offset="1" stop-color="%s"/></linearGradient>'
            '%s<clipPath id="frame"><rect width="%d" height="%d"/></clipPath></defs><g clip-path="url(#frame)"><rect width="%d" height="%d" fill="url(#bg)"/>'
            % (W, H, W, H, label, n(T.get("bg_len", 1)), T["bg"][0], T["bg"][1], MASCOT_DEFS, W, H, W, H))


def _lead(day):
    items = _items(day)
    return items[0] if items else {}


def cover_svg(day: dict, date: str):
    """Day cover, 1200 x 630. Returns (svg, combination) where combination names scene, layout and sky."""
    W, H = 1200, 630
    lead = _lead(day)
    cat = infer_category(lead)
    expr = MOOD_EXPR.get(infer_mood(day), "neutral")
    P = plan(date, cat)
    T, kind, flip = THEMES[P["theme"]], GROUNDS[P["ground"]], bool(P["flip"])
    g = Rng(date + "|cover")
    base = {"sea": 474, "hill": 482, "stage": 488}[kind] + g.r(-8, 8)
    S = Scene(W, H, T, g, kind, base, cat, keyword_props(lead, g.sub("kw")))
    fn = SCENES[cat][P["variant"]]
    b = fn(S)
    bx = W - b["x"] if flip else b["x"]
    occ = [(W - x if flip else x, y, r) for x, y, r in S.occ] + [(bx, b["y"], b["r"] * 1.45)]
    o = [_open(W, H, T, "KI-News Titelbild")]
    # backdrop disc behind the main subject
    fx, fy = (b["x"], b["y"]) if not b.get("grounded") and b.get("shadow") is False else S.focus
    fx = W - fx if flip else fx
    dc, dop = DISC[T["name"]]
    o.append(circ(fx + g.r(-30, 30), min(fy, base - 150) + g.r(-20, 20), g.r(190, 235), dc, 'opacity="%s"' % n2(dop) if dop < 1 else ""))
    # weekday motif where the sky is emptiest
    cands = [(x, y) for x in (140, 320, 500, 680, 860, 1060) for y in (100, 150)]
    ox, oy = max(g.shuffled(cands), key=lambda p: round(_clear(occ, p[0], p[1]), 1))
    if _clear(occ, ox, oy) > 40:
        o.append(ornament(P["weekday"], T, ox, oy))
        occ.append((ox, oy, 96))
    w0, w1, w2 = T["waves"]
    o.append(_mirror(band(S.fs[0], W, H, w0) + band(S.fs[1], W, H, w1) + "".join(S.layers["back"]) + band(S.fs[2], W, H, w2), W, flip))
    o.append(_mirror("".join(S.layers["mid"]), W, flip))
    if b.get("shadow"):
        o.append(ell(bx, S.gy(b["x"]) + 8, b["r"] * 0.7, b["r"] * 0.1, INK, 'opacity="%s"' % (".3" if T["dark"] else ".16")))
    o.append(_ball(T, b, expr, S.focus, W, flip))
    o.append(_mirror("".join(S.layers["front"]), W, flip))
    if kind != "stage":
        lip = S.gy
        lc, lo = {"dusk": (DARK, ".45"), "deep": (B3, ".6")}.get(T["name"], (INK, ".16"))
        o.append(_mirror(band(lambda x: lip(x) + 46 + 8 * math.sin(x / 90.0), W, H, lc, 'opacity="%s"' % lo), W, flip))
    o.append(_decos(T, g.sub("deco"), occ, W, 44, base - 150, g.i_(4, 7)))
    pc = PRIMARY if T["name"] == "deep" else WHITE
    o.append("".join(circ(46 + i * 17, H - 32, 6 if i == P["weekday"] else 3.2, pc, "" if i == P["weekday"] else 'opacity=".5"') for i in range(7)))
    o.append("</g></svg>\n")
    combo = "%s/%s/%s/%s" % (fn.__name__[3:] + S.tag, kind, "R" if flip else "L", T["name"])
    return "".join(o), combo


# ---------------------------------------------------------------- story pictures

# concept -> keywords -> props (first free prop wins, the list is rotated by the seed)
CONCEPTS = [
    ("price", ["preis", "price", "pricing", "kosten", "cost", "tarif", "abo$", "abonnement", "subscription", "günstig", "teurer",
               "gebühr", "credits", "token", "euro", "dollar", "rabatt", "billig"], ["pricetag", "coins"]),
    ("eu", ["eu$", "eu-", "europ", "ai act", "ki-verordnung", "kommission"], ["stars"]),
    ("privacy", ["datenschutz", "dsgvo", "gdpr", "privacy", "personenbezogen", "vertraulich"], ["lock", "shield"]),
    ("security", ["sicherheit", "security", "cybersecurity", "angriff", "attack", "phishing", "betrug", "fraud", "malware", "schwachstelle",
                  "sicherheitslücke", "deepfake", "jailbreak", "exploit", "risiko", "risk", "warn", "threat", "safety"], ["shield", "notice", "lock", "key"]),
    ("court", ["gericht", "urteil", "klage", "court", "lawsuit", "bgh", "eugh", "richter", "landgericht", "rechtsstreit"], ["gavel", "scales"]),
    ("law", ["gesetz", "verordnung", "regulier", "regulat", "policy", "governance", "compliance", "behörde", "lizenz", "licens",
             "urheber", "copyright", "richtlinie", "pflicht", "aufsicht", "haftung", "bundesnetzagentur"], ["scroll", "sealdoc", "scales", "checkdoc"]),
    ("deadline", ["frist", "termin", "deadline", "stichtag", "kalender", "zeitplan", "ab august", "übergangs", "verschoben", "verschieb"], ["calendar", "hourglass", "clock"]),
    ("agent", ["agent", "assistent", "assistant", "copilot", "helper", "multi-agent"], ["helpers", "network", "handover"]),
    ("voice", ["sprache", "voice", "speech", "audio", "sprach", "musik", "music", "podcast", "übersetz", "translat", "telefon", "anruf", "diktat"], ["sound", "bubble"]),
    ("video", ["video", "film", "clip", "sora", "veo"], ["video"]),
    ("image", ["bild", "image", "foto", "photo", "vision", "grafik", "design"], ["frame"]),
    ("mail", ["e-mail", "email", "mail", "outlook", "gmail", "postfach", "newsletter"], ["envelope"]),
    ("table", ["excel", "tabelle", "sheets", "spreadsheet", "kalkulation"], ["grid"]),
    ("bench", ["benchmark", "leaderboard", "evaluation", "rangliste", "ranking", "test$", "vergleich"], ["target", "medal", "bars"]),
    ("study", ["studie", "umfrage", "survey", "study", "report", "bericht", "index$", "research", "arxiv", "paper", "befragung",
               "prozent", "statisti", "analyse", "zahlen", "bitkom"], ["bars", "linechart", "donut", "magnifier"]),
    ("training", ["schulung", "weiterbildung", "kurs", "literacy", "kompetenz", "lernen", "education", "bildung", "ausbildung", "akademie"], ["book", "cap"]),
    ("code", ["code", "coding", "developer", "entwickler", "github", "programm", "api$", "sdk", "codex", "cli$", "software"], ["code", "window"]),
    ("chat", ["chat", "chatgpt", "gespräch", "prompt", "antwort", "kundenservice", "customer service", "support"], ["bubble", "phone"]),
    ("search", ["suche", "search", "recherche", "retrieval", "rag$", "finden"], ["magnifier", "globe"]),
    ("docs", ["dokument", "document", "pdf", "vertrag", "contract", "datei", "file", "rechnung", "formular", "office", "word$", "docs"], ["checkdoc", "folder", "clipboard"]),
    ("data", ["daten", "data", "database", "speicher", "memory", "wissen", "knowledge", "gedächtnis"], ["database", "folder"]),
    ("infra", ["cloud", "server", "rechenzentr", "data center", "infrastru", "inference", "gpu", "chip", "hardware", "nvidia"], ["cloud", "layers", "database"]),
    ("mobile", ["smartphone", "handy", "mobile", "iphone", "android", "on-device", "app$"], ["phone"]),
    ("auto", ["automat", "workflow", "n8n", "zapier", "make$", "integration", "connector", "mcp", "schnittstelle", "prozess"], ["gears", "handover", "toggle"]),
    ("funding", ["förder", "zuschuss", "funding", "investi", "wachstum", "growth", "milliarden", "finanzier"], ["plant", "coins"]),
    ("company", ["unternehmen", "betrieb", "mittelstand", "handwerk", "firma", "enterprise", "small business", "industrie", "fabrik",
                 "robot", "fertigung", "kmu", "workspace", "arbeitsplatz"], ["building", "desk", "clipboard"]),
    ("world", ["browser", "web", "internet", "global", "welt", "world", "international", "china", "länder", "sprachen", "multilingual"], ["globe", "window"]),
    ("model", ["modell", "model", "gpt", "claude", "gemini", "llama", "mistral", "open weights", "reasoning", "frontier", "multimodal"], ["layers", "sparkles", "network"]),
    ("settings", ["einstellung", "setting", "admin", "kontroll", "control", "option", "feature", "funktion", "limit", "nutzung", "update"], ["sliders", "toggle", "window"]),
    ("guide", ["tipp", "leitfaden", "guide", "idee", "praxis", "checkliste", "anleitung", "empfehl"], ["bulb", "clipboard"]),
    ("tool", ["tool", "werkzeug", "plugin", "erweiterung"], ["toolbox", "wrench"]),
]
_CONCEPT_RE = [(name, _kw_re(words), props) for name, words, props in CONCEPTS]
CAT_POOL = {
    "tools": ["toolbox", "sliders", "window", "gears", "wrench", "toggle", "gear"],
    "rules": ["scroll", "scales", "sealdoc", "gavel", "checkdoc"],
    "study": ["bars", "linechart", "donut", "magnifier", "target"],
    "models": ["layers", "helpers", "network", "sparkles"],
    "security": ["shield", "lock", "key", "notice"],
    "practice": ["desk", "clipboard", "building", "book", "bulb", "plant"],
}
ITEM_LAYOUTS = ("spot", "duo", "panel", "orbit", "horizon", "split")


def keyword_props(item, g: Rng) -> list:
    """Props that fit a story's keywords, best match first (tags and title count three times the text)."""
    tags, title, text = _item_texts(item)
    head = tags + " ; " + title
    ranked = []
    for idx, (name, rx, props) in enumerate(_CONCEPT_RE):
        score = 3 * len(rx.findall(head)) + (1 if rx.search(text) else 0)
        if score >= 2:
            ranked.append((-score, idx, props))
    ranked.sort()
    cands = []
    for _, _, props in ranked:
        k = g.i_(0, len(props) - 1)
        cands += [p for p in props[k:] + props[:k] if p not in cands]
    return cands


def item_props(item, cat: str, g: Rng, used=()):
    """Main and secondary prop for a story: keyword props first, then the category's pool."""
    cands = keyword_props(item, g)
    pool = g.shuffled(CAT_POOL.get(cat, CAT_POOL["tools"]))
    cands += pool
    order = [p for p in cands if p not in used] + [p for p in cands if p in used]
    main = order[0]
    second = next((p for p in order[1:] if p != main), pool[0])
    return main, second


def item_svg(item, date: str, index: int, day_plan=None, used=(), layout=None):
    """Story picture, 800 x 450. Returns (svg, combination, main prop)."""
    W, H = 800, 450
    cat = infer_category(item)
    g = Rng("%s|item|%d" % (date, index))
    P = day_plan or plan(date, cat)
    T = THEMES[(P["theme"] + 1 + index) % len(THEMES)]
    if layout is None:
        layout = Rng(date + "|layouts").shuffled(ITEM_LAYOUTS)[index % len(ITEM_LAYOUTS)]
    main, second = item_props(item, cat, g.sub("props"), used)
    flip = g.chance(0.5)
    mx = lambda x: W - x if flip else x
    draw = lambda name, x, y, s, rot=0.0: at(PROPS[name](T, g.sub(name)), mx(x), y, s, -rot if flip else rot)
    expr = "alert" if cat == "security" else g.pick(("neutral", "curious", "happy", "wink", "neutral", "joy") if cat != "rules" else ("neutral", "curious", "skeptical"))
    dc, dop = DISC[T["name"]]
    dop_s = 'opacity="%s"' % n2(dop) if dop < 1 else ""
    o, occ, ball = [_open(W, H, T, "KI-News Meldungsbild")], [], None
    if layout == "spot":
        cx, cy = 400 + g.r(-30, 30), 222 + g.r(-8, 8)
        o.append(circ(mx(cx), cy, g.r(150, 172), dc, dop_s) + draw(main, cx, cy, 2.5, g.r(-4, 4)))
        occ.append((mx(cx), cy, 175))
        if g.chance(0.55):
            ball = dict(x=cx - 268, y=H - 84, r=g.r(52, 60), grounded=False, focus=(cx, cy))
        else:
            o.append(circ(mx(cx + 262), cy + 96, 58, PANEL[T["name"]]) + draw(second, cx + 262, cy + 96, 0.82))
            occ.append((mx(cx + 262), cy + 96, 66))
    elif layout == "duo":
        S = Scene(W, H, T, g, "sea", 352 + g.r(-8, 8))
        x1, x2 = 300 + g.r(-20, 20), 575 + g.r(-15, 15)
        S.add(circ(x1, 200, 150, dc, dop_s), "back")
        S.stand(main, x1, 2.2, sink=8, rot=0)
        S.stand(second, x2, 1.35, sink=6)
        o.append(_mirror(band(S.fs[1], W, H, T["waves"][0]) + "".join(S.layers["back"]) + band(S.fs[2], W, H, T["waves"][1])
                         + "".join(S.layers["mid"]) + band(lambda x: S.gy(x) + 44 + 7 * math.sin(x / 70.0), W, H, T["waves"][2]), W, flip))
        occ += [(mx(x), y, r) for x, y, r in S.occ]
    elif layout == "panel":
        rot = g.pick((-4, -3, 3, 4))
        cx, cy = 400 + g.r(-20, 20), 238
        o.append('<g transform="rotate(%s %s %s)">%s%s</g>' % (n(rot), n(cx), n(cy), rect(cx - 215, cy - 128 + 9, 430, 256, 30, INK, 'opacity="%s"' % (".25" if T["dark"] else ".1")),
                                                         rect(cx - 215, cy - 128, 430, 256, 30, PANEL[T["name"]])))
        o.append(at(PROPS[main](T, g.sub(main)), cx, cy + 4, 2.25, rot * 0.5))
        occ.append((cx, cy, 230))
        bx = cx + g.pick((-1, 1)) * 150
        r = g.r(44, 50)
        ball = dict(x=bx, y=cy - 128 + math.tan(math.radians(rot)) * (bx - cx) - r + 5, r=r, grounded=False, focus=(cx, cy + 40), noflip=True)
    elif layout == "orbit":
        cx, cy = 400 + g.r(-15, 15), 225
        rot = g.r(-12, 12)
        o.append(circ(cx, cy, 118, dc, dop_s))
        o.append(ell(cx, cy, 290, 150, "none", 'stroke="%s" stroke-width="2.5" stroke-dasharray="2 10" stroke-linecap="round" transform="rotate(%s %s %s)"' % (DECO[T["name"]], n(rot), n(cx), n(cy))))
        a0 = g.r(0, 360)
        for i, (da, kind_) in enumerate(((0, "prop"), (95, "a"), (170, "c"), (250, "b"), (310, "c"))):
            a = math.radians(a0 + da)
            x, y = 290 * math.cos(a), 150 * math.sin(a)
            ca, sa = math.cos(math.radians(rot)), math.sin(math.radians(rot))
            px, py = cx + x * ca - y * sa, cy + x * sa + y * ca
            if kind_ == "prop":
                px, py = min(max(px, 90), W - 90), min(max(py, 84), H - 84)
                o.append(circ(px, py, 62, PANEL[T["name"]]) + at(PROPS[second](T, g.sub(second)), px, py, 0.86))
                occ.append((px, py, 70))
            else:
                o.append(circ(px, py, (0, 13, 8, 16, 10)[i], T[kind_]))
                occ.append((px, py, 24))
        o.append(at(PROPS[main](T, g.sub(main)), cx, cy, 2.0, g.r(-3, 3)))
        occ.append((cx, cy, 120))
    elif layout == "horizon":
        S = Scene(W, H, T, g, g.pick(("sea", "hill")), 348 + g.r(-8, 8))
        x1 = 540 + g.r(-20, 20)
        S.add(circ(x1 + g.r(-30, 30), 215, 140, dc, dop_s), "back")
        fx, fy = S.stand(main, x1, 2.15, sink=10)
        r = g.r(52, 60)
        bx = 205 + g.r(-20, 20)
        ball = dict(x=bx, y=S.gy(bx) - r + 6, r=r, grounded=True, focus=(fx, fy))
        o.append(_mirror(band(S.fs[0], W, H, T["waves"][0]) + "".join(S.layers["back"]) + band(S.fs[1], W, H, T["waves"][1])
                         + band(S.fs[2], W, H, T["waves"][2]) + "".join(S.layers["mid"]), W, flip))
        occ += [(mx(x), y, r_) for x, y, r_ in S.occ]
    else:  # split
        k = g.r(-70, 70)
        o.append(_mirror(poly([(430 + k, -5), (W + 5, -5), (W + 5, H + 5), (330 + k, H + 5)], PANEL[T["name"]]) , W, flip))
        o.append(circ(mx(245 + k * 0.5), 225, 135, dc, dop_s))
        o.append(draw(main, 245 + k * 0.5, 225, 2.35, g.r(-4, 4)) + draw(second, 590 + k * 0.5, 235 + g.r(-20, 20), 1.5, g.r(-5, 5)))
        occ += [(mx(245 + k * 0.5), 225, 140), (mx(590 + k * 0.5), 235, 90)]
    if ball:
        fl = flip and not ball.get("noflip")
        o.append(_ball(T, ball, expr, ball["focus"] if not ball.get("noflip") else ball["focus"], W, fl, glow=0.75 if T["dark"] else 0.4))
        occ.append((W - ball["x"] if fl else ball["x"], ball["y"], ball["r"] * 1.5))
    o.append(_decos(T, g.sub("deco"), occ, W, 30, H - 120 if layout in ("duo", "horizon") else H - 30, g.i_(4, 6)))
    o.append("</g></svg>\n")
    return "".join(o), "%s/%s/%s" % (layout, main, T["name"]), main


# ---------------------------------------------------------------- public API

def _render(day: dict, date: str):
    """All pictures of a day in memory: ([(file name, svg)], cover combination, [item combinations])."""
    if not isinstance(day, dict):
        day = {}
    hero, combo = cover_svg(day, date)
    files, item_combos, used = [("%s.svg" % date, hero)], [], []
    items = _items(day)
    day_plan = plan(date, infer_category(items[0] if items else {}))
    for i, item in enumerate(items):
        svg, ic, main = item_svg(item, date, i, day_plan, tuple(used))
        used.append(main)
        files.append(("%s-%d.svg" % (date, i + 1), svg))
        item_combos.append(ic)
    return files, combo, item_combos


def render_day(day: dict, date: str, out_dir: Path) -> dict:
    """Write DATE.svg (1200 x 630) and DATE-N.svg (800 x 450, one per story) into out_dir.

    `day` may be a raw day file, a built one, or an old one without mood or category
    (then infer_mood / infer_category decide). Stale DATE-N.svg beyond the story count are removed.
    Returns {"hero": "DATE.svg", "items": ["DATE-1.svg", ...]}.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    files, _, _ = _render(day, date)
    for name, svg in files:
        with open(out_dir / name, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(svg)
    keep = {name for name, _ in files}
    for old in out_dir.glob("%s-*.svg" % date):
        if old.name not in keep and re.fullmatch(re.escape(date) + r"-\d+\.svg", old.name):
            old.unlink()
    return {"hero": files[0][0], "items": [name for name, _ in files[1:]]}


def write_mascots(out_dir: Path = MASCOT_DIR) -> list:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    names = []
    for expr in EXPRESSIONS:
        with open(out_dir / ("%s.svg" % expr), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(mascot_svg(expr))
        names.append("%s.svg" % expr)
    return names


def _load_days(days_dir: Path = DAYS_DIR):
    out = []
    for p in sorted(Path(days_dir).glob("*.json")):
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", p.stem):
            continue
        try:
            day = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            print("skip %s: %s" % (p.name, exc), file=sys.stderr)
            continue
        out.append((p.stem, day if isinstance(day, dict) else {}))
    return out


def stats(days=None, verbose: bool = True) -> dict:
    """Variety self-check: render every day in memory, check XML, report combinations and runs."""
    import xml.etree.ElementTree as ET
    from collections import Counter
    days = _load_days() if days is None else days
    combos, cats, moods, sizes, bad = [], [], [], [], []
    item_combos, dup_props, n_items = Counter(), 0, 0
    for date, day in days:
        files, combo, ics = _render(day, date)
        for name, svg in files:
            sizes.append((len(svg.encode("utf-8")), name))
            try:
                ET.fromstring(svg)
            except ET.ParseError as exc:
                bad.append("%s: %s" % (name, exc))
        combos.append(combo)
        cats.append(infer_category(_lead(day)))
        moods.append(infer_mood(day))
        item_combos.update(ics)
        n_items += len(ics)
        mains = [c.split("/")[1] for c in ics]
        dup_props += len(mains) - len(set(mains))
    run = longest = 1 if combos else 0
    min_diff = 4
    for a, b in zip(combos, combos[1:]):
        run = run + 1 if a == b else 1
        longest = max(longest, run)
        min_diff = min(min_diff, sum(x != y for x, y in zip(a.split("/"), b.split("/"))))
    same_cat_same_scene, last = 0, {}
    for i, (c, combo) in enumerate(zip(cats, combos)):
        scene = combo.split("/")[0]
        if c in last and i - last[c][0] == 1 and last[c][1] == scene:
            same_cat_same_scene += 1
        last[c] = (i, scene)
    res = dict(days=len(days), pictures=len(sizes), distinct_cover_combinations=len(set(combos)), longest_identical_run=longest,
               min_attributes_changed_between_neighbours=min_diff if len(combos) > 1 else 0,
               same_category_same_scene_on_consecutive_days=same_cat_same_scene,
               scenes=dict(Counter(c.split("/")[0] for c in combos)), skies=dict(Counter(c.split("/")[3] for c in combos)),
               moods=dict(Counter(moods)), lead_categories=dict(Counter(cats)),
               items=n_items, distinct_item_combinations=len(item_combos), item_props_used=len({c.split("/")[1] for c in item_combos}),
               repeated_main_prop_within_a_day=dup_props, largest_file=max(sizes) if sizes else None, xml_errors=bad)
    if verbose:
        for k, v in res.items():
            print("%-48s %s" % (k, v))
    return res


def write_sheet(out_dir: Path, days=None, rows: int = 40) -> Path:
    """Preview: every picture into out_dir/covers, the mascots into out_dir/mascot, plus index.html."""
    out_dir = Path(out_dir)
    days = _load_days() if days is None else days
    for date, day in days:
        render_day(day, date, out_dir / "covers")
    write_mascots(out_dir / "mascot")
    css = ("body{margin:0;font:13px system-ui,sans-serif;color:#0E1A33}section{padding:24px 28px}section.d{background:#0E1A33;color:#E4ECFF}"
           "h2{margin:0 0 14px;font-size:16px}.g{display:grid;grid-template-columns:repeat(4,1fr);gap:14px}.g img,.row img{width:100%;height:auto;display:block;border-radius:12px}"
           ".row{display:grid;grid-template-columns:1.6fr repeat(4,1fr);gap:12px;align-items:center;margin-bottom:14px}"
           ".m{display:flex;flex-wrap:wrap;gap:8px}.m figure{margin:0;text-align:center}.m img{width:170px;height:170px}figcaption,small{opacity:.7;font-size:11px}")
    h = ['<!doctype html><html lang="de"><meta charset="utf-8"><title>KI-News Cover-Vorschau</title><style>%s</style>' % css]
    for cls, name in (("", "hell"), ("d", "dunkel")):
        h.append('<section class="%s"><h2>Maskottchen (%s)</h2><div class="m">' % (cls, name))
        h += ['<figure><img src="mascot/%s.svg" alt=""><figcaption>%s</figcaption></figure>' % (e, e) for e in EXPRESSIONS]
        h.append("</div></section>")
    recent = days[-rows:]
    for cls, name, part in (("", "hell", recent[len(recent) // 2:]), ("d", "dunkel", recent[:len(recent) // 2])):
        h.append('<section class="%s"><h2>Tage mit Meldungsbildern (%s)</h2>' % (cls, name))
        for date, day in reversed(part):
            k = len(_items(day))
            h.append('<div class="row"><div><img src="covers/%s.svg" alt=""><small>%s, %s, %s</small></div>%s</div>' % (
                date, date, infer_mood(day), infer_category(_lead(day)),
                "".join('<img src="covers/%s-%d.svg" alt="">' % (date, i + 1) for i in range(min(k, 4)))))
        h.append("</section>")
    for cls, name in (("", "hell"), ("d", "dunkel")):
        h.append('<section class="%s"><h2>Alle Titelbilder in Reihenfolge (%s)</h2><div class="g">' % (cls, name))
        h += ['<div><img src="covers/%s.svg" alt="" loading="lazy"><small>%s</small></div>' % (date, date) for date, _ in days]
        h.append("</div></section>")
    h.append("</html>\n")
    p = out_dir / "index.html"
    p.write_text("".join(h), encoding="utf-8", newline="\n")
    return p


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Cover art for the KI-News feed (SVG, deterministic).")
    ap.add_argument("--date", help="render one day file, YYYY-MM-DD")
    ap.add_argument("--all", action="store_true", help="render every day file")
    ap.add_argument("--out", help="output directory (default: covers/ in the repo root)")
    ap.add_argument("--days", help="directory with the day files (default: data/api/days)")
    ap.add_argument("--stats", action="store_true", help="variety self-check over all days, writes nothing")
    ap.add_argument("--mascots", action="store_true", help="write assets/mascot/*.svg (or into --out)")
    ap.add_argument("--sheet", metavar="DIR", help="render everything into DIR with an index.html contact sheet")
    a = ap.parse_args(argv)
    days_dir = Path(a.days) if a.days else DAYS_DIR
    out = Path(a.out) if a.out else COVERS_DIR
    did = False
    if a.mascots:
        names = write_mascots(Path(a.out) if a.out else MASCOT_DIR)
        print("mascots: %d files" % len(names))
        did = True
    if a.date:
        p = days_dir / ("%s.json" % a.date)
        if not p.is_file():
            print("no day file: %s" % p, file=sys.stderr)
            return 2
        res = render_day(json.loads(p.read_text(encoding="utf-8")), a.date, out)
        print("%s: %s + %d story pictures -> %s" % (a.date, res["hero"], len(res["items"]), out))
        did = True
    if a.all:
        days = _load_days(days_dir)
        count = sum(1 + len(render_day(day, date, out)["items"]) for date, day in days)
        print("%d days, %d pictures -> %s" % (len(days), count, out))
        did = True
    if a.sheet:
        print("sheet: %s" % write_sheet(Path(a.sheet), _load_days(days_dir)))
        did = True
    if a.stats:
        res = stats(_load_days(days_dir))
        if res["xml_errors"] or res["longest_identical_run"] > 1:
            return 1
        did = True
    if not did:
        ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
