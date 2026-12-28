"""Pictures for the check by eye.

strip:    frame before | frame | frame after, cut around one streak at the finder's working scale,
          the same crop size and stretch as the finder's contact sheets (about 4 trail lengths wide
          for short trails).  Two yellow ticks mark the ends of the streak beyond its ends in the middle
          tile; grey ticks mark the same place in the frames before and after.
overview: the whole frame, with a box around the cut-out.
zoomed:   the strip with a cut-out 2, 4, 8 ... times as wide (up to the whole frame) or as narrow, or around another place,
          for the zoom and the dragging of the review page.  Never written to a file; the strips themselves stay as they are.

Files are only read.  Pictures are written with a temporary name first, so a picture that is being
written by one process is never read half-done by another.
"""
import hashlib
import io
import math
import os
from collections import defaultdict
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from cameras import open_picture
from fileput import put
from mf import frames as fr

TILE = 400
OVERVIEW_W = 1600
ZOOM_TILE = 800                 # px; twice as fine as a strip: a thin trail must stay visible in a wide cut-out
ZOOM_LEAST = 25                 # working px; half width of the narrowest cut-out


def name(key, kind="strip"):
    return f"{kind}_{hashlib.sha1(key.encode('utf-8')).hexdigest()[:16]}.jpg"


