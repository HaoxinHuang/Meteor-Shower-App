"""Find meteors in a folder of night-sky frames and copy the meteor frames to an output folder.

    python find_meteors.py run  --input <photo folder> --output <new folder>   [options]
    python find_meteors.py copy --output <same output folder>      (after editing the keep column)
    python find_meteors.py selftest

Steps of `run`:
  1. find the pictures (JPEG, TIFF or PNG; subfolders too) and read their camera data
  2. group them into sessions (same settings, no long break)
  3. measure how fast the stars move between frames (from the stars themselves)
  4. one pass over all frames: rate the sky (dark / twilight / cloudy / no light) and find
     streaks that appear in one frame only (frame minus its two neighbours)
  5. drop streaks that are not meteors: static, satellites and aircraft (they continue in
     the next frames), ground or cloud, blinking aircraft lights
  6. write frames.csv, streaks.csv, meteors.csv, summary.md and contact sheets (review/)
  7. copy each meteor frame, and its RAW file, to <output>/meteor_frames/ (or --copy-to)

The photo folder is only read, never changed.  The output folder is created if needed.
A stopped run continues where it stopped when started again with the same folders.
"""
import os
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")       # numpy must not start its own threads

import argparse
import csv
import json
import math
import shutil
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from mf import __version__                                    # noqa: E402
from mf import exif, filters, frames as fr, review, streaks as sk   # noqa: E402

CHUNK = 30
PARTLY_CLOUDY = 0.4                     # fewer stars than this share of the session's good frames
SEARCHED = ("dark", "dark, partly hidden", "partly cloudy")
MIN_EXPOSURE = 0.5          # s; shorter frames (daytime, tests) are not searched
OUTSIDE = "outside time range"


class Log:
    def __init__(self, path):
        self.fh = open(path, "a", encoding="utf-8")

    def __call__(self, msg):
        line = f"{time.strftime('%H:%M:%S')}  {msg}"
        print(line, flush=True)
        self.fh.write(line + "\n")
        self.fh.flush()


def workers(n):
    return max(1, n or min((os.cpu_count() or 2) - 1, 12))


def parse_time(s):
    for f in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, f)
        except ValueError:
            pass
    raise SystemExit(f"cannot read the time '{s}'; use YYYY-MM-DD HH:MM:SS")


def _exif_job(args):
    path, root = args
    return exif.read_exif(path, root)


def rate_pairs(n, most=15):
    """Which frames i (with i + 1) of a session of n frames the star motion is measured on.

    Up to `most` pairs, spread evenly inside the session; the session takes the median of their values.  (Version
    1.1 used three pairs, the first, the middle and the last.  In a session of 3005 frames both ends were bad:
    light on the scene at the start and twilight at the end gave 0.35 px/s in place of 0.10, and the wide window
    hid short faint meteors next to stars.)
    """
    if n < 2:
        return []
    k = min(most, n - 1)
    return sorted({int((j + 0.5) * (n - 1) / k) for j in range(k)})


def _rate_job(job):
    """Star motion (working px per second) from one pair of consecutive frames."""
    a, b, dt, scale, shape = job
    try:
        f = fr.shift_field(fr.load(a, scale, shape)[1], fr.load(b, scale, shape)[1])
        # the sky moves as one piece: a tile far above the others is not sky (black foreground: chance matches of 30-150 px)
        f = f[f <= 4 * np.median(f) + 2] if len(f) else f
        return float(np.percentile(f, 90)) / dt if len(f) >= 6 and dt > 0 else np.nan
    except Exception:
        return np.nan


