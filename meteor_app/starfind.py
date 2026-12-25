"""Star search of a large picture, the fast form of meteor_registration/stars.py for step 3 (basemap.base_stars).

Every function gives the same bits as the one it replaces.  What costs less:
- a picture of 8 or 16 bit has 256 or 65 536 different values: linear light comes from a table (_tables);
- only the parts of a background map that are used are made (level or noise), and it is spread over the pixels with
  sums along rows (spread) instead of ndimage.map_coordinates;
- the largest of 7 x 7 pixels is asked only of pixels above the threshold (peaks);
- the star centres are worked out in groups that stay in the processor's cache (centroid).
Pictures are handled in stripes of one row of background cells for the same reason.
"""
import numpy as np
from scipy import ndimage as ndi
from scipy.spatial import cKDTree

from stars import srgb_to_linear

BOX = 32                                             # side of a background cell [px], as in stars.background
LUM = np.array([0.30, 0.50, 0.20], np.float32)       # luminance mix of stars.detect
SIGMA, LIMIT, SHARP, EDGE = 1.2, 6.0, 1.4, 8         # stars.detect: sigma_psf, threshold, window, edge
_TABLES = {}


def _tables(top):
    """Linear light of a picture value 0..top (float32), and the same times each part of LUM."""
    if top not in _TABLES:
        lin = srgb_to_linear(np.arange(top + 1, dtype=np.uint16).astype(np.float32) / top)
        _TABLES[top] = (lin, *(lin * k for k in LUM))
    return _TABLES[top]


def light(b, top):
    """Luminance and red of a part of the picture in linear light, float32: srgb_to_linear(b / top) @ LUM and its [..., 0].
    b: (h, w, 3) or (h, w) whole numbers with top 255 or 65535, or float32 in [0, 1] with top None."""
    h, w = b.shape[:2]
    lum, red = np.empty((h, w), np.float32), np.empty((h, w), np.float32)
    for y in range(0, h, BOX):
        s, m, r = b[y:y + BOX], lum[y:y + BOX], red[y:y + BOX]
        R, G, B = (s, s, s) if s.ndim == 2 else (s[..., k] for k in range(3))
        if top is None:
            r[:] = srgb_to_linear(R)
            G, B = srgb_to_linear(G) * LUM[1], srgb_to_linear(B) * LUM[2]
        else:
            lin, _, g, bl = _tables(top)
            np.take(lin, R, out=r, mode="clip")
            G, B = g[G], bl[B]
        np.multiply(r, LUM[0], out=m)
        m += G
        m += B
    return lum, red


