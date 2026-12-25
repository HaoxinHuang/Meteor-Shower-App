"""The meteor finder, run for the app.  Started by app.py as a separate process; also usable by hand.

    python finder_job.py scan   --input DIR --output RUN [--workers N]
    python finder_job.py run    --input DIR --output RUN [--start T] [--end T] [--workers N] [--max-sky V] [--min-star-share S]
    python finder_job.py strips --output RUN [--workers N] [--redo]
    python finder_job.py copy   --output RUN --copy-to DIR [--include M,U[,unchecked]]

The finder (..\\meteor_finder, version 1.2) is used as it is.  Four of its functions are replaced here (and the
reading of pictures of more cameras in cameras.py),
when this file is imported, so the finder's worker processes get the same replacements (Windows starts
workers by importing the main script again):

- exif.read_exif also records the camera: the model, plus the serial number when the picture carries one
  (EXIF BodySerialNumber; the RAW previews of the Olympus, Canon and Sony carry none, then the model alone
  names the camera).
- exif.sessions sorts the frames by camera body, then by time, and starts a new session when the body
  changes.  Why: the search compares each frame with the frame before and after it, so both neighbours must
  come from the same camera.  The finder itself sorts by time only; two cameras shooting side by side would
  alternate, every frame would start a new session, and nothing would be searched.  A body is the model
  (+ serial, when the picture carries one); when the frames of one model, in time order, keep switching
  between folders, each folder is taken as a body (put each body's files in its own subfolder: their previews
  carry no serial number).  Folders of one body (a card rolling over from 100CANON to 101CANON, a part moved
  to another folder) stay one body, so the sessions are the finder's own: on F:\\Geminid\\cannon_1 the app
  gives the same 1419 streaks and 234 candidates as the finder alone.
- exif.find_images leaves out copies of the same picture in other folders (same name, size, first and last
  64 kB), for example a _filter folder or an older subset inside the chosen folder: each frame is searched once.
- filters.join and filters.label_geometry are called once per working scale.  The finder passes the scale
  of its first session to them for all streaks; with mixed cameras (Olympus previews are searched at
  scale 1, Canon R6 and Sony A7C II previews at scale 2) the tolerances of the other cameras would be
  wrong by a factor 2.  Both filters compare streaks only within one frame or one session, and a session
  has one scale, so the split gives the same result as searching each camera alone.
- write_csv: when the finder writes meteors.csv, the app also writes app/candidates.json with what the
  review page needs (the frames before and after, the working scale, the camera).
- the steps after the frame pass (joining and labelling streaks, pixel tests, contact sheets): fasttests.py, the same results faster.

The photo folder is only read.
"""
import csv
import hashlib
import json
import os
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
HERE = Path(__file__).resolve().parent
FINDER = HERE.parent / "meteor_finder"
sys.path.insert(0, str(FINDER))
sys.path.insert(0, str(HERE))

import cameras                                # noqa: E402  (first: it extends the finder's picture reading)
import fastframes                             # noqa: E402,F401  (then: the search up to the streaks, faster)
import find_meteors as fm                     # noqa: E402
import fasttests                              # noqa: E402  (the steps after the frame pass, faster; before filters.join is taken below)
from mf import exif, filters                  # noqa: E402
from PIL import Image                         # noqa: E402
import strips                                 # noqa: E402
import verdicts                               # noqa: E402

ProcessPoolExecutor = fastframes.Pool         # one set of worker processes for all steps
exif_find_images = exif.find_images
_read_exif, _join, _label_geometry, _write_csv = exif.read_exif, filters.join, filters.label_geometry, fm.write_csv
SERIAL_TAG = 0xA431                           # EXIF BodySerialNumber
OUT_DIR = None                                # set in main(); cameras.json is written there
FILE_CAMERA = {}
WARNINGS = []
DEVELOPED = set()              # files without a large preview (cameras.develop)
SHORT_DEVELOPED = 16           # working px: in their pictures the noise makes rows of 13-15 px, about one in four frames; previews: 12.5
SEC_DEVELOP = 0.35                            # s more when the RAW data must be developed (45 megapixels)
SEC_PER_FRAME = 0.06                          # s of wall time per frame with 12 workers, all steps (measured: 11,035 frames in 537 s, 0.049, on a quiet PC; version 1.1: 0.30)


