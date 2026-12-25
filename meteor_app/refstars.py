"""Dense star list for the lens fits, made from the all-sky frames of one camera (step 2, first part).

    python refstars.py --run RUNS/Geminid [--camera E-M1MarkIII] [--frames 16]

Method (docs/steps_2_6.md):
  1. Pick star-rich dark frames of the camera, one per session, spread over the nights.
  2. Lens of that camera in RAW pixels: blind solve of each frame with trial lenses (named bright stars), then one
     lens + one rotation per frame fitted to the named stars of all frames together.
  3. Every star found in a frame -> J2000 direction  v = K^T d,  d = lens.unproject(p).
  4. The same star in several frames (within 0.03 deg) is merged: mean direction, brightness
     L = median over frames of flux / (t_exp ISO c_frame), c_frame = the frame's transparency factor.
     Only stars seen in at least 2 frames with a scatter below 0.03 deg are kept.
  5. The lens is fitted again with the dense list; steps 3-4 repeated once.
Output: data/refstars.npz (v, L, n, scatter_deg) and data/refstars.json (lens, frames, checks).
Photographs are only read.
"""
import os
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

import argparse
import csv
import json
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime
from pathlib import Path

import numpy as np
from scipy.sparse.csgraph import connected_components
from scipy.sparse import coo_matrix
from scipy.spatial import cKDTree

import skygeom as G

MERGE_DEG = 0.03


def pick_frames(run, camera, n):
    rows = [r for r in csv.DictReader(open(Path(run) / "frames.csv", encoding="utf-8"))
            if r["model"] == camera and r["sky_state"] == "dark" and float(r["exposure_s"] or 0) >= 4]
    by = defaultdict(list)
    for r in rows:
        by[r["session"]].append(r)
    best = [max(v, key=lambda r: float(r["n_stars"] or 0)) for v in by.values() if len(v) >= 10]
    best.sort(key=lambda r: r["time"])
    if len(best) > n:
        best = [best[int(round(k))] for k in np.linspace(0, len(best) - 1, n)]
    return best


def stars_of(args):
    path, = args
    lin = G.load_raw(path)
    s = G.raw_stars(lin)
    return lin.shape[:2], s


def blind_one(args):
    P, shape, model, focal = args
    return G.blind(P, shape, G.lens_trials(model, focal, shape))


def directions(lens, K, P):
    return lens.unproject(P) @ K                     # rows: v = K^T d


