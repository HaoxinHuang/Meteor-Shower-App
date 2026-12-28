"""Step 3: coordinates of the base picture from its stars, patch by patch.

The base can be anything the user edits: one frame, a crop, a stack, a stitched panorama.  No projection type is
assumed for the whole picture.  The picture is cut into square tiles (T px).  In each tile the map pixel -> sky is
fitted to the stars of that tile:

    u = (p - pc) / S        pixel coordinates scaled to the tile (pc its centre, S half the width of the fitted box)
    g = C^T terms(u)        stereographic plane coordinates of the sky about the tile's centre direction c;
                            polynomial of degree 1, 2 or 3 (by the number of matched stars)

Pixel -> sky is smooth for every usual projection, also near the zenith of a cylindrical panorama, where the other
direction (sky -> pixel) is not: there the horizontal scale grows like 1/cos(altitude).  Sky -> pixel is found by
Newton steps.  Tiles are solved one after another, starting from a seed, each one predicted by a solved neighbour:
    seed (a window solved blind with trial lenses, or two stars clicked and named by the user)
      -> tiles inside the seed window -> their neighbours -> ...
A tile with too few matched stars (ground, trees, cloud) stays unsolved: no meteor goes there.

Between tile centres the predictions of the (up to) four surrounding solved tiles are blended with bilinear
weights, so the map has no steps at the tile borders.

Star list: data/basestars.npz (base_list), the whole sky to V 9, brightest first.  Only the brightest stars of each
place are used (TILE_STARS, NEAR_STARS): with the whole list almost any wrong fit finds enough stars by chance.
Detected stars of the base: stars.detect on the picture as it is (stretched values; the centroid does not need
linear values).
"""
import os
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

import json
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from itertools import chain
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree

import skygeom as G
import starfind as SF
from workers import end_with_main, full_speed


# ---------------------------------------------------------------------------------------------- star list
# 2026-12-22, tested on the 881 meteors of the Geminid run (docs/star_list_test.md): star fits on moved or mirrored stars
# pass in 350 of 645 cases with the whole list, in 0 of 875 with these limits.
LIST_NAME = "HYG 4.0, V < 9"
TILE_STARS = 400          # list stars used in one tile, brightest first
NEAR_STARS = 200          # list stars used around one meteor (local_fit), brightest first
MIN_SHARE = 0.4           # share of the list stars near a meteor that must be found; also >= 3 x chance + 0.1
START_V = 7.1             # the starts (four-star patterns, two picked stars) use the stars to this magnitude
_BASE_LIST = {}


def base_list():
    """Star list for the base picture: J2000 unit vectors (N, 3), brightest first.  HYG database v4.0 (David Nash,
    CC BY-SA 4.0), see data/basestars.json.  The RAW frames (steps 2 and 4) keep refstars.npz, whose brightness is in
    the app's own light unit."""
    if not _BASE_LIST:
        z = np.load(Path(__file__).resolve().parent / "data" / "basestars.npz")
        _BASE_LIST.update(V=z["v"], n_start=int(np.searchsorted(z["m"], START_V)))
    return _BASE_LIST["V"]


def start_list(V):
    """The part of the list used by the starts: stars to START_V.  Any other list is used whole."""
    return V[:_BASE_LIST["n_start"]] if V is _BASE_LIST.get("V") else V


# ------------------------------------------------------------------------------------------------ picture
def load_base(path):
    """Base picture as float32 RGB in [0, 1] (values as stored; a stretched picture stays stretched), and info."""
    path = Path(path)
    ext = path.suffix.lower()
    note = None
    if ext in (".tif", ".tiff"):
        import tifffile
        try:
            a = tifffile.imread(str(path))
        except ValueError as e:
            if "imagecodecs" not in str(e):          # LZW and JPEG TIFFs need imagecodecs (installed here 2026-12-20)
                raise
            a, note = _read_with_pillow(path, e)
        if a.ndim == 3 and a.shape[0] in (3, 4) and a.shape[-1] not in (3, 4):
            a = np.moveaxis(a, 0, -1)
    else:
        a, _ = _read_with_pillow(path, None)
    info = dict(dtype=str(a.dtype), shape=list(a.shape))
    if note:
        info["note"] = note
    if a.ndim == 2:
        a = np.repeat(a[..., None], 3, -1)
    a = a[..., :3]
    if a.dtype == np.uint8:
        a = a.astype(np.float32) / 255
    elif a.dtype == np.uint16:
        a = a.astype(np.float32) / 65535
    else:
        a = a.astype(np.float32)
        if a.max() > 1.5:
            a /= a.max()
    return a, info


def _read_with_pillow(path, tiff_error):
    """Read with Pillow. For a TIFF that tifffile cannot decode (LZW or JPEG compression), Pillow reads it, but a
    16-bit colour TIFF comes out with 8 bits per channel: enough to find the stars of a stretched picture."""
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = None
    try:
        im = Image.open(path)
        bits = im.tag_v2.get(258) if hasattr(im, "tag_v2") else None
        a = np.asarray(im.convert("RGB") if im.mode not in ("I;16", "I;16B", "I") else im)
    except Exception as e:
        if tiff_error is None:
            raise
        raise ValueError(f"{path.name}: its compression cannot be read on this PC ({tiff_error}; Pillow: {e}). "
                         "Save the picture again as TIFF with ZIP or no compression (or PNG).") from e
    if tiff_error is None:
        return a, None
    b = max(bits) if isinstance(bits, (tuple, list)) and bits else bits
    return a, (f"read by Pillow (its TIFF compression needs the imagecodecs package)"
               + (f": {b}-bit channels reduced to 8 bits" if b and b > 8 and a.dtype == np.uint8 else ""))


