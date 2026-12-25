"""The steps of the search after the frame pass, faster, with the same results.

Import this module after cameras.py and before finder_job.py takes over functions of mf.filters: it replaces functions of the finder
(..\\meteor_finder stays as it is), in the main process and, because Windows and Mac start worker processes by importing the main
script again, in every worker.

    replaced                       by                 why it is faster
    filters.join                   join               all pairs of streaks of one frame are compared at once
    filters.label_geometry         label_geometry     all pairs of streaks in +-50 frames are compared at once
    filters.run_pixel_tests        run_pixel_tests    only the band around a trail is computed; running medians without sorting
    review.sheet_rows              sheet_rows         the cut-outs are kept from the pixel tests: no picture is read again
    find_meteors.ProcessPoolExecutor   Pool           divides the work of the last two among the workers, and keeps their results (Store)

Between the frame pass and the review page each picture is now read once instead of three times (pixel tests, contact sheets, review
strips): the process that tests a candidate also draws its strip and cuts out the three small pictures of its line in the contact
sheet, when the tests call it a meteor.

work/tests.jsonl and work/tiles.bin keep the results of the pixel tests and the cut-outs.  A search that is started again (a few new
photos, or after a stop) tests only what is new.  Everything that a result depends on is in its key: the files of frames i-2..i+2
(path, size, time), the star-motion window, the working scale, the end points of the trail, and VERSION.
"""
import hashlib
import io
import json
import os
import warnings
from collections import defaultdict
from concurrent.futures import as_completed
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage as ndi

import cameras                                  # noqa: F401  (first: it extends the finder's picture reading)
import find_meteors as fm
import strips
import verdicts
from fileput import put
from mf import filters as flt, frames as fr, review, streaks as sk

VERSION = "tests 1"                             # change it when a change of the code changes a result
NEAR = 1e-7                                     # a comparison closer than this (relative) is done again with the finder's own formula


# ------------------------------------------------------------------------------------------------- streak lists: join and labels
def _pairs(lo, hi, most=500_000):
    """All pairs (a, b) with lo[a] <= b < hi[a], in blocks of about `most` pairs: arrays A and B, sorted by a, then b."""
    n = np.maximum(hi - lo, 0)
    end, start = np.cumsum(n), 0
    while start < len(n):
        done = end[start - 1] if start else 0
        stop = max(int(np.searchsorted(end, done + most, "right")), start + 1)
        k = n[start:stop]
        A = np.repeat(np.arange(start, stop), k)
        yield A, np.arange(len(A)) - np.repeat(end[start:stop] - k - done, k) + np.repeat(lo[start:stop], k)
        start = stop


def _less(x, limit, size=1.0):
    """x < limit for arrays, and where the two are too close to be sure.

    The finder computes u @ v with numpy's matrix library, which may round the last bit differently from u0 v0 + u1 v1 here.  Pairs
    that are not clear are therefore decided by the finder's own lines (_same_piece, _same_place, _goes_on)."""
    return x < limit, np.abs(x - limit) <= NEAR * (np.abs(limit) + size)


def _ends(rows):
    """End points, direction (unit vector) and length of the streaks as arrays; the same arithmetic as filters.geom."""
    p = np.array([[r["x0"], r["y0"], r["x1"], r["y1"]] for r in rows], float).reshape(-1, 4)
    p0, p1 = p[:, :2], p[:, 2:]
    return p0, p1, (p1 - p0) / np.maximum(np.hypot(p1[:, 0] - p0[:, 0], p1[:, 1] - p0[:, 1]), 1e-9)[:, None]


def _dot(a, b):
    return a[:, 0] * b[:, 0] + a[:, 1] * b[:, 1]


def _same_piece(a, b, scale):
    """Is b a piece of the same trail as a?  The lines of filters._join_once for one pair."""
    a0, a1, ua = flt.geom(a)
    b0, b1, ub = flt.geom(b)
    t = sorted([(b0 - a0) @ ua, (b1 - a0) @ ua])
    la = (a1 - a0) @ ua
    near = b0 if abs((b0 - a0) @ ua - la / 2) < abs((b1 - a0) @ ua - la / 2) else b1
    na = np.array([-ua[1], ua[0]])
    ub = ub if ub @ ua >= 0 else -ub
    dth = np.arctan2(ub @ na, ub @ ua)
    am = (a0 + a1) / 2
    D = ((b0 + b1) / 2 - am) @ ua
    if abs(np.degrees(dth)) > flt.JOIN["angle_deg"] + flt.MOVE["turn_deg_per_wp"] * abs(D) / scale:
        return False
    sn = (near - am) @ ua
    pred = dth / D * sn ** 2 / 2 if abs(D) > 1 else 0.0
    if abs((near - am) @ na - pred) > flt.JOIN["offset_wp"] * scale:
        return False
    return max(t[0] - la, -t[1], 0) < flt.JOIN["gap_wp"] * scale


def _piece_pairs(rows, last, scale):
    """All pairs a < b of streaks in the same frame (rows sorted by frame; last: where the frame of each row ends) that _same_piece
    accepts: {a: [b, ...]}, b in ascending order."""
    p0, p1, u = _ends(rows)
    good = defaultdict(list)
    for A, B in _pairs(np.arange(len(rows)) + 1, last):
        a0, a1, ua, b0, b1, ub = p0[A], p1[A], u[A], p0[B], p1[B], u[B]
        na = np.stack([-ua[:, 1], ua[:, 0]], 1)
        s0, s1, la = _dot(b0 - a0, ua), _dot(b1 - a0, ua), _dot(a1 - a0, ua)
        e0, e1 = np.abs(s0 - la / 2), np.abs(s1 - la / 2)
        c = _dot(ub, ua)
        unsure = (np.abs(e0 - e1) <= NEAR * (np.abs(la) + 1)) | (np.abs(c) <= NEAR)
        near = np.where((e0 < e1)[:, None], b0, b1)
        ub = np.where((c >= 0)[:, None], ub, -ub)
        dth = np.arctan2(_dot(ub, na), _dot(ub, ua))
        am = (a0 + a1) / 2
        D = _dot((b0 + b1) / 2 - am, ua)
        far, k = _less(1.0, np.abs(D))
        unsure |= k
        sn = _dot(near - am, ua)
        pred = np.where(far, dth / np.where(far, D, 1.0) * sn ** 2 / 2, 0.0)
        more, k1 = _less(flt.JOIN["angle_deg"] + flt.MOVE["turn_deg_per_wp"] * np.abs(D) / scale, np.abs(np.degrees(dth)))
        off, k2 = _less(flt.JOIN["offset_wp"] * scale, np.abs(_dot(near - am, na) - pred))
        close, k3 = _less(np.maximum(np.maximum(np.minimum(s0, s1) - la, -np.maximum(s0, s1)), 0), flt.JOIN["gap_wp"] * scale)
        yes = ~more & ~off & close
        for q in np.nonzero(unsure | k1 | k2 | k3)[0]:
            yes[q] = _same_piece(rows[A[q]], rows[B[q]], scale)
        for a, b in zip(A[yes].tolist(), B[yes].tolist()):
            good[a].append(b)
    return good


