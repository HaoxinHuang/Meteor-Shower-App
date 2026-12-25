"""Blind start for the base picture from patterns of four stars (step 6a).

Why: a stitched panorama has no single lens, so fitting one lens over a large window (the first blind solve,
basemap.window_seed) fails.  But every usual projection keeps shapes over a small patch of sky (conformal maps
exactly: stereographic, Mercator; fisheye and rectilinear frames near their centre).  So four stars a few degrees
apart look, in the picture, like the sky scaled, turned and moved: a similarity.

Code of four stars A, B, C, D (A, B the pair that defines the frame): move, turn and scale so that A -> 0 and
B -> 1 + i (complex plane); then C -> c', D -> d' and the code is h = (Re c', Im c', Re d', Im d').  h does not
change under a similarity.  Sky stars: h in the stereographic plane about the quad's centre.  Picture stars: h
from pixel positions (x + i y); a mirrored picture uses x - i y.

    star list --(all pairs A, B 1.5-5 deg apart; C, D among the 3 brightest stars inside the circle on AB)--> codes
    picture   --(bright stars spread evenly, per trial scale)--> codes --> nearest sky codes --> trial similarity
              --> quick check: more list stars predicted near the quad must be found
              --> full check: grow 2 -> 3.5 -> 5 deg, similarity -> affine -> quadratic, count vs chance
              --> seed for basemap.solve (as two clicked stars)

The star list is the part of basemap.base_list to V 7.1 (17 101 stars, whole sky); its quad index is made in a few
seconds when first needed.
"""
from __future__ import annotations

import os
import time
from itertools import chain, combinations

import numpy as np
from scipy.spatial import cKDTree

import skygeom as G

DMIN, DMAX = 1.5, 5.0          # deg: quad size (distance A-B) in the index
N_INSIDE = 3                   # C, D among the N brightest stars inside the circle on AB
CODE_TOL = 0.025               # max distance between picture and sky codes
SEL_DENSITY = 0.45             # picture stars per square degree kept for quads (the list has about 0.42)
KS = (38.0, 57.0, 25.0, 85.0, 17.0, 128.0, 11.0, 192.0, 7.5, 288.0)   # trial scales, px per degree, in this order
WIN_DEG = 16.0                 # side of a search window, deg
MAX_WIN = 6                    # windows per trial scale


def _chord(deg):
    return 2 * np.sin(np.radians(np.asarray(deg)) / 2)


def _basis_many(C):
    a = np.where(np.abs(C[:, 2:3]) < 0.9, [[0.0, 0.0, 1.0]], [[1.0, 0.0, 0.0]])
    e1 = np.cross(a, C)
    e1 /= np.linalg.norm(e1, axis=1, keepdims=True)
    e2 = np.cross(C, e1)
    return e1, e2


def _stereo_many(Vq, C, e1, e2):
    """Vq (Q, k, 3) -> complex stereographic coordinates (Q, k) about C (Q, 3): east + i north for the usual basis."""
    z = 1 + np.einsum("qkj,qj->qk", Vq, C)
    return 2 * np.einsum("qkj,qj->qk", Vq, e1) / z + 2j * np.einsum("qkj,qj->qk", Vq, e2) / z


def _codes(Z):
    """Z (Q, 4) complex positions of A, B, C, D -> codes (Q, 4)."""
    q = (Z[:, 2:] - Z[:, :1]) / (Z[:, 1:2] - Z[:, :1]) * (1 + 1j)
    return np.c_[q[:, 0].real, q[:, 0].imag, q[:, 1].real, q[:, 1].imag]


def _quads(pairs, inside):
    """Rows (A, B, C, D): for every pair A, B the pairs C, D of the N_INSIDE brightest (lowest) numbers of its list `inside`, A and B
    left out, in the order of itertools.combinations.  Whole arrays at once, in place of a loop over the pairs."""
    n = np.fromiter(map(len, inside), np.int64, len(inside))
    own = np.repeat(np.arange(len(pairs)), n)
    x = np.fromiter(chain.from_iterable(inside), np.int64, int(n.sum()))
    k = (x != pairs[own, 0]) & (x != pairs[own, 1])
    own, x = own[k], x[k]
    big = int(x.max()) + 1 if len(x) else 1
    x = np.sort(own * big + x)                                          # by pair, then by brightness
    own, x = np.divmod(x, big)
    rank = np.arange(len(x)) - np.searchsorted(own, own)                # place within the pair's list
    k = rank < N_INSIDE
    T = np.full((len(pairs), N_INSIDE), -1, np.int64)
    T[own[k], rank[k]] = x[k]
    cd = T[:, list(combinations(range(N_INSIDE), 2))]                   # (pairs, combinations, 2)
    ok = cd[..., 1] >= 0
    return np.c_[pairs[np.nonzero(ok)[0]], cd[ok]]


