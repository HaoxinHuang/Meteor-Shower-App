"""One meteor's block of the layer, made in two halves (steps 6b and 6c).

    half 1, trail_state   the meteor's place on the base (local star fit) and its denoised, coloured trail
                          -> saved in RUN/compose/state/<base>/<cut>.npz, because it does not depend on the glow sizes
    half 2, glow_block    the core glow and the halo at the chosen sizes, and all three parts moved to base pixels

A new glow size needs only half 2.  A saved state is used only while everything it was made from is the same:
    folder <base> (state_tag)   the base's sky map and detected stars, the star list, the glow constants, the code
    key in the file             the frame's lens, pointing and light scale, the meteor's length, its RAW cut
Otherwise it is made again.  The folder may be deleted at any time.

Two approximations against the build before 2026-12-22 (measured differences: docs/steps_2_6.md):
    the camera position of a base pixel is calculated on every COORD_STEP-th pixel and a cubic spline gives the others,
    tested to COORD_TOL camera px
    the position u along the trail uses path points PATH_STEP camera px apart, on every U_STEP-th pixel, linear between
"""
import hashlib
import json
import os
import shutil
import sys
import types
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
SOFT = HERE.parent / "meteor_search_card"                # overlay_soft.py, the approved glow (used, not changed)
if str(SOFT) not in sys.path:
    sys.path.append(str(SOFT))

import skygeom as G                                              # noqa: E402
from fileput import put                                          # noqa: E402


def _load_overlay_soft():
    """Load overlay_soft without scipy.signal, which takes half of its loading time in every worker process.  overlay_soft uses one function
    of it, fftconvolve, only for its own way of blurring, which this module does not call; it gets a stand-in that loads the real one then."""
    if "overlay_soft" in sys.modules or "scipy.signal" in sys.modules:
        return

    def fftconvolve(*a, **k):
        from scipy.signal import fftconvolve as real
        return real(*a, **k)
    light = types.ModuleType("scipy.signal")
    light.fftconvolve = fftconvolve
    sys.modules["scipy.signal"] = light
    try:
        import overlay_soft                                      # noqa: F401
    finally:
        del sys.modules["scipy.signal"]


_load_overlay_soft()

GLOW = dict(along=3.0, gate=2.0, glow=0.5, glow_sigma=12.0, glow_frac=0.015, taper=2.0, noise_ratio=0.65,
            mode="double", core_gain=0.3, core_sigma=1.5, core_kappa=0.25, halo_gain=1.6, halo_a=7.0, halo_beta=2.0,
            halo_reach=8.0, halo_kappa=0.35, gamma=1.0, lam_ref=0.22, saturation=1.4)     # approved 2026-12-17
COORD_STEP = 8              # base px between the pixels whose camera position is calculated exactly
COORD_TOL = 0.0005          # camera px: largest error allowed for the positions between them
PATH_STEP = 12.0            # camera px between the path points used for the position along the trail
U_STEP = 4                  # camera px between the pixels whose position along the trail is calculated
KEEP_BASES = 2              # saved states are kept for this many base pictures (the newest)


# --------------------------------------------------------------------------------------------- the trail
def trail_peak(Yt):
    """99th percentile of a trail's luminance over its pixels above 1/1000 of its maximum (0 for an empty trail)."""
    m = float(Yt.max()) if Yt.size else 0.0
    return float(np.percentile(Yt[Yt > 1e-3 * m], 99)) if m > 0 else 0.0


def trail_colour(sig, b0, path, n_bins=24, smooth=2.0):
    """Colour along the trail only.  RAW colour at high ISO is noisy, and lateral colour error of the lens puts
    red and blue fringes on the two sides of a trail.  Keep each pixel's brightness Y = sig . LUM and give it the
    trail's colour at its position u along the trail: the light within 3 px of the path summed in n_bins bins along
    the trail, smoothed over `smooth` bins, scaled to c . LUM = 1.  Colour changes along the trail are kept."""
    from scipy.ndimage import gaussian_filter1d
    from overlay_soft import trail_coords
    iy, ix = np.nonzero(sig.any(-1))                        # the other pixels (about 9 of 10) are zero and stay zero
    on = sig[iy, ix]
    u, d, _, _, _ = trail_coords(np.asarray(path, float), ix + b0[0], iy + b0[1])
    Y = sig @ G.LUM
    bins = np.clip((np.clip(u, 0, 1) * n_bins).astype(int), 0, n_bins - 1)
    core = (d < 3) & (u >= 0) & (u <= 1)
    S = np.zeros((n_bins, 3))
    np.add.at(S, bins[core], np.clip(on[core], 0, None))
    tot = S.sum(0)
    if tot @ G.LUM <= 0:
        return sig
    S = gaussian_filter1d(S, smooth, axis=0, mode="nearest")
    lum = S @ G.LUM
    c = np.where((lum > 0.02 * lum.max())[:, None], S / np.maximum(lum, 1e-30)[:, None], tot / (tot @ G.LUM))
    out = np.zeros(sig.shape, np.float32)
    out[iy, ix] = Y[iy, ix, None] * c[bins]
    return out