def sky_states(recs, max_sky, min_star_share):
    """Rate the sky of every frame.  Star counts are compared within a session (same settings)."""
    by = defaultdict(list)
    for r in recs:
        if "n_stars" in r:
            by[r["session"]].append(r["n_stars"])
    ref = {k: np.percentile(v, 90) for k, v in by.items()}
    for r in recs:
        if r.get("error") or "n_stars" not in r:
            r["sky_state"] = "unreadable"
            continue
        share = r["n_stars"] / max(ref[r["session"]], 1.0)
        few = r["n_stars"] < max(30, min_star_share * ref[r["session"]])
        if (r.get("exposure_s") or 1.0) < MIN_EXPOSURE:
            r["sky_state"] = "exposure too short"
        elif r["sky_bg_8bit"] < 8 and few:
            r["sky_state"] = "no light"
        elif r["sky_bg_8bit"] > max_sky:
            r["sky_state"] = "twilight or bright sky"
        elif few:
            r["sky_state"] = "cloudy"
        elif share < PARTLY_CLOUDY:
            r["sky_state"] = "partly cloudy"
        elif r["sky_fraction"] < 0.94:
            r["sky_state"] = "dark, partly hidden"
        else:
            r["sky_state"] = "dark"
        r["searched"] = (r["sky_state"] in SEARCHED and r.get("neighbours", 0) > 0 and r.get("in_range", True))


def rank_dark(recs):
    ok = [r for r in recs if r.get("sky_state") == "dark" and np.isfinite(r.get("star_width_px", np.nan))
          and r.get("elong", 9) < 1.25]
    if not ok:
        return []
    rk = lambda v: np.argsort(np.argsort(v))
    s = (rk([-r["n_stars"] for r in ok]) + rk([r["star_width_px"] for r in ok]) + rk([r["sky_bg_8bit"] for r in ok]))
    order = np.argsort(s)
    for k, i in enumerate(order, 1):
        ok[i]["dark_rank"] = k
    return [ok[i] for i in order]


def write_csv(path, rows, keys):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, keys, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: (f"{v:.4g}" if isinstance(v, float) else v) for k, v in r.items()})


