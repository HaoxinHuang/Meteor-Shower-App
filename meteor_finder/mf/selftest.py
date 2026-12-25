"""Synthetic test: make 9 star-field frames with known objects, run the search, check the labels.

Frame k (k = 0..8), taken every 10 s, 8 s exposure, 2400 x 1600 px; the star field moves
0.8 px per frame.  Objects:
  frame 4      a meteor (rises and fades)                      -> label "meteor", copied
  frames 2-5   a satellite on a straight track at constant speed -> "moving" or "moving (faint)"
  frame 6      an aircraft: steady light with red and white flashes every 30 px -> "blinking lights"
  frame 8      bright sky                                       -> sky "twilight or bright sky"
Pass = all four come out as expected.
"""
import argparse
import csv
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage as ndi

W, H = 2400, 1600


def to_jpeg(lin, path, when, t_exp=8.0, iso=3200):
    v = np.clip(lin, 0, 1)
    s = np.where(v <= 0.0031308, v * 12.92, 1.055 * np.power(v, 1 / 2.4) - 0.055)
    im = Image.fromarray(np.round(s * 255).astype(np.uint8))
    ex = Image.Exif()
    ex[0x0110] = "synthetic"
    ex[0x9003] = when.strftime("%Y:%m:%d %H:%M:%S")          # DateTimeOriginal
    ex[0x829A] = t_exp                                         # ExposureTime
    ex[0x8827] = iso                                           # ISO
    ex[0x829D] = 2.8                                           # FNumber
    im.save(path, quality=95, exif=ex)


def line(img, p0, p1, rgb, width=1.0, prof=None):
    """Add a line of light; prof(s) with s in 0..1 sets the brightness along it."""
    p0, p1 = np.array(p0, float), np.array(p1, float)
    n = int(np.hypot(*(p1 - p0)) * 2) + 1
    acc = np.zeros(img.shape[:2], np.float32)
    for s in np.linspace(0, 1, n):
        x, y = p0 + s * (p1 - p0)
        xi, yi = int(round(x)), int(round(y))
        if 0 <= xi < W and 0 <= yi < H:
            acc[yi, xi] += (prof(s) if prof else 1.0) / 2
    acc = ndi.gaussian_filter(acc, width)
    img += acc[..., None] * np.array(rgb, np.float32)[None, None, :] / acc.max() * (acc.max() > 0) * 2.5 * width


def make(folder):
    rng = np.random.default_rng(7)
    n = 3500
    sx, sy = rng.uniform(-50, W + 50, n), rng.uniform(-50, H + 50, n)
    flux = 0.02 * rng.pareto(1.5, n) + 0.004
    col = np.c_[1 + 0.2 * rng.standard_normal(n), np.ones(n), 1 + 0.2 * rng.standard_normal(n)].clip(0.6, 1.4)
    t0 = datetime(2026, 12, 13, 2, 0, 0)
    for k in range(9):
        img = np.zeros((H, W, 3), np.float32)
        x, y = sx + 0.8 * k, sy
        ok = (x >= 0) & (x < W - 1) & (y >= 0) & (y < H - 1)
        star = np.zeros((H, W, 3), np.float32)
        np.add.at(star, (y[ok].astype(int), x[ok].astype(int)), flux[ok, None] * col[ok])
        img += ndi.gaussian_filter(star, (1.1, 1.1, 0)) * 2 * np.pi * 1.1 ** 2 / 2
        img += 0.012 if k < 8 else 0.12
        img += rng.normal(0, 0.0025, img.shape).astype(np.float32)
        if k == 4:   # meteor
            line(img, (600, 300), (900, 520), (0.30, 0.32, 0.30), 0.9, lambda s: np.sin(np.pi * s) ** 0.7)
        if 2 <= k <= 5:   # satellite: 150 px per exposure, centre 187.5 px further each frame (10 s / 8 s)
            c = np.array([300.0, 1300.0]) + (k - 2) * 187.5 * np.array([0.8, -0.6])
            line(img, c - 75 * np.array([0.8, -0.6]), c + 75 * np.array([0.8, -0.6]), (0.05, 0.05, 0.05), 0.9)
        if k == 6:   # aircraft: steady light + flashes every 30 px, red and white in turn
            p0, p1 = np.array([1500.0, 1200.0]), np.array([1900.0, 1000.0])
            line(img, p0, p1, (0.02, 0.025, 0.02), 0.9)
            L = np.hypot(*(p1 - p0))
            u = (p1 - p0) / L
            for m, s in enumerate(np.arange(15, L - 10, 30)):
                c = p0 + s * u
                rgb = (0.35, 0.04, 0.04) if m % 2 else (0.3, 0.3, 0.3)
                line(img, c - 3 * u, c + 3 * u, rgb, 0.9)
        to_jpeg(img, folder / f"SYN{k:04d}.JPG", t0 + timedelta(seconds=10 * k))


def main(here):
    from find_meteors import run
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        src, out = tmp / "photos", tmp / "result"
        src.mkdir()
        make(src)
        run(argparse.Namespace(input=str(src), output=str(out), start=None, end=None, workers=2, max_sky=40.0,
                               min_star_share=0.10, no_subfolders=False, no_raw=False, no_best_copy=False,
                               copy_to=None, no_copy=False))
        st = list(csv.DictReader(open(out / "streaks.csv", encoding="utf-8")))
        fr = {r["file"]: r for r in csv.DictReader(open(out / "frames.csv", encoding="utf-8"))}
        def lab(frame, x, y):
            c = [r for r in st if r["file"] == frame and abs((float(r["x0"]) + float(r["x1"])) / 2 - x) < 60
                 and abs((float(r["y0"]) + float(r["y1"])) / 2 - y) < 60]
            return c[0]["label"] if c else "not found"
        checks = [("meteor in frame 4", lab("SYN0004.JPG", 750, 410), {"meteor"}),
                  ("satellite in frame 3", lab("SYN0003.JPG", 300 + 187.5 * 0.8, 1300 - 187.5 * 0.6), {"moving", "moving (faint)"}),
                  ("aircraft in frame 6", lab("SYN0006.JPG", 1700, 1100), {"blinking lights"}),
                  ("bright sky in frame 8", fr["SYN0008.JPG"]["sky_state"], {"twilight or bright sky"}),
                  ("meteor frame copied", "yes" if (out / "meteor_frames" / "SYN0004.JPG").exists() else "no", {"yes"}),
                  ("only real meteors kept", str(sum(r["label"] == "meteor" for r in st)), {"1"})]
        ok = True
        print("\nself-test:")
        for name, got, want in checks:
            good = got in want
            ok &= good
            print(f"  {'PASS' if good else 'FAIL'}  {name}: {got}")
        print("self-test", "PASSED" if ok else "FAILED")
        return 0 if ok else 1
