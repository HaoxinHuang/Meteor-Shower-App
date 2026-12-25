"""Extraction of the meteor light from image 2.

A meteor moves on a straight line in space, so its image lies on a great circle
of the sphere.  Strip coordinates around that circle:
    s = angle along the track, t = angle across the track,
both multiplied by UNIT, so that one unit is about one pixel.
"""
from dataclasses import dataclass

import numpy as np
from scipy import ndimage as ndi

UNIT = 2400.0                 # strip units per radian (about 1 px)
LUM = np.array([0.30, 0.50, 0.20])


@dataclass
class Track:
    """Great circle in the camera frame of image 2: start e1, direction e2, normal n."""
    e1: np.ndarray
    e2: np.ndarray
    n: np.ndarray
    s_end: float = 0.0        # where the streak meets the picture edge

    @classmethod
    def through(cls, d1, d2):
        n = np.cross(d1, d2)
        n /= np.linalg.norm(n)
        return cls(d1, np.cross(n, d1), n, np.arccos(np.clip(d1 @ d2, -1, 1)) * UNIT)

    def direction(self, s, t=0.0):
        s, t = np.broadcast_arrays(np.asarray(s, float) / UNIT, np.asarray(t, float) / UNIT)
        return (np.cos(t)[..., None] * (np.cos(s)[..., None] * self.e1 + np.sin(s)[..., None] * self.e2)
                + np.sin(t)[..., None] * self.n)

    def coordinates(self, d):
        return np.arctan2(d @ self.e2, d @ self.e1) * UNIT, np.arcsin(np.clip(d @ self.n, -1, 1)) * UNIT


def sample_strip(lin, cam, track, s, t, y0=0):
    """Image values on the (s, t) grid, bilinear; NaN outside the picture."""
    S, T = np.meshgrid(s, t, indexing="ij")
    p = cam.project(track.direction(S, T))
    return np.stack([ndi.map_coordinates(lin[..., k], [p[..., 1] - y0, p[..., 0]], order=1, cval=np.nan)
                     for k in range(3)], -1)


def refine_track(lin, cam, seed, y0, block=12):
    """Move the two rough seed points onto the streak.

    The centre of light across the track is measured in blocks along the track;
    a straight line in (s, t) corrects the great circle.  The remaining scatter
    tests the lens model at the place of the meteor.
    """
    d1, d2 = cam.unproject(np.array(seed, float))
    t = np.arange(-20, 20.25, 0.5)
    for _ in range(8):
        track = Track.through(d1, d2)
        s = np.arange(0, track.s_end)
        v = sample_strip(lin, cam, track, s, t, y0) @ LUM
        v = v[np.isfinite(v).all(1)]
        nb = len(v) // block
        v = np.median((v - np.median(v[:, np.abs(t) > 8], 1)[:, None])[:nb * block].reshape(nb, block, -1), 1)
        w = np.clip(v, 0, None) * (np.abs(t) < 6)
        tc = (w * t).sum(1) / np.maximum(w.sum(1), 1e-9)
        snr = v[:, np.abs(t) < 2].mean(1) / (1.4826 * np.median(np.abs(v[:, np.abs(t) > 8])))
        sb = (np.arange(nb) + .5) * block
        g = snr > 12
        line = np.polyfit(sb[g], tc[g], 1)
        d1, d2 = track.direction(np.array([0, track.s_end]), np.polyval(line, [0, track.s_end]))
    dev = tc[g] - np.polyval(line, sb[g])
    chord = cam.project(track.direction(np.linspace(0, track.s_end, 101)))
    u = (chord[-1] - chord[0]) / np.linalg.norm(chord[-1] - chord[0])
    sag = np.abs(u[0] * (chord[:, 1] - chord[0, 1]) - u[1] * (chord[:, 0] - chord[0, 0])).max()
    return track, dict(blocks=int(g.sum()), rms_about_great_circle_px=float(dev.std()),
                       max_px=float(np.abs(dev).max()), bow_against_straight_line_px=float(sag))