def run(a):
    t_start = time.time()
    inp, out = Path(a.input).expanduser().resolve(), Path(a.output).expanduser().resolve()
    if not inp.is_dir():
        raise SystemExit(f"input folder not found: {inp}")
    if out == inp or exif.inside(inp, out):
        raise SystemExit("the output folder must not be the photo folder or contain it")
    dest = Path(a.copy_to).expanduser().resolve() if a.copy_to else out / "meteor_frames"
    if exif.inside(dest, inp) or exif.inside(inp, dest):
        raise SystemExit("the --copy-to folder must lie outside the photo folder")
    out.mkdir(parents=True, exist_ok=True)
    work = out / "work"
    work.mkdir(exist_ok=True)
    (work / "settings.json").write_text(json.dumps(dict(input=str(inp), copy_to=str(dest)), indent=1), encoding="utf-8")
    log = Log(out / "run.log")
    nw = workers(a.workers)
    log(f"meteor finder {__version__}: input {inp}  output {out}  workers {nw}")

    # 1-2 pictures, camera data, sessions
    paths = exif.find_images(inp, exclude=out, recursive=not a.no_subfolders)
    if not paths:
        n_raw = exif.count_raw(inp, recursive=not a.no_subfolders)
        raise SystemExit(f"no pictures found in {inp}" + (f" ({n_raw} RAW files found)" if n_raw else ""))
    n_prev = sum(exif.is_raw(p) for p in paths)
    log(f"{len(paths)} pictures found" + (f" ({n_prev} RAW files without a JPEG: their stored preview is used)" if n_prev else "")
        + "; reading camera data")
    with ProcessPoolExecutor(nw) as ex:
        rows = list(ex.map(_exif_job, [(p, inp) for p in paths], chunksize=32))
    bad = [r for r in rows if r.get("error")]
    rows = [r for r in rows if not r.get("error")]
    t_lo = parse_time(a.start) if a.start else None
    t_hi = parse_time(a.end) if a.end else None
    inr = lambda r: (t_lo is None or r["time"] >= t_lo) and (t_hi is None or r["time"] <= t_hi)
    if not any(inr(r) for r in rows):
        raise SystemExit("no readable pictures in the chosen time range")
    if t_lo or t_hi:
        # keep two frames on each side of the time range: they are read as neighbours, not searched
        keep = []
        for s in exif.sessions(rows):
            idx = [i for i, r in enumerate(s) if inr(r)]
            if idx:
                keep += s[max(idx[0] - 2, 0): idx[-1] + 3]
        rows = keep
    for r in rows:
        r["in_range"] = inr(r)
    no_time = sum(r["time_source"] != "exif" for r in rows)
    if no_time:
        log(f"warning: {no_time} pictures have no camera time; the file time is used")
    sess = exif.sessions(rows)
    for s in sess:
        for i, r in enumerate(s):
            r["nb_key"] = "|".join(s[j]["file"] for j in (i - 1, i + 1) if 0 <= j < len(s))
    n_in = sum(r["in_range"] for r in rows)
    log(f"{n_in} pictures in {len(sess)} sessions"
        + (f" (and {len(rows) - n_in} next to the time range, read as neighbours only)" if len(rows) > n_in else "")
        + f"; {len(bad)} unreadable")

    # 3 star motion per session
    jobs, owner = [], []
    for k, s in enumerate(sess):
        scale = fr.working_scale(s[0]["w"], s[0]["h"])
        shape = fr.work_shape(s[0]["w"], s[0]["h"], scale)
        for r in s:
            r["scale"], r["work_h"], r["work_w"] = scale, shape[0], shape[1]
        dts = np.diff([r["time"].timestamp() for r in s])
        step = float(np.median(dts)) if len(dts) else np.nan
        for r in s:
            r["step_s"], r["t_exp"] = step, r.get("exposure_s") or np.nan
        for i in rate_pairs(len(s)):
            jobs.append((s[i]["path"], s[i + 1]["path"], dts[i], scale, shape))
            owner.append(k)
    with ProcessPoolExecutor(nw) as ex:
        rates = list(ex.map(_rate_job, jobs))
    rate = defaultdict(list)
    for k, v in zip(owner, rates):
        if np.isfinite(v):
            rate[k].append(v)
    all_rates = [v for vs in rate.values() for v in vs]
    fallback = float(np.median(all_rates)) if all_rates else 0.15
    for k, s in enumerate(sess):
        v = float(np.median(rate[k])) if rate[k] else fallback
        for i, r in enumerate(s):
            gaps = [abs((s[j]["time"] - r["time"]).total_seconds()) for j in (i - 1, i + 1) if 0 <= j < len(s)]
            t_e = r.get("exposure_s") or 0.0
            r["star_rate_px_s"] = v
            r["d_px"] = int(math.ceil(v * (max(gaps) + t_e))) + 1 if gaps else 2
        if len(s) > 1:
            log(f"session {k}: {len(s)} frames {s[0]['time']:%Y-%m-%d %H:%M}-{s[-1]['time']:%H:%M}, "
                f"{s[0].get('exposure_s')} s, ISO {s[0].get('iso') or '?'}, every {s[0]['step_s']:.0f} s; star motion "
                f"{v:.3f} px/s{'' if rate[k] else ' (not measured: value of other sessions)'}, window d = {s[len(s)//2]['d_px']} px")

    # 4 one pass over all frames (cached in work/frames.jsonl, so a stopped run can continue)
    cache_path = work / "frames.jsonl"
    cache = {}
    if cache_path.exists():
        for line in open(cache_path, encoding="utf-8"):
            try:
                c = json.loads(line)
                cache[c["path"]] = c
            except json.JSONDecodeError:
                pass
    stamp = lambda r: f"{Path(r['path']).stat().st_size}|{r['nb_key']}"      # same file, same neighbours
    jobs = []
    for s in sess:
        ps = [r["path"] for r in s]
        d = [r["d_px"] for r in s]
        todo = [i for i, r in enumerate(s) if not (r["path"] in cache and cache[r["path"]].get("stamp") == stamp(r)
                                                   and cache[r["path"]].get("d_px") == r["d_px"])]
        i = 0
        while i < len(todo):                       # runs of consecutive frames still to do
            j = i
            while j + 1 < len(todo) and todo[j + 1] == todo[j] + 1 and todo[j + 1] - todo[i] < CHUNK:
                j += 1
            jobs.append((ps, todo[i], todo[j] + 1, d, s[0]["scale"], (s[0]["work_h"], s[0]["work_w"])))
            i = j + 1
    n_todo = sum(j[2] - j[1] for j in jobs)
    log(f"frame pass: {n_todo} frames to read ({len(rows) - n_todo} done before)")
    by_path = {r["path"]: r for r in rows}
    t0, done = time.time(), 0
    last = t0 - 45
    if jobs:
        with ProcessPoolExecutor(nw) as ex, open(cache_path, "a", encoding="utf-8") as fh:
            for res in ex.map(sk.run_chunk, jobs):
                for rec in res:
                    rec["stamp"] = stamp(by_path[rec["path"]])
                    rec["d_px"] = by_path[rec["path"]]["d_px"]
                    cache[rec["path"]] = rec
                    fh.write(json.dumps(rec) + "\n")
                fh.flush()
                done += len(res)
                el = time.time() - t0
                if done == n_todo or time.time() - last > 60:
                    last = time.time()
                    log(f"  {done}/{n_todo} frames, {el / 60:.1f} min, about {el / done * (n_todo - done) / 60:.0f} min left")
    for r in rows:
        c = cache.get(r["path"], {})
        r.update({k: v for k, v in c.items() if k not in ("path", "stamp")})
    sky_states(rows, a.max_sky, a.min_star_share)
    ranked = rank_dark([r for r in rows if r["in_range"]])

    # 5 filters
    streak_rows = []
    for r in rows:
        for s in r.get("streaks", []):
            q = dict(s)
            q.update(file=r["file"], path=r["path"], time=r["time"].strftime("%Y-%m-%d %H:%M:%S"), session=r["session"],
                     pos=r["pos"], step_s=r["step_s"], t_exp=r["t_exp"], scale=r["scale"], work_h=r["work_h"],
                     work_w=r["work_w"], searched=r.get("searched", False), sky_state=r.get("sky_state"))
            if not r.get("in_range", True):
                q["label"] = OUTSIDE                     # used by the static and moving tests only
            elif not r.get("neighbours"):
                q["label"] = "no neighbour frame"
            elif r.get("neighbours") == 1:
                q["note"] = "only one neighbour frame (start or end of a session)"
            streak_rows.append(q)
    sc = sess[0][0]["scale"] if sess else 2
    streak_rows = filters.join(streak_rows, sc)
    filters.label_geometry(streak_rows, sc)
    cand = [r for r in streak_rows if not r["label"]]
    log(f"{len(streak_rows)} streaks; {len(cand)} left for the pixel tests: "
        + ", ".join(f"{k} {v}" for k, v in Counter(r['label'] for r in streak_rows if r['label']).most_common()))
    pos_path = {(r["session"], r["pos"]): r["path"] for r in rows}
    todo = defaultdict(lambda: defaultdict(list))
    for cid, r in enumerate(cand):
        s = sess[r["session"]]
        k0, i = r["session"], r["pos"]
        S = r["scale"]
        p0 = (np.array([r["x0"], r["y0"]]) - (S - 1) / 2) / S
        p1 = (np.array([r["x1"], r["y1"]]) - (S - 1) / 2) / S
        Lw = max(np.hypot(*(p1 - p0)), 4.0)
        ratio = r["step_s"] / r["t_exp"] if np.isfinite(r["step_s"] or np.nan) and (r["t_exp"] or 0) > 0 else 1.0
        task = (p0 + p1) / 2, (p1 - p0) / Lw, Lw, ratio
        todo[k0][i].append((cid, 0, *task))
    jobs = []
    for k0, per in todo.items():
        s = sess[k0]
        js = sorted(per)
        for c in range(0, len(js), 25):
            part = js[c:c + 25]
            jobs.append(([r["path"] for r in s], part, [r["d_px"] for r in s], s[0]["scale"],
                         (s[0]["work_h"], s[0]["work_w"]), {j: per[j] for j in part}))
    res = defaultdict(dict)
    t0 = time.time()
    with ProcessPoolExecutor(nw) as ex:
        for o in ex.map(filters.run_pixel_tests, jobs):
            for cid, k, lev, noise, t_at, feats in o:
                res[cid][k] = (lev, noise, t_at, feats)
    for cid, r in enumerate(cand):
        filters.decide_pixel(r, res[cid])
    log(f"pixel tests {time.time() - t0:.0f} s: " + ", ".join(f"{k} {v}" for k, v in Counter(r['label'] for r in cand).most_common()))

    # 6 tables, sheets, summary
    for r in rows:
        r["time"] = r["time"].strftime("%Y-%m-%d %H:%M:%S") if isinstance(r["time"], datetime) else r["time"]
    rows = [r for r in rows if r["in_range"]]
    ranked = [r for r in ranked if r["in_range"]]
    streak_rows = [r for r in streak_rows if r["label"] != OUTSIDE]
    meteors = sorted([r for r in streak_rows if r["label"] == "meteor"], key=lambda r: (r["time"], r["file"]))
    for k, r in enumerate(meteors, 1):
        r["id"], r["keep"] = k, "yes"
    for r in streak_rows:
        r.setdefault("id", "")
        p = pos_path.get((r["session"], r["pos"] - 1)), pos_path.get((r["session"], r["pos"] + 1))
        r["prev_path"], r["next_path"] = p
    fkeys = ["file", "time", "session", "exposure_s", "iso", "fnumber", "focal_mm", "sky_state", "searched", "dark_rank",
             "n_stars", "star_width_px", "elong", "sky_bg_8bit", "sky_fraction", "neighbours", "star_rate_px_s", "d_px",
             "n_streaks", "n_meteors", "model", "lens", "time_source"]
    nm = Counter(r["file"] for r in meteors)
    for r in rows:
        r["n_streaks"], r["n_meteors"] = len(r.get("streaks", [])), nm.get(r["file"], 0)
    write_csv(out / "frames.csv", sorted(rows, key=lambda r: (r["time"], r["file"])), fkeys)
    skeys = ["id", "keep", "file", "time", "label", "note", "x0", "y0", "x1", "y1", "length_px", "width_px", "peak_snr",
             "mean_snr", "light", "r", "g", "b", "pieces", "star_density", "continuation_ratio", "continuation_z", "n_flash", "red_spread", "sky_state"]
    write_csv(out / "meteors.csv", meteors, skeys)
    write_csv(out / "streaks.csv", sorted(streak_rows, key=lambda r: (r["time"], r["file"])), skeys)
    write_csv(out / "dark_frames.csv", ranked[:50], ["dark_rank"] + [k for k in fkeys if k != "dark_rank"])

    rv = out / "review"
    rv.mkdir(exist_ok=True)
    sheet_jobs = []
    per = 12
    for c in range(0, len(meteors), per):
        sheet_jobs.append((meteors[c:c + per], rv / f"meteors_{c // per + 1:03d}.jpg",
                           f"Meteors #{c + 1}-{min(c + per, len(meteors))} of {len(meteors)}"))
    rng = np.random.default_rng(1)
    for lab in ("blinking lights", "moving (faint)", "moving", "ground/cloud", "static"):
        g = [r for r in streak_rows if r["label"] == lab]
        if g:
            pick = sorted(rng.choice(len(g), min(len(g), 12), replace=False))
            sheet_jobs.append(([g[i] for i in pick], rv / f"rejected_{lab.replace('/', '_').replace(' ', '_').replace('(', '').replace(')', '')}.jpg",
                               f"Rejected as '{lab}': {min(len(g), 12)} of {len(g)} (sample)"))
    log(f"making {len(sheet_jobs)} contact sheets in {rv}")
    with ProcessPoolExecutor(nw) as ex:
        list(ex.map(review.sheet_rows, sheet_jobs))

    # 7 copies
    if a.no_copy:
        copied = []
        log("no copies made (--no-copy); after the check by eye run: find_meteors.py copy --output <this folder>")
    else:
        copied = copy_meteor_frames(out, meteors, rows, with_raw=not a.no_raw, log=log, dest=dest)
    best = ranked[0] if ranked else None
    if best and not a.no_best_copy:
        review.copy_frame(best["path"], out / "best_dark_frame", with_raw=not a.no_raw)
    write_summary(out, inp, rows, sess, streak_rows, meteors, ranked, copied, bad, time.time() - t_start)
    log(f"done in {(time.time() - t_start) / 60:.1f} min: {len(meteors)} meteors in {len(nm)} frames; "
        f"best dark frame {best['file'] if best else 'none'}; see {out / 'summary.md'}")