def say(msg):
    print(f"{time.strftime('%H:%M:%S')}  {msg}", flush=True)


# ------------------------------------------------------------------ replacements of finder functions
def camera_name(model, serial):
    model = (model or "").strip() or "unknown camera"
    return f"{model} #{serial}" if serial else model


def read_serial(path):
    try:
        p = Path(path)
        im = cameras._preview(p) if exif.is_raw(p) else Image.open(p)
        if im is None or exif.is_raw(p) and max(im.size) < cameras.MIN_PREVIEW:
            return exif._text(cameras.file_exif(p).get("serial"))
        with im:
            e = im.getexif()
            s = e.get_ifd(0x8769).get(SERIAL_TAG) or e.get(SERIAL_TAG)
        return exif._text(s) or ""
    except Exception:
        return ""


def read_exif_plus(path, root):
    cameras.held = {}                         # the preview is taken from the file once: _read_exif and read_serial both look at it
    try:
        row = _read_exif(path, root)
        serial = "" if row.get("error") else read_serial(path)
    finally:
        cameras.held = None
    if not row.get("error"):
        row["serial"] = serial
        row["camera"] = camera_name(row.get("model"), row["serial"])
        row["folder"] = str(Path(row["file"]).parent)
    return row


def body_of(rows):
    """Which camera body took each frame: the camera name, plus the folder only when the frames of that camera,
    in time order, keep switching between folders (two bodies of one model shooting side by side, each in its own
    subfolder).  One body whose frames lie in several folders (a card rolling over from 100CANON to 101CANON,
    or a part moved into another folder) switches only a few times and stays one body, so its sessions are
    the finder's own."""
    by_cam = defaultdict(list)
    for r in rows:
        by_cam[r.get("camera", "")].append(r)
    split = set()
    for cam, rs in by_cam.items():
        rs = sorted(rs, key=lambda r: (r["time"], r["file"]))
        switches = sum(a.get("folder") != b.get("folder") for a, b in zip(rs, rs[1:]))
        if switches >= max(10, 0.1 * len(rs)):
            split.add(cam)
    for r in rows:
        r["body"] = r.get("folder", "") if r.get("camera", "") in split else ""
    return split


_find_images = exif.find_images if sys.platform != "darwin" else lambda root, **k: [p for p in exif_find_images(root, **k) if not hidden(p, root)]
DUPLICATES = []


def hidden(p, root):
    """In a folder whose name begins with a dot.  macOS keeps such folders on every drive and memory card: .Trashes holds the photos that were
    thrown away.  (Only asked on a Mac.)"""
    return any(x.startswith(".") for x in Path(p).relative_to(root).parts)


def _signature(p, size, n=65536):
    with open(p, "rb") as fh:
        a = fh.read(n)
        fh.seek(max(0, size - n))
        return hashlib.sha1(a + fh.read(n)).hexdigest()


def find_images_unique(root, exclude=None, recursive=True, raw=True):
    """exif.find_images, with copies of the same picture in other folders left out (for example a _filter folder
    or an older subset folder inside the chosen folder).  Copies: same file name, same size, same first and last
    64 kB.  The copy kept is the one in the folder with more pictures (not in a _filter folder)."""
    paths = _find_images(root, exclude=exclude, recursive=recursive, raw=raw)
    by, twice = defaultdict(list), Counter(p.name.lower() for p in paths)
    for p in paths:
        if twice[p.name.lower()] > 1:                  # a name that occurs once has no copy: its size need not be read
            by[(p.name.lower(), p.stat().st_size)].append(p)
    n_in = Counter(p.parent for p in paths)
    drop = set()
    DUPLICATES.clear()
    for (_, size), ps in by.items():
        if len(ps) < 2:
            continue
        same = defaultdict(list)
        for p in ps:
            same[_signature(p, size)].append(p)
        for g in same.values():
            if len(g) < 2:
                continue
            keep = min(g, key=lambda p: (p.parent.name.lower().endswith("_filter"), -n_in[p.parent], str(p).lower()))
            for p in g:
                if p != keep:
                    drop.add(p)
                    DUPLICATES.append(dict(copy=str(Path(p).relative_to(root)), kept=str(Path(keep).relative_to(root))))
    if drop:
        say(f"{len(drop)} pictures are copies of pictures in other folders (same name, size and content); "
            f"each is searched once, for example {DUPLICATES[0]['copy']} = {DUPLICATES[0]['kept']}")
    return [p for p in paths if p not in drop]


