"""Streaks that appear in one frame only.

    R_i = G L_i - max_d( G L_(i-1), G L_(i+1) )

L = linear light (mean of R, G, B), G = Gaussian smoothing (0.7 px), max_d = the
largest value within d px.  d covers the motion of the stars between the frames,
so stars cancel and only new light stays.  Pixels with R_i > 3 sigma are grouped;
long, thin groups are streaks.  sigma comes from the difference of two frames.

Coordinates are reported in full-size pixels of the original picture.
"""
import numpy as np
from scipy import ndimage as ndi

from . import frames as fr

THRESH = 3.0          # sigma
MIN_LEN = 12.5        # working px (25 px at full size for a 5184 px wide picture)
MIN_RATIO = 5.0       # length / width
MIN_PIX = 5           # working px
DENSITY_RADIUS = 125  # working px, star density around a streak


def sigma_map(a, b, box=32):
    """Noise of one smoothed frame, from the difference of two frames (MAD per cell)."""
    d = (a - b)[::2, ::2]
    ny, nx = d.shape[0] // (box // 2), d.shape[1] // (box // 2)
    c = d[:ny * box // 2, :nx * box // 2].reshape(ny, box // 2, nx, box // 2).swapaxes(1, 2).reshape(ny, nx, -1)
    s = 1.4826 * np.median(np.abs(c - np.median(c, 2)[..., None]), 2) / np.sqrt(2)
    s = ndi.median_filter(s, 3)
    full = np.repeat(np.repeat(s, box, 0), box, 1)
    out = np.full(a.shape, np.median(s), np.float32)
    out[:full.shape[0], :full.shape[1]] = full[:a.shape[0], :a.shape[1]]
    return np.maximum(out, 1e-6)


def difference(G, nbs, d):
    """R = G - max_d(neighbours) and its noise map."""
    ref = nbs[0] if len(nbs) == 1 else np.maximum(nbs[0], nbs[1])
    ref = ndi.maximum_filter(ref, 2 * d + 1)
    return G - ref, sigma_map(G, nbs[0])


def find(R, sig, raw_new, raw_old, scale):
    S = R / sig
    m = ndi.binary_dilation(S > THRESH, iterations=1)
    lab, n = ndi.label(m, structure=np.ones((3, 3)))
    if n == 0:
        return []
    size = np.bincount(lab.ravel(), minlength=n + 1)[1:]
    objs = ndi.find_objects(lab)
    full = lambda v: scale * v + (scale - 1) / 2            # working px -> full-size px
    res = []
    for k in np.nonzero(size >= MIN_PIX)[0] + 1:
        sy, sx = objs[k - 1]
        ys, xs = np.nonzero(lab[sy, sx] == k)
        ys, xs = ys + sy.start, xs + sx.start
        w = np.clip(R[ys, xs], 0, None) + 1e-9
        my, mx = np.average(ys, weights=w), np.average(xs, weights=w)
        C = np.cov(np.vstack([xs - mx, ys - my]), aweights=w)
        ev, evec = np.linalg.eigh(C)
        length, width = np.sqrt(12 * max(ev[1], 0)), np.sqrt(12 * max(ev[0], 1e-6))      # working px
        if length < MIN_LEN or length / width < MIN_RATIO:
            continue
        u = evec[:, 1]
        t = (xs - mx) * u[0] + (ys - my) * u[1]
        a, b = t.min(), t.max()
        col = (fr.LUT[raw_new[ys, xs]] - np.mean([fr.LUT[o[ys, xs]] for o in raw_old], 0)).sum(0) * scale ** 2
        res.append(dict(x0=full(mx + a * u[0]), y0=full(my + a * u[1]), x1=full(mx + b * u[0]), y1=full(my + b * u[1]),
                        length_px=float(length * scale), width_px=float(width * scale), n_pix=int(len(xs)),
                        peak_snr=float(S[ys, xs].max()), mean_snr=float(S[ys, xs].mean()),
                        light=float(R[ys, xs].sum() * scale ** 2), r=float(col[0]), g=float(col[1]), b=float(col[2]),
                        _mid_w=(float(mx), float(my))))
    return res


def run_chunk(job):
    """Quality of frames first..last-1 of one session, and their streaks.

    job = (paths, first, last, d, scale, shape): paths of the whole session in time order,
    d[i] = star-motion window of frame i (working px).  Each picture is read once.
    """
    paths, first, last, d, scale, shape = job
    win, out = {}, []
    for i in range(first, last):
        need = [j for j in (i - 1, i, i + 1) if 0 <= j < len(paths)]
        for j in list(win):
            if j not in need:
                del win[j]
        rec = dict(path=paths[i])
        try:
            for j in need:
                if j not in win:
                    try:
                        win[j] = fr.load(paths[j], scale, shape)
                    except Exception as err:
                        win[j] = err
            if isinstance(win[i], Exception):
                raise win[i]
            q, stars = fr.quality(win[i][0])
            rec.update(q)
            nb = [j for j in need if j != i and not isinstance(win[j], Exception)]
            rec["neighbours"] = len(nb)
            found = []
            if nb:
                R, sig = difference(win[i][1], [win[j][1] for j in nb], d[i])
                found = find(R, sig, win[i][0], [win[j][0] for j in nb], scale)
                for s in found:
                    s["star_density"] = fr.star_density(stars, s.pop("_mid_w"), shape, DENSITY_RADIUS)
            rec["streaks"] = found
        except Exception as err:
            rec.update(error=repr(err), streaks=[], neighbours=0)
        out.append(rec)
    return out