def path_length(p):
    return float(np.linalg.norm(np.diff(np.asarray(p, float), axis=0), axis=1).sum())


def thin_path(p, step=PATH_STEP):
    """Points of the path at least `step` px apart, with its two ends."""
    p = np.asarray(p, float)
    s = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(p, axis=0), axis=1))]
    k = np.unique(np.r_[np.searchsorted(s, np.arange(0, s[-1], step)), len(p) - 1])
    return p[k]


def near_trail(path, x0, y0, h, w, r=9.0):
    """The pixels of a box nearer than r to the trail or to the straight lines that extend it at its two ends, row by row: (iy, ix) and the
    unit tangent (tx, ty) of the nearest piece.  overlay_soft.trail_coords for these pixels only: each piece between the two end
    pieces is compared with the pixels of its own surroundings, because a pixel elsewhere is farther than r from it."""
    P = np.asarray(path, float)
    A, B = P[:-1], P[1:]
    ln = np.maximum(np.linalg.norm(B - A, axis=1), 1e-6)
    tau = (B - A) / ln[:, None]
    lo = np.floor(np.minimum(A, B) - r - 1).astype(int) - (x0, y0)
    hi = np.ceil(np.maximum(A, B) + r + 1).astype(int) + 1 - (x0, y0)
    D, K = np.full((h, w), np.inf), np.zeros((h, w), int)
    for k in range(len(A)):
        first, last = k == 0, k == len(A) - 1
        (ax, ay), (bx, by) = ((0, 0), (w, h)) if first or last else (np.maximum(lo[k], 0), np.maximum(np.minimum(hi[k], (w, h)), 0))
        if ax >= bx or ay >= by:
            continue
        rx, ry = np.arange(ax, bx) + x0 - A[k, 0], (np.arange(ay, by) + y0 - A[k, 1])[:, None]
        t = rx * tau[k, 0] + ry * tau[k, 1]
        tc = np.clip(t, -np.inf if first else 0.0, np.inf if last else ln[k])
        d = np.hypot(rx - tc * tau[k, 0], ry - tc * tau[k, 1])
        part = D[ay:by, ax:bx]
        b = d < part
        part[b], K[ay:by, ax:bx][b] = d[b], k
    iy, ix = np.nonzero(D < r)
    k = K[iy, ix]
    return iy, ix, tau[k, 0], tau[k, 1]


TAIL_ALONG = 12.0           # camera px: smoothing along a faint tail (GLOW["along"] = 3 elsewhere)