def decoded(path, scale, shape, out=None):
    """The picture at the size at which the JPEG decoder gives it, as a PIL image in RGB; or, when that is the working size and `out` is
    given (rows, columns, 4), its pixels (red, green, blue, 255) in `out`, into which the decoder then writes without a further copy."""
    im = open_picture(path)
    if im.format == "JPEG" and scale > 1:
        im.draft("RGB", (im.width // scale, im.height // scale))
    h, w = shape
    if out is not None and im.format == "JPEG" and im.mode == "RGB" and im.size == (w, h):
        to = Image.frombuffer("RGBX", (w, h), out, "raw", "RGBX", 0, 1).im       # Pillow's view of the same memory
        im.im = to                                    # Pillow makes its own memory only when there is none
        im.load()
        if im.im is to:
            return out
    im.load()                                         # a damaged file: the error comes from here
    return im if im.mode == "RGB" else im.convert("RGB")


def resized(im, shape):
    """mf.frames.reduce_to for a PIL image: the same steps, without the way through an array."""
    h, w = shape
    if im.size != (w, h):
        k = max(1, int(round(im.width / w)))
        if k > 1:
            im = im.reduce(k)
        if im.size != (w, h):
            im = im.resize((w, h), Image.BILINEAR)
    return im


def load_rgb(path, scale, shape):
    """8-bit RGB at the finder's working scale: the first half of mf.frames.load, the same pixels.  Faster: a picture that is RGB already
    is not copied by convert, and it is resized before it is turned into an array, not after."""
    return np.asarray(resized(decoded(path, scale, shape), shape))


def geometry(c):
    """End points (working px), trail length, half width of the cut-out and its centre."""
    s = int(c["scale"])
    p0 = (np.array([float(c["x0"]), float(c["y0"])]) - (s - 1) / 2) / s
    p1 = (np.array([float(c["x1"]), float(c["y1"])]) - (s - 1) / 2) / s
    L = float(np.hypot(*(p1 - p0)))
    half = int(max(55, min(2.2 * L, L / 2 + 300)))          # as mf.review.sheet_rows
    return p0, p1, L, half, (p0 + p1) / 2


def stretched(c):
    """The cut-out c (8-bit RGB) as a picture with the stretch of the contact sheets: (c - sky) * 2.5 + sky * 1.5, cut to 0-255, sky =
    median of each colour.  The medians are read from the counts of the 256 values, and the formula is worked out for the 256 values
    only, in single precision as for the pixels before: the same result."""
    im = Image.fromarray(c)
    n = np.cumsum(np.reshape(im.histogram(), (3, 256)), 1)
    m = im.width * im.height
    sky = np.array([(np.searchsorted(q, (m - 1) // 2, "right") + np.searchsorted(q, m // 2, "right")) / 2 for q in n], np.float32)[:, None]
    v = np.arange(256, dtype=np.float32)[None, :]
    return im.point(np.clip((v - sky) * 2.5 + sky * 1.5, 0, 255).astype(np.uint8).ravel().tolist())


def corner(shape, cx, cy, half):
    """First column and row of a cut-out of 2 half x 2 half px around (cx, cy), moved into the picture."""
    H, W = shape
    return int(np.clip(cx - half, 0, max(W - 2 * half, 0))), int(np.clip(cy - half, 0, max(H - 2 * half, 0)))


def _cut(raw, cx, cy, half):
    x0, y0 = corner(raw.shape[:2], cx, cy, half)
    return stretched(raw[y0:y0 + 2 * half, x0:x0 + 2 * half, :3]), x0, y0


def _save(im, path, quality=90):
    path = Path(path)
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    im.save(tmp, "JPEG", quality=quality)
    try:
        put(tmp, path)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise


def render_strip(c, frames, out_path):
    """frames: the three pictures (before, frame, after) as arrays or None."""
    p0, p1, L, half, (cx, cy) = geometry(c)
    u = (p1 - p0) / max(L, 1e-9)
    strip = Image.new("RGB", (3 * TILE + 8, TILE), (18, 18, 18))
    for k, raw in enumerate(frames):
        if raw is None:
            continue
        cut, x0, y0 = _cut(raw, cx, cy, half)
        im = cut.resize((TILE, TILE), Image.LANCZOS)
        f = TILE / (2 * half)
        d = ImageDraw.Draw(im)
        for e, sgn in ((p0, -1), (p1, 1)):
            a = (e - [x0, y0] + sgn * u * 6) * f + sgn * u * 4
            b = (e - [x0, y0] + sgn * u * 6) * f + sgn * u * 22
            d.line([tuple(a), tuple(b)], fill=(255, 200, 0) if k == 1 else (120, 120, 120), width=2)
        strip.paste(im, (k * (TILE + 4), 0))
    _save(strip, out_path)
    return str(out_path)


def zoom_steps(c):
    """(steps in, steps out) of the zoom for a candidate; each step halves or doubles the cut-out.  The last step out shows the whole frame."""
    half = geometry(c)[3]
    whole = max(int(c["work_h"]), int(c["work_w"])) / 2
    return max(0, math.floor(math.log2(half / ZOOM_LEAST))), max(0, math.ceil(math.log2(whole / half)))


def _place(geo, shape, step, at=None):
    """The cut-out at a zoom step: first column, first row and half width, working px.  Its middle is the streak (geo: geometry(c)) or the
    working px `at`.  It stays inside the photo; one that is wider than the photo has the photo in its middle."""
    half0, (cx, cy) = geo[3:]
    H, W = shape
    half = min(int(round(half0 * 2.0 ** step)), max((max(H, W) + 1) // 2, half0))
    if at is None:
        x0, y0 = cx - half, cy - half
    else:
        x0, y0 = round(at[0] - half), round(at[1] - half)
    return tuple(int(min(max(q, 0), m - 2 * half)) if 2 * half <= m else -((2 * half - m) // 2) for q, m in ((x0, W), (y0, H))) + (half,)


def zoom_cuts(c):
    """The cut-out around the streak, (first column, first row, half width), at every zoom step from the narrowest to the widest.  The review
    page works out from it which place is under the mouse."""
    geo, (n_in, n_out) = geometry(c), zoom_steps(c)
    return [_place(geo, (int(c["work_h"]), int(c["work_w"])), step) for step in range(-n_in, n_out + 1)]


def zoom_frames(c):
    """The three pictures of a candidate, for render_zoomed."""
    s, shape = int(c["scale"]), (int(c["work_h"]), int(c["work_w"]))
    return [_load_or_none(p, s, shape) for p in (c.get("prev_path"), c["path"], c.get("next_path"))]


def render_zoomed(c, frames, step, at=None):
    """The strip as JPEG bytes with a cut-out 2^step times as wide (step < 0: narrower), around the streak or around the photo px `at`
    (x, y).  Same stretch, same ticks as render_strip.  A cut-out wider than the frame gets a dark margin, so that a pixel stays square."""
    p0, p1, L = (geo := geometry(c))[:3]
    n_in, n_out = zoom_steps(c)
    step = min(max(int(step), -n_in), n_out)
    s = int(c["scale"])
    x0, y0, half = _place(geo, (int(c["work_h"]), int(c["work_w"])), step, at and [(q - (s - 1) / 2) / s for q in at])
    u = (p1 - p0) / max(L, 1e-9)
    T, k0 = ZOOM_TILE, ZOOM_TILE / TILE
    gap = int(round(4 * k0))
    strip = Image.new("RGB", (3 * T + 2 * gap, T), (18, 18, 18))
    for k, raw in enumerate(frames):
        if raw is None:
            continue
        H, W = raw.shape[:2]
        a0, b0, a1, b1 = max(x0, 0), max(y0, 0), min(x0 + 2 * half, W), min(y0 + 2 * half, H)
        cut = stretched(raw[b0:b1, a0:a1, :3])
        if cut.size != (2 * half, 2 * half):
            im = Image.new("RGB", (2 * half, 2 * half), (18, 18, 18))
            im.paste(cut, (a0 - x0, b0 - y0))
            cut = im
        im = cut.resize((T, T), Image.LANCZOS)
        f = T / (2 * half)
        d = ImageDraw.Draw(im)
        for e, sgn in ((p0, -1), (p1, 1)):
            q = (e - [x0, y0] + sgn * u * 6) * f
            d.line([tuple(q + sgn * u * 4 * k0), tuple(q + sgn * u * 22 * k0)], fill=(255, 200, 0) if k == 1 else (120, 120, 120), width=int(2 * k0))
        strip.paste(im, (k * (T + gap), 0))
    out = io.BytesIO()
    strip.save(out, "JPEG", quality=88)
    return out.getvalue()


def render_overview(c, out_path):
    p0, p1, L, half, (cx, cy) = geometry(c)
    raw = load_rgb(c["path"], int(c["scale"]), (int(c["work_h"]), int(c["work_w"])))
    H, W = raw.shape[:2]
    k = min(1.0, OVERVIEW_W / W)
    im = Image.fromarray(raw).resize((int(W * k), int(H * k)), Image.BILINEAR)
    d = ImageDraw.Draw(im)
    x0 = float(np.clip(cx - half, 0, max(W - 2 * half, 0)))
    y0 = float(np.clip(cy - half, 0, max(H - 2 * half, 0)))
    d.rectangle([x0 * k, y0 * k, (x0 + 2 * half) * k, (y0 + 2 * half) * k], outline=(255, 200, 0), width=2)
    _save(im, out_path, quality=85)
    return str(out_path)


def _load_or_none(path, scale, shape):
    if not path:
        return None
    try:
        return load_rgb(path, scale, shape)
    except Exception:
        return None


def render_one(c, out_dir):
    s, shape = int(c["scale"]), (int(c["work_h"]), int(c["work_w"]))
    frames = [_load_or_none(p, s, shape) for p in (c.get("prev_path"), c["path"], c.get("next_path"))]
    return render_strip(c, frames, Path(out_dir) / name(c["key"]))


def render_frame_group(job):
    """All strips of the candidates in one frame: each of the three frames is read once."""
    cands, out_dir = job
    c = cands[0]
    s, shape = int(c["scale"]), (int(c["work_h"]), int(c["work_w"]))
    frames = [_load_or_none(p, s, shape) for p in (c.get("prev_path"), c["path"], c.get("next_path"))]
    n = 0
    for c in cands:
        try:
            render_strip(c, frames, Path(out_dir) / name(c["key"]))
            n += 1
        except Exception:
            pass
    return n


def frame_groups(cands, out_dir, redo=False):
    by = defaultdict(list)
    for c in cands:
        if redo or not (Path(out_dir) / name(c["key"])).exists():
            by[c["path"]].append(c)
    return [(v, str(out_dir)) for v in by.values()]