def copy_meteor_frames(out, meteors, rows, with_raw=True, log=print, dest=None):
    keep = [r for r in meteors if str(r.get("keep", "yes")).strip().lower() in ("yes", "y", "1", "true")]
    paths = {}
    for r in keep:
        paths[r["path"]] = r["file"]
    names = Counter(Path(p).name for p in paths)
    own = dest is None or Path(dest) == out / "meteor_frames"
    dest = out / "meteor_frames" if dest is None else Path(dest)
    log(f"copying {len(paths)} meteor frames" + (" and their RAW files" if with_raw else "") + f" to {dest}")
    copied = []
    for p, f in paths.items():
        pre = (Path(f).parent.name + "_") if names[Path(p).name] > 1 and Path(f).parent.name else ""
        copied += review.copy_frame(p, dest, with_raw=with_raw, prefix=pre)
    kept = set(copied)
    # files copied by an earlier run that are no longer kept; in a folder given by --copy-to only
    # the files listed in work/copied.txt are touched, never other files of the user
    lst = out / "work" / "copied.txt"
    before = set(lst.read_text(encoding="utf-8").split("\n")) - {""} if lst.exists() else set()
    if own and dest.exists():
        before |= {q.name for q in dest.iterdir() if q.is_file()}
    old = [dest / n for n in sorted(before - kept) if (dest / n).is_file()]
    lst.parent.mkdir(exist_ok=True)
    lst.write_text("\n".join(sorted(kept)), encoding="utf-8")
    if old:
        aside = out / "not_meteor_frames"
        aside.mkdir(exist_ok=True)
        for q in old:
            shutil.move(str(q), str(aside / q.name))
        log(f"moved {len(old)} files that are no longer kept to {aside}")
    log(f"copied {len(paths)} meteor frames ({len(copied)} files with RAW) to {dest}")
    return copied


