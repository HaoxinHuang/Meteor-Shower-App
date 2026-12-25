"""Denoising and glow of one meteor: the functions of the approved glow.  Taken unchanged from a longer script by package/github_copy.py."""
import numpy as np
from scipy import ndimage as ndi
from scipy.signal import fftconvolve

import meteor as met


LUM = np.asarray(met.LUM, np.float32)


def trail_coords(path, xx, yy):
    """Position along the trail u (0 at start, 1 at end, beyond the ends < 0 or > 1), distance d from it,
    and the unit tangent (tx, ty) of the nearest piece; the end pieces are extended past the ends."""
    P = np.asarray(path, float)
    A, B = P[:-1], P[1:]
    ln = np.maximum(np.linalg.norm(B - A, axis=1), 1e-6)
    tau = (B - A) / ln[:, None]
    s0 = np.r_[0.0, np.cumsum(ln)[:-1]]
    D = np.full(xx.shape, np.inf)
    S, TX, TY = (np.zeros(xx.shape) for _ in range(3))
    for k in range(len(A)):
        rx, ry = xx - A[k, 0], yy - A[k, 1]
        t = rx * tau[k, 0] + ry * tau[k, 1]
        tc = np.clip(t, -np.inf if k == 0 else 0.0, np.inf if k == len(A) - 1 else ln[k])
        d = np.hypot(rx - tc * tau[k, 0], ry - tc * tau[k, 1])
        b = d < D
        D[b], S[b], TX[b], TY[b] = d[b], s0[k] + tc[b], tau[k, 0], tau[k, 1]
    return S / ln.sum(), D, TX, TY, float(ln.sum())


REL = np.array([0.15, 0.3, 0.5, 0.75, 1.0])          # blur widths tried, as fractions of the widest


def moffat_kernel(a, beta, reach):
    """Tapered Moffat profile of unit sum: (1 + r^2/a^2)^-beta cos^2(pi r / 2R), zero beyond R = reach a."""
    R = reach * a
    n = int(np.ceil(R))
    y, x = np.mgrid[-n:n + 1, -n:n + 1]
    r = np.hypot(x, y)
    k = (1 + r ** 2 / a ** 2) ** (-beta) * np.where(r < R, np.cos(0.5 * np.pi * r / R) ** 2, 0)
    return k / k.sum()


def blur_gauss(L, s):
    return np.stack([ndi.gaussian_filter(L[..., c], s, mode="constant") for c in range(3)], -1)


def blur_moffat(beta, reach):
    def f(L, a):
        k = moffat_kernel(a, beta, reach)
        return np.stack([fftconvolve(L[..., c], k, mode="same") for c in range(3)], -1).astype(np.float32)
    return f


def variable_blur(L, want, widest, blur):
    """Blur whose width changes from pixel to pixel: blurs at widths REL * widest, linear interpolation in width."""
    scales = widest * REL
    stack = np.stack([blur(L, s) for s in scales])
    want = np.clip(want, scales[0], scales[-1])
    j = np.clip(np.searchsorted(scales, want) - 1, 0, len(scales) - 2)
    f = ((want - scales[j]) / (scales[j + 1] - scales[j]))[..., None]
    return (1 - f) * np.take_along_axis(stack, j[None, ..., None], 0)[0] + f * np.take_along_axis(stack, (j + 1)[None, ..., None], 0)[0]


def saturate(A, sat):
    """Colour saturation of added light A about its own grey (equal luminance), as the star glow does."""
    Y = A @ LUM
    c = A / np.maximum(Y, 1e-12)[..., None]
    return (Y[..., None] * np.clip(1 + sat * (c - 1), 0.05, None)).astype(np.float32)


