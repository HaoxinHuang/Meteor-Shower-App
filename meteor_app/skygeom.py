"""Sky geometry for steps 2-6 of the meteor app.

Lens models (pixel <-> unit direction in the camera frame), star detection in linear RAW pictures, the two
star lists, a blind solve with an unknown lens, a lens fit over several frames, and the rotation of one frame.

Frames and symbols (docs/steps_2_6.md):
  pixel p = (x, y), x right, y down, pixel centres at integers; RAW picture = rawpy output with user_flip = 0.
  camera direction d: X right, Y down, Z along the optical axis;  theta = angle from Z.
  sky direction v: J2000 equatorial unit vector;  d = K v  (K: rotation sky -> camera, one per frame).
  lens:  r = f g(theta) (1 + k1 u + k2 u^2 + k3 u^3),  u = (g/2)^2,  plus decentring p1, p2 (as camera.py)
         g = 2 sin(theta/2) (equisolid fisheye), tan(theta) (rectilinear), theta (equidistant),
             2 tan(theta/2) (stereographic).  For equisolid this is exactly camera.Camera of Part A.
"""
import functools
import os
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

import sys
from pathlib import Path

import numpy as np
from scipy import ndimage as ndi
from scipy.optimize import least_squares
from scipy.spatial import cKDTree

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
for _p in (ROOT / "meteor_registration", ROOT / "meteor_search_card"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
from astrometry import load_bright_stars, vec_to_radec_deg                # noqa: E402
from camera import rotvec_to_matrix, kabsch                               # noqa: E402

DATA = HERE / "data"
LUM = np.array([0.30, 0.50, 0.20], np.float32)
OMEGA = 7.2921159e-5
FAMILIES = ("equisolid", "rectilinear", "equidistant", "stereographic")
THETA_MAX = dict(equisolid=np.radians(150), equidistant=np.radians(150), stereographic=np.radians(150),
                 rectilinear=np.radians(80))
STEP = np.array([100, 10, 10, .01, .01, .01, 1e-3, 1e-3])        # parameter scaling for the fits
# sensor width (mm) of the models met so far; others: full frame
SENSOR_W = {"E-M1MarkIII": 17.4, "EOS R6": 35.9, "ILCE-7CM2": 35.9, "ILCE-7RM5": 35.7, "ILCE-1M2": 35.9,
            "Z 8": 35.9, "Z 7_2": 35.9}


# ------------------------------------------------------------------------------------------------- lens
def g_of(family, th):
    if family == "equisolid":
        return 2 * np.sin(th / 2)
    if family == "rectilinear":
        return np.tan(th)
    if family == "equidistant":
        return th
    if family == "stereographic":
        return 2 * np.tan(th / 2)
    raise ValueError(family)


def _rho(family, th, k1, k2, k3):
    g = g_of(family, th)
    u = (g / 2) ** 2
    return g * (1 + u * (k1 + u * (k2 + u * k3)))


@functools.lru_cache(16)
def _rho_table(family, k1, k2, k3):
    """theta and rho(theta) up to the largest angle at which rho still grows.  Kept, because a fit makes hundreds of lenses with
    the same distortion terms."""
    th = np.linspace(0, THETA_MAX[family], 6001)
    r = _rho(family, th, k1, k2, k3)
    k = np.nonzero(np.diff(r) <= 0)[0]
    n = k[0] + 1 if len(k) else len(th)
    return th[:n], r[:n]


class Lens:
    NAMES = ("f", "cx", "cy", "k1", "k2", "k3", "p1", "p2")

    def __init__(self, family, p):
        self.family = family
        self.p = np.zeros(8)
        self.p[:len(p)] = np.asarray(p, float)

    def copy(self, p=None):
        return Lens(self.family, self.p if p is None else p)

    def to_dict(self):
        return dict(family=self.family, **{k: float(v) for k, v in zip(self.NAMES, self.p)})

    @classmethod
    def from_dict(cls, d):
        return cls(d["family"], [d[k] for k in cls.NAMES])

    def rho(self, th):
        return _rho(self.family, th, *self.p[3:6])

    def theta_max(self):
        """Largest angle at which the lens model is still one to one (rho still growing)."""
        return self._table()[0][-1]

    def _table(self):
        return _rho_table(self.family, *map(float, self.p[3:6]))

    def project(self, d):
        """Unit directions (..., 3) -> pixels (..., 2); NaN behind the lens or beyond its range."""
        return self.scaled(*self.plane(*self.polar(d)))

    # project() in three steps, so that a fit (class Seen) can keep what does not change
    @staticmethod
    def polar(d):
        """Step 1, depends on the directions only."""
        d = np.asarray(d, float)
        return d, np.arccos(np.clip(d[..., 2], -1, 1)), np.maximum(np.hypot(d[..., 0], d[..., 1]), 1e-12)

    def plane(self, d, th, h):
        """Step 2, depends on the distortion terms, not on focal length and centre: x, y in units of f, mask of the good ones."""
        p1, p2 = self.p[6:8]
        ok = th < self.theta_max()
        rho = self.rho(np.where(ok, th, 0))
        x, y = rho * d[..., 0] / h, rho * d[..., 1] / h
        r2 = x * x + y * y
        dx = 2 * p1 * x * y + p2 * (r2 + 2 * x * x)
        dy = p1 * (r2 + 2 * y * y) + 2 * p2 * x * y
        return x + dx, y + dy, ok

    def scaled(self, x, y, ok):
        """Step 3."""
        f, cx, cy = self.p[:3]
        out = np.stack([cx + f * x, cy + f * y], -1)
        out[~ok] = np.nan
        return out

    def unproject(self, p):
        """Pixels (..., 2) -> unit directions (..., 3)."""
        p = np.asarray(p, float)
        f, cx, cy = self.p[:3]
        p1, p2 = self.p[6:8]
        X, Y = (p[..., 0] - cx) / f, (p[..., 1] - cy) / f
        x, y = X, Y
        for _ in range(5):
            r2 = x * x + y * y
            x, y = (X - 2 * p1 * x * y - p2 * (r2 + 2 * x * x), Y - p1 * (r2 + 2 * y * y) - 2 * p2 * x * y)
        rho = np.hypot(x, y)
        tt, rr = self._table()
        th = np.interp(rho, rr, tt)
        for _ in range(2):                                   # Newton polish
            e = 1e-6
            der = (self.rho(th + e) - self.rho(th - e)) / (2 * e)
            th = np.clip(th - (self.rho(th) - rho) / np.maximum(der, 1e-9), 0, tt[-1])
        h = np.maximum(rho, 1e-12)
        st = np.sin(th)
        return np.stack([st * x / h, st * y / h, np.cos(th)], -1)

    def px_per_rad(self, th=0.0):
        """Radial image scale (px per rad) at angle theta from the axis."""
        e = 1e-5
        return float(self.p[0] * (self.rho(th + e) - self.rho(max(th - e, 0))) / (th + e - max(th - e, 0)))


class Seen:
    """Stars v (list) seen at the pixels P in one frame of a fit: residuals of a lens L and rotation K.

    A least-squares fit asks for them again and again with one parameter changed.  What the parameter does not touch is kept:
    f, cx, cy need no new angles and no new distortion, k1-p2 no new angles.  Same formulas, same bits as L.project(v @ K.T) - P."""

    def __init__(self, v, P):
        self.v, self.P, self.rot, self.dist = v, P, None, None

    def residuals(self, L, K):
        rot, dist = K.tobytes(), L.p[3:].tobytes()
        if rot != self.rot:
            self.rot, self.angles, self.dist = rot, L.polar(self.v @ K.T), None
        if dist != self.dist:
            self.dist, self.xy = dist, L.plane(*self.angles)
        return L.scaled(*self.xy) - self.P


def ideal_lens(family, f_px, shape):
    h, w = shape[:2]
    return Lens(family, [f_px, (w - 1) / 2, (h - 1) / 2])


def f_guess(model, focal_mm, width_px):
    """Focal length in px from the EXIF focal length and the sensor width; None when the EXIF has none."""
    try:
        fm = float(focal_mm)
    except (TypeError, ValueError):
        return None
    if not fm > 0:
        return None
    return fm / (SENSOR_W.get(model, 35.9) / width_px)


# ------------------------------------------------------------------------------------------- RAW and stars
class Light:
    """A linear picture kept as the RAW decoder gives it (16-bit whole numbers a) and turned into float32 (a x scale) only where it is
    needed: the star search takes it in strips, a meteor takes the box around itself.  The numbers are the same as in
    a.astype(float32) * scale for the whole picture, which costs 540 MB more for 45 megapixels.  scale may also be a table with the
    light of every value (JPEG and TIFF pictures: the sRGB curve); None: a is float32 already."""

    def __init__(self, a, scale=None):
        self.a, self.scale, self.shape = a, scale, a.shape
        self._box = None                                      # (x0, y0, x1, y1, picture) of the last window

    def part(self, rows, cols, *ch):
        v = self.a[(rows, cols, *ch)]
        if self.scale is None:
            return v
        if np.ndim(self.scale):
            return self.scale.take(v)
        v = v.astype(np.float32)
        v *= self.scale
        return v

    def window(self, p, margin=0):
        """float32 picture that holds the pixels around all finite points p (..., 2), and its corner x0, y0.  One box serves
        all steps of a meteor: it is made again only when a point lies outside it."""
        h, w = self.shape[:2]
        x, y = p[..., 0], p[..., 1]
        ok = np.isfinite(x) & np.isfinite(y)
        lo = lambda v, n: int(np.clip(np.floor(v[ok].min()), 0, n - 1)) if ok.any() else 0
        hi = lambda v, n: int(np.clip(np.floor(v[ok].max()) + 1, 0, n - 1)) if ok.any() else 0
        x0, y0, x1, y1 = lo(x, w), lo(y, h), hi(x, w), hi(y, h)
        b = self._box
        if b is None or x0 < b[0] or y0 < b[1] or x1 > b[2] or y1 > b[3]:
            if b is not None and (x0 - margin <= b[2] and b[0] <= x1 + margin and y0 - margin <= b[3] and b[1] <= y1 + margin):
                x0, y0, x1, y1 = min(x0, b[0]), min(y0, b[1]), max(x1, b[2]), max(y1, b[3])      # the same meteor: keep what is there
            x0, y0, x1, y1 = max(x0 - margin, 0), max(y0 - margin, 0), min(x1 + margin, w - 1), min(y1 + margin, h - 1)
            b = self._box = (x0, y0, x1, y1, self.part(slice(y0, y1 + 1), slice(x0, x1 + 1)))
        return b[4], b[0], b[1]


def load_light(path, bright=0.5):
    """Linear RGB of a RAW file (camera white balance, sRGB primaries), sensor orientation, as Light.
    1.0 = the sensor's white level before white balance; values above 1 are kept (bright = 0.5 avoids clipping)."""
    import rawpy
    with rawpy.imread(str(path)) as r:
        a = r.postprocess(gamma=(1, 1), no_auto_bright=True, output_bps=16, user_flip=0, use_camera_wb=True,
                          bright=bright)
    return Light(a, np.float32(1 / (65535 * bright)))


def load_raw(path, bright=0.5):
    """load_light as one float32 picture."""
    L = load_light(path, bright)
    return L.part(slice(None), slice(None))


def bin2(lin):
    h, w = lin.shape[0] // 2 * 2, lin.shape[1] // 2 * 2
    return lin[:h, :w].reshape(h // 2, 2, w // 2, 2, -1).mean((1, 3))


def binned_planes(lin, rows=16):
    """Luminance and red of bin2(lin): bin2(lin) @ LUM and bin2(lin)[..., 0], float32, without the full-size float32 picture.
    In strips of 16 rows, which stay in the processor's cache; the four pixels are added in the order numpy's mean adds them,
    so every bit is the same.  5-10 times faster."""
    L = lin if isinstance(lin, Light) else Light(lin)
    h, w = L.shape[0] // 2, L.shape[1] // 2
    lum, red = np.empty((h, w), np.float32), np.empty((h, w), np.float32)
    rgb = np.empty((rows // 2, w, 3), np.float32)
    for y in range(0, h, rows // 2):
        n = min(rows // 2, h - y)
        for k in range(3):
            q = [L.part(slice(2 * y + i, 2 * (y + n), 2), slice(j, 2 * w, 2), k) for i in (0, 1) for j in (0, 1)]
            v = q[0] + q[1]
            v += q[2]
            v += q[3]
            v /= 4
            rgb[:n, :, k] = v
        lum[y:y + n] = rgb[:n] @ LUM
        red[y:y + n] = rgb[:n, :, 0]
    return lum, red


CELL = 32           # px, side of the cells of stars.background


def _cell_median(cells):
    """np.median(cells, axis=2) for an even number of values; sorts them in place (numpy's sort is 3 times faster than its median)."""
    cells.sort(axis=2)
    n = cells.shape[2] // 2
    return (cells[..., n - 1] + cells[..., n]) / 2


def cell_maps(img, noise=False):
    """The coarse map of stars.background, one number per cell of 32 x 32 px: the background, or with noise=True the noise."""
    h, w = img.shape
    ny, nx = h // CELL, w // CELL
    cells = img[:ny * CELL, :nx * CELL].reshape(ny, CELL, nx, CELL).swapaxes(1, 2).reshape(ny, nx, -1)
    if np.may_share_memory(cells, img):                       # a picture 32 px wide: no copy was made, and the cells are sorted in place
        cells = cells.copy()
    m = _cell_median(cells)
    if noise:
        cells -= m[..., None]
        m = 1.4826 * _cell_median(np.abs(cells, out=cells))
    return ndi.median_filter(m, 3)


def cell_rows(grid, h, w):
    """The coarse map brought to full size, in strips: yields (first row, float32 strip).

    Replaces ndi.map_coordinates(grid, order=1, mode="nearest") of stars.background.  Every cell has the same 32 weights
    (k + 1/2) / 32, so a strip is a matrix product.  The weights are multiples of 1/64 and the grid is float32: all products and sums
    are exact in double precision, whatever their order, so the result has the same bits.  10-15 times faster."""
    ny, nx = grid.shape
    g = grid.astype(np.float64)
    u = (np.arange(CELL) + 0.5) / CELL
    U = np.stack([1 - u, u])
    half, n = CELL // 2, CELL * (nx - 1)

    def strip(R):
        o = np.empty((len(R), w), np.float32)
        o[:, :half], o[:, half + n:] = R[:, :1], R[:, -1:]
        o[:, half:half + n] = (np.stack([R[:, :-1], R[:, 1:]], -1).reshape(-1, 2) @ U).reshape(len(R), n)
        return o
    yield 0, np.repeat(strip(g[:1]), half, 0)
    for j in range(ny - 1):
        yield half + CELL * j, strip(U.T @ g[j:j + 2])
    y = half + CELL * (ny - 1)
    for y in range(y, h, CELL):
        yield y, np.repeat(strip(g[-1:]), min(CELL, h - y), 0)


def _sum121(a):
    """Sum over the first axis of (121, n), added in the order numpy uses for 121 numbers in a row: the same bits as a sum over
    the 11 x 11 px of each star."""
    r = np.add.reduce(a[:120].reshape(15, 8, -1), axis=0)
    return ((r[0] + r[1]) + (r[2] + r[3])) + ((r[4] + r[5]) + (r[6] + r[7])) + a[120]


def _measure_stars(res, red, ix, iy, window, R=5, rounds=15, block=128, least=1e-12):
    """Place (stars.centroid on the red picture), flux and shape of the stars at the peaks ix, iy.
    The same formulas in the same order as stars.centroid and detect_linear had for all stars at once; here 128 stars at a time
    (they stay in the cache), with the pixels as first axis: the same bits, 3-4 times faster."""
    n, k = len(ix), 2 * R + 1
    dy, dx = np.repeat(np.arange(-R, R + 1), k)[:, None], np.tile(np.arange(-R, R + 1), k)[:, None]
    near = np.hypot(dx, dy) <= 4.5
    x0, y0, elong, flux = ix.astype(float), iy.astype(float), np.empty(n), np.empty(n)
    for a in range(0, n, block):
        s = slice(a, a + block)
        xx, yy = np.clip(ix[s] + dx, 0, res.shape[1] - 1), np.clip(iy[s] + dy, 0, res.shape[0] - 1)
        stamp, total = red[yy, xx].astype(np.float64), res[yy, xx].astype(np.float64)
        flux[s] = _sum121(np.where(near, total, 0))
        xx, yy = xx.astype(float), yy.astype(float)

        def weights(x, y):
            wx, wy = xx - x, yy - y
            w = np.exp(-(wx ** 2 + wy ** 2) / (2 * window ** 2))
            w *= stamp
            return w, wx, wy
        x, y = x0[s], y0[s]
        for _ in range(rounds):
            w, wx, wy = weights(x, y)
            tot = np.maximum(_sum121(w), 1e-9)
            x = x + np.clip(2 * _sum121(np.multiply(w, wx, out=wx)) / tot, -0.5, 0.5)
            y = y + np.clip(2 * _sum121(np.multiply(w, wy, out=wy)) / tot, -0.5, 0.5)
        w, wx, wy = weights(x, y)
        tot = np.maximum(_sum121(w), least)
        mxx, myy, mxy = _sum121(w * wx * wx) / tot, _sum121(w * wy * wy) / tot, _sum121(w * wx * wy) / tot
        tr, dd = mxx + myy, np.sqrt(np.maximum(((mxx - myy) / 2) ** 2 + mxy ** 2, 0))
        elong[s] = np.sqrt(np.maximum(tr / 2 + dd, 1e-6) / np.maximum(tr / 2 - dd, 1e-2))
        x0[s], y0[s] = x, y
    return x0, y0, flux, elong


def _peaks(s, threshold, edge, r=3):
    """Pixels of s above the threshold that are the largest of their 7 x 7 px, at least edge px from the border, row by row.
    Replaces s == ndi.maximum_filter(s, 7): only the few pixels above the threshold are compared with their neighbours, first with
    the nearest ones, which already rule out most."""
    h, w = s.shape
    e = max(edge, r)
    if h <= 2 * e or w <= 2 * e:
        return np.zeros(0, int), np.zeros(0, int)
    iy, ix = np.nonzero(s[e:h - e, e:w - e] > threshold)
    at = (iy + e) * w + ix + e
    f = s.ravel()
    v = f[at]
    for _, dy, dx in sorted((dy * dy + dx * dx, dy, dx) for dy in range(-r, r + 1) for dx in range(-r, r + 1) if dy or dx):
        k = v >= f[at + dy * w + dx]
        at, v = at[k], v[k]
    return at // w, at % w


def _detect(lum, red, sigma_psf, threshold, window, edge, floor=1e-9, least=1e-12):
    """detect_linear from luminance and red (both are changed).  See there."""
    h, w = lum.shape
    res = lum
    for y, b in cell_rows(cell_maps(lum), h, w):
        res[y:y + len(b)] -= b
    s = ndi.gaussian_filter(res, sigma_psf)
    for y, b in cell_rows(cell_maps(s, noise=True), h, w):
        s[y:y + len(b)] /= np.maximum(b, floor, out=b)
    iy, ix = _peaks(s, threshold, edge)
    for y, b in cell_rows(cell_maps(red), h, w):
        red[y:y + len(b)] -= b
    x0, y0, flux, elong = _measure_stars(res, red, ix, iy, window, least=least)
    ok = (np.hypot(x0 - ix, y0 - iy) < 1.6) & (flux > 0)
    out = dict(x=x0, y=y0, flux=flux, snr=s[iy, ix].astype(float), elong=elong)
    out = {k: v[ok] for k, v in out.items()}
    order = np.argsort(-out["flux"])
    return {k: v[order] for k, v in out.items()}


def detect_linear(lin, sigma_psf=1.2, threshold=6.0, window=1.4, edge=8):
    """Stars of a linear RGB picture: x, y (px), flux (sum of luminance above the background within 4.5 px),
    snr, elong; brightest first.  As stars.detect of Part A, without the sRGB -> linear step.
    Since version 1.2 without what is not used (the noise map of the raw luminance, the background of the filtered picture, ...)
    and with faster forms of each step, all with the same bits: cell_maps, cell_rows, _peaks, _measure_stars."""
    return _detect(lin @ LUM, lin[..., 0].copy(), sigma_psf, threshold, window, edge)


def detect_srgb(a, rows=16):
    """stars.detect(a / 255) of an 8-bit picture a (h, w, 3), the same bits, in a fifth of its memory (1.1 for 50 megapixels: 5.1 GB)."""
    from stars import srgb_to_linear
    L = Light(a, srgb_to_linear(np.arange(256, dtype=np.float32) / 255))
    lum = np.empty(a.shape[:2], np.float32)
    for y in range(0, len(a), rows):
        lum[y:y + rows] = L.part(slice(y, y + rows), slice(None)) @ LUM
    return _detect(lum, L.part(slice(None), slice(None), 0), 1.2, 6.0, 1.4, 8, floor=1e-7, least=1e-9)


def raw_stars(lin, snr_min=7.0):
    """Stars of a full-size linear RAW picture (array or Light), found on the 2 x 2 binned picture (4 times faster);
    positions in full-size pixels: x_full = 2 x_bin + 0.5.  Flux in full-size units (4 x the binned mean)."""
    s = _detect(*binned_planes(lin), 1.2, 6.0, 1.4, 8)                # (6, not snr_min: two stars of equal flux keep their order)
    k = s["snr"] > snr_min
    return dict(P=2 * np.c_[s["x"], s["y"]][k] + 0.5, flux=4 * s["flux"][k], snr=s["snr"][k], elong=s["elong"][k])


# ---------------------------------------------------------------------------------------------- star lists
_NAMED = None


def named_stars():
    """The typed list of about 180 named bright stars (meteor_registration + meteor_search_card)."""
    global _NAMED
    if _NAMED is None:
        n1, w1 = load_bright_stars(ROOT / "meteor_registration" / "bright_stars.csv")
        n2, w2 = load_bright_stars(ROOT / "meteor_search_card" / "bright_stars_winter.csv")
        names, W = np.r_[n1, n2], np.r_[w1, w2]
        sides, corners = triangles(W, 3, 60)
        _NAMED = dict(names=names, W=W, sides=sides, corners=corners, tree=cKDTree(sides))
    return _NAMED


def dense_stars(path=None):
    """The dense star list made from the Olympus all-sky frames (refstars.py): v (N, 3), brightness L (N,)."""
    z = np.load(path or DATA / "refstars.npz")
    return z["v"], z["L"]


# ----------------------------------------------------------------------------------------------- matching
def mutual_match(q, P, radius):
    """Pairs (m, i): predicted q[m] and detected P[i] are each other's nearest neighbour within radius."""
    ok = np.isfinite(q).all(1)
    idx = np.nonzero(ok)[0]
    if len(idx) == 0 or len(P) == 0:
        return np.zeros(0, int), np.zeros(0, int)
    d, j = cKDTree(q[idx]).query(P, distance_upper_bound=radius)
    i = np.nonzero(np.isfinite(d))[0]
    m = idx[j[i]]
    back = cKDTree(P).query(q[m])[1]
    keep = back == i
    return m[keep], i[keep]


def visible(lens, K, V, shape, margin=0):
    """Projected list stars and a mask of those in front of the lens and inside the picture."""
    q = lens.project(V @ K.T)
    h, w = shape[:2]
    ok = np.isfinite(q).all(1) & (q[:, 0] > -margin) & (q[:, 0] < w - 1 + margin) & (q[:, 1] > -margin) & (q[:, 1] < h - 1 + margin)
    return q, ok


# ------------------------------------------------------------------------------------------------ blind solve
@functools.lru_cache(1)
def _triples(n):
    """All i < j < k below n, in the order of itertools.combinations."""
    i, j, k = np.ogrid[:n, :n, :n]
    return np.nonzero((i < j) & (j < k))


def triangles(v, smin, smax):
    """astrometry._triangles (same triangles, same order, same bits), but only the triangles that pass are sorted, and the list of
    all triples of n stars is made once.  6 times faster."""
    g = np.degrees(np.arccos(np.clip(v @ v.T, -1, 1)))
    i, j, k = _triples(len(v))
    a, b, c = g[j, k], g[i, k], g[i, j]                       # side opposite to each corner
    p, q = np.minimum(a, b), np.maximum(a, b)
    s0, s1, s2 = np.minimum(p, c), np.maximum(p, np.minimum(q, c)), np.maximum(q, c)
    ok = np.nonzero((s0 > smin) & (s2 < smax) & (s1 - s0 > 1) & (s2 - s1 > 1))[0]
    order = np.argsort(np.c_[a[ok], b[ok], c[ok]], 1)
    return np.c_[s0[ok], s1[ok], s2[ok]], np.take_along_axis(np.c_[i[ok], j[ok], k[ok]], order, 1)


def count_votes(R, W, T, r, block=128, c=128):
    """For every rotation R[m]: how many of the directions R[m] W[k] lie within chord r of one of the directions T.

    Replaces a tree query for all m x k directions (10 times faster).  A square table over the x, y of the directions (cells of
    1/128) names the star of T that can be near; stars whose cells overlap go into further tables.  Most directions fall into empty
    cells; for the others the distance to the named star is computed and compared with r, as in the tree."""
    g, tabs = 2 * c + 3, []
    some = np.zeros((g, g), bool)
    lo = np.clip(np.floor((T[:, :2] - r) * c - 1e-6).astype(int) + c + 1, 0, g - 1)
    hi = np.clip(np.floor((T[:, :2] + r) * c + 1e-6).astype(int) + c + 2, 0, g)
    for t in range(len(T)):
        box = slice(lo[t, 1], hi[t, 1]), slice(lo[t, 0], hi[t, 0])
        tab = next((q for q in tabs if (q[box] < 0).all()), None)
        if tab is None:
            tab = np.full((g, g), -1, np.int16)
            tabs.append(tab)
        tab[box] = t
        some[box] = True
    tabs, some, out = [q.ravel() for q in tabs], some.ravel(), np.empty(len(R), int)
    for s in range(0, len(R), block):
        q = (R[s:s + block] @ W.T).transpose(1, 0, 2)
        n = q.shape[1]
        q = q.reshape(3, -1)
        at = (q[1] * c + (c + 1)).astype(np.int32) * g + (q[0] * c + (c + 1)).astype(np.int32)
        w = np.nonzero(some.take(at))[0]
        at, (x, y, z) = at.take(w), q.take(w, 1)
        hit = np.zeros(len(w), bool)
        for tab in tabs:
            t = T.take(tab.take(at), 0)                       # (-1, no star here: compared with the last one, which is as true)
            hit |= (x - t[:, 0]) ** 2 + (y - t[:, 1]) ** 2 + (z - t[:, 2]) ** 2 < r * r
        out[s:s + block] = np.bincount(w[hit] // len(W), minlength=n)
    return out


def blind(P, shape, lenses, n_img=60, tol_side=0.3, tol_fit=0.2, tol_vote=0.5, n_vote=150):
    """Orientation of a picture with no starting guess, for each trial lens; the best trial wins.

    For a trial lens the brightest n_img stars become directions; triangles of three of them are compared with the
    triangles of the named bright stars (sides 3-60 deg); every pair of triangles with equal sides (within tol_side
    deg) proposes a rotation K; each K is scored by how many named stars fall within tol_vote deg of one of the
    brightest n_vote picture stars.  Returns dict(lens, K, votes, runner_up, trials)."""
    S = named_stars()
    W = S["W"]
    best, trials = None, []
    for lens in lenses:
        v = lens.unproject(P[:n_img])
        sa, ia = triangles(v, 3, 60)
        if len(sa) == 0:
            continue
        # the pairs of query_ball_point(sa, tol_side), as arrays instead of python lists, in the same order
        near = cKDTree(sa).sparse_distance_matrix(S["tree"], tol_side, output_type="ndarray")
        if len(near) == 0:
            trials.append((lens.family, float(lens.p[0]), 0))
            continue
        near = near[np.argsort(near["i"] * len(S["sides"]) + near["j"])]
        A, B = v[ia[near["i"]]], W[S["corners"][near["j"]]]
        ok = np.linalg.det(A) * np.linalg.det(B) > 0                      # same handedness
        A, B = A[ok], B[ok]
        R = kabsch(A, B)                                                  # A = R B
        err = np.sqrt(((A - np.einsum("mij,mkj->mki", R, B)) ** 2).sum((1, 2)) / 3)
        R = R[err < np.radians(tol_fit)]
        if len(R) == 0:
            trials.append((lens.family, float(lens.p[0]), 0))
            continue
        score = count_votes(R, W, lens.unproject(P[:n_vote]), np.radians(tol_vote))
        k = int(score.argmax())
        ang = np.degrees(np.arccos(np.clip((np.einsum("mij,ij->m", R, R[k]) - 1) / 2, -1, 1)))
        other = score[ang > 3]
        trials.append((lens.family, float(lens.p[0]), int(score[k])))
        if best is None or score[k] > best["votes"]:
            best = dict(lens=lens, K=R[k], votes=int(score[k]), runner_up=int(other.max()) if len(other) else 0)
    if best is None:
        return dict(lens=None, K=None, votes=0, runner_up=0, trials=trials)
    best["trials"] = trials
    return best


def best_blind(parts):
    """The result of blind() for a list of trial lenses, from its results for consecutive parts of the list (the parts can be worked
    on at the same time).  As in blind(), the first lens with the most votes wins."""
    trials, best = [t for b in parts for t in b["trials"]], None
    for b in parts:
        if b["K"] is not None and (best is None or b["votes"] > best["votes"]):
            best = b
    return dict(best, trials=trials) if best else dict(lens=None, K=None, votes=0, runner_up=0, trials=trials)


def lens_trials(model, focal_mm, shape, families=None, spread=0.15, step=1.02):
    """Trial lenses for the blind solve: focal length from the EXIF (within +-spread), else 8-135 mm."""
    w = shape[1]
    f0 = f_guess(model, focal_mm, w)
    if f0 is None:                                     # find_lens() covers +-6 per cent about each trial: wider steps are enough
        step = max(step, 1.04)
        fs = f_guess(model, 8, w) * step ** np.arange(0, int(np.log(135 / 8) / np.log(step)) + 1)
    else:
        fs = f0 * step ** np.arange(int(np.floor(np.log(1 - spread) / np.log(step))), int(np.ceil(np.log(1 + spread) / np.log(step))) + 1)
    fams = families or (("equisolid",) if (f0 is not None and model == "E-M1MarkIII") else ("rectilinear", "equisolid"))
    return [ideal_lens(fam, f, shape) for fam in fams for f in fs]


# --------------------------------------------------------------------------------------------- fits
def fit(frames, lens, V, schedule, shape, fit_lens=True, prior=None):
    """Shared lens + one rotation per frame, fitted to list stars V matched to the detected stars.

    frames: list of dict(P = detected stars brightest first, K = starting rotation).
    schedule: list of (search radius px, free lens parameters, number of detected stars searched[, zone]);
    zone: only the part of the picture within zone x half the diagonal from its middle.
    prior: optional (values, widths) of the eight lens parameters; a free parameter one width away from its value
    costs as much as one star that is 1 px off, so it only matters when a frame has few stars.
    Least squares on the pixel residuals, soft-L1 loss (robust to a few wrong pairs).
    Returns lens, rotations, per-frame (list index m, star index i), residuals."""
    lens = lens.copy()
    Ks = [fr["K"].copy() for fr in frames]
    pairs = []
    mid, half = np.array([(shape[1] - 1) / 2, (shape[0] - 1) / 2]), np.hypot(shape[1], shape[0]) / 2
    for radius, free, nst, *zone in schedule:
        free = np.array(list(free) if fit_lens else [], int)
        pairs = []
        for fr, K in zip(frames, Ks):
            q, ok = visible(lens, K, V, shape, margin=20)
            q = np.where(ok[:, None], q, np.nan)
            if zone:
                at = np.nonzero(np.hypot(*(fr["P"] - mid).T) < zone[0] * half)[0][:nst]
                m, i = mutual_match(q, fr["P"][at], radius)
                pairs.append((m, at[i]))
            else:
                pairs.append(mutual_match(q, fr["P"][:nst], radius))
        p0 = lens.p.copy()
        nf = len(free)
        seen = [Seen(V[m], fr["P"][i]) for fr, (m, i) in zip(frames, pairs)]

        def unpack(x):
            p = p0.copy()
            p[free] += x[:nf] * STEP[free]
            L = lens.copy(p)
            return L, [rotvec_to_matrix(x[nf + 3 * k: nf + 3 * k + 3] * .01) @ K for k, K in enumerate(Ks)]

        def res(x):
            L, R = unpack(x)
            out = [q.residuals(L, K).ravel() for q, K in zip(seen, R)]
            if prior is not None and nf:
                out.append(((L.p - prior[0]) / prior[1])[free])
            r = np.concatenate(out) if out else np.zeros(0)
            return r if np.isfinite(r).all() else np.nan_to_num(r, nan=1e3)

        if sum(len(m) for m, _ in pairs) < 6 + nf:
            break
        s = least_squares(res, np.zeros(nf + 3 * len(Ks)), loss="soft_l1", f_scale=1.0, x_scale="jac")
        lens, Ks = unpack(s.x)
    resid = [lens.project(V[m] @ K.T) - fr["P"][i] for fr, K, (m, i) in zip(frames, Ks, pairs)]
    return lens, Ks, pairs, resid


def rms(e):
    e = np.asarray(e)
    return float(np.sqrt((e ** 2).sum(-1).mean())) if len(e) else float("nan")


def robust_rms(e):
    """RMS of the residuals after leaving out those beyond 3 times the median length (wrong pairs)."""
    e = np.asarray(e)
    if not len(e):
        return float("nan"), 0
    r = np.hypot(*e.T)
    k = r < 3 * max(np.median(r), 0.3)
    return float(np.sqrt((r[k] ** 2).mean())), int((~k).sum())


SCHED_LENS = [(40, [], 300), (15, [0], 800), (8, [0, 1, 2], 2000), (5, [0, 1, 2, 3], 4000),
              (3, [0, 1, 2, 3, 4], 6000), (2.5, [0, 1, 2, 3, 4, 5, 6, 7], 8000), (2.0, [0, 1, 2, 3, 4, 5, 6, 7], 8000)]
SCHED_ROT = [(25, [], 2000), (8, [], 4000), (4, [], 6000), (2.5, [], 8000)]


# ---- proof of a solution
PROOF_N, PROOF_R = 400, 4.0
PROOF_MIN = 0.45                # least share of the bright stars that must be found: 813 solved frames of 8 cameras gave
                                # 0.54-0.99 for right solutions, 0.02-0.37 for wrong ones (2026-12-21)


def proof(lens, K, V, P, shape, n=PROOF_N, r=PROOF_R):
    """Is this lens and direction right?  The residual of a fit cannot tell: only close pairs enter it, so a wrong
    solution that rests on accidental pairs also shows about 1 px.  Two shares are counted instead:
        sky      of the n brightest list stars inside the picture, the share with a detected star within r px;
        picture  of the n / 2 brightest detected stars, the share with a list star within r px;
    and the same two after moving the prediction by 60 px in four directions: the chance level.
    Clouds and the ground hide list stars (low sky share), lamps and hot pixels are no list stars (low picture
    share), so the larger of the two decides.  A right solution has one of them at least PROOF_MIN and at least 5 times chance."""
    q, ok = visible(lens, K, V, shape)
    q = q[ok]
    if len(q) < 10 or len(P) < 10:
        return dict(sky=0.0, picture=0.0, chance=0.0, n=int(len(q)), ok=False)
    tp, qa, Pb = cKDTree(P[:10 * n]), q[:n], P[:n // 2]
    tq = cKDTree(q[:15 * n])

    def shares(d):
        return float((tp.query(qa + d)[0] < r).mean()), float((tq.query(Pb - d)[0] < r).mean())
    a, b = shares(np.zeros(2))
    c = np.mean([shares(np.array(d, float)) for d in ((60, 0), (-60, 0), (0, 60), (0, -60))], 0)
    good = (a >= PROOF_MIN and a >= 5 * c[0]) or (b >= PROOF_MIN and b >= 5 * c[1])
    return dict(sky=round(a, 3), picture=round(b, 3), chance=round(float(max(c)), 3), n=int(len(qa)), ok=bool(good))


def proof_score(pr):
    return max(pr["sky"], pr["picture"]) - pr["chance"]


# ---- lens of one frame from nothing
# from the middle outward: near the axis every lens of a family follows r = f g(theta), the distortion terms come in later
SCHED_START = [(40, [], 100, .35), (20, [0], 150, .35), (15, [0], 300, .5), (10, [0, 3], 600, .65), (8, [0, 3, 4], 1200, .8),
               (6, [0, 1, 2, 3, 4], 2000), (4, [0, 1, 2, 3, 4, 5], 3000)]


def find_lens(P, shape, trials, V, spread=0.06, step=0.01, b=None):
    """Lens and direction of one frame with an unknown lens.

    blind() names the direction for trial lenses whose focal length is right within a few per cent.  A fit started
    from there can settle on accidental pairs when the focal length is 2-4 per cent off (three of eight cameras did,
    2026-12-21).  So the fit is started from every focal length within +-spread, for every lens family among the
    best trials, and the start with the largest share of bright stars found (proof) wins; at 80 per cent the search ends.
    b: the result of blind(P, shape, trials) when it is known already."""
    b = b or blind(P, shape, trials)
    if b["K"] is None or b["votes"] < 6:
        return dict(ok=False, blind=b, why="blind solve found no rotation")
    top = max(t[2] for t in b["trials"])
    fams = [b["lens"].family] + sorted({t[0] for t in b["trials"] if t[2] >= 0.7 * top} - {b["lens"].family})
    Vb, best, runs = V[:4000], None, []
    f0 = float(b["lens"].p[0])
    for fam in fams:
        if fam == b["lens"].family:
            K0, fc = b["K"], f0
        else:                                                    # the other family has its own best direction
            bb = blind(P, shape, [ideal_lens(fam, t[1], shape) for t in b["trials"] if t[0] == fam and t[2] >= 0.7 * top])
            if bb["K"] is None:
                continue
            K0, fc = bb["K"], float(bb["lens"].p[0])
        if best is not None and proof_score(best["proof"]) > 0.8:
            break
        steps = np.arange(-spread, spread + step / 2, step)
        for f in fc * (1 + steps[np.argsort(np.abs(steps), kind="stable")]):
            lens, Ks, pairs, _ = fit([dict(P=P, K=K0)], ideal_lens(fam, f, shape), Vb, SCHED_START, shape)
            pr = proof(lens, Ks[0], V, P, shape)
            runs.append((fam, round(float(f), 1), round(float(lens.p[0]), 1), pr["sky"], pr["picture"]))
            if best is None or proof_score(pr) > proof_score(best["proof"]):
                best = dict(lens=lens, K=Ks[0], proof=pr)
            if proof_score(pr) > 0.8:
                break
    if best is None:
        return dict(ok=False, blind=b, why="no fit")
    return dict(best, ok=best["proof"]["ok"], blind=b, starts=runs, family=best["lens"].family,
                why=None if best["proof"]["ok"] else "too few of the bright stars found")


# ---- one lens design, several frames
OWN, SHARED = np.array([0, 1, 2]), np.array([3, 4, 5, 6, 7])     # f, cx, cy of each frame; k1-3, p1-2 of the lens
SCHED_GROUP = [(8, 0, 2000), (5, 2, 4000), (3.5, 3, 6000), (2.5, 5, 8000), (2.0, 5, 8000)]   # radius, free shared terms, stars


def fit_group(frames, V, shape, family, shared0, schedule=SCHED_GROUP):
    """Distortion terms (k1-3, p1-2) shared by all frames; focal length, centre and rotation of each frame its own.

    Why: zoom, focus and temperature change the focal length a little between nights (0.3 per cent for the Sony
    A7C II, 12 px at the picture's edge), and the sensor stabiliser moves the centre; the glass stays the same.
    frames: list of dict(P, K, lens = starting lens).  Returns shared terms, lenses, rotations, pairs, residuals."""
    ps = [np.r_[fr["lens"].p[:3], shared0] for fr in frames]
    Ks = [fr["K"].copy() for fr in frames]
    F = len(frames)

    def lens_of(p):
        return Lens(family, p)
    pairs = []
    for radius, ns, nst in schedule:
        pairs = []
        for fr, p, K in zip(frames, ps, Ks):
            q, ok = visible(lens_of(p), K, V, shape, margin=20)
            pairs.append(mutual_match(np.where(ok[:, None], q, np.nan), fr["P"][:nst], radius))
        seen = [Seen(V[m], fr["P"][i]) for fr, (m, i) in zip(frames, pairs)]
        cnt = [2 * len(m) for m, _ in pairs]
        at = np.r_[0, np.cumsum(cnt)]
        S = SHARED[:ns]

        def one(k, x):                                           # residuals of frame k
            p = ps[k].copy()
            p[S] += x[:ns] * STEP[S]
            y = x[ns + 6 * k: ns + 6 * k + 6]
            p[OWN] += y[:3] * STEP[OWN]
            r = seen[k].residuals(lens_of(p), rotvec_to_matrix(y[3:] * .01) @ Ks[k]).ravel()
            return r if np.isfinite(r).all() else np.nan_to_num(r, nan=1e3)

        def res(x):
            return np.concatenate([one(k, x) for k in range(F)])

        def jac(x):                                              # a frame depends on the shared and its own six only
            J = np.zeros((at[-1], len(x)))
            h = 1e-5
            for k in range(F):
                for j in list(range(ns)) + list(range(ns + 6 * k, ns + 6 * k + 6)):
                    d = np.zeros(len(x))
                    d[j] = h
                    J[at[k]:at[k + 1], j] = (one(k, x + d) - one(k, x - d)) / (2 * h)
            return J
        s = least_squares(res, np.zeros(ns + 6 * F), jac=jac, loss="soft_l1", f_scale=1.0, x_scale="jac", max_nfev=30, ftol=1e-7, xtol=1e-7)
        for k in range(F):
            y = s.x[ns + 6 * k: ns + 6 * k + 6]
            ps[k] = ps[k].copy()
            ps[k][S] += s.x[:ns] * STEP[S]
            ps[k][OWN] += y[:3] * STEP[OWN]
            Ks[k] = rotvec_to_matrix(y[3:] * .01) @ Ks[k]
    lens = [lens_of(p) for p in ps]
    resid = [L.project(V[m] @ K.T) - fr["P"][i] for fr, L, K, (m, i) in zip(frames, lens, Ks, pairs)]
    return ps[0][SHARED], lens, Ks, pairs, resid


# ---- one frame with a known lens
SCHED_OWN = [(12, [0], 2000), (6, [0, 1, 2], 4000), (3.5, [0, 1, 2], 6000), (2.5, [0, 1, 2], 8000)]


def own_prior(lens):
    """Widths of a frame's own focal length (0.3 per cent) and centre (8 px) about the group's lens."""
    return lens.p.copy(), np.array([0.003 * lens.p[0], 8, 8, 1, 1, 1, 1, 1])


def _finish_frame(P, shape, lens, V, K0):
    """Rotation, then the frame's own focal length and centre; the better of the two by proof()."""
    _, Ks, pairs, resid = fit([dict(P=P, K=K0)], lens, V, SCHED_ROT, shape, fit_lens=False)
    a = dict(lens=lens, K=Ks[0], pairs=len(pairs[0][0]), resid=resid[0], proof=proof(lens, Ks[0], V, P, shape))
    if a["pairs"] < 12:
        return a
    L2, K2, p2, r2 = fit([dict(P=P, K=Ks[0])], lens, V, SCHED_OWN, shape, prior=own_prior(lens))
    b = dict(lens=L2, K=K2[0], pairs=len(p2[0][0]), resid=r2[0], proof=proof(L2, K2[0], V, P, shape))
    return b if (proof_score(b["proof"]), b["pairs"]) >= (proof_score(a["proof"]), a["pairs"]) else a


def pattern_start(P, shape, lens, V, time_limit=40.0):
    """Rotations for a frame whose bright stars name no direction: starts from patterns of four stars (patterns.py)."""
    import patterns
    for pred, centre, info in patterns.find_seeds(P, shape, V, log=lambda *_: None, time_limit=time_limit, max_seeds=3):
        if info.get("mirror"):
            continue
        q = pred(V)
        q[np.hypot(*(np.nan_to_num(q, nan=1e9) - centre).T) > info["px_per_deg"] * info["R"]] = np.nan
        m, i = mutual_match(q, P[:8000], 4.0)
        if len(m) >= 8:
            yield kabsch(lens.unproject(P[i])[None], V[m][None])[0]


def solve_frame(P, shape, lens, V, K0=None, patterns_too=True):
    """One frame with a known lens: blind start (named stars) unless K0 is given, then the dense list, then proof().
    When the first start is not proved, starts from patterns of four stars are tried.
    Returns the frame's own lens (f and centre may differ a little), K, report dict."""
    rep, best = {}, None

    def keep(K, how):
        nonlocal best
        c = dict(_finish_frame(P, shape, lens, V, K), how=how)
        if best is None or proof_score(c["proof"]) > proof_score(best["proof"]):
            best = c
        return best["proof"]["ok"]
    done = False
    if K0 is not None:
        done = keep(K0, "given")
    else:
        b = blind(P, shape, [lens])
        rep.update(votes=b["votes"], runner_up=b["runner_up"])
        if b["K"] is not None and b["votes"] >= 6:
            done = keep(b["K"], "named stars")
    if not done and patterns_too:
        for K in pattern_start(P, shape, lens, V):
            if keep(K, "patterns"):
                break
    if best is None:
        return lens, None, dict(rep, ok=False, why="no start found from the stars")
    r, bad = robust_rms(best["resid"])
    good = bool(best["proof"]["ok"] and best["pairs"] >= 12 and r < 2.5)
    rep.update(ok=good, stars=int(best["pairs"]), rms_px=r, outliers=bad, start=best["how"], proof=best["proof"])
    if not good:
        rep["why"] = "too few of the bright stars found where the solution puts them"
    return best["lens"], best["K"], rep


def radec(v):
    ra, dec = vec_to_radec_deg(np.asarray(v, float))
    return np.c_[ra, dec]