def write_summary(out, inp, rows, sess, streak_rows, meteors, ranked, copied, bad, secs):
    st = Counter(r.get("sky_state", "unreadable") for r in rows)
    lab = Counter(r["label"] for r in streak_rows)
    L = [f"# Meteor search: {inp}", "",
         f"Run of {datetime.now():%Y-%m-%d %H:%M}, {secs / 60:.1f} min. {len(rows)} pictures in {len(sess)} sessions"
         + (f", {len(bad)} unreadable" if bad else "") + ".", "",
         "## Result", "",
         f"- **{len(meteors)} meteor streaks in {len({r['file'] for r in meteors})} frames.** "
         + ("The frames are not copied yet (`--no-copy`). " if not copied else "The frames are copied (with their RAW files); see `run.log` for the folder. ")
         + "Contact sheets: `review/meteors_*.jpg`; table: `meteors.csv`.",
         "- These are candidates from an automatic test. Check the contact sheets by eye before using a count.",
         ]
    if ranked:
        b = ranked[0]
        L.append(f"- **Best dark frame: {b['file']}** ({b['time']}): {b['n_stars']} stars, star width "
                 f"{b['star_width_px']:.2f} px (working scale), sky level {b['sky_bg_8bit']:.1f} of 255. "
                 "Copied to `best_dark_frame/`; the next 49 are in `dark_frames.csv`.")
    L += ["", "## Frames", "", "| sky | frames |", "|---|---|"] + [f"| {k} | {v} |" for k, v in st.most_common()]
    L += ["", "Only frames rated *dark*, *dark, partly hidden* or *partly cloudy* that have a neighbour frame are searched.", "",
          "## Streaks", "", "| label | streaks |", "|---|---|"] + [f"| {k} | {v} |" for k, v in lab.most_common()]
    L += ["", "Rejected streaks have samples in `review/rejected_*.jpg`; all streaks are in `streaks.csv`.", "",
          "## Sessions", "", "| # | first frame | time | frames | exposure | ISO | every | star motion | meteors |",
          "|---|---|---|---|---|---|---|---|---|"]
    nm = Counter(r["session"] for r in meteors)
    for k, s in enumerate(sess):
        s = [r for r in s if r.get("in_range", True)]
        if not s:
            continue
        L.append(f"| {k} | {s[0]['file']} | {s[0]['time']} - {str(s[-1]['time'])[11:]} | {len(s)} | {s[0].get('exposure_s')} s | "
                 f"{s[0].get('iso') or ''} | {s[0]['step_s']:.0f} s | {s[0]['star_rate_px_s']:.3f} px/s | {nm.get(k, 0)} |"
                 if len(s) > 1 else f"| {k} | {s[0]['file']} | {s[0]['time']} | 1 | {s[0].get('exposure_s')} s | "
                 f"{s[0].get('iso') or ''} | - | - | not searched (single frame) |")
    L += ["", "## How to read this", "",
          "- A meteor is a streak in one frame only. Satellites and aircraft also make streaks, but they continue in the "
          "frames before and after, or they blink. Faint satellite flashes in one frame cannot be told from faint meteors.",
          "- To drop a false meteor: set `keep` to `no` in `meteors.csv`, then run `python find_meteors.py copy --output <this folder>`.",
          ""]
    (out / "summary.md").write_text("\n".join(L), encoding="utf-8")


