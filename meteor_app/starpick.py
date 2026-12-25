"""Pick a star by hand: a reduced overview, full-resolution crops for a zoom window, and the centre of the star
nearest to a click.  Used by the page (step 6a, two clicked stars) and shared, read only, with the Photoshop add-in
(D:\\Photoshop_Addin), which may import it or serve the same three calls from its own engine.

Coordinates (all inputs and outputs): picture pixels of the full-size picture, x to the right, y down, and the
CENTRE of the top-left pixel at (0, 0), i.e. pixel [row i, column j] has its centre at (x, y) = (j, i), as numpy
indexing (the same frame as basemap and `compose_job.py base --stars`).  A tool whose origin is the top-left CORNER
of the picture (pixel j spans x in [j, j + 1)) gives x_here = x_there - 0.5, y_here = y_there - 0.5.

    thumb(path, width)             -> JPEG bytes, scale (thumb px per picture px), W, H
    crop(path, x, y, half, zoom)   -> JPEG bytes, (x0, y0); crop pixel u shows picture x = x0 + u / zoom - 0.5 + 0.5/zoom
    snap(path, x, y, r)            -> the star a click at (x, y) means: dict(x, y, flux, snr, fwhm, sigma, dist,
                                      ambiguous, n_near) or None
    candidates(path, x, y, r, n)   -> up to n stars within r px, brightest first (dicts as snap, without ambiguous)
    names_near(base_json, x, y, r) -> named stars that a solved map (compose/base.json) puts within r px of (x, y):
                                      dict(name, x, y, dist, ra_deg, dec_deg, v) nearest first (v: J2000 unit vector)

The picture (basemap.BaseFile: TIFF 8/16-bit, PNG, JPEG) is looked through once for its display stretch, which is kept for the
next calls: one picture only, keyed by (path, modification time, size).  A TIFF without compression stays on the disk and is
opened for each call (never held open, so that other programs can save it again); any other file is kept with its own
numbers.  The 8-bit display copy and the linear luminance are made for the part that is asked for: before, both were made and
kept for the whole picture, with 1.4 GB of memory on the way for 20 megapixels (about 30 GB for 20015 x 22218 px).
Importing this module loads only numpy; the picture readers and the solve code are imported at the first call.
The display stretch of thumb and crop is the same for the whole picture (5th and 99.8th percentile, gamma 0.7),
so a star looks equally bright in the overview and in the zoom window.

Star centre (snap): the brightest peak of the background-subtracted luminance, smoothed with a Gaussian of 1.2 px,
within r px of the click; then the centre of light in a Gaussian window that follows the star (adaptive moments):
    x <- x + 2 sum(w I (X - x)) / sum(w I),   w = exp(-|X - x|^2 / 2 s^2),   s <- clip(sigma_measured, 1, 6) px,
so soft, magnified stars (the top of a stitched panorama) are centred as well as sharp ones.
S/N = peak / (1.4826 MAD of the window's border), fwhm = 2.355 sigma, flux = sum within 3 sigma.
"""
import io
import json
import pickle
import threading
from pathlib import Path

import numpy as np

_LOCK = threading.Lock()
_CACHE = {}                       # one picture: key (path, mtime, size) -> its stretch, and its numbers if it is not on the disk
_MAPS = {}                        # one solved map: key (path, mtime) -> (BaseMap, names, W)
LUM = np.array([0.30, 0.50, 0.20], np.float32)


class _Part:
    """A picture that is made when a part of it is asked for: part[y0:y1, x0:x1]; shape (H, W, ...)."""

    def __init__(self, shape, make):
        self.shape, self.make = shape, make

    def __getitem__(self, at):
        (y0, y1, _), (x0, x1, _) = (k.indices(n) for k, n in zip(at, self.shape))
        return self.make(y0, max(y0, y1), x0, max(x0, x1))


def _stretched(a, lo, hi):
    return (np.clip((a - lo) / (hi - lo), 0, 1) ** 0.7 * 255 + 0.5).astype(np.uint8)