class BaseFile:
    """The base picture without holding it in memory as float32: a TIFF without compression stays on the disk and is read part by
    part; any other file is held with its own numbers (8 or 16 bit).  block() gives the same values as load_base()."""
    on_disk = False

    def __init__(self, path):
        import tifffile
        path, self.a, note, self.reduced = Path(path), None, None, {}
        if path.suffix.lower() in (".tif", ".tiff"):
            try:
                with tifffile.TiffFile(str(path)) as t:
                    plain = t.series[0].dataoffset is not None and len(t.series[0].pages) == 1
                self.a = tifffile.memmap(str(path), mode="r") if plain else tifffile.imread(str(path))
                self.on_disk = plain
            except ValueError as e:
                if "imagecodecs" not in str(e):
                    raise
                self.a, note = _read_with_pillow(path, e)
            self.map = self.a if self.on_disk else None
            self.a = self._colour_last(self.a)
        else:
            self.a, _ = _read_with_pillow(path, None)
        self.info = dict(dtype=self.a.dtype.name, shape=list(self.a.shape), **(dict(note=note) if note else {}))
        self.shape = (*self.a.shape[:2], 3)
        self.top = {"uint8": 255, "uint16": 65535}.get(self.a.dtype.name)              # .name: without the byte order of the file
        self.whole = self.top is not None                                              # 8 or 16 bit numbers
        if self.top is None:
            m = max(float(self.a[y:y + 1024].max()) for y in range(0, self.shape[0], 1024))
            self.top = np.float32(m) if m > 1.5 else 1

    def __getstate__(self):
        """For a worker process: of a picture on the disk only its place in the file (a memory map would be sent as its numbers)."""
        d = dict(self.__dict__, reduced={})
        if self.on_disk:
            m = self.map
            d["a"], d["map"] = None, dict(filename=str(m.filename), dtype=m.dtype, mode="r", offset=m.offset, shape=m.shape)
        return d

    def __setstate__(self, d):
        self.__dict__.update(d)
        if self.on_disk:
            self.map = np.memmap(**d["map"])
            self.a = self._colour_last(self.map)

    @staticmethod
    def _colour_last(a):
        return np.moveaxis(a, 0, -1) if a.ndim == 3 and a.shape[0] in (3, 4) and a.shape[-1] not in (3, 4) else a

    def block(self, y0, y1, x0, x1, step=1):
        """Part of the picture, float32 RGB in [0, 1]; step: only every step-th row and column."""
        b = np.asarray(self.a[y0:y1:step, x0:x1:step])
        b = np.repeat(b[..., None], 3, -1) if b.ndim == 2 else b[..., :3]
        return b.astype(np.float32) / self.top

    def numbers(self, y0, y1, x0, x1):
        """Part of the picture for starfind: the file's own numbers and their largest value (8 or 16 bit), else block() within [0, 1] and None."""
        if not self.whole:
            return np.clip(self.block(y0, y1, x0, x1), 0, 1), None
        b = np.asarray(self.a[y0:y1, x0:x1])
        return (b if b.ndim == 2 else b[..., :3]), self.top

    def small(self, width):
        """The whole picture as uint8 RGB, about `width` pixels wide (never larger than the picture).  First the means over f x f
        pixels; base_stars_blocks has made them on its way when f divides BLOCK, then the picture is not read again."""
        from PIL import Image
        H, W = self.shape[:2]
        f = max(1, W // (2 * width))
        h, w, n = H // f, W // f, max(1, 256 // f)
        out = self.reduced.get(f)
        if out is None:
            out = np.empty((h, w, 3), np.uint8)

            def rows(y):
                part = y * f, min(y + n, h) * f, 0, w * f
                out[y:y + n] = _bytes(SF.reduce(*(self.numbers(*part) if self.whole else (self.block(*part), None)), f))
            with ThreadPoolExecutor(4) as ex:
                list(ex.map(rows, range(0, h, n)))
        sc = min(1.0, width / W)
        return np.asarray(Image.fromarray(out).resize((int(W * sc), int(H * sc)), Image.BILINEAR))


def _bytes(a):
    return (np.clip(a, 0, 1) * 255).astype(np.uint8)


DETECT_SCALES = (2, 4)        # reduced copies searched as well (soft stars)
BLOCK, EDGE = 3072, 384       # base_stars_blocks: side of a block and its margin [px], both multiples of 128


def base_stars(img, scales=DETECT_SCALES, report=None, origin=False):
    """Stars of the base picture (positions px, flux), brightest first.

    The detector (meteor_registration/stars.py; the same steps in a fast form: starfind.py) is a matched filter for sharp
    stars (sigma 1.2 px).  Where a panorama is strongly magnified, stars are soft blobs 5-10 px wide (the top of the group02
    panorama): it finds few of them there.  So the same detector also runs on copies reduced 2x and 4x, where those blobs are
    sharp again.  A star found there with no full-size star within 2 x the reduction factor is added; its position is then
    measured on the full-size picture (red channel, as the detector does) with a centroid window matched to the reduction,
    because a position from the 4x copy alone is only good to about 1 px.
    origin: also return, for each star, the copy it was found on (1, 2 or 4)."""
    P, F, S = SF.stars(np.clip(img, 0, 1), None, scales)
    if report is not None:
        report.update(full=int((S == 1).sum()), **{f"x{f}": int((S == f).sum()) for f in scales})
    return (P, F, S) if origin else (P, F)


_BASE = {}


def _search_init(img):
    full_speed()
    end_with_main()
    _BASE["img"] = img


def _search_block(y, x, f):
    """The stars of one block (positions, flux, copy they were found on), and its part of the picture reduced f times (f > 0)."""
    img = _BASE["img"]
    H, W = img.shape[:2]
    y0, x0, y1, x1 = max(0, y - EDGE), max(0, x - EDGE), min(H, y + BLOCK + EDGE), min(W, x + BLOCK + EDGE)
    b, top = img.numbers(y0, y1, x0, x1)
    P, F, S, copies = np.zeros((0, 2)), np.zeros(0), np.zeros(0, int), {}
    if (min(y1 - y0, x1 - x0) >= 160 or H * W < BLOCK * BLOCK) and img.block(y0, y1, x0, x1, 16).any():        # not in the black part of a panorama
        P, F, S = SF.stars(b, top, DETECT_SCALES, copies)
        P = P + [x0, y0]
        k = (P[:, 0] >= x - 0.5) & (P[:, 0] < x + BLOCK - 0.5) & (P[:, 1] >= y - 0.5) & (P[:, 1] < y + BLOCK - 0.5)
        P, F, S = P[k], F[k], S[k]
    if not f:
        return P, F, S, None
    if f not in copies:
        copies[f] = SF.reduce(b, top, f)
    a, c = (y - y0) // f, (x - x0) // f
    return P, F, S, _bytes(copies[f][a:a + BLOCK // f, c:c + BLOCK // f])


def base_stars_blocks(img, report=None, workers=None, progress=None, meanwhile=None, small=0):
    """base_stars on overlapping blocks of a BaseFile, side by side: the same stars with much less memory (2026-12-22).

    A star belongs to the block that holds its centre.  The margin of a block is EDGE = 384 px: three cells of the background
    grid (32 px) on the 4x copy, so what lies beyond the block's border does not reach its stars.  Block and margin are
    multiples of 128 px, so the background cells of all blocks and copies are those of the whole picture.  The result does not
    depend on the number of workers.  meanwhile(): called once, in this process, while the workers search.  small: width of the
    picture that img.small() will be asked for next; its means over f x f pixels are made here, from the blocks as they are read.

    A picture on the disk (TIFF without compression) is searched by processes, each reads its own blocks; one held in memory by
    threads, which share it.  One worker needs about 0.5 GB."""
    H, W = img.shape[:2]
    jobs = [(y, x) for y in range(0, H, BLOCK) for x in range(0, W, BLOCK)]
    if workers is None:
        try:
            import psutil
            free = psutil.virtual_memory().available / 1e9
        except ImportError:
            free = 8.0
        workers = int(np.clip((free - 3) / 0.5, 1, min(10, max(1, (os.cpu_count() or 4) - 2), len(jobs))))
    f = W // (2 * small) if small else 0
    f = f if f > 1 and BLOCK % f == 0 and img.whole else 0
    if f:
        img.reduced[f] = np.zeros((H // f, W // f, 3), np.uint8)
    Pool = ProcessPoolExecutor if img.on_disk and workers > 1 else ThreadPoolExecutor
    with Pool(workers, initializer=_search_init, initargs=(img,)) as ex:
        try:
            todo = [ex.submit(_search_block, y, x, f) for y, x in jobs]
            if meanwhile:
                meanwhile()
            for n, q in enumerate(as_completed(todo), 1):
                q.result()
                if progress:
                    progress(n, len(jobs))
        except BaseException:                       # also when progress() stops the job: the blocks still waiting are not started
            ex.shutdown(wait=False, cancel_futures=True)
            raise
    r = [q.result() for q in todo]
    if f:
        for (y, x), q in zip(jobs, r):
            a, h, w = img.reduced[f], *q[3].shape[:2]
            a[y // f:y // f + h, x // f:x // f + w] = q[3]
    P, F, S = np.vstack([q[0] for q in r]), np.concatenate([q[1] for q in r]), np.concatenate([q[2] for q in r])
    if report is not None:
        report.update(full=int((S == 1).sum()), blocks=len(jobs), workers=workers, **{f"x{f}": int((S == f).sum()) for f in DETECT_SCALES})
    o = np.argsort(-F, kind="stable")
    return P[o], F[o]


# ------------------------------------------------------------------------------------------- tile model
def basis(c):
    c = c / np.linalg.norm(c)
    a = np.array([0.0, 0.0, 1.0]) if abs(c[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
    e1 = np.cross(a, c)
    e1 /= np.linalg.norm(e1)
    e2 = np.cross(c, e1)
    return c, e1, e2


def gnomonic(V, c, e1, e2):
    """Plane coordinates of directions V about c.  Stereographic (conformal: closest to a fisheye or a Mercator
    panorama over one tile); the polynomial terms take the rest.  (Name kept from the first, gnomonic version.)"""
    z = 1 + V @ c
    with np.errstate(divide="ignore", invalid="ignore"):
        g = np.c_[2 * (V @ e1) / z, 2 * (V @ e2) / z]
    g[V @ c < 0.3] = np.nan
    return g


def terms(g, deg):
    """Polynomial terms of degree deg (1 affine, 2 quadratic, 3 cubic) in the plane coordinates."""
    deg = int(deg)
    u, v = g[:, 0], g[:, 1]
    return np.stack([u ** i * v ** j for n in range(deg + 1) for i in range(n, -1, -1) for j in [n - i]], -1)


def _term_rows(pu, pv, deg):
    """terms() with one term per row, from the powers of u and v (_powers): the same numbers, without raising to a power again."""
    T = np.empty(((deg + 1) * (deg + 2) // 2, len(pu[1])))
    T[0], T[1], T[2] = 1, pu[1], pv[1]
    if deg > 1:
        T[3], T[5] = pu[2], pv[2]
        np.multiply(pu[1], pv[1], out=T[4])
    if deg > 2:
        T[6], T[9] = pu[3], pv[3]
        np.multiply(pu[2], pv[1], out=T[7])
        np.multiply(pu[1], pv[2], out=T[8])
    return T


def _powers(u, deg):
    """1, u, u^2, u^3 as terms() makes them (u ** 3 is not rounded like u * u * u)."""
    return (1.0, u, u * u if deg > 1 else None, u ** 3 if deg > 2 else None)


def _solve2(a, b, c, d, p, q):
    """[a b; c d] x = (p, q) for many systems at once: the steps of LAPACK's gesv (larger pivot first), so the bits of numpy.linalg.solve
    without its call per system."""
    w = np.abs(c) > np.abs(a)
    if w.all():
        a, c, b, d, p, q = c, a, d, b, q, p
    elif w.any():
        a, c, b, d, p, q = (np.where(w, y, x) for x, y in ((a, c), (c, a), (b, d), (d, b), (p, q), (q, p)))
    m = c * (1 / a)
    y = (q - m * p) / (d - m * b)
    return (p - b * y) / a, y


def degree_for(n):
    return 3 if n >= 80 else (2 if n >= 30 else 1)


MIN_STARS = 30            # a tile needs this many matched stars
AGREE_MED, AGREE_P90 = 1.5, 4.0   # px: two neighbouring tiles must agree this well over their overlap


def overlap_disagreement(ta, box_a, tb, box_b, V):
    """Median and 90th percentile of |ta(v) - tb(v)| (px) over list stars that both tiles put inside both boxes."""
    x0, y0 = max(box_a[0], box_b[0]), max(box_a[1], box_b[1])
    x1, y1 = min(box_a[2], box_b[2]), min(box_a[3], box_b[3])
    if x1 <= x0 or y1 <= y0:
        return None
    if ta.seen is None or ta.seen[0] is not V:           # the same for every neighbour of ta: kept with the tile
        Va = V[V @ ta.c > np.cos(np.radians(30))]
        qa = ta.fwd(Va)
        ta.seen = V, Va, qa, np.isfinite(qa).all(1) & ta.valid(qa)
    _, Va, qa, ok = ta.seen
    k = ok & (qa[:, 0] >= x0) & (qa[:, 0] < x1) & (qa[:, 1] >= y0) & (qa[:, 1] < y1)
    k[k] = tb.valid(qa[k])
    if k.sum() < 8:
        return None
    qb = tb.fwd(Va[k])
    d = np.hypot(*(qa[k] - qb).T)
    d = np.where(np.isfinite(d), d, 1e3)
    return float(np.median(d)), float(np.percentile(d, 90)), int(k.sum())


def from_plane(g, c, e1, e2):
    """Stereographic plane coordinates about c -> unit directions."""
    r2 = (g ** 2).sum(1, keepdims=True) / 4
    V = ((1 - r2) * c + g[:, :1] * e1 + g[:, 1:2] * e2) / (1 + r2)
    return V / np.linalg.norm(V, axis=1, keepdims=True)


def deg_of(C):
    return {3: 1, 6: 2, 10: 3}[len(C)]


class Tile:
    """One tile, mapped pixel -> sky:
        u = (p - pc) / S                      (S = half the fitted box width, so u is within [-1, 1] over the box)
        g = C^T terms(u)                      (stereographic plane about the direction c; polynomial of degree 1-3)
    Pixel -> sky is smooth for every usual projection, also where sky -> pixel is not (a cylindrical panorama near
    the zenith, where the horizontal scale grows like 1/cos(altitude)).  Sky -> pixel is found by Newton steps."""

    NC = 8                # coverage grid: NC x NC cells over the fitted box
    tol = 1.0             # position tolerances x tol: > 1 where the picture is magnified and its stars are wider
    seen = None           # overlap_disagreement: list stars around the tile and where it puts them

    def __init__(self, c, pc, S, C, n, rms, ho_rms=None, C2=None, cover=None):
        self.c, self.e1, self.e2 = basis(np.asarray(c, float))
        self.pc, self.S = np.asarray(pc, float), float(S)
        self.C = np.asarray(C, float)
        self.deg = deg_of(self.C)
        self.n, self.rms, self.ho_rms = int(n), float(rms), ho_rms
        self.C2 = None if C2 is None else np.asarray(C2, float)          # degree <= 2: for predicting neighbours
        self.cover = np.ones((self.NC, self.NC), bool) if cover is None else np.asarray(cover, bool)

    def set_cover(self, Pm):
        """Trusted cells: those holding a matched star, and the cells around them."""
        from scipy import ndimage as ndi
        u = (np.asarray(Pm, float) - self.pc) / self.S
        ci = np.clip(np.floor((u + 1) / 2 * self.NC).astype(int), 0, self.NC - 1)
        g = np.zeros((self.NC, self.NC), bool)
        g[ci[:, 1], ci[:, 0]] = True
        self.cover = ndi.binary_dilation(g, np.ones((3, 3), bool))

    def window(self, P):
        u = (np.atleast_2d(P) - self.pc) / self.S
        return np.clip(1 - np.abs(u[:, 0]), 0, 1) * np.clip(1 - np.abs(u[:, 1]), 0, 1)

    def valid(self, P):
        u = (np.atleast_2d(P) - self.pc) / self.S
        ok = np.isfinite(u).all(1) & (np.abs(u) < 1).all(1)
        ci = np.clip(np.floor((np.nan_to_num(u) + 1) / 2 * self.NC).astype(int), 0, self.NC - 1)
        return ok & self.cover[ci[:, 1], ci[:, 0]]

    def to_dict(self):
        return dict(c=self.c.tolist(), pc=self.pc.tolist(), S=self.S, C=self.C.tolist(), n=self.n, rms=self.rms,
                    ho_rms=self.ho_rms, cover=self.cover.astype(int).tolist(), tol=self.tol)

    @classmethod
    def from_dict(cls, d):
        t = cls(d["c"], d["pc"], d["S"], d["C"], d["n"], d["rms"], d.get("ho_rms"), cover=d.get("cover"))
        t.tol = float(d.get("tol", 1.0))
        return t

    def inv(self, P, C=None):
        """pixels -> sky directions (direct)."""
        C = self.C if C is None else C
        u = (np.atleast_2d(np.asarray(P, float)) - self.pc) / self.S
        return from_plane(terms(u, deg_of(C)) @ C, self.c, self.e1, self.e2)

    def jac(self, u, C=None):
        """dg/du at u: (n, 2, 2)."""
        C = self.C if C is None else C
        h = 1e-6
        f0 = terms(u, deg_of(C)) @ C
        return np.stack([(terms(u + [h, 0], deg_of(C)) @ C - f0) / h, (terms(u + [0, h], deg_of(C)) @ C - f0) / h], -1)

    def fwd(self, V, C=None, umax=4.0):
        """sky directions -> pixels (Newton from the affine solution).  NaN where it does not converge.
        One step is  r = terms(u) @ C - g,  J = jac(u),  u <- u - clip(J^-1 r).  Written out: jac's first terms are those of r, and the
        2 x 2 systems are solved all at once (_solve2); same numbers as with jac() and numpy.linalg.solve."""
        C = self.C if C is None else C
        g = gnomonic(np.atleast_2d(np.asarray(V, float)), self.c, self.e1, self.e2)
        out = np.full((len(g), 2), np.nan)
        ok = np.isfinite(g).all(1)
        if not ok.any():
            return out
        gt = g[ok]
        A = C[1:3].T
        u = (gt - C[0]) @ np.linalg.inv(A).T
        deg = deg_of(C)
        if deg > 1:
            h = 1e-6
            ux, uy = u[:, 0].copy(), u[:, 1].copy()
            for _ in range(12):
                pu, pv = _powers(ux, deg), _powers(uy, deg)
                f0 = _term_rows(pu, pv, deg).T @ C
                r = f0 - gt
                Ja = (_term_rows(_powers(ux + h, deg), pv, deg).T @ C - f0) / h          # dg/du_x, dg/du_y
                Jb = (_term_rows(pu, _powers(uy + h, deg), deg).T @ C - f0) / h
                bad = np.abs(Ja[:, 0] * Jb[:, 1] - Jb[:, 0] * Ja[:, 1]) < 1e-12
                if bad.any():
                    Ja[bad], Jb[bad] = (1, 0), (0, 1)
                dx, dy = (np.minimum(np.maximum(d, -0.5), 0.5) for d in _solve2(Ja[:, 0], Jb[:, 0], Ja[:, 1], Jb[:, 1], r[:, 0], r[:, 1]))
                nx, ny = ux - dx, uy - dy
                same = (nx == ux).all() and (ny == uy).all()
                ux, uy = nx, ny
                if same:                                 # every further step would give the same numbers again
                    break
            u = np.stack((ux, uy), -1)
            conv = (np.abs(dx) * self.S < 0.01) & (np.abs(dy) * self.S < 0.01) & ~bad
        else:
            conv = np.ones(len(u), bool)
        conv &= (np.abs(u) < umax).all(1)
        res = np.full((len(u), 2), np.nan)
        res[conv] = self.pc + self.S * u[conv]
        out[ok] = res
        return out

    def fwd2(self, V):
        """Prediction outside the tile (neighbours): the degree <= 2 model, which extrapolates more calmly."""
        return self.fwd(V, self.C2 if self.C2 is not None else self.C)

    def nearest(self, V, p):
        """Number of the direction in V that fwd2 puts nearest to pixel p, without the Newton steps for the whole list (None: not known).
        In the plane, a pixel at distance d from p lies within L d / S of p's own point, L = the largest slope of the polynomial
        there (bounded by the sum of its terms' sizes).  So the best of 32 directions near that point gives a distance, and only the
        directions within L (d + 0.1 px) / S can be nearer.  (Two points of the stereographic plane are at least as far apart as
        the chord between their directions, so the chord, from the product of the directions, can be compared with that.)"""
        C = self.C2 if self.C2 is not None else self.C
        up = (np.asarray(p, float) - self.pc) / self.S
        t = V @ from_plane(terms(up[None], deg_of(C)) @ C, self.c, self.e1, self.e2)[0]
        near = np.argpartition(t, -32)[-32:] if len(t) > 32 else np.arange(len(t))
        d = np.linalg.norm(self.fwd(V[near], C) - p, axis=1)
        if not np.isfinite(d).any():
            return None
        d = (np.nanmin(d) + 0.1) / self.S
        a, b = np.abs(up) + d
        D = np.array([[0, 1, 0, 2 * a, b, 0, 3 * a * a, 2 * a * b, b * b, 0], [0, 0, 1, 0, a, 2 * b, 0, a * a, 2 * a * b, 3 * b * b]])[:, :len(C)]
        near = np.nonzero(t >= 1 - (np.linalg.norm(D @ np.abs(C)) * d) ** 2 / 2 - 1e-12)[0]
        q = np.linalg.norm(self.fwd(V[near], C) - p, axis=1)
        return int(near[np.nanargmin(q)])

    def px_per_rad(self):
        J = self.jac(np.zeros((1, 2)))[0]
        return float(self.S / np.sqrt(abs(np.linalg.det(J))))


def fit_plane(u, g, deg):
    C, *_ = np.linalg.lstsq(terms(u, deg), g, rcond=None)
    return C


HIT_PX, HIT_FRAC = 1.5, 0.5      # a cell is trusted when >= half of its bright list stars land within 1.5 px of a star


def trust_cells(tile, V, Pdet):
    """Coverage grid tested against the picture, independent of the fit.  V: list stars of the tile, brightest first
    (only the brighter half is used: a faint list star often lands on a grain speck by chance).  Pdet: the brighter
    detections.  In each cell: the fraction of bright list stars the tile puts within HIT_PX of a detection.
    A right map gives 70-100 %; a map off by more than a few px gives about the chance level (a few %).
        good:    >= 2 bright stars, >= 2 of them hit, fraction >= max(HIT_FRAC, 3 x chance + 0.1)
        bad:     >= 2 bright stars, otherwise
        unknown: < 2 bright stars -> trusted only with >= 2 good and no bad among its 8 neighbours
    A good cell with no good neighbour and >= 2 bad ones is not trusted (one or two chance hits in a wrong part).
    Returns cover, hits, predicted (per cell)."""
    from scipy import ndimage as ndi
    Vb = V[:max(1, len(V) // 2)]
    q = tile.fwd(Vb)
    u = (q - tile.pc) / tile.S
    ok = np.isfinite(u).all(1) & (np.abs(np.nan_to_num(u, nan=9)) < 1).all(1)
    NC = tile.NC
    npred = np.zeros((NC, NC))
    nhit = np.zeros((NC, NC))
    chance = 0.0
    if ok.any():
        tr = cKDTree(Pdet)
        d, _ = tr.query(q[ok])
        ci = np.clip(np.floor((u[ok] + 1) / 2 * NC).astype(int), 0, NC - 1)
        np.add.at(npred, (ci[:, 1], ci[:, 0]), 1)
        hit = HIT_PX * tile.tol
        np.add.at(nhit, (ci[:, 1], ci[:, 0]), d < hit)
        chance = float(np.mean([(tr.query(q[ok] + sh)[0] < hit).mean() for sh in ([17, -11], [-23, 9], [8, 25], [-14, -19])]))
    known = npred >= 2
    good = known & (nhit >= 2) & (nhit >= max(HIT_FRAC, 3 * chance + 0.1) * npred)
    bad = known & ~good
    k8 = np.ones((3, 3))
    k8[1, 1] = 0
    ngood = ndi.convolve(good.astype(int), k8, mode="constant")
    nbad = ndi.convolve(bad.astype(int), k8, mode="constant")
    cover = (good & ~((ngood == 0) & (nbad >= 2))) | (~known & (ngood >= 2) & (nbad == 0))
    return cover, nhit, npred


def pixel_residuals(tile_like, C, u, g):
    """First-order pixel error of the model at stars u with true plane coordinates g:  S J^-1 (g_model - g)."""
    J = tile_like.jac(u, C)
    r = terms(u, deg_of(C)) @ C - g
    return tile_like.S * np.linalg.solve(J, r[..., None])[..., 0]


def _mode_shift(q, P, search, tree=None):
    """Most common displacement from predicted q to detected P within +-search px (2-px bins, smoothed).  tree: cKDTree(P), if there."""
    from scipy import ndimage as ndi
    nb = (cKDTree(P) if tree is None else tree).query_ball_point(q, search)
    n = np.fromiter(map(len, nb), np.int64, len(nb))
    if not n.any():
        return np.zeros(2), 0.0
    dv = P[np.fromiter(chain.from_iterable(nb), np.int64, int(n.sum()))] - np.repeat(q, n, axis=0)
    nbin = int(2 * search / 2)
    if search % 2 == 0:                                    # borders at even numbers: counted directly, as histogram2d would
        i, j = np.clip(np.floor(dv.T / 2).astype(np.int64) + nbin // 2, 0, nbin - 1)
        h = np.bincount(i * nbin + j, minlength=nbin * nbin).reshape(nbin, nbin).astype(float)
        ex = ey = np.linspace(-search, search, nbin + 1)
    else:
        h, ex, ey = np.histogram2d(dv[:, 0], dv[:, 1], bins=nbin, range=[[-search, search], [-search, search]])
    h = ndi.gaussian_filter(h, 1.0)
    i, j = np.unravel_index(h.argmax(), h.shape)
    return np.array([(ex[i] + ex[i + 1]) / 2, (ey[j] + ey[j + 1]) / 2]), float(h.max())


def fit_tile(c, V, Pd, pred, box, quad_min=30, holdout=True, scales=(1.0,), angles=(0.0,), search=60, pivot=None, tol=1.0):
    """Fit one tile.  c: centre direction; V: list stars (directions, brightest first); Pd: detected stars (px,
    brightest first); pred: predicted px of V; box: (x0, y0, x1, y1) of the tile plus margin.
    The prediction may be off by a shift (any), and by the scale and rotation factors tried in `scales`, `angles`
    (deg, about the box centre).  Matching starts with the brighter detected stars only (the base may hold ten times
    more faint stars than the list), then takes all.  tol: all match radii x tol (wider star images).
    Returns Tile or None, and a report."""
    x0, y0, x1, y1 = box
    inb = lambda q: (q[:, 0] >= x0) & (q[:, 0] < x1) & (q[:, 1] >= y0) & (q[:, 1] < y1)
    k = np.isfinite(pred).all(1) & inb(np.nan_to_num(pred, nan=-1e9))
    if k.sum() < 12:
        return None, dict(why="few list stars")
    Vk, qk = V[k][:TILE_STARS], pred[k][:TILE_STARS]
    kd = inb(Pd)
    Pall = Pd[kd]
    if len(Pall) < 12:
        return None, dict(why="few detected stars")
    Pb = Pall[:max(30, int(2.5 * len(qk)))]                  # brighter detected stars, about 2.5 per list star
    # never all detections: in grainy sky a noise speck lies within 2-3 px of nearly any point.  About 5 detected
    # stars per list star hold nearly all real counterparts (sorted by flux), with few chance coincidences.
    Pf = Pall[:max(60, int(5 * len(qk)))]
    cen = np.array([(x0 + x1) / 2, (y0 + y1) / 2]) if pivot is None else np.asarray(pivot, float)   # turn about this
    # with a pivot (seed): score the trial turns and scales on the stars near the pivot, where the seed is best
    core = np.hypot(*(qk - cen).T) < 400 if pivot is not None else np.ones(len(qk), bool)
    if core.sum() < 15:
        core = np.ones(len(qk), bool)
    tb = cKDTree(Pb)
    best = None
    for sc in scales:
        for an in angles:
            a = np.radians(an)
            R = sc * np.array([[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]])
            q2 = cen + (qk - cen) @ R.T
            sh, _ = _mode_shift(q2[core], Pb, search, tb)
            d, _ = tb.query(q2[core] + sh, distance_upper_bound=4.0 * tol)
            n = int(np.isfinite(d).sum())
            if best is None or n > best[0]:
                best = (n, q2 + sh, sc, an, sh)
    n0, cur, sc, an, shift = best
    c, e1, e2 = basis(c)
    g = gnomonic(Vk, c, e1, e2)
    okg = np.isfinite(g).all(1)
    Vk, cur, g = Vk[okg], cur[okg], g[okg]
    pc = np.array([(x0 + x1) / 2, (y0 + y1) / 2])
    S = max(x1 - x0, y1 - y0) / 2
    probe = Tile(c, pc, S, np.zeros((3, 2)), 0, 0.0)
    C, deg, m, jj = None, 1, None, None
    # first near the pivot or the box centre (degree <= 2), then the whole box with shrinking match radius
    dist = np.hypot(*(cur - cen).T)
    # grow outward from the pivot in 150 px steps, so each step extrapolates the current fit only a little
    sched = [(6.0, Pb, dist < 350)] + [(5.0, Pb, dist < r) for r in (500, 650, 800, 950, 1100, 1250)] + \
            [(4.0, Pb, None), (3.0, Pf, None), (2.5, Pf, None), (2.0, Pf, None)]
    sched = [(rad * tol, P, only) for rad, P, only in sched]
    for radius, P, only in sched:
        if only is not None and (only.sum() < 15 or only.all()):
            continue
        tree = cKDTree(P)
        okc = np.isfinite(cur).all(1)
        d = np.full(len(cur), np.inf)
        jj = np.zeros(len(cur), int)
        d[okc], jj[okc] = tree.query(cur[okc], distance_upper_bound=radius)
        m = np.isfinite(d) & (only if only is not None else True)
        if m.sum():
            _, first = np.unique(jj[m], return_index=True)
            mm = np.zeros_like(m)
            mm[np.nonzero(m)[0][first]] = True
            m = mm
        if m.sum() < 12:
            return None, dict(why=f"{int(m.sum())} matched stars at {radius:.1f} px", shift=shift.tolist(), first_matches=n0)
        nm = int(m.sum())
        deg = degree_for(nm) if only is None else (2 if nm >= 15 else 1)     # growth steps: quadratic at most
        if os.environ.get("BASEMAP_DEBUG"):
            print(f"   stage r={radius} region={None if only is None else int(only.sum())}: {int(m.sum())} matched of {len(cur)}")
        u = (P[jj[m]] - pc) / S
        C = fit_plane(u, g[m], deg)
        probe.C = C
        cur = probe.fwd(Vk, C)
    Pm = P[jj[m]]
    um = (Pm - pc) / S
    r = np.hypot(*pixel_residuals(probe, C, um, g[m]).T)
    keep = r < 3 * max(np.median(r), 0.3)
    C = fit_plane(um[keep], g[m][keep], deg)
    e = pixel_residuals(probe, C, um[keep], g[m][keep])
    rms = float(np.sqrt((e ** 2).sum(1).mean()))
    ho = None
    if holdout and keep.sum() >= 25:                    # every 5th star left out of the fit, then predicted
        idx = np.arange(keep.sum())
        tr, te = idx % 5 != 0, idx % 5 == 0
        Ct = fit_plane(um[keep][tr], g[m][keep][tr], deg_of(C) if tr.sum() >= {1: 3, 2: 6, 3: 10}[deg_of(C)] * 3 else 1)
        et = pixel_residuals(probe, Ct, um[keep][te], g[m][keep][te])
        ho = float(np.sqrt((et ** 2).sum(1).mean()))
    C2 = fit_plane(um[keep], g[m][keep], 2) if keep.sum() >= 15 else None
    tile = Tile(c, pc, S, C, keep.sum(), rms, ho, C2)
    tile.tol = tol
    for it in range(3):                   # keep only the matched stars in cells that pass the picture test; refit
        cover, nhit, npred = trust_cells(tile, Vk, Pf)
        tile.cover = cover                # (every returned tile gets its own test: a refit tile starts all trusted)
        inside = tile.valid(Pm[keep])
        if inside.sum() < MIN_STARS:
            return None, dict(why=f"only {int(inside.sum())} matched stars in trusted cells", n=int(keep.sum()),
                              trusted_cells=int(cover.sum()), shift=shift.tolist(), first_matches=n0)
        if inside.all() or it == 2:
            break
        idx = np.nonzero(keep)[0][inside]
        keep = np.zeros_like(keep)
        keep[idx] = True
        dg = degree_for(int(keep.sum()))
        C = fit_plane(um[keep], g[m][keep], dg)
        e = pixel_residuals(probe, C, um[keep], g[m][keep])
        rms = float(np.sqrt((e ** 2).sum(1).mean()))
        C2 = fit_plane(um[keep], g[m][keep], 2) if keep.sum() >= 15 else None
        tile = Tile(c, pc, S, C, keep.sum(), rms, ho, C2)
        tile.tol = tol
    seen = float(nhit[cover].sum() / max(npred[cover].sum(), 1))
    return tile, dict(trusted_cells=int(cover.sum()), seen_fraction=seen, deg=deg_of(C), n=int(keep.sum()), rms=rms, holdout_rms=ho,
                                                            shift=shift.tolist(), scale_tried=sc, angle_tried=an,
                                                            first_matches=n0, matched=(Vk[m][keep], Pm[keep]))


# ------------------------------------------------------------------------------------------------ the map
class BaseMap:
    def __init__(self, shape, T):
        self.H, self.W = shape[:2]
        self.T = int(T)
        self.ny, self.nx = -(-self.H // self.T), -(-self.W // self.T)
        self.tiles = {}
        self.guide = None                    # the projection of the whole picture: None (not looked for yet), False (there is none) or a Projection

    def centre_px(self, iy, ix):
        return np.array([min((ix + 0.5) * self.T, (self.W + ix * self.T) / 2), min((iy + 0.5) * self.T, (self.H + iy * self.T) / 2)])

    def to_dict(self):
        return dict(H=self.H, W=self.W, T=self.T, tiles={f"{iy},{ix}": t.to_dict() for (iy, ix), t in self.tiles.items()},
                    **({} if self.guide is None else dict(guide=self.guide and self.guide.to_dict())))

    def projection(self, log=None):
        """The one projection of the whole picture (find_projection), or None.  Looked for once; a picture solved before version 1.3.2 has none saved."""
        if self.guide is None:
            self.guide = find_projection(*tile_samples(self), (self.W, self.H), log) or False if self.tiles else False
        return self.guide or None

    @classmethod
    def from_dict(cls, d):
        m = cls((d["H"], d["W"]), d["T"])
        m.tiles = {tuple(int(v) for v in k.split(",")): Tile.from_dict(t) for k, t in d["tiles"].items()}
        if "guide" in d:
            m.guide = Projection.from_dict(d["guide"]) if d["guide"] else False
        return m

    def _contrib(self, P, trusted_only=True):
        """Tiles that may hold pixels P (own tile and its 8 neighbours): {key: (index array, weight array)}.
        Weight = tent window of the tile's box (1 at its centre, 0 at the box edge) x trusted (stars near)."""
        T = self.T
        ok = np.isfinite(P).all(1)
        iy0 = np.where(ok, np.floor(np.nan_to_num(P[:, 1]) / T), -9).astype(int)
        ix0 = np.where(ok, np.floor(np.nan_to_num(P[:, 0]) / T), -9).astype(int)
        res = {}
        if not ok.any():
            return res
        (y0, x0), (y1, x1) = ((int(f(iy0[ok])), int(f(ix0[ok]))) for f in (np.min, np.max))
        for key, t in self.tiles.items():
            if not (y0 - 1 <= key[0] <= y1 + 1 and x0 - 1 <= key[1] <= x1 + 1):
                continue
            idx = np.nonzero(ok & (np.abs(iy0 - key[0]) <= 1) & (np.abs(ix0 - key[1]) <= 1))[0]
            if len(idx):
                w = t.window(P[idx]) * (t.valid(P[idx]) if trusted_only else 1.0)
                if (w > 0).any():
                    res[key] = (idx[w > 0], w[w > 0])
        return res

    def pix_to_sky(self, P, trusted_only=True):
        """Pixels -> J2000 directions; NaN where no solved tile is trusted (trusted_only=False: any solved tile)."""
        P = np.atleast_2d(np.asarray(P, float))
        acc = np.zeros((len(P), 3))
        wsum = np.zeros(len(P))
        for key, (idx, w) in self._contrib(P, trusted_only).items():
            acc[idx] += w[:, None] * self.tiles[key].inv(P[idx])
            wsum[idx] += w
        V = acc / np.maximum(np.linalg.norm(acc, axis=1, keepdims=True), 1e-12)
        V[wsum <= 0] = np.nan
        return V

    def trusted(self, x, y):
        """np.isfinite(pix_to_sky) at every pixel (x[j], y[i]), as an array (len(y), len(x)): is the pixel within 1 tile of a solved one,
        inside its box and on one of its trusted cells?  Asked per row and per column, without the directions themselves."""
        T, res = self.T, np.zeros((len(y), len(x)), bool)

        def side(p, k, c, t):                                    # pixels of one axis inside tile number k's box, and their cell
            u = (p - c) / t.S
            i = np.nonzero((np.abs(np.floor(p / T) - k) <= 1) & (np.abs(u) < 1))[0]
            return i, np.clip(np.floor((u[i] + 1) / 2 * t.NC).astype(int), 0, t.NC - 1)
        for (iy, ix), t in self.tiles.items():
            (i, ci), (j, cj) = side(y, iy, t.pc[1], t), side(x, ix, t.pc[0], t)
            res[np.ix_(i, j)] |= t.cover[np.ix_(ci, cj)]
        return res

    def sky_to_pix(self, V, iters=3, trusted_only=True):
        """Directions -> pixels: nearest tile first, then the blended prediction at that pixel (repeated).
        trusted_only=False also uses tiles outside their trusted cells (a prediction to be checked by stars)."""
        V = np.atleast_2d(np.asarray(V, float))
        P = np.full((len(V), 2), np.nan)
        if not self.tiles:
            return P
        near = np.argmax(V @ np.array([t.c for t in self.tiles.values()]).T, axis=1)
        for k, t in enumerate(self.tiles.values()):
            sel = near == k
            if sel.any():
                P[sel] = t.fwd(V[sel])
        made = {}
        for _ in range(iters):
            acc = np.zeros((len(V), 2))
            wsum = np.zeros(len(V))
            for key, (idx, w) in self._contrib(P, trusted_only).items():
                if key not in made or not np.array_equal(made[key][0], idx):      # mostly the same directions as in the round before
                    q = self.tiles[key].fwd(V[idx])
                    made[key] = idx, q, np.isfinite(q).all(1)
                _, q, f = made[key]
                acc[idx[f]] += w[f, None] * q[f]
                wsum[idx[f]] += w[f]
            P = np.where((wsum > 0)[:, None], acc / np.maximum(wsum, 1e-12)[:, None], np.nan)
        return P


# ------------------------------------------------------------------------------------------------- seeds
def window_seed(Pd, shape, log=print, size=2400, n_windows=4):
    """Blind solve of the square windows with the most stars, local lens stereographic or rectilinear, unknown
    scale (2 % steps).  Returns (predictor sky -> px, centre px, report) or (None, None, report)."""
    H, W = shape[:2]
    S = int(min(size, H, W))
    best = None
    cand = []
    for cy in np.linspace(S / 2, H - S / 2, max(1, int(np.ceil(H / (S / 2))))):
        for cx in np.linspace(S / 2, W - S / 2, max(1, int(np.ceil(W / (S / 2))))):
            k = (np.abs(Pd[:, 0] - cx) < S / 2) & (np.abs(Pd[:, 1] - cy) < S / 2)
            cand.append((int(k.sum()), cx, cy))
    cand.sort(reverse=True)
    reps = []
    for n, cx, cy in cand[:n_windows]:
        k = (np.abs(Pd[:, 0] - cx) < S / 2) & (np.abs(Pd[:, 1] - cy) < S / 2)
        Pw = Pd[k] - [cx - S / 2, cy - S / 2]
        # trial scales: the window spans 90 deg down to 8 deg (2 % steps)
        fs = np.exp(np.arange(np.log((S / 2) / np.tan(np.radians(45))), np.log((S / 2) / np.tan(np.radians(4))), np.log(1.02)))
        lenses = [G.ideal_lens(fam, f, (S, S)) for fam in ("stereographic", "rectilinear") for f in fs]
        b = G.blind(Pw, (S, S), lenses)
        reps.append(dict(window=[float(cx), float(cy)], stars=n, votes=b["votes"], runner_up=b["runner_up"],
                         family=b["lens"].family if b["lens"] else None, f=float(b["lens"].p[0]) if b["lens"] else None))
        log(f"  seed window at ({cx:.0f}, {cy:.0f}): {n} stars, votes {b['votes']} (runner-up {b['runner_up']}), "
            f"{reps[-1]['family']} f {reps[-1]['f'] or 0:.0f} px")
        if b["K"] is not None and b["votes"] >= 10 and b["votes"] > 2 * b["runner_up"]:
            lens, K, off = b["lens"], b["K"], np.array([cx - S / 2, cy - S / 2])
            best = (lambda V, lens=lens, K=K, off=off: lens.project(np.atleast_2d(V) @ K.T) + off,
                    np.array([cx, cy]), reps)
            break
    if best is None:
        return None, None, reps
    return best


def click_seed(pairs, flip=False):
    """Seed from two stars clicked and named by the user: pairs = [((x, y), v), ((x, y), v)].
    Similarity map in the stereographic plane about the first star.  flip: mirror image."""
    (p1, v1), (p2, v2) = pairs
    c, e1, e2 = basis(np.asarray(v1, float))

    def stereo(V):
        V = np.atleast_2d(V)
        z = 1 + V @ c
        return np.c_[2 * (V @ e1) / z, 2 * (V @ e2) / z]
    g2 = stereo(v2)[0]
    if flip:
        g2 = g2 * [1, -1]
    d = np.asarray(p2, float) - np.asarray(p1, float)
    s = np.linalg.norm(d) / max(np.linalg.norm(g2), 1e-12)
    a = np.arctan2(d[1], d[0]) - np.arctan2(g2[1], g2[0])
    R = s * np.array([[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]])
    F = np.diag([1, -1]) if flip else np.eye(2)
    p1 = np.asarray(p1, float)
    return lambda V: p1 + stereo(V) @ F.T @ R.T


def click_start(pairs, Pd, V, shape, log=print, R1=150.0, srange=3.0, rm=4.0, n_try=30):
    """Start from two clicked, named stars that holds where the picture's scale changes between them.
    click_seed's similarity comes from the line between the two stars.  On a panorama it can be off near a star by
    tens of percent in scale and tens of degrees in angle (group02, Castor and Sirius 50 deg apart: x1.40, -29 deg),
    and even the true local similarity misses list stars 300 px away by ~6 px (the scale changes quickly there).
    So, at a clicked star p1 with sky direction v1 (w: complex stereographic coordinate about v1):
      1. trials: near p1 the map is  z - p1 = m w  (or conj(z - p1) = m w for a mirrored picture).  Every pair of a
         detected star 40-R1 px from p1 and a list star gives one trial m (scale within x srange of the line's);
      2. count h: the list stars that m puts within R1 of p1 and that land within rm px of a detected star.  By chance
         h is Poisson with mean  lam = n_in (1 - exp(-rho pi rm^2))  (n_in stars predicted, rho the density of detected
         stars), ~0.3 near Castor; trials are ranked by the chance probability P(X >= h), smallest first;
      3. the n_try best trials are grown by patterns._grow, out to 250, 400 and 500 px with
         the models cquad, cquad, quad; each step needs 35 % of the predicted list stars and 3 x chance + the model's
         parameter count, from a two-fold cross-check.
    The clicked star with a passing check (first one first) gives the start.  Returns (pred, centre, info) or None."""
    import patterns as PT
    from scipy.spatial import cKDTree
    from scipy.stats import poisson
    Vtree = cKDTree(V)
    tree = cKDTree(Pd)
    (q1, u1), (q2, u2) = pairs
    s_line = np.linalg.norm(np.asarray(q2, float) - np.asarray(q1, float)) / max(
        2 * np.tan(np.arccos(np.clip(np.dot(u1, u2), -1, 1)) / 2), 1e-9)          # px per rad along the line
    for k, (p1, v1) in enumerate(pairs):
        p1, v1 = np.asarray(p1, float), np.asarray(v1, float)
        c, e1, e2 = PT._basis_one(v1 / np.linalg.norm(v1))
        zp = p1[0] + 1j * p1[1]
        d = Pd - p1
        rd = np.hypot(*d.T)
        rho = (rd < 2 * R1).sum() / (np.pi * (2 * R1) ** 2)                # detected stars per px^2 around the click
        zD = (d[:, 0] + 1j * d[:, 1])[(rd > 40) & (rd < R1)][:200]
        cosv = V @ c
        near = np.nonzero((cosv > np.cos(min(R1 * srange / s_line, 0.6))) & (cosv < np.cos(np.radians(0.05))))[0]
        own = np.nonzero(cosv >= np.cos(np.radians(0.05)))[0]          # the clicked star itself, if in the list
        if len(zD) < 3 or len(near) < 5:
            continue
        wl = PT._stereo(V[near], c, e1, e2)
        wl = wl[np.argsort(np.abs(wl))]
        aw = np.abs(wl)
        trials = []
        for mirror in (False, True):
            zz = np.conj(zD) if mirror else zD
            M = (zz[:, None] / wl[None]).ravel()                         # one trial per (detected, list) pair
            M = M[(np.abs(M) > s_line / srange) & (np.abs(M) < s_line * srange)]
            N = np.searchsorted(aw, R1 / np.abs(M))                      # list stars predicted within R1 of p1, per trial
            M, N = M[N >= 4], N[N >= 4]
            if not len(M):
                continue
            of = np.repeat(np.arange(len(M)), N)                         # all trials at once: trial of each predicted star
            zq = M[of] * wl[np.arange(len(of)) - np.repeat(np.cumsum(N) - N, N)]
            zq = zp + (np.conj(zq) if mirror else zq)
            dd, _ = tree.query(np.c_[zq.real, zq.imag], distance_upper_bound=rm)
            hs = np.bincount(of, weights=np.isfinite(dd), minlength=len(M)).astype(int)
            logp = poisson.logsf(hs - 1, N * (1 - np.exp(-rho * np.pi * rm * rm)))
            trials += [(float(lp), int(h), int(n_in), mirror, m) for lp, h, n_in, m in zip(logp, hs, N, M)]
        if not trials:
            continue
        trials.sort(key=lambda t: t[0])
        best, seen = None, []
        for logp, hits, n_in, mirror, m in trials[:20 * n_try]:
            if len(seen) >= n_try:
                break
            if any(mi == mirror and abs(m / ms - 1) < 0.03 for mi, ms in seen):     # the same trial again
                continue
            seen.append((mirror, m))
            model = PT._Model.__new__(PT._Model)
            model.kind, model.mirror = "csim", mirror
            model.a = np.array([np.conj(zp) if mirror else zp, m])
            sc = abs(m)
            steps = [(np.degrees(250 / sc), "cquad", 4.0, 0.03, 3.0), (np.degrees(400 / sc), "cquad", 4.0, 0.02, 2.5),
                     (np.degrees(500 / sc), "quad", 4.0, 0.02, 2.5)]
            ok, info, mod = PT._grow(model, c, e1, e2, own, steps, V, Vtree, Pd, shape, final_min=15)
            if ok and (best is None or info["hits"] - 3 * info["chance"] > best[1]["hits"] - 3 * best[1]["chance"]):
                best = (mod, dict(info, first_count=f"{hits} of {n_in}", first_log10_chance=round(logp / np.log(10), 1)), mirror)
        if best is None:
            log(f"  clicked star {k + 1}: no local map found ({len(trials)} trials, best {trials[0][1]} of {trials[0][2]} "
                f"list stars near their place; scale within x{srange:g} of {s_line * np.pi / 180:.0f} px/deg)")
            continue
        mod, info, mirror = best
        R_ok = info["R"]
        ppr = float(np.sqrt(abs(np.linalg.det(mod.C[1:3])))) if mod.kind == "quad" else float(abs(mod.a[1]))
        info.update(star=k + 1, px_per_deg=ppr * np.pi / 180, mirror=bool(mirror), line_px_per_deg=float(s_line * np.pi / 180),
                    trials=len(trials))
        log(f"  start at clicked star {k + 1}: {info['hits']} of {info['predicted']} list stars within {R_ok:.1f} deg "
            f"(chance {info['chance']:.1f}), {info['px_per_deg']:.1f} px/deg (the line between the two stars gives "
            f"{info['line_px_per_deg']:.1f}){', mirrored' if mirror else ''}")

        def pred(Vs, mod=mod, c=c, e1=e1, e2=e2, R_ok=R_ok):
            Vs = np.atleast_2d(Vs)
            out = mod(PT._stereo(Vs, c, e1, e2))
            out[Vs @ c < np.cos(np.radians(max(3 * R_ok, 20.0)))] = np.nan     # the fit holds near the star only
            return out
        return pred, p1, info
    return None


# ------------------------------------------------------------------------------------------------ solve
def solve(img, T=None, seed=None, log=print, V=None, Pd=None, seed_kind="clicks"):
    """Tile map of a base picture.  seed: None (blind: starts from four-star patterns, patterns.py; if none grows,
    the window solve), or a predictor function sky -> px plus a centre pixel.  Returns BaseMap, report."""
    H, W = img.shape[:2]
    if Pd is None:
        Pd, _ = base_stars(img)
        log(f"base {W} x {H} px: {len(Pd)} stars found")
    if V is None:
        V = base_list()
    rep = dict(stars=int(len(Pd)), T=T)
    if seed is None:
        import patterns as PT
        stats, tried = [], []
        # up to three starts from different parts of the picture first: the tile size follows the smallest local
        # scale among them, so that no tile spans much more than 16 deg where the picture is less magnified
        # (a start near the magnified top of a Mercator panorama alone gave 1152-px tiles, 23 deg lower down)
        starts = list(PT.find_seeds(Pd, img.shape, start_list(V), log=log, stats=stats, max_seeds=3,
                                    threads=min(8, os.cpu_count() or 1)))
        if starts and T is None:
            kmin = min(info["px_per_deg"] for *_, info in starts)
            T = int(np.clip(np.round(kmin * 16 / 64) * 64, 384, 1536))
            log(f"tile size {T} px (smallest local scale of {len(starts)} starts: {kmin:.1f} px/deg)")
        for pred, centre, info in starts:
            tried.append(info)
            bm, r2 = solve(img, T=T, seed=(pred, centre), log=log, V=V, Pd=Pd, seed_kind="patterns")
            if bm is not None and bm.tiles:
                r2["seed"] = dict(kind="patterns", used=info, starts_tried=len(tried), search=stats)
                return bm, r2
            log("  this start did not grow into a solved tile; trying the next")
        rep["seed"] = dict(kind="patterns", pattern_starts=tried, pattern_search=stats)
        pred, centre = None, None
        if os.environ.get("BASEMAP_WINDOW_FALLBACK"):     # the first blind solve (one lens over a window), for comparisons
            log("  no start from star patterns" + (" grew" if tried else "") + "; trying the window solve")
            pred, centre, wrep = window_seed(Pd, img.shape, log)
            rep["seed"] = dict(kind="window", windows=wrep, pattern_starts=tried, pattern_search=stats)
    else:
        pred, centre = seed
        rep["seed"] = dict(kind=seed_kind)
    if pred is None:
        rep["ok"] = False
        rep["why"] = ("no start found from patterns of four stars" + (" that grows into a solved tile" if rep["seed"].get("pattern_starts") else "")
                      + "; give two stars by clicking")
        return None, rep
    if T is None:                          # tile about 16 deg wide: enough list stars for the quadratic terms
        c0 = invert_predictor(pred, centre, V)
        k = np.nan
        if c0 is not None:
            _, e1, _ = basis(c0)
            k = np.linalg.norm(pred(c0 + 1e-3 * e1)[0] - pred(c0)[0]) / 1e-3
        T = int(np.clip(np.round(k * np.radians(16) / 64) * 64, 384, 1536)) if np.isfinite(k) else 768
        log(f"tile size {T} px (local scale {k:.0f} px/rad)")
    rep["T"] = T
    bm = BaseMap(img.shape, T)
    margin = T // 4
    # tiles near the seed centre first; each next tile predicted by its best solved neighbour
    from heapq import heappush, heappop
    q0 = (int(centre[1] // T), int(centre[0] // T))
    heap, tried, reports = [], {}, {}
    counter, phase, k_ref = [0], [1], None

    def push(key, src, prio):
        if key in bm.tiles or tried.get((key, phase[0]), 0) >= 3:
            return
        counter[0] += 1
        heappush(heap, (prio, counter[0], key, src))

    push(q0, None, 0.0)                     # the tile holding the seed centre, from the seed
    # if that tile fails (mostly ground, an edge), the 3 neighbours nearest to the seed centre, one at a time
    seed_next = sorted(((q0[0] + dy, q0[1] + dx) for dy in (-1, 0, 1) for dx in (-1, 0, 1)
                        if (dy or dx) and 0 <= q0[0] + dy < bm.ny and 0 <= q0[1] + dx < bm.nx),
                       key=lambda k: float(np.hypot(*(bm.centre_px(*k) - np.asarray(centre, float)))))[:3]
    last_seed = [q0]
    boxes = {}
    by_y = np.argsort(Pd[:, 1])
    ys, xs = Pd[by_y, 1], Pd[by_y, 0]

    def stars_in(box):                       # the detected stars inside a box, brightest first: fit_tile need not look at all of them
        k = slice(np.searchsorted(ys, box[1]), np.searchsorted(ys, box[3]))
        return Pd[np.sort(by_y[k][(xs[k] >= box[0]) & (xs[k] < box[2])])]
    # Two passes.  1: all position tolerances as tuned for sharp stars (tol = 1).  2: tiles still unsolved next to a
    # solved one, with the tolerances x tol = (local scale / typical scale of the tiles of pass 1), 1.2 <= tol <= 3.
    # A panorama resamples its frames: where its scale (px per degree) is larger, the stars are wider in proportion
    # and their centres less sharp (the top of group02: 89 vs 52 px/deg, star positions good to ~3 px, not 1.5).
    while True:
        while heap:
            prio, _, key, src = heappop(heap)
            if src is None:
                last_seed[0] = key
            is_seed = src is None
            predictor = pred if is_seed else bm.tiles[src].fwd2
            if key in bm.tiles:
                continue
            iy, ix = key
            cpx = bm.centre_px(iy, ix)
            box = (ix * T - margin, iy * T - margin, min((ix + 1) * T, W) + margin, min((iy + 1) * T, H) + margin)
            # centre direction of the tile: invert the predictor numerically around the centre pixel
            c = invert_predictor(predictor, cpx, V)
            if c is None:
                continue
            tol = 1.0
            if phase[0] == 2:
                tol = float(np.clip(local_scale(predictor, c) / k_ref, 1.0, 3.0))
                if not np.isfinite(tol) or (tol < 1.2 and tried.get((key, 1), 0)):
                    continue
            tried[(key, phase[0])] = tried.get((key, phase[0]), 0) + 1
            sel = V @ c > np.cos(np.radians(25))
            q = predictor(V[sel])
            if is_seed:                       # the seed may be off in scale and rotation by tens of percent / degrees
                tile, r = fit_tile(c, V[sel], stars_in(box), q, box, scales=1.01 ** np.arange(-24, 25), angles=np.arange(-12, 12.25, 0.75),
                                   search=80, pivot=centre)
            else:
                piv = (cpx + bm.centre_px(*src)) / 2          # start matching on the side next to the solved tile
                tile, r = fit_tile(c, V[sel], stars_in(box), q, box, scales=(0.97, 1.0, 1.03), angles=(-2.0, 0.0, 2.0), pivot=piv, tol=tol)
            matched = r.pop("matched", None)
            if phase[0] == 2:
                r = dict(r, tol=tol, first_pass=reports.get(key, {}).get("why"))
            reports[key] = r
            if tile is None or tile.rms > 1.8 * tol or tile.n < MIN_STARS or (tile.ho_rms is not None and tile.ho_rms > 2.0 * tol):
                r.setdefault("why", "too few stars or rms too large")
                continue
            if not is_seed:                     # must agree with the tile it was predicted from, over their overlap
                dis = overlap_disagreement(tile, box, bm.tiles[src], boxes[src], V)
                r["agreement_with_neighbour_px"] = dis
                f = max(tol, bm.tiles[src].tol)
                if dis is not None and (dis[0] > AGREE_MED * f or dis[1] > AGREE_P90 * f):
                    r["why"] = f"disagrees with tile {src}: median {dis[0]:.1f} px, p90 {dis[1]:.1f} px"
                    continue
            bm.tiles[key] = tile
            boxes[key] = box
            for dy, dx in ((0, 1), (1, 0), (0, -1), (-1, 0), (1, 1), (1, -1), (-1, 1), (-1, -1)):
                k2 = (iy + dy, ix + dx)
                if 0 <= k2[0] < bm.ny and 0 <= k2[1] < bm.nx and k2 not in bm.tiles:
                    push(k2, key, prio + 1 + 0.01 * tried.get((k2, phase[0]), 0) - 1e-3 * tile.n)
        if not bm.tiles and seed_next:              # the seed's tile failed: a neighbour, from the same seed
            k2 = seed_next.pop(0)
            log(f"  first tile {last_seed[0]} failed ({reports.get(last_seed[0], {}).get('why')}); trying tile {k2} from the same start")
            push(k2, None, 0.0)
            continue
        if phase[0] == 2 or not bm.tiles or os.environ.get("BASEMAP_ONE_PASS"):
            break
        ks = [local_scale(t.fwd, t.inv(t.pc[None])[0]) for t in bm.tiles.values()]
        k_ref = float(np.nanmedian(ks))
        n1 = len(bm.tiles)
        phase[0] = 2
        for (iy, ix), t in list(bm.tiles.items()):
            for dy, dx in ((0, 1), (1, 0), (0, -1), (-1, 0), (1, 1), (1, -1), (-1, 1), (-1, -1)):
                k2 = (iy + dy, ix + dx)
                if 0 <= k2[0] < bm.ny and 0 <= k2[1] < bm.nx and k2 not in bm.tiles:
                    push(k2, (iy, ix), 1.0 - 1e-3 * t.n)
    if phase[0] == 2:
        added = [k for k, t in bm.tiles.items() if t.tol > 1.0]
        rep["second_pass"] = dict(k_ref_px_per_deg=k_ref * np.pi / 180, tiles_added=len(added))
        log(f"second pass, tolerances x (local scale / {k_ref * np.pi / 180:.0f} px/deg): {len(added)} more tiles"
            + (f" (x{min(bm.tiles[k].tol for k in added):.1f}-{max(bm.tiles[k].tol for k in added):.1f})" if added else ""))
    # consistency pass: a tile that disagrees with most of its solved neighbours is dropped (repeat until stable)
    dropped, agree = [], {}
    while not os.environ.get("BASEMAP_KEEP_ALL"):
        worst, worst_bad = None, 0
        for key in list(bm.tiles):
            iy, ix = key
            nb = [(iy + a, ix + b) for a in (-1, 0, 1) for b in (-1, 0, 1) if (a or b) and (iy + a, ix + b) in bm.tiles]
            bad = 0
            for k2 in nb:
                if (key, k2) not in agree:                      # tiles only leave: a pair's numbers stay the same
                    agree[key, k2] = overlap_disagreement(bm.tiles[key], boxes[key], bm.tiles[k2], boxes[k2], V)
                dis = agree[key, k2]
                f = max(bm.tiles[key].tol, bm.tiles[k2].tol)
                if dis is not None and (dis[0] > AGREE_MED * f or dis[1] > AGREE_P90 * f):
                    bad += 1
            if bad >= 2 and bad * 2 >= len(nb) and bad > worst_bad:
                worst, worst_bad = key, bad
        if worst is None:
            break
        dropped.append([*worst, worst_bad])
        reports.setdefault(worst, {})["why"] = f"dropped: disagrees with {worst_bad} neighbours"
        del bm.tiles[worst]
    if dropped:
        log(f"dropped {len(dropped)} tiles that disagree with their neighbours: {[tuple(d[:2]) for d in dropped]}")
    rep["dropped"] = dropped
    n = len(bm.tiles)
    rms = [t.rms for t in bm.tiles.values()]
    ho = [t.ho_rms for t in bm.tiles.values() if t.ho_rms is not None]
    rep.update(ok=n > 0, tiles_solved=n, tiles_total=bm.nx * bm.ny, rms_median=float(np.median(rms)) if rms else None,
               holdout_rms_median=float(np.median(ho)) if ho else None,
               tiles={f"{k[0]},{k[1]}": v for k, v in reports.items()})
    if n == 0:                              # say why the first tile (around the seed) failed
        r0 = reports.get(q0, {})
        rep["why"] = ("no tile could be fitted around the " + {"clicks": "clicked stars", "patterns": "star-pattern start"}.get(
                      seed_kind, "solved window") if seed is not None else "no tile could be fitted around the solved window")
        rep["why"] = (rep["why"]
                      + (f": {r0.get('why')}" if r0.get("why") else ""))
    log(f"tiles solved {n} of {bm.nx * bm.ny}; fit rms median {rep['rms_median'] or 0:.2f} px, "
        f"hold-out rms median {rep['holdout_rms_median'] or 0:.2f} px")
    return bm, rep


def local_scale(pred, c, h=1e-4):
    """Local scale (px per radian) of a sky -> pixel predictor at direction c: sqrt |det J| (geometric mean)."""
    c, e1, e2 = basis(np.asarray(c, float))
    q0, qa, qb = pred(np.stack([c, c + h * e1, c + h * e2]))
    d = abs(np.linalg.det(np.c_[qa - q0, qb - q0] / h))
    return float(np.sqrt(d)) if np.isfinite(d) and d > 0 else np.nan


def invert_predictor(pred, p, V, tol=0.05):
    """Sky direction that the predictor maps to pixel p: start at the list star nearest to p, then Newton steps
    in the tangent plane."""
    k = pred.__self__.nearest(V, p) if getattr(pred, "__func__", None) is Tile.fwd2 else None
    if k is None:
        Q = pred(V)
        ok = np.isfinite(Q).all(1)
        if not ok.any():
            return None
        k = np.nonzero(ok)[0][np.argmin(np.linalg.norm(Q[ok] - p, axis=1))]
    v = V[k].copy()
    for _ in range(8):
        c, e1, e2 = basis(v)
        h = 1e-4
        q0 = pred(v)[0]
        J = np.c_[(pred(v + h * e1)[0] - q0) / h, (pred(v + h * e2)[0] - q0) / h]
        if not np.isfinite(J).all() or abs(np.linalg.det(J)) < 1e-9:
            return None
        dg = np.linalg.solve(J, p - q0)
        v = v + dg[0] * e1 + dg[1] * e2
        v /= np.linalg.norm(v)
        if np.linalg.norm(dg) * np.sqrt(abs(np.linalg.det(J))) < tol:
            break
    return v


# ------------------------------------------------------------------------------------- local star fit
class LocalFit:
    """Correction of the tile map near one point (a meteor), fitted to the stars there.
        p_base = p_map + a + A (p_map - q0)          (affine; A = 0 when the stars are few)
    p_map is the tile map's prediction (sky_to_pix, trusted or not).  This is the step the 2026-12-17 panorama
    placement used at each meteor (local fit within ~600 px, median 0.76 px), started here from the tile map
    instead of a whole-picture projection formula."""

    def __init__(self, q0, a, A, n, rms, med, radius):
        self.q0, self.a, self.A = np.asarray(q0, float), np.asarray(a, float), np.asarray(A, float)
        self.n, self.rms, self.med, self.radius = int(n), float(rms), float(med), float(radius)

    def to_dict(self):
        return dict(q0=self.q0.tolist(), a=self.a.tolist(), A=self.A.tolist(), n=self.n, rms=self.rms, med=self.med,
                    radius=self.radius)

    @classmethod
    def from_dict(cls, d):
        return cls(d["q0"], d["a"], d["A"], d["n"], d["rms"], d["med"], d["radius"])

    def fwd(self, q):
        """map pixels -> base pixels"""
        q = np.atleast_2d(q)
        return q + self.a + (q - self.q0) @ self.A.T

    def inv(self, p):
        """base pixels -> map pixels"""
        p = np.atleast_2d(p)
        M = np.eye(2) + self.A
        return self.q0 + (p - self.q0 - self.a) @ np.linalg.inv(M).T


def local_fit(bm, centre, Pd, V, radius=600, min_stars=25, max_rms=1.6, path=None, path_r=250, path_min=4):
    """Fit the local correction at `centre` (base px) from list stars V (brightest first) and detections Pd (brightest
    first).  The fit is anchored at the centre and grown outward (250 -> 350 -> 450 -> radius px), so a corner
    where the tile map is off is corrected for the meteor itself, not outvoted by the rest of the circle.
    path: the meteor's predicted base pixels; each point needs >= path_min matched stars within path_r px.
    The NEAR_STARS brightest list stars of the circle are used.  Proof of the result: of those within 350 px of the
    meteor, a share of at least MIN_SHARE and 3 x chance + 0.1 must have a detected star within 2 px (chance: the
    same share with the list stars moved by 20-27 px in four directions).
    Returns (LocalFit or None, report)."""
    centre = np.asarray(centre, float)
    # where the tile map was solved with wider tolerances (magnified part, wider stars), all radii here grow by the
    # same factor: match radii because the star centres are less sharp, regions because the list stars are sparser
    # per pixel there (the same sky area holds the same number of list stars)
    tol = bm.tiles[min(bm.tiles, key=lambda k: np.linalg.norm(bm.tiles[k].pc - centre))].tol
    radius, path_r = radius * tol, path_r * tol
    v0 = bm.pix_to_sky(centre[None])[0]
    key = min(bm.tiles, key=lambda k: np.linalg.norm(bm.tiles[k].pc - centre))
    if not np.isfinite(v0).all():                      # outside trusted tiles: predict from the nearest tile anyway
        v0 = bm.tiles[key].inv(centre[None])[0]
    reach = np.clip(np.degrees(1.5 * radius / bm.tiles[key].px_per_rad()), 16, 30)          # deg, holds the whole circle
    sel = V @ v0 > np.cos(np.radians(reach))
    q = bm.sky_to_pix(V[sel], trusted_only=False)
    k = np.isfinite(q).all(1) & (np.hypot(*(q - centre).T) < radius)
    if k.sum() < min_stars:
        return None, dict(why=f"{int(k.sum())} list stars near")
    q = q[k][:NEAR_STARS]
    dist = np.hypot(*(q - centre).T)
    near = np.nonzero(np.abs(Pd[:, 1] - centre[1]) < radius + 30 * tol)[0]             # first by rows: cheaper with 500 000 stars
    near = near[np.hypot(*(Pd[near] - centre).T) < radius + 30 * tol]
    Pf = Pd[near][:max(60, 5 * len(q))]
    Pb = Pf[:max(30, int(2.5 * len(q)))]
    core = dist < 250 * tol
    if core.sum() < 8:
        return None, dict(why=f"{int(core.sum())} list stars within {250 * tol:.0f} px of the meteor")
    sh, _ = _mode_shift(q[core], Pb, 40 * tol)
    a, A = sh.copy(), np.zeros((2, 2))
    m, j = None, None
    for rad, region, P in ((5.0, 250 * tol, Pb), (4.0, 350 * tol, Pb), (4.0, 450 * tol, Pb), (4.0, radius, Pb), (3.0, radius, Pf),
                           (2.5, radius, Pf), (2.0, radius, Pf)):
        rad = rad * tol
        cur = q + a + (q - centre) @ A.T
        d, j = cKDTree(P).query(cur, distance_upper_bound=rad)
        m = np.isfinite(d) & (dist < region)
        if m.sum():
            _, first = np.unique(j[m], return_index=True)
            mm = np.zeros_like(m)
            mm[np.nonzero(m)[0][first]] = True
            m = mm
        need = 8 if region <= 250 * tol else min_stars
        if m.sum() < need:
            return None, dict(why=f"{int(m.sum())} stars matched within {rad:.1f} px and {region:.0f} px of the meteor",
                              shift=sh.tolist())
        if m.sum() >= 15:
            X = np.c_[np.ones(m.sum()), q[m] - centre]
            Cf, *_ = np.linalg.lstsq(X, P[j[m]] - q[m], rcond=None)
            a, A = Cf[0], Cf[1:].T
        else:
            a, A = np.median(P[j[m]] - q[m], axis=0), np.zeros((2, 2))
    Pm = P[j[m]]
    e = q[m] + a + (q[m] - centre) @ A.T - Pm
    r = np.hypot(*e.T)
    lf = LocalFit(centre, a, A, m.sum(), float(np.sqrt((r ** 2).mean())), float(np.median(r)), radius)
    rep = dict(n=lf.n, rms=lf.rms, med=lf.med, shift=np.asarray(a).tolist(), list_stars=int(k.sum()), tol=tol)
    way = lf.fwd(np.asarray(path, float))[::10] if path is not None else centre[None]
    cur = q + a + (q - centre) @ A.T
    cur = cur[(cur > 8).all(1) & (cur < np.array([bm.W, bm.H]) - 8).all(1)
              & (np.hypot(*(cur[:, None] - way[None]).transpose(2, 0, 1)).min(1) < 350 * tol)]
    tr = cKDTree(Pf)
    found = lambda s: float((tr.query(cur + np.asarray(s) * tol)[0] < 2 * tol).mean()) if len(cur) else 0.0
    share, chance = found((0, 0)), float(np.mean([found(s) for s in ((17, -11), (-23, 9), (8, 25), (-14, -19))]))
    rep.update(share=share, chance=chance, share_of=int(len(cur)))
    if len(cur) < 8 or share < max(MIN_SHARE, 3 * chance + 0.1):
        rep["why"] = f"only {100 * share:.0f} % of the {len(cur)} list stars near the meteor found (chance {100 * chance:.0f} %)"
        return None, rep
    if lf.rms > max_rms * tol:
        rep["why"] = f"local fit rms {lf.rms:.2f} px"
        return None, rep
    if path is not None:                               # stars must surround the meteor itself, not only the circle
        pp = lf.fwd(np.asarray(path, float))
        cnt = [int((np.hypot(*(Pm - p).T) < path_r).sum()) for p in pp]
        rep["stars_near_path_min"] = int(min(cnt))
        if min(cnt) < path_min:
            rep["why"] = f"only {min(cnt)} matched stars within {path_r} px of a point of the meteor"
            return None, rep
    return lf, rep


# --------------------------------------------------------------------- one projection for the whole picture
# 2026-12-28, version 1.3.2.  A stitched panorama has jumps of some px at its seams.  A tile that lies on a seam fits neither side, stays
# unsolved, and the tiles beyond it are predicted wrongly (docs/version_1_3_2.md).  The picture as a whole still follows the one formula with
# which PTGui, Hugin or Photoshop made it.  This formula is found from the solved tiles, and the stars near a meteor then give only the small
# rest.  It is used for the meteors that the tile map alone cannot place.
class Projection:
    """The picture as one projection of the sky:  d = K v (camera directions: x right, y down, z ahead),
        round      R = f tan(k th) / k,  f th (k = 0),  f sin(k th) / k (k < 0),  along the direction (dx, dy); th: angle from z
                   k = 1 rectilinear, 0.5 stereographic, 0 equidistant fisheye, -0.5 equisolid, -1 orthographic
        cylinder   X = f A,  Y = f tan(k h) / k      A: azimuth, h: height; k = 1 cylindrical, 0 equirectangular
        mercator   X = f A,  Y = f ln tan(pi/4 + h/2)
        panini     X = f S sin A,  Y = f S tan h,  S = (k + 1) / (k + cos A)
        pixel = (cx, cy) + turn(t) (m X, a Y)          a: height scale, m = -1: mirrored picture
    It has the two functions of BaseMap that the later steps ask for: sky_to_pix, pix_to_sky."""
    KINDS = dict(round=(-0.98, 1.0), cylinder=(-0.98, 1.0), mercator=(0.0, 0.0), panini=(0.0, 2.0))         # range of k

    def __init__(self, kind, rot, f, cx, cy, k=0.0, a=1.0, t=0.0, m=1, info=None):
        from scipy.spatial.transform import Rotation
        self.kind, self.rot, self.m, self.info = kind, np.asarray(rot, float), int(m), dict(info or {})
        self.f, self.cx, self.cy, self.k, self.a, self.t = (float(x) for x in (f, cx, cy, k, a, t))
        self.K = Rotation.from_rotvec(self.rot).as_matrix()

    def to_dict(self):
        return dict(kind=self.kind, rot=self.rot.tolist(), m=self.m, info=self.info, **{n: getattr(self, n) for n in ("f", "cx", "cy", "k", "a", "t")})

    @classmethod
    def from_dict(cls, d):
        return cls(**d)

    def name(self):
        if self.kind == "round":
            near = {"rectilinear": 1.0, "stereographic": 0.5, "equidistant (fisheye)": 0.0, "equisolid (fisheye)": -0.5, "orthographic": -1.0}
        elif self.kind == "cylinder":
            near = {"cylindrical": 1.0, "equirectangular": 0.0}
        else:
            return {"mercator": "Mercator", "panini": "Panini (Vedutismo)"}[self.kind]
        n = min(near, key=lambda q: abs(near[q] - self.k))
        return n if abs(near[n] - self.k) < 0.04 else f"between projections, nearest {n}"

    @staticmethod
    def _law(k, u):
        return np.tan(k * u) / k if k > 1e-6 else np.sin(k * u) / k if k < -1e-6 else u

    @staticmethod
    def _unlaw(k, r):
        return np.arctan(k * r) / k if k > 1e-6 else np.arcsin(np.where(np.abs(k * r) <= 1, k * r, np.nan)) / k if k < -1e-6 else r

    def sky_to_pix(self, V, iters=None, trusted_only=None):
        x, y, z = (np.atleast_2d(np.asarray(V, float)) @ self.K.T).T
        k, half = self.k, np.pi / 2
        with np.errstate(divide="ignore", invalid="ignore"):
            if self.kind == "round":
                h = np.hypot(x, y)
                th = np.arctan2(h, z)
                r = np.where((np.abs(k) * th < half - 0.02) & (th < 3.1), self._law(k, th), np.nan) / np.maximum(h, 1e-12)
                X, Y = r * x, r * y
            else:
                A, h = np.arctan2(x, z), np.arcsin(np.clip(y, -1, 1))
                if self.kind == "cylinder":
                    X, Y = A, np.where(np.abs(k * h) < half - 0.02, self._law(k, h), np.nan)
                elif self.kind == "mercator":
                    X, Y = A, np.where(np.abs(h) < half - 0.005, np.arctanh(np.clip(y, -1 + 1e-12, 1 - 1e-12)), np.nan)
                else:
                    S = np.where(k + np.cos(A) > 0.05, (k + 1) / (k + np.cos(A)), np.nan)
                    X, Y = S * np.sin(A), np.where(np.abs(h) < half - 0.05, S * np.tan(h), np.nan)
        X, Y, c, s = self.m * self.f * X, self.a * self.f * Y, np.cos(self.t), np.sin(self.t)
        return np.stack([self.cx + c * X - s * Y, self.cy + s * X + c * Y], -1)

    def rays(self, P):
        """Pixels -> camera directions; NaN where the projection has no point."""
        p = np.atleast_2d(np.asarray(P, float)) - (self.cx, self.cy)
        c, s, k = np.cos(self.t), np.sin(self.t), self.k
        X, Y = (c * p[:, 0] + s * p[:, 1]) * self.m / self.f, (-s * p[:, 0] + c * p[:, 1]) / (self.a * self.f)
        with np.errstate(divide="ignore", invalid="ignore"):
            if self.kind == "round":
                r = np.hypot(X, Y)
                th = self._unlaw(k, r)
                th = np.where(th < np.pi, th, np.nan)
                q = np.sin(th) / np.maximum(r, 1e-12)
                return np.stack([q * X, q * Y, np.cos(th)], -1)
            if self.kind == "cylinder":
                A, h = X, self._unlaw(k, Y)
                h = np.where(np.abs(h) <= np.pi / 2, h, np.nan)
            elif self.kind == "mercator":
                A, h = X, np.arcsin(np.tanh(Y))
            else:
                q = (X / (k + 1)) ** 2
                ca = (-q * k + np.sqrt(q * q * k * k - (q + 1) * (q * k * k - 1))) / (q + 1)
                A = np.arctan2(X * (k + ca) / (k + 1), ca)
                h = np.arctan(Y * (k + ca) / (k + 1))
            A = np.where(np.abs(A) <= np.pi, A, np.nan)
        return np.stack([np.cos(h) * np.sin(A), np.sin(h), np.cos(h) * np.cos(A)], -1)

    def pix_to_sky(self, P, trusted_only=None):
        return self.rays(P) @ self.K


GUIDE_MED = 0.25         # deg: a projection is used when the solved tiles lie this near to it (median)


def tile_samples(bm, most=800):
    """Pixels and their directions at the trusted cells of all tiles, inside the picture; about `most` in all."""
    P, D, per_tile = [], [], int(np.clip(most // max(len(bm.tiles), 1), 4, 16))
    for t in bm.tiles.values():
        iy, ix = np.nonzero(t.cover)
        p = t.pc + t.S * ((np.stack([ix, iy], -1) + 0.5) * 2 / t.NC - 1)
        p = p[(np.abs(p - t.pc) < 0.8 * t.S).all(1) & (p >= 0).all(1) & (p < (bm.W, bm.H)).all(1)]
        p = p[np.unique(np.linspace(0, len(p) - 1, per_tile).round().astype(int))] if len(p) else p
        P.append(p)
        D.append(t.inv(p) if len(p) else np.zeros((0, 3)))
    return np.vstack(P), np.vstack(D)


def find_projection(P, D, size, log=None):
    """The projection (class Projection) that fits the pixels P with sky directions D best, or None.
    Start: for every kind, a grid over centre, focal length and k; the rotation that belongs to each of them has a closed form (Kabsch).
    Then a least-squares fit in px of all its numbers from the best starts, with a loss that lets wrong tiles have little weight."""
    from scipy.optimize import least_squares
    from scipy.spatial.transform import Rotation
    W, H = size
    if len(P) < 40:
        return None
    d, i = cKDTree(P).query(P, k=min(7, len(P)))                                        # px per rad, and mirrored or not, from neighbours
    ang = 2 * np.arcsin(np.clip(np.linalg.norm(D[i[:, 1:]] - D[:, None], axis=2) / 2, 0, 1))
    ppr = float(np.median(d[:, 1:] / np.maximum(ang, 1e-9)))
    a, b, c = D, D[i[:, 1]], D[i[:, 2]]
    turn = np.sign(np.einsum("ni,ni->n", a, np.cross(b - a, c - a))) * np.sign((P[i[:, 1]] - P)[:, 0] * (P[i[:, 2]] - P)[:, 1] - (P[i[:, 1]] - P)[:, 1] * (P[i[:, 2]] - P)[:, 0])
    m = 1 if turn.sum() >= 0 else -1
    rng = np.random.default_rng(0)
    few = rng.choice(len(P), min(80, len(P)), replace=False)
    pf, df = P[few], D[few]
    far = max(W, H)

    def start(q):
        """Score (median angle, rad) and rotation of the trial q."""
        r = q.rays(pf)
        ok = np.isfinite(r).all(1)
        if ok.sum() < 0.9 * len(pf):
            return 9.0, None
        U, _, Vt = np.linalg.svd(r[ok].T @ df[ok])
        K = U @ np.diag([1, 1, np.sign(np.linalg.det(U @ Vt))]) @ Vt
        return float(np.median(np.linalg.norm(r[ok] @ K - df[ok], axis=1))), K
    trials = []
    fs = ppr * 1.25 ** np.arange(-6, 3)
    for k in (1.0, 0.75, 0.5, 0.25, 0.0, -0.5):
        trials += [Projection("round", np.zeros(3), f, W / 2 + u * far, H / 2 + v * far, k=k, m=m) for f in fs
                   for u in (-0.4, -0.2, 0, 0.2, 0.4) for v in (-0.6, -0.4, -0.2, 0, 0.2, 0.4, 0.6)]
    for t in (0.0, np.pi / 2):                                                          # upright, and lying on its side (transverse)
        cs = [(W / 2, H / 2 + v * far) if not t else (W / 2 + v * far, H / 2) for v in np.linspace(-1, 1, 17)]
        trials += [Projection(kd, np.zeros(3), f, *c0, k=k, t=t, m=m) for kd, k in (("cylinder", 0.0), ("cylinder", 1.0), ("mercator", 0.0)) for f in fs for c0 in cs]
        trials += [Projection("panini", np.zeros(3), f, *((c0[0] + u * far, c0[1]) if not t else (c0[0], c0[1] + u * far)), k=1.0, t=t, m=m)
                   for f in fs for c0 in cs[::2] for u in (-0.2, 0, 0.2)]
    scored = {}
    for q in trials:
        e, K = start(q)
        if K is not None:
            scored.setdefault((q.kind, round(q.t, 2)), []).append((e, q, K))
    best, table = None, []
    for (kind, t0), v in scored.items():
        v.sort(key=lambda x: x[0])
        lo, hi = Projection.KINDS[kind]
        free_k, free_t = hi > lo, kind != "round"

        def make(x):
            # cylinders: moving the picture along the azimuth is the same as turning the sky, so that centre stays where it is
            return Projection(kind, x[:3], np.exp(x[3]) * ppr, x[4] * far, x[5] * far, k=np.clip(x[6], lo, hi) if free_k else q0.k, a=np.exp(x[7]), t=t0 + (x[8] if free_t else 0.0), m=m)

        def rest(x, p=P, v=D):
            g = make(x)
            e = np.nan_to_num(g.sky_to_pix(v) - p, nan=far).clip(-far, far) / (0.1 * ppr * np.pi / 180)           # in tenths of a degree
            hold = [1e-3 * (x[4] - q0.cx / far), 1e-3 * (x[5] - q0.cy / far)]                                        # (a number without effect stays)
            return np.r_[e.ravel(), hold]
        for e, q0, K in v[:3]:
            x0 = np.r_[Rotation.from_matrix(K).as_rotvec(), np.log(q0.f / ppr), q0.cx / far, q0.cy / far, np.clip(q0.k, lo + 1e-3, hi - 1e-3) if free_k else 0, 0, 0]
            try:
                x = least_squares(lambda x: rest(x, pf, df), x0, loss="soft_l1", x_scale=np.r_[1, 1, 1, 1, 1, 1, 1, 1, 1] * 0.05, max_nfev=60).x
                x = least_squares(rest, x, loss="soft_l1", x_scale=np.full(9, 0.05), max_nfev=40).x
            except (ValueError, np.linalg.LinAlgError):
                continue
            g = make(x)
            r = np.linalg.norm(np.nan_to_num(g.sky_to_pix(D) - P, nan=far), axis=1)
            table.append((float(np.median(r)), float(np.percentile(r, 80)), g))
    if not table:
        return None
    table.sort(key=lambda q: q[0] + q[1])
    med, p80, best = table[0]
    best.info = dict(med_px=med, p80_px=p80, px_per_deg=ppr * np.pi / 180, samples=len(P))
    if log:
        seen = {}
        for a_, b_, g in table:
            seen.setdefault((g.kind, round(g.t)), f"{g.kind}{' on its side' if round(g.t) else ''} {a_:.1f}")
        log(f"projection of the whole picture: {best.name()} (k = {best.k:.3f}), {med:.1f} px from the solved tiles (median), 80 % within {p80:.1f} px"
            f"; the other kinds: {', '.join(list(seen.values())[1:])}")
    if med > GUIDE_MED * best.info["px_per_deg"]:
        if log:
            log(f"  not used: more than {GUIDE_MED} deg off; meteors are placed by the tiles only")
        return None
    return best


class GuidedFit:
    """What the stars near one meteor add to the projection:  p = q + offset(q),  q = Projection.sky_to_pix(v).
    Along the meteor there is a point every `step` px.  Each has its own local fit  a + A (q - point)  from the stars around it, and
    offset(q) goes smoothly from one to the next (cubic B-spline weights in the position along the meteor).  So it follows the slow
    stitching errors of a panorama, and it passes a seam, where the picture jumps, within about two steps.  Same functions as LocalFit."""

    def __init__(self, o, ax, step, a, A, n, rms, med, projection):
        self.o, self.ax, self.step = np.asarray(o, float), np.asarray(ax, float), float(step)        # points at o + j step ax[0] + (their own distance across)
        self.a, self.A = np.asarray(a, float), np.asarray(A, float)                                 # a at the point (position along, 0)
        self.n, self.rms, self.med, self.projection = int(n), float(rms), float(med), projection

    def to_dict(self):
        return dict(o=self.o.tolist(), ax=self.ax.tolist(), step=self.step, a=self.a.tolist(), A=self.A.tolist(), n=self.n, rms=self.rms, med=self.med,
                    projection=self.projection.to_dict())

    @classmethod
    def from_dict(cls, d):
        return cls(**dict(d, projection=Projection.from_dict(d["projection"])))

    def offset(self, q):
        q = np.atleast_2d(np.asarray(q, float))
        J, out = len(self.a), np.zeros(q.shape)
        x = np.clip(((q - self.o) @ self.ax[0]) / self.step, 0, J - 1)
        i = np.minimum(np.floor(x).astype(int), max(J - 2, 0))
        f = x - i
        for d, w in ((-1, (1 - f) ** 3 / 6), (0, (3 * f ** 3 - 6 * f ** 2 + 4) / 6), (1, (-3 * f ** 3 + 3 * f ** 2 + 3 * f + 1) / 6), (2, f ** 3 / 6)):
            j = np.clip(i + d, 0, J - 1)
            r = q - self.o - (j * self.step)[:, None] * self.ax[0]
            out += w[:, None] * (self.a[j] + np.einsum("nij,nj->ni", self.A[j], r))
        return out

    def fwd(self, q):
        return np.atleast_2d(q) + self.offset(q)

    def inv(self, p):
        p = np.atleast_2d(np.asarray(p, float))
        q = p - self.offset(p)
        for _ in range(8):                                                      # the offset changes by a few px in 100: each round gives more than one digit
            q = p - self.offset(q)
        return q


def saved_fit(d, bm):
    """The map and the star fit of a saved state: (tile map, LocalFit) or (projection, GuidedFit)."""
    if "projection" in d:
        g = GuidedFit.from_dict(d)
        return g.projection, g
    return bm, LocalFit.from_dict(d)


def one_side(bm, sky):
    """For a meteor that crosses the left and right edge of a 360 deg picture: the longer part, as shares (a, b) of its length.  Else None."""
    g = bm.projection()
    p = g.sky_to_pix(sky) if g is not None else np.zeros((0, 2))
    if len(p) < 4 or not np.isfinite(p).all():
        return None
    cut = np.nonzero(np.hypot(*np.diff(p, axis=0).T) > 0.5 * min(bm.W, bm.H))[0]
    if len(cut) != 1:
        return None
    n = len(p) - 1
    a, b = (0, cut[0]) if 2 * cut[0] >= n else (cut[0] + 1, n)
    ok = np.nonzero((np.minimum(p, (bm.W, bm.H) - p) > 20).all(1)[a:b + 1])[0]     # it ends 20 px before the edge: the stars may still move it a little
    return ((a + ok[0]) / n, (a + ok[-1]) / n) if len(ok) > 4 else None


def weakest(place, path, sky, Pd, V, tol=1.0, r=200):
    """The share of list stars found at the worst part of a placed meteor: at each point of `path`, of the list stars within r px, those with a
    found star within 2 px.  place: function sky -> pixels of the placement.  About 0.9 everywhere for a right one; near 0 at one end when the
    picture has a seam there and the fit holds on one side only."""
    r = r * tol
    s = np.r_[0, np.cumsum(np.hypot(*np.diff(path, axis=0).T))]
    pts = np.stack([np.interp(np.linspace(0, s[-1], max(3, int(s[-1] / 60) + 1)), s, path[:, i]) for i in (0, 1)], -1)
    way, arc = cKDTree(pts), np.arccos(np.clip(sky[0] @ sky[-1], -1, 1))
    q = place(V[V @ sky[len(sky) // 2] > np.cos(min(arc / 2 + 4 * r * arc / max(s[-1], 1), 1.4))])
    q = q[np.isfinite(q).all(1)]
    q = q[way.query(q)[0] < r][:40 + 20 * len(pts)] if len(q) else q
    near = Pd[(Pd > pts.min(0) - r - 9).all(1) & (Pd < pts.max(0) + r + 9).all(1)]
    near = near[way.query(near)[0] < r + 9][:5 * len(q)] if len(near) else near
    if len(q) < 8 or not len(near):
        return 0.0
    ok = cKDTree(near).query(q)[0] < 2 * tol
    return float(min([ok[i].mean() for i in cKDTree(q).query_ball_point(pts, r) if len(i) >= 8], default=1.0))


def guided_fit(bm, sky, Pd, V, radius=320, min_stars=25, max_rms=1.6, path_r=250, path_min=4, search=60):
    """Place a meteor (directions sky, from end to end) with the projection of the whole picture and the stars beside it.
    The stars' offset from the projection is found at one place of the meteor first (the most common offset within +-search px), then from
    point to point along it: each point starts from its neighbour's fit, and looks for a jump only when that fit finds too few stars.
    The proof is the one of local_fit: the share of list stars found, against chance, and stars near every part of the meteor.
    Returns (GuidedFit or None, report, path on the base)."""
    g = bm.projection()
    if g is None:
        return None, dict(why="no projection for the whole picture"), None
    path = g.sky_to_pix(sky)
    if not np.isfinite(path).all() or (path < -200).any() or (path[:, 0] > bm.W + 200).any() or (path[:, 1] > bm.H + 200).any():
        return None, dict(why="outside the base picture"), None
    ds = np.hypot(*np.diff(path, axis=0).T)
    if ds.max() > 0.5 * min(bm.W, bm.H):
        return None, dict(why="crosses the edge of the base picture"), None
    s = np.r_[0, np.cumsum(ds)]
    L, arc, k0 = s[-1], np.arccos(np.clip(sky[0] @ sky[-1], -1, 1)), g.info["px_per_deg"]
    tol = float(np.clip(L / max(np.degrees(arc), 1e-3) / k0, 1.0, 3.0)) if arc > np.radians(0.3) else 1.0
    tol = tol if tol > 1.2 else 1.0                                             # wider stars where the picture is magnified, as in solve()
    R, search, reach = radius * tol, 2 * round(search * tol / 2), (radius + 60) * tol
    fine = np.stack([np.interp(np.arange(0, L + 20, 20).clip(0, L), s, path[:, i]) for i in (0, 1)], -1)
    way = cKDTree(fine)
    sel = V @ sky[len(sky) // 2] > np.cos(min(arc / 2 + 2.5 * R / (k0 * 180 / np.pi) + 0.03, 1.4))
    q = g.sky_to_pix(V[sel])
    q = q[np.isfinite(q).all(1)]
    q = q[(q > -30).all(1) & (q < (bm.W + 30, bm.H + 30)).all(1)]
    q = q[way.query(q)[0] < reach] if len(q) else q
    if len(q) < min_stars:
        return None, dict(why=f"{len(q)} list stars near"), None
    q = q[:int(NEAR_STARS * (np.pi * reach ** 2 + 2 * L * reach) / (np.pi * (600 * tol) ** 2) * 1.5) + 60]        # about as many per area as in local_fit
    near = Pd[(Pd > fine.min(0) - reach - search).all(1) & (Pd < fine.max(0) + reach + search).all(1)]
    near = near[way.query(near)[0] < reach + search] if len(near) else near
    Pf, Pb = near[:max(60, 5 * len(q))], near[:max(30, int(2.5 * len(q)))]
    if len(Pb) < min_stars:
        return None, dict(why=f"{len(Pb)} stars found near"), None
    tb, tf = cKDTree(Pb), cKDTree(Pf)
    # points along the straight line between the ends, each moved across it onto the meteor for the choice of its stars
    ax = (path[-1] - path[0]) / max(np.linalg.norm(path[-1] - path[0]), 1e-9)
    ax = np.stack([ax, [-ax[1], ax[0]]])
    along = (path - path[0]) @ ax[0]
    if (np.diff(along) <= 0).any():
        return None, dict(why="turns back in the picture (too near to the zenith)"), None
    J = max(2, int(np.ceil(along[-1] / (120 * tol))) + 1)
    step = along[-1] / (J - 1)
    foot = path[0] + np.arange(J)[:, None] * step * ax[0]                       # on the line
    spot = foot + np.interp(np.arange(J) * step, along, (path - path[0]) @ ax[1])[:, None] * ax[1]             # on the meteor
    stars = [np.nonzero(np.hypot(*(q - c).T) < R)[0] for c in spot]
    shift4 = np.array(((17, -11), (-23, 9), (8, 25), (-14, -19))) * tol

    def hits(k, off, r=4.0):
        """Share of the stars k with a found star at their place + off, near stars counting more."""
        w = weight[k]
        return float((w * (tb.query(q[k] + off)[0] < r * tol)).sum() / w.sum())

    def local(k, c, off):
        """Local fit at the point c from the stars k, matched at q + off: (a, A) about c, number of pairs, or None."""
        for r, t, P in ((4.0, tb, Pb), (3.0, tf, Pf), (2.0, tf, Pf)):
            d, j = t.query(q[k] + off, distance_upper_bound=r * tol)
            m = np.nonzero(np.isfinite(d))[0]
            m = m[np.unique(j[m], return_index=True)[1]]                        # a found star belongs to one list star
            if len(m) < 8:
                return None
            X, y, w = np.c_[np.ones(len(m)), (q[k[m]] - c) / R], P[j[m]] - q[k[m]], weight[k[m]].copy()
            for _ in range(4):                                                  # least squares, pairs far from the others left out; 1e-3: nearly no pull to A = 0
                M = (X * w[:, None]).T @ X + np.diag([0, 1e-2, 1e-2]) * w.sum()
                C = np.linalg.solve(M, (X * w[:, None]).T @ y)
                e = np.hypot(*(X @ C - y).T)
                w = weight[k[m]] * (e < 3 * max(np.median(e), 0.3))
            off = np.c_[np.ones(len(k)), (q[k] - c) / R] @ C
        return C[0], C[1:].T / R, len(m)
    fits, best = [None] * J, None
    for i in range(J):                                                          # the place where the offset is clearest
        k = stars[i]
        if len(k) < 8:
            continue
        weight = np.exp(-0.5 * ((q - spot[i]) ** 2).sum(1) / (0.55 * R) ** 2)
        sh, _ = _mode_shift(q[k], Pb, search, tb)
        gain = (hits(k, sh) - np.mean([hits(k, sh + o) for o in shift4])) * np.sqrt(len(k))
        if best is None or gain > best[0]:
            best = gain, i, sh
    if best is None:
        return None, dict(why=f"fewer than 8 list stars within {R:.0f} px of the meteor"), None
    jumps, i0 = [], best[1]
    for i, src in [(i0, None)] + [(i, i - 1) for i in range(i0 + 1, J)] + [(i, i + 1) for i in range(i0 - 1, -1, -1)]:
        k = stars[i]
        weight = np.exp(-0.5 * ((q - spot[i]) ** 2).sum(1) / (0.55 * R) ** 2)
        if src is None:
            f = local(k, spot[i], np.broadcast_to(best[2], (len(k), 2))) if len(k) >= 8 else None
            if f is None:
                return None, dict(why="too few stars matched near the meteor", shift=np.asarray(best[2]).tolist()), None
        else:
            a, A, _ = fits[src]
            off = a + (q[k] - spot[src]) @ A.T
            f, have = (local(k, spot[i], off), hits(k, off)) if len(k) >= 8 else (None, 0.0)
            if len(k) >= 12 and have < 0.45:                                    # a seam?  the most common offset near the expected one
                P2 = Pb - off.mean(0)
                sh, _ = _mode_shift(q[k] + off - off.mean(0), P2, 2 * round(14 * tol), None)
                new = hits(k, off + sh)
                if new > max(1.4 * have, 0.4) and new > 3 * np.mean([hits(k, off + sh + o) for o in shift4]) + 0.1:
                    f2 = local(k, spot[i], off + sh)
                    if f2 is not None:
                        f = f2
                        jumps.append(round(float(np.hypot(*(f2[0] - a - A @ (spot[i] - spot[src])))), 1))
            if f is None:                                                       # no stars here (ground, cloud): the neighbour's fit goes on; the proof decides
                f = a + A @ (spot[i] - spot[src]), A, 0
        fits[i] = f
    a = np.array([f[0] + f[1] @ (c - p) for f, c, p in zip(fits, foot, spot)])
    gf = GuidedFit(path[0], ax, step, a, [f[1] for f in fits], 0, 0, 0, g)
    cur = gf.fwd(q)
    d, j = tf.query(cur, distance_upper_bound=2.0 * tol)
    k = np.nonzero(np.isfinite(d))[0]
    k = k[np.unique(j[k], return_index=True)[1]]
    if len(k) < min_stars:
        return None, dict(why=f"{len(k)} stars matched near the meteor", shift=np.asarray(best[2]).tolist()), None
    gf.n, gf.rms, gf.med = len(k), float(np.sqrt((d[k] ** 2).mean())), float(np.median(d[k]))
    pp = gf.fwd(path)
    rep = dict(n=gf.n, rms=gf.rms, med=gf.med, shift=gf.offset(spot[i0][None])[0].tolist(), list_stars=len(q), tol=tol, by="projection", points=J, jumps_px=jumps)
    see = cur[(cur > 8).all(1) & (cur < np.array([bm.W, bm.H]) - 8).all(1) & (cKDTree(gf.fwd(fine)).query(cur)[0] < 350 * tol)]
    found = lambda v: float((tf.query(see + np.asarray(v))[0] < 2 * tol).mean()) if len(see) else 0.0
    share, chance = found((0, 0)), float(np.mean([found(v) for v in shift4]))
    cnt = [int((np.hypot(*(cur[k] - p).T) < path_r * tol).sum()) for p in pp]
    rep.update(share=share, chance=chance, share_of=len(see), stars_near_path_min=int(min(cnt)))
    if len(see) < 8 or share < max(MIN_SHARE, 3 * chance + 0.1):
        rep["why"] = f"only {100 * share:.0f} % of the {len(see)} list stars near the meteor found (chance {100 * chance:.0f} %)"
    elif gf.rms > max_rms * tol:
        rep["why"] = f"local fit rms {gf.rms:.2f} px"
    elif min(cnt) < path_min:
        rep["why"] = f"only {min(cnt)} matched stars within {path_r * tol:.0f} px of a point of the meteor"
    elif (pp < 0).any() or (pp[:, 0] > bm.W - 1).any() or (pp[:, 1] > bm.H - 1).any():
        rep["why"] = "meteor not fully inside the base picture"
    return (None if "why" in rep else gf), rep, pp