def sessions_by_camera(rows):
    """exif.sessions, with the camera body as the first sort key and as part of the session key."""
    rows = [r for r in rows if "time" in r and not r.get("error")]
    split = body_of(rows)
    rows.sort(key=lambda r: (r.get("camera", ""), r.get("body", ""), r["time"], r["file"]))
    if not rows:
        return []
    key = lambda r: (r.get("camera"), r.get("body"), r.get("exposure_s"), r.get("iso"), r.get("w"), r.get("h"), r.get("orient"))
    out, cur = [], [rows[0]]
    overlap = Counter()
    for a, b in zip(rows, rows[1:]):
        t_exp = a.get("exposure_s") or 1.0
        gap = (b["time"] - a["time"]).total_seconds()
        if key(a) == key(b) and t_exp >= 1.0 and gap < 0.5 * t_exp and a.get("folder") == b.get("folder"):
            overlap[(a.get("camera"), a.get("folder"))] += 1        # one body cannot start a frame before the last one ends
        if key(a) != key(b) or gap > max(3 * t_exp + 10, 40):
            out.append(cur)
            cur = []
        cur.append(b)
    out.append(cur)
    for k, s in enumerate(out):
        for i, r in enumerate(s):
            r["session"], r["pos"] = k, i
    for r in rows:
        FILE_CAMERA[r["file"]] = r.get("camera", "unknown camera")
        if r.get("format") == "developed from the RAW data":
            DEVELOPED.add(r["file"])
    WARNINGS[:] = [f"{c} in folder '{f or '.'}': {n} frames start less than half an exposure after the previous one; "
                   "two cameras of the same model seem to be mixed here. Put each camera's files in its own subfolder."
                   for (c, f), n in overlap.items() if n >= 3]
    WARNINGS.extend(f"{c}: in time order the frames keep switching between folders, so each folder is taken as a "
                    "separate body of this model (searched on its own)." for c in sorted(split))
    if OUT_DIR is not None:
        cams = defaultdict(list)
        for r in rows:
            cams[r.get("camera", "unknown camera")].append(r["file"])
        warn = list(WARNINGS)
        for w in warn:
            say("warning: " + w)
        info = dict(cameras={c: len(f) for c, f in cams.items()},
                    file_camera={f: c for c, fs in cams.items() for f in fs},
                    sessions=[dict(session=k, camera=s[0].get("camera"), folder=s[0].get("folder"), frames=len(s),
                                   first=s[0]["file"], start=str(s[0]["time"]), end=str(s[-1]["time"])) for k, s in enumerate(out)],
                    warnings=warn)
        (Path(OUT_DIR) / "cameras.json").write_text(json.dumps(info, indent=1), encoding="utf-8")
    return out


def _by_scale(rows):
    g = defaultdict(list)
    for r in rows:
        g[r.get("scale")].append(r)
    return g


def join_by_scale(rows, scale):
    out = []
    for s, grp in _by_scale(rows).items():
        out += _join(grp, s if s else scale)
    return out


def label_geometry_by_scale(rows, scale):
    fasttests.STREAKS = rows
    for s, grp in _by_scale(rows).items():
        _label_geometry(grp, s if s else scale)
        for r in grp:
            if not r["label"] and r["file"] in DEVELOPED and r["length_px"] < SHORT_DEVELOPED * (s if s else scale):
                r["label"] = "too short"
    return rows


def write_csv_plus(path, rows, keys):
    _write_csv(path, rows, keys)
    if Path(path).name == "meteors.csv" and OUT_DIR is not None:
        write_candidates(Path(OUT_DIR), rows)


exif.read_exif = read_exif_plus
exif.sessions = sessions_by_camera
exif.find_images = find_images_unique
filters.join = join_by_scale
filters.label_geometry = label_geometry_by_scale
fm.write_csv = write_csv_plus


