"""Reading a frame, rating its sky, and measuring how fast the stars move.

All work is done on a reduced picture (the "working scale"): the long side is
brought down to at least 2000 px by a factor 1, 2, 4 or 8.  For JPEG the decoder
does this directly, which is about 4 times faster than a full decode.
Pixel values are turned into linear light with the inverse sRGB curve.
"""
import numpy as np
from PIL import Image
from scipy import ndimage as ndi

from .exif import open_picture

LUT = np.array([v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in np.arange(256) / 255], np.float32)
CELL = 32                    # cell size (working px) for sky level, noise and star counts


def working_scale(w, h, min_side=2000):
    s = 1
    for k in (2, 4, 8):
        if max(w, h) / k >= min_side:
            s = k
    return s


def work_shape(w, h, scale):
    """Size (rows, columns) of the working picture; the JPEG decoder rounds up."""
    return -(-h // scale), -(-w // scale)


def load(path, scale, shape):
    """8-bit RGB at working scale (rows, columns = shape), and its linear luminance smoothed over 0.7 px."""
    im = open_picture(path)
    if im.format == "JPEG" and scale > 1:
        im.draft("RGB", (im.width // scale, im.height // scale))
    raw = reduce_to(np.asarray(im.convert("RGB")), shape)
    return raw, smooth_lum(raw)


def smooth_lum(raw):
    L = LUT[raw[..., 0]]
    L += LUT[raw[..., 1]]
    L += LUT[raw[..., 2]]
    L /= 3
    return ndi.gaussian_filter(L, 0.7)


def reduce_to(raw, shape):
    """Bring a decoded picture to the expected working size (the JPEG decoder may stop at a larger scale)."""
    h, w = shape
    if raw.shape[0] == h and raw.shape[1] == w:
        return raw
    k = max(1, int(round(raw.shape[1] / w)))
    im = Image.fromarray(raw)
    if k > 1:
        im = im.reduce(k)
    if im.size != (w, h):
        im = im.resize((w, h), Image.BILINEAR)
    return np.asarray(im)


def cells(z, box=CELL):
    ny, nx = z.shape[0] // box, z.shape[1] // box
    return z[:ny * box, :nx * box].reshape(ny, box, nx, box).swapaxes(1, 2).reshape(ny, nx, -1)


def quality(raw):
    """Sky level, noise, stars and star width of one frame (working scale).

    Stars: local maxima of the smoothed green light above 5 sigma of the local noise.
    Sky cells: cells whose star density is at least 25 % of the 90th percentile cell
    (clouds and ground have few stars).  Width: second moments of the 300 brightest
    unclipped stars, FWHM = 2.355 sigma (working px; the picture is undersampled,
    so use it to compare frames, not as a true star size).
    """
    g8 = raw[..., 1]
    g = LUT[g8]
    c = cells(g)
    bgc = np.median(c, 2)
    step = np.interp(bgc, LUT, np.gradient(LUT))             # one 8-bit step in linear light at this level
    up = lambda q: np.repeat(np.repeat(q, CELL, 0), CELL, 1)
    H, W = bgc.shape[0] * CELL, bgc.shape[1] * CELL
    r = g[:H, :W] - ndi.uniform_filter(up(bgc), CELL)        # light above the local sky
    sm = ndi.gaussian_filter(r, 0.7)
    cs = cells(sm)
    sgc = np.maximum(1.4826 * np.median(np.abs(cs - np.median(cs, 2)[..., None]), 2), 0.3 * step)
    sig = up(sgc)
    peak = (sm > 5 * sig) & (sm == ndi.maximum_filter(sm, 3))
    peak[:4] = peak[-4:] = False
    peak[:, :4] = peak[:, -4:] = False
    y, x = np.nonzero(peak)
    snr = sm[y, x] / sig[y, x]
    cnt = np.zeros(bgc.shape)
    np.add.at(cnt, (y // CELL, x // CELL), 1)
    dens = ndi.uniform_filter(cnt, 5)
    sky = dens >= 0.25 * max(np.percentile(dens, 90), 1e-9)
    k = np.nonzero((snr > 20) & (g8[y, x] < 235))[0]
    k = k[np.argsort(-snr[k])][:300]
    fw = el = np.nan
    if len(k) >= 20:
        yy, xx = np.mgrid[-3:4, -3:4]
        s = r[np.clip(y[k, None, None] + yy, 0, H - 1), np.clip(x[k, None, None] + xx, 0, W - 1)]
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
                sky_bg_8bit=float(np.median(cells(g8.astype(np.float32))[sky].mean(-1))) if sky.any() else float(np.median(g8)),
                sky_noise_linear=float(np.median(sgc[sky])) if sky.any() else float("nan")), np.c_[x[good], y[good]]


def star_density(stars, centre, shape, radius):
    """Stars within `radius` of `centre`, relative to the mean density of the frame (1 = normal sky)."""
    if len(stars) == 0:
        return 0.0
    d2 = ((stars - np.asarray(centre)) ** 2).sum(1)
    area = np.pi * radius ** 2
    return float((d2 < radius ** 2).sum() / area / (len(stars) / (shape[0] * shape[1])))


def shift_field(Ga, Gb, tile=256, grid=(6, 4)):
    """Star motion between two frames, measured in tiles by phase correlation.

    Returns the shift length (working px) of every tile where the correlation peak is clear.
    The sky turns about the celestial pole, so the shift differs between tiles; the
    largest shifts are what the neighbour comparison must cover.
    """
    H, W = Ga.shape
    out = []
    win = np.outer(np.hanning(tile), np.hanning(tile))
    for cy in np.linspace(tile / 2, H - tile / 2, grid[1]):
        for cx in np.linspace(tile / 2, W - tile / 2, grid[0]):
            y0, x0 = int(cy - tile / 2), int(cx - tile / 2)
            a = Ga[y0:y0 + tile, x0:x0 + tile]
            b = Gb[y0:y0 + tile, x0:x0 + tile]
            a = (a - ndi.gaussian_filter(a, 3)) * win
            b = (b - ndi.gaussian_filter(b, 3)) * win
            F = np.fft.fft2(a) * np.conj(np.fft.fft2(b))
            c = np.real(np.fft.ifft2(F / np.maximum(np.abs(F), 1e-12)))
            c = np.fft.fftshift(c)
            j = np.unravel_index(np.argmax(c), c.shape)
            if c[j] < 8 * c.std() or not (1 <= j[0] < tile - 1 and 1 <= j[1] < tile - 1):
                continue
            sub = []
            for ax in (0, 1):                        # parabola through the peak and its neighbours
                m1, z, p1 = (c[j[0] - 1, j[1]], c[j], c[j[0] + 1, j[1]]) if ax == 0 else (c[j[0], j[1] - 1], c[j], c[j[0], j[1] + 1])
                den = m1 - 2 * z + p1
                sub.append(j[ax] + (0.5 * (m1 - p1) / den if den != 0 else 0) - tile // 2)
            out.append(float(np.hypot(*sub)))
    return np.array(out)