def reduce(b, top, f):
    """basemap._reduce: the mean over f x f pixels, float32 RGB in [0, 1].  The additions are done in the order numpy's mean uses
    (pixel by pixel within a cell; the sums of its rows first when the file holds one colour after the other), so the rounding is
    the same.  Worked out colour by colour, which numpy does faster."""
    h, w = b.shape[0] // f, b.shape[1] // f
    out = np.empty((h, w, 3), np.float32)
    n, by_rows = max(1, 32 // f), b.ndim == 3 and b.strides[2] > b.strides[1]
    for y in range(0, h, n):
        for k in range(3):
            s = b[y * f:min(y + n, h) * f, :w * f]
            s = (s if s.ndim == 2 else s[..., k]).astype(np.float32)
            if top is not None:
                s /= np.float32(top)
            a = s[0::f, 0::f].copy()
            for i in range(f):
                r = s[i::f, 0::f].copy() if i and by_rows else a
                for j in range(1 if by_rows or not i else 0, f):
                    r += s[i::f, j::f]
                if r is not a:
                    a += r
            a /= f * f
            out[y:y + n, :, k] = a
    return out


def cells(img, noise=False):
    """Median of every BOX x BOX cell, smoothed over 3 x 3 cells; noise: 1.4826 x the median distance from it instead.
    stars.background makes both, and spreads both over the pixels.  Sorting 1024 numbers is faster than numpy's median."""
    h, w = img.shape
    ny, nx, half = h // BOX, w // BOX, BOX * BOX // 2
    out = np.empty((ny, nx), np.float32)

    def middle(c):
        c.sort(axis=1)
        m = (c[:, half - 1] + c[:, half]) / 2
        m[np.isnan(c[:, -1])] = np.nan
        return m
    for i in range(ny):
        c = img[i * BOX:(i + 1) * BOX, :nx * BOX].reshape(BOX, nx, BOX).swapaxes(0, 1).reshape(nx, -1).copy()
        m = middle(c)
        out[i] = middle(np.abs(c - m[:, None])) if noise else m
    return ndi.median_filter(np.float32(1.4826) * out if noise else out, 3)


def spread(g, h, w):
    """The grid g of cells() over h x w pixels, straight lines between the cell centres: yields (rows, float32 values), stripe by
    stripe.  Same numbers as ndimage.map_coordinates(order=1, mode="nearest") in stars.background, which adds up the four corners
    of every pixel: here first along x, once per row of cells, then along y.  The weights are multiples of 1/64, so the products
    and (unless two neighbouring cells differ more than 10^5 times) the sums are exact in float64, in either order."""
    def axis(n, m):
        c = np.clip((np.arange(n) - (BOX - 1) / 2) / BOX, 0, m - 1)
        i = np.floor(c).astype(np.intp)
        return i, i + (c > i), 1 - (c - i), c - i              # (weight 0: no neighbour, it could be NaN)
    g = g.astype(np.float64)
    (i0, i1, p0, p1), (j0, j1, q0, q1) = axis(h, g.shape[0]), axis(w, g.shape[1])
    g = g[:, j0] * q0 + g[:, j1] * q1
    a, b = np.empty((BOX // 2, w)), np.empty((BOX // 2, w))
    for y in range(0, h, BOX // 2):                      # within such a stripe i0 and i1 do not change
        s = slice(y, min(y + BOX // 2, h))
        n = s.stop - y
        np.multiply(g[i0[y]], p0[s][:, None], out=a[:n])
        np.multiply(g[i1[y]], p1[s][:, None], out=b[:n])
        a[:n] += b[:n]
        yield s, a[:n].astype(np.float32)


def peaks(s):
    """Pixels above LIMIT that are the largest of their 7 x 7 neighbours and at least EDGE px inside the picture: rows iy, columns ix
    in reading order.  The same as (s == ndimage.maximum_filter(s, 7)) & (s > LIMIT)."""
    h, w = s.shape
    if np.isnan(s.min()):                                # a float picture with holes (NaN): the filter has its own way with them
        i, j = np.nonzero((s == ndi.maximum_filter(s, 7))[EDGE:h - EDGE, EDGE:w - EDGE] & (s[EDGE:h - EDGE, EDGE:w - EDGE] > LIMIT))
        return i + EDGE, j + EDGE
    found = [np.zeros(0, np.intp)]
    for y in range(EDGE, h - EDGE, BOX):
        e = min(y + BOX, h - EDGE)
        c = s[y:e, EDGE:w - EDGE]
        k = c > np.float32(LIMIT)
        for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            k &= c >= s[y + dy:e + dy, EDGE + dx:w - EDGE + dx]
        i, j = np.nonzero(k)
        found.append((i + y) * w + j + EDGE)
    i, f = np.concatenate(found), s.ravel()
    v = f[i]
    for dy, dx in sorted(((dy, dx) for dy in range(-3, 4) for dx in range(-3, 4) if abs(dy) + abs(dx) > 1), key=lambda d: d[0] ** 2 + d[1] ** 2):
        k = v >= f[i + dy * w + dx]
        i, v = i[k], v[k]
    return i // w, i % w


def centroid(res, ix, iy, window=SHARP, R=5, light_of=None):
    """stars.centroid (the same steps), in groups of stars.  Returns x, y; with light_of also the sum of that picture over the
    pixels within 4.5 px of (ix, iy), as stars.detect takes the flux."""
    n, m = 256 if R <= 5 else 64, 2 * R + 1
    d = np.arange(-R, R + 1)
    dy, dx = np.repeat(d, m), np.tile(d, m)
    disc = np.hypot(dx, dy) <= 4.5
    X, Y, F, k = np.empty(len(ix)), np.empty(len(ix)), np.empty(len(ix)), -(2 * window ** 2)
    for a in range(0, len(ix), n):
        g = slice(a, a + n)
        yy = np.clip(iy[g, None] + dy, 0, res.shape[0] - 1)
        xx = np.clip(ix[g, None] + dx, 0, res.shape[1] - 1)
        at = yy * res.shape[1] + xx
        stamp = res.ravel()[at].astype(np.float64)
        xx, yy, x, y = xx.astype(np.float64), yy.astype(np.float64), ix[g].astype(float), iy[g].astype(float)
        wx, wy, w, t = np.empty_like(xx), np.empty_like(xx), np.empty_like(xx), np.empty_like(xx)
        for _ in range(15):
            np.subtract(xx, x[:, None], out=wx)
            np.subtract(yy, y[:, None], out=wy)
            np.multiply(wx, wx, out=w)
            np.multiply(wy, wy, out=t)
            w += t
            w /= k
            np.exp(w, out=w)
            w *= stamp
            tot = np.maximum(w.sum(1), 1e-9)
            x = x + np.clip(2 * np.multiply(w, wx, out=t).sum(1) / tot, -0.5, 0.5)
            y = y + np.clip(2 * np.multiply(w, wy, out=t).sum(1) / tot, -0.5, 0.5)
        X[g], Y[g] = x, y
        if light_of is not None:
            F[g] = np.where(disc, light_of.ravel()[at].astype(np.float64), 0).sum(1)
    return (X, Y, F) if light_of is not None else (X, Y)


def detect(lum, red):
    """stars.detect for a picture given as light() makes it (both arrays are used up): positions (N, 2) and flux, brightest first,
    and red without its background.  snr and elong of stars.detect are not made: step 3 does not use them."""
    h, w = lum.shape
    for s, b in spread(cells(lum), h, w):
        lum[s] -= b
    for s, b in spread(cells(red), h, w):
        red[s] -= b
    flt = ndi.gaussian_filter(lum, SIGMA)
    for s, b in spread(cells(flt, noise=True), h, w):
        flt[s] /= np.maximum(b, np.float32(1e-7), out=b)
    iy, ix = peaks(flt)
    del flt
    x, y, flux = centroid(red, ix, iy, light_of=lum)
    ok = (np.hypot(x - ix, y - iy) < 1.6) & (flux > 0)
    P, flux = np.c_[x, y][ok], flux[ok]
    o = np.argsort(-flux)
    return P[o], flux[o], red


def stars(b, top, scales, copies=None):
    """basemap.base_stars for a picture or a part of one (b, top: see light): positions (N, 2), flux, and the copy each star was found
    on (1, 2 or 4), brightest first.  Red light without its background is made once, not again for the stars of the copies.
    copies: a dict that gets the reduced copies, by their factor."""
    P, F, red = detect(*light(b, top))
    src = [np.ones(len(P), int)]
    for f in scales:
        c = reduce(b, top, f)
        if copies is not None:
            copies[f] = c
        P2, F2, _ = detect(*light(c, None))
        P2, F2 = P2 * f + (f - 1) / 2, F2 * f * f
        new = cKDTree(P).query(P2)[0] > 2.0 * f if len(P) else np.ones(len(P2), bool)
        P2, F2 = P2[new], F2[new]
        if len(P2):
            ix, iy = np.round(P2[:, 0]).astype(int), np.round(P2[:, 1]).astype(int)
            x, y = centroid(red, ix, iy, window=0.6 * f + 0.4, R=int(2 * f + 2))
            ok = np.hypot(x - P2[:, 0], y - P2[:, 1]) < f               # the full-size centre must agree
            P2, F2 = np.c_[x, y][ok], F2[ok]
        P, F = np.vstack([P, P2]), np.r_[F, F2]
        src.append(np.full(len(P2), f))
    o = np.argsort(-F)
    return P[o], F[o], np.concatenate(src)[o]
