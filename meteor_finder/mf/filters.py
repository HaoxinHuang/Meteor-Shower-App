"""Which streaks are meteors?  Tests in order; the first that applies gives the label.

  no neighbour frame   the frame has no frame before or after it in its session
  sky not dark         the frame itself is twilight, cloudy or has no light (see frame rating)
  static               same place and direction in 2 or more other frames within +-50 frames
                       (hot pixel rows, lights on the ground, reflections)
  moving               continues on the same line in frame i+-1 or i+-2, at the distance a
                       constant angular speed predicts (satellite, aircraft)
  ground/cloud         few stars around the streak (star density below 0.3 of the frame mean)
  moving (faint)       the trail goes on, fainter, along the same line in frame i+-1 or i+-2
                       (frame difference with the stars of frame i masked; see continuation)
  blinking lights      several sharp flashes along the trail, often with a change between red
                       and white (aircraft beacon and strobe, about one flash per second)
  meteor               everything else

Distances are kept in working pixels (wp) and converted with the working scale.
"""
import warnings
from collections import defaultdict

import numpy as np
from scipy import ndimage as ndi

from . import frames as fr
from . import streaks as sk

JOIN = dict(angle_deg=4.0, offset_wp=3.0, gap_wp=60.0)
STATIC = dict(radius_wp=12.5, angle_deg=10.0, frames=50, others=2)
# Frame i+-1: a trail of constant curvature k turns by k*s over a distance s and moves sideways by
# s^2 k / 2, so a continuation at distance s with turn dth must sit s*dth/2 off the straight line.
# The turn allowed grows with s (turn_deg_per_wp): on a fisheye great circles bend, up to about
# 1/f per px.  Frame i+-2: straight line only (two shower meteors on one radiant line two frames
# apart would otherwise pass as one moving object).
MOVE = dict(angle_deg=6.0, turn_deg_per_wp=0.05, offset_wp=7.5, bend=0.02, lo=0.5, hi=2.0, frames=2)
GROUND_DENSITY = 0.3
SHIFTS = (-3.0, -1.5, 0.0, 1.5, 3.0)
# Continuation in frames i+-1, i+-2: level of a trail-long window on the line, as a share of the
# own trail's depth and in units of the spread found on parallel lines (null).  See VALIDATION.md.
CONT = dict(share=0.35, z=4.0, side=(-9.0, -7.5, 7.5, 9.0),
            null_offsets=(-45.0, -35.0, -25.0, -15.0, 15.0, 25.0, 35.0, 45.0))
# Blinking lights: n_flash >= 6, or n_flash >= 3 with red_spread >= 0.06.  Calibrated on one camera
# (8 mm fisheye, 5184 x 3888, working scale 2): 0 of 193 eye-checked meteor streaks flagged
# (largest values: 4 flashes; 3+ flashes with red spread 0.014), the aircraft PC110164 flagged
# (14 flashes, 0.087), 33 of 60 long "moving" trails of 11 Dec evening flagged (aircraft and satellites).
BLINK = dict(many=6, some=3, red_spread=0.06)


# ----------------------------------------------------------------- geometry
def geom(r):
    p0 = np.array([r["x0"], r["y0"]], float)
    p1 = np.array([r["x1"], r["y1"]], float)
    u = (p1 - p0) / max(np.hypot(*(p1 - p0)), 1e-9)
    return p0, p1, u


def angle(u, v):
    return np.degrees(np.arccos(min(abs(float(u @ v)), 1.0)))


def perp(p, p0, u):
    d = p - p0
    return abs(d[0] * u[1] - d[1] * u[0])


def join(rows, scale):
    """Join pieces of one streak in the same frame (dashed or broken trails).  The longest piece
    is the reference (its direction is the most accurate); repeated until nothing changes, so
    that joined pieces, now longer, can pick up further pieces."""
    for r in rows:
        r.setdefault("pieces", 1)
    while True:
        new = _join_once(rows, scale)
        if len(new) == len(rows):
            return new
        rows = new