def _get(path):
    """disp (8-bit display copy) and lum (linear luminance, for the star centres) of the picture, as _Part; info."""
    import basemap
    import starfind
    p = Path(path)
    st = p.stat()
    key = (str(p.resolve()), st.st_mtime, st.st_size)
    with _LOCK:
        c = _CACHE.get(key)
        if c is not None:
            img = pickle.loads(c["img"]) if isinstance(c["img"], bytes) else c["img"]
        else:
            img = basemap.BaseFile(p)
            _CACHE.clear()                                         # keep only the last picture
            H, W = img.shape[:2]
            a = np.concatenate([np.clip(img.block(y, min(y + 1024, H), 0, W, 4), 0, 1).mean(-1) for y in range(0, H, 1024)])
            lo, hi = np.percentile(a, [5, 99.8])
            hi = max(hi, lo + 1e-6)
            # 8 or 16 bit: the stretched value of every number the file can hold
            tab = _stretched(np.arange(img.top + 1, dtype=np.uint16).astype(np.float32) / img.top, lo, hi) if img.whole else None
            # of a picture on the disk only its place in the file is kept: it is opened for each call and not held open
            c = _CACHE[key] = dict(img=pickle.dumps(img) if img.on_disk else img, lo=lo, hi=hi, tab=tab, thumbs={})

    def disp(*part):
        b, top = img.numbers(*part)
        b = c["tab"][b] if img.whole else _stretched(b, c["lo"], c["hi"])
        return np.repeat(b[..., None], 3, -1) if b.ndim == 2 else b

    def lum(*part):
        return starfind.light(*img.numbers(*part))[0]
    return dict(disp=_Part(img.shape, disp), lum=_Part(img.shape[:2], lum), info=img.info, thumbs=c["thumbs"])


def _jpeg(arr, quality=90):
    from PIL import Image
    bio = io.BytesIO()
    Image.fromarray(arr).save(bio, "JPEG", quality=quality)
    return bio.getvalue()


def thumb(path, width=2400):
    """The picture reduced to `width` px (area mean), display-stretched."""
    from concurrent.futures import ThreadPoolExecutor
    from PIL import Image
    c = _get(path)
    if width in c["thumbs"]:                                       # the page asks for it each time the star picker is opened
        return c["thumbs"][width]
    disp = c["disp"]
    H, W = disp.shape[:2]
    whole = np.empty((H, W, 3), np.uint8)

    def rows(y):
        whole[y:y + 256] = disp[y:y + 256, 0:W]
    with ThreadPoolExecutor(4) as ex:
        list(ex.map(rows, range(0, H, 256)))
    sc = min(1.0, width / W)
    im = Image.fromarray(whole).resize((max(1, int(W * sc)), max(1, int(H * sc))), Image.LANCZOS)
    bio = io.BytesIO()
    im.save(bio, "JPEG", quality=88)
    c["thumbs"][width] = bio.getvalue(), sc, W, H
    return c["thumbs"][width]


def crop(path, x, y, half=150, zoom=2):
    """A (2 half) x (2 half) px crop centred on (x, y), enlarged `zoom` times (pixels kept square, no smoothing,
    so the star's own pixels are seen); outside the picture is black.  Returns JPEG bytes and the crop's origin."""
    c = _get(path)
    H, W = c["disp"].shape[:2]
    half, zoom = int(np.clip(half, 8, 1200)), int(np.clip(zoom, 1, 16))
    x0, y0 = int(round(x)) - half, int(round(y)) - half
    out = np.zeros((2 * half, 2 * half, 3), np.uint8)
    xa, ya, xb, yb = max(x0, 0), max(y0, 0), min(x0 + 2 * half, W), min(y0 + 2 * half, H)
    if xb > xa and yb > ya:
        out[ya - y0:yb - y0, xa - x0:xb - x0] = c["disp"][ya:yb, xa:xb]
    if zoom > 1:
        out = np.repeat(np.repeat(out, zoom, 0), zoom, 1)
    return _jpeg(out), (x0, y0)


def _measure(lum, px, py, win=14):
    """Adaptive-moment centre of the star whose peak is at integer (px, py); None if too faint or at the edge."""
    H, W = lum.shape
    if not (win <= px < W - win and win <= py < H - win):
        return None
    st = lum[py - win:py + win + 1, px - win:px + win + 1].astype(np.float64)
    border = np.concatenate([st[0], st[-1], st[1:-1, 0], st[1:-1, -1]])
    bg = np.median(border)
    noise = 1.4826 * np.median(np.abs(border - bg)) + 1e-12
    st = st - bg
    yy, xx = np.mgrid[-win:win + 1, -win:win + 1].astype(float)
    cx, cy, s = 0.0, 0.0, 2.0
    for _ in range(25):
        w = np.exp(-((xx - cx) ** 2 + (yy - cy) ** 2) / (2 * s * s)) * np.clip(st, 0, None)
        tot = w.sum()
        if tot <= 0:
            return None
        dx = 2 * (w * (xx - cx)).sum() / tot
        dy = 2 * (w * (yy - cy)).sum() / tot
        cx, cy = cx + np.clip(dx, -1, 1), cy + np.clip(dy, -1, 1)
        m2 = (w * ((xx - cx) ** 2 + (yy - cy) ** 2)).sum() / tot     # windowed second moment
        # for a Gaussian star of width sigma in a window of width s: m2 = 2 sigma^2 s^2 / (sigma^2 + s^2)
        sig2 = m2 * s * s / max(2 * s * s - m2, 1e-6)
        s_new = float(np.clip(np.sqrt(max(sig2, 0.25)), 1.0, 6.0))
        if abs(dx) < 1e-3 and abs(dy) < 1e-3 and abs(s_new - s) < 1e-3:
            break
        s = s_new
    if abs(cx) > win - 3 or abs(cy) > win - 3:
        return None
    r2 = (xx - cx) ** 2 + (yy - cy) ** 2
    flux = float(st[r2 <= (3 * s) ** 2].sum())
    peak = float(st[win, win])
    return dict(x=float(px + cx), y=float(py + cy), flux=flux, snr=float(peak / noise), sigma=s, fwhm=2.355 * s)