def denoise(sig, x0, y0, path, noise, bright=None):
    """Steps 1-2 of the approved glow (smoothing along the trail, noise gate): the denoised trail L2 and its corner.
    The same sums in the same order as overlay_soft.soften_arrays, so the result is the same to the last bit; that function
    also makes a glow and some statistics that are not used here, and it looks for the nearest trail piece of every pixel of the box.
    bright = (u0, u1): beyond these shares of the length the meteor is a faint tail (compose_job.faint_tails), about as weak as the noise gate.
    There the smoothing grows from `along` to TAIL_ALONG with the distance from the bright part, and the gate falls with the noise, as
    1 / sqrt(length of the smoothing).  Nothing else changes."""
    from scipy import ndimage as ndi
    m = int(np.ceil(3 * GLOW["along"])) + 3 + 5             # the smoothing carries light this far past the cut's edge
    L = np.pad(sig, ((m, m), (m, m), (0, 0)))
    x0, y0 = int(x0) - m, int(y0) - m
    iy, ix, tx, ty = near_trail(path, x0, y0, *L.shape[:2])
    sa = GLOW["along"]
    q = np.arange(-int(np.ceil(3 * sa)), int(np.ceil(3 * sa)) + 1)
    g = np.exp(-0.5 * (q / sa) ** 2)
    g /= g.sum()
    L1 = np.zeros_like(L)
    at = [[iy + k * ty, ix + k * tx] for k in q]
    for c in range(3):
        acc = np.zeros(len(iy), np.float32)
        for xy, gk in zip(at, g):
            acc += gk * ndi.map_coordinates(L[..., c], xy, order=1, mode="constant")
        L1[iy, ix, c] = acc
    q = (GLOW["gate"] * (noise * GLOW["noise_ratio"])) ** 2
    if bright is not None:
        from overlay_soft import trail_coords
        u = trail_coords(np.asarray(path, float), ix + x0, iy + y0)[0]
        s = np.clip(sa + np.maximum(bright[0] - u, u - bright[1]) * path_length(path) / 3, sa, TAIL_ALONG)      # its reach, 3 s, ends in the bright part's first px
        i = np.nonzero(s > sa)[0]
        acc, w = np.zeros((len(i), 3), np.float32), np.zeros(len(i))
        for k in range(-int(3 * TAIL_ALONG), int(3 * TAIL_ALONG) + 1):
            gk = np.exp(-0.5 * (k / s[i]) ** 2) * (abs(k) <= 3 * s[i])
            for c in range(3):
                acc[:, c] += np.float32(gk) * ndi.map_coordinates(L[..., c], [iy[i] + k * ty[i], ix[i] + k * tx[i]], order=1, mode="constant")
            w += gk
        L1[iy[i], ix[i]] = acc / np.float32(w)[:, None]
        q = np.full(L1.shape[:2], q)
        q[iy[i], ix[i]] *= sa / s[i]
    Y1 = L1 @ G.LUM
    return np.clip(L1 * (Y1 ** 2 / (Y1 ** 2 + q + 1e-30))[..., None], 0, None).astype(np.float32), x0, y0


def places(bm, V, iters=3, trusted_only=True):
    """BaseMap.sky_to_pix with the same numbers.  Each of its steps asks the tiles for the same directions as the step before, and a
    tile's answer does not depend on the step; here a tile is asked again only when the list of directions has changed."""
    P, keys, known = np.full((len(V), 2), np.nan), list(bm.tiles), {}
    if not keys:
        return P
    near = np.argmax(V @ np.array([bm.tiles[k].c for k in keys]).T, axis=1)
    for j in np.unique(near):
        i = np.flatnonzero(near == j)
        P[i] = q = bm.tiles[keys[j]].fwd(V[i])
        known[keys[j]] = i, q
    for _ in range(iters):
        acc, wsum = np.zeros((len(V), 2)), np.zeros(len(V))
        for key, (idx, w) in bm._contrib(P, trusted_only).items():
            i, q = known.get(key, (None, None))
            if i is None or not np.array_equal(i, idx):
                q = bm.tiles[key].fwd(V[idx])
                known[key] = idx, q
            f = np.isfinite(q).all(1)
            acc[idx[f]] += w[f, None] * q[f]
            wsum[idx[f]] += w[f]
        P = np.where((wsum > 0)[:, None], acc / np.maximum(wsum, 1e-12)[:, None], np.nan)
    return P


def know_stars(bm, V, folder):
    """The base's sky map bm with a quicker sky_to_pix: the places of the list stars V are looked up.  A list star has the same place
    whichever meteor asks (local_fit needs thousands of them for each), so they are calculated once per base picture and kept in the
    folder of the saved states, stars.npy.  Against a calculation for a few stars only, a place may differ in its last bit (1e-12 px,
    about one star in 100,000), because the matrix product rounds the last row of a list differently."""
    f = Path(folder) / "stars.npy"
    try:
        px = np.load(f)
        assert px.shape == (len(V), 2)
    except Exception:                                                       # none yet, or not readable
        px = places(bm, V, trusted_only=False)
        tmp = f.with_name(f"stars.{os.getpid()}.part")
        try:
            with open(tmp, "wb") as fh:
                np.save(fh, px)
            put(tmp, f)
        except OSError:
            tmp.unlink(missing_ok=True)
    order = np.argsort(V[:, 0])
    first = V[order, 0]

    def sky_to_pix(W, iters=3, trusted_only=True):
        W = np.atleast_2d(np.asarray(W, float))
        if iters == 3 and not trusted_only:
            k = order[np.minimum(np.searchsorted(first, W[:, 0]), len(V) - 1)]
            if np.array_equal(V[k], W):
                return px[k]
        return places(bm, W, iters, trusted_only)
    bm.sky_to_pix = sky_to_pix
    return bm


_BY_X = {}