def _join_once(rows, scale):
    out = []
    by = defaultdict(list)
    for r in rows:
        by[r["file"]].append(r)
    for f, rs in by.items():
        rs = sorted(rs, key=lambda r: -r["length_px"])
        used = [False] * len(rs)
        for i, a in enumerate(rs):
            if used[i]:
                continue
            a0, a1, ua = geom(a)
            group = [a]
            for j in range(i + 1, len(rs)):
                if used[j]:
                    continue
                b0, b1, ub = geom(rs[j])
                t = sorted([(b0 - a0) @ ua, (b1 - a0) @ ua])
                la = (a1 - a0) @ ua
                near = b0 if abs((b0 - a0) @ ua - la / 2) < abs((b1 - a0) @ ua - la / 2) else b1   # end nearest to a
                # constant curvature k = dth / D between the piece centres; at distance s from a's
                # centre the trail lies k s^2 / 2 off a's chord line
                na = np.array([-ua[1], ua[0]])
                ub = ub if ub @ ua >= 0 else -ub
                dth = np.arctan2(ub @ na, ub @ ua)
                am = (a0 + a1) / 2
                D = ((b0 + b1) / 2 - am) @ ua
                if abs(np.degrees(dth)) > JOIN["angle_deg"] + MOVE["turn_deg_per_wp"] * abs(D) / scale:
                    continue
                sn = (near - am) @ ua
                pred = dth / D * sn ** 2 / 2 if abs(D) > 1 else 0.0
                if abs((near - am) @ na - pred) > JOIN["offset_wp"] * scale:
                    continue
                if max(t[0] - la, -t[1], 0) < JOIN["gap_wp"] * scale:
                    group.append(rs[j])
                    used[j] = True
            b = dict(a)
            b["pieces"] = sum(g["pieces"] for g in group)
            if len(group) > 1:
                pts = np.array([[g["x0"], g["y0"]] for g in group] + [[g["x1"], g["y1"]] for g in group])
                t = (pts - a0) @ ua
                (b["x0"], b["y0"]), (b["x1"], b["y1"]) = pts[t.argmin()].tolist(), pts[t.argmax()].tolist()
                b["length_px"] = float(t.max() - t.min())
                for k in ("light", "n_pix", "r", "g", "b"):
                    b[k] = sum(g[k] for g in group)
                b["peak_snr"] = max(g["peak_snr"] for g in group)
            out.append(b)
    return out


def label_geometry(rows, scale):
    """Labels that need only the streak lists: no neighbour, sky not dark, static, moving, ground/cloud."""
    for r in rows:
        r["_mid"] = (np.array([r["x0"], r["y0"]]) + np.array([r["x1"], r["y1"]])) / 2
        r["_u"] = geom(r)[2]
        r["label"] = r.get("label", "")
    by = defaultdict(list)
    for r in rows:
        by[(r["session"], r["pos"])].append(r)
    for r in rows:
        if not r["label"] and not r.get("searched", True):
            r["label"] = "sky not dark"
    for a in rows:
        if a["label"]:
            continue
        s, i = a["session"], a["pos"]
        same = {j for j in range(i - STATIC["frames"], i + STATIC["frames"] + 1) if j != i
                for b in by.get((s, j), [])
                if np.hypot(*(a["_mid"] - b["_mid"])) < STATIC["radius_wp"] * scale and angle(a["_u"], b["_u"]) < STATIC["angle_deg"]}
        if len(same) >= STATIC["others"]:
            a["label"] = "static"
    for a in rows:
        if a["label"]:
            continue
        s, i = a["session"], a["pos"]
        ok = np.isfinite(a["step_s"] or np.nan) and np.isfinite(a["t_exp"] or np.nan) and a["t_exp"] > 0
        ratio = a["step_s"] / a["t_exp"] if ok else 1.0
        for k in range(1, MOVE["frames"] + 1):
            for b in by.get((s, i - k), []) + by.get((s, i + k), []):
                ua = a["_u"]
                na = np.array([-ua[1], ua[0]])
                ub = b["_u"] if b["_u"] @ ua >= 0 else -b["_u"]
                dth = np.arctan2(ub @ na, ub @ ua)                    # turn from a to b (rad)
                d = b["_mid"] - a["_mid"]
                s_al = float(d @ ua)
                along = abs(s_al)
                curved = k == 1
                if abs(np.degrees(dth)) > MOVE["angle_deg"] + (MOVE["turn_deg_per_wp"] * along / scale if curved else 0.0):
                    continue
                if abs(d @ na - (s_al * dth / 2 if curved else 0.0)) > MOVE["offset_wp"] * scale + MOVE["bend"] * along:
                    continue
                expect = k * 0.5 * (a["length_px"] + b["length_px"]) * ratio
                if MOVE["lo"] * expect < along < MOVE["hi"] * expect:
                    a["label"] = "moving"
                    a["note"] = f"continues in {b['file']}"
                    break
            if a["label"]:
                break
    for a in rows:
        if not a["label"] and a.get("star_density", 1.0) < GROUND_DENSITY:
            a["label"] = "ground/cloud"
    for r in rows:
        r.pop("_mid")
        r.pop("_u")
    return rows


# ------------------------------------------------- tests on the pixel data
def band_profile(Z, mid, u, t, shifts=SHIFTS):
    """Mean of Z over a band 3 px wide at positions mid + t u + s n, for each shift s.  NaN outside the picture."""
    n = np.array([-u[1], u[0]])
    out = []
    for s in shifts:
        acc = 0
        for o in (-1.0, 0.0, 1.0):
            p = mid[None, :] + t[:, None] * u[None, :] + (s + o) * n[None, :]
            acc = acc + ndi.map_coordinates(Z, [p[:, 1], p[:, 0]], order=1, mode="constant", cval=np.nan)
        out.append(acc / 3)
    return np.array(out)