def soften_arrays(L, box0, path, noise, prm):
    """Steps 1-3 for one meteor layer L (h x w x 3, linear) whose top-left pixel is box0 (x, y);
    path: points of the visible trail, start to end, in the same pixel frame."""
    length = float(np.linalg.norm(np.diff(np.asarray(path, float), axis=0), axis=1).sum())
    frac = prm.get("glow_frac", 0.0)
    gs = float(np.clip(frac * length, 2.0, prm["glow_sigma"])) if frac > 0 else prm["glow_sigma"]
    double = prm.get("mode", "single") == "double"
    if double:                                          # light per px of trail sets gain and width (star rule)
        lam = float(np.clip(L, 0, None).sum()) / max(length, 1.0)
        b = max(lam, 1e-6) / prm["lam_ref"]
        g_c = prm["core_gain"] * b ** (prm["gamma"] - 1)
        g_h = prm["halo_gain"] * b ** (prm["gamma"] - 1)
        s_c = prm["core_sigma"] * b ** (0.5 * prm["core_kappa"])
        a_h = prm["halo_a"] * b ** (0.5 * prm["halo_kappa"])
        pad = int(np.ceil(max(3 * s_c, prm["halo_reach"] * a_h))) + 4
    else:
        pad = int(np.ceil(3 * gs)) + 4
    L = np.pad(L, ((pad, pad), (pad, pad), (0, 0)))
    x0, y0 = box0[0] - pad, box0[1] - pad
    yy, xx = np.mgrid[0:L.shape[0], 0:L.shape[1]]
    u, d, tx, ty, _ = trail_coords(path, xx + x0, yy + y0)
    band = d < 9

    # 1. smoothing along the trail only
    sa = prm["along"]
    m = np.arange(-int(np.ceil(3 * sa)), int(np.ceil(3 * sa)) + 1)
    g = np.exp(-0.5 * (m / sa) ** 2)
    g /= g.sum()
    iy, ix = np.nonzero(band)
    L1 = np.zeros_like(L)
    for c in range(3):
        acc = np.zeros(len(iy), np.float32)
        for mk, gk in zip(m, g):
            acc += gk * ndi.map_coordinates(L[..., c], [iy + mk * ty[iy, ix], ix + mk * tx[iy, ix]], order=1, mode="constant")
        L1[iy, ix, c] = acc

    # 2. noise gate at k sigma', sigma' = noise_ratio * sky noise of the meteor's own frame (noise_ratio = 0.65 was
    #    measured: along-trail smoothing of pure sky in 3 previews left 0.52-0.76 of the noise; the preview noise is
    #    blotchy, so averaging along the trail removes less than for independent pixels).
    #    The strip-edge values below are kept only as a record; bright trails spill light into that edge.
    Y1 = L1 @ LUM
    wing = band & (d > 3.5) & (d < 6) & (u > 0.1) & (u < 0.9)
    Y0 = L @ LUM
    sig_raw = 1.4826 * np.median(np.abs(Y0[wing])) if wing.sum() > 30 else np.nan
    sig1 = 1.4826 * np.median(np.abs(Y1[wing])) if wing.sum() > 30 else np.nan
    sig_gate = noise * prm["noise_ratio"]
    q = (prm["gate"] * sig_gate) ** 2
    L2 = np.clip(L1 * (Y1 ** 2 / (Y1 ** 2 + q + 1e-30))[..., None], 0, None).astype(np.float32)

    # 3. soft glow, widest in the middle of the trail, nothing at the ends
    w = np.where((u > 0) & (u < 1), np.sin(np.pi * np.clip(u, 0, 1)), 0.0) ** prm["taper"]
    extra = {}
    if double:
        Hc = variable_blur(L2, s_c * w, s_c, blur_gauss)
        Hh = variable_blur(L2, a_h * w, a_h, blur_moffat(prm["halo_beta"], prm["halo_reach"]))
        G = saturate(w[..., None] * (g_c * Hc + g_h * Hh), prm["saturation"])
        L3 = (L2 + G).astype(np.float32)
        extra = dict(light_per_px=lam, core_gain=g_c, halo_gain=g_h, core_sigma_px=s_c, halo_a_px=a_h,
                     light_core=float((w[..., None] * g_c * Hc).sum()), light_halo=float((w[..., None] * g_h * Hh).sum()))
    else:
        H = variable_blur(L2, gs * w, gs, blur_gauss)
        L3 = (L2 + prm["glow"] * w[..., None] * H).astype(np.float32)

    stats = dict(length_px=length, glow_sigma_px=gs, noise_src=noise, **extra,
                 sigma_raw=float(sig_raw), sigma_along=float(sig1),
                 light_raw=float(L.sum()), light_denoised=float(L2.sum()), light_soft=float(L3.sum()))
    return np.array([x0, y0]), L2, L3, stats
