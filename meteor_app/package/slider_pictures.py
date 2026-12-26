"""Small pictures in front of the sliders of stages 6b and 6c: what each slider does.
Left half = slider at its left end, right half = slider at its right end (the way of the Photoshop panel's pictures).
Drawn as one little meteor with the formulas of the glow: a trail that is widest in the middle, a Gaussian core glow and a
Moffat halo, both scaled with sin(pi u)^2 along the trail; brightness and stretch as in the live view.  Widths are chosen for
the small size.
usage: python slider_pictures.py [sheet.png]      writes ../web/s_*.png, 3 picture pixels per screen pixel
"""
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "web"
TW, TH, GAP, K = 28, 22, 2, 3                                    # tile and gap in screen pixels; picture pixels per screen pixel
SKY = np.array([0.0060, 0.0095, 0.0230])                         # linear light of the little night sky
WHITE, GREEN = np.array([1.0, 0.98, 0.92]), np.array([0.42, 1.0, 0.62])
LUM = np.array([0.30, 0.50, 0.20])
y, x = (np.mgrid[0:TH * K, 0:TW * K] + 0.5) / K


def meteor(a=(4.5, 17.5), b=(23.5, 4.5), light=1.0, trail=1.0, core=0.55, halo=0.16, cs=1.35, hs=2.6, sat=1.4, w=0.42):
    """Light of one meteor from a to b.  trail, core, halo: light in the middle; w, cs, hs: their widths in screen pixels."""
    a, b = np.array(a), np.array(b)
    n = np.linalg.norm(b - a)
    U = (b - a) / n
    s = (x - a[0]) * U[0] + (y - a[1]) * U[1]
    d = np.abs(-(x - a[0]) * U[1] + (y - a[1]) * U[0])
    u = np.clip(s / n, 0, 1)
    t = np.sin(np.pi * u) ** 2                                   # the taper of the glow
    end = np.maximum(np.maximum(-s, s - n), 0)
    r = np.hypot(d, end)
    line = trail * (0.25 + 0.75 * t) * np.exp(-(r / (w * (0.6 + 0.8 * t))) ** 2 / 2)
    glow = core * t * np.exp(-(r / cs) ** 2 / 2) + halo * t * (1 + (r / hs) ** 2) ** -2.0
    g = np.maximum(LUM @ GREEN + sat * (GREEN - LUM @ GREEN), 0.02)
    return light * (line[..., None] * WHITE + glow[..., None] * g)


def display(c, gain=1.0, gamma=1.0):
    return gain * np.clip(c, 0, None) ** gamma


def tone(c, t, m):
    """Temperature t and tint m as in ../colour.py (1 = slider at 100)."""
    g = 2.0 ** np.array([t, -m, -t])
    return c * g / (LUM @ g)


def shower(faint):
    """Meteors of one shower: two bright ones, and with faint = 1 four faint ones."""
    M = [((3, 9), (12, 2.5), 0.95), ((13, 18), (25, 10), 1.0)]
    F = [((15, 6), (20, 2.8), 0.20), ((3, 18.5), (8, 15), 0.22), ((22, 6.5), (26, 4), 0.16), ((9, 12.5), (13, 9.8), 0.17)]
    return sum(meteor(a, b, L, core=0.4, halo=0.08, cs=0.9, hs=1.6) for a, b, L in M + (F if faint else []))


two = lambda f: (f(0), f(1))
PICTURES = {
    "bright": two(lambda i: shower(1 - i)),
    "w-trail": two(lambda i: meteor(trail=(0.03, 2.2)[i], core=0.22, halo=0.08)),
    "w-core": two(lambda i: meteor(core=(0.0, 1.5)[i], halo=0.05)),
    "w-halo": two(lambda i: meteor(core=0.25, halo=(0.0, 0.55)[i], hs=3.4)),
    "sat": two(lambda i: meteor(core=0.7, halo=0.30, hs=3.0, sat=(0.0, 3.0)[i])),
    "even": two(lambda i: sum(meteor(p, q, L, core=0.45, halo=0.10, cs=1.0, hs=1.8) for p, q, L in
                              (((4, 18.5), (23, 13.5), (1.3, 0.75)[i]), ((3, 11), (15, 7), (0.10, 0.75)[i]), ((15, 6.5), (25, 2.8), (0.16, 0.75)[i])))),
    "temp": two(lambda i: tone(meteor(core=0.7, halo=0.30, hs=3.0, sat=0.0), (-1.0, 1.0)[i], 0)),
    "tint": two(lambda i: tone(meteor(core=0.7, halo=0.30, hs=3.0, sat=0.0), 0, (-1.0, 1.0)[i])),
    "gain": two(lambda i: display(meteor(), (0.10, 2.2)[i])),
    "gamma": two(lambda i: display(sum(meteor(p, q, L, core=0.35, halo=0.012, cs=1.1, hs=1.4) for p, q, L in
                                    (((4.5, 17.5), (23.5, 4.5), 0.8), ((16, 19), (24, 13.5), 0.05), ((3, 9), (11, 3.5), 0.05))), 0.9, (0.5, 1.5)[i])),
    "s-core": two(lambda i: meteor(core=0.6, halo=0.03, cs=(0.45, 2.4)[i])),
    "s-halo": two(lambda i: meteor(core=0.25, halo=0.30, hs=(0.8, 6.5)[i])),
}


def srgb(v):
    v = np.clip(v, 0, 1)
    return np.where(v <= 0.0031308, 12.92 * v, 1.055 * v ** (1 / 2.4) - 0.055)


def tile(v):
    im = Image.fromarray((255 * srgb(1 - (1 - np.clip(v, 0, 1)) * (1 - SKY)) + 0.5).astype(np.uint8)).convert("RGBA")
    m = Image.new("L", im.size, 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, im.width - 1, im.height - 1), 3 * K, fill=255)
    im.putalpha(m)
    return im


if __name__ == "__main__":
    done = {}
    for name, (a, b) in PICTURES.items():
        im = Image.new("RGBA", ((2 * TW + GAP) * K, TH * K), (0, 0, 0, 0))
        im.paste(tile(a), (0, 0))
        im.paste(tile(b), ((TW + GAP) * K, 0))
        im.save(OUT / f"s_{name}.png", optimize=True)
        done[name] = im
    if len(sys.argv) > 1:
        s = Image.new("RGB", (3 * 400, -(-len(done) // 3) * 175), (23, 26, 31))
        for i, (n, im) in enumerate(done.items()):
            big = im.resize((im.width * 2, im.height * 2), Image.LANCZOS)
            s.paste(big, (10 + i % 3 * 400, 10 + i // 3 * 175), big)
            ImageDraw.Draw(s).text((10 + i % 3 * 400, 146 + i // 3 * 175), n, fill="white")
        s.save(sys.argv[1])
    print(len(done), "pictures", sum((OUT / f"s_{n}.png").stat().st_size for n in done) // 1024, "kB")
