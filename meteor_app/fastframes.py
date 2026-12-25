"""The search up to the streaks of every frame, made faster: the same numbers as the finder's own functions, bit for bit.

Import this module right after cameras.py, before a picture is opened: it replaces functions of the finder (find_meteors, mf.exif, mf.frames,
mf.streaks), whose files stay as they are.  What makes it faster, in the order of the gain:

- The pictures are worked through in strips of a few rows, which fit into the processor's own memory (cache).  With many workers at once the
  main memory is the narrow place, not the arithmetic.  Large arrays are used again for the next frame.
- The largest value in a window of 2 d + 1 px is built from a few comparisons of the picture with itself, moved by 1, 2, 4 ... px.
- Groups of pixels are built from their runs along the rows; a group too small for a streak is thrown out before its length is worked out.
- Every cell of 32 x 32 px is sorted once; its median and the median distance from the median are both read from the sorted values.
- The JPEG decoder writes straight into the array that is searched.
- The worker processes run on the fast cores (workers.full_speed).  One set of them serves all steps, and the pieces of work get smaller and
  smaller at the end, so that none waits for long.
- The listing of the photo folder already says what is a file; the output folder is recognised once per folder, not once per file.

Every function says what it replaces and why the result is the same.  "The same" was checked on all frames of a real search (10 389).
"""
import os
from collections import defaultdict
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from functools import lru_cache
from pathlib import Path

import numpy as np
import psutil
from PIL import Image
from scipy import ndimage as ndi
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import connected_components

import cameras                                        # noqa: F401  (first: it extends the finder's picture reading)
from workers import full_speed
import find_meteors as fm
from mf import exif, frames as fr, streaks as sk

LUT, CELL = fr.LUT, fr.CELL
PAIR = (LUT[:, None] + LUT[None, :]).ravel()          # light of two 8-bit values, red + green, read as one 16-bit number
ROWS = 8                                              # rows per strip of the smoothing
_w = np.exp(-0.5 / (0.7 * 0.7) * np.arange(-3, 4) ** 2)                      # as in ndi.gaussian_filter(., 0.7)
_W3, _W2, _W1, _W0 = (float(v) for v in (_w / _w.sum())[:4])
_quality, _smooth_lum, _sigma_map, _rate_job, _inside = fr.quality, fr.smooth_lum, sk.sigma_map, fm._rate_job, exif.inside
_kept = {}


def _scratch(name, shape, dtype=np.float32):
    """A large array for intermediate results, used again for every frame: for a new one the system must fetch every page of its memory."""
    a = _kept.get(name)
    if a is None or a.shape != shape:
        a = _kept[name] = np.zeros(shape, dtype)
    return a


