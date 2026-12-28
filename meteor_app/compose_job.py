"""Steps 2-6 of the meteor app: from the eye-checked meteors of a search to one 16-bit TIFF layer on a base picture.

    python compose_job.py lenses  --output RUN            step 2: lens of every camera, from its stars
    python compose_job.py measure --output RUN            frames: rotation; meteors: sky track, RAW cut-out (step 4)
    python compose_job.py select  --output RUN [...]      step 5: possible showers, length in degrees, duplicates
    python compose_job.py base    --output RUN --base PIC step 3: base picture -> sky coordinates
    python compose_job.py quick   --output RUN --n 30 [...]  step 6b: quick test, the N brightest meteors placed
    python compose_job.py layer   --output RUN [...]      step 6c: every meteor placed and kept on its own, glow
    python compose_job.py export  --output RUN [--filters JSON] [--name N] [--background black|transparent] --gain G --gamma S   16-bit TIFF layer

Everything is written to RUN/compose/.  Photographs and the base picture are only read.
Method, symbols and checks: docs/steps_2_6.md.
"""
import os
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

import argparse
import csv
import io
import json
import sys
import threading
import time
import traceback
from collections import defaultdict
from concurrent.futures import FIRST_COMPLETED, BrokenExecutor, ProcessPoolExecutor, ThreadPoolExecutor, wait
from datetime import datetime
from multiprocessing import Array
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "meteor_finder"))
import colour as CO                                              # noqa: E402
import skygeom as G                                              # noqa: E402
from fileput import put                                          # noqa: E402
import meteorstate as MS                                         # noqa: E402
from meteorstate import GLOW, trail_colour, trail_peak           # noqa: E402,F401
import cameras as CAM                                            # noqa: E402,F401  (before the finder's functions are used)
import showers as SH                                             # noqa: E402
import verdicts                                                  # noqa: E402
from workers import full_speed                                   # noqa: E402

WORKERS = max(1, min(10, (os.cpu_count() or 4) - 2))


# --------------------------------------------------------------------------------------------- helpers
class Log:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def __call__(self, msg):
        line = f"{time.strftime('%H:%M:%S')}  {msg}"
        print(line, flush=True)
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")


def cdir(run):
    d = Path(run) / "compose"
    d.mkdir(parents=True, exist_ok=True)
    return d


def save_json(path, obj):
    tmp = Path(str(path) + ".tmp")
    tmp.write_text(json.dumps(obj, indent=1, ensure_ascii=False), encoding="utf-8")
    put(tmp, path)


def settings(run):
    return json.loads((Path(run) / "work" / "settings.json").read_text(encoding="utf-8"))


def frames_table(run):
    return {r["file"]: r for r in csv.DictReader(open(Path(run) / "frames.csv", encoding="utf-8"))}


def chosen_candidates(run, include=("M", "U")):
    """Candidates whose eye verdict is in `include`, with the verdict added."""
    rows = json.load(open(Path(run) / "app" / "candidates.json", encoding="utf-8"))["rows"]
    rv = verdicts.load_review(run, save=False)
    out = []
    for c in rows:
        v = rv.get(c["key"], {}).get("v", "")
        if v in include:
            out.append(dict(c, verdict=v))
    return out


def file_name(file):
    """Last part of a frame's name in the lists, which have \\ between folders on Windows and / on a Mac."""
    return file.replace(chr(92), "/").rsplit("/", 1)[-1]


def group_key(model, focal):
    try:
        fm = float(focal)
    except (TypeError, ValueError):
        fm = 0.0
    return f"{model} {fm:g} mm" if fm > 0 else f"{model} (no focal length in the file)"


# ------------------------------------------------------------------------------- step 2: lenses
def _stars_job(path):
    try:
        lin, _ = CAM.load_linear(path)
        return lin.shape[:2], G.raw_stars(lin), None
    except Exception as err:
        return None, None, repr(err)


def _trials(shape, model, focal, width_mm, families):
    G.SENSOR_W[model] = width_mm * shape[1] / max(shape)        # (a portrait JPEG: its width is the sensor's short side)
    return G.lens_trials(model, focal, shape, families=families)


BLIND_PART = 9      # trial lenses that one process tries at a time


def _blind_job(args):
    P, at, *lens = args
    return G.blind(P, lens[0], _trials(*lens)[at:at + BLIND_PART])


def _find_lens_job(args):
    P, b, *lens = args
    V, _ = G.dense_stars()
    return G.find_lens(P, lens[0], _trials(*lens), V, b=b)


def find_lenses(ex, Ps, *lens):
    """skygeom.find_lens for several frames of one camera, the trial lenses of the blind solve divided between the processes."""
    shape, model, focal, _, families = lens
    n = len(G.lens_trials(model, focal, shape, families=families))      # (not _trials: it would change SENSOR_W here, for lens_attempts of the next lens)
    parts = [[ex.submit(_blind_job, (P, at, *lens)) for at in range(0, n, BLIND_PART)] for P in Ps]
    return list(ex.map(_find_lens_job, [(P, G.best_blind([q.result() for q in ps]), *lens) for P, ps in zip(Ps, parts)]))


def _fit_group_job(args):
    frames, shape, fam, start = args
    V, _ = G.dense_stars()
    shared, own, Ks, pairs, resid = G.fit_group(frames, V, shape, fam, start)
    return shared, own, Ks, pairs, resid, [G.proof(L, K, V, fr["P"], shape) for L, K, fr in zip(own, Ks, frames)]


def lens_attempts(paths, model, focal):
    """What to try for a lens, in this order: (sensor width in mm, focal length or None for 8-135 mm, lens families or None, why).
    The width comes from the table skygeom.SENSOR_W or from the camera data of the frames; some cameras state it wrong (Canon
    EOS 5D Mark IV: 29.8 instead of 36.0 mm), and many files state nothing, so the other common sizes follow."""
    table = G.SENSOR_W.get(model)
    said_ = next((w for w in map(CAM.sensor_width, paths) if w), None)
    first = table if table and (said_ is None or abs(said_ / table - 1) < 0.12) else said_ or 35.9
    try:
        known = float(focal) > 0
    except (TypeError, ValueError):
        known = False
    if not known:                                              # the scan of 8-135 mm on full frame covers the other sensors too
        return [(35.9, None, None, "focal length not in the file: 8-135 mm tried"),
                (35.9, None, ("stereographic", "equidistant"), "other fisheye types")]
    others = sorted((w for w in (35.9, 23.5, 17.3, 13.2, 43.8) if abs(w / first - 1) > 0.1), key=lambda w: abs(np.log(w / first)))
    out = [(first, focal, None, "sensor width from " + ("the camera data" if first == said_ else "the list of cameras" if table else "nothing: full frame taken"))]
    if float(focal) < 20:
        out.append((first, focal, ("stereographic", "equidistant"), "other fisheye types"))
    out += [(w, focal, None, "another sensor width") for w in others[:3]]
    return out + [(35.9, None, None, "focal length in the file not used: 8-135 mm tried")]


def _holdout_job(args):
    P, shape, lens_d = args
    V, _ = G.dense_stars()
    lens, _, rep = G.solve_frame(P, shape, G.Lens.from_dict(lens_d), V)
    return dict(rep, f_px=float(lens.p[0]))


def preview_stars(path):
    from mf.exif import open_picture
    im = open_picture(path).convert("RGB")
    s = G.detect_srgb(np.asarray(im))
    k = s["snr"] > 7
    return np.c_[s["x"], s["y"]][k], im.size


def _preview_map_job(args):
    """Preview -> RAW map of one frame (fit_preview_map), with the size of the picture the finder searched."""
    path, P, shape = args
    try:
        Pp, size_p = preview_stars(path)
        pm = fit_preview_map(Pp, size_p, P, shape)
        if pm:
            from mf.exif import is_raw, preview_size
            pm["preview_size"] = list(size_p)
            pm["searched_size"] = list(preview_size(*size_p) if is_raw(path) else size_p)            # the finder's pixels
        return pm
    except Exception as err:
        return dict(error=repr(err))


def poly_terms(u, v, deg=3):
    return np.stack([u ** i * v ** j for i in range(deg + 1) for j in range(deg + 1 - i)], -1)


def fit_preview_map(Pp, size_p, Pr, shape_r):
    """Map preview pixel -> RAW pixel, by star pairs: a cubic polynomial in each coordinate.
    The camera may crop, scale or correct distortion in its preview; a cubic covers all three here.
    Tries the four quarter turns of the preview (portrait frames) and keeps the one with most pairs."""
    wp, hp = size_p
    hr, wr = shape_r
    best = None
    for rot in range(4):
        q = Pp.copy()
        w, h = wp, hp
        for _ in range(rot):                                  # quarter turn clockwise: (x, y) -> (h-1-y, x)
            q = np.c_[h - 1 - q[:, 1], q[:, 0]]
            w, h = h, w
        s0 = wr / w
        pred = (q - [(w - 1) / 2, (h - 1) / 2]) * s0 + [(wr - 1) / 2, (hr - 1) / 2]
        m, i = G.mutual_match(pred, Pr[:4000], 30 * s0)
        if len(m) < 30:
            continue
        nrm = np.array([(w - 1) / 2, (h - 1) / 2])
        for radius in (8 * s0, 3, 2):
            A = poly_terms(*((q[m] - nrm) / nrm).T)
            cx, *_ = np.linalg.lstsq(A, Pr[i, 0], rcond=None)
            cy, *_ = np.linalg.lstsq(A, Pr[i, 1], rcond=None)
            Aq = poly_terms(*((q - nrm) / nrm).T)
            pred = np.c_[Aq @ cx, Aq @ cy]
            m, i = G.mutual_match(pred, Pr[:6000], radius)
        e = pred[m] - Pr[i]
        r = G.robust_rms(e)
        if best is None or len(m) > best["pairs"]:
            best = dict(rot=rot, norm=nrm.tolist(), size_rotated=[w, h], coef_x=cx.tolist(), coef_y=cy.tolist(),
                        pairs=int(len(m)), rms_px=r[0], scale=float(s0))
    return best


def apply_preview_map(pm, p, size_p):
    """Preview pixels (..., 2) -> RAW pixels."""
    q = np.asarray(p, float).reshape(-1, 2)
    w, h = size_p
    for _ in range(pm["rot"]):
        q = np.c_[h - 1 - q[:, 1], q[:, 0]]
        w, h = h, w
    nrm = np.array(pm["norm"])
    A = poly_terms(*((q - nrm) / nrm).T)
    return np.c_[A @ np.array(pm["coef_x"]), A @ np.array(pm["coef_y"])].reshape(np.shape(p))


def long_exposure(r):
    """At least 1 s; a picture that does not say its exposure (an edited JPEG) is taken too."""
    return not r["exposure_s"] or float(r["exposure_s"]) >= 1


def pick_calibration_frames(ft, model, focal, n=6, avoid=()):
    def ok_state(r, strict):
        return r["sky_state"] == "dark" if strict else "dark" in r["sky_state"]
    for strict in (True, False):
        rows = [r for r in ft.values() if r["model"] == model and r["focal_mm"] == focal and ok_state(r, strict)
                and long_exposure(r) and r["file"] not in avoid]
        if len(rows) >= 3:
            break
    by = defaultdict(list)
    for r in rows:
        by[r["session"]].append(r)
    best = sorted((max(v, key=lambda r: float(r["n_stars"] or 0)) for v in by.values()), key=lambda r: r["time"])
    if len(best) < n:                                    # few sessions: more frames from the largest ones
        rest = sorted((r for r in rows if r not in best), key=lambda r: -float(r["n_stars"] or 0))
        best += rest[:n - len(best)]
    if len(best) > n:
        best = [best[int(round(k))] for k in np.linspace(0, len(best) - 1, n)]
    return best


def pick_holdouts(ft, model, focal, avoid, n=3):
    """Frames that do not enter the lens fit: the ones with most stars, one from every folder first."""
    rows = sorted((r for r in ft.values() if r["model"] == model and r["focal_mm"] == focal and "dark" in r["sky_state"]
                   and long_exposure(r) and r["file"] not in avoid), key=lambda r: -float(r["n_stars"] or 0))
    seen, first, rest = set(), [], []
    for r in rows:
        d = str(Path(r["file"]).parent)
        (rest if d in seen else first).append(r)
        seen.add(d)
    return (first + rest)[:n]


LENS_MIN = 0.5      # a lens is taken only when half of the bright stars are found (median over its frames)
LENS_GOOD = 0.9     # below this the log says that the lens may be a little off near the edges


def check_lens(g, src, read, ex):
    """Share of the bright stars found with a lens kept from an earlier run, on up to three of its own frames."""
    fs = [x["frame"] for x in (g.get("fit") or {}).get("frames", [])]
    fs = [fs[i] for i in np.unique(np.linspace(0, len(fs) - 1, min(3, len(fs))).round().astype(int))] if fs else []
    st = [s for s in read.map(_stars_job, [src / f for f in fs]) if not s[2]]
    hs = list(ex.map(_holdout_job, [(s[1]["P"], s[0], g["lens"]) for s in st]))
    v = [G.proof_score(h["proof"]) for h in hs if h.get("proof")]
    share = float(np.median(v)) if v else None
    if share is not None:
        g["fit"]["stars_found"] = share
    return share


def cores():
    """Processor cores to work with; two logical processors stay free for the person who works on the PC."""
    import psutil
    logical = os.cpu_count() or 4
    return max(1, min(psutil.cpu_count(logical=False) or logical, logical - 2))