def merge(obs):
    """obs: list per frame of (v (n, 3), brightness b (n,)).  Same star within MERGE_DEG -> one entry."""
    V = np.vstack([o[0] for o in obs])
    B = np.concatenate([o[1] for o in obs])
    F = np.concatenate([np.full(len(o[0]), k) for k, o in enumerate(obs)])
    pairs = cKDTree(V).query_pairs(np.radians(MERGE_DEG), output_type="ndarray")
    pairs = pairs[F[pairs[:, 0]] != F[pairs[:, 1]]]
    n = len(V)
    g = coo_matrix((np.ones(len(pairs)), (pairs[:, 0], pairs[:, 1])), shape=(n, n))
    nc, lab = connected_components(g, directed=False)
    # transparency factor per frame: median ratio of its brightness to the group medians, two rounds
    c = np.ones(len(obs))
    for _ in range(2):
        b = B / c[F]
        med = np.zeros(nc)
        order = np.argsort(lab)
        splits = np.split(order, np.cumsum(np.bincount(lab, minlength=nc))[:-1])
        for k, idx in enumerate(splits):
            med[k] = np.median(b[idx])
        for f in range(len(obs)):
            k = (F == f) & (np.bincount(lab, minlength=nc)[lab] >= 2)
            if k.sum() > 20:
                c[f] *= np.median(b[k] / med[lab[k]])
        c /= np.median(c)
    b = B / c[F]
    out_v, out_L, out_n, out_s = [], [], [], []
    for idx in splits:
        frames = np.unique(F[idx])
        if len(frames) < 2 or len(frames) < len(idx):     # one star per frame only
            continue
        m = V[idx].mean(0)
        m /= np.linalg.norm(m)
        sc = np.degrees(np.sqrt((np.arccos(np.clip(V[idx] @ m, -1, 1)) ** 2).mean()))
        if sc > MERGE_DEG:
            continue
        out_v.append(m)
        out_L.append(np.median(b[idx]))
        out_n.append(len(idx))
        out_s.append(sc)
    order = np.argsort(-np.array(out_L))
    return (np.array(out_v)[order], np.array(out_L)[order], np.array(out_n)[order], np.array(out_s)[order], c)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument("--camera", default="E-M1MarkIII")
    ap.add_argument("--frames", type=int, default=16)
    ap.add_argument("--out", default=str(G.DATA))
    a = ap.parse_args()
    run = Path(a.run)
    src = Path(json.loads((run / "work" / "settings.json").read_text(encoding="utf-8"))["input"])
    out = Path(a.out)
    out.mkdir(exist_ok=True)
    t0 = time.time()
    rows = pick_frames(run, a.camera, a.frames)
    print(f"{len(rows)} frames of {a.camera}: {rows[0]['time']} .. {rows[-1]['time']}", flush=True)
    with ProcessPoolExecutor(min(8, len(rows))) as ex:
        res = list(ex.map(stars_of, [(src / r["file"],) for r in rows]))
    shape = res[0][0]
    stars = [s for _, s in res]
    with ProcessPoolExecutor(min(8, len(rows))) as ex:
        bl = list(ex.map(blind_one, [(s["P"], shape, a.camera, r["focal_mm"]) for s, r in zip(stars, rows)]))
    keep = [k for k, b in enumerate(bl) if b["K"] is not None and b["votes"] >= 15 and b["votes"] > 2 * b["runner_up"]]
    print("blind:", [(rows[k]["file"], bl[k]["votes"], bl[k]["runner_up"], round(bl[k]["lens"].p[0])) for k in range(len(rows))], flush=True)
    rows, stars, bl = [rows[k] for k in keep], [stars[k] for k in keep], [bl[k] for k in keep]
    lens0 = G.Lens(bl[0]["lens"].family, [np.median([b["lens"].p[0] for b in bl]), *bl[0]["lens"].p[1:3]])
    frames = [dict(P=s["P"], K=b["K"]) for s, b in zip(stars, bl)]
    W = G.named_stars()["W"]
    lens, Ks, pairs, resid = G.fit(frames, lens0, W, G.SCHED_LENS, shape)
    r_named = G.robust_rms(np.vstack(resid))
    print(f"lens from the named stars: {lens.to_dict()}  pairs {sum(len(m) for m, _ in pairs)}  rms {r_named}", flush=True)
    report = dict(camera=a.camera, made=time.strftime("%Y-%m-%d %H:%M"), shape=list(shape),
                  frames=[r["file"] for r in rows], lens_named=lens.to_dict(), rms_named=r_named)
    for rnd in (1, 2):
        obs = []
        for s, K, r in zip(stars, Ks, rows):
            v = directions(lens, K, s["P"])
            obs.append((v, s["flux"] / (float(r["exposure_s"]) * float(r["iso"]))))
        V, L, n, sc, c = merge(obs)
        print(f"round {rnd}: {len(V)} stars in the dense list (seen in >= 2 frames), median scatter {np.median(sc):.4f} deg; "
              f"transparency factors {np.round(c, 2).tolist()}", flush=True)
        lens, Ks, pairs, resid = G.fit([dict(P=s["P"], K=K) for s, K in zip(stars, Ks)], lens, V, G.SCHED_LENS[2:], shape)
        rr = G.robust_rms(np.vstack(resid))
        print(f"  lens refit with the dense list: f {lens.p[0]:.2f} px, rms {rr}, pairs {sum(len(m) for m, _ in pairs)}", flush=True)
        report[f"round{rnd}"] = dict(stars=int(len(V)), median_scatter_deg=float(np.median(sc)), lens=lens.to_dict(), rms=rr,
                                     pairs=int(sum(len(m) for m, _ in pairs)), transparency=c.tolist())
    obs = [(directions(lens, K, s["P"]), s["flux"] / (float(r["exposure_s"]) * float(r["iso"]))) for s, K, r in zip(stars, Ks, rows)]
    V, L, n, sc, c = merge(obs)
    np.savez(out / "refstars.npz", v=V, L=L, n=n, scatter_deg=sc)
    report.update(stars=int(len(V)), lens=lens.to_dict(), K={r["file"]: K.tolist() for r, K in zip(rows, Ks)},
                  minutes=round((time.time() - t0) / 60, 1))
    (out / "refstars.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(f"saved {len(V)} stars to {out / 'refstars.npz'} in {(time.time() - t0) / 60:.1f} min", flush=True)


if __name__ == "__main__":
    main()