# ------------------------------------------------------------------ candidates for the review page
CAND_KEYS = ("id", "file", "time", "label", "note", "x0", "y0", "x1", "y1", "length_px", "width_px", "peak_snr",
             "mean_snr", "light", "pieces", "sky_state")


def write_candidates(out, meteors):
    """app/candidates.json: one entry per row of meteors.csv (same order), keyed as in verdicts.py."""
    _, csv_rows = verdicts.read_meteors(out)
    rows = []
    for c, m in zip(csv_rows, meteors):
        e = {k: c.get(k, "") for k in CAND_KEYS}
        e.update(key=verdicts.row_key(c), finder_note=c.get("note", ""), path=m["path"], prev_path=m.get("prev_path"),
                 next_path=m.get("next_path"), scale=int(m["scale"]), work_h=int(m["work_h"]), work_w=int(m["work_w"]),
                 session=int(m["session"]), camera=FILE_CAMERA.get(m["file"], ""))
        rows.append(e)
    verdicts.save_json(verdicts.app_dir(out) / "candidates.json", dict(made=time.strftime("%Y-%m-%d %H:%M:%S"), rows=rows))


def candidates_from_csv(out):
    """candidates.json for a run made without the app (find_meteors.py run): neighbours from frames.csv,
    working scale from the first frame of each session."""
    out = Path(out)
    st = json.loads((out / "work" / "settings.json").read_text(encoding="utf-8"))
    inp = Path(st["input"])
    _, mrows = verdicts.read_meteors(out)
    frames = list(csv.DictReader(open(out / "frames.csv", encoding="utf-8")))
    cams = {}
    if (out / "cameras.json").exists():
        cams = json.loads((out / "cameras.json").read_text(encoding="utf-8")).get("file_camera", {})
    by = defaultdict(list)
    for f in frames:
        by[f["session"]].append(f)
    nb, sess_of, scale_of = {}, {}, {}
    for k, s in by.items():
        s.sort(key=lambda f: (f["time"], f["file"]))
        for i, f in enumerate(s):
            nb[f["file"]] = (s[i - 1]["file"] if i > 0 else None, s[i + 1]["file"] if i + 1 < len(s) else None)
            sess_of[f["file"]] = k
    rows = []
    for c in mrows:
        k = sess_of.get(c["file"])
        if k not in scale_of:
            r = exif.read_exif(inp / by[k][0]["file"], inp) if k is not None else exif.read_exif(inp / c["file"], inp)
            if r.get("error"):
                r = exif.read_exif(inp / c["file"], inp)
            if r.get("error"):
                raise SystemExit(f"cannot read {c['file']} to rebuild the review data: {r['error']}")
            sc = fm.fr.working_scale(r["w"], r["h"])
            scale_of[k] = (sc, *fm.fr.work_shape(r["w"], r["h"], sc), r.get("model", ""))
        sc, wh, ww, model = scale_of[k]
        p, n = nb.get(c["file"], (None, None))
        e = {q: c.get(q, "") for q in CAND_KEYS}
        e.update(key=verdicts.row_key(c), finder_note=verdicts.parse_note(c.get("note"))[2], path=str(inp / c["file"]),
                 prev_path=str(inp / p) if p else None, next_path=str(inp / n) if n else None, scale=sc, work_h=wh,
                 work_w=ww, session=int(k) if k is not None else -1, camera=cams.get(c["file"], model))
        rows.append(e)
    verdicts.save_json(verdicts.app_dir(out) / "candidates.json", dict(made=time.strftime("%Y-%m-%d %H:%M:%S"), rows=rows,
                                                                       note="rebuilt from the csv files"))
    return rows


def load_candidates(out):
    """Candidates of a run; candidates.json is rebuilt when it does not match meteors.csv."""
    out = Path(out)
    p = out / "app" / "candidates.json"
    keys = [verdicts.row_key(r) for r in verdicts.read_meteors(out)[1]]
    if p.exists():
        rows = json.loads(p.read_text(encoding="utf-8"))["rows"]
        if [r["key"] for r in rows] == keys:
            return rows
    return candidates_from_csv(out)


# ------------------------------------------------------------------ commands
def workers(n):
    return fm.workers(n)


