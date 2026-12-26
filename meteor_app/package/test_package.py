"""Every function of the app, once through its page requests.                      python test_package.py <address> <photo folder> <work folder> <base picture>
Two runs (python app.py and the packed app) are compared with                       python test_package.py --compare <work folder 1> <work folder 2>

Stages: plan, scan, search with stop and continue, review pictures, verdicts, copy, lenses, tracks, sorting, base picture (blind and
with two picked stars), quick test, new glow sizes, layer, live picture, filters, both exports; and the messages for wrong input.
"""
import hashlib
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np


def compare(a, b):
    """The results of two runs: tables and lists as numbers, pictures as pixels."""
    A, B = Path(a), Path(b)
    bad = []

    def same(x, y, where, tol=1e-6):
        if isinstance(x, dict) and isinstance(y, dict):
            for k in sorted(set(x) | set(y), key=str):
                if k not in ("made", "minutes", "seconds", "key", "created", "id", "run", "base", "mtime", "input", "path", "base_made", "saved", "states", "cut", "timing", "from_saved"):
                    same(x.get(k), y.get(k), f"{where}.{k}", tol)
        elif isinstance(x, list) and isinstance(y, list):
            if len(x) != len(y):
                return bad.append(f"{where}: {len(x)} and {len(y)} entries")
            for i, (p, q) in enumerate(zip(x, y)):
                same(p, q, f"{where}[{i}]", tol)
        elif isinstance(x, (int, float)) and isinstance(y, (int, float)) and not isinstance(x, bool):
            if re.search(r"view\.L[12]\[0\]$", where):                       # where the block lies in the working file: the order in which the
                return                                                        # workers finished; the pictures below show that each block is right
            if abs(x - y) > tol * max(1, abs(x), abs(y)):
                bad.append(f"{where}: {x} and {y}")
        elif x != y and not (isinstance(x, str) and isinstance(y, str) and ("\\" in x or ":" in x)):
            bad.append(f"{where}: {x!r} and {y!r}")
    n = 0
    for f in ("app/scan.json", "app/candidates.json", "cameras.json", "app/review.json", "compose/lenses.json", "compose/measure.json", "compose/select.json",
              "compose/base.json", "compose/layer.json", "compose/test_black.json", "answers.json"):
        same(json.loads((A / f).read_text(encoding="utf-8")), json.loads((B / f).read_text(encoding="utf-8")), f)
        n += 1
    for f in ("meteors.csv", "streaks.csv", "frames.csv", "dark_frames.csv"):
        x, y = ((d / f).read_text(encoding="utf-8-sig") for d in (A, B))
        n += 1
        if x != y:
            bad.append(f"{f} differs")
    import tifffile
    for f in ("compose/test_black.tif", "compose/test_transparent.tif"):
        x, y = tifffile.imread(A / f), tifffile.imread(B / f)
        n += 1
        d = np.abs(x.astype(int) - y.astype(int)).max() if x.shape == y.shape else -1
        print(f"{f}: {x.shape} {x.dtype}, largest pixel value {x.max()}, largest difference {d}")
        if d != 0:
            bad.append(f"{f}: pixels differ by up to {d}")
    pics = [p.name for p in (A / "pictures").iterdir()]
    for f in pics:
        n += 1
        if (A / "pictures" / f).read_bytes() != (B / "pictures" / f).read_bytes():
            bad.append(f"picture {f} differs")
    print(f"{n} files compared, {len(pics)} of them pictures of the page: {len(bad)} differences")
    print("\n".join(bad[:40]))
    return bool(bad)