def copy_cmd(a):
    out = Path(a.output).expanduser().resolve()
    rows = list(csv.DictReader(open(out / "meteors.csv", encoding="utf-8")))
    frames = {r["file"]: r for r in csv.DictReader(open(out / "frames.csv", encoding="utf-8"))}
    log = Log(out / "run.log")
    src, dest = None, None
    st = out / "work" / "settings.json"
    if st.exists():
        js = json.loads(st.read_text(encoding="utf-8"))
        src, dest = Path(js["input"]), Path(js["copy_to"])
    else:
        for line in open(out / "run.log", encoding="utf-8"):
            if "input " in line and "  output " in line:
                src = Path(line.split("input ", 1)[1].split("  output ")[0])
    if src is None:
        raise SystemExit("cannot find the photo folder in run.log")
    if a.copy_to:
        dest = Path(a.copy_to).expanduser().resolve()
        if exif.inside(dest, src):
            raise SystemExit("the --copy-to folder must lie outside the photo folder")
        js = dict(input=str(src), copy_to=str(dest))
        st.parent.mkdir(exist_ok=True)
        st.write_text(json.dumps(js, indent=1), encoding="utf-8")
    for r in rows:
        r["path"] = str(src / r["file"])
    copy_meteor_frames(out, rows, list(frames.values()), with_raw=not a.no_raw, log=log, dest=dest)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="search a folder")
    r.add_argument("--input", required=True, help="folder with the night-sky pictures (only read)")
    r.add_argument("--output", required=True, help="folder for the results (created if needed)")
    r.add_argument("--start", help="first time to search, YYYY-MM-DD HH:MM:SS (camera time)")
    r.add_argument("--end", help="last time to search")
    r.add_argument("--workers", type=int, default=0, help="parallel processes (default: CPU cores - 1, at most 12)")
    r.add_argument("--max-sky", type=float, default=40.0, help="sky level (0-255) above which a frame counts as twilight")
    r.add_argument("--min-star-share", type=float, default=0.10,
                   help="a frame with fewer stars than this share of its session's good frames counts as cloudy "
                        "and is not searched (between this and 0.4: partly cloudy, searched)")
    r.add_argument("--no-subfolders", action="store_true", help="do not look into subfolders")
    r.add_argument("--no-raw", action="store_true", help="do not copy the RAW files next to the meteor frames")
    r.add_argument("--no-best-copy", action="store_true", help="do not copy the best dark frame")
    r.add_argument("--copy-to", help="folder for the copies of the meteor frames (default <output>/meteor_frames)")
    r.add_argument("--no-copy", action="store_true", help="make no copies now (copy after the check by eye)")
    c = sub.add_parser("copy", help="copy again after editing the keep column of meteors.csv")
    c.add_argument("--output", required=True)
    c.add_argument("--copy-to", help="folder for the copies (default: as in the run)")
    c.add_argument("--no-raw", action="store_true")
    sub.add_parser("selftest", help="make synthetic frames and check that the search works")
    a = ap.parse_args()
    if a.cmd == "run":
        run(a)
    elif a.cmd == "copy":
        copy_cmd(a)
    else:
        from mf import selftest
        sys.exit(selftest.main(HERE))


if __name__ == "__main__":
    main()