def _peaks(lum, x, y, r):
    from scipy import ndimage as ndi
    H, W = lum.shape
    pad = int(r) + 20
    x0, y0 = max(int(x) - pad, 0), max(int(y) - pad, 0)
    x1, y1 = min(int(x) + pad + 1, W), min(int(y) + pad + 1, H)
    sub = ndi.gaussian_filter(lum[y0:y1, x0:x1].astype(np.float32), 1.2)
    mx = (sub == ndi.maximum_filter(sub, 5)) & (sub > np.median(sub))
    iy, ix = np.nonzero(mx)
    px, py = ix + x0, iy + y0
    k = np.hypot(px - x, py - y) <= r
    return px[k], py[k], sub[iy[k], ix[k]]


def candidates(path, x, y, r=40, n=5, min_snr=5.0):
    """Up to n stars within r px of (x, y), brightest (flux) first."""
    lum = _get(path)["lum"]
    px, py, v = _peaks(lum, x, y, r)
    out = []
    for j in np.argsort(-v)[:4 * n]:
        m = _measure(lum, int(px[j]), int(py[j]))
        if m and m["snr"] >= min_snr and not any(np.hypot(m["x"] - o["x"], m["y"] - o["y"]) < 2 for o in out):
            m["dist"] = float(np.hypot(m["x"] - x, m["y"] - y))
            out.append(m)
    return sorted(out, key=lambda m: -m["flux"])[:n]


def snap(path, x, y, r=12, min_snr=5.0):
    """The star a click means: of the stars within r px, the nearest one that is at least half as bright as the
    brightest there (so a click next to a bright star does not land on a faint neighbour).
    ambiguous: another star within r px is at least half as bright as the one taken (a click between two similar
    stars; zoom in and click again).  n_near: stars within r px (S/N >= min_snr)."""
    cs = candidates(path, x, y, r, n=8, min_snr=min_snr)
    if not cs:
        return None
    fmax = cs[0]["flux"]
    m = min((m for m in cs if m["flux"] >= 0.5 * fmax), key=lambda m: m["dist"])
    m["ambiguous"] = any(o is not m and o["flux"] >= 0.5 * m["flux"] for o in cs)
    m["n_near"] = len(cs)
    return m


def names_near(base_json, x, y, r=60.0):
    """Named stars that a solved map puts within r px of (x, y), nearest first, on trusted sky only.
    Each: dict(name, x, y, dist, ra_deg, dec_deg, v) with v the J2000 unit vector (RA/Dec in degrees, J2000)."""
    import basemap
    import skygeom
    p = Path(base_json)
    key = (str(p.resolve()), p.stat().st_mtime)
    with _LOCK:
        if key not in _MAPS:
            d = json.loads(p.read_text(encoding="utf-8"))
            if not d.get("map"):
                return []
            bm = basemap.BaseMap.from_dict(d["map"])
            NS = skygeom.named_stars()
            W = np.asarray(NS["W"], float)
            _MAPS.clear()
            _MAPS[key] = (bm.sky_to_pix(W), [str(n) for n in NS["names"]], W)
        q, names, W = _MAPS[key]
    dist = np.hypot(q[:, 0] - x, q[:, 1] - y)
    out = []
    for i in np.argsort(np.where(np.isfinite(dist), dist, np.inf)):
        if not np.isfinite(dist[i]) or dist[i] > r:
            break
        v = W[i]
        out.append(dict(name=names[i], x=float(q[i, 0]), y=float(q[i, 1]), dist=float(dist[i]),
                        ra_deg=float(np.degrees(np.arctan2(v[1], v[0])) % 360), dec_deg=float(np.degrees(np.arcsin(np.clip(v[2], -1, 1)))),
                        v=[float(t) for t in v]))
    return out