def detected_near(Pd, centre, r):
    """The rows of Pd (detected stars, brightest first) in the square of half width r about centre, in their order."""
    if _BY_X.get("of") is not Pd:
        order = np.argsort(Pd[:, 0])
        _BY_X.update(of=Pd, order=order, x=Pd[order, 0])
    a, b = np.searchsorted(_BY_X["x"], (centre[0] - r, centre[0] + r))
    i = _BY_X["order"][a:b]
    return Pd[np.sort(i[np.abs(Pd[i, 1] - centre[1]) < r])]


def trail_state(r, fr, cut, bm, Pd, V, size):
    """Half 1.  r: the meteor (select.json), fr: its frame (measure.json), cut: its RAW cut, bm, Pd, V: the base's sky
    map, detected stars and star list.  Returns a dict: placed, why, local_fit and, when placed, L2 and the numbers
    half 2 needs (lengths in px, light in reference units)."""
    import basemap as B
    W, H = size
    z = np.load(cut)

    def fitted(sky):
        """(None, its place on the base, the star fit, its report) or (why not, ...)."""
        qm = bm.sky_to_pix(sky, trusted_only=False)
        if not np.isfinite(qm).all():
            return "not on the solved part of the base", None, None, None
        centre = qm.mean(0)
        near = detected_near(Pd, centre, 640 * max(t.tol for t in bm.tiles.values()))       # a square that holds local_fit's circle, 630 px x tol
        lf, lrep = B.local_fit(bm, centre, near, V, path=qm)
        if lf is None:
            return "local star fit: " + lrep.get("why", "failed"), None, None, lrep
        pb = lf.fwd(qm)
        if (pb < 0).any() or (pb[:, 0] > W - 1).any() or (pb[:, 1] > H - 1).any():
            return "meteor not fully inside the base picture", None, None, lrep
        return None, pb, lf, lrep

    def guided(sky):
        """The same with the projection of the whole picture (basemap.guided_fit), for a meteor that the tile map cannot place."""
        lf, lrep, pb = B.guided_fit(bm, sky, Pd, V)
        return (None, pb, lf, lrep) if lf is not None else (lrep["why"], None, None, lrep)

    def some(v, a, b):
        """The points of v between the shares a and b of its length, as many as v has."""
        q = np.linspace(a, b, len(v)) * (len(v) - 1)
        return np.stack([np.interp(q, np.arange(len(v)), v[:, i]) for i in range(v.shape[1])], -1)

    def share(sky, a, b):
        v = some(sky, a, b)
        return v / np.linalg.norm(v, axis=1)[:, None]
    sky, path, part = np.asarray(z["sky"], float), np.asarray(z["path"], float), (0.0, 1.0)
    why, pb, lf, lrep = fitted(sky)
    if not why and bm.projection() is not None:                              # placed: is the other way nearer to the stars?  (at a seam of the panorama)
        second = guided(sky)
        if second[0] is None:                                                # both are proven: the one whose weakest part is better, the tiles if equal
            other = B.weakest(lambda v: second[2].fwd(second[2].projection.sky_to_pix(v)), second[1], sky, Pd, V, second[3]["tol"])
            if other > B.weakest(lambda v: lf.fwd(bm.sky_to_pix(v, trusted_only=False)), pb, sky, Pd, V, lrep["tol"]):
                why, pb, lf, lrep = second
    elif why:
        second = guided(sky)
        if second[0] is None:
            why, pb, lf, lrep = second
        else:                                                                # over the left and right edge of a 360 deg picture: its longer part
            ab = B.one_side(bm, sky)
            if ab and (new := guided(share(sky, *ab)))[0] is None:
                (why, pb, lf, lrep), path_all, part = new, path, ab
                path = some(path, *ab)
    if why and "core" in z.files:
        # A meteor that was followed beyond the piece the search found: its far end may lie over the ground or outside the picture, where no
        # stars prove the place.  If the piece itself has its place, the longest part around it that has one is taken, as in a real photo, where
        # the meteor goes behind the mountain or out of the picture.
        c0, c1 = z["core"]
        b0, b1 = z["bright"] if "bright" in z.files else (0.0, 1.0)         # without its faint tails; every length tried before is tried again
        for way in (fitted, guided):
            if why is None or way(share(sky, c0, c1))[0] is not None:
                continue
            steps = np.linspace(0, 1, 6)
            starts, ends = [b0 + (c0 - b0) * f for f in steps], [b1 - (b1 - c1) * f for f in steps]
            if (b0, b1) != (0.0, 1.0):
                starts, ends = [0.0, b0 / 2] + starts, [1.0, (1 + b1) / 2] + ends
            for a, b in sorted({(a, b) for a in starts for b in ends}, key=lambda q: q[0] - q[1]):
                new = way(share(sky, a, b))
                if new[0] is None:
                    (why, pb, lf, lrep), path_all, part = new, path, (float(a), float(b))
                    path = some(path, a, b)
                    break
    if why:
        return dict(placed=False, why=why, **(dict(local_fit=lrep) if lrep else {}))
    k = float(fr["phot_k"])
    sig = np.asarray(z["signal"], np.float32) / k                           # reference units
    x0, y0 = int(z["x0"]), int(z["y0"])
    if part != (0.0, 1.0):                                                  # end the light there, over 20 px as at the ends of every meteor
        u, n = along(thin_path(path_all), x0, y0, sig.shape[1], sig.shape[0]), path_length(path_all)
        sig = sig * np.float32(np.clip((u - part[0]) * n / 20 + 0.5, 0, 1) * np.clip((part[1] - u) * n / 20 + 0.5, 0, 1))[..., None]
    len_s, len_b = path_length(path), path_length(pb)
    light = float(np.clip(sig, 0, None).sum())
    bright, main, own = None, 1.0, light                                    # main: share of the length without the faint tails, own: its light
    if "bright" in z.files:                                                 # the width of the glow follows the bright part, as if there were no tails
        bright = np.clip((z["bright"] - part[0]) / (part[1] - part[0]), 0, 1)
        main = max(float(bright[1] - bright[0]), 1e-3)
        u = along(thin_path(path), x0, y0, sig.shape[1], sig.shape[0])
        own = float(np.clip(sig[(u >= bright[0]) & (u <= bright[1])], 0, None).sum())
    sig = trail_colour(sig, (x0, y0), path)
    lam = float(np.clip(sig, 0, None).sum()) * (own / max(light, 1e-30)) / max(len_s * main, 1.0)         # light per camera px of the coloured trail
    L2, x0, y0 = denoise(sig, x0, y0, path, float(z["noise"]) / k, bright)
    on = np.argwhere(L2.max(-1) > 0)                                        # keep the box that holds light
    if len(on):
        (a0, a1), (b0, b1) = on.min(0), on.max(0) + 1
    else:                                                                   # nothing above the noise: one empty pixel
        a0, a1 = np.clip(np.round(path.mean(0)).astype(int)[::-1] - (y0, x0), 0, np.array(L2.shape[:2]) - 1)
        b0, b1 = a0 + 1, a1 + 1
    return dict(placed=True, local_fit=lrep, L2=L2[a0:b0, a1:b1], x0=int(x0 + a1), y0=int(y0 + a0), path=path,
                lf=lf.to_dict(), rho=len_b / max(len_s, 1e-6),              # base px per camera px along the trail
                lam=lam, lam_src=own / max(len_s * main, 1.0), lam_deg=own / max(r["arc_deg"] * (part[1] - part[0]) * main, 1e-3),
                base_path=pb[::7].round(1).tolist(), base_length_px=len_b, part=part)