def join(rows, scale):
    """filters.join: joins pieces of one streak in the same frame.  Same result, because the same pairs pass the same comparisons in
    the same order; the comparisons of all pairs are made at once (_piece_pairs), and a frame in which nothing was joined is not
    looked at again (the finder repeats its loop over all frames until nothing changes anywhere)."""
    for r in rows:
        r.setdefault("pieces", 1)
    by = defaultdict(list)
    for r in rows:
        by[r["file"]].append(r)
    done, todo = {}, by
    while todo:
        flat, last = [], []
        for f, rs in todo.items():
            rs = sorted(rs, key=lambda r: -r["length_px"])
            flat += rs
            last += [len(flat)] * len(rs)
        partners, again, at = _piece_pairs(flat, np.array(last), scale), {}, 0
        while at < len(flat):
            end, out, used = last[at], [], set()
            for i in range(at, end):
                if i in used:
                    continue
                more = [j for j in partners.get(i, ()) if j not in used]
                used.update(more)
                out.append(_joined([flat[i]] + [flat[j] for j in more]))
            f = flat[at]["file"]
            done[f] = out
            if len(out) < end - at:
                again[f] = out
            at = end
        todo = again
    return [r for f in by for r in done[f]]


def _joined(group):
    """One streak from its pieces, the longest first (the lines of filters._join_once)."""
    a = group[0]
    b = dict(a)
    b["pieces"] = sum(g["pieces"] for g in group)
    if len(group) > 1:
        a0, _, ua = flt.geom(a)
        pts = np.array([[g["x0"], g["y0"]] for g in group] + [[g["x1"], g["y1"]] for g in group])
        t = (pts - a0) @ ua
        (b["x0"], b["y0"]), (b["x1"], b["y1"]) = pts[t.argmin()].tolist(), pts[t.argmax()].tolist()
        b["length_px"] = float(t.max() - t.min())
        for k in ("light", "n_pix", "r", "g", "b"):
            b[k] = sum(g[k] for g in group)
        b["peak_snr"] = max(g["peak_snr"] for g in group)
    return b


def _same_place(a, b, scale):
    """The test for 'static' in filters.label_geometry for one pair."""
    am, bm = ((np.array([r["x0"], r["y0"]]) + np.array([r["x1"], r["y1"]])) / 2 for r in (a, b))
    return (np.hypot(*(am - bm)) < flt.STATIC["radius_wp"] * scale
            and flt.angle(flt.geom(a)[2], flt.geom(b)[2]) < flt.STATIC["angle_deg"])


def _goes_on(a, b, ratio, k, scale):
    """The test for 'moving' in filters.label_geometry for one pair, b in frame i+-k."""
    am, bm = ((np.array([r["x0"], r["y0"]]) + np.array([r["x1"], r["y1"]])) / 2 for r in (a, b))
    ua, ub = flt.geom(a)[2], flt.geom(b)[2]
    na = np.array([-ua[1], ua[0]])
    ub = ub if ub @ ua >= 0 else -ub
    dth = np.arctan2(ub @ na, ub @ ua)
    d = bm - am
    s_al = float(d @ ua)
    along = abs(s_al)
    curved = k == 1
    if abs(np.degrees(dth)) > flt.MOVE["angle_deg"] + (flt.MOVE["turn_deg_per_wp"] * along / scale if curved else 0.0):
        return False
    if abs(d @ na - (s_al * dth / 2 if curved else 0.0)) > flt.MOVE["offset_wp"] * scale + flt.MOVE["bend"] * along:
        return False
    expect = k * 0.5 * (a["length_px"] + b["length_px"]) * ratio
    return flt.MOVE["lo"] * expect < along < flt.MOVE["hi"] * expect