def main(url, folder, work, base):
    work, folder = Path(work), Path(folder)
    run, dest = work / "results", work / "copies"
    pics, answers, t0 = work / "results" / "pictures", {}, time.time()
    url = url.rstrip("/")
    enc = urllib.parse.quote

    def get(p, raw=False):
        with urllib.request.urlopen(url + p, timeout=300) as r:
            b = r.read()
            return (b, dict(r.headers)) if raw else json.loads(b)

    def post(p, **b):
        try:
            with urllib.request.urlopen(urllib.request.Request(url + p, json.dumps(b).encode(), {"Content-Type": "application/json"}), timeout=300) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            return json.loads(e.read())

    def say(t):
        print(f"{time.time() - t0:6.1f} s  {t}", flush=True)

    def job(p, ok="finished", stop_at=None, **b):
        r = post(p, **b)
        assert "error" not in r, (p, r)
        seen = set()
        while True:
            time.sleep(0.25)
            j = get("/api/job?lines=400")["job"]
            pr = j.get("progress") or {}
            seen.add((pr.get("phase"), bool(pr.get("frames_done"))))
            if stop_at and (pr.get("frames_done") or 0) >= stop_at:
                post("/api/stop")
                stop_at = None
            if j["status"] != "running":
                break
        assert j["status"] == ok, "\n".join([p, j["status"], *j["log"][-25:]])
        say(f"{j['label'][:60]}: {j['status']}, progress seen: {any(s[1] for s in seen)}")
        return j

    def error(p, **b):
        e = post(p, **b).get("error", "NO ERROR")
        answers.setdefault("errors", []).append(re.sub(r"[A-Z]:\\.*", "<path>", e))
    D = "dir=" + enc(str(run))
    get("/", True), get("/review", True), get("/web/lang.js", True), get("/web/icon.png", True)
    print(get("/api/window"), get("/api/state")["runs_dir"])
    # --- wrong input
    error("/api/plan", folder="Z:\\nothing")
    error("/api/plan", folder="")
    error("/api/scan", folder=str(folder), run=str(folder / "inside"))
    error("/api/compose/run", dir=str(run), step="base", base="Z:\\nothing.tif")
    # --- steps pressed too early
    for step in ("measure", "select", "layer", "export"):
        error("/api/compose/run", dir=str(run), step=step, filters={}, background="black")
    # --- stages 1-4
    f = dict(folder=str(folder), run=str(run), workers=0)
    r = post("/api/plan", **f)
    assert not r["saved"], r
    job("/api/scan", **f)
    s = dict(f, start="", end="", max_sky=40, min_star_share=0.1)
    job("/api/search", ok="stopped", stop_at=5, **s)
    assert get("/api/run?" + D)["cache_frames"] >= 5
    job("/api/search", **s)
    pics.mkdir(exist_ok=True)
    c = get("/api/candidates?" + D)["rows"]
    say(f"{len(c)} candidates")
    for i, x in enumerate(c):
        for kind in ("strip", "overview"):
            (pics / f"{kind}{i}.jpg").write_bytes(get(f"/api/{kind}?{D}&key={enc(x['key'])}", True)[0])
        r = post("/api/verdict", dir=str(run), key=x["key"], verdict="U" if i == 1 else "M", comment="流星 テスト" if i == 0 else "")
        assert r.get("ok"), r
    post("/api/verdict", dir=str(run), key=c[-1]["key"], verdict="")
    post("/api/verdict", dir=str(run), key=c[-1]["key"], verdict="N")
    before = get("/api/candidates?" + D)["rows"]
    r = post("/api/verdicts", dir=str(run), M=[x["id"] for x in before if x["verdict"] == "M"], N=[x["id"] for x in before if x["verdict"] == "N"],
             U=[x["id"] for x in before if x["verdict"] == "U"])
    assert r.get("ok") and [x["verdict"] for x in get("/api/candidates?" + D)["rows"]] == [x["verdict"] for x in before], r
    error("/api/verdicts", dir=str(run), M=["99999"])
    job("/api/strips", dir=str(run))
    job("/api/copy", dir=str(run), dest=str(dest), include=["M", "U"])
    answers["copied"] = sorted([p.name, p.stat().st_size] for p in dest.rglob("*") if p.is_file() and p.suffix != ".csv")
    assert answers["copied"] and post("/api/plan", **f)["saved"]
    for step in ("measure", "select", "layer"):
        error("/api/compose/run", dir=str(run), step=step, filters={})
    # --- stage 5
    go = lambda step, **b: job("/api/compose/run", dir=str(run), step=step, **b)
    go("lenses"), go("measure"), go("select")
    state = lambda: get("/api/compose/state?" + D)
    st = state()
    say(f"lenses {[(k, v['ok']) for k, v in st['lenses'].items()]}, tracks {st['measure']['measured']} of {st['measure']['meteors']}")
    say(f"showers {[(s['code'], s['n'], s['chance']) for s in st['select']['showers']]}")
    # --- stage 6a: the star picker, blind, then with two picked stars
    b = enc(str(base))
    (pics / "thumb.jpg").write_bytes(get(f"/api/compose/base_thumb?path={b}", True)[0])
    names = get("/api/compose/stars")["names"]
    go("base", base=str(base))
    st = state()
    assert st["base"]["ok"], st["base"]
    say(f"base: {st['base']['tiles_solved']} of {st['base']['tiles_total']} tiles, {st['base']['rms_px']:.3f} px, left-out stars {st['base']['holdout_px']:.3f} px")
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    import starpick
    W, H = st["base"]["size"][0], st["base"]["size"][1]
    near = [s for s in starpick.names_near(run / "compose" / "base.json", W / 2, H / 2, 1e5) if 100 < s["x"] < W - 100 and 100 < s["y"] < H - 100 and s["name"] in names]
    stars = []
    for n, x, y in [(s["name"], s["x"], s["y"]) for s in near]:
        if len(stars) == 2:
            break
        (pics / f"crop_{n.replace(' ', '_')}.jpg").write_bytes(get(f"/api/compose/crop?path={b}&x={x}&y={y}&half=60&zoom=4", True)[0])
        q = get(f"/api/compose/snap?path={b}&x={x}&y={y}&r=12")["star"]
        if q and abs(q["x"] - x) + abs(q["y"] - y) < 6:
            stars.append(dict(x=q["x"], y=q["y"], name=n))
    error("/api/compose/run", dir=str(run), step="base", base=str(base), stars=stars[:1])
    go("base", base=str(base), stars=stars)
    answers["picked"] = [state()["base"][k] for k in ("ok", "seed", "tiles_solved", "rms_px")]
    say(f"with two picked stars {[s['name'] for s in stars]}: {answers['picked']}")
    go("base", base=str(base))
    # --- stages 6b, 6c
    every = dict(shower="both", min_deg=0, max_deg=0, bright_min_pct=0, bodies=[], nights=[], drop_edge=False, dedupe=True)
    look = dict(gain=1.2, gamma=0.8, trail=1.0, core=0.7, halo=1.5, sat=1.7, even=0.6, colour=dict(match=True, all=[-20, 5]))
    error("/api/compose/glow", dir=str(run), core_size=2, halo_size=2)
    go("quick", n=5, filters=every, core_size=1.6, halo_size=1.6)
    r = post("/api/compose/glow", dir=str(run), core_size=2.5, halo_size=0.8)
    assert r.get("quick"), r
    say(f"new glow size in {r['seconds']} s")
    error("/api/compose/glow", dir=str(run), core_size=99, halo_size=2)
    go("colours")
    q = "&".join(f"{k}={enc(json.dumps(v)) if isinstance(v, dict) else v}" for k, v in look.items())
    (pics / "quick.jpg").write_bytes(get(f"/api/compose/view?{D}&quick=1&{q}", True)[0])
    go("layer", filters=every, core_size=1.6, halo_size=1.6, **look)
    st = state()
    say(f"layer: {st['layer']['summary']['placed']} of {st['layer']['summary']['candidates']} placed, left out {st['layer']['summary'].get('skipped_why')}")
    for n, fl in (("all", every), ("geminid", dict(every, shower="geminid")), ("long", dict(every, min_deg=2)), ("one", dict(every, bodies=[st["select"]["bodies"][0][0]])),
                  ("second_shower", dict(every, shower="shower", code=(st["select"]["showers"] + [dict(code="GEM")] * 2)[1]["code"])), ("not_geminids", dict(every, shower="other", code="GEM"))):
        F = enc(json.dumps(fl))
        answers["picks " + n] = get(f"/api/compose/picks?{D}&f={F}")
        (pics / f"view_{n}.jpg").write_bytes(get(f"/api/compose/view?{D}&f={F}&{q}", True)[0])
        (pics / f"layer_{n}.jpg").write_bytes(get(f"/api/compose/view?{D}&f={F}&{q}&mode=layer&level=1&x0=1000&y0=800&x1=2200&y1=1600", True)[0])
    for k in ("base_check", "layer_preview", "layer_check"):
        (pics / f"{k}.jpg").write_bytes(get(f"/api/compose/picture?{D}&name={k}", True)[0])
    for bg in ("black", "transparent"):
        go("export", filters=every, background=bg, name=f"test_{bg}", **look)
    error("/api/compose/run", dir=str(run), step="export", filters=every, background="black", name="test_black", **look)
    error("/api/compose/run", dir=str(run), step="export", filters=every, background="black", name="a/b", **look)
    error("/api/compose/run", dir=str(run), step="layer", filters=dict(every, code="XYZ"))
    go("export", filters=every, background="black", name="流星_ふたご座", **look)
    answers["files"] = sorted(re.sub(r"\d{8}_\d+|[0-9a-f]{12}", "#", p.name) for p in (run / "compose").iterdir())
    (run / "answers.json").write_text(json.dumps(answers, ensure_ascii=False, indent=1), encoding="utf-8")
    say("all functions done")
    print(json.dumps(answers["errors"], ensure_ascii=False, indent=1))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(compare(*sys.argv[2:4]) if sys.argv[1] == "--compare" else main(*sys.argv[1:5]))