# --------------------------------------------------------------------------------------------- the glow
def source_coords(bm, lf, lens, K, x0, y0, x1, y1, step=COORD_STEP):
    """Camera pixel (sx, sy) of every base pixel in [x0, x1) x [y0, y1): base -> sky -> camera, exact on a grid of
    `step` px, a cubic spline between.  The spline is tested against the exact position at the middle of every grid
    cell.  In the cells where it is off by more than COORD_TOL px (borders between tiles of the sky map), and in the
    cells next to them, every pixel is calculated.  So it is for a small box, or where the grid leaves the lens's field."""
    from scipy.interpolate import RectBivariateSpline
    from scipy.ndimage import binary_dilation

    def exact(x, y):
        v = bm.pix_to_sky(lf.inv(np.c_[np.ravel(x), np.ravel(y)].astype(float)), trusted_only=False)
        return lens.project(v @ K.T).reshape(np.shape(x) + (2,))            # camera direction d = K v
    px, py = np.arange(x0, x1), np.arange(y0, y1)
    if step > 1 and min(len(px), len(py)) > 3 * step:
        gx, gy = (p[0] + step * np.arange(-(-(len(p) - 1) // step) + 1) for p in (px, py))
        s = exact(*np.meshgrid(gx, gy))
        if np.isfinite(s).all():
            f = [RectBivariateSpline(gy, gx, s[..., i]) for i in (0, 1)]
            mx, my = gx[:-1] + step / 2, gy[:-1] + step / 2
            err = np.abs(np.stack([fi(my, mx) for fi in f], -1) - exact(*np.meshgrid(mx, my))).max(-1)
            sx, sy = (fi(py, px) for fi in f)
            bad = binary_dilation(~(err <= COORD_TOL), np.ones((3, 3)))     # (nan counts as too large)
            if bad.any():
                cy, cx = (np.minimum((p - p[0]) // step, n - 1) for p, n in zip((py, px), bad.shape))
                iy, ix = np.nonzero(bad[np.ix_(cy, cx)])
                sx[iy, ix], sy[iy, ix] = exact(px[ix], py[iy]).T
            return sx, sy
    s = exact(*np.meshgrid(px, py))
    return s[..., 0], s[..., 1]


def glow_box(path, reach, x0, y0, x1, y1):
    """Box (camera px) that holds the whole block: the trail's own box [x0, x1) x [y0, y1) and every point nearer than
    `reach` to the trail between its two ends.  Beyond the ends the glow is zero, w(u) = 0."""
    t = np.diff(path, axis=0)
    t = t / np.maximum(np.linalg.norm(t, axis=1), 1e-9)[:, None]
    n = np.c_[-t[:, 1], t[:, 0]] * reach
    q = np.vstack([p + s * n for p in (path[:-1], path[1:]) for s in (-1, 1)])
    lo, hi = np.floor(q.min(0)).astype(int) - 2, np.ceil(q.max(0)).astype(int) + 3
    return min(lo[0], x0 - 2), min(lo[1], y0 - 2), max(hi[0], x1 + 2), max(hi[1], y1 + 2)


def along(path, x0, y0, w, h, step=U_STEP):
    """Position u along the trail (0 at its start, 1 at its end, beyond them < 0 or > 1) of the pixels of a box:
    overlay_soft.trail_coords on every `step`-th pixel, linear between."""
    from overlay_soft import trail_coords
    from scipy.interpolate import RectBivariateSpline
    gx, gy = (step * np.arange(-(-(n - 1) // step) + 1 + (n <= step)) for n in (w, h))
    xx, yy = np.meshgrid(gx + x0, gy + y0)
    return RectBivariateSpline(gy, gx, trail_coords(path, xx, yy)[0], kx=1, ky=1)(np.arange(h), np.arange(w))


def glows(L2, wt, s_c, a_h):
    """The core and halo blurs of the trail L2 with a width that follows wt (overlay_soft.variable_blur: blurs at the
    widths REL x the widest, linear between them), G_s(wt) * L2 and M_a(wt) * L2.  The same sums as there, but the
    trail is transformed once for all five halo kernels, in single precision."""
    from overlay_soft import REL, blur_gauss, moffat_kernel
    from scipy import fft
    h, w = L2.shape[:2]
    # weight of each of the five blurs at every pixel
    f = np.interp(wt.ravel(), REL, np.arange(len(REL))).reshape(h, w)
    share = [np.clip(1 - np.abs(f - j), 0, 1).astype(np.float32)[..., None] for j in range(len(REL))]
    kern = [moffat_kernel(a_h * r, GLOW["halo_beta"], GLOW["halo_reach"]).astype(np.float32) for r in REL]
    c = max(k.shape[0] for k in kern) // 2
    n = [fft.next_fast_len(m + c, real=True) for m in (h, w)]               # long enough: nothing wraps into the box
    F = fft.rfft2(np.moveaxis(L2, -1, 0), n)
    C, H = np.zeros_like(L2), np.zeros_like(L2)
    for r, k, sh in zip(REL, kern, share):
        C += sh * blur_gauss(L2, s_c * r)
        m = k.shape[0] // 2
        if k.shape[0] > min(n):                                             # a kernel wider than the box: cut what cannot reach
            e = [min(m, q - 1) for q in (h, w)]
            k = k[m - e[0]:m + e[0] + 1, m - e[1]:m + e[1] + 1]
        else:
            e = [m, m]
        B = fft.irfft2(F * fft.rfft2(k, n), n)
        H += sh * np.moveaxis(B[:, e[0]:e[0] + h, e[1]:e[1] + w], 0, -1)
    return C, H


def lit_places(parts, iy, ix):
    """For each part (h, w, 3): the numbers of the base pixels that can get light from it, where (iy, ix) is the camera pixel nearest to each
    base pixel.  A position between four camera pixels gets light only from these four, and they are neighbours of the nearest one.
    The trail and the core glow fill a small share of the box, so most base pixels need no calculation."""
    h, w = parts[0].shape[:2]
    at = (np.clip(iy, -1, h) + 1) * (w + 2) + np.clip(ix, -1, w) + 1
    for p in parts:
        lit, on = np.zeros((h + 2, w + 2), bool), p.any(-1)                 # one dark pixel around: every place outside is dark
        for dy in (0, 1, 2):
            for dx in (0, 1, 2):
                lit[dy:dy + h, dx:dx + w] |= on
        lit[0] = lit[-1] = lit[:, 0] = lit[:, -1] = False                   # (the box is dark at its own border: glow_box)
        yield np.flatnonzero(lit.ravel()[at.ravel()])


def pixel_area(sx, sy, band=64):
    """Area of every base pixel in camera pixels, float32: |det| of np.gradient(sx) and np.gradient(sy).  The same differences as on the
    whole arrays, in bands of rows (with one row more on each side) that stay in the processor's cache: about four times quicker."""
    h = sx.shape[0]
    out = np.empty(sx.shape, np.float32)
    for a in range(0, h, band):
        b, lo, hi = min(a + band, h), max(a - 1, 0), min(a + band + 1, h)
        (dxy, dxx), (dyy, dyx) = ([g[a - lo:b - lo] for g in np.gradient(s[lo:hi])] for s in (sx, sy))
        area = np.abs(dxx * dyy - dxy * dyx)
        good = np.isfinite(sx[a:b]) & np.isfinite(sy[a:b]) & np.isfinite(area)
        out[a:b] = np.where(good, area, 0)
    return out


def glow_block(st, lens, K, bm, size, core_size, halo_size, lam_med):
    """Half 2: the approved double glow (overlay_soft.soften_arrays, mode 'double') split into three parts:
        trail       T = L2                                   (denoised trail, from half 1)
        core glow   C = S[w(u) g_c (G_s(u) * L2)]
        halo glow   H = S[w(u) g_h (M_a(u) * L2)]
    S (colour saturation about the grey of equal luminance) is linear: S(A) = (1 - s) Y(A) + s A with Y(A) = A . LUM,
    so T + C + H equals the approved L3 (exactly, except where S's floor at 0.05 x grey acts).  The page can then
    weight the three parts without building the layer again.  Each part is moved to base pixels on its own, times the
    area of a base pixel in camera pixels, so the light is kept.
    lam_med: the median meteor's light per degree.  Returns ((x0, y0, parts) or None, report)."""
    import basemap as B
    from scipy.ndimage import map_coordinates
    from overlay_soft import saturate
    g = GLOW
    rho, (W, H) = st["rho"], size
    lam_ref = st["lam_src"] * lam_med / max(st["lam_deg"], 1e-12)           # b = light per degree / median meteor's
    b = max(st["lam"], 1e-6) / lam_ref
    g_c = g["core_gain"] * b ** (g["gamma"] - 1)
    g_h = g["halo_gain"] * b ** (g["gamma"] - 1)
    s_c = g["core_sigma"] * core_size / rho * b ** (0.5 * g["core_kappa"])  # glow sizes are base pixels
    a_h = g["halo_a"] * halo_size / rho * b ** (0.5 * g["halo_kappa"])
    path = thin_path(st["path"])
    th, tw = st["L2"].shape[:2]
    cx0, cy0, cx1, cy1 = glow_box(path, max(4 * s_c, g["halo_reach"] * a_h), st["x0"], st["y0"], st["x0"] + tw, st["y0"] + th)
    c0 = np.array([cx0, cy0])                                               # camera pixel of the box's corner
    h, w = int(cy1 - cy0), int(cx1 - cx0)
    L2 = np.zeros((h, w, 3), np.float32)
    ty, tx = st["y0"] - cy0, st["x0"] - cx0
    L2[ty:ty + th, tx:tx + tw] = st["L2"]
    u = along(path, cx0, cy0, w, h)
    wt = np.where((u > 0) & (u < 1), np.sin(np.pi * np.clip(u, 0, 1)), 0.0) ** g["taper"]
    C, Hh = glows(L2, wt, s_c, a_h)
    wt = wt.astype(np.float32)[..., None]
    parts = [L2] + [saturate(wt * np.float32(k) * x, g["saturation"]).astype(np.float32) for k, x in ((g_c, C), (g_h, Hh))]
    # box in the base: the block's border mapped into the base
    bm, lf = B.saved_fit(st["lf"], bm)
    e = np.linspace(0, 1, 40)
    edge = np.vstack([np.c_[e * w, 0 * e], np.c_[e * w, 0 * e + h], np.c_[0 * e, e * h], np.c_[0 * e + w, e * h]]) + c0
    de = lens.unproject(edge)
    pe = lf.fwd(bm.sky_to_pix(de[np.isfinite(de).all(1)] @ K, trusted_only=False))
    pe = pe[np.isfinite(pe).all(1)]
    x0, y0 = np.maximum(np.floor(pe.min(0)).astype(int) - 2, 0)
    x1, y1 = np.minimum(np.ceil(pe.max(0)).astype(int) + 3, [W, H])
    if x1 - x0 < 2 or y1 - y0 < 2:
        return None, {}
    sx, sy = source_coords(bm, lf, lens, K, x0, y0, x1, y1)
    ay, ax = np.nan_to_num(sy - c0[1], nan=-9), np.nan_to_num(sx - c0[0], nan=-9)
    blks, area = [], pixel_area(sx, sy).ravel()
    for p, k in zip(parts, lit_places(parts, np.rint(ay).astype(np.int32), np.rint(ax).astype(np.int32))):
        at, ak = [ay.ravel()[k], ax.ravel()[k]], area[k]
        b = np.zeros((ay.size, 3), np.float32)
        for c in range(3):
            b[k, c] = np.clip(map_coordinates(p[..., c], at, order=1, mode="constant") * ak, 0, None)
        blks.append(b.reshape(ay.shape + (3,)))
    Y = (blks[0] + blks[1] + blks[2]) @ G.LUM
    light = [float(x.sum()) for x in blks]
    return (int(x0), int(y0), blks), dict(
        placed=True, peak_trail=trail_peak(blks[0] @ G.LUM),                # the trail alone: the same at every glow size
        base_path=st["base_path"], base_length_px=st["base_length_px"], part=st.get("part"), box=[int(x0), int(y0), int(x1), int(y1)],
        light_source=float(sum(float(x.sum()) for x in parts)), light_base=float(sum(light)), light_parts_base=light,
        peak=float(np.percentile(Y[Y > 0], 99)) if (Y > 0).any() else 0.0,
        glow=dict(core_sigma_base_px=g["core_sigma"] * core_size, halo_a_base_px=g["halo_a"] * halo_size,
                  b=st["lam_deg"] / lam_med, scale_base_per_source=rho))


# --------------------------------------------------------------------------------------------- saved states
def state_tag(bj, stars_file):
    """Name of the folder of saved states: it changes with everything half 1 uses besides the meteor's own frame."""
    h = hashlib.sha1(json.dumps([bj["map"], bj["size"], GLOW], sort_keys=True).encode("utf-8"))
    for p in (stars_file, HERE / "data" / "basestars.npz", Path(__file__).resolve(), HERE / "basemap.py", HERE / "skygeom.py",
              SOFT / "overlay_soft.py"):
        h.update(Path(p).read_bytes())
    return h.hexdigest()[:16]


def _state_key(r, fr, lens_d, cut):
    s = os.stat(cut)
    return hashlib.sha1(json.dumps([lens_d, fr["K"], fr["phot_k"], r["arc_deg"], s.st_size, s.st_mtime_ns],
                                   sort_keys=True).encode("utf-8")).hexdigest()


def get_state(folder, r, fr, lens_d, cut, bm, Pd, V, size):
    """The meteor's half 1: read from `folder` if it is there and still valid, else made and saved.
    Returns (state, "read" or "made")."""
    f = Path(folder) / (Path(cut).stem + ".npz")
    key = _state_key(r, fr, lens_d, cut)
    try:
        with np.load(f) as z:
            st = json.loads(str(z["meta"]))
            if st.pop("key") == key:
                if st["placed"]:
                    st.update(L2=z["L2"], path=z["path"])
                return st, "read"
    except Exception:                                                       # none yet, or not readable: make it
        pass
    st = trail_state(r, fr, cut, bm, Pd, V, size)
    arr = {k: st[k] for k in ("L2", "path") if k in st}
    tmp = f.with_name(f"{f.stem}.{os.getpid()}.part")
    try:                                                                    # a state that cannot be saved is made again next time
        with open(tmp, "wb") as fh:
            np.savez(fh, meta=json.dumps(dict({k: v for k, v in st.items() if k not in arr}, key=key)), **arr)
        put(tmp, f)                                                         # (waits while a virus scanner holds the file)
    except OSError:
        tmp.unlink(missing_ok=True)
    return st, "made"


def prune(root, tag, keep=KEEP_BASES):
    """Keep the saved states of `tag` and of the newest other base pictures, `keep` in all."""
    root = Path(root)
    if not (root / tag).is_dir():
        return
    os.utime(root / tag)
    old = sorted((d for d in root.iterdir() if d.is_dir() and d.name != tag), key=lambda d: -d.stat().st_mtime)
    for d in old[max(keep - 1, 0):]:
        shutil.rmtree(d, ignore_errors=True)