def folder_state(inp, exclude=None):
    """Files below the photo folder by type, and the newest file time: to see later whether the folder changed."""
    ext, newest, stack = Counter(), 0.0, [str(inp)]
    ex = os.path.normcase(str(Path(exclude).resolve())) if exclude else None
    skip = "." if sys.platform == "darwin" else "._"            # the Finder writes .DS_Store when a folder is only looked at: not a change of the photos
    while stack:
        d = stack.pop()
        if ex and os.path.normcase(d) == ex:
            continue
        try:
            with os.scandir(d) as it:
                for e in it:
                    if e.is_dir(follow_symlinks=False):
                        if skip != "." or not e.name.startswith("."):
                            stack.append(e.path)
                    elif e.is_file() and not e.name.startswith(skip):
                        ext[os.path.splitext(e.name)[1].upper() or "(none)"] += 1
                        newest = max(newest, e.stat().st_mtime)
        except OSError:
            pass
    return dict(ext.most_common()), newest


def scan(a):
    """Files by type, cameras, time ranges, sessions, unreadable files; app/scan.json."""
    global OUT_DIR
    inp, out = Path(a.input).expanduser().resolve(), Path(a.output).expanduser().resolve()
    if not inp.is_dir():
        raise SystemExit(f"photo folder not found: {inp}")
    if out == inp or exif.inside(out, inp) or exif.inside(inp, out):
        raise SystemExit("the results folder must lie outside the photo folder")
    app = verdicts.app_dir(out)
    say(f"scan of {inp}")
    ext, newest = folder_state(inp, out)
    ext = Counter(ext)
    paths = exif.find_images(inp, exclude=out)
    say(f"{sum(ext.values())} files; {len(paths)} pictures to search; reading camera data")
    nw = workers(a.workers)
    rows = []
    with ProcessPoolExecutor(nw) as ex:
        for i, r in enumerate(ex.map(fm._exif_job, [(p, inp) for p in paths], chunksize=16), 1):
            rows.append(r)
            if i % 500 == 0:
                say(f"  {i}/{len(paths)} pictures read")
    bad = [dict(file=r["file"], error=r["error"]) for r in rows if r.get("error")]
    ok = [r for r in rows if not r.get("error")]
    OUT_DIR = None
    sess = sessions_by_camera([dict(r) for r in ok])
    cams = defaultdict(list)
    for r in ok:
        cams[r["camera"]].append(r)
    cam_rows = []
    for c, rs in sorted(cams.items()):
        rs.sort(key=lambda r: r["time"])
        ss = [s for s in sess if s[0].get("camera") == c]
        cam_rows.append(dict(
            camera=c, frames=len(rs), first=str(rs[0]["time"]), last=str(rs[-1]["time"]),
            folders=sorted({r["folder"] or "." for r in rs}),
            types=dict(Counter(Path(r["file"]).suffix.upper() for r in rs)),
            preview=dict(Counter(r["format"] if str(r.get("format", "")).startswith("RAW preview") else f"RAW data {r['w']}x{r['h']}" if
                                 r.get("format") == "developed from the RAW data" else f"{r['format']} {r['w']}x{r['h']}"
                                 for r in rs)),
            exposure_s=sorted({r.get("exposure_s") for r in rs if r.get("exposure_s")}),
            iso=sorted({int(r["iso"]) for r in rs if r.get("iso")}),
            focal_mm=sorted({r.get("focal_mm") for r in rs if r.get("focal_mm")}),
            lens=sorted({r.get("lens") for r in rs if r.get("lens")}),
            sessions=len(ss), single_frame_sessions=sum(len(s) == 1 for s in ss),
            no_camera_time=sum(r["time_source"] != "exif" for r in rs)))
    n_dev = sum(r.get("format") == "developed from the RAW data" for r in ok)
    if n_dev:
        WARNINGS.append(f"{n_dev} RAW files hold no large preview: the app develops them itself, which takes longer.")
    heif = sum(n for e, n in ext.items() if e.lower() in cameras.HEIF_EXT)
    if heif:
        WARNINGS.append(f"{heif} HEIF pictures (.heic, .hif) are not searched: export them as JPEG or TIFF, or use the RAW files.")
    est = (len(ok) * SEC_PER_FRAME + n_dev * SEC_DEVELOP) * 12 / max(nw, 1) / 60
    info = dict(input=str(inp), output=str(out), made=time.strftime("%Y-%m-%d %H:%M:%S"), files_by_type=dict(ext.most_common()),
                newest_mtime=newest, duplicates=len(DUPLICATES), duplicate_examples=DUPLICATES[:200],
                duplicate_folders=dict(Counter(str(Path(d["copy"]).parent) for d in DUPLICATES)),
                pictures=len(paths), readable=len(ok), unreadable=bad, cameras=cam_rows, sessions=len(sess),
                workers=nw, est_minutes=round(est, 1), warnings=list(WARNINGS))
    for w in WARNINGS:
        say("warning: " + w)
    verdicts.save_json(app / "scan.json", info)
    for c in cam_rows:
        say(f"{c['camera']}: {c['frames']} frames {c['first']} - {c['last']}, {c['sessions']} sessions, preview {', '.join(c['preview'])}")
    if bad:
        say(f"{len(bad)} pictures cannot be read, for example {bad[0]['file']}: {bad[0]['error']}")
    say(f"scan done: {len(ok)} pictures in {len(sess)} sessions; search time about {est:.0f} min with {nw} workers (estimate)")