# ------------------------------------------------------------------------------------------------------- reading a picture
def picture(path, scale, shape, out=None):
    """8-bit RGB at working scale: the first half of mf.frames.load, the same pixels.  The copy that convert("RGB") makes of an RGB picture is
    left out, and the picture is resized before it is turned into an array, not after.
    out: an array (rows, columns, 4) for the pixels (red, green, blue, 255); the JPEG decoder then writes into it without a copy."""
    im = fr.open_picture(path)
    if im.format == "JPEG" and scale > 1:
        im.draft("RGB", (im.width // scale, im.height // scale))
    h, w = shape
    to = None if out is None else Image.frombuffer("RGBX", (w, h), out, "raw", "RGBX", 0, 1).im       # Pillow's view of the same memory
    if to is not None and im.format == "JPEG" and im.mode == "RGB" and im.size == (w, h):
        im.im = to                                    # Pillow makes its own memory only when there is none
        im.load()
        if im.im is to:
            return out
    im.load()                                         # a damaged file: the error comes from here, as before
    if im.mode != "RGB":
        im = im.convert("RGB")
    if im.size != (w, h):                             # as mf.frames.reduce_to
        k = max(1, int(round(im.width / w)))
        if k > 1:
            im = im.reduce(k)
        if im.size != (w, h):
            im = im.resize((w, h), Image.BILINEAR)
    if to is None:
        return np.asarray(im)
    to.paste(im.im, (0, 0, w, h))
    return out


def load(path, scale, shape):
    """Replaces mf.frames.load: picture and smooth_lum."""
    raw = picture(path, scale, shape)
    return raw, smooth_lum(raw)


# ------------------------------------------------------------------------------------------------------------- smoothing
def _weigh(x, o, t, across):
    """One pass of ndi.correlate1d with seven symmetric weights, in its order of additions (so the same rounding)."""
    n = x.shape[across] - 6
    s = (lambda i: x[:, i:i + n]) if across else (lambda i: x[i:i + n])
    np.multiply(s(3), _W0, out=o)
    for i, w in ((0, _W3), (1, _W2), (2, _W1)):
        np.add(s(i), s(6 - i), out=t)
        np.multiply(t, w, out=t)
        np.add(o, t, out=o)


def _smooth(fill, H, W, out):
    """ndi.gaussian_filter(picture, 0.7) for a float32 picture of H x W px (at least 8 x 8) into out, strip by strip: scipy also sums in double
    precision and rounds to float32 after each of the two passes.  fill(y0, y1, to) writes the rows y0..y1-1 of the picture into
    the double precision array `to`.  Yields the number of finished rows after each strip."""
    N = ROWS
    x, o, t = np.empty((N + 6, W)), np.empty((N, W)), np.empty((N, W))
    v, h = np.empty((N, W), np.float32), np.empty((N, W + 6))
    fill(0, 3, x[3:6])
    x[:3] = x[5:2:-1]                                 # beyond the border the picture is mirrored
    for y in range(0, H, N):
        n = min(N, H - y)
        have = min(n, H - 3 - y)                      # rows y + 3 ... are new
        if have > 0:
            fill(y + 3, y + 3 + have, x[6:6 + have])
        for q in range(max(have, 0), n):
            x[6 + q] = x[5 + 2 * (H - 3 - y) - q]     # row H + k is row H - 1 - k
        _weigh(x[:n + 6], o[:n], t[:n], 0)
        np.copyto(v[:n], o[:n], casting="same_kind")
        g = h[:n]
        g[:, 3:-3] = v[:n]
        g[:, :3] = g[:, 5:2:-1]
        g[:, -3:] = g[:, -4:-7:-1]
        _weigh(g, o[:n], t[:n], 1)
        np.copyto(out[y:y + n], o[:n], casting="same_kind")
        x[:6] = x[N:N + 6].copy()
        yield y + n


def smooth_lum(raw, out=None, half=None):
    """Replaces mf.frames.smooth_lum: ((R + G) + B) / 3 in linear light, smoothed over 0.7 px.  R + G comes from one table.
    raw may have a fourth byte per pixel.  half: an array for every second row and column of the result (for sigma_map)."""
    H, W = raw.shape[:2]
    if min(H, W) < 8:
        return _smooth_lum(raw)
    if raw.strides[2] != 1 or raw.flags.c_contiguous is False:
        raw = np.ascontiguousarray(raw)
    rg = np.ndarray((H, W), np.uint16, buffer=raw, strides=raw.strides[:2])      # bytes 0 and 1 of every pixel; their order does not matter
    blue, third, ix = raw[..., 2], np.float32(3), np.empty((ROWS, W), np.intp)

    def fill(y0, y1, to):
        i = ix[:y1 - y0]
        np.copyto(i, rg[y0:y1])
        a = PAIR[i]
        np.copyto(i, blue[y0:y1])
        a += LUT[i]
        a /= third
        to[:] = a
    if out is None:
        out = np.empty((H, W), np.float32)
    y = 0
    for y1 in _smooth(fill, H, W, out):               # ROWS is even: every strip begins with an even row
        if half is not None:
            half[y // 2:(y1 + 1) // 2] = out[y:y1:2, ::2]
        y = y1
    return out


# ------------------------------------------------------------------------------------------------------------- medians
def _median_mad(c):
    """np.median of each row of c (float32, an even number 2h of values, no NaN), and the median distance from it, np.median(|c - m|).
    c is sorted in place.  m lies between the two middle values, so the distances below m and those above m are two rising lists;
    the h smallest distances are the first h - a of one list and the first a of the other, and the median is the mean of the
    largest of them and the next one.  a is found by halving the range."""
    c.sort(axis=1)
    h, k, inf = c.shape[1] // 2, np.arange(len(c)), np.float32(np.inf)
    m = (c[:, h - 1] + c[:, h]) / np.float32(2)
    a, step = np.zeros(len(c), np.intp), max(h // 2, 1)
    while True:                                       # m - c[column] > c[h + column] - m holds for the first a columns only
        at = np.minimum(a + step, h) - 1
        a = np.where(m - c[k, at] > c[k, h + at] - m, at + 1, a)
        if step == 1:
            break
        step = (step + 1) // 2
    while True:
        at = np.minimum(a, h - 1)
        more = (a < h) & (m - c[k, at] > c[k, h + at] - m)
        if not more.any():
            break
        a = a + more
    up, dn = a > 0, a < h
    below, above = c[k, a - up], c[k, h + a - 1]                                      # column a - 1
    below1, above1 = c[k, a - (a == h)], c[k, h + a - (a == h)]                       # column a
    s0 = np.maximum(np.where(dn, m - below1, -inf), np.where(up, above - m, -inf))
    s1 = np.minimum(np.where(up, m - below, inf), np.where(dn, above1 - m, inf))
    return m, (s0 + s1) / np.float32(2)


# --------------------------------------------------------------------------------------------------------- the sky of a frame
class _Sky:
    """ndi.uniform_filter(sky level of every cell repeated over its 32 x 32 px, 32): the mean over 32 px of a picture made of 32 px squares
    is a straight line between the middles of the squares.  scipy sums in double precision, where these sums are exact (sky levels are
    whole multiples of 2^-36), and rounds to float32 after each direction; so does this."""
    ramp = np.arange(float(CELL))

    def __init__(self, level):
        ny, nx = level.shape
        p = np.vstack([level[:1], level, level[-1:]]).astype(np.float64)
        q = np.arange(ny * CELL) + CELL // 2
        k, o = q // CELL, (q % CELL)[:, None]
        v = (p[k] + (p[k + 1] - p[k]) * o / CELL).astype(np.float32)                 # every row, for each column of cells
        self.v = np.hstack([v[:, :1], v, v[:, -1:]]).astype(np.float64)
        self.step = (self.v[:, 1:] - self.v[:, :-1]) / CELL
        self.a = np.empty((ROWS, nx + 1, CELL))

    def rows(self, y0, y1, out):
        """Rows y0..y1-1 into out (float32)."""
        a = self.a[:y1 - y0]
        np.multiply(self.step[y0:y1, :, None], self.ramp, out=a)
        np.add(a, self.v[y0:y1, :-1, None], out=a)
        np.copyto(out, a.reshape(y1 - y0, -1)[:, CELL // 2:-CELL // 2], casting="same_kind")

    def at(self, y, x):
        k, o = np.divmod(x + CELL // 2, CELL)
        return (self.v[y, k] + self.step[y, k] * o).astype(np.float32)


def quality(raw):
    """Replaces mf.frames.quality: the same steps in the same order (see there), so the same numbers.
    Sky level per cell: the 8-bit values are sorted, not their light; the inverse sRGB curve rises, so the middle ones stay the middle ones.
    Peaks: only pixels above 5 sigma are compared with their eight neighbours."""
    g8 = raw[..., 1]
    ny, nx = g8.shape[0] // CELL, g8.shape[1] // CELL
    if ny < 1 or nx < 1:
        return _quality(raw)
    H, W = ny * CELL, nx * CELL
    c = np.empty((nx, CELL, CELL), np.float32)
    f = c.reshape(nx, CELL * CELL)
    mid, mean8 = np.empty((ny, nx, 2), np.intp), np.empty((ny, nx), np.float32)
    for j in range(ny):
        c[:] = g8[j * CELL:(j + 1) * CELL, :W].reshape(CELL, nx, CELL).swapaxes(0, 1)
        mean8[j] = f.mean(1)                                 # whole numbers, sums below 2^24: exact
        f.sort(axis=1)
        mid[j] = f[:, CELL * CELL // 2 - 1:CELL * CELL // 2 + 1]
    bgc = (LUT[mid[..., 0]] + LUT[mid[..., 1]]) / np.float32(2)
    step = np.interp(bgc, LUT, np.gradient(LUT))             # one 8-bit step in linear light at this level
    sky_light = _Sky(bgc)
    ix, b32 = np.empty((ROWS, W), np.intp), np.empty((ROWS, W), np.float32)

    def fill(y0, y1, to):                                    # light above the local sky
        i, q = ix[:y1 - y0], b32[:y1 - y0]
        np.copyto(i, g8[y0:y1, :W])
        g = LUT[i]
        sky_light.rows(y0, y1, q)
        g -= q
        to[:] = g
    sm, sgc, spots = _scratch("sm", (H, W)), np.empty((ny, nx)), []
    for done in _smooth(fill, H, W, sm):
        if done % CELL:
            continue
        j = done // CELL - 1
        s = sm[done - CELL:done]
        c[:] = s.reshape(CELL, nx, CELL).swapaxes(0, 1)
        sgc[j] = np.maximum(1.4826 * _median_mad(f)[1], 0.3 * step[j])
        lim = 5 * sgc[j]                                     # s > lim in double precision = s > the largest float32 number not above lim
        l32 = lim.astype(np.float32)
        l32 = np.where(l32 > lim, np.nextafter(l32, np.float32(-np.inf)), l32)
        spots.append(np.flatnonzero(s > np.repeat(l32, CELL)) + (done - CELL) * W)
    p, flat = np.concatenate(spots), sm.ravel()
    y, x = np.divmod(p, W)
    p = p[(y >= 4) & (y < H - 4) & (x >= 4) & (x < W - 4)]
    v = flat[p]
    for q in (1, -1, W, -W, W + 1, W - 1, 1 - W, -1 - W):                                       # the largest of its 3 x 3 px
        k = v >= flat[p + q]
        p, v = p[k], v[k]
    y, x = np.divmod(p, W)
    snr = v / sgc[y // CELL, x // CELL]
    cnt = np.bincount(y // CELL * nx + x // CELL, minlength=ny * nx).reshape(ny, nx).astype(np.float64)
    dens = ndi.uniform_filter(cnt, 5)
    sky = dens >= 0.25 * max(np.percentile(dens, 90), 1e-9)
    k = np.nonzero((snr > 20) & (g8[y, x] < 235))[0]
    k = k[np.argsort(-snr[k])][:300]
    fw = el = np.nan
    if len(k) >= 20:
        yy, xx = np.mgrid[-3:4, -3:4]
        ys, xs = np.clip(y[k, None, None] + yy, 0, H - 1), np.clip(x[k, None, None] + xx, 0, W - 1)
        s = LUT[g8[ys, xs]] - sky_light.at(ys, xs)
        s = np.clip(s - np.median(s[:, [0, -1]], (1, 2))[:, None, None], 0, None)
        n = s.sum((1, 2))
        mx, my = (s * xx).sum((1, 2)) / n, (s * yy).sum((1, 2)) / n
        cxx = (s * (xx - mx[:, None, None]) ** 2).sum((1, 2)) / n
        cyy = (s * (yy - my[:, None, None]) ** 2).sum((1, 2)) / n
        cxy = (s * (xx - mx[:, None, None]) * (yy - my[:, None, None])).sum((1, 2)) / n
        tr, det = cxx + cyy, cxx * cyy - cxy ** 2
        d = np.sqrt(np.maximum(tr * tr / 4 - det, 0))
        fw = float(np.median(2.355 * np.sqrt(np.maximum(tr / 2, 0))))
        el = float(np.median(np.sqrt((tr / 2 + d) / np.maximum(tr / 2 - d, 1e-6))))
    good = snr > 7
    return dict(n_stars=int(good.sum()), star_width_px=fw, elong=el, sky_fraction=float(sky.mean()),
                sky_bg_8bit=float(np.median(mean8[sky])) if sky.any() else float(np.median(g8)),
                sky_noise_linear=float(np.median(sgc[sky])) if sky.any() else float("nan")), np.c_[x[good], y[good]]


# --------------------------------------------------------------------------------------------------- new light in one frame
def _widest(x, y, n, d, across):
    """Largest value of n rows (columns) within d px on both sides, from the first n + 2 d rows (columns) of x, as ndi.maximum_filter1d(., 2 d + 1):
    x is grown to a window of 2, 4, 8 ... px, and the last step lets two such windows overlap.  y: a second array of the same size.
    Returns the array that holds the result in its first n rows (columns), and the other one."""
    w, full = 1, 2 * d + 1
    while w < full:
        s = min(w, full - w)
        w += s
        m = n + full - w
        if across:
            np.maximum(x[:, :m], x[:, s:m + s], out=y[:, :m])
        else:
            np.maximum(x[:m], x[s:m + s], out=y[:m])
        x, y = y, x
    return x, y


def _widest_strips(nbs, d):
    """ndi.maximum_filter(the larger of the neighbour pictures, 2 d + 1), strip by strip: yields the first row and the strip.  Beyond the
    border scipy mirrors the picture, which brings no value that is not in the window already, so there the window is just cut off."""
    H, W = nbs[0].shape
    if d > 8 * CELL:                                  # a very wide window (twilight with pauses): the two arrays would need (H + 2 d)(W + 2 d) px each
        yield 0, ndi.maximum_filter(nbs[0] if len(nbs) == 1 else np.maximum(nbs[0], nbs[1]), 2 * d + 1)
        return
    N, inf = 2 * CELL if d <= CELL else H, np.float32(np.inf)
    a, b = np.empty((N + 2 * d, W + 2 * d), np.float32), np.empty((N + 2 * d, W + 2 * d), np.float32)
    for y in range(0, H, N):
        n = min(N, H - y)
        y0, y1 = max(y - d, 0), min(y + n + d, H)
        r0 = y0 - y + d
        r1 = r0 + y1 - y0
        a[r0:r1, :d] = a[r0:r1, d + W:] = -inf
        if len(nbs) == 1:
            a[r0:r1, d:d + W] = nbs[0][y0:y1]
        else:
            np.maximum(nbs[0][y0:y1], nbs[1][y0:y1], out=a[r0:r1, d:d + W])
        p, q = _widest(a[r0:r1], b[r0:r1], W, d, True)
        x, z = (a, b) if np.shares_memory(p[:1, :1], a) else (b, a)
        x[:r0, :W] = x[r1:n + 2 * d, :W] = -inf
        x, z = _widest(x[:, :W], z[:, :W], n, d, False)
        yield y, x[:n]


def _sigma_rows(a, b, W):
    """mf.streaks.sigma_map of two pictures W px wide, given every second row and column of them (a, b): one row per row of cells, and a last
    row for what lies below the last whole cell."""
    d = a - b
    h = CELL // 2
    ny, nx = d.shape[0] // h, d.shape[1] // h
    c = d[:ny * h, :nx * h].reshape(ny, h, nx, h).swapaxes(1, 2).reshape(ny * nx, h * h)
    s = 1.4826 * _median_mad(c)[1].reshape(ny, nx) / np.sqrt(2)
    s = ndi.median_filter(s, 3)
    rows = np.full((ny + 1, W), np.median(s), np.float32)
    rows[:ny, :nx * CELL] = np.repeat(s, CELL, 1)[:, :W]
    return np.maximum(rows, 1e-6)


def sigma_map(a, b, box=CELL):
    """Replaces mf.streaks.sigma_map: the same medians, sorted once (_median_mad)."""
    if box != CELL or min(a.shape) < CELL:
        return _sigma_map(a, b, box)
    rows = _sigma_rows(a[::2, ::2], b[::2, ::2], a.shape[1])
    return rows[np.minimum(np.arange(a.shape[0]) // CELL, len(rows) - 1)]


def difference(G, nbs, d):
    """Replaces mf.streaks.difference: R = G - max_d(neighbours) and its noise map."""
    R = np.empty(G.shape, np.float32)
    for y, ref in _widest_strips(nbs, d):
        np.subtract(G[y:y + len(ref)], ref, out=R[y:y + len(ref)])
    return R, sigma_map(G, nbs[0])


# ------------------------------------------------------------------------------------------------------ groups of pixels
def _groups(px, R, W):
    """The groups of touching pixels (sides and corners) that may be a streak, from the sorted pixel numbers px = y W + x of a mask: a list of
    (ys, xs) per group, the pixels in the order of the rows, the groups in the order of ndi.label (by the first pixel).

    Built from the runs of pixels along the rows: a run touches the runs of the row above that begin at most one px behind its end and end at
    most one px before its begin.

    Left out, without any effect on the result:
    - groups under MIN_PIX pixels, and groups whose box is too small, whatever their light.  The finder's length is sqrt(12 v), v = the largest
      eigenvalue of np.cov(x, y, aweights = w) = the largest value, over the directions s, of
      sum_(i < j) w_i w_j (s_i - s_j)^2 / (2 sum_(i < j) w_i w_j): half a weighted mean of squared distances.  So v <= D^2 / 2, D = the
      diagonal of the box, and the length is at most sqrt(6) D: a streak of MIN_LEN = 12.5 px needs D > 5.1 px.
    - groups whose length or length / width, from sums over all groups at once, misses the finder's limit by more than one part in 10 000
      (the rounding is a thousand times smaller).  find() works out the exact numbers of the others as before."""
    if not len(px):
        return []
    y = px // W
    key = px + y                                      # W + 1 numbers per row: the rows do not touch
    cut = np.flatnonzero(key[1:] - key[:-1] != 1) + 1
    i0, i1 = np.concatenate([[0], cut]), np.concatenate([cut, [len(px)]])
    k0, k1, n = key[i0], key[i1 - 1], len(i0)
    lo, hi = np.searchsorted(k1, k0 - (W + 2)), np.searchsorted(k0, k1 - W, side="right")
    m = np.maximum(hi - lo, 0)
    at = np.concatenate([[0], np.cumsum(m)])
    above = np.arange(at[-1]) + np.repeat(lo - at[:-1], m)
    _, lab = connected_components(csr_matrix((np.ones(at[-1], np.int8), above, at), shape=(n, n)), directed=False)
    order = np.argsort(lab, kind="stable")            # runs group by group, each group in the order of the rows
    g0 = np.flatnonzero(np.diff(lab[order], prepend=-1))
    g1 = np.append(g0[1:], n)
    ry = y[i0]
    x0, x1, size = k0 - ry * (W + 1), k1 - ry * (W + 1), i1 - i0
    dx = np.maximum.reduceat(x1[order], g0) - np.minimum.reduceat(x0[order], g0)
    dy = ry[order[g1 - 1]] - ry[order[g0]]
    ok = np.flatnonzero((np.add.reduceat(size[order], g0) >= sk.MIN_PIX) & (6.0 * (dx * dx + dy * dy) >= sk.MIN_LEN ** 2 * (1 - 1e-6)))
    if not len(ok):
        return []
    ok = ok[np.argsort(order[g0[ok]])]
    runs = np.concatenate([order[a:b] for a, b in zip(g0[ok], g1[ok])])
    end = np.cumsum(size[runs])
    p = px[np.arange(end[-1]) + np.repeat(i0[runs] - end + size[runs], size[runs])]       # the pixels, group after group
    n = np.add.reduceat(size[order], g0)[ok]
    end = np.cumsum(n)
    first = end - n
    ys, xs = np.divmod(p, W)
    w = np.clip(R.ravel()[p], 0, None).astype(np.float64) + 1e-9
    u, v = (xs - np.repeat(xs[first], n)).astype(np.float64), (ys - np.repeat(ys[first], n)).astype(np.float64)
    add = lambda q: np.add.reduceat(q, first)
    s0, su, sv = add(w), add(w * u), add(w * v)
    f = s0 - add(w * w) / s0
    cuu, cvv, cuv = (add(w * u * u) - su * su / s0) / f, (add(w * v * v) - sv * sv / s0) / f, (add(w * u * v) - su * sv / s0) / f
    mid, d = (cuu + cvv) / 2, np.hypot((cuu - cvv) / 2, cuv)
    length, width = np.sqrt(12 * np.maximum(mid + d, 0)), np.sqrt(12 * np.maximum(mid - d, 1e-6))
    ok = np.flatnonzero((length >= sk.MIN_LEN * (1 - 1e-4)) & (length >= sk.MIN_RATIO * (1 - 1e-4) * width))
    return [(ys[first[k]:end[k]], xs[first[k]:end[k]]) for k in ok]


def new_light(G, nbs, d, halves=None):
    """The first half of the search in one frame (mf.streaks.difference, then S = R / sigma > THRESH and binary_dilation in find): R, its
    noise per row of cells, and the numbers y W + x of the pixels above the threshold and their four neighbours.
    halves: every second row and column of G and of nbs[0], when they are there already."""
    H, W = G.shape
    R, T, S0, m = _scratch("R", (H, W)), _scratch("T", (H + 2, W + 2), bool), np.empty((CELL, W), np.float32), np.empty((CELL, W), bool)
    T[:, 0] = T[:, -1] = T[0] = T[-1] = False
    sig = _sigma_rows(*(halves or (G[::2, ::2], nbs[0][::2, ::2])), W)
    for y, ref in _widest_strips(nbs, d):
        for a in range(y, y + len(ref), CELL):
            b = min(a + CELL, H)
            r, S = R[a:b], S0[:b - a]
            np.subtract(G[a:b], ref[a - y:b - y], out=r)
            np.divide(r, sig[min(a // CELL, len(sig) - 1)], out=S)
            np.greater(S, sk.THRESH, out=T[a + 1:b + 1, 1:-1])
    px = []
    for a in range(0, H, CELL):
        b = min(a + CELL, H)
        t, u = T[a + 1:b + 1], m[:b - a]
        np.logical_or(t[:, 1:-1], t[:, :-2], out=u)
        for v in (t[:, 2:], T[a:b, 1:-1], T[a + 2:b + 2, 1:-1]):
            np.logical_or(u, v, out=u)
        px.append(np.flatnonzero(u) + a * W)
    return R, sig, np.concatenate(px)


def streaks(R, sig, px, raw_new, raw_old, scale):
    """The second half of mf.streaks.find: the finder's own formulas, for the groups that can be a streak (_groups)."""
    full = lambda v: scale * v + (scale - 1) / 2             # working px -> full-size px
    res = []
    for ys, xs in _groups(px, R, R.shape[1]):
        r = R[ys, xs]
        w = np.clip(r, 0, None) + 1e-9
        my, mx = np.average(ys, weights=w), np.average(xs, weights=w)
        C = np.cov(np.vstack([xs - mx, ys - my]), aweights=w)
        ev, evec = np.linalg.eigh(C)
        length, width = np.sqrt(12 * max(ev[1], 0)), np.sqrt(12 * max(ev[0], 1e-6))      # working px
        if length < sk.MIN_LEN or length / width < sk.MIN_RATIO:
            continue
        u = evec[:, 1]
        t = (xs - mx) * u[0] + (ys - my) * u[1]
        a, b = t.min(), t.max()
        S = r / sig[np.minimum(ys // CELL, len(sig) - 1), xs]
        col = (LUT[raw_new[ys, xs, :3]] - np.mean([LUT[o[ys, xs, :3]] for o in raw_old], 0)).sum(0) * scale ** 2
        res.append(dict(x0=full(mx + a * u[0]), y0=full(my + a * u[1]), x1=full(mx + b * u[0]), y1=full(my + b * u[1]),
                        length_px=float(length * scale), width_px=float(width * scale), n_pix=int(len(xs)),
                        peak_snr=float(S.max()), mean_snr=float(S.mean()),
                        light=float(r.sum() * scale ** 2), r=float(col[0]), g=float(col[1]), b=float(col[2]),
                        _mid_w=(float(mx), float(my))))
    return res


def run_chunk(job):
    """Replaces mf.streaks.run_chunk (see there): the same steps with the functions of this module; the pictures are read once, and
    the arrays of a picture no longer needed are used again."""
    paths, first, last, d, scale, shape = job
    h, w = shape
    win, out, free = {}, [], []                       # win[j] = pixels, smoothed light, every second row and column of it
    _tiles_of.clear()                                 # 50 MB from the step before
    _kept.pop("rate", None)
    for i in range(first, last):
        need = [j for j in (i - 1, i, i + 1) if 0 <= j < len(paths)]
        for j in list(win):
            if j not in need:
                q = win.pop(j)
                if not isinstance(q, Exception):
                    free.append(q)
        rec = dict(path=paths[i])
        try:
            for j in need:
                if j not in win:
                    try:
                        q = free.pop() if free else (np.empty((h, w, 4), np.uint8), np.empty((h, w), np.float32),
                                                     np.empty(((h + 1) // 2, (w + 1) // 2), np.float32))
                        picture(paths[j], scale, shape, q[0])
                        smooth_lum(q[0], q[1], q[2])
                        win[j] = q
                    except Exception as err:
                        win[j] = err
            if isinstance(win[i], Exception):
                raise win[i]
            q, stars = quality(win[i][0])
            rec.update(q)
            nb = [j for j in need if j != i and not isinstance(win[j], Exception)]
            rec["neighbours"] = len(nb)
            found = []
            if nb:
                new = new_light(win[i][1], [win[j][1] for j in nb], d[i], (win[i][2], win[nb[0]][2]))
                found = streaks(*new, win[i][0], [win[j][0] for j in nb], scale)
                for s in found:
                    s["star_density"] = fr.star_density(stars, s.pop("_mid_w"), shape, sk.DENSITY_RADIUS)
            rec["streaks"] = found
        except Exception as err:
            rec.update(error=repr(err), streaks=[], neighbours=0)
        out.append(rec)
    return out


# ---------------------------------------------------------------------------------------------------- motion of the stars
TILE, GRID = 256, (6, 4)                              # as mf.frames.shift_field
_win = np.outer(np.hanning(TILE), np.hanning(TILE))
_tiles_of = {}


def _tiles(path, scale, shape):
    """The first half of mf.frames.shift_field for one picture: the Fourier transform of every tile less its Gaussian of 3 px.  Only the rows of
    the tiles are turned into light and smoothed, with enough rows around them, so that every value is the same as in the whole picture."""
    H, W = shape
    q = picture(path, scale, shape, _scratch("rate", (H, W, 4), np.uint8))
    out = []
    for cy in np.linspace(TILE / 2, H - TILE / 2, GRID[1]):
        y0 = int(cy - TILE / 2)
        top = max(y0 - 4, 0)
        G = smooth_lum(q[top:y0 + TILE + 4])
        for cx in np.linspace(TILE / 2, W - TILE / 2, GRID[0]):
            x0 = int(cx - TILE / 2)
            a = G[y0 - top:y0 - top + TILE, x0:x0 + TILE]
            out.append(np.fft.fft2((a - ndi.gaussian_filter(a, 3)) * _win))
    return out


def rate_job(job):
    """Replaces find_meteors._rate_job: star motion (working px per second) from two consecutive frames; the formulas of mf.frames.shift_field.
    The transforms of the last two pictures are kept: the second picture of a pair is often the first of the next."""
    a, b, dt, scale, shape = job
    try:
        if min(shape) < TILE + 8:
            return _rate_job(job)
        for p in (a, b):
            if (p, scale, shape) not in _tiles_of:
                for k in [k for k in _tiles_of if k != (a, scale, shape)]:
                    del _tiles_of[k]
                _tiles_of[p, scale, shape] = _tiles(p, scale, shape)
        f = []
        for Fa, Fb in zip(_tiles_of[a, scale, shape], _tiles_of[b, scale, shape]):
            F = Fa * np.conj(Fb)
            c = np.fft.fftshift(np.real(np.fft.ifft2(F / np.maximum(np.abs(F), 1e-12))))
            j = np.unravel_index(np.argmax(c), c.shape)
            if c[j] < 8 * c.std() or not (1 <= j[0] < TILE - 1 and 1 <= j[1] < TILE - 1):
                continue
            sub = []
            for ax in (0, 1):                        # parabola through the peak and its neighbours
                m1, z, p1 = (c[j[0] - 1, j[1]], c[j], c[j[0] + 1, j[1]]) if ax == 0 else (c[j[0], j[1] - 1], c[j], c[j[0], j[1] + 1])
                den = m1 - 2 * z + p1
                sub.append(j[ax] + (0.5 * (m1 - p1) / den if den != 0 else 0) - TILE // 2)
            f.append(float(np.hypot(*sub)))
        f = np.array(f)
        f = f[f <= 4 * np.median(f) + 2] if len(f) else f
        return float(np.percentile(f, 90)) / dt if len(f) >= 6 and dt > 0 else np.nan
    except Exception:
        return np.nan


# ------------------------------------------------------------------------------------------- the photo folder, camera data
@lru_cache(maxsize=4096)
def _real(folder):
    return Path(folder).resolve()


def inside(p, folder):
    """Replaces mf.exif.inside: for a picture file its folder is resolved once, not once per file (0.5 ms each on Windows)."""
    p = Path(p)
    if p.suffix.lower() not in exif.RAW_EXT | exif.IMAGE_EXT or "~" in p.name or p.is_symlink():
        return _inside(p, folder)
    try:
        (_real(str(p.parent)) / p.name).relative_to(_real(str(folder)))
        return True
    except ValueError:
        return False


def find_images(root, exclude=None, recursive=True, raw=True):
    """Replaces mf.exif.find_images: the same files in the same order.  The listing of a folder already says what is a file, and the
    output folder is recognised once per folder; only links are looked at one by one."""
    root = Path(root)
    out = exclude and Path(exclude).resolve()
    pics, raws, stack = [], defaultdict(list), [str(root)]
    while stack:
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                entries = list(it)
        except OSError:
            if d == str(root) and not recursive:
                raise
            continue
        own = None                                    # is this folder the output folder, or in it?
        for e in entries:
            try:
                if e.is_dir(follow_symlinks=False):
                    if recursive:
                        stack.append(e.path)
                    continue
                ok = e.is_file() and (len(e.path) < 260 or os.path.isfile(e.path))      # (Windows may not open longer paths: left out, as before)
            except OSError:
                continue
            if not ok or e.name.startswith("._"):
                continue
            p = Path(e.path)
            ext = p.suffix.lower()
            if ext not in exif.IMAGE_EXT and not (raw and ext in exif.RAW_EXT):
                continue
            if exclude:
                if e.is_symlink():
                    if _inside(p, exclude):
                        continue
                else:
                    if own is None:
                        own = _inside(d, out)
                    if own:
                        continue
            if ext in exif.IMAGE_EXT:
                pics.append(p)
            else:
                raws[(p.parent, p.stem.lower())].append(p)
    have = {(p.parent, p.stem.lower()) for p in pics}
    for k, ps in raws.items():
        if k not in have:
            pics.append(min(ps, key=lambda q: (q.suffix.lower() in exif.PREVIEW_LAST, q.name)))
    return sorted(pics)


# --------------------------------------------------------------------------------------------------- the worker processes
PIECE = 60                                            # frames in one piece of the frame pass, at most
WORKER_GB, SPARE_GB = 0.6, 0.5                        # memory of one worker (measured: 0.21 Nikon Z 8, 0.35 Olympus, 0.40 Sony, 0.54 the largest case); left free


def workers(n):
    """Replaces find_meteors.workers: n if it is given; else the number of processors less one, at most 12, as before, and now no more than fit
    into the memory that is free at the start (but at least two).  Why still 12: measured on an i7-14700F (8 fast and 12 small cores, 28
    processors), 12, 16, 19, 23 and 27 workers did 14.4, 14.1, 14.0, 13.2 and 13.2 frames per s."""
    if n:
        return max(1, n)
    fit = (psutil.virtual_memory().available / 1e9 - SPARE_GB) / WORKER_GB
    return int(max(1, min((os.cpu_count() or 2) - 1, 12, max(2, fit))))


def _calm():
    """Start of a worker process.  On Windows it keeps the normal priority, as in version 1.1: with a lower one the search all but stood still
    as soon as other programs kept every core busy (10 photos: not done after 240 s instead of 8 s)."""
    full_speed()
    try:
        q = psutil.Process()
        if os.name != "nt":
            q.nice(5)
    except (psutil.Error, OSError):
        pass


def pieces(jobs, nw):
    """The jobs of the frame pass (stretches of frames of one session) cut into pieces.  Large pieces first, because every piece reads the frame
    before and after it once more; smaller and smaller ones at the end, so that no worker is idle for long.  A piece carries only the
    paths it needs, not those of the whole session."""
    left, out = sum(j[2] - j[1] for j in jobs), []
    for paths, first, last, d, scale, shape in jobs:
        while first < last:
            most = min(max(left // (3 * nw), 4), PIECE)
            n = -(-(last - first) // -(-(last - first) // most))              # the rest of the stretch in equal parts
            a, b = max(first - 1, 0), min(first + n + 1, len(paths))
            out.append((paths[a:b], first - a, first + n - a, d[a:b], scale, shape))
            first, left = first + n, left - n
    return out


class Pool:
    """Takes the place of ProcessPoolExecutor in find_meteors.run: one set of worker processes for all steps (starting them takes some
    seconds each time), and a better division of two of the steps.  close() ends the processes."""
    ex, n = None, 0

    def __init__(self, n):
        if Pool.ex is None or Pool.n != n:
            Pool.close()
            Pool.ex, Pool.n = ProcessPoolExecutor(n, initializer=_calm), n

    def __enter__(self):
        return self

    def __exit__(self, kind, *_):
        if kind is not None:
            Pool.close()

    @staticmethod
    def close():
        if Pool.ex is not None:
            Pool.ex.shutdown(cancel_futures=True)
            Pool.ex = None

    def submit(self, fn, *args):
        return Pool.ex.submit(fn, *args)

    def map(self, fn, *lists, chunksize=1):
        if fn is run_chunk:                           # in the order in which they are done: find_meteors.run files each frame by its path
            return self._frames(list(lists[0]))
        if fn is rate_job:                            # pairs that share a picture go to the same worker
            chains = []
            for j in lists[0]:
                if chains and chains[-1][-1][1] == j[0]:
                    chains[-1].append(j)
                else:
                    chains.append([j])
            return (v for vs in Pool.ex.map(rate_chain, chains) for v in vs)
        if fn is fm._exif_job:                        # a small folder: smaller portions, so that every worker gets one
            lists = [list(lists[0])]
            chunksize = max(1, min(chunksize, len(lists[0]) // (4 * Pool.n)))
        return Pool.ex.map(fn, *lists, chunksize=chunksize)

    @staticmethod
    def _frames(jobs):
        todo = {Pool.ex.submit(run_chunk, j) for j in pieces(jobs, Pool.n)}
        while todo:
            done, todo = wait(todo, return_when=FIRST_COMPLETED)
            for f in done:
                yield f.result()


def rate_chain(jobs):
    return [rate_job(j) for j in jobs]


fr.load, fr.smooth_lum, fr.quality = load, smooth_lum, quality
sk.sigma_map, sk.difference, sk.run_chunk = sigma_map, difference, run_chunk
exif.inside, exif.find_images = inside, find_images
fm._rate_job, fm.workers, fm.ProcessPoolExecutor, fm.CHUNK = rate_job, workers, Pool, 10 ** 9       # CHUNK: Pool cuts the pieces