def build_index(V, log=print):
    """All quads of the star list: pairs A, B DMIN-DMAX apart, C and D among the N_INSIDE brightest list stars inside
    the circle with diameter AB (V is sorted brightest first, so lower index = brighter)."""
    t0 = time.time()
    tree = cKDTree(V)
    pairs = tree.query_pairs(float(_chord(DMAX)), output_type="ndarray")
    ang = np.degrees(np.arccos(np.clip((V[pairs[:, 0]] * V[pairs[:, 1]]).sum(1), -1, 1)))
    k = ang >= DMIN
    pairs, ang = pairs[k], ang[k]
    M = V[pairs[:, 0]] + V[pairs[:, 1]]
    M /= np.linalg.norm(M, axis=1, keepdims=True)
    inside = tree.query_ball_point(M, _chord(ang / 2) * 0.9999)
    Q = _quads(pairs, inside).astype(np.int32)
    C = V[Q[:, 0]] + V[Q[:, 1]]
    C /= np.linalg.norm(C, axis=1, keepdims=True)
    e1, e2 = _basis_many(C)
    codes = _codes(_stereo_many(V[Q], C, e1, e2)).astype(np.float32)
    log(f"pattern index: {len(Q)} quads of {len(V)} list stars ({DMIN}-{DMAX} deg), {time.time() - t0:.1f} s")
    return Q, codes


_INDEX = {}


def load_index(V, log=print):
    """The quad index (about 2 s to make; kept in memory for the next call)."""
    key = (len(V), float(V[:50].sum()))
    if key not in _INDEX:
        Q, codes = build_index(V, log)
        _INDEX[key] = (Q, codes, cKDTree(codes))
    return _INDEX[key]


# ------------------------------------------------------------------------------------------- picture side
# growth steps of the checks (R deg, model, match radius r0 px, + slope x distance from the quad centre px)
QUICK_STEPS = lambda q: [(1.0 * q, "cquad", 4.0, 0.03, 3.0)]
FULL_STEPS = lambda q: [(min(1.6 * q, 6.0), "cquad", 4.0, 0.03, 2.5), (min(2.4 * q, 6.0), "cquad", 4.0, 0.02, 2.5), (6.0, "quad", 4.0, 0.02, 2.5)]

PERMS = ((0, 1, 2, 3), (1, 0, 2, 3), (0, 1, 3, 2), (1, 0, 3, 2))    # A<->B, C<->D: the index keeps one order


