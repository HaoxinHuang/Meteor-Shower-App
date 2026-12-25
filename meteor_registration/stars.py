"""Star detection: pixel position, flux and shape of every point source.

All pixel coordinates in this project are (x, y) with x to the right and y
down, and the centre of the top-left pixel is (0, 0).
"""
import numpy as np
from PIL import Image
from scipy import ndimage as ndi


def load_rgb(path):
    """8-bit sRGB picture as float32 in 0..1, shape (H, W, 3)."""
    return np.asarray(Image.open(path).convert("RGB"), dtype=np.float32) / 255.0


def srgb_to_linear(v):
    """Undo the sRGB transfer curve. Lightroom's own tone curve stays in."""
    v = np.asarray(v, dtype=np.float32)
    return np.where(v <= 0.04045, v / 12.92, ((v + 0.055) / 1.055) ** 2.4).astype(np.float32)


def linear_to_srgb(v):
    v = np.clip(np.asarray(v, dtype=np.float32), 0, None)
    return np.where(v <= 0.0031308, v * 12.92,
                    1.055 * np.power(np.maximum(v, 1e-9), 1 / 2.4) - 0.055).astype(np.float32)


def background(img, box=32):
    """Smooth background and noise maps from medians over box x box cells."""
    h, w = img.shape
    ny, nx = h // box, w // box
    cells = img[:ny * box, :nx * box].reshape(ny, box, nx, box).swapaxes(1, 2).reshape(ny, nx, -1)
    med = np.median(cells, axis=2)
    sig = 1.4826 * np.median(np.abs(cells - med[..., None]), axis=2)
    med = ndi.median_filter(med, 3)
    sig = ndi.median_filter(sig, 3)
    yy = (np.arange(h) - (box - 1) / 2) / box
    xx = (np.arange(w) - (box - 1) / 2) / box
    grid = np.meshgrid(yy, xx, indexing="ij")
    f = lambda a: ndi.map_coordinates(a, grid, order=1, mode="nearest").astype(np.float32)
    return f(med), f(sig)


def centroid(res, ix, iy, window=1.4, R=5):
    """Centre of light in a Gaussian window that follows the star.

    Iterates x <- x + 2 sum(w I (X - x)) / sum(w I), w = Gaussian of width
    `window` centred on the current x (the XWIN, YWIN method of SExtractor).
    """
    dy, dx = np.mgrid[-R:R + 1, -R:R + 1]
    yy = np.clip(iy[:, None, None] + dy, 0, res.shape[0] - 1)
    xx = np.clip(ix[:, None, None] + dx, 0, res.shape[1] - 1)
    stamp = res[yy, xx].astype(np.float64)
    x0, y0 = ix.astype(float), iy.astype(float)
    for _ in range(15):
        wx, wy = xx - x0[:, None, None], yy - y0[:, None, None]
        w = np.exp(-(wx ** 2 + wy ** 2) / (2 * window ** 2)) * stamp
        tot = np.maximum(w.sum((1, 2)), 1e-9)
        x0 = x0 + np.clip(2 * (w * wx).sum((1, 2)) / tot, -0.5, 0.5)
        y0 = y0 + np.clip(2 * (w * wy).sum((1, 2)) / tot, -0.5, 0.5)
    return x0, y0, xx, yy, stamp


def detect(rgb, sigma_psf=1.2, threshold=6.0, window=1.4, edge=8):
    """Find stars in an sRGB picture.

    Returns a dict of arrays: x, y (window centroid, px), flux (arbitrary
    linear units), snr (peak of the matched filter / its noise), elong.

    Detection uses a luminance mix.  The position is then measured in the RED
    channel only.  Reason (measured on these two pictures): bright stars have a
    flare that points away from the picture centre, and their cores are
    clipped.  In green and blue this moves the centroid of the brightest stars
    outward by about 0.5 px; in red the shift is below about 0.1 px.
    """
    lin = srgb_to_linear(rgb)
    lum = lin @ np.array([0.30, 0.50, 0.20], np.float32)
    bg, _ = background(lum)
    res = lum - bg
    flt = ndi.gaussian_filter(res, sigma_psf)
    _, noise = background(flt)
    s = flt / np.maximum(noise, 1e-7)
    peak = (s == ndi.maximum_filter(s, size=7)) & (s > threshold)
    peak[:edge] = peak[-edge:] = False
    peak[:, :edge] = peak[:, -edge:] = False
    iy, ix = np.nonzero(peak)

    red = lin[..., 0] - background(lin[..., 0])[0]
    x0, y0, xx, yy, stamp = centroid(red, ix, iy, window)
    total = res[yy, xx].astype(np.float64)                 # luminance, for the flux
    dy, dx = yy - iy[:, None, None], xx - ix[:, None, None]
    wx, wy = xx - x0[:, None, None], yy - y0[:, None, None]
    w = np.exp(-(wx ** 2 + wy ** 2) / (2 * window ** 2)) * stamp
    tot = np.maximum(w.sum((1, 2)), 1e-9)
    mxx, myy, mxy = (w * wx * wx).sum((1, 2)) / tot, (w * wy * wy).sum((1, 2)) / tot, (w * wx * wy).sum((1, 2)) / tot
    tr, d = mxx + myy, np.sqrt(np.maximum(((mxx - myy) / 2) ** 2 + mxy ** 2, 0))
    elong = np.sqrt(np.maximum(tr / 2 + d, 1e-6) / np.maximum(tr / 2 - d, 1e-2))
    flux = np.where(np.hypot(dx, dy) <= 4.5, total, 0).sum((1, 2))
    shift = np.hypot(x0 - ix, y0 - iy)
    ok = (shift < 1.6) & (flux > 0)
    out = dict(x=x0, y=y0, flux=flux, snr=s[iy, ix].astype(float), elong=elong)
    out = {k: v[ok] for k, v in out.items()}
    order = np.argsort(-out["flux"])
    return {k: v[order] for k, v in out.items()}