def run(a):
    global OUT_DIR
    import argparse
    OUT_DIR = Path(a.output).expanduser().resolve()
    inp = Path(a.input).expanduser().resolve()
    if OUT_DIR == inp or exif.inside(inp, OUT_DIR):     # the finder says the same, but only after the app's own files are made
        raise SystemExit("the output folder must not be the photo folder or contain it")
    if exif.inside(OUT_DIR, inp):
        raise SystemExit("the results folder must lie outside the photo folder")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    app = verdicts.app_dir(OUT_DIR)
    if (OUT_DIR / "meteors.csv").exists():
        # the finder writes meteors.csv anew: keep the verdicts (review.json) and a copy of the old table
        verdicts.load_review(OUT_DIR)
        old = app / f"meteors_before_{time.strftime('%Y%m%d_%H%M%S')}.csv"
        old.write_bytes((OUT_DIR / "meteors.csv").read_bytes())
        say(f"earlier meteors.csv kept as {old}")
    # the app copies only after the check by eye; the RAW files are always copied with their frames
    ns = argparse.Namespace(input=a.input, output=a.output, start=a.start, end=a.end, workers=a.workers,
                            max_sky=a.max_sky, min_star_share=a.min_star_share, no_subfolders=False,
                            no_raw=False, no_best_copy=True, copy_to=None, no_copy=True)
    kept = OUT_DIR / "work" / "developed"               # RAW files without a large preview: each is developed once
    cameras.keep_developed(kept)
    fasttests.start(OUT_DIR)                            # keeps the results of the pixel tests in work/
    try:
        fm.run(ns)
    finally:
        fasttests.stop()
    if (OUT_DIR / "app" / "review.json").exists():          # verdicts of an earlier search of this folder
        rv = verdicts.load_review(OUT_DIR)
        keys = {c["key"] for c in load_candidates(OUT_DIR)}
        say(f"verdicts of the earlier check by eye carried over: {len(keys & set(rv))} of {len(keys)} candidates")
        verdicts.write_meteors(OUT_DIR, rv)
    make_strips(OUT_DIR, a.workers)
    cameras.drop_developed(kept)
    say("search finished")


def make_strips(out, nw=0, redo=False):
    out = Path(out)
    cands = load_candidates(out)
    d = verdicts.app_dir(out) / "strips"
    d.mkdir(exist_ok=True)
    jobs = strips.frame_groups(cands, d, redo)
    n = sum(len(j[0]) for j in jobs)
    say(f"review pictures: {n} to make ({len(cands) - n} made before)")
    done, last = 0, time.time()
    if jobs:
        with ProcessPoolExecutor(workers(nw)) as ex:
            for k in ex.map(strips.render_frame_group, jobs):
                done += k
                if time.time() - last > 20:
                    last = time.time()
                    say(f"  review pictures {done}/{n}")
    say(f"review pictures done: {done}/{n}")