def _select(P, cell, shape):
    """Indices (brightest first) of the brightest star in each square cell of `cell` px (P is brightest first)."""
    nx = int(shape[1] // cell) + 2
    cid = (P[:, 1] // cell).astype(np.int64) * nx + (P[:, 0] // cell).astype(np.int64)
    _, first = np.unique(cid, return_index=True)
    return np.sort(first)


def _windows(S, side, shape, n_max):
    """Square windows (x0, y0, x1, y1) holding the most selected stars, spread over the picture."""
    H, W = shape[:2]
    side = min(side, H, W)
    xs = np.unique(np.clip(np.arange(side / 2, W - side / 2 + side / 2, side / 2), side / 2, W - side / 2))
    ys = np.unique(np.clip(np.arange(side / 2, H - side / 2 + side / 2, side / 2), side / 2, H - side / 2))
    cand = []
    for cy in ys:
        x = S[np.abs(S[:, 1] - cy) < side / 2, 0]                       # the stars of this row of windows, once
        cand += [(int(n), cx, cy) for n, cx in zip((np.abs(x - xs[:, None]) < side / 2).sum(1), xs)]
    cand.sort(reverse=True)
    out = []
    for n, cx, cy in cand:
        if n < 12 or len(out) >= n_max:
            break
        if all(np.hypot(cx - ox, cy - oy) > 0.75 * side for _, ox, oy in out):
            out.append((n, cx, cy))
    return [(cx - side / 2, cy - side / 2, cx + side / 2, cy + side / 2) for _, cx, cy in out]


def _image_quads(Sw, dmin_px, dmax_px):
    """Quads of the window's selected stars Sw (brightest first): rows (A, B, C, D) of indices into Sw."""
    if len(Sw) < 4:
        return np.zeros((0, 4), int)
    t = cKDTree(Sw)
    pairs = t.query_pairs(dmax_px, output_type="ndarray")
    if not len(pairs):
        return np.zeros((0, 4), int)
    d = np.hypot(*(Sw[pairs[:, 0]] - Sw[pairs[:, 1]]).T)
    pairs, d = pairs[d >= dmin_px], d[d >= dmin_px]
    if not len(pairs):
        return np.zeros((0, 4), int)
    inside = t.query_ball_point((Sw[pairs[:, 0]] + Sw[pairs[:, 1]]) / 2, d / 2 * 0.9999)
    return _quads(pairs, inside).astype(int)


def _stereo(V, c, e1, e2):
    z = 1 + V @ c
    return 2 * (V @ e1) / z + 2j * (V @ e2) / z


def _poly_terms(w, deg):
    u, v = w.real, w.imag
    return np.stack([u ** i * v ** j for n in range(deg + 1) for i in range(n, -1, -1) for j in [n - i]], -1)


class _Model:
    """Sky plane (complex w, stereographic about c) -> pixel.
        csim   z = a0 + a1 w             similarity (conformal, constant scale)
        cquad  z = a0 + a1 w + a2 w^2    conformal with a scale gradient (a Mercator panorama, a fisheye near its centre)
        quad   x, y = real quadratic     any smooth projection, also stretched ones
    z = x + i y, or x - i y for a mirrored picture (complex models only)."""
    NPAR = dict(csim=2, cquad=3, quad=6)

    def __init__(self, w, xy, kind, mirror):
        self.kind, self.mirror = kind, mirror
        if kind == "quad":
            self.C = np.linalg.lstsq(_poly_terms(w, 2), xy, rcond=None)[0]
        else:
            z = xy[:, 0] + 1j * xy[:, 1]
            z = np.conj(z) if mirror else z
            self.a = np.linalg.lstsq(np.stack([w ** k for k in range(self.NPAR[kind])], -1), z, rcond=None)[0]

    def __call__(self, w):
        w = np.asarray(w)
        if self.kind == "quad":
            return _poly_terms(w, 2) @ self.C
        z = sum(a * w ** k for k, a in enumerate(self.a))
        z = np.conj(z) if self.mirror else z
        return np.c_[z.real, z.imag]

    def px_per_rad(self):
        return abs(self.a[1]) if self.kind != "quad" else float(np.sqrt(abs(np.linalg.det(self.C[1:3]))))


def _match(q, tree, r):
    """Which predicted points q have a detection within r px (r scalar or per point; each detection used once)."""
    d, j = tree.query(q, distance_upper_bound=float(np.max(r)))
    ok = np.isfinite(d) & (d <= r)
    if not ok.any():
        return ok, j
    _, first = np.unique(j[ok], return_index=True)
    keep = np.zeros_like(ok)
    keep[np.nonzero(ok)[0][first]] = True
    return keep, j


def _grow(model, c, e1, e2, quad_ids, steps, V, Vtree, P, shape, final_min=15):
    """Check a trial model by growing outward from the quad.  Each step (R deg, kind, r0 px, slope, r_tight px):
      - the list stars within R of the quad centre (not the quad's own four) are predicted with the current model;
      - matched to detected stars within a generous r0 + slope * (distance from the quad centre, px);
      - the model of `kind` is fitted to these pairs, robustly (3 rounds, dropping pairs far off);
      - the predictions of the refitted model are matched again within r_tight: these are the hits;
      - chance level: the same refitted predictions moved by a few radii.
    Needed at each step: hits >= 35 % of the predicted stars and >= 3 x chance + the model's parameter count.
    P: a cKDTree of detections, or an array of detections brightest first (then the brighter 5 per list star
    in the region are used).  Returns (ok, info, model)."""
    H, W = shape[:2]
    info = {}
    centre = model(np.array([0j]))[0]
    for R, kind, r0, slope, rt in steps:
        idx = np.array(Vtree.query_ball_point(c, float(_chord(R))), int)
        idx = idx[~np.isin(idx, quad_ids)]
        if len(idx) < 5:
            return False, dict(why="few list stars", R=R), model
        w = _stereo(V[idx], c, e1, e2)
        q = model(w)
        ins = np.isfinite(q).all(1) & (q[:, 0] > 4) & (q[:, 0] < W - 5) & (q[:, 1] > 4) & (q[:, 1] < H - 5)
        if ins.sum() < 5:
            return False, dict(why="few list stars inside the picture", R=R), model
        w, q = w[ins], q[ins]
        r = r0 + slope * np.hypot(*(q - centre).T)
        if isinstance(P, cKDTree):
            tree = P
        else:
            lo, hi = q.min(0) - r.max() - 2, q.max(0) + r.max() + 2
            kd = (P[:, 0] > lo[0]) & (P[:, 0] < hi[0]) & (P[:, 1] > lo[1]) & (P[:, 1] < hi[1])
            Pl = P[kd][:max(40, 5 * len(q))]
            if len(Pl) < 5:
                return False, dict(why="few detected stars", R=R), model
            tree = cKDTree(Pl)
        hit, j = _match(q, tree, r)
        npar = _Model.NPAR[kind]
        if hit.sum() < max(4, 2 * npar):
            return False, dict(R=round(float(R), 2), model=kind, predicted=int(len(q)), hits=int(hit.sum()),
                               why=f"{int(hit.sum())} of {len(q)} list stars near their place"), model
        wv, xy = w[hit], tree.data[j[hit]]
        keep = np.ones(len(wv), bool)
        for _ in range(3):                                   # robust refit: drop pairs far off the fit
            mt = _Model(wv[keep], xy[keep], kind, model.mirror)
            e = np.hypot(*(mt(wv) - xy).T)
            keep_new = e < max(rt, 2.5 * np.median(e[keep]))
            if keep_new.sum() < max(4, 2 * npar):
                break
            keep = keep_new
        mt = _Model(wv[keep], xy[keep], kind, model.mirror)
        qn = mt(w)
        # hits by a two-fold cross-check: the model fitted on one half of the matched stars predicts the other half,
        # so a flexible model cannot count stars it bent itself onto
        fold = np.arange(len(w)) % 2
        hit2 = np.zeros(len(w), bool)
        for h in (0, 1):
            fit_k = keep & (fold[hit] == h)
            if fit_k.sum() < max(4, 2 * npar):
                fit_k = keep
            mh = _Model(wv[fit_k], xy[fit_k], kind, model.mirror)
            other = fold == 1 - h
            hit2[other] = _match(mh(w[other]), tree, rt)[0]
        # chance: from the density of detections around each prediction (within 8 r), not by moving the predictions
        # (moved predictions can leave the picture near its edge and make chance look too small)
        nb = np.array([len(x) for x in tree.query_ball_point(qn, 8 * rt)])
        rho = nb / (np.pi * (8 * rt) ** 2)
        chance = float(np.sum(1 - np.exp(-rho * np.pi * rt ** 2)))
        n = int(hit2.sum())
        info = dict(R=round(float(R), 2), model=kind, predicted=int(len(q)), hits=n, chance=round(float(chance), 1))
        need = max(4, 0.35 * len(q), 3 * chance + npar)
        info["need"] = round(float(need), 1)
        if n < need:
            info["why"] = f"{n} of {len(q)} list stars found (need {need:.0f})"
            return False, info, model
        model, centre = mt, mt(np.array([0j]))[0]
    info["ok"] = info.get("hits", 0) >= final_min
    return info["ok"], info, model


def _prefilter(mirror, r4, ci, Sw, Q, V, Vtree, btree, shape, threads=1):
    """All candidates of a window at once: similarity from the four stars (closed-form least squares in the complex
    plane), then the list stars within one quad size of the quad centre are predicted and looked up among the
    bright stars within 3 + 0.02 x distance px.  Returns the found fraction per candidate (NaN = rejected) and the
    quad sizes in degrees."""
    H, W = shape[:2]
    vq = V[Q[ci]]
    C = vq.sum(1)
    C /= np.linalg.norm(C, axis=1, keepdims=True)
    e1, e2 = _basis_many(C)
    w4 = _stereo_many(vq, C, e1, e2)
    xy4 = Sw[r4]
    z4 = xy4[..., 0] + 1j * xy4[..., 1]
    z4 = np.where(mirror[:, None], np.conj(z4), z4)
    wm, zm = w4.mean(1, keepdims=True), z4.mean(1, keepdims=True)
    a = (np.conj(w4 - wm) * (z4 - zm)).sum(1) / (np.abs(w4 - wm) ** 2).sum(1)
    b = zm[:, 0] - a * wm[:, 0]
    res = np.abs(a[:, None] * w4 + b[:, None] - z4).max(1)
    ab = np.abs(z4[:, 0] - z4[:, 1])
    kdeg = np.abs(a) * np.pi / 180
    qdeg = np.degrees(np.arccos(np.clip((vq[:, 0] * vq[:, 1]).sum(1), -1, 1)))
    frac = np.full(len(ci), np.nan)
    ok = (res <= np.maximum(1.5, 0.03 * ab)) & (kdeg > 3) & (kdeg < 500)
    io = np.nonzero(ok)[0]
    if not len(io):
        return frac, qdeg
    vx, vy, vz = V.T.copy()
    for part in range(0, len(io), 16384):                # in parts, so that the lists of neighbours stay small
        i = io[part:part + 16384]
        lists = Vtree.query_ball_point(C[i], _chord(qdeg[i]), workers=threads)
        flat = np.fromiter(chain.from_iterable(lists), np.int64)
        own = np.repeat(np.arange(len(i)), np.fromiter(map(len, lists), np.int64, len(i)))
        q4, other = Q[ci[i]], np.ones(len(flat), bool)
        for k in range(4):
            other &= flat != q4[:, k][own]
        flat, own = flat[other], own[other]
        x, y, z = vx[flat], vy[flat], vz[flat]

        def dot(M):                                      # list stars . rows of M, added up from left to right as sum(1) does
            return x * M[i, 0][own] + y * M[i, 1][own] + z * M[i, 2][own]
        zf = 1 + dot(C)
        aw = a[i][own] * (2 * dot(e1) / zf + 2j * dot(e2) / zf)
        zp = aw + b[i][own]
        px, py = zp.real, np.where(mirror[i][own], -zp.imag, zp.imag)
        ins = (px > 4) & (px < W - 5) & (py > 4) & (py < H - 5)
        if not ins.any():
            continue
        own, r = own[ins], 3.0 + 0.02 * np.abs(aw[ins])
        d, _ = btree.query(np.stack((px[ins], py[ins]), -1), distance_upper_bound=float(r.max()), workers=threads)
        npred = np.bincount(own, minlength=len(i))
        nhit = np.bincount(own, weights=d <= r, minlength=len(i))
        frac[i] = np.where((npred >= 5) & (nhit >= np.maximum(4, 0.4 * npred)), nhit / np.maximum(npred, 1), np.nan)
    return frac, qdeg


def find_seeds(Pd, shape, V, log=print, time_limit=180.0, max_seeds=3, stats=None, threads=1):
    """Blind starts for basemap.solve from quads.  Pd: detected stars (px), brightest first.  Yields
    (predictor sky -> px, centre px, info) for each start that passes the full check, best search order first.
    threads: of the tree searches (same results); 1 where several processes search side by side."""
    t0 = time.time()
    Q, codes, ctree = load_index(V, log)
    Vtree = cKDTree(V)
    H, W = shape[:2]
    found = 0
    stats = [] if stats is None else stats
    for kdeg in KS:
        if time.time() - t0 > time_limit or found >= max_seeds:
            break
        dmin_px, dmax_px = max(DMIN * kdeg / 1.22, 25.0), DMAX * kdeg * 1.22
        if dmin_px >= dmax_px or dmax_px < 40:
            continue
        sel = _select(Pd, kdeg / np.sqrt(SEL_DENSITY), shape)
        S = Pd[sel]
        bright = Pd[_select(Pd, kdeg / np.sqrt(6 * SEL_DENSITY), shape)]       # for the quick check: ~6 per list star
        btree = cKDTree(bright) if len(bright) else None
        wins = _windows(S, WIN_DEG * kdeg, shape, MAX_WIN)
        st = dict(px_per_deg=kdeg, selected=int(len(S)), windows=len(wins), quads=0, code_matches=0, quick=0, full=0)
        stats.append(st)
        for (x0, y0, x1, y1) in wins:
            if time.time() - t0 > time_limit or found >= max_seeds:
                break
            kw = (S[:, 0] >= x0) & (S[:, 0] < x1) & (S[:, 1] >= y0) & (S[:, 1] < y1)
            Sw = S[kw]
            rows = _image_quads(Sw, dmin_px, dmax_px)
            st["quads"] += len(rows)
            if not len(rows):
                continue
            Z = Sw[:, 0] + 1j * Sw[:, 1]
            cm, cr, cc, cd = [], [], [], []
            for mirror in (False, True):
                Zm = np.conj(Z) if mirror else Z
                for perm in PERMS:
                    r4 = rows[:, perm]
                    d, j = ctree.query(_codes(Zm[r4]), k=3, distance_upper_bound=CODE_TOL, workers=threads)
                    for kk in range(3):
                        ok = np.isfinite(d[:, kk])
                        cm.append(np.full(ok.sum(), mirror)); cr.append(r4[ok]); cc.append(j[ok, kk]); cd.append(d[ok, kk])
            cm, cr, cc, cd = np.concatenate(cm), np.concatenate(cr), np.concatenate(cc), np.concatenate(cd)
            st["code_matches"] += len(cc)
            if not len(cc):
                continue
            frac, qdegs = _prefilter(cm, cr, cc, Sw, Q, V, Vtree, btree, shape, threads)
            good = np.nonzero(np.isfinite(frac))[0]
            st["prefilter"] = st.get("prefilter", 0) + len(good)
            good = good[np.argsort(-frac[good])][:300]           # the best-found first
            for g in good:
                if time.time() - t0 > time_limit:
                    break
                dist, mirror, r4, ci = float(cd[g]), bool(cm[g]), cr[g], int(cc[g])
                vq = V[Q[ci]]
                c = vq.sum(0)
                c /= np.linalg.norm(c)
                c, e1, e2 = _basis_one(c)
                w4 = _stereo(vq, c, e1, e2)
                xy4 = Sw[r4]
                m = _Model(w4, xy4, "csim", mirror)
                quad_deg = np.degrees(np.arccos(np.clip(vq[0] @ vq[1], -1, 1)))
                # quick check, near the quad: list stars found among the brighter stars (match radius grows with
                # distance, for the scale gradient a similarity from four stars cannot follow)
                ok, info, m1 = _grow(m, c, e1, e2, Q[ci], QUICK_STEPS(quad_deg), V, Vtree, btree,
                                        shape, final_min=0)
                if not ok:
                    continue
                st["quick"] += 1
                # full check: grow to 2.2 and 3.5 quad sizes (at least 6 deg) against the brighter detections there
                ok, info, model = _grow(m1, c, e1, e2, Q[ci], FULL_STEPS(quad_deg),
                                           V, Vtree, Pd, shape, final_min=15)
                if not ok:                         # closest miss of a rejected start (hits / needed), for the report
                    if info.get("need"):
                        st["closest_miss"] = round(max(st.get("closest_miss", 0.0), info.get("hits", 0) / info["need"]), 2)
                    continue
                st["full"] += 1
                found += 1
                info.update(px_per_deg=float(m1.px_per_rad() * np.pi / 180), mirror=bool(mirror),
                            window=[float(x0), float(y0), float(x1), float(y1)], code_distance=round(dist, 4),
                            trial_px_per_deg=kdeg, quad_deg=round(float(quad_deg), 2), seconds=round(time.time() - t0, 1))
                centre = model(np.array([0j]))[0]
                log(f"  pattern start found: {info['hits']} of {info['predicted']} list stars within {info['R']:.1f} deg "
                    f"(chance {info['chance']:.1f}), {info['px_per_deg']:.1f} px/deg{', mirrored' if mirror else ''}, "
                    f"at ({centre[0]:.0f}, {centre[1]:.0f}), {info['seconds']} s")
                R_ok = info["R"]

                def pred(Vs, model=model, c=c, e1=e1, e2=e2, R_ok=R_ok):
                    Vs = np.atleast_2d(Vs)
                    out = model(_stereo(Vs, c, e1, e2))
                    out[Vs @ c < np.cos(np.radians(max(3 * R_ok, 20.0)))] = np.nan    # the fit holds near the quad only
                    return out
                yield pred, centre, info
                break                                  # next window
        log(f"  patterns at ~{kdeg:g} px/deg: {st['selected']} stars, {st['windows']} windows, {st['quads']} quads, "
            f"{st['code_matches']} code matches, {st.get('prefilter', 0)} passed the first look, {st['quick']} the quick check, "
            f"{st['full']} the full check")


def _basis_one(c):
    a = np.array([0.0, 0.0, 1.0]) if abs(c[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
    e1 = np.cross(a, c)
    e1 /= np.linalg.norm(e1)
    return c, e1, np.cross(c, e1)