def raw_pool(n, sizes):
    """Worker processes for n RAW files with these picture sizes [(height, width), ...].

    How many: one per core, less when the free memory does not allow it.  Measured: 0.94 GB for a RAW file of 50 megapixels (the
    decoder's own tables are most of it; until version 1.1 1.8 GB); 1.5 GB stay free for the rest of the PC (0.8 GB of 8 GB).
    The decoder (LibRaw) starts a thread for every processor in every worker: 10 workers with 28 threads each took 3 times the
    processor time of one thread each.  So the processors are divided between the workers.
    full_speed: without it Windows 11 leaves the workers to the slow cores (see workers.py)."""
    import psutil
    need = 0.15 + 0.019 * max((h * w / 1e6 for h, w in sizes), default=45)
    spare = min(1.5, 0.1 * psutil.virtual_memory().total / 1e9)
    k = max(1, min(n, cores(), 60, int((_free_memory_gb() - spare) / need)))                      # (Windows allows 61 workers at most)
    os.environ["OMP_NUM_THREADS"] = str(max(1, cores() // k))                                   # read by the workers when they start
    return ProcessPoolExecutor(k, initializer=full_speed)


def fit_pool():
    """Worker processes for the lens fits: one per core, less when the free memory does not allow it (measured: 0.83 GB for each)."""
    import psutil
    spare = min(1.5, 0.1 * psutil.virtual_memory().total / 1e9)
    return ProcessPoolExecutor(max(1, min(60, cores(), int((_free_memory_gb() - spare) / 0.85))), initializer=full_speed)


def raw_size(path):
    """(height, width) of a picture file without decoding it; None when it cannot be told.  For a JPEG with a RAW file next to it: of the
    RAW file, which is the one that cameras.load_linear reads."""
    try:
        from mf.exif import is_raw, raw_siblings
        path = path if is_raw(path) else next(iter(raw_siblings(path)), path)
        if is_raw(path):
            import rawpy
            with rawpy.imread(str(path)) as r:
                return r.sizes.height, r.sizes.width
        from PIL import Image
        with Image.open(path) as im:
            return im.height, im.width
    except Exception:
        return None


def lenses(a):
    """Step 2.  Every calibration frame finds its lens on its own (skygeom.find_lens) and is tested by the share of
    bright stars found (skygeom.proof); then one joint fit: distortion shared, focal length and centre per frame.
    All cameras are worked on at the same time; one thread per camera hands out its work.  They share two sets of worker processes:
    `read` for the RAW files (its number depends on the memory) and `ex` for the fits, so that a camera whose stars are known
    does not wait until the files of all others are read."""
    run = Path(a.output)
    out = cdir(run)
    log_ = Log(out / "job_lenses.log")
    src = Path(settings(run)["input"])
    ft = frames_table(run)
    V, _ = G.dense_stars()
    cand = chosen_candidates(run)
    groups = defaultdict(set)
    for c in cand:
        r = ft[c["file"]]
        groups[(r["model"], r["focal_mm"])].add(c["file"])
    log_(f"step 2: {len(cand)} meteors (M, U) in {sum(len(v) for v in groups.values())} frames, "
         f"{len(groups)} camera + focal length groups; dense star list {len(V)} stars")
    prev = json.loads((out / "lenses.json").read_text(encoding="utf-8")) if (out / "lenses.json").exists() else {}
    made, known, lock = time.strftime("%Y-%m-%d %H:%M:%S"), dict(prev.get("groups", {})), threading.Lock()
    only = [x.strip() for x in a.only.split(";") if x.strip()]
    todo = [(group_key(*mf), *mf, files) for mf, files in sorted(groups.items(), key=lambda kv: -len(kv[1]))]
    todo = [t for t in todo if not only or t[0] in only]
    order = list(dict.fromkeys([*known, *(t[0] for t in todo)]))                    # of the cameras in lenses.json

    def log(msg):
        with lock:
            log_(msg)

    def one(key, model, focal, files):
        g = _one_lens(a, key, model, focal, files, known.get(key), ft, src, read, ex, log)
        with lock:
            known[key] = g
            save_json(out / "lenses.json", dict(made=made, groups={k: known[k] for k in order if k in known}))
    sizes = [raw_size(src / min(files)) for *_, files in todo]
    with raw_pool(9 * max(1, len(todo)), [q or (6000, 9000) for q in sizes]) as read, \
            fit_pool() as ex, ThreadPoolExecutor(max(1, len(todo))) as th:
        same = defaultdict(list)                                # focal length "0" and none at all are one camera in the list: one after the other
        for t in todo:
            same[t[0]].append(t)
        for q in [th.submit(lambda ts: [one(*t) for t in ts], ts) for ts in same.values()]:
            q.result()
    save_json(out / "lenses.json", dict(made=made, groups={k: known[k] for k in order if k in known}))
    log("lenses done")


def _one_lens(a, key, model, focal, files, g, ft, src, read, ex, log):
    """The lens of one camera: its entry for lenses.json.  g: the entry from before, or None."""
    if g and g.get("ok") and not a.redo:
        share = g["fit"].get("stars_found")
        if share is None:                                       # fitted before the lenses were tested this way
            share = check_lens(g, src, read, ex)
        if share is None or share >= LENS_MIN:
            log(f"{key}: lens already fitted ({g['family']}, f {g['lens']['f']:.1f} px"
                + (f", {100 * share:.0f} % of the bright stars found" if share is not None else "") + "); kept")
            return g
        log(f"{key}: the lens from before is wrong: only {100 * share:.0f} % of the bright stars found; fitted again")
    t0 = time.time()
    rows = pick_calibration_frames(ft, model, focal, n=a.frames)
    hold = pick_holdouts(ft, model, focal, avoid={r["file"] for r in rows})
    if not rows:
        log(f"{key}: no frame with a dark sky; left out")
        return dict(ok=False, why="no dark frame", model=model, focal_mm=focal, frames_with_meteors=len(files))
    allrows = rows + hold
    st = list(read.map(_stars_job, [src / r["file"] for r in allrows]))
    bad = [(r["file"], e) for r, (_, _, e) in zip(allrows, st) if e]
    good = [(r, s) for r, s in zip(allrows, st) if not s[2] and r in rows]
    good_h = [(r, s) for r, s in zip(allrows, st) if not s[2] and r in hold]
    if not good:
        log(f"{key}: the pictures are not readable: {bad[:2]}")
        return dict(ok=False, why=f"RAW files not readable: {bad[:2]}", model=model, focal_mm=focal)
    sizes = [s[0] for _, s in good]
    shape = max(sizes, key=sizes.count)                           # (some cameras write RAW files of several sizes)
    good = [(r, s) for r, s in good if s[0] == shape]
    good_h = [(r, s) for r, s in good_h if s[0] == shape]
    usable = lambda b: b["ok"] and G.proof_score(b["proof"]) >= LENS_MIN
    for k, (sw, fo, families, why) in enumerate(lens_attempts([src / r["file"] for r, _ in good[:2]], model, focal)):
        log(f"{key}: lens search {k + 1}: sensor {sw:.1f} mm wide, {f'{float(fo):g} mm' if fo else 'any focal length'}"
            + (f", {' or '.join(families)}" if families else "") + f" ({why})")
        again = find_lenses(ex, [s[1]["P"] for _, s in good], shape, model, fo, sw, families)
        found = again if not k else [max(x, key=lambda b: G.proof_score(b["proof"]) if b.get("proof") else -1) for x in zip(found, again)]
        if any(map(usable, found)):
            break
    name = lambda r: file_name(r["file"])
    blind_rep = [dict(frame=r["file"], votes=b["blind"]["votes"], runner_up=b["blind"]["runner_up"], family=b.get("family"),
                      f_px=float(b["lens"].p[0]) if b.get("lens") else None, proof=b.get("proof"), ok=b["ok"])
                 for (r, s), b in zip(good, found)]
    log(f"{key}: each frame alone " + ", ".join(f"{name(d['frame'] and dict(file=d['frame']))} {d['family']} {d['f_px'] or 0:.0f}px "
                                                 f"stars found {100 * (d['proof'] or {}).get('sky', 0):.0f} %" for d in blind_rep))
    accepted = [(r, s, b) for (r, s), b in zip(good, found) if usable(b)]
    if not accepted:
        log(f"{key}: no frame solved; meteors of this group cannot be placed")
        return dict(ok=False, why="no frame could be solved from its stars", model=model, focal_mm=focal, blind=blind_rep, frames_with_meteors=len(files))
    fams = [b["family"] for _, _, b in accepted]
    fam = max(set(fams), key=fams.count)
    fit_set = [x for x in accepted if x[2]["family"] == fam]
    # the frame with the most bright stars found starts the joint fit
    top = max(fit_set, key=lambda x: G.proof_score(x[2]["proof"]))[2]["lens"]
    frames = [dict(P=s[1]["P"], K=b["K"], lens=b["lens"]) for _, s, b in fit_set]
    r0, s0, _ = fit_set[0]
    pmap = ex.submit(_preview_map_job, (src / r0["file"], s0[1]["P"], shape))           # preview -> RAW map, on the best frame
    shared, own, Ks, pairs, resid, proofs = ex.submit(_fit_group_job, (frames, shape, fam, top.p[3:])).result()
    lens = G.Lens(fam, np.r_[np.median([L.p[:3] for L in own], 0), shared])
    rr = G.robust_rms(np.vstack(resid))
    per = [dict(frame=r["file"], stars=int(len(m)), rms_px=G.robust_rms(e)[0], f_px=float(L.p[0]), cx=float(L.p[1]), cy=float(L.p[2]), proof=pf)
           for (r, _, b), (m, _), e, L, pf in zip(fit_set, pairs, resid, own, proofs)]
    share = float(np.median([G.proof_score(pf) for pf in proofs]))
    # hold-out frames: the lens given, only rotation, focal length and centre of the frame are fitted
    hs = list(ex.map(_holdout_job, [(s[1]["P"], shape, lens.to_dict()) for _, s in good_h]))
    hos = [dict(frame=r["file"], **{k: h.get(k) for k in ("ok", "stars", "rms_px", "outliers", "proof", "f_px")}) for (r, _), h in zip(good_h, hs)]
    ho = next((h for h in hos if h["ok"]), hos[0] if hos else None)
    if share < LENS_MIN:
        log(f"{key}: lens refused: only {100 * share:.0f} % of the bright stars found")
        return dict(ok=False, why=f"only {100 * share:.0f} % of the bright stars found with the fitted lens", model=model,
                    focal_mm=focal, blind=blind_rep, frames_with_meteors=len(files))
    pm = pmap.result()
    f_mm = lens.p[0] * sw / shape[1]
    th_c = np.arctan2(np.hypot(shape[1], shape[0]) / 2, lens.p[0]) if fam == "rectilinear" else None
    g = dict(ok=True, rev=time.strftime("%Y-%m-%d %H:%M:%S"), model=model, focal_mm=focal, family=fam, lens=lens.to_dict(), raw_shape=list(shape),
             f_mm_estimated=float(f_mm), sensor_width_mm_assumed=sw,
             fov_diagonal_deg=float(2 * np.degrees(th_c)) if th_c is not None else None,
             fit=dict(frames=per, pairs=int(sum(len(m) for m, _ in pairs)), rms_px=rr[0], outliers=rr[1], stars_found=share),
             holdout=ho, holdouts=hos, blind=blind_rep, preview_map=pm, frames_with_meteors=len(files),
             unreadable=bad, minutes=round((time.time() - t0) / 60, 2))
    log(f"{key}: {fam}, f = {lens.p[0]:.1f} px ({f_mm:.1f} mm on a {sw} mm wide sensor), "
        f"{g['fit']['pairs']} star pairs in {len(per)} frames, rms {rr[0]:.2f} px, {100 * share:.0f} % of the bright stars found "
        f"(f of the frames {min(L.p[0] for L in own):.1f}-{max(L.p[0] for L in own):.1f} px); hold-out "
        + ("none" if not hos else ", ".join(f"{name(dict(file=h['frame']))} {'solved' if h['ok'] else 'NOT solved'} {h['stars'] or 0} stars rms "
                                            f"{h['rms_px'] or float('nan'):.2f} px, {100 * (h['proof'] or {}).get('sky', 0):.0f} %" for h in hos)) + "; preview map "
        f"{'failed' if not pm or 'error' in pm else f'{pm['pairs']} pairs rms {pm['rms_px']:.2f} px'}")
    if share < LENS_GOOD:
        log(f"{key}: less than {100 * LENS_GOOD:.0f} % found: cloud in the frames, or the lens is a little off near the edges")
    return g


# ------------------------------------------------------------------- measure: frames and meteors (step 4)
def work_to_preview(c, p, size_p, searched=None):
    """Finder coordinates -> pixels of the camera's preview.  The finder's meteors.csv gives positions in the
    preview it searched: the embedded JPEG itself, or that JPEG resized to a 2600-px long side when it is between
    2600 and 4000 px (mf.exif.preview_size; the Olympus 3200 x 2400).  Pixel centres: x_p = s (x + 0.5) - 0.5."""
    from mf.exif import preview_size
    pw, ph = searched or preview_size(*size_p)
    s = np.array([size_p[0] / pw, size_p[1] / ph])
    mine = float(c.get("work_w") or 0) * float(c.get("scale") or 1)           # this frame was searched at another size (a JPEG of
    if mine and abs(mine / pw - 1) > 0.02:                                    # another size, among RAW files of the same camera)
        s = s * (pw / mine)
    return s * (np.asarray(p, float) + 0.5) - 0.5


def join_pieces(segs):
    """Pieces of one streak in one frame (same line) -> one streak; returns lists of indices."""
    import overlay_meteors as om
    groups = []
    for k, sg in enumerate(segs):
        for g in groups:
            if any(om.same_line(sg, segs[j], ang=6.0, dist=8.0) for j in g):
                g.append(k)
                break
        else:
            groups.append([k])
    return groups


def photometric_factor(lens, K, V, L, st, shape, t_exp):
    """k = median over unsaturated stars of F / (t_exp L): this frame's RAW units per unit of the reference list.
    A meteor's light M in this frame is M / k in reference units (a meteor is shorter than the exposure)."""
    q, ok = G.visible(lens, K, V, shape)
    q = np.where(ok[:, None], q, np.nan)
    m, i = G.mutual_match(q, st["P"], 2.5)
    if len(m) < 10:
        return float("nan"), int(len(m))
    r = st["flux"][i] / (t_exp * L[m])
    sel = (st["snr"][i] > 15) & (np.arange(len(i)) >= 0)
    k = np.argsort(st["flux"][i])
    lo, hi = int(0.2 * len(k)), int(0.9 * len(k))                   # drop the faintest and the brightest (clipped)
    use = np.zeros(len(i), bool)
    use[k[lo:hi]] = True
    use &= sel
    if use.sum() < 8:
        use = np.ones(len(i), bool)
    return float(np.median(r[use])), int(use.sum())


ENDS_RULE = 2       # 1: a meteor is followed to the ends of its light (version 1.3.1); 2: and its faint tails are kept (1.3.2); frames measured before are measured again
FRAME_RULE = 2      # 2: frames are tested by the share of bright stars found (2026-12-21); a frame refused by older rules is tried again


def lens_of_frame(fr, groups):
    """Lens of a measured frame: its own (rule 2), or the group's for frames measured before; None when the group's
    lens has been fitted again since this frame was measured (its directions belong to the old lens)."""
    g = groups[fr["group"]]
    if fr.get("lens_rev") != g.get("rev"):
        return None
    return fr.get("lens") or g["lens"]


def _measure_frame(job):
    """One meteor frame: RAW -> stars -> rotation K -> each meteor's track, sky path and light."""
    import meteor as met
    import overlay_meteors as om
    file, path, cands, grp, t_exp, iso, cut_dir = job
    out = dict(file=file, ok=False, meteors=[])
    try:
        lens = G.Lens.from_dict(grp["lens"])
        V, L = G.dense_stars()
        lin, out["source"] = CAM.load_linear(path)
        shape = lin.shape[:2]
        if list(shape) != list(grp.get("raw_shape") or shape):
            out["why"] = f"picture size {shape[1]} x {shape[0]}, but the lens of this camera was found at {grp['raw_shape'][1]} x {grp['raw_shape'][0]}"
            return out
        st = G.raw_stars(lin)
        lens, K, rep = G.solve_frame(st["P"], shape, lens, V)                # the frame's own focal length and centre
        out.update(solve=rep, stars_found=int(len(st["P"])), rule=FRAME_RULE, lens_rev=grp.get("rev"), lens=lens.to_dict())
        if K is None or not rep.get("ok"):
            out["why"] = "frame not solved from its stars"
            return out
        out["K"] = K.tolist()
        kph, nph = photometric_factor(lens, K, V, L, st, shape, t_exp)
        out.update(phot_k=kph, phot_stars=nph, ok=True)
        pm = grp["preview_map"]
        size_p = pm["preview_size"]
        segs = [np.array([[float(c["x0"]), float(c["y0"])], [float(c["x1"]), float(c["y1"])]]) for c in cands]
        met.UNIT = float(lens.p[0])                                     # one strip unit = about one px
        for g in join_pieces(segs):
            pts = np.vstack([segs[k] for k in g])
            pr = apply_preview_map(pm, work_to_preview(cands[g[0]], pts, size_p, pm.get("searched_size")), size_p)
            # the two points farthest apart are the ends of the joined streak
            dd = np.linalg.norm(pr[:, None] - pr[None], axis=-1)
            a_, b_ = np.unravel_index(dd.argmax(), dd.shape)
            a, b = pr[a_], pr[b_]
            m = dict(keys=[cands[k]["key"] for k in g], ids=[cands[k]["id"] for k in g],
                     verdicts=[cands[k]["verdict"] for k in g], raw_ends_finder=[a.tolist(), b.tolist()])
            try:
                u = (b - a) / max(np.linalg.norm(b - a), 1e-9)
                seed = np.array([om.along_inside(a, -u, shape, ext=60), om.along_inside(b, u, shape, ext=60)])
                try:
                    seed2, shift, sc = coarse_align(lin, lens, seed)
                    if np.isfinite(seed2).all():
                        a, b = [om.along_inside(q, 0 * u, shape, ext=0) for q in
                                coarse_align_ends(lens, seed, seed2, a, b)]
                        seed = seed2
                except Exception as err:
                    shift, sc = None, repr(err)
                try:
                    track, gc = refine_track(lin, lens, seed)
                    gc["refined"] = True
                except Exception as err:
                    track, gc = met.Track.through(*lens.unproject(seed)), dict(refined=False, why=repr(err))
                gc.update(coarse_shift_units=shift, coarse_score=sc)
                sa_, _ = track.coordinates(lens.unproject(np.array([a, b])))
                fl = float(abs(sa_[1] - sa_[0]))
                # the streak may reach up to 40 units beyond the finder's ends (faint ends on the reduced preview)
                lim = max(-10.0, float(sa_.min()) - 40), min(track.s_end + 10, float(sa_.max()) + 40)
                ex = extract_streak(lin, lens, track, lim)
                info = ex["info"]
                if info["end_s"] - info["start_s"] < 0.5 * fl:          # faint: the ends found by the finder
                    ex = extract_streak(lin, lens, track, None, force=(float(sa_.min()), float(sa_.max())))
                    info = ex["info"]
                    info["ends_from_finder"] = True
                else:                                                   # light up to the limit: the finder found only a piece of the trail
                    far = follow(lin, lens, track, info["start_s"], info["end_s"], (info["start_s"] < lim[0] + 2, info["end_s"] > lim[1] - 2))
                    if far:
                        track, more, dev = far
                        ex = extract_streak(lin, lens, track, None, force=(0.0, track.s_end))
                        info = ex["info"]
                        info["followed_px"], info["followed_rms_px"] = more, dev
                    tails = faint_tails(lin, lens, track, info["start_s"], info["end_s"])
                    if max(tails) > 0:
                        bright, d = info, track.direction(np.array([info["start_s"] - tails[0], info["end_s"] + tails[1]]))
                        e = track.direction(np.array([info["start_s"], info["end_s"]]))
                        track = met.Track.through(d[0], d[1])
                        ex = extract_streak(lin, lens, track, None, force=(0.0, track.s_end))
                        info = ex["info"]
                        info.update(tails_px=tails, snr_mean=bright["snr_mean"],             # S/N of the bright part: the tails do not make a meteor a faint one
                                    followed_px=[round(m + a, 1) for m, a in zip(bright.get("followed_px", (0, 0)), tails)],
                                    bright=dict(light_rgb=bright["total_linear_light_rgb"], arc_deg=float(np.degrees(np.arccos(np.clip(e[0] @ e[-1], -1, 1))))))
                        if "followed_rms_px" in bright:
                            info["followed_rms_px"] = bright["followed_rms_px"]
                sv = np.linspace(info["start_s"], info["end_s"], 50)
                path_px = lens.project(track.direction(sv))
                sky = track.direction(sv) @ K                            # J2000 rows
                light = np.array(info["total_linear_light_rgb"])
                Hs, Ws = shape
                e2 = path_px[[0, -1]]
                cut = Path(cut_dir) / f"cut_{verdicts_hash(m['keys'])}.npz"
                more = info.get("followed_px")                           # core: the part known before following, as shares of the length
                part = dict(core=np.array([more[0], track.s_end - more[1]]) / track.s_end) if more else {}
                if info.get("tails_px"):                                 # bright: the part between the faint tails, as shares of the length
                    part["bright"] = np.array([info["tails_px"][0], track.s_end - info["tails_px"][1]]) / track.s_end
                np.savez_compressed(cut, signal=ex["signal"].astype(np.float32), x0=ex["x0"], y0=ex["y0"],
                                    window=ex["window"].astype(np.float16), path=path_px, sky=sky,
                                    noise=info["noise_linear"], **part)
                cut_thumb(lin, ex, Path(cut_dir) / f"thumb_{verdicts_hash(m['keys'])}.jpg")
                m.update(ok=True, great_circle=gc, extraction=info, path_raw=path_px[::7].round(1).tolist(),
                         sky=sky.tolist(), arc_deg=float(np.degrees(np.arccos(np.clip(sky[0] @ sky[-1], -1, 1)))),
                         length_px=float(np.linalg.norm(np.diff(path_px, axis=0), axis=1).sum()),
                         light_raw_rgb=light.tolist(),
                         light_ref=float(light.sum() / kph) if np.isfinite(kph) and kph > 0 else None,
                         cut_by_frame_edge=bool(((e2 < 20) | (e2 > [Ws - 21, Hs - 21])).any()),
                         cut_file=cut.name)
            except Exception as err:
                m.update(ok=False, why=repr(err))
            out["meteors"].append(m)
        out.update(meteors=one_trail_once(out["meteors"], lens, cut_dir), ends=ENDS_RULE)
    except Exception as err:
        out.update(ok=False, why=repr(err), trace=traceback.format_exc()[-800:])
    return out


def stretch(x, lo, hi):
    return np.clip((x - lo) / max(hi - lo, 1e-12), 0, 1) ** 0.5


def cut_thumb(lin, ex, path, side=420):
    """Check picture: the RAW crop around the streak | the cut-out signal (same stretch), as JPEG."""
    from PIL import Image
    sg = ex["signal"]
    h, w = sg.shape[:2]
    crop = lin.part(slice(ex["y0"], ex["y0"] + h), slice(ex["x0"], ex["x0"] + w))
    lo = np.percentile(crop @ G.LUM, 20)
    hi = max(np.percentile(sg @ G.LUM, 99.5), lo + 1e-6) + lo
    a = stretch(crop, lo, hi)
    b = stretch(sg + lo, lo, hi)
    im = np.concatenate([a, np.ones((h, max(2, w // 100), 3)), b], 1)
    k = side / max(im.shape[:2])
    pic = Image.fromarray((np.clip(im, 0, 1) * 255).astype(np.uint8))
    if k < 1:
        pic = pic.resize((max(1, int(pic.width * k)), max(1, int(pic.height * k))), Image.LANCZOS)
    pic.save(path, quality=88)


def sample_strip(lin, lens, track, s, t):
    """meteor.sample_strip for a skygeom.Light: only the box around the strip is turned into float32.  The box starts at whole
    pixels, so the interpolation has the same bits."""
    from scipy import ndimage as ndi
    S, T = np.meshgrid(s, t, indexing="ij")
    p = lens.project(track.direction(S, T))
    pic, x0, y0 = lin.window(p, 64)
    at = [p[..., 1] - y0, p[..., 0] - x0]
    return np.stack([ndi.map_coordinates(pic[..., k], at, order=1, cval=np.nan) for k in range(3)], -1)


def wing_medians(wing, reach=25, least=200):
    """Median of each colour over the wing pixels (rows, across, 3) of the rows a - reach ... a + reach that lie inside the picture; NaN
    where these are not more than `least`.  np.nanmedian row by row, with one sort for the three colours: 10 times faster."""
    n = len(wing)
    inside = np.r_[0, np.cumsum(np.isfinite(wing[..., 0]).sum(1))]          # (outside the picture all three colours are NaN)
    lo, hi = np.maximum(np.arange(n) - reach, 0), np.minimum(np.arange(n) + reach + 1, n)
    cnt = inside[hi] - inside[lo]
    w, out = np.ascontiguousarray(wing.transpose(2, 0, 1)), np.full((n, 3), np.nan)
    for a in np.nonzero(cnt > least)[0]:
        q, m = np.sort(w[:, lo[a]:hi[a]].reshape(3, -1), axis=1), cnt[a] // 2                           # NaN come last
        out[a] = q[:, m] if cnt[a] % 2 else (q[:, m - 1] + q[:, m]) / 2
    return out


def streak_model(sig, reach=10):
    """Running median of the strip along the streak over 2 reach + 1 rows; rows that touch the picture's edge are left out, and
    where fewer than 5 remain the row before is repeated.  All rows with a full window at once, the others one by one."""
    n, whole = 2 * reach + 1, np.isfinite(sig).all((1, 2))
    model, full = np.empty_like(sig), np.zeros(len(sig), bool)
    if len(sig) >= n:
        full[reach:len(sig) - reach] = np.lib.stride_tricks.sliding_window_view(whole, n).all(1)
        win = np.lib.stride_tricks.sliding_window_view(sig, n, axis=0)
        for k in np.array_split(np.nonzero(full)[0], max(1, full.sum() // 64)):
            model[k] = np.partition(win[k - reach], reach, axis=-1)[..., reach]
    for a in np.nonzero(~full)[0]:
        q = slice(max(0, a - reach), a + reach + 1)
        model[a] = np.median(sig[q][whole[q]], 0) if whole[q].sum() > 4 else (model[a - 1] if a else 0)
    return model


CUT_WHOLE = 4e6             # px; a larger cut-out is made in tiles of CUT_TILE px (the same pixels, less memory)
CUT_TILE = 512
FOLLOW_BOX = 9e6            # px; a trail is not followed further when the box around it gets larger (memory of the later steps)


def strip_light(lin, lens, track, s, t):
    """The strip along the track at the positions s (along) and t (across): its background (len(s), 3), the noise of one sample, the smooth
    trail without stars, and which rows have their middle inside the picture."""
    import meteor as met
    from scipy import ndimage as ndi
    strip = sample_strip(lin, lens, track, s, t)
    bg = wing_medians(strip[:, np.abs(t) > 8])
    good = np.isfinite(bg[:, 0])
    if good.sum() < 5:
        raise ValueError("streak outside the picture")
    bg = np.stack([np.interp(s, s[good], bg[good, k]) for k in range(3)], -1)
    bg = ndi.gaussian_filter1d(bg, 10, axis=0)
    sig = strip - bg[:, None]
    noise = 1.4826 * np.nanmedian(np.abs((sig @ met.LUM)[:, np.abs(t) > 8]))
    return bg, noise, streak_model(sig), np.isfinite(strip[:, np.abs(t) < 6, 0]).all(1)


def on_and_off(tot, t):
    """Light on the line (|t| < 2.5), averaged over 24 units along it, and the same beside the line at four places."""
    from scipy import ndimage as ndi
    on = ndi.uniform_filter1d(tot[:, np.abs(t) < 2.5].mean(1), 24)
    off = np.stack([ndi.uniform_filter1d(tot[:, np.abs(t - c) < 2.5].mean(1), 24) for c in (-16, -11, 11, 16)], -1)
    return on, off


def follow(lin, lens, track, s0, s1, go):
    """The finder often finds only a piece of a long trail.  From the visible part s0 ... s1 of the track the trail is followed on the sides
    named in go = (start, end), as long as its light passes the same test as in extract_streak: on the line more than 3 times the scatter
    beside it, without a gap.  Each round looks as far ahead as the trail is long (120-800 units); then the great circle is fitted again to
    the longer trail, so that a small error of the short piece's direction does not grow with the length.
    Returns (track from end to end, units added at the start and at the end, scatter of the light about it), or None when nothing is added."""
    import meteor as met
    h, w = lin.shape[:2]
    t = np.arange(-20, 20.25, 0.5)
    d, go, more, dev = track.direction(np.array([s0, s1])), list(go), [0.0, 0.0], None
    for _ in range(60):
        if not any(go):
            break
        tr = met.Track.through(d[0], d[1])
        L, reach = tr.s_end, float(np.clip(tr.s_end, 120, 800))
        s = np.arange(-reach - 60 if go[0] else -60.0, L + (reach + 60 if go[1] else 60))
        try:
            _, _, model, there = strip_light(lin, lens, tr, s, t)
        except ValueError:
            break
        tot = np.nan_to_num(model @ met.LUM)
        on, off = on_and_off(tot, t)
        dark = np.nonzero(~((on > 3 * max(off[there].std(), 1e-9)) & there))[0]
        new = [0.0, L]
        if go[0]:                                                  # from 30 units inside the end outwards to the first dark place
            q = dark[s[dark] < min(30, L / 2)]
            new[0] = min(0.0, max(s[q.max() + 1] if len(q) else s[0], -reach))
        if go[1]:
            q = dark[s[dark] > L - min(30, L / 2)]
            new[1] = max(L, min(s[q.min() - 1] if len(q) else s[-1], L + reach))
        add = -new[0], new[1] - L
        go = [g and a > reach - 2 for g, a in zip(go, add)]        # light as far as this round looked: look further
        if max(add) < 1:
            break
        e = tr.direction(np.array(new))
        p = lens.project(e)
        if not np.isfinite(p).all() or np.prod(np.abs(p[1] - p[0]) + 60) > FOLLOW_BOX:
            break
        try:
            fit, rep = refine_track(lin, lens, p)
            if rep["rms_about_great_circle_px"] > 1.5:             # the light found is not one straight trail
                break
            e, dev = fit.direction(np.array([0.0, fit.s_end])), rep["rms_about_great_circle_px"]
        except ValueError:                                         # too faint for the fit: the line stays, one look is enough
            go = [False, False]
        d, more = e, [m + a for m, a in zip(more, add)]
    if max(more) < 1:
        return None
    return met.Track.through(d[0], d[1]), [round(float(m), 1) for m in more], dev


TAIL_FAR = 300              # units; a faint tail is looked for at most this far beyond the end, and not farther than the meteor is long
TAIL_WINDOWS = (40, 80, 120)
TAIL_LIMIT = 3.5


def faint_tails(lin, lens, track, s0, s1):
    """The light of a meteor often fades slowly.  Averaged over 24 units it drops below the limit of extract_streak long before it ends.  The
    scatter of a longer average is smaller, so it can prove fainter light: beyond each end of the visible part s0 ... s1 the light on the line
    is taken over windows of 40, 80 and 120 units (median) and compared with the same windows on 24 lines beside it, 10 to 65 units away.
    The tail goes on as long as one of them passes TAIL_LIMIT times their scatter.  It ends where 'light before, dark after' fits best.
    At last it must pass the same limit over its whole length against the 24 lines at the same place (a diffuse patch of light does not), and
    be as long as the shortest window (a shorter one is not proven).
    Tests: docs/version_1_3_2.md.  Returns the units to add at the start and at the end."""
    import meteor as met
    t, out = np.arange(-68, 68.5, 1.0), []
    lines = np.r_[np.arange(-65, -9, 5), np.arange(10, 66, 5)]
    cap = min(TAIL_FAR, max(s1 - s0, 40.0))
    n = int(cap + TAIL_WINDOWS[-1])
    windows = lambda p, W: np.median(np.lib.stride_tricks.sliding_window_view(p, W, axis=0)[::10], -1)
    for end, way in ((s0, -1), (s1, 1)):
        out.append(0.0)
        s = end + way * np.arange(1, n + 1.0)                                    # outwards from the end
        try:
            _, _, model, there = strip_light(lin, lens, track, np.sort(s), t)
        except ValueError:                                                       # outside the picture
            continue
        tot, there = np.nan_to_num(model @ met.LUM)[::way], there[::way]
        tot = tot[:n if there.all() else int(np.argmin(there))]                  # up to the picture's edge
        y, off = tot[:, np.abs(t) < 2.5].mean(1), np.stack([tot[:, np.abs(t - c) < 2.5].mean(1) for c in lines], 1)
        light = {}
        for W in TAIL_WINDOWS:
            if len(tot) >= W + 10:
                o = windows(off, W)
                a, b, m = *np.percentile(o, [2.5, 97.5]), np.median(o)
                light[W] = windows(y[:, None], W)[:, 0] - m > TAIL_LIMIT * max(1.4826 * np.median(np.abs(o - m)), (b - a) / 3.92, 1e-12)
        i = far = 0
        while i * 10 < cap and (W := next((W for W in light if i < len(light[W]) and light[W][i]), 0)):
            first, i, far = i * 10 + W // 2, i + 1, max(far, i * 10 + W)
        if i:
            z = y - np.median(off)
            level = np.median(z[:first])
            e = int(min(np.argmax(np.cumsum(np.minimum(z, 3 * level) - level / 2)[:far]) + 1, cap))
            o = np.median(off[:e], 0)                                            # over its whole length brighter than the lines right beside it?
            a, b, m = *np.percentile(o, [10, 90]), np.median(o)
            if e >= TAIL_WINDOWS[0] and np.median(y[:e]) - m > TAIL_LIMIT * max(1.4826 * np.median(np.abs(o - m)), (b - a) / 2.563, 1e-12):
                out[-1] = float(e)
    p = lens.project(track.direction(np.array([s0 - out[0], s1 + out[1]])))
    return out if np.isfinite(p).all() and np.prod(np.abs(p[1] - p[0]) + 60) <= FOLLOW_BOX else [0.0, 0.0]


def one_trail_once(ms, lens, cut_dir):
    """Two marked pieces of one trail that join_pieces did not see as one: when one of them was followed over the other, they are one meteor.
    The longer one stays and takes the names of the other; else its light would be counted twice."""
    import meteor as met
    ms = list(ms)
    long = sorted((m for m in ms if m.get("ok") and m["extraction"].get("followed_px")), key=lambda m: -m["length_px"])
    for m in long:
        if not any(m is x for x in ms):
            continue
        P = np.array(m["path_raw"])
        tr = met.Track.through(*lens.unproject(P[[0, -1]]))
        for o in [x for x in ms if x is not m and x.get("ok") and x["length_px"] <= m["length_px"]]:
            s, t = tr.coordinates(lens.unproject(np.array(o["path_raw"])))
            if (np.abs(t) < 6).all() and ((s > -20) & (s < tr.s_end + 40)).mean() > 0.7:
                ms = [x for x in ms if x is not o]
                for kind in ("cut_%s.npz", "thumb_%s.jpg"):
                    (Path(cut_dir) / (kind % verdicts_hash(o["keys"]))).unlink(missing_ok=True)
                old = verdicts_hash(m["keys"])
                for k in ("keys", "ids", "verdicts"):
                    m[k] = m[k] + o[k]
                for kind in ("cut_%s.npz", "thumb_%s.jpg"):
                    (Path(cut_dir) / (kind % old)).replace(Path(cut_dir) / (kind % verdicts_hash(m["keys"])))
                m["cut_file"] = f"cut_{verdicts_hash(m['keys'])}.npz"
    return ms


def extract_streak(lin, lens, track, s_lim, force=None, core=3.0, edge=5.0):
    """Copy of overlay_meteors.extract_inside (Part C) with two changes:
      - the visible part found by the light test is kept within s_lim (the seed line plus 10 units), so stars or
        noise beyond the streak's line are not taken in;
      - force = (s0, s1) skips the light test (faint streaks: the ends come from the finder).
    signal = (picture - local background) * across-track window * ramps at both ends; stars on the streak are
    replaced by the running median of the streak along its own direction.  Linear units of the RAW picture."""
    import meteor as met
    from scipy import ndimage as ndi
    LUM = met.LUM
    h, w = lin.shape[:2]                                       # lin: skygeom.Light
    lo = min(-60.0, (force or (0, 0))[0] - 30)
    hi = max(track.s_end + 60, (force or (0, 0))[1] + 30)
    s = np.arange(lo, hi)
    t = np.arange(-20, 20.25, 0.5)
    bg, noise, model, _ = strip_light(lin, lens, track, s, t)
    tot = np.nan_to_num(model @ LUM)
    if force is None:
        on, off = on_and_off(tot, t)
        visible = (on > 3 * max(off.std(), 1e-9)) & (s >= s_lim[0]) & (s <= s_lim[1])
        mid = 0.5 * (s_lim[0] + s_lim[1])
        a0 = np.nonzero(~visible & (s < mid))[0]
        a1 = np.nonzero(~visible & (s > mid))[0]
        s0 = s[a0.max() + 1] if len(a0) else s[0]
        s1 = s[a1.min() - 1] if len(a1) else s[-1]
    else:
        s0, s1 = force
    sv = np.linspace(s0 - 22, s1 + 22, 60)
    p = lens.project(track.direction(sv[:, None], np.array([-edge - 3, edge + 3])[None, :]))
    p = p[np.isfinite(p).all(-1)]
    x0, x1 = int(max(np.floor(p[:, 0].min()) - 2, 0)), int(min(np.ceil(p[:, 0].max()) + 2, w - 1))
    y0, y1 = int(max(np.floor(p[:, 1].min()) - 2, 0)), int(min(np.ceil(p[:, 1].max()) + 2, h - 1))

    def box(ya, yb, xa, xb):
        """The cut-out for the pixels [xa, xb) x [ya, yb): signal, window, and the counts of its pixels."""
        yy, xx = np.mgrid[ya:yb, xa:xb]
        S, T = track.coordinates(lens.unproject(np.stack([xx, yy], -1).astype(float)))
        at = [np.clip(S - s[0], 0, len(s) - 1), np.clip((T - t[0]) / 0.5, 0, len(t) - 1)]
        M = np.stack([ndi.map_coordinates(model[..., k], at, order=1) for k in range(3)], -1)
        B = np.stack([np.interp(S, s, bg[:, k]) for k in range(3)], -1)
        pic = lin.part(slice(ya, yb), slice(xa, xb))
        raw = pic - B
        res = ndi.gaussian_filter((raw - M) @ LUM, 0.8)
        star = (res > np.maximum(9 * 0.45 * noise, 0.50 * (M @ LUM))) & (np.abs(T) < 12)
        star = ndi.binary_dilation(ndi.binary_opening(star, np.ones((2, 2))), iterations=2)
        clean = np.where(star[..., None], M, raw)
        across = np.where(np.abs(T) < core, 1.0, 0.5 + 0.5 * np.cos(np.pi * np.clip((np.abs(T) - core) / (edge - core), 0, 1)))
        ramp = np.clip((S - (s0 - 10)) / 20, 0, 1) * np.clip((s1 + 10 - S) / 20, 0, 1)
        window = across * ramp
        use = window > 0.5
        return (clean * window[..., None]).astype(np.float32), window, use, star & use, (pic > 0.995).any(-1) & use & ~star

    if (y1 + 1 - y0) * (x1 + 1 - x0) <= CUT_WHOLE:
        signal, window, use, starry, clipped = box(y0, y1 + 1, x0, x1 + 1)
    else:                                                      # a very long meteor: tile by tile, and only the tiles near it
        signal, window = np.zeros((y1 + 1 - y0, x1 + 1 - x0, 3), np.float32), np.zeros((y1 + 1 - y0, x1 + 1 - x0), np.float32)
        use, starry, clipped = (np.zeros(window.shape, bool) for _ in range(3))
        line = lens.project(track.direction(np.arange(s0 - 22, s1 + 23, 4.0)))
        for ya in range(y0, y1 + 1, CUT_TILE):
            for xa in range(x0, x1 + 1, CUT_TILE):
                yb, xb = min(ya + CUT_TILE, y1 + 1), min(xa + CUT_TILE, x1 + 1)
                if not ((line[:, 0] > xa - 24) & (line[:, 0] < xb + 24) & (line[:, 1] > ya - 24) & (line[:, 1] < yb + 24)).any():
                    continue
                ma, na, mb, nb = max(ya - 12, y0), max(xa - 12, x0), min(yb + 12, y1 + 1), min(xb + 12, x1 + 1)       # wider than the star test reaches
                inner = slice(ya - ma, yb - ma), slice(xa - na, xb - na)
                for full, part in zip((signal, window, use, starry, clipped), box(ma, mb, na, nb)):
                    full[ya - y0:yb - y0, xa - x0:xb - x0] = part[inner]
    seg = (s >= s0) & (s <= s1)
    prof = np.median(tot[seg], 0) if seg.sum() > 5 else np.full(len(t), np.nan)
    hm = np.nonzero(prof > np.nanmax(prof) / 2)[0] if np.isfinite(prof).any() else []
    info = dict(start_s=float(s0), end_s=float(s1), track_s_end=float(track.s_end), noise_linear=float(noise),
                width_fwhm_px=float((hm[-1] - hm[0] + 1) * 0.5) if len(hm) else float("nan"),
                pixels_in_layer=int(use.sum()), pixels_replaced_at_stars=int(starry.sum()),
                clipped_pixels=int(clipped.sum()),
                total_linear_light_rgb=[float(v) for v in signal.sum((0, 1), dtype=np.float64)],
                snr_mean=float(np.mean(tot[seg][:, np.abs(t) < 2]) / max(noise, 1e-12)) if seg.sum() else float("nan"))
    return dict(signal=signal, x0=x0, y0=y0, window=window, info=info)


def coarse_align_ends(lens, seed, seed2, a, b):
    """The finder's two ends moved with the line: same fraction along the old and the new seed line."""
    out = []
    for p in (a, b):
        L = np.linalg.norm(seed[1] - seed[0])
        f = np.clip((p - seed[0]) @ (seed[1] - seed[0]) / max(L * L, 1e-9), 0, 1)
        out.append(seed2[0] + f * (seed2[1] - seed2[0]))
    return out


def coarse_align(lin, lens, seed, half=30.0, step=1.0):
    """Move the finder's line onto the streak in the RAW picture before the fine fit.

    The finder measured the line on a preview reduced up to 4 times, so its ends can be off by several RAW pixels.
    Every straight line in strip coordinates t(s) = t0 + (t1 - t0) s / s_end with t0, t1 in [-half, half] units is
    scored by the mean of the background-free strip along it (stars clipped at 4 sigma); the best line wins.
    Returns the new seed points (RAW px) and the shifts (t0, t1)."""
    import meteor as met
    from scipy import ndimage as ndi
    d1, d2 = lens.unproject(np.array(seed, float))
    track = met.Track.through(d1, d2)
    s = np.arange(0, track.s_end, 1.0)
    t = np.arange(-half - 8, half + 8.25, 0.5)
    v = sample_strip(lin, lens, track, s, t) @ met.LUM
    v = v - np.nanmedian(v, 1, keepdims=True)
    noise = 1.4826 * np.nanmedian(np.abs(v))
    v = ndi.gaussian_filter1d(np.clip(np.nan_to_num(v), -3 * noise, 4 * noise), 2, axis=1)
    offs = np.arange(-half, half + step / 2, step)
    T0, T1 = [x.ravel() for x in np.meshgrid(offs, offs, indexing="ij")]
    u = s / max(track.s_end, 1)
    score = np.empty(len(T0))
    row = np.arange(len(s)) * len(t)
    v0, v1 = v.ravel(), np.append(v.ravel()[1:], 0.0)
    for k in range(0, len(T0), 100):                          # interpolation in t only: s lies on the rows (as ndi.map_coordinates, order 1)
        at = (T0[k:k + 100, None] + (T1 - T0)[k:k + 100, None] * u[None] - t[0]) / 0.5
        i = at.astype(np.intp)
        w0 = 1.0 - (at - i)
        i += row
        score[k:k + 100] = (v0.take(i) * w0 + v1.take(i) * (1.0 - w0)).mean(1)
    b = int(score.argmax())
    new = lens.project(track.direction(np.array([0, track.s_end]), np.array([T0[b], T1[b]])))
    return new, (float(T0[b]), float(T1[b])), float(score[b] / max(noise, 1e-12))


def refine_track(lin, lens, seed, block=16, snr_min=5.0):
    """Copy of meteor.refine_track (Part A) for RAW data: the threshold is lowered from S/N 12 to 5 per block and
    the blocks are longer (16 instead of 12 units), because the RAW data has no in-camera noise reduction.
    Moves the two seed points onto the streak: centre of light across the track in blocks along it, a straight
    line in (s, t) corrects the great circle; repeated 8 times."""
    import meteor as met
    d1, d2 = lens.unproject(np.array(seed, float))
    t = np.arange(-20, 20.25, 0.5)
    g = np.zeros(0, bool)
    for _ in range(8):
        track = met.Track.through(d1, d2)
        s = np.arange(0, track.s_end)
        v = sample_strip(lin, lens, track, s, t) @ met.LUM
        v = v[np.isfinite(v).all(1)]
        nb = len(v) // block
        if nb < 3:
            raise ValueError("streak too short for the block fit")
        v = np.median((v - np.median(v[:, np.abs(t) > 8], 1)[:, None])[:nb * block].reshape(nb, block, -1), 1)
        w = np.clip(v, 0, None) * (np.abs(t) < 6)
        tc = (w * t).sum(1) / np.maximum(w.sum(1), 1e-12)
        snr = v[:, np.abs(t) < 2].mean(1) / max(1.4826 * np.median(np.abs(v[:, np.abs(t) > 8])), 1e-12)
        sb = (np.arange(nb) + .5) * block
        g = snr > snr_min
        if g.sum() < 3:
            raise ValueError(f"only {int(g.sum())} blocks above S/N {snr_min}")
        line = np.polyfit(sb[g], tc[g], 1)
        d1, d2 = track.direction(np.array([0, track.s_end]), np.polyval(line, [0, track.s_end]))
    dev = tc[g] - np.polyval(line, sb[g])
    return track, dict(blocks=int(g.sum()), rms_about_great_circle_px=float(dev.std()), max_px=float(np.abs(dev).max()))


def verdicts_hash(keys):
    import hashlib
    return hashlib.sha1("\n".join(sorted(keys)).encode("utf-8")).hexdigest()[:16]


def measure(a):
    run = Path(a.output)
    out = cdir(run)
    log = Log(out / "job_measure.log")
    src = Path(settings(run)["input"])
    ft = frames_table(run)
    lj = json.loads((out / "lenses.json").read_text(encoding="utf-8"))["groups"]
    cut_dir = out / "cuts"
    cut_dir.mkdir(exist_ok=True)
    cand = chosen_candidates(run)
    by = defaultdict(list)
    for c in cand:
        by[c["file"]].append(c)
    prev = json.loads((out / "measure.json").read_text(encoding="utf-8")) if (out / "measure.json").exists() else {}
    done = {f["file"]: f for f in prev.get("frames", []) if not a.redo}
    jobs, skipped = [], []
    for f, cs in sorted(by.items()):
        r = ft[f]
        key = group_key(r["model"], r["focal_mm"])
        g = lj.get(key)
        if not g or not g.get("ok") or not g.get("preview_map") or "coef_x" not in g["preview_map"]:
            skipped.append(dict(file=f, why=f"no lens for {key}"))
            continue
        old = done.get(f)
        if old and old.get("lens_rev") == g.get("rev") and (old.get("ok") or old.get("rule") == FRAME_RULE) and (
                old.get("ends") == ENDS_RULE or not old.get("ok") or not (src / f).is_file()):          # (photo not there now, drive not connected: keep what is known)
            if not old.get("ok") or sorted(k for m in old.get("meteors", []) for k in m["keys"]) == sorted(c["key"] for c in cs):
                continue
        jobs.append((f, str(src / f), cs, g, float(r["exposure_s"] or 1), float(r["iso"] or 0), str(cut_dir)))
    if a.only:                                    # test: a few frames of every camera group
        per = defaultdict(list)
        for j in jobs:
            per[j[3]["model"] + j[3]["focal_mm"]].append(j)
        jobs = [j for v in per.values() for j in v[:: max(1, len(v) // a.only)][:a.only]]
    now = {c["key"]: c for c in cand}                 # frames kept from before: the numbers and verdicts of today's review page.  A new
    for f in done:                                    # search with more photos numbers the candidates again; the keys stay
        for m in done[f].get("meteors", []):
            if all(k in now for k in m["keys"]):
                m["ids"], m["verdicts"] = [now[k]["id"] for k in m["keys"]], [now[k]["verdict"] for k in m["keys"]]
    log(f"measure: {len(by)} frames with meteors (M, U); {len(jobs)} to do, {len(by) - len(jobs) - len(skipped)} kept from before, "
        f"{len(skipped)} without a lens")
    res = {f: v for f, v in done.items() if f in by}
    t0 = time.time()
    with raw_pool(max(1, len(jobs)), {tuple(j[3].get("raw_shape") or (6000, 9000)) for j in jobs}) as ex:
        for n, o in enumerate(ex.map(_measure_frame, jobs, chunksize=1), 1):
            o["group"] = group_key(ft[o["file"]]["model"], ft[o["file"]]["focal_mm"])
            o["time"] = ft[o["file"]]["time"]
            o["exposure_s"] = float(ft[o["file"]]["exposure_s"] or 1)
            res[o["file"]] = o
            if n % 25 == 0 or n == len(jobs):
                ok = sum(1 for v in res.values() if v.get("ok"))
                log(f"PROGRESS {n}/{len(jobs)} frames, {ok} solved, {(time.time() - t0) / 60:.1f} min")
                save_json(out / "measure.json", dict(made=time.strftime("%Y-%m-%d %H:%M:%S"), frames=list(res.values()), skipped=skipped))
    save_json(out / "measure.json", dict(made=time.strftime("%Y-%m-%d %H:%M:%S"), frames=list(res.values()), skipped=skipped))
    fr = list(res.values())
    met_ok = [m for f in fr for m in f.get("meteors", []) if m.get("ok")]
    met_all = [m for f in fr for m in f.get("meteors", [])]
    for kind, text in (("preview", "the camera's JPEG inside the RAW file: LibRaw cannot decode the RAW data of this camera"), ("picture", "the JPEG or TIFF pictures: no RAW files next to them")):
        n = sum(f.get("source") == kind for f in fr)
        if n:
            log(f"  {n} frames measured in {text}; the place of the meteors is exact, their brightness less so")
    log(f"measure done: frames solved {sum(1 for f in fr if f.get('ok'))}/{len(fr)}; meteors measured {len(met_ok)}/{len(met_all)} "
        f"(pieces joined); {(time.time() - t0) / 60:.1f} min")
    for key in sorted({f["group"] for f in fr}):                     # share of the bright stars found, per camera
        v = [G.proof_score(f["solve"]["proof"]) for f in fr if f["group"] == key and f.get("ok") and f.get("solve", {}).get("proof")]
        no = [file_name(f["file"]) for f in fr if f["group"] == key and not f.get("ok")]
        if v or no:
            log(f"  {key}: {len(v)} frames tested, bright stars found: median {100 * np.median(v) if v else 0:.0f} %, least {100 * min(v) if v else 0:.0f} %"
                + (f"; not solved: {', '.join(no)}" if no else ""))


# ------------------------------------------------------------------------------------- step 5: select
def body_of(file):
    """Camera body = the top folder of the frame (one card folder tree per camera)."""
    return Path(file).parts[0]


def _same_meteor(A, B, ang_deg, gap_deg):
    """Same great circle (normals within ang_deg, either sign) and overlapping arcs (gap <= gap_deg)."""
    if abs(A["n"] @ B["n"]) < np.cos(np.radians(ang_deg)):
        return False
    # B's ends in A's circle frame
    t = [float(np.degrees(np.arctan2(v @ A["e2"], v @ A["e1"]))) for v in (B["a"], B["b"])]
    lo, hi = min(t), max(t)
    return hi >= -gap_deg and lo <= A["arc"] + gap_deg


def _beside(A, B, side_deg):
    """The shorter trail lies on the longer one: both its ends within side_deg of the longer one's great circle, and at least half of it beside
    the longer one.  For a short trail this is safer than the angle between the circles: ends known to e give an angle error of about
    1.4 e / length (2 deg are seen for 2 deg long trails), but a distance error of e only.  Tests: docs/version_1_3_2.md, part C."""
    if A["arc"] < B["arc"]:
        A, B = B, A
    ends = np.array([B["a"], B["b"]])
    if np.degrees(np.arcsin(np.clip(np.abs(ends @ A["n"]), 0, 1))).max() > side_deg:
        return False
    t = np.degrees(np.arctan2(ends @ A["e2"], ends @ A["e1"]))
    lo, hi = float(t.min()), float(t.max())
    return min(hi, A["arc"]) - max(lo, 0.0) >= 0.5 * (hi - lo)


def select(a):
    """Step 5: shower test, length, duplicates across cameras.  Writes compose/select.json with every measured meteor
    and its attributes; the filters themselves (shower, minimum length, one per duplicate group) are applied by the
    layer step and the page, so they can be changed without measuring again."""
    run = Path(a.output)
    out = cdir(run)
    log = Log(out / "job_select.log")
    mj = json.loads((out / "measure.json").read_text(encoding="utf-8"))
    rows = []
    for f in mj["frames"]:
        if not f.get("ok"):
            continue
        t = datetime.strptime(f["time"], "%Y-%m-%d %H:%M:%S")
        for m in f["meteors"]:
            if not m.get("ok"):
                continue
            sky = np.array(m["sky"])
            n, e1, e2, arc = SH.circle_frame(sky[0], sky[-1])
            fits = SH.possible(sky, t, a.tol or None)
            rows.append(dict(uid=verdicts_hash(m["keys"]), file=f["file"], body=body_of(f["file"]), group=f["group"],
                             time=f["time"], exposure_s=f["exposure_s"], ids=m["ids"], verdicts=m["verdicts"],
                             arc_deg=m["arc_deg"], length_px=m["length_px"], light_ref=m.get("light_ref"),
                             cut_by_frame_edge=m.get("cut_by_frame_edge", False), cut_file=m["cut_file"],
                             showers=fits, geminid="GEM" in fits, **({"bright_per_deg": b} if (b := without_tails(m)) else {}),
                             _t=t.timestamp(), n=n, e1=e1, e2=e2, arc=arc, a=sky[0], b=sky[-1]))
    log(f"select: {len(rows)} measured meteors from {len(mj['frames'])} frames")
    if not rows:
        raise SystemExit("no meteor has been measured: mark meteors with M in step 4, then press Measure the meteors")
    bodies = sorted({r["body"] for r in rows}, key=lambda b: -sum(1 for r in rows if r["body"] == b))
    ref = bodies[0]
    # pass 1: wide time window -> clock offset between every two bodies (the mode of the time differences of
    # meteors on the same great circle with overlapping arcs; chance pairs spread out, the same meteor piles up),
    # then every body's offset against the reference body through the chain of best-measured pairs
    W = a.window_min * 60
    pair = {}
    for i, b1 in enumerate(bodies):
        for b2 in bodies[i + 1:]:
            R1 = [r for r in rows if r["body"] == b1]
            dts = []
            for r in (r for r in rows if r["body"] == b2):
                for q in R1:
                    dt = r["_t"] - q["_t"]
                    if abs(dt) <= W and (_same_meteor(q, r, a.dup_deg, a.gap_deg) or _same_meteor(r, q, a.dup_deg, a.gap_deg)):
                        dts.append(dt)
            if len(dts) >= 3:
                h, e = np.histogram(dts, bins=np.arange(-W, W + 31, 30))
                k = int(h.argmax())
                near = [d for d in dts if e[k] - 30 <= d <= e[k + 1] + 30]
                if len(near) >= 3:
                    pair[(b1, b2)] = (float(np.median(near)), len(near), len(dts))
    for (b1, b2), (dt, n, m) in sorted(pair.items()):
        log(f"  clock: {b2} - {b1} = {dt:+.0f} s from {n} meteors seen by both ({m} candidate pairs within +-{a.window_min:.0f} min)")
    offs = {ref: dict(offset_s=0.0, pairs=0, via=None)}
    while True:                                     # widest-first: add the body with the best-measured link
        best = None
        for (b1, b2), (dt, n, m) in pair.items():
            for x, y, sgn in ((b1, b2, 1), (b2, b1, -1)):
                if x in offs and y not in offs and (best is None or n > best[2]):
                    best = (y, offs[x]["offset_s"] + sgn * dt, n, m, x)
        if best is None:
            break
        y, o, n, m, x = best
        offs[y] = dict(offset_s=o, pairs=n, candidates=m, via=x)
    for bd in bodies:
        if bd not in offs:
            offs[bd] = dict(offset_s=0.0, pairs=0, note="no common meteors with the other cameras: offset not measured")
    for r in rows:
        r["_tc"] = r["_t"] - offs[r["body"]]["offset_s"]
    # pass 2: clock-corrected times must agree within the two exposures plus a minute
    parent = list(range(len(rows)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    order = np.argsort([r["_tc"] for r in rows])
    tt = np.array([rows[i]["_tc"] for i in order])
    links = 0
    for ii, i in enumerate(order):
        j_end = np.searchsorted(tt, tt[ii] + 3600, side="right")
        for jj in range(ii + 1, j_end):
            j = order[jj]
            A, B = rows[i], rows[j]
            if A["body"] == B["body"]:
                continue
            if abs(A["_tc"] - B["_tc"]) > A["exposure_s"] + B["exposure_s"] + 60:
                continue
            if _same_meteor(A, B, a.dup_deg, a.gap_deg) or _same_meteor(B, A, a.dup_deg, a.gap_deg) or _beside(A, B, a.dup_side):
                parent[find(i)] = find(j)
                links += 1
    groups = defaultdict(list)
    for i in range(len(rows)):
        groups[find(i)].append(i)
    dup = 0
    for g in groups.values():
        best = max(g, key=lambda i: (not rows[i]["cut_by_frame_edge"], rows[i]["arc_deg"], rows[i]["light_ref"] or 0))
        for i in g:
            rows[i]["dup_group"] = int(min(g))
            rows[i]["dup_size"] = len(g)
            rows[i]["dup_best"] = bool(i == best)
            rows[i]["dup_of"] = None if i == best else rows[best]["uid"]
        dup += len(g) > 1
    clean = [{k: v for k, v in r.items() if not k.startswith("_") and k not in ("n", "e1", "e2", "arc", "a", "b")}
             for r in rows]
    summ = dict(meteors=len(rows), geminid=sum(r["geminid"] for r in rows),
                other=sum(not r["geminid"] for r in rows), duplicate_groups=dup,
                kept_after_dedupe=sum(r["dup_best"] for r in rows),
                geminid_kept=sum(r["dup_best"] and r["geminid"] for r in rows))
    for x in shower_counts(clean):
        log(f"  {x['name']}: {x['n']} meteors fit (one view each), about {x['chance']} of them by chance; within {x['tol']} deg of the radiant")
    save_json(out / "select.json", dict(made=time.strftime("%Y-%m-%d %H:%M:%S"),
                                        settings=dict(radiant_tol_deg=a.tol or "by shower", dup_deg=a.dup_deg, dup_side=a.dup_side, gap_deg=a.gap_deg,
                                                      window_min=a.window_min, reference_body=ref),
                                        clock_offsets=offs, clock_pairs={f"{b2} - {b1}": dict(offset_s=v[0], meteors=v[1], candidates=v[2])
                                                                         for (b1, b2), v in pair.items()},
                                        summary=summ, meteors=clean))
    log(f"select done: {summ}; clock offsets: " + "; ".join(f"{b} {o['offset_s']:+.0f} s ({o['pairs']} pairs)" for b, o in offs.items()))


def showers_of(r):
    """Codes of the showers a sorted meteor can belong to; meteors sorted before version 1.1 know the Geminids only."""
    return r["showers"] if "showers" in r else ["GEM"] if r["geminid"] else []


def shower_counts(rows):
    """The showers active on the nights of the sorted meteors: how many meteors fit (one view each), and how many strangers
    fit by chance: a great circle in any direction passes within tol of a given point with the probability sin(tol), so
    sin / (1 - sin) times the number of meteors that do not fit.  The shower with the most meteors above chance comes first."""
    rows = [(r, datetime.strptime(r["time"], "%Y-%m-%d %H:%M:%S")) for r in rows if r["dup_best"]]
    nights = {t.replace(hour=12 * (t.hour >= 12), minute=0, second=0) for _, t in rows}
    old = any("showers" not in r for r, _ in rows)
    out = []
    for c, s in SH.SHOWERS.items():
        if (old and c != "GEM") or not any(SH.active(c, t) for t in nights):
            continue
        seen = [r for r, t in rows if SH.active(c, t)]
        n = sum(c in showers_of(r) for r in seen)
        p = float(np.sin(np.radians(s["tol"])))
        out.append(dict(code=c, name=s["name"], n=n, chance=round((len(seen) - n) * p / (1 - p)), tol=s["tol"]))
    return sorted(out, key=lambda x: (x["chance"] - x["n"], -SH.SHOWERS[x["code"]]["zhr"]))


FILTER_DEFAULT = dict(shower="both", code="GEM", min_deg=0.0, max_deg=0.0, bright_min_pct=0.0, bodies=[], nights=[],
                      verdicts=["M", "U"], drop_edge=False, dedupe=True)
# shower: "both" = all meteors, "shower" = those that fit the shower `code`, "other" = the rest; "geminid" (before version 1.1) =
# "shower" with the code GEM; max_deg 0: no upper limit; bodies / nights empty: all; bright_min_pct: leave out the faintest x % of all sorted meteors


def night_of(t):
    """The night a frame belongs to, named by the date of its evening (times before noon count to the day before)."""
    from datetime import timedelta
    d = datetime.strptime(t, "%Y-%m-%d %H:%M:%S")
    if d.hour < 12:
        d -= timedelta(days=1)
    return d.strftime("%Y-%m-%d")


def without_tails(m):
    """Light per degree of a measured meteor without its faint tails, None if it has none.  A tail adds length but little light: it must
    change neither the brightness filter nor the glow of the other meteors."""
    b = (m.get("extraction") or {}).get("bright")
    return m["light_ref"] * sum(b["light_rgb"]) / sum(m["light_raw_rgb"]) / max(b["arc_deg"], 1e-3) if b and m.get("light_ref") else None


def light_per_deg(r):
    """Brightness of a meteor: its light (reference units, the frame's brightness factor taken out) per degree of arc."""
    if r.get("bright_per_deg"):                                              # it has faint tails: the part between them
        return float(r["bright_per_deg"])
    lr = r.get("light_ref")
    return float(lr) / max(float(r["arc_deg"]), 1e-3) if lr else None


def pick(sel, shower="both", min_deg=0.0, dedupe=True, verdicts_in=("M", "U"), spec=None, among=None):
    """The meteors the layer uses.  spec (FILTER_DEFAULT keys) overrides the arguments.  Duplicates are removed after
    the other filters: of each group of views of one meteor that passed, the longest is kept.
    among (a set of uids, optional): only these can be chosen, e.g. the meteors placed on the base; the brightness
    percentile is still taken over all sorted meteors."""
    f = dict(FILTER_DEFAULT, shower=shower, min_deg=min_deg, dedupe=dedupe, verdicts=list(verdicts_in))
    f.update(spec or {})
    rows = sel["meteors"]
    lpd = [light_per_deg(r) for r in rows]
    known = [x for x in lpd if x]
    thr = float(np.percentile(known, f["bright_min_pct"])) if known and f["bright_min_pct"] > 0 else None
    out = []
    for r, lp in zip(rows, lpd):
        if among is not None and r["uid"] not in among:
            continue
        if f["shower"] != "both" and (("GEM" if f["shower"] == "geminid" else f["code"]) in showers_of(r)) == (f["shower"] == "other"):
            continue
        if r["arc_deg"] < f["min_deg"] or (f["max_deg"] and r["arc_deg"] > f["max_deg"]):
            continue
        if thr is not None and (lp is None or lp < thr):
            continue
        if f["bodies"] and r["body"] not in f["bodies"]:
            continue
        if f["nights"] and night_of(r["time"]) not in f["nights"]:
            continue
        if f["drop_edge"] and r.get("cut_by_frame_edge"):
            continue
        if not any(v in f["verdicts"] for v in r["verdicts"]):
            continue
        out.append(r)
    if f["dedupe"]:
        best = {}
        for r in out:
            g = r["dup_group"]
            if g not in best or r["arc_deg"] > best[g]["arc_deg"]:
                best[g] = r
        keep = {id(r) for r in best.values()}
        out = [r for r in out if id(r) in keep]
    return out


# --------------------------------------------------------------------------------------- step 3: base
CHECK_WIDTH = 2400           # px, the check picture of step 3


def _base_check(img, bm, path, named=True):
    """img: basemap.BaseFile.  Check picture: the base reduced, trusted cells tinted green, tile grid, named stars where the map puts them."""
    from PIL import Image, ImageDraw
    H, W = img.shape[:2]
    sc = min(1.0, CHECK_WIDTH / W)
    small = img.small(CHECK_WIDTH).astype(np.float32)
    ok = bm.trusted((np.arange(small.shape[1]) + 0.5) / sc - 0.5, (np.arange(small.shape[0]) + 0.5) / sc - 0.5)
    small[ok] = 0.75 * small[ok] + 0.25 * np.array([40, 200, 60])
    im = Image.fromarray(small.astype(np.uint8))
    dr = ImageDraw.Draw(im)
    for x in range(0, W, bm.T):
        dr.line([(x * sc, 0), (x * sc, H * sc)], fill=(90, 90, 90))
    for y in range(0, H, bm.T):
        dr.line([(0, y * sc), (W * sc, y * sc)], fill=(90, 90, 90))
    if named:
        NS = G.named_stars()
        q = bm.sky_to_pix(NS["W"])
        for (x, y), nm in zip(q, NS["names"]):
            if np.isfinite(x) and 0 <= x < W and 0 <= y < H:
                X, Y = x * sc, y * sc
                dr.ellipse([X - 6, Y - 6, X + 6, Y + 6], outline=(255, 220, 0), width=1)
                dr.text((X + 8, Y - 6), str(nm), fill=(255, 220, 0))
    im.save(path, quality=88)
    return sc


def base(a):
    """Step 3: the base picture's sky coordinates, from its own stars, tile by tile (basemap.py)."""
    import basemap as B
    import patterns
    run = Path(a.output)
    out = cdir(run)
    log = Log(out / "job_base.log")
    path = Path(a.base)
    img = B.BaseFile(path)                       # read part by part; only its size and small() are used below
    info, (H, W) = img.info, img.shape[:2]
    log(f"base {path} : {W} x {H} px, {info['dtype']}" + (f" ({info['note']})" if info.get("note") else ""))
    srep, said = {}, [time.time()]

    def tell(i, n):
        if i < n and time.time() - said[0] > 15:
            said[0] = time.time()
            log(f"  star search: {i} of {n} blocks")
    V = B.base_list()
    # the index of star patterns is needed next (not with two picked stars): made here while the workers search
    index = None if a.stars else lambda: patterns.load_index(B.start_list(V), log)
    Pd, F = B.base_stars_blocks(img, report=srep, progress=tell, meanwhile=index, small=CHECK_WIDTH)
    log(f"stars: {srep.get('full', 0)} at full size, {srep.get('x2', 0)} more on the 2x copy, {srep.get('x4', 0)} more on the 4x copy (soft stars)")
    np.savez_compressed(out / "base_stars.npz", P=Pd.astype(np.float32), flux=F.astype(np.float32))
    seed = None
    if a.stars:                                  # "x,y,Name;x,y,Name": the user clicked two stars and named them
        NS = G.named_stars()
        names = [str(n) for n in NS["names"]]
        pairs = []
        for item in a.stars.split(";"):
            parts = [t.strip() for t in item.split(",")]
            try:                                         # "x,y,ra_deg,dec_deg" (J2000): the sky direction itself
                ra, dec = float(parts[2]), float(parts[3])
                assert len(parts) == 4
                x, y, nm = parts[0], parts[1], f"RA {ra:.4f} Dec {dec:+.4f}"
                ra, dec = np.radians(ra), np.radians(dec)
                v = np.array([np.cos(dec) * np.cos(ra), np.cos(dec) * np.sin(ra), np.sin(dec)])
            except (ValueError, IndexError, AssertionError):
                x, y, nm = item.split(",", 2)            # "x,y,Name"
                nm = nm.strip()
                if nm not in names:
                    raise SystemExit(f"unknown star name: {nm}")
                v = NS["W"][names.index(nm)]
            p = np.array([float(x), float(y)])
            d = np.hypot(*(Pd[:2000] - p).T)              # snap to the nearest of the brighter detected stars, within 15 px
            j = int(np.argmin(d))
            if d[j] <= 15:
                p = Pd[j]
            pairs.append((p, np.asarray(v, float)))
            log(f"  clicked {nm} at ({float(x):.0f}, {float(y):.0f}) -> star at ({p[0]:.1f}, {p[1]:.1f})")
        st = B.click_start(pairs, Pd, B.start_list(V), img.shape, log=log)      # local map at a clicked star, from the stars around it
        if st is not None:
            seed = (st[0], np.asarray(st[1], float))
            if not a.tile:           # tile ~16 deg at the smaller of the local scale and the scale along the line
                k = min(st[2]["px_per_deg"], st[2]["line_px_per_deg"]) * 180 / np.pi        # (a magnified start
                a.tile = int(np.clip(np.round(k * np.radians(16) / 64) * 64, 384, 1536))   # gives too big tiles)
                log(f"  tile size {a.tile} px from {min(st[2]['px_per_deg'], st[2]['line_px_per_deg']):.1f} px/deg")
        else:                                                    # fall back to the line between the two stars
            log("  no local map at the clicked stars: starting from the line between them")
            seed = (B.click_seed(pairs), np.asarray(pairs[0][0], float))
    bm, rep = B.solve(img, T=a.tile or None, seed=seed, log=log, V=V, Pd=Pd)
    res = dict(made=time.strftime("%Y-%m-%d %H:%M:%S"), base=str(path), size=[W, H], info=info,
               file_size=path.stat().st_size, file_mtime=path.stat().st_mtime, seed=a.stars or "blind", star_list=B.LIST_NAME,
               report=rep, map=bm.to_dict() if bm is not None and bm.tiles else None)
    if bm is not None and bm.tiles:
        bm.projection(log)                           # one projection for the whole picture, for the places that the tiles do not reach
        res["map"] = bm.to_dict()
        sc = _base_check(img, bm, out / "base_check.jpg")
        res["check_scale"] = sc
        tr = sum(int(t.cover.sum()) for t in bm.tiles.values())
        log(f"base done: {rep['tiles_solved']} of {rep['tiles_total']} tiles solved ({tr} trusted cells), fit rms median "
            f"{rep['rms_median'] or 0:.2f} px, hold-out {rep['holdout_rms_median'] or 0:.2f} px; check picture base_check.jpg")
    else:
        log(f"base not solved: {rep.get('why')}")
    save_json(out / "base.json", res)


# ------------------------------------------------------------------------------------- step 6: layer
# Brightness scale of the display (2026-12-20 16:45, the user's choice): p_ref = P_REF_KAPPA x the median over the placed
# meteors of the trail's peak: the 99th percentile of the trail's luminance over its pixels above 1/1000 of its maximum.
# The trail does not depend on the glow sizes, so a new glow size changes only the glow.  Before, p_ref was the median of
# the peak of trail + glows over each meteor's box, which moved by 2.2x (size 0.25) and 0.32x (size 3).  With 0.5 the
# median meteor's trail peak is white at brightness 1, stretch 1; it keeps the user's real build of 15:04 as it was (old
# p_ref / median trail peak = 0.498 there; 0.588 on the test copy).
P_REF_KAPPA = 0.5
# The quick test with no full layer: p_ref ~ P_REF_KAPPA x median over the test meteors of trail peak / b (the trail's
# peak grows with its light per length, b).  Checked on two full layers (real results 315 meteors, test copy 399), the
# brightest 10 / 30 / 60 by b: 0.83 / 1.13 / 0.99 (real) and 0.65 / 0.94 / 1.03 (test copy) of the true p_ref.


_W = {}


def _layer_init(run, room=None):
    """What every worker keeps: the base's sky map, detected stars and star list, the folder of saved states, and the shared counters of
    the block files (layerview.write_blocks)."""
    full_speed()
    import basemap as B
    import layerview as LV
    out = Path(run) / "compose"
    bj = json.loads((out / "base.json").read_text(encoding="utf-8"))
    z = np.load(out / "base_stars.npz")
    states = out / "state" / MS.state_tag(bj, out / "base_stars.npz")
    states.mkdir(parents=True, exist_ok=True)
    V = B.base_list()
    _W.update(bm=MS.know_stars(B.BaseMap.from_dict(bj["map"]), V, states), Pd=z["P"].astype(float), V=V, size=bj["size"], out=out,
              states=states, levels=LV.levels_for(bj["size"][0]), room=room)


def _layer_meteor(job):
    """One meteor -> (its packed blocks in base pixels or None, report, "read" / "made": its saved half).  With a sixth item in the job,
    (folder, build), the blocks are written to the files of that build here, and only their places are returned."""
    import layerview as LV
    r, fr, lens_d, (core_size, halo_size), lam_med, *to = job
    rep = dict(uid=r["uid"], file=r["file"], ids=r["ids"], time=r["time"], geminid=r["geminid"], showers=showers_of(r), arc_deg=r["arc_deg"])
    if lens_d is None:
        return None, dict(rep, placed=False, why="measured with an older lens: run Measure the meteors again"), ""
    how = ""
    try:
        st, how = MS.get_state(_W["states"], r, fr, lens_d, _W["out"] / "cuts" / r["cut_file"], _W["bm"], _W["Pd"], _W["V"], _W["size"])
        if "local_fit" in st:
            rep["local_fit"] = st["local_fit"]
        if not st["placed"]:
            return None, dict(rep, placed=False, why=st["why"]), how
        res, info = MS.glow_block(st, G.Lens.from_dict(lens_d), np.array(fr["K"]), _W["bm"], _W["size"], core_size, halo_size, lam_med)
        if res is None:
            return None, dict(rep, placed=False, why="empty box in the base"), how
        packed, rep = LV.pack(*res, _W["levels"]), dict(rep, **info)
    except Exception as err:
        return None, dict(rep, placed=False, why=repr(err), trace=traceback.format_exc()[-600:]), how
    return LV.write_blocks(*to[0], packed, _W["room"]) if to else packed, rep, how             # (an error here, such as a full disk, ends the build)


def _free_memory_gb():
    """Memory this PC can still give to programs: the smaller of the free RAM and, on Windows, the free commit."""
    import psutil
    free = psutil.virtual_memory().available
    if os.name == "nt":
        import ctypes

        class Status(ctypes.Structure):
            _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + \
                       [(k, ctypes.c_ulonglong) for k in ("ram", "ram_free", "commit", "commit_free", "virt", "virt_free", "ext")]
        s = Status(length=ctypes.sizeof(Status))
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s)):
            free = min(free, s.commit_free)
    return free / 1e9


def layer_workers(halo_size, log=None):
    """Worker processes of a build: WORKERS, fewer when little memory is free (a wide halo needs larger pictures)."""
    need = 0.5 + 0.25 * max(halo_size, 0)              # GB per worker, with its share of the waiting results
    n = max(1, min(WORKERS, int((_free_memory_gb() - 3.0) / need)))
    if n < WORKERS and log:
        log(f"little memory is free: {n} worker processes instead of {WORKERS}")
    return n


def _pool(run, n):
    room = Array("q", 32)                              # one counter per level
    ex = ProcessPoolExecutor(n, initializer=_layer_init, initargs=(str(run), room))
    ex.room = room
    return ex


def _stars_known(out, bj):
    """Before the workers start: the places of the star list on this base, once per base picture (meteorstate.know_stars)."""
    import basemap as B
    states = out / "state" / MS.state_tag(bj, out / "base_stars.npz")
    states.mkdir(parents=True, exist_ok=True)
    if not (states / "stars.npy").exists():
        MS.know_stars(B.BaseMap.from_dict(bj["map"]), B.base_list(), states)


def _place(ex, jobs, room, ordered):
    """Runs _layer_meteor on `jobs`; yields (number of the job, its result).  ordered: in the order of the jobs; else
    the longest meteors first and as they finish, so that no long one holds up the others.  At most room() of them are running or waiting to be
    written: with wide glows a finished meteor holds up to 70 MB, and all of them waiting filled the memory."""
    it, pend = list(enumerate(jobs)), {}               # future -> number of its job, oldest first
    it = iter(it if ordered else sorted(it, key=lambda x: -x[1][0]["arc_deg"]))
    try:
        while True:
            while len(pend) < max(1, room()):
                i, j = next(it, (None, None))
                if j is None:
                    break
                pend[ex.submit(_layer_meteor, j)] = i
            if not pend:
                return
            done = [next(iter(pend))] if ordered else wait(pend, return_when=FIRST_COMPLETED).done
            for f in done:
                yield pend.pop(f), f.result()
    finally:
        for f in pend:
            f.cancel()


PARTS = ("trail", "core", "halo")


def render_out(layer, gain, gamma, p_ref):
    """Display mapping of the linear layer: out = gain * 0.5 * (layer / p_ref)^gamma, clipped to [0, 1].
    p_ref = the median placed meteor's peak, so with gain 1 and gamma 1 that peak is mid-grey."""
    return np.clip(gain * 0.5 * (np.clip(layer, 0, None) / max(p_ref, 1e-30)) ** gamma, 0, 1)


def screen(b, m):
    return 1 - (1 - b) * (1 - m)


def photo_colours(a):
    """The white balance of every photo with a meteor on the picture (full layer and quick test): colour.read.  Done once per photo."""
    run = Path(a.output)
    out = cdir(run)
    log = Log(out / "job_colours.log")
    files = set()
    for p in (out / "layer.json", out / "quick" / "layer.json"):
        try:
            files |= {m["file"] for m in json.loads(p.read_text(encoding="utf-8"))["meteors"] if m.get("placed")}
        except (OSError, ValueError):
            pass
    if not files:
        raise SystemExit("no meteor layer built yet")
    CO.read(out, settings(run)["input"], files, log)


def tiff_name(n, gain, gamma, wts, background="black", sat=1.0, even=0.0, colour=None):
    parts = "" if tuple(wts) == (1.0, 1.0, 1.0) else "_trail{:.2f}_core{:.2f}_halo{:.2f}".format(*wts)
    parts += "" if sat == 1 else f"_glowcolour{sat:.2f}"
    parts += "" if not even else f"_uniform{even:.2f}"
    parts += "" if CO.neutral(CO.setting(colour)) else "_whitebalance"
    return f"meteor_layer_{n}meteors_gain{gain:.2f}_stretch{gamma:.2f}{parts}{'_transparent' if background == 'transparent' else ''}.tif"


def clean_tiff_name(name):
    """A file name the user typed for the exported layer -> 'name.tif' in the compose folder.  Only a plain file name:
    letters (any language), digits, space and - _ . ( ) + , =; no folder; not a Windows device name."""
    import re
    s = str(name or "").strip()
    if s.lower().endswith(".tiff"):
        s = s[:-5]
    elif s.lower().endswith(".tif"):
        s = s[:-4]
    s = s.strip().rstrip(".")
    if not s:
        raise ValueError("the file name is empty")
    if len(s) > 120:
        raise ValueError("the file name is longer than 120 characters")
    if not re.fullmatch(r"[\w\-. ()+,=]+", s) or s.startswith("."):
        raise ValueError("use only letters, digits, spaces and - _ . ( ) + , = in the file name (no folder)")
    if s.split(".")[0].upper() in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}:
        raise ValueError(f"{s} is a reserved name on Windows")
    if s.lower() in ("base", "layer", "lenses", "measure", "select"):       # its list of meteors would replace the app's own file of that name
        raise ValueError(f"{s} is the name of one of the app's own files: choose another name")
    return s + ".tif"


def export(a):
    """The 16-bit layer of the chosen meteors, same size as the base, on black (RGB, for the Screen blend mode) or
    transparent (RGB + opacity, for Normal or Screen) for the user's editor (layerview.LayerView.export), with a JSON
    list of the meteors used next to it."""
    import layerview as LV
    run = Path(a.output)
    out = cdir(run)
    log = Log(out / "job_export.log")
    fspec = dict(FILTER_DEFAULT)
    if a.filters:
        fspec.update(json.loads(a.filters))
    lv = LV.LayerView(run, pick=pick)
    wts = (a.trail, a.core, a.halo)
    n = len(lv.picks(fspec))
    bg = getattr(a, "background", "black")
    path = out / (clean_tiff_name(a.name) if getattr(a, "name", "") else tiff_name(n, a.gain, a.gamma, wts, bg, a.sat, a.even, a.colour))
    log(f"export: {n} meteors ({json.dumps(fspec)}), strengths {wts}, glow saturation {a.sat:.2f}, uniform {a.even:.2f}, brightness {a.gain:.2f}, stretch {a.gamma:.2f}, "
        f"{bg} background")
    if CO.setting(a.colour)["match"]:
        CO.read(out, settings(run)["input"], {m["file"] for m in lv.rows.values()}, log)
    lv.export(fspec, wts, a.gain, a.gamma, path, log=log, background=bg, sat=a.sat, even=a.even, colour=a.colour)
    log(f"16-bit layer written: {path} (and the list of meteors {path.with_suffix('.json').name})")


def base_key(bj):
    """Name of the base picture's reduced copies for the page: from the file's path, size and time."""
    import hashlib
    return hashlib.sha1(f"{bj['base']}|{bj.get('file_size')}|{bj.get('file_mtime')}".encode("utf-8")).hexdigest()[:12]


def _layer_inputs(run):
    out = cdir(run)
    bj = json.loads((out / "base.json").read_text(encoding="utf-8"))
    if not bj.get("map"):
        raise SystemExit("the base picture is not solved (compose base)")
    sel = json.loads((out / "select.json").read_text(encoding="utf-8"))
    mj = json.loads((out / "measure.json").read_text(encoding="utf-8"))
    lj = json.loads((out / "lenses.json").read_text(encoding="utf-8"))["groups"]
    return out, bj, sel, {f["file"]: f for f in mj["frames"]}, lj


def _lam_med(cands, frames):
    """Median light per degree of the meteors, in reference units: it sets the glow's size law (lam_ref)."""
    lamd = []
    for r in cands:
        m = next(m for m in frames[r["file"]]["meteors"] if m.get("cut_file") == r["cut_file"])
        if m.get("light_ref"):
            lamd.append(without_tails(m) or m["light_ref"] / max(r["arc_deg"], 1e-3))
    return float(np.median(lamd)) if lamd else 1.0


def _keys_in_use(out, key):
    """Base keys whose reduced copies must stay: this build's and the other layer's (full or quick)."""
    keys = {key}
    for p in (out / "layer.json", out / "quick" / "layer.json"):
        try:
            k = (json.loads(p.read_text(encoding="utf-8")).get("view") or {}).get("base_key")
            if k:
                keys.add(k)
        except (OSError, ValueError):
            pass
    return keys


def layer(a):
    """Step 6c: place every meteor marked M or U on the base (all showers, every view of a meteor seen twice), with the
    approved double glow, and keep each one on its own (layerview.py).  The page then chooses the meteors, weighs the
    trail and the two glows and sets the display without a new build; only the glow sizes need one."""
    import layerview as LV
    run = Path(a.output)
    out, bj, sel, frames, lj = _layer_inputs(run)
    log = Log(out / "job_layer.log")
    fspec = dict(FILTER_DEFAULT, shower=a.shower, min_deg=a.min_deg, dedupe=not a.keep_duplicates)
    if a.filters:                                   # the page's choice at build time: the first view, the check sheet
        fspec.update(json.loads(a.filters))
    cands = pick(sel, spec=dict(FILTER_DEFAULT, dedupe=False))           # every view of every meteor marked M or U
    if a.only:
        cands = cands[:a.only]
    log(f"layer: all {len(cands)} meteors marked M or U are placed (all showers, every view of a meteor seen twice); "
        f"base {bj['base']}")
    # the glow's size law uses the median over all meteors, so a meteor's glow does not depend on which others are shown
    lam_med = _lam_med(cands, frames)
    sizes = (a.glow * a.core_size, a.glow * a.halo_size)
    W, H = bj["size"]
    levels = LV.levels_for(W)
    bid = LV.new_build_id()
    jobs = [(r, frames[r["file"]], lens_of_frame(frames[r["file"]], lj), sizes, lam_med, (str(out), bid)) for r in cands]
    key = base_key(bj)
    LV.cleanup(out, bid, log)
    wr = LV.BlockWriter(out, bid, levels)
    reps, saved = [], 0
    t0 = time.time()
    nw = layer_workers(sizes[1], log)
    _stars_known(out, bj)
    with ThreadPoolExecutor(1) as side, _pool(run, nw) as ex:
        copies = side.submit(LV.ensure_base_levels, out, key, bj["base"], levels, log)          # while the workers place the meteors
        for n, (i, (res, rep, how)) in enumerate(_place(ex, jobs, lambda: 3 * nw, ordered=False), 1):
            if res is not None:
                rep["view"] = res
            reps.append((i, rep))
            saved += how == "read"
            if n % 25 == 0 or n == len(jobs):
                log(f"PROGRESS {n}/{len(jobs)} meteors, {sum(1 for _, x in reps if x.get('placed'))} placed, {(time.time() - t0) / 60:.1f} min")
    wr.close()
    reps = [rep for _, rep in sorted(reps, key=lambda x: x[0])]         # in the order of the meteor list again
    MS.prune(out / "state", MS.state_tag(bj, out / "base_stars.npz"))
    log(f"{saved} of {len(jobs)} meteors taken from the saved state (place and denoised trail), {len(jobs) - saved} made new")
    placed = [x for x in reps if x.get("placed")]
    p_ref = P_REF_KAPPA * float(np.median([x["peak_trail"] for x in placed])) if placed else 1.0
    copies.result()
    why = defaultdict(int)
    for x in reps:
        if not x.get("placed"):
            why[x["why"].split(":")[0] if x["why"].startswith("local") else x["why"][:60]] += 1
    summ = dict(candidates=len(cands), placed=len(placed), skipped=len(cands) - len(placed), skipped_why=dict(why),
                p_ref=p_ref, p_ref_rule=f"{P_REF_KAPPA} x median trail peak", lam_med_per_deg=lam_med, glow_scale=a.glow, core_size=sizes[0], halo_size=sizes[1],
                from_saved=saved, seconds=round(time.time() - t0, 1),
                light_parts=dict(zip(PARTS, (float(sum(x["light_parts_base"][i] for x in placed)) for i in range(3)))),
                local_fit_rms_median=float(np.median([x["local_fit"]["rms"] for x in placed])) if placed else None,
                local_fit_stars_median=float(np.median([x["local_fit"]["n"] for x in placed])) if placed else None)
    save_json(out / "layer.json", dict(made=time.strftime("%Y-%m-%d %H:%M:%S"), base=bj["base"],
                                       view=dict(id=bid, size=[W, H], levels=levels, base_key=key, base_made=bj.get("made")),
                                       filters=fspec, display=dict(gain=a.gain, gamma=a.gamma, trail=a.trail, core=a.core, halo=a.halo, sat=a.sat, even=a.even, colour=CO.setting(a.colour)),
                                       glow=dict(core_size=sizes[0], halo_size=sizes[1]), summary=summ, meteors=reps))
    log(f"layer done: {summ['placed']} of {summ['candidates']} meteors placed; left out: {dict(why)}; "
        f"p_ref {p_ref:.4g}, local star fits median {summ['local_fit_stars_median']} stars, {summ['local_fit_rms_median'] or 0:.2f} px")
    LV.cleanup(out, bid, log, keep_base=_keys_in_use(out, key))
    lv = LV.LayerView(run, pick=pick)
    wts = (a.trail, a.core, a.halo)
    shown = lv.picks(fspec)
    a.colour = CO.setting(a.colour)
    if a.colour["match"]:
        try:
            CO.read(out, settings(run)["input"], {m["file"] for m in placed}, log)
        except SystemExit as err:                                           # the build itself is complete
            log(f"  first view without the same white balance: {err}")
            a.colour["match"] = False
    jpg, _, _, _ = lv.jpeg(fspec, wts, a.gain, a.gamma, sat=a.sat, even=a.even, colour=a.colour)
    (out / "layer_preview.jpg").write_bytes(jpg)
    log(f"first view: {len(shown)} of the placed meteors pass the page's filter; preview layer_preview.jpg")
    if shown:
        uids = [r["uid"] for r in shown]
        check_sheet(run, lambda x0, y0, x1, y1: lv.base[1][y0:y1, x0:x1].astype(np.float32) / 255,
                    lambda x0, y0, x1, y1: lv.region(uids, wts, 1, x0, y0, x1, y1, a.sat, a.even, a.colour),
                    [lv.rows[u] for u in uids], (lv.W, lv.H), a.gain, a.gamma, p_ref)
    if a.export:
        a.filters = json.dumps(fspec)
        export(a)


def quick(a):
    """Step 6b: a quick test of the glow: the N brightest meteors (light per degree of trail) among those the page's
    filter keeps, placed as in the full layer (step 6c) and kept in compose/quick/.  The glow's size law and the
    brightness scale p_ref are those of the full layer, so the test looks as the full layer will with the same
    settings.  Meteors are tried brightest first until N are placed."""
    import layerview as LV
    run = Path(a.output)
    out, bj, sel, frames, lj = _layer_inputs(run)
    qd = out / "quick"
    qd.mkdir(exist_ok=True)
    log = Log(out / "job_quick.log")
    fspec = dict(FILTER_DEFAULT)
    if a.filters:
        fspec.update(json.loads(a.filters))
    try:
        full = json.loads((out / "layer.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        full = None
    fv = (full or {}).get("view")
    use_full = bool(fv) and full.get("base") == bj["base"] and fv.get("size") == bj["size"] and \
        fv.get("base_made", bj.get("made")) == bj.get("made")
    among = {m["uid"] for m in full["meteors"] if m.get("placed")} if use_full else None
    cands = pick(sel, spec=fspec, among=among)
    cands.sort(key=lambda r: -(light_per_deg(r) or 0.0))
    if not cands:
        log("quick test: no meteor passes the filter" + (" among those the full layer placed" if use_full else ""))
        raise SystemExit("no meteor passes the filter")
    want = max(1, min(int(a.n), len(cands)))
    lam_med = full["summary"]["lam_med_per_deg"] if use_full else _lam_med(pick(sel, spec=dict(FILTER_DEFAULT, dedupe=False)), frames)
    sizes = (a.core_size, a.halo_size)
    log(f"quick test: the {want} brightest of {len(cands)} meteors chosen ({json.dumps(fspec)}), "
        f"glow sizes core x{sizes[0]:.2f}, halo x{sizes[1]:.2f}; "
        + ("among those the full layer placed" if use_full else "no full layer of this base yet: meteors tried until enough are placed"))
    jobs = [(r, frames[r["file"]], lens_of_frame(frames[r["file"]], lj), sizes, lam_med) for r in cands]
    nw = layer_workers(sizes[1], log)
    t0 = time.time()
    _stars_known(out, bj)
    with ThreadPoolExecutor(1) as side, _pool(run, nw) as ex:
        copies = side.submit(LV.ensure_base_levels, out, base_key(bj), bj["base"], LV.levels_for(bj["size"][0]), log)
        bid, reps, saved = _quick_blocks(ex, nw, jobs, want, qd, bj, log)
    MS.prune(out / "state", MS.state_tag(bj, out / "base_stars.npz"))
    placed = [x for x in reps if x.get("placed")]
    if use_full:
        p_ref, how = float(full["summary"]["p_ref"]), "the full layer's"
    else:   # from the test meteors' trail peaks and their brightness b relative to the median meteor (see P_REF_EST)
        p_ref = P_REF_KAPPA * float(np.median([x["peak_trail"] / max(x["glow"]["b"], 1e-6) for x in placed]))
        how = "estimated from the test meteors, as there is no full layer of this base yet (the full layer may look darker or brighter at the same Brightness)"
    copies.result()
    why = defaultdict(int)
    for x in reps:
        if not x.get("placed"):
            why[x["why"].split(":")[0] if x["why"].startswith("local") else x["why"][:60]] += 1
    summ = dict(want=want, placed=len(placed), tried=len(reps), candidates=len(cands), skipped_why=dict(why), p_ref=p_ref,
                p_ref_from=how, lam_med_per_deg=lam_med)
    _save_quick(qd, bj, bid, fspec, sizes, summ, reps, saved, time.time() - t0, log)
    log(f"quick test done: {len(placed)} meteors placed ({len(reps)} tried) in {time.time() - t0:.0f} s; brightness scale {how}")


def _quick_blocks(ex, nw, jobs, want, qd, bj, log):
    """Place the meteors of `jobs` in their order until `want` are placed (all of them: in any order, faster), and write
    their blocks to compose/quick/.  The old test is removed only once the new one is written (small files)."""
    import layerview as LV
    bid = LV.new_build_id()
    wr = LV.BlockWriter(qd, bid, LV.levels_for(bj["size"][0]))
    reps, n_placed, saved, t0 = [], 0, 0, time.time()
    every = want == len(jobs)
    if every:                                   # no meteor is made in vain: the workers write the blocks themselves
        ex.room[:] = [0] * len(ex.room)
        jobs = [(*j, (str(qd), bid)) for j in jobs]
    try:
        for i, (res, rep, how) in _place(ex, jobs, lambda: min(2 * nw, want - n_placed + nw), ordered=not every):
            reps.append((i, rep))
            saved += how == "read"
            if res is not None:
                rep["view"] = res if every else wr.add(res)
                n_placed += 1
                log(f"PROGRESS {n_placed}/{want} placed, {len(reps)} tried, {time.time() - t0:.0f} s")
                if n_placed >= want:
                    break
    finally:
        wr.close()
    if not n_placed:
        log(f"quick test: none of the {len(reps)} meteors tried could be placed on this base picture")
        raise SystemExit("no meteor could be placed")
    return bid, [rep for _, rep in sorted(reps, key=lambda x: x[0])], saved


def _save_quick(qd, bj, bid, fspec, sizes, summ, reps, saved, seconds, log):
    import layerview as LV
    W, H = bj["size"]
    summ = dict(summ, core_size=sizes[0], halo_size=sizes[1], from_saved=saved, seconds=round(seconds, 1))
    save_json(qd / "layer.json", dict(made=time.strftime("%Y-%m-%d %H:%M:%S"), base=bj["base"],
                                      view=dict(id=bid, size=[W, H], levels=LV.levels_for(W), base_key=base_key(bj), base_made=bj.get("made")),
                                      filters=fspec, glow=dict(core_size=sizes[0], halo_size=sizes[1]), summary=summ, meteors=reps))
    LV.cleanup(qd, bid, log)


def quick_again(ex, nw, inputs, sizes, log):
    """The meteors of the present quick test with new glow sizes.  Its meteors, size law and brightness scale stay, so
    only the glow changes on the page."""
    out, bj, sel, frames, lj = inputs
    qd = out / "quick"
    old = json.loads((qd / "layer.json").read_text(encoding="utf-8"))
    if old["base"] != bj["base"] or old["view"].get("base_made") != bj.get("made"):
        raise ValueError("the base picture was changed or solved again: press Test the glow")
    rows = {r["uid"]: r for r in sel["meteors"]}
    cands = [rows[m["uid"]] for m in old["meteors"] if m.get("placed") and m["uid"] in rows]
    if not cands:
        raise ValueError("the meteors of the test are no longer in the list: press Test the glow")
    t0, summ = time.time(), old["summary"]
    jobs = [(r, frames[r["file"]], lens_of_frame(frames[r["file"]], lj), sizes, summ["lam_med_per_deg"]) for r in cands]
    bid, reps, saved = _quick_blocks(ex, nw, jobs, len(jobs), qd, bj, lambda msg: None)
    _save_quick(qd, bj, bid, old["filters"], sizes, dict(summ, placed=sum(1 for x in reps if x.get("placed"))), reps, saved,
                time.time() - t0, log)


GLOW_IDLE_S = 300           # the helper of page 6b ends itself after this time without a request


def glowserver(a):
    """Helper of page 6b, started by app.py: keeps the workers running, so that a new glow size shows in 1-3 s.
    One JSON request per line on stdin, {"core_size": c, "halo_size": h}; one JSON answer per line on stdout.  It ends
    when stdin closes (the app was closed) or after GLOW_IDLE_S without a request.  {"ready": true}, only as the first
    request, starts the workers and makes nothing."""
    import queue
    import threading
    # Requests and answers move to handles of their own.  While a thread waits on the standard input itself, Windows
    # does not let new worker processes start (they hang or end at once).  Everything else printed goes to stderr.
    requests, answer = os.fdopen(os.dup(0), "r", encoding="utf-8"), os.fdopen(os.dup(1), "w", encoding="utf-8")
    nul = os.open(os.devnull, os.O_RDONLY)
    os.dup2(nul, 0)
    os.dup2(2, 1)
    os.close(nul)
    if os.name == "nt":                 # Python tells Windows about the new handles, but not in the packed app.  There Windows went on with the numbers of
        import ctypes                   # the old, closed ones.  A new file could get such a number; every new worker then received it as its "standard
        import msvcrt                   # input" and kept it open, and the finished layer file could not be renamed (in 1.0 and 1.1, now and then).
        k = ctypes.WinDLL("kernel32")
        k.SetStdHandle.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
        for n, fd in ((-10, 0), (-11, 1)):
            k.SetStdHandle(n & 0xffffffff, msvcrt.get_osfhandle(fd))
    run = Path(a.output)
    out = cdir(run)
    lines = queue.Queue()

    def read():
        for line in requests:
            lines.put(line)
        lines.put(None)
    threading.Thread(target=read, daemon=True).start()
    log = lambda msg: print(f"{time.strftime('%H:%M:%S')}  {msg}", flush=True)
    stamp = lambda: [(out / n).stat().st_mtime_ns for n in ("base.json", "base_stars.npz", "select.json", "measure.json", "lenses.json")]
    ex = inputs = seen = None
    nw = 0
    try:
        while True:
            try:
                line = lines.get(timeout=GLOW_IDLE_S)
            except queue.Empty:
                break
            if line is None:
                break
            t0 = time.time()
            try:
                q = json.loads(line)
                if q.get("ready"):                             # a size slider was taken hold of: only start the workers
                    seen, nw = stamp(), layer_workers(1.0, log)
                    ex, inputs = _pool(run, nw), _layer_inputs(run)
                    for _ in range(nw):
                        ex.submit(int)
                    answer.write('{"ok": true}\n')
                    answer.flush()
                    continue
                sizes = (float(q["core_size"]), float(q["halo_size"]))
                for last in (False, True):                      # a worker was ended (memory full?): once more with new ones
                    now, n = stamp(), layer_workers(sizes[1], log)
                    if ex is None or now != seen or n < nw:     # new inputs, or less memory: start the workers again
                        if ex is not None:
                            ex.shutdown()
                        ex, inputs, seen, nw = _pool(run, n), _layer_inputs(run), now, n
                    try:
                        quick_again(ex, nw, inputs, sizes, log)
                        break
                    except BrokenExecutor:
                        ex = None
                        if last:
                            raise RuntimeError("a worker process was ended, perhaps because the memory is full: try a smaller glow, or close other programs")
                res = dict(ok=True, seconds=round(time.time() - t0, 2))
                log(f"glow sizes core x{sizes[0]:.2f}, halo x{sizes[1]:.2f}: {res['seconds']} s")
            except (Exception, SystemExit) as err:
                traceback.print_exc()
                res = dict(error=str(err) or repr(err))
            answer.write(json.dumps(res) + "\n")
            answer.flush()
    finally:
        if ex is not None:
            ex.shutdown(cancel_futures=True)


def check_sheet(run, base_at, layer_at, placed, size, gain, gamma, p_ref, n=12, side=360):
    """Crops of the base around the brightest placed meteors: base | Screen with the layer (full resolution).
    base_at(x0, y0, x1, y1) gives the base (RGB in [0, 1]) and layer_at the linear layer of a region."""
    from PIL import Image, ImageDraw
    out = cdir(run)
    W, H = size
    picks = sorted(placed, key=lambda x: -x["light_base"])[:n]
    tiles = []
    for x in picks:
        bx0, by0, bx1, by1 = x["box"]
        cx, cy = (bx0 + bx1) // 2, (by0 + by1) // 2
        hs = max(side // 2, (max(bx1 - bx0, by1 - by0) + 40) // 2)
        x0, y0 = max(cx - hs, 0), max(cy - hs, 0)
        x1, y1 = min(cx + hs, W), min(cy + hs, H)
        b = np.clip(base_at(x0, y0, x1, y1), 0, 1)
        m = render_out(layer_at(x0, y0, x1, y1), gain, gamma, p_ref)
        pair = np.concatenate([b, np.full((b.shape[0], 6, 3), 1.0), screen(b, m)], 1)
        im = Image.fromarray((pair * 255).astype(np.uint8))
        sc = side / max(im.size[1], 1)
        im = im.resize((max(1, int(im.size[0] * sc)), side), Image.LANCZOS)
        ImageDraw.Draw(im).text((4, 4), f"{Path(x['file']).name} #{','.join(x['ids'])}  fit {x['local_fit']['n']} stars "
                                        f"{x['local_fit']['rms']:.2f} px", fill=(255, 255, 0))
        tiles.append(im)
    cols = 2
    rows = -(-len(tiles) // cols)
    wmax = max(t.size[0] for t in tiles)
    sheet = Image.new("RGB", (cols * wmax + 8, rows * (side + 6)), (20, 20, 20))
    for i, t in enumerate(tiles):
        sheet.paste(t, ((i % cols) * (wmax + 8), (i // cols) * (side + 6)))
    sheet.save(out / "layer_check.jpg", quality=88)


# ------------------------------------------------------------------------------------------------ main
def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("lenses")
    p.add_argument("--output", required=True)
    p.add_argument("--frames", type=int, default=6)
    p.add_argument("--redo", action="store_true")
    p.add_argument("--only", default="", help='only these cameras, as named in lenses.json: "EOS R6 24 mm;Z 8 14 mm"')
    p = sub.add_parser("measure")
    p.add_argument("--output", required=True)
    p.add_argument("--redo", action="store_true")
    p.add_argument("--only", type=int, default=0, help="test: first N frames only")
    p = sub.add_parser("select")
    p.add_argument("--output", required=True)
    p.add_argument("--tol", type=float, default=0, help="radiant within this many degrees of the great circle (default 0: 3, more for slow showers, see showers.py)")
    p.add_argument("--dup-deg", type=float, default=1.0, help="duplicates: great circles within this angle")
    p.add_argument("--dup-side", type=float, default=0.2, help="duplicates: or the shorter trail lies this close (deg) beside the longer one")
    p.add_argument("--gap-deg", type=float, default=0.5, help="duplicates: arcs overlap or are this close")
    p.add_argument("--window-min", type=float, default=180.0, help="duplicates: clock offsets searched within +- minutes")
    p = sub.add_parser("base")
    p.add_argument("--output", required=True)
    p.add_argument("--base", required=True, help="the base picture (TIFF 8/16-bit, PNG, JPEG); only read")
    p.add_argument("--stars", default="", help='two picked stars: "x,y,Name;x,y,Name" or "x,y,ra_deg,dec_deg;..." '
                   '(base pixels, centre of the top-left pixel = 0,0; RA/Dec J2000 in degrees)')
    p.add_argument("--tile", type=int, default=0, help="tile size in px (default: about 16 deg)")
    p = sub.add_parser("layer")
    p.add_argument("--output", required=True)
    p.add_argument("--shower", choices=("geminid", "shower", "other", "both"), default="both", help="other choices, such as the shower's code: --filters")
    p.add_argument("--min-deg", type=float, default=0.0)
    p.add_argument("--keep-duplicates", action="store_true")
    p.add_argument("--glow", type=float, default=1.0, help="size factor of both glows (1 = approved size, in base pixels)")
    p.add_argument("--core-size", type=float, default=1.0, help="size factor of the core glow")
    p.add_argument("--halo-size", type=float, default=1.0, help="size factor of the halo glow")
    p.add_argument("--filters", default="", help="JSON with FILTER_DEFAULT keys: the first view and the check sheet "
                   "(overrides --shower, --min-deg, --keep-duplicates); every meteor marked M or U is placed")
    for q in ("--trail", "--core", "--halo"):
        p.add_argument(q, type=float, default=1.0, help="strength of this part (1 = approved)")
    p.add_argument("--sat", type=float, default=1.0, help="colour saturation of the two glows: 0 grey, 1 approved")
    p.add_argument("--even", type=float, default=0.0, help="uniform brightness: 0 natural, 1 all meteors alike")
    p.add_argument("--colour", default="", help='white balance, JSON: {"match": true, "all": [temperature, tint], "cams": {"camera folder": [10, -5]}}')
    p.add_argument("--gain", type=float, default=1.0, help="brightness")
    p.add_argument("--gamma", type=float, default=1.0, help="stretch exponent of the layer")
    p.add_argument("--export", action="store_true", help="also write the 16-bit TIFF layer")
    p.add_argument("--only", type=int, default=0)
    p = sub.add_parser("quick")
    p.add_argument("--output", required=True)
    p.add_argument("--n", type=int, default=30, help="number of meteors (the brightest by light per degree of trail)")
    p.add_argument("--filters", default="", help="JSON with FILTER_DEFAULT keys: the meteors to choose from")
    p.add_argument("--core-size", type=float, default=1.0, help="size factor of the core glow")
    p.add_argument("--halo-size", type=float, default=1.0, help="size factor of the halo glow")
    p = sub.add_parser("glowserver", help="helper of page 6b: reads glow sizes on stdin (started by app.py)")
    p.add_argument("--output", required=True)
    p = sub.add_parser("export")
    p.add_argument("--output", required=True)
    p.add_argument("--filters", default="", help="JSON with FILTER_DEFAULT keys: the meteors written (default: all placed, one per duplicate)")
    p.add_argument("--name", default="", help="file name of the TIFF in the compose folder (default: from the settings); "
                   "a .json list of the meteors gets the same name")
    p.add_argument("--background", choices=("black", "transparent"), default="black",
                   help="black: RGB, for the Screen blend mode; transparent: RGB + opacity, for Normal or Screen")
    p.add_argument("--gain", type=float, default=1.0)
    p.add_argument("--gamma", type=float, default=1.0)
    for q in ("--trail", "--core", "--halo"):
        p.add_argument(q, type=float, default=1.0)
    p.add_argument("--sat", type=float, default=1.0)
    p.add_argument("--even", type=float, default=0.0)
    p.add_argument("--colour", default="")
    p = sub.add_parser("colours", help="read the white balance setting of the photos from their RAW files, for --colour with match")
    p.add_argument("--output", required=True)
    a = ap.parse_args()
    if verdicts.missing(a.output, a.cmd):
        raise SystemExit(verdicts.missing(a.output, a.cmd))
    try:
        {"lenses": lenses, "measure": measure, "select": select, "base": base, "layer": layer, "quick": quick, "glowserver": glowserver,
         "export": export, "colours": photo_colours}[a.cmd](a)
    except SystemExit:
        raise
    except Exception:
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