def robust(v):
    v = v[np.isfinite(v)]
    if v.size < 10:
        return np.nan, np.nan
    b = np.median(v)
    return b, 1.4826 * np.median(np.abs(v - b))


def own_trail(Z, D, mid, u, Lw):
    """Trail level above the sky beside it (in sigma), and the blinking-light features.

    Z: difference image in units of its noise (stars removed; a star on the trail leaves a dip).
    D: (3, H, W) colour difference, own frame minus the mean of its neighbours, linear light.
    """
    t = np.arange(-Lw / 2 + 1, Lw / 2 - 1 + 1e-9, 1.0)
    on = band_profile(Z, mid, u, t, (0.0,))[0]
    side = band_profile(Z, mid, u, t, (-8.0, -6.0, 6.0, 8.0)).ravel()
    b, sd = robust(side)
    rgb = np.array([band_profile(D[c], mid, u, t, (0.0,))[0] - np.nanmedian(band_profile(D[c], mid, u, t, (-6.0, 6.0)))
                    for c in range(3)])
    return float(np.nanmedian(on) - b), flash_features(on - b, rgb)


def flash_features(p, rgb):
    """Flashes along the trail (aircraft strobe and beacon) and the change of colour between them.

    p(t): trail brightness in sigma along the trail, 1 working px steps.  The base level
    p0(t) is the running median over 31 px.  A flash is a local maximum (within +-2 px)
    with p > 2.5 p0 and p - p0 > 5.  Colour: red share r / (r + g + b) in blocks of 3 px
    where the trail is bright; its spread (weighted standard deviation) is near 0.01 for
    a meteor and near 0.1 for a red beacon alternating with white strobes.
    """
    ok = np.isfinite(p) & np.isfinite(rgb).all(0)
    p, rgb = p[ok], rgb[:, ok]
    out = dict(n_flash=0, red_spread=np.nan)
    if len(p) < 15:
        return out
    base = ndi.median_filter(p, min(31, len(p) // 2 * 2 - 1), mode="nearest")
    loc = p == ndi.maximum_filter(p, 5, mode="nearest")
    out["n_flash"] = int((loc & (p > 2.5 * np.maximum(base, 0.5)) & (p - base > 5)).sum())
    n = len(p) // 3
    s = rgb[:, :n * 3].reshape(3, n, 3).mean(2)
    lum = s.sum(0)
    good = lum > 0.2 * max(np.percentile(lum, 90), 1e-9)          # the bright part of the trail
    if good.sum() >= 5:
        rf = s[0, good] / lum[good]
        w = lum[good]
        m = (w * rf).sum() / w.sum()
        out["red_spread"] = float(np.sqrt((w * (rf - m) ** 2).sum() / w.sum()))
    return out


def star_mask(G, grow):
    """Pixels where frame G has a star (more than 4 sigma above the local background), grown by
    `grow` px so that the star's place in a neighbour frame (moved with the sky) is covered too."""
    hp = G - ndi.uniform_filter(G, 15)
    s = 1.4826 * np.median(np.abs(hp[::4, ::4] - np.median(hp[::4, ::4])))
    return ndi.binary_dilation(hp > 4 * s, iterations=int(grow))


def continuation(Dk, mask, mid, u, Lw, ratio, k):
    """Does the trail go on in frame i+k?  Dk = G L_(i+k) - G L_i (smoothed linear light).

    Along the trail's line the own trail shows in Dk as a dip of depth m.  A constant-speed object
    (satellite, aircraft) shows again as a bump of about the same height further along the line;
    a meteor shows nothing there.  Level = median over a window as long as the trail, on the line
    (best of 5 shifts across) minus side bands 7.5-9 px away; star pixels of frame i (mask) are
    left out, because stars that moved between the frames leave bright and dark pairs.  The same
    search on parallel lines CONT["null_offsets"] away gives the null distribution of the best level.
    Returns (share = (best - null median) / m, z = (best - null median) / null spread, position).
    """
    w = max(int(round(Lw)), 8)
    T = min(abs(k) * Lw * ratio * 2 + Lw + w, float(np.hypot(*Dk.shape)))   # never beyond the picture
    t = np.arange(-T, T + 1e-9, 1.0)
    nv = np.array([-u[1], u[0]])
    keep_t = (np.abs(t[w // 2: len(t) - w + 1 + w // 2]) - w / 2 >= Lw / 2 + 3)
    Dm = np.where(mask, np.nan, Dk)

    def line(o, own=False):
        m = mid + o * nv
        if own:                                   # depth of the own trail (no mask: the trail is in frame i)
            x = band_profile(Dk, m, u, t, (-1.5, 0.0, 1.5)) - np.nanmedian(band_profile(Dk, m, u, t, CONT["side"]), 0)
            return -float(np.nanmin(np.nanmedian(x[:, np.abs(t) < Lw / 2 - 1], 1)))
        on = band_profile(Dm, m, u, t)
        side = np.nanmedian(band_profile(Dm, m, u, t, CONT["side"]), 0)
        x = on - side[None, :]
        if x.shape[1] < w:
            return np.nan, 0.0
        win = np.lib.stride_tricks.sliding_window_view(x, w, axis=1)          # (shifts, positions, w)
        ok = np.isfinite(win).sum(2) >= 0.5 * w
        med = np.where(ok & keep_t[None, :], np.nanmedian(win, 2), -np.inf)
        j = np.unravel_index(np.argmax(med), med.shape)
        return float(med[j]), float(t[j[1] + w // 2])

    m = line(0.0, own=True)
    best, t_at = line(0.0)
    null = np.array([line(o)[0] for o in CONT["null_offsets"]])
    null = null[np.isfinite(null)]
    if not np.isfinite(best) or not np.isfinite(m) or m <= 0 or len(null) < 5:
        return np.nan, np.nan, t_at
    med = float(np.median(null))
    spread = max(1.4826 * float(np.median(np.abs(null - med))), 0.05 * m)
    return (best - med) / m, (best - med) / spread, t_at


def run_pixel_tests(job):
    """For the candidates of one session: own-trail level and blink features (frame i against its
    neighbours), and the continuation in frames i-2..i+2.  job = (paths, js, d, scale, shape, tasks),
    tasks[i] = list of (cid, 0, mid, u, Lw, ratio) for the candidates in frame i."""
    warnings.simplefilter("ignore", RuntimeWarning)          # all-NaN slices at the picture edge
    paths, js, d, scale, shape, tasks = job
    win, out = {}, []
    for i in js:
        masks = {}
        need = [q for q in range(i - 2, i + 3) if 0 <= q < len(paths)]
        for q in list(win):
            if q not in need:
                del win[q]
        try:
            for q in need:
                if q not in win:
                    win[q] = fr.load(paths[q], scale, shape)
        except Exception:
            continue
        nb = [q for q in (i - 1, i + 1) if q in win]
        if not nb:
            continue
        R, sig = sk.difference(win[i][1], [win[q][1] for q in nb], d[i])
        Z = R / sig
        D = np.moveaxis(fr.LUT[win[i][0]] - np.mean([fr.LUT[win[q][0]] for q in nb], 0), -1, 0)
        for cid, _, mid, u, Lw, ratio in tasks[i]:
            lev, feats = own_trail(Z, D, mid, u, Lw)
            out.append((cid, 0, lev, np.nan, 0.0, feats))
            for k in (-2, -1, 1, 2):
                if i + k in win:
                    if (i, abs(k)) not in masks:
                        masks[(i, abs(k))] = star_mask(win[i][1], 1 + abs(k) * max(d[i] - 1, 1))
                    share, z, t_at = continuation(win[i + k][1] - win[i][1], masks[(i, abs(k))], mid, u, Lw, ratio, k)
                    out.append((cid, k, share, z, t_at, None))
    return out


def decide_pixel(r, res):
    """Apply the continuation and blink tests to one candidate, given its measurements."""
    feats = res.get(0, (0, 0, 0, {}))[3] or {}
    r.update({k: v for k, v in feats.items()})
    best = (np.nan, np.nan, 0)
    for k, (share, z, t_at, _) in res.items():
        if k == 0 or not (np.isfinite(share) and np.isfinite(z)):
            continue
        if not (min(share / CONT["share"], z / CONT["z"]) <= min(best[0] / CONT["share"], best[1] / CONT["z"])):
            best = (share, z, k)
    r["continuation_ratio"], r["continuation_z"] = best[0], best[1]
    if np.isfinite(best[0]) and best[0] >= CONT["share"] and best[1] >= CONT["z"]:
        r["label"] = "moving (faint)"
        r["note"] = f"fainter trail on the same line in frame {best[2]:+d} ({best[0]:.2f} of its level, {best[1]:.1f} sigma)"
        return r
    nf, rs = feats.get("n_flash", 0), feats.get("red_spread", np.nan)
    if nf >= BLINK["many"] or (nf >= BLINK["some"] and np.isfinite(rs) and rs >= BLINK["red_spread"]):
        r["label"] = "blinking lights"
        r["note"] = f"{nf} flashes along the trail, red share spread {rs:.2f}"
        return r
    r["label"] = "meteor"
    return r