def extract(lin, cam, track, y0, core=3.0, edge=5.0):
    """Meteor light on the pixel grid of image 2 (linear values, may be negative).

    signal = (image - local background) * across-track window * start ramp.
    Stars that touch the streak are replaced by the running median of the
    streak along its own direction.
    """
    h, w = lin.shape[:2]
    s = np.arange(-60.0, track.s_end + 30)
    t = np.arange(-20, 20.25, 0.5)
    strip = sample_strip(lin, cam, track, s, t, y0)
    wing = strip[:, np.abs(t) > 8]
    bg = np.full((len(s), 3), np.nan)
    for a in range(len(s)):                                  # background: wings, 51 units long
        q = wing[max(0, a - 25):a + 26].reshape(-1, 3)
        if np.isfinite(q[:, 0]).sum() > 200:
            bg[a] = np.nanmedian(q, 0)
    good = np.isfinite(bg[:, 0])
    bg = np.stack([np.interp(s, s[good], bg[good, k]) for k in range(3)], -1)
    bg = ndi.gaussian_filter1d(bg, 10, axis=0)
    sig = strip - bg[:, None]
    noise = 1.4826 * np.nanmedian(np.abs((sig @ LUM)[:, np.abs(t) > 8]))

    # running median along the streak: the smooth streak without stars
    model = np.empty_like(sig)
    for a in range(len(s)):
        q = sig[max(0, a - 10):a + 11]
        ok = np.isfinite(q).all((1, 2))
        model[a] = np.median(q[ok], 0) if ok.sum() > 4 else (model[a - 1] if a else 0)

    # start of the streak: light within |t| < 2.5 over 24 units, against the same sum in the wings
    tot = np.nan_to_num(model @ LUM)
    on = ndi.uniform_filter1d(tot[:, np.abs(t) < 2.5].mean(1), 24)
    off = np.stack([ndi.uniform_filter1d(tot[:, np.abs(t - c) < 2.5].mean(1), 24) for c in (-16, -11, 11, 16)], -1)
    visible = on > 3 * max(off.std(), 1e-6)
    s0 = s[np.nonzero(~visible & (s < track.s_end * 0.5))[0].max() + 1] if (~visible).any() else s[0]

    # pixel grid
    p = cam.project(track.direction(np.array([s[0], track.s_end]), 0.0))
    x0, x1 = int(max(p[:, 0].min() - 40, 0)), int(min(p[:, 0].max() + 40, w - 1))
    top = int(max(p[:, 1].min() - 40 - y0, 0))
    yy, xx = np.mgrid[top:h, x0:x1 + 1]
    S, T = track.coordinates(cam.unproject(np.stack([xx, yy + y0], -1).astype(float)))
    at = [np.clip(S - s[0], 0, len(s) - 1), np.clip((T - t[0]) / 0.5, 0, len(t) - 1)]
    M = np.stack([ndi.map_coordinates(model[..., k], at, order=1) for k in range(3)], -1)
    B = np.stack([np.interp(S, s, bg[:, k]) for k in range(3)], -1)
    raw = lin[top:h, x0:x1 + 1] - B
    res = ndi.gaussian_filter((raw - M) @ LUM, 0.8)
    star = (res > np.maximum(9 * 0.45 * noise, 0.50 * (M @ LUM))) & (np.abs(T) < 12)
    star = ndi.binary_dilation(ndi.binary_opening(star, np.ones((2, 2))), iterations=2)
    clean = np.where(star[..., None], M, raw)
    across = np.where(np.abs(T) < core, 1.0, 0.5 + 0.5 * np.cos(np.pi * np.clip((np.abs(T) - core) / (edge - core), 0, 1)))
    ramp = np.clip((S - (s0 - 10)) / 20, 0, 1)
    window = across * ramp * (S < track.s_end + 40)
    signal = (clean * window[..., None]).astype(np.float32)

    use = window > 0.5
    prof = np.nanmedian(np.where((s > 250)[:, None], tot, np.nan), 0)
    inside = lambda a: prof[np.abs(t) <= a].sum()
    hm = np.nonzero(prof > prof.max() / 2)[0]
    info = dict(start_s=float(s0), end_s=float(track.s_end), noise_linear=float(noise),
                width_fwhm_px=float((hm[-1] - hm[0] + 1) * 0.5),
                light_within_core_fraction=float(inside(core) / inside(8)),
                pixels_in_layer=int(use.sum()), pixels_replaced_at_stars=int((star & use).sum()),
                light_fraction_replaced=float((signal.sum(-1)[star & use]).sum() / signal.sum(-1)[use].sum()),
                clipped_pixels=int(((lin[top:h, x0:x1 + 1] > 0.995).any(-1) & use & ~star).sum()),
                total_linear_light_rgb=[float(v) for v in signal.sum((0, 1), dtype=np.float64)])
    return dict(signal=signal, x0=x0, y0=top + y0, raw=raw, star=star & (window > 0), window=window, info=info,
                profile_s=s, profile_rgb=np.nan_to_num(model[:, np.abs(t) < 3].sum(1) * 0.5))