def label_geometry(rows, scale):
    """filters.label_geometry: the labels that need only the streak lists.  Same labels and notes: the streaks are sorted by session
    and frame (streaks of one frame keep their order), each is compared with a stretch of this list instead of with 100 small lists,
    by the same comparisons in the same order."""
    for r in rows:
        r["label"] = r.get("label", "")
        if not r["label"] and not r.get("searched", True):
            r["label"] = "sky not dark"
    if not rows:
        return rows
    sess, pos = np.array([r["session"] for r in rows], np.int64), np.array([r["pos"] for r in rows], np.int64)
    order = np.lexsort((pos, sess))                                                   # stable
    R = [rows[k] for k in order]
    place = (sess * (pos.max() + 4 * flt.STATIC["frames"]) + pos)[order]              # one number per frame; sessions lie far apart
    p0, p1, u = _ends(R)
    mid = (p0 + p1) / 2
    length = np.array([r["length_px"] for r in R], float)
    free = np.array([not r["label"] for r in R])
    first = lambda k: np.searchsorted(place, place + k, "left")

    lo, hi = first(-flt.STATIC["frames"]), first(flt.STATIC["frames"] + 1)
    for A, B in _pairs(np.where(free, lo, 0), np.where(free, hi, 0)):
        near, k1 = _less(np.hypot(mid[A, 0] - mid[B, 0], mid[A, 1] - mid[B, 1]), flt.STATIC["radius_wp"] * scale)
        keep = (near | k1) & (place[A] != place[B])
        A, B, near, k1 = A[keep], B[keep], near[keep], k1[keep]
        para, k2 = _less(np.degrees(np.arccos(np.minimum(np.abs(_dot(u[A], u[B])), 1.0))), flt.STATIC["angle_deg"])
        yes = near & para
        for q in np.nonzero(k1 | k2)[0]:
            yes[q] = _same_place(R[A[q]], R[B[q]], scale)
        n = np.bincount(np.unique(A[yes] * (place[-1] + 1) + place[B[yes]]) // (place[-1] + 1))            # number of different frames
        for a in np.nonzero(n >= flt.STATIC["others"])[0]:
            R[a]["label"], free[a] = "static", False

    ratio = np.ones(len(R))
    for q, a in enumerate(R):
        if free[q]:
            ok = np.isfinite(a["step_s"] or np.nan) and np.isfinite(a["t_exp"] or np.nan) and a["t_exp"] > 0
            ratio[q] = a["step_s"] / a["t_exp"] if ok else 1.0
    for step in [s for k in range(1, flt.MOVE["frames"] + 1) for s in (-k, k)]:
        k, curved = abs(step), abs(step) == 1
        for A, B in _pairs(np.where(free, first(step), 0), np.where(free, first(step + 1), 0)):
            ua, ub = u[A], u[B]
            na = np.stack([-ua[:, 1], ua[:, 0]], 1)
            c = _dot(ub, ua)
            ub = np.where((c >= 0)[:, None], ub, -ub)
            dth = np.arctan2(_dot(ub, na), _dot(ub, ua))
            d = mid[B] - mid[A]
            s_al = _dot(d, ua)
            along = np.abs(s_al)
            turn, k1 = _less(flt.MOVE["angle_deg"] + (flt.MOVE["turn_deg_per_wp"] * along / scale if curved else 0.0), np.abs(np.degrees(dth)))
            off, k2 = _less(flt.MOVE["offset_wp"] * scale + flt.MOVE["bend"] * along, np.abs(_dot(d, na) - (s_al * dth / 2 if curved else 0.0)))
            expect = k * 0.5 * (length[A] + length[B]) * ratio[A]
            low, k3 = _less(flt.MOVE["lo"] * expect, along)
            high, k4 = _less(along, flt.MOVE["hi"] * expect)
            yes = ~turn & ~off & low & high
            for q in np.nonzero((np.abs(c) <= NEAR) | k1 | k2 | k3 | k4)[0]:
                yes[q] = _goes_on(R[A[q]], R[B[q]], ratio[A[q]], k, scale)
            a, at = np.unique(A[yes], return_index=True)                              # the first match of each streak
            for a, b in zip(a, B[yes][at]):
                R[a]["label"], R[a]["note"], free[a] = "moving", f"continues in {R[b]['file']}", False
    for a in rows:
        if not a["label"] and a.get("star_density", 1.0) < flt.GROUND_DENSITY:
            a["label"] = "ground/cloud"
    return rows


# --------------------------------------------------------------------------------------------------------- tests on the pixel data
class Resized:
    """A decoded picture that is brought to the working size only where it is looked at: r[y0:y1, x0:x1, :3] is the same part of
    strips.resized(im, shape).  For the 3200 x 2400 px previews of Olympus cameras this step takes three times as long as decoding.

    Pillow computes a pixel of the small picture from the pixels around it with weights that depend on its place only and are rounded to whole
    numbers (times 2^-22).  With the sizes in the ratio a : b (3200 : 2600 = 16 : 13) the weights repeat after b pixels, so a part that
    begins and ends at multiples of b comes out the same when it is resized alone.  (For all ratios with b <= 32 the weights lie at least
    0.003 from the point where they would be rounded the other way; the errors of the arithmetic are 1000 times smaller.)  `of` gives
    None for other ratios: then the whole picture is resized."""

    @classmethod
    def of(cls, im, shape):
        h, w = shape
        g, f = np.gcd(im.width, w), np.gcd(im.height, h)
        if im.width // g != im.height // f or w // g != h // f or w // g > 32 or not w < im.width < 1.5 * w:
            return None
        r = cls()
        r.im, r.shape, r.a, r.b = im, (h, w, 3), im.width // int(g), w // int(g)
        return r

    def __getitem__(self, part):
        (y0, y1, _), (x0, x1, _) = (q.indices(n) for q, n in zip(part[:2], self.shape))
        a, b, (h, w, _) = self.a, self.b, self.shape
        X0, Y0, X1, Y1 = x0 // b, y0 // b, min(-(-x1 // b), w // b), min(-(-y1 // b), h // b)
        im = self.im.resize(((X1 - X0) * b, (Y1 - Y0) * b), Image.BILINEAR, box=(X0 * a, Y0 * a, X1 * a, Y1 * a))
        return np.asarray(im)[y0 - Y0 * b:y1 - Y0 * b, x0 - X0 * b:x1 - X0 * b]


class Pictures:
    """The pictures of a stretch of one session.  Each is decoded once; its resizing (Resized) and the smoothed light (the second result of
    mf.frames.load) are computed for the asked part of the picture only, or once for the whole when the parts add up to more."""

    def __init__(self, paths, scale, shape):
        self.paths, self.scale, self.shape = paths, scale, shape
        self.raw, self.whole, self.asked, self.free = {}, {}, defaultdict(int), []

    def keep(self, need):
        """Forget the other pictures; the memory of their pixels is used again."""
        self.free += [a for q, a in self.raw.items() if q not in need and isinstance(a, np.ndarray) and a.shape[2] == 4]
        for m in (self.raw, self.whole, self.asked):
            for q in [q for q in m if q not in need]:
                del m[q]

    def rgb(self, q):
        """The picture at working scale: an array, or a Resized; its parts [y0:y1, x0:x1, :3] are 8-bit RGB.  None when it cannot be read."""
        if q not in self.raw:
            a = self.free.pop() if self.free else np.empty((*self.shape, 4), np.uint8)
            try:
                im = strips.decoded(self.paths[q], self.scale, self.shape, a)
                if im is not a:
                    self.free.append(a)
                    im = Resized.of(im, self.shape) or np.asarray(strips.resized(im, self.shape))
                self.raw[q] = im
            except Exception:
                self.raw[q] = None
        return self.raw[q]

    def light(self, q, box=None):
        """Smoothed light in box = (y0, y1, x0, x1).  Exactly the values of the whole picture: a value depends on the pixels up to
        3 px away (Gaussian of 0.7 px, cut at 4 sigma), and those are computed too."""
        H, W = self.shape
        if q not in self.whole:
            y0, y1, x0, x1 = box or (0, H, 0, W)
            self.asked[q] += (y1 - y0) * (x1 - x0)
            if box and self.asked[q] < 0.7 * H * W:
                a, c = max(y0 - 3, 0), max(x0 - 3, 0)
                return fr.smooth_lum(self.rgb(q)[a:y1 + 3, c:x1 + 3, :3])[y0 - a:y1 - a, x0 - c:x1 - c]
            if isinstance(self.rgb(q), Resized):
                self.raw[q] = np.asarray(strips.resized(self.raw[q].im, self.shape))
            self.whole[q] = fr.smooth_lum(self.raw[q])
        g = self.whole[q]
        return g if box is None else g[box[0]:box[1], box[2]:box[3]]


def _box(mid, u, t0, t1, side, shape):
    """Rectangle of the picture that holds the band mid + t u + s n, t0 <= t <= t1, |s| <= side, with a rim of 2 px."""
    n = np.array([-u[1], u[0]])
    p = np.array([mid + t * u + s * n for t in (t0, t1) for s in (-side, side)])
    x0, y0 = np.floor(p.min(0)).astype(int) - 2
    x1, y1 = np.ceil(p.max(0)).astype(int) + 3
    H, W = shape
    return min(max(y0, 0), H - 2), max(min(y1, H), 2), min(max(x0, 0), W - 2), max(min(x1, W), 2)


def bands(Z, box, mids, u, t, shifts):
    """filters.band_profile for several parallel lines at once: array (lines, shifts, positions).

    Z holds the rectangle `box` of the picture.  The sample points are computed in coordinates of the whole picture, exactly as in
    band_profile, and the corner of the box is subtracted at the end.  That subtraction of a whole number has no rounding error, so
    the interpolation gives the same bits."""
    n = np.array([-u[1], u[0]])
    s = np.array([[q + o for o in (-1.0, 0.0, 1.0)] for q in shifts])[None, :, :, None]
    mids = np.asarray(mids, float)
    p = np.empty((2, len(mids), len(shifts), 3, len(t)))
    for k, c in ((0, 1), (1, 0)):                                                     # row = y, column = x
        p[k] = (mids[:, c, None] + (t * u[c])[None, :])[:, None, None, :] + s * n[c] - box[2 * k]
    v = ndi.map_coordinates(Z, p, order=1, mode="constant", cval=np.nan)
    return (0 + v[:, :, 0] + v[:, :, 1] + v[:, :, 2]) / 3


def nanmedian_last(x):
    """np.nanmedian(x, -1) for short rows: NaN sorts to the end; the mean of the two middle values as numpy takes it."""
    s = np.sort(x, -1)
    n = np.isfinite(s).sum(-1)
    lo, hi = (np.take_along_axis(s, np.maximum(j, 0)[..., None], -1)[..., 0] for j in ((n - 1) // 2, n // 2))
    m = (lo + hi) / 2
    m[n == 0] = np.nan
    return m


def best_window(x, w, use):
    """For each line of x (lines, shifts, positions; NaN = no value): the largest median of w values in a row, over all shifts and all
    window positions with use[position] and at least w / 2 values; and its position.  (-inf, None) for a line without such a window.

    Same as the largest of np.nanmedian over all windows, first one in order when several are equal, but without sorting them: a median
    is at least v when enough values of the window are >= v, and counting them for all windows is one running sum.  So the largest
    value v that the lower middle value of any window reaches is found by bisection among the values of the line.  The best window must
    have its upper middle value >= v; the few windows with that property are sorted."""
    L, S, n = x.shape
    N = n - w + 1

    def count(m):
        c = np.zeros((*m.shape[:-1], n + 1), np.int32)
        np.cumsum(m, -1, out=c[..., 1:], dtype=np.int32)
        return c[..., w:] - c[..., :-w]
    num = count(np.isfinite(x))
    ok = (num >= 0.5 * w) & use
    some = ok.any((1, 2))
    if not some.any():
        return [(-np.inf, None)] * L
    need_lo = np.where(ok, num - (num - 1) // 2, n + 1)                               # so many values >= v: lower middle value >= v
    need_hi = np.where(ok, num - num // 2, n + 1)
    v = np.sort(x.reshape(L, -1), 1)
    a, b = np.zeros(L, int), np.maximum(np.isfinite(v).sum(1), 1)                    # v[a] is reached, v[b] is not (or b = end)
    rows = np.arange(L)
    while (b - a > 1).any():
        c = (a + b) // 2
        reached = (count(x >= v[rows, c][:, None, None]) >= need_lo).any((1, 2))
        a, b = np.where(reached, c, a), np.where(reached, b, c)
    cand = count(x >= v[rows, a][:, None, None]) >= need_hi
    out = []
    for k in range(L):
        if not some[k]:
            out.append((-np.inf, None))
            continue
        s, i = np.nonzero(cand[k])
        best, at = -np.inf, None
        for c in range(0, len(s), 20000):                                             # (equal values in a black area: many windows)
            med = nanmedian_last(x[k][s[c:c + 20000, None], i[c:c + 20000, None] + np.arange(w)])
            j = int(np.argmax(med))
            if med[j] > best:
                best, at = med[j], int(i[c + j])
        out.append((float(best), at))
    return out


def continuation(pics, i, k, stars, mid, u, Lw, ratio, d):
    """filters.continuation for the frames i and i+k: (share, z, position).  Same formula, same numbers; computed only in the rectangle
    around the band of the nine parallel lines, all lines at once, with best_window in place of np.nanmedian over all windows.
    stars: the Stars of frame i."""
    C, shape = flt.CONT, pics.shape
    w = max(int(round(Lw)), 8)
    T = min(abs(k) * Lw * ratio * 2 + Lw + w, float(np.hypot(*shape)))
    t = np.arange(-T, T + 1e-9, 1.0)
    nv = np.array([-u[1], u[0]])
    lines = np.array([mid + o * nv for o in (0.0, *C["null_offsets"])])
    side = max(map(abs, C["null_offsets"])) + max(map(abs, C["side"])) + 1
    # positions whose points can lie inside the picture; beyond them every value is NaN.  A window may reach out by its length.
    lo, hi = -T, T
    for c, size in ((0, shape[1]), (1, shape[0])):
        if abs(u[c]) > 1e-9:
            e = sorted(((-side - 2 - mid[c]) / u[c], (size + side + 2 - mid[c]) / u[c]))
            lo, hi = max(lo, e[0]), min(hi, e[1])
    j0, j1 = max(int(np.searchsorted(t, lo)) - w - 1, 0), min(int(np.searchsorted(t, hi)) + w + 1, len(t))
    ts = t[j0:j1]
    keep_t = np.abs(t[w // 2: len(t) - w + 1 + w // 2]) - w / 2 >= Lw / 2 + 3
    t_at = float(t[w // 2]) if len(t) >= w else 0.0                                   # the answer when no window counts

    box = _box(mid, u, max(lo, -T), min(hi, T), side, shape)
    y0, y1, x0, x1 = box
    Dk = pics.light(i + k, box) - pics.light(i, box)
    grow = int(1 + abs(k) * max(d - 1, 1))
    Dm = np.where(stars.grown(box, grow), np.nan, Dk)

    own = t[np.abs(t) < Lw / 2 - 1]                                                   # depth of the own trail
    x = bands(Dk, box, lines[:1], u, own, (-1.5, 0.0, 1.5, *C["side"]))[0]
    m = -float(np.nanmin(nanmedian_last(x[:3] - nanmedian_last(x[3:].T)))) if len(own) else np.nan
    best, null = -np.inf, []
    if len(ts) >= w:
        x = bands(Dm, box, lines, u, ts, (*flt.SHIFTS, *C["side"]))
        S = len(flt.SHIFTS)
        x = x[:, :S] - nanmedian_last(np.moveaxis(x[:, S:], 1, 2))[:, None, :]
        res = best_window(x, w, keep_t[j0:j0 + len(ts) - w + 1])
        best = res[0][0]
        if res[0][1] is not None:
            t_at = float(t[j0 + res[0][1] + w // 2])
        null = np.array([v for v, _ in res[1:] if np.isfinite(v)])
    if not np.isfinite(best) or not np.isfinite(m) or m <= 0 or len(null) < 5:
        return np.nan, np.nan, t_at
    med = float(np.median(null))
    spread = max(1.4826 * float(np.median(np.abs(null - med))), 0.05 * m)
    return (best - med) / m, (best - med) / spread, t_at


class Stars:
    """filters.star_mask in parts.  Its threshold, 4 x 1.4826 x the median distance from the median of every fourth row and column, is that
    of the whole picture G; the mask itself is made for the rows that are asked for.  ndi.uniform_filter(G, 15) is a pass along the
    columns and then one along the rows: only the rows needed go through the second one."""
    STEP = 64

    def __init__(self, G):
        self.G, self.u = G, ndi.uniform_filter1d(G, 15, axis=0)
        hp = G[::4, ::4] - ndi.uniform_filter1d(self.u[::4], 15, axis=1)[:, ::4]
        self.limit = 4 * (1.4826 * np.median(np.abs(hp - np.median(hp))))
        self.mask, self.done = np.empty(G.shape, bool), np.zeros(len(G) // self.STEP + 1, bool)

    def rows(self, y0, y1):
        for k in range(y0 // self.STEP, (y1 - 1) // self.STEP + 1):
            if not self.done[k]:
                r = slice(k * self.STEP, (k + 1) * self.STEP)
                self.mask[r] = self.G[r] - ndi.uniform_filter1d(self.u[r], 15, axis=1) > self.limit
                self.done[k] = True
        return self.mask[y0:y1]

    def grown(self, box, grow):
        """The mask after binary_dilation, `grow` times by a cross, in the rectangle `box`.

        A pixel is reached after `grow` steps of the cross when a star lies within |dx| + |dy| <= grow; so for a wide window (long gaps
        between the frames) the city-block distance is used instead of up to 300 steps."""
        y0, y1, x0, x1 = box
        a, c = max(y0 - grow, 0), max(x0 - grow, 0)
        m = self.rows(a, min(y1 + grow, len(self.G)))[:, c:x1 + grow]
        if grow > 6:
            m = ndi.distance_transform_cdt(~m, "taxicab") <= grow if m.any() else m
        else:
            m = ndi.binary_dilation(m, iterations=grow)
        return m[y0 - a:y1 - a, x0 - c:x1 - c]


def noise(pics, i, j, box, cache):
    """streaks.sigma_map(frame i, frame j) in the rectangle `box`: the 32 px cells that it touches and one more on each side (the 3 x 3
    median of the cells).  At the right and lower rim, outside the last whole cell, the map holds the median of all cells: then the
    whole map is made."""
    H, W = pics.shape
    y0, y1, x0, x1 = box
    ny, nx = -(-H // 2) // 16, -(-W // 2) // 16                                       # as in sigma_map with its cells of 32 px
    if y1 > ny * 32 or x1 > nx * 32:
        if i not in cache:
            cache[i] = sk.sigma_map(pics.light(i), pics.light(j))
        return cache[i][y0:y1, x0:x1]
    a, b = max(y0 // 32 - 1, 0) * 32, min((y1 - 1) // 32 + 2, ny) * 32
    c, e = max(x0 // 32 - 1, 0) * 32, min((x1 - 1) // 32 + 2, nx) * 32
    return sk.sigma_map(pics.light(i, (a, b, c, e)), pics.light(j, (a, b, c, e)))[y0 - a:y1 - a, x0 - c:x1 - c]


def own_trail(pics, i, nb, d, mid, u, Lw, cache):
    """filters.own_trail with the pictures that filters.run_pixel_tests makes for it (Z, D), in the rectangle around the trail."""
    H, W = pics.shape
    t = np.arange(-Lw / 2 + 1, Lw / 2 - 1 + 1e-9, 1.0)
    box = y0, y1, x0, x1 = _box(mid, u, t[0], t[-1], 9, pics.shape)
    a, b, c, e = max(y0 - d, 0), min(y1 + d, H), max(x0 - d, 0), min(x1 + d, W)
    ref = [pics.light(q, (a, b, c, e)) for q in nb]
    ref = ref[0] if len(ref) == 1 else np.maximum(ref[0], ref[1])
    R = pics.light(i, box) - ndi.maximum_filter(ref, 2 * d + 1)[y0 - a:y1 - a, x0 - c:x1 - c]       # streaks.difference
    Z = R / noise(pics, i, nb[0], box, cache)
    cut = lambda q: fr.LUT[pics.rgb(q)[y0:y1, x0:x1, :3]]
    D = np.moveaxis(cut(i) - np.mean([cut(q) for q in nb], 0), -1, 0)
    z = bands(Z, box, [mid], u, t, (0.0, -8.0, -6.0, 6.0, 8.0))[0]
    on = z[0]
    base, _ = flt.robust(z[1:].ravel())
    rgb = np.array([q[0] - np.nanmedian(q[1:]) for q in (bands(D[c], box, [mid], u, t, (0.0, -6.0, 6.0))[0] for c in range(3))])
    return float(np.nanmedian(on) - base), flt.flash_features(on - base, rgb)


def frame_tests(pics, i, n, d, tasks):
    """The body of filters.run_pixel_tests for frame i of n frames: {candidate: [(cid, k, level, noise, position, features), ...]}, or
    None when one of the frames i-2..i+2 cannot be read, or there is no neighbour (the finder then has no result either)."""
    need = [q for q in range(i - 2, i + 3) if 0 <= q < n]
    nb = [q for q in (i - 1, i + 1) if q in need]
    if any(pics.rgb(q) is None for q in need) or not nb:
        return None
    stars, cache, out = Stars(pics.light(i)), {}, {}
    for cid, _, mid, u, Lw, ratio in tasks:
        lev, feats = own_trail(pics, i, nb, d, mid, u, Lw, cache)
        res = out[cid] = [(cid, 0, lev, np.nan, 0.0, feats)]
        for k in (-2, -1, 1, 2):
            if i + k in need:
                res.append((cid, k, *continuation(pics, i, k, stars, mid, u, Lw, ratio, d), None))
    return out


def run_pixel_tests(job):
    """filters.run_pixel_tests: same argument, same results; see frame_tests.  (Pool uses tests_job, which also draws the pictures.)"""
    warnings.simplefilter("ignore", RuntimeWarning)          # all-NaN slices at the picture edge
    paths, js, d, scale, shape, tasks = job
    pics, out = Pictures(paths, scale, shape), []
    for i in js:
        pics.keep(range(i - 2, i + 3))
        for res in (frame_tests(pics, i, len(paths), int(d[i]), tasks[i]) or {}).values():
            out += res
    return out


# --------------------------------------------------------------------------------------------- contact sheets from kept cut-outs
SHEET = review.TILE                             # px, side of one small picture in a contact sheet


def _place(r):
    """End points (working px), length, half width and corner of the cut-out of streak r in a contact sheet (review.sheet_rows)."""
    s, shape = r["scale"], (r["work_h"], r["work_w"])
    p0 = (np.array([r["x0"], r["y0"]]) - (s - 1) / 2) / s
    p1 = (np.array([r["x1"], r["y1"]]) - (s - 1) / 2) / s
    L = np.hypot(*(p1 - p0))
    half = int(max(55, min(2.2 * L, L / 2 + 300)))
    return p0, p1, L, half, strips.corner(shape, *((p0 + p1) / 2), half)


def _small(c, k, place):
    """The small picture k (0 = frame before, 1 = frame, 2 = frame after) of a contact sheet from its cut-out c."""
    im = strips.stretched(c).resize((SHEET, SHEET), Image.LANCZOS)
    if k == 1:
        p0, p1, L, half, corner = place
        f, u, d = SHEET / (2 * half), (p1 - p0) / max(L, 1e-9), ImageDraw.Draw(im)
        for e, sgn in ((p0, -1), (p1, 1)):
            d.line([tuple((e - corner + sgn * u * q) * f) for q in (6, 16)], fill=(255, 200, 0), width=2)
    return im


def cut_out(r, paths, raws):
    """What a contact sheet needs of the three frames of streak r: (states, PNG data).  states has one letter per frame: "-" no such frame,
    "x" not readable, "c" cut-out, "t" the finished small picture (kept instead of a cut-out that is larger).  Nothing is lost: the
    sheet is the same as one made from the frames."""
    place = _place(r)
    half, (x0, y0) = place[3:]
    kind, states, parts = "c" if 2 * half <= SHEET else "t", "", []
    for k, (path, raw) in enumerate(zip(paths, raws)):
        states += "-" if not path else "x" if raw is None else kind
        if states[-1] == kind:
            c = raw[y0:y0 + 2 * half, x0:x0 + 2 * half, :3]
            parts.append(c if kind == "c" else np.asarray(_small(c, k, place)))
    q = io.BytesIO()
    if parts:
        Image.fromarray(np.hstack(parts)).save(q, "PNG", compress_level=3)
    return states, q.getvalue()


def cut_frame(rows):
    """cut_out for streaks of one frame, from the pictures."""
    r = rows[0]
    paths = [r.get("prev_path"), r["path"], r.get("next_path")]
    pics = Pictures(paths, r["scale"], (r["work_h"], r["work_w"]))
    raws = [pics.rgb(q) if p else None for q, p in enumerate(paths)]
    return [cut_out(r, paths, raws) for r in rows]


def _strip(r, cut):
    """One line of a contact sheet (the inner part of review.sheet_rows)."""
    states, data = cut
    if isinstance(data, tuple):                                                       # (file, first byte, number of bytes)
        with open(data[0], "rb") as fh:
            fh.seek(data[1])
            data = fh.read(data[2])
    parts = iter(np.hsplit(np.asarray(Image.open(io.BytesIO(data))), sum(s in "ct" for s in states)) if data else ())
    strip = Image.new("RGB", (3 * SHEET + 8, SHEET + 16), (15, 15, 15))
    for k, s in enumerate(states):
        if s in "ct":
            c = next(parts)
            t = Image.fromarray(c) if s == "t" else _small(c, k, _place(r))
        else:
            t = Image.new("RGB", (SHEET, SHEET), (25, 25, 25) if s == "-" else (60, 0, 0))
        strip.paste(t, (k * (SHEET + 4), 16))
    ImageDraw.Draw(strip).text((3, 2), f"#{r['id']} {Path(r['file']).name} {r['time']}  L {r['length_px']:.0f} px  "
                               f"snr {r['peak_snr']:.0f}  {r['label']}", fill=(235, 235, 235))
    return strip


def sheet_rows(job):
    """review.sheet_rows: one contact sheet, the same file.  A fourth entry of job holds the cut-outs of the rows (cut_out); without it
    they are made from the frames."""
    rows, out_path, title = job[:3]
    cuts = job[3] if len(job) > 3 else [cut_frame([r])[0] for r in rows]
    lines = [_strip(r, c) for r, c in zip(rows, cuts)]
    if not lines:
        return None
    head = 18
    out = Image.new("RGB", (lines[0].width, head + sum(s.height + 4 for s in lines)), (0, 0, 0))
    ImageDraw.Draw(out).text((3, 3), title + "   (frame before | frame | frame after)", fill=(255, 255, 255))
    y = head
    for s in lines:
        out.paste(s, (0, y))
        y += s.height + 4
    out.save(out_path, quality=90)
    return str(out_path)


# ---------------------------------------------------------------------------------------- one job of the pixel tests, for a worker
ROW = ("file", "x0", "y0", "x1", "y1", "scale", "work_h", "work_w")


def strip_name(r):
    return strips.name(verdicts.row_key({k: f"{v:.4g}" if isinstance(v, float) else v for k, v in r.items()}))        # as in meteors.csv


def tests_job(job):
    """The pixel tests of candidates in some frames of one session, and for those that are meteors the review strip and the cut-outs for
    the contact sheet, from the same pictures.  Returns [(cid, results or None when a frame cannot be read, cut-out or None), ...]."""
    warnings.simplefilter("ignore", RuntimeWarning)
    paths, n, scale, shape, todo, folder = job                 # paths = {number in the session: file}, n frames in the session
    pics, out = Pictures(paths, scale, shape), []
    for i, d, tasks, rows in todo:
        pics.keep(range(i - 2, i + 3))
        res = frame_tests(pics, i, n, d, tasks)
        for (cid, *_), r in zip(tasks, rows):
            got, cut = (res or {}).get(cid, []), None
            if flt.decide_pixel({}, {k: tuple(v) for _, k, *v in got})["label"] == "meteor":
                three = [q if 0 <= q < n else None for q in (i - 1, i, i + 1)]
                raws = [None if q is None else pics.rgb(q) for q in three]
                cut = cut_out(r, [q is not None and paths[q] for q in three], raws)
                try:
                    c = {k: f"{v:.4g}" if isinstance(v, float) else v for k, v in r.items()}        # as in meteors.csv, from which the page works
                    f = Path(folder) / strips.name(verdicts.row_key(c))
                    if os.access(f, os.W_OK) or not f.exists():                       # (a read-only one: each try would wait 8 s)
                        strips.render_strip(c, raws, f)                               # also over an older one: a file it depends on has changed
                except Exception:                                                     # finder_job.make_strips tries again
                    pass
            out.append((cid, got if res is not None else None, cut))
    return out


# ------------------------------------------------------------------------------------------------------- results that are kept
class Store:
    """work/tests.jsonl: one line per result, {"k": key, ...}; work/tiles.bin: the PNG data of the cut-outs one after the other, a line
    says where ("at", "n").  Lines are added as the results come, so a stopped search goes on where it was."""
    LEFTOVER = 500e6                            # bytes of cut-outs that this search did not need: more are thrown away

    def __init__(self, folder):
        self.lines, self.tiles = Path(folder) / "tests.jsonl", Path(folder) / "tiles.bin"
        self.have, self.used, self.stamps, self.complete = {}, set(), {}, False      # complete: the search has asked for all it needs
        size = self.tiles.stat().st_size if self.tiles.exists() else 0
        if self.lines.exists():
            for line in open(self.lines, encoding="utf-8", errors="replace"):
                try:
                    e = json.loads(line)
                    if e.get("at", 0) + e.get("n", 0) <= size:
                        self.have[e.pop("k")] = e
                except (ValueError, KeyError, AttributeError):                        # half a line: the program was stopped while writing
                    pass
        self.fl, self.ft = open(self.lines, "a", encoding="utf-8"), open(self.tiles, "ab")
        self.fl.write("\n")

    def stamp(self, path):
        if path not in self.stamps:
            try:
                st = os.stat(path)
                self.stamps[path] = (str(path), st.st_size, st.st_mtime_ns)
            except OSError:
                self.stamps[path] = (str(path), "not there")
        return self.stamps[path]

    def key(self, kind, files, r, *more):
        """Everything the result depends on: the files (None = no such frame), the streak, and more."""
        what = (VERSION, flt.CONT, flt.SHIFTS, kind, [f and self.stamp(f) for f in files], [float(r[k]) for k in ("x0", "y0", "x1", "y1")],
                [int(r[k]) for k in ("scale", "work_h", "work_w")], more)
        return hashlib.sha1(repr(what).encode("utf-8", "backslashreplace")).hexdigest()[:24]

    def get(self, key):
        self.used.add(key)
        return self.have.get(key)

    def add(self, key, e, data=None):
        """Keeps e under the key, with data in tiles.bin; False when the disk does not take it."""
        try:
            if data is not None:
                e = dict(e, at=self.ft.seek(0, 2), n=self.ft.write(data))
                self.ft.flush()
            self.fl.write(json.dumps(dict(k=key, **e)) + "\n")
            self.fl.flush()
        except OSError:
            return False
        self.have[key] = e
        return True

    def cut(self, key):
        e = self.get(key)
        if e and e["n"]:                                                              # is it still a whole picture?  (tiles.bin deleted or cut, then written on)
            with open(self.tiles, "rb") as fh:
                fh.seek(e["at"])
                head = fh.read(8)
                fh.seek(e["at"] + e["n"] - 8)
                if head != b"\x89PNG\r\n\x1a\n" or fh.read(8) != b"IEND\xaeB`\x82":
                    return None
        return e and (e["s"], (str(self.tiles), e["at"], e["n"]))

    def close(self):
        try:
            self.ft.close()
            self.fl.close()
            if self.complete and sum(e.get("n", 0) for k, e in self.have.items() if k not in self.used) > self.LEFTOVER:
                self.tidy()
        except OSError:                                                               # disk full, or another program holds a file
            pass

    def tidy(self):
        """Writes both files again with the results that this search used."""
        old = [f.with_suffix(".old") for f in (self.lines, self.tiles)]
        put(self.lines, old[0])
        put(self.tiles, old[1])
        new = Store(self.lines.parent)
        with open(old[1], "rb") as fh:
            for k in self.used & self.have.keys():
                e = dict(self.have[k])
                n = e.pop("n", None)
                if n is not None:
                    fh.seek(e.pop("at"))
                new.add(k, e, None if n is None else fh.read(n))
        new.close()
        for f in old:
            f.unlink()


# --------------------------------------------------------------------------------------------- the division of the work: main process
STREAKS = []                                    # the streak list of find_meteors.run (finder_job.label_geometry_by_scale)
STORE = None                                    # set by start: the results are kept and used again
FOLDER = None                                   # of the review strips


def start(out):
    """Before find_meteors.run: keep the results of the pixel tests in the results folder `out`."""
    global STORE, FOLDER
    work, FOLDER = Path(out) / "work", verdicts.app_dir(out) / "strips"
    work.mkdir(exist_ok=True)
    FOLDER.mkdir(exist_ok=True)
    STORE = Store(work)


def stop():
    """After find_meteors.run, also when it failed."""
    global STORE
    if STORE is not None:
        STORE.close()
    STORE = None


class Pool(fm.ProcessPoolExecutor):
    """In place of ProcessPoolExecutor in find_meteors.run: between start and stop it divides the pixel tests and the contact sheets among
    the worker processes itself and keeps their results; the other steps run as before."""

    def __init__(self, n):
        super().__init__(n)
        self.workers = n

    def map(self, fn, *lists, **kw):
        if STORE is not None and fn is flt.run_pixel_tests:
            return self.tests(*lists)
        if STORE is not None and fn is review.sheet_rows:
            return self.sheets(*lists)
        return super().map(fn, *lists, **kw)

    def tests(self, jobs):
        """The results of filters.run_pixel_tests for all jobs, in the order in which they are ready; those kept from an earlier search first."""
        cand = [r for r in STREAKS if not r["label"]]
        todo, keys = {}, {}
        for paths, js, d, scale, shape, tasks in jobs:
            n = len(paths)
            for i in js:
                files = [paths[q] if 0 <= q < n else None for q in range(i - 2, i + 3)]
                new = []
                for t in tasks[i]:
                    cid, r = t[0], cand[t[0]]
                    keys[cid] = STORE.key("test", files, r, int(d[i]), float(t[5])), STORE.key("cut", files[1:4], r)
                    e = STORE.get(keys[cid][0])
                    if e:
                        f = FOLDER / strip_name(r)
                        if (STORE.get(f.name) or {}).get("of", keys[cid][1]) != keys[cid][1]:      # drawn last with other neighbours: made again at the end
                            try:
                                f.unlink(missing_ok=True)
                                STORE.add(f.name, dict(of=keys[cid][1]))
                            except OSError:                                               # open in another program
                                pass
                        yield [(cid, *v) for v in e["r"]]
                    else:
                        new.append(t)
                if new:
                    s = todo.setdefault(cand[new[0][0]]["session"], (n, scale, shape, {}, []))
                    s[3].update({q: paths[q] for q in range(max(i - 2, 0), min(i + 3, n))})
                    s[4].append((i, int(d[i]), new, [{k: cand[t[0]][k] for k in ROW} for t in new]))
        for f in as_completed([self.submit(tests_job, j) for j in self.share(todo)]):
            for cid, res, cut in f.result():
                if res is not None:
                    STORE.add(keys[cid][0], dict(r=[v[1:] for v in res]))
                if cut:
                    STORE.used.add(strip_name(cand[cid]))
                    STORE.add(strip_name(cand[cid]), dict(of=keys[cid][1]))           # which three frames its review strip shows
                if cut and "x" not in cut[0]:
                    STORE.add(keys[cid][1], dict(s=cut[0]), cut[1])
                yield res or []

    def share(self, todo):
        """Jobs for the workers, the long ones first, so that all workers end at about the same time.  Neighbouring frames stay together,
        because they need the same pictures; a stretch is cut when it holds more than a sixth of the work of one worker."""
        most = max(sum(len(s[3]) for s in todo.values()) / (6 * self.workers), 12)
        jobs = []
        for n, scale, shape, paths, frames in todo.values():
            part, reads = [], 0
            for i, *rest in sorted(frames, key=lambda f: f[0]):
                more = min(i - part[-1][0], 5) if part else 5                         # pictures that are not in memory yet
                if part and (more == 5 or reads + more > most):
                    jobs.append((reads, part, n, scale, shape, paths))
                    part, reads, more = [], 0, 5
                part.append((i, *rest))
                reads += more
            jobs.append((reads, part, n, scale, shape, paths))
        cost = lambda j: j[0] + sum(1 + 0.5 * len(f[2]) for f in j[1])                # in units of one picture read
        return [({q: paths[q] for f in part for q in range(f[0] - 2, f[0] + 3) if q in paths}, n, scale, shape, part, str(FOLDER))
                for _, part, n, scale, shape, paths in sorted(jobs, key=cost, reverse=True)]

    def sheets(self, jobs):
        """The contact sheets.  Only streaks without a kept cut-out (the samples of rejected ones) are read from the pictures."""
        cuts, frames = {}, defaultdict(list)
        for rows, _, _ in jobs:
            for r in rows:
                k = STORE.key("cut", [r.get("prev_path"), r["path"], r.get("next_path")], r)
                cuts[id(r)] = STORE.cut(k)
                if not cuts[id(r)]:
                    frames[r["path"]].append((k, r))
        for f, rows in [(self.submit(cut_frame, [r for _, r in q]), q) for q in frames.values()]:
            for (k, r), cut in zip(rows, f.result()):
                kept = "x" not in cut[0] and STORE.add(k, dict(s=cut[0]), cut[1])
                cuts[id(r)] = STORE.cut(k) if kept else cut
        STORE.complete = True
        return super().map(sheet_rows, [(rows, path, title, [cuts[id(r)] for r in rows]) for rows, path, title in jobs])


flt.join, flt.label_geometry, flt.run_pixel_tests = join, label_geometry, run_pixel_tests
review.sheet_rows, fm.ProcessPoolExecutor = sheet_rows, Pool