def copy(a):
    """Copy the frames with the chosen verdicts (M, U, and if asked the unchecked ones) and their RAW files."""
    out = Path(a.output).expanduser().resolve()
    st = json.loads((out / "work" / "settings.json").read_text(encoding="utf-8"))
    src, dest = Path(st["input"]), Path(a.copy_to).expanduser().resolve()
    if dest == src or exif.inside(dest, src) or exif.inside(src, dest):
        raise SystemExit("the copy folder must lie outside the photo folder")
    if exif.inside(dest, out) or exif.inside(out, dest):
        raise SystemExit("the copy folder must lie outside the results folder")
    include = {s.strip() for s in a.include.split(",") if s.strip()}
    rv = verdicts.load_review(out)
    _, rows = verdicts.read_meteors(out)
    frames = list(csv.DictReader(open(out / "frames.csv", encoding="utf-8")))
    sel = []
    for r in rows:
        v = rv.get(verdicts.row_key(r), {}).get("v", "unchecked")
        if v in include:
            q = dict(r, keep="yes", path=str(src / r["file"]))
            sel.append(q)
    st["copy_to"] = str(dest)
    verdicts.save_json(out / "work" / "settings.json", st)
    log = fm.Log(out / "run.log")
    log(f"copy for the app: verdicts {', '.join(sorted(include))}: {len(sel)} rows in {len({r['path'] for r in sel})} frames")
    copied = fm.copy_meteor_frames(out, sel, frames, with_raw=True, log=log, dest=dest)
    # check: every copied file has the size of its original
    srcs = {}
    names = Counter(Path(r["path"]).name for r in {r["path"]: r for r in sel}.values())
    for p in dict.fromkeys(r["path"] for r in sel):
        f = Path(p)
        folder = Path(next(r["file"] for r in sel if r["path"] == p)).parent.name
        pre = (folder + "_") if names[f.name] > 1 and folder else ""          # as fm.copy_meteor_frames
        for q in dict.fromkeys([f] + exif.raw_siblings(f)):
            srcs[pre + q.name] = q
    bad, nbytes = [], 0
    for n in copied:
        q, s = dest / n, srcs.get(n)
        if s is None or not q.is_file() or q.stat().st_size != s.stat().st_size:
            bad.append(n)
        else:
            nbytes += q.stat().st_size
    aside = out / "not_meteor_frames"
    rep = dict(made=time.strftime("%Y-%m-%d %H:%M:%S"), source=str(src), dest=str(dest), include=sorted(include),
               rows=len(sel), frames=len({r["path"] for r in sel}), files=len(copied), bytes=nbytes,
               size_checked=len(copied) - len(bad), size_mismatch=bad,
               moved_aside=sorted(q.name for q in aside.iterdir()) if aside.exists() else [])
    verdicts.save_json(verdicts.app_dir(out) / "copy_report.json", rep)
    say(f"copy done: {len(copied)} files ({nbytes / 1e9:.2f} GB) in {dest}; sizes checked: {len(copied) - len(bad)} equal, "
        f"{len(bad)} different")
    if bad:
        raise SystemExit(f"{len(bad)} copies differ in size from their originals: {', '.join(bad[:5])}")


def main():
    import argparse
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan")
    s.add_argument("--input", required=True)
    s.add_argument("--output", required=True)
    s.add_argument("--workers", type=int, default=0)
    r = sub.add_parser("run")
    r.add_argument("--input", required=True)
    r.add_argument("--output", required=True)
    r.add_argument("--start")
    r.add_argument("--end")
    r.add_argument("--workers", type=int, default=0)
    r.add_argument("--max-sky", type=float, default=40.0)
    r.add_argument("--min-star-share", type=float, default=0.10)
    t = sub.add_parser("strips")
    t.add_argument("--output", required=True)
    t.add_argument("--workers", type=int, default=0)
    t.add_argument("--redo", action="store_true")
    c = sub.add_parser("copy")
    c.add_argument("--output", required=True)
    c.add_argument("--copy-to", required=True)
    c.add_argument("--include", default="M,U", help="verdicts to copy: M, U, N, unchecked (comma separated)")
    a = ap.parse_args()
    if a.cmd == "scan":
        scan(a)
    elif a.cmd == "run":
        run(a)
    elif a.cmd == "strips":
        make_strips(a.output, a.workers, a.redo)
    else:
        copy(a)


if __name__ == "__main__":
    main()
