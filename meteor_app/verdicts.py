"""The check by eye: candidates of a run, the user's verdicts, and meteors.csv.

Each candidate (a row of the finder's meteors.csv) has a key that does not change when the search is
run again: the frame's file name and the two end points as the finder writes them,
"file|x0|y0|x1|y1".

The verdicts live in <run>/app/review.json:  {key: {"v": "M" | "N" | "U", "comment": "...", "t": "..."}}.
M = meteor, N = not a meteor, U = uncertain.  After every change meteors.csv is written again in the
format the overlay scripts read:
    keep = "no" for N, "yes" for M and U (and for rows not yet checked, as the finder writes them)
    note = "eye: M" [+ " (comment)"] [+ " | finder: <the finder's own note>"]
review.json is written first, so a verdict is never lost when meteors.csv is open in another program.
"""
import csv
import json
import re
import threading
import time
from collections import Counter
from pathlib import Path

from fileput import put

LOCK = threading.Lock()
VERDICTS = ("M", "N", "U")
# "eye: M (comment)" at the start, or after the finder's note and "; " as the earlier helpers wrote it
NOTE_RE = re.compile(r"(?:^|;)\s*eye:\s*([MNU])\b\s*(?:\((.*)\))?")


def app_dir(run):
    d = Path(run) / "app"
    d.mkdir(parents=True, exist_ok=True)
    return d


def row_key(r):
    return "|".join(str(r[k]).strip() for k in ("file", "x0", "y0", "x1", "y1"))


def read_meteors(run):
    p = Path(run) / "meteors.csv"
    with open(p, newline="", encoding="utf-8") as fh:
        rd = csv.DictReader(fh)
        return rd.fieldnames, list(rd)


def parse_note(note):
    """(verdict, comment, finder note) from a note written by this module or by the earlier helpers."""
    note = note or ""
    finder = ""
    if " | finder: " in note:
        note, finder = note.split(" | finder: ", 1)
    m = NOTE_RE.search(note)
    if not m:
        return None, "", (finder or note).strip()
    before = note[:m.start()].strip().rstrip(";").strip()
    return m.group(1), (m.group(2) or "").strip(), (finder or before).strip()


def note_text(v, comment, finder_note):
    s = f"eye: {v}" + (f" ({comment})" if comment else "")
    return s + (f" | finder: {finder_note}" if finder_note else "")


def load_review(run, save=True):
    """The verdicts of a run.  save=False only reads (counting the verdicts must not write into a results folder)."""
    p = Path(run) / "app" / "review.json"
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    # first opening of a run: take over the verdicts already written into meteors.csv (earlier helpers)
    out = {}
    if (Path(run) / "meteors.csv").exists():
        for r in read_meteors(run)[1]:
            v, c, _ = parse_note(r.get("note"))
            if v:
                out[row_key(r)] = dict(v=v, comment=c, t="from meteors.csv")
    if save:
        save_json(app_dir(run) / "review.json", out)
    return out


def missing(run, step):
    """What stages 5 and 6 still need before `step` can run: an error text for the person, or ''."""
    c = Path(run) / "compose"

    def of(name, part):
        try:
            return json.loads((c / name).read_text(encoding="utf-8")).get(part)
        except (OSError, ValueError):
            return None
    if step in ("lenses", "measure") and not any(e.get("v") == "M" for e in load_review(run, save=False).values()):
        return "no meteor is marked yet: mark meteors with M in step 4"
    if step == "measure" and not any(g.get("ok") for g in (of("lenses.json", "groups") or {}).values()):
        return "no lens is known yet: press Find the lenses"
    if step == "select" and not any(m.get("ok") for f in of("measure.json", "frames") or [] for m in f.get("meteors", [])):
        return "no meteor has been measured: mark meteors with M in step 4, then press Measure the meteors"
    if step in ("quick", "layer"):
        if not of("select.json", "meteors"):
            return "the meteors are not sorted yet: press Sort the meteors in step 5"
        if not of("base.json", "map"):
            return "the base picture is not solved yet: press Solve the base in step 6a"
    if step == "export" and not (c / "layer.json").exists() or step == "colours" and not any((c / q / "layer.json").exists() for q in ("", "quick")):
        return "no meteor layer built yet"
    return ""


def save_json(p, obj):
    tmp = Path(str(p) + ".tmp")
    tmp.write_text(json.dumps(obj, indent=1), encoding="utf-8")
    put(tmp, p)


def finder_notes(run):
    """The finder's own note of each candidate (kept in candidates.json, since meteors.csv gets the verdicts)."""
    p = Path(run) / "app" / "candidates.json"
    if p.exists():
        return {c["key"]: c.get("finder_note", "") for c in json.loads(p.read_text(encoding="utf-8"))["rows"]}
    return {}


def write_meteors(run, review):
    """meteors.csv with keep and note from the verdicts.  Returns an error text, or ''."""
    fields, rows = read_meteors(run)
    fnotes = finder_notes(run)
    for r in rows:
        k = row_key(r)
        fn = fnotes.get(k, parse_note(r.get("note"))[2])
        e = review.get(k)
        if e and e.get("v") in VERDICTS:
            r["keep"] = "no" if e["v"] == "N" else "yes"
            r["note"] = note_text(e["v"], e.get("comment", ""), fn)
        else:
            r["keep"], r["note"] = "yes", fn
    p = Path(run) / "meteors.csv"
    tmp = Path(str(p) + ".tmp")
    with open(tmp, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fields)
        w.writeheader()
        w.writerows(rows)
    try:
        put(tmp, p, 1.0)                                # open in Excel: do not keep the person waiting
    except PermissionError:
        tmp.unlink(missing_ok=True)
        return ("meteors.csv is open in another program (Excel?); the verdict is kept in app/review.json "
                "and goes into meteors.csv with the next verdict after the file is closed")
    return ""


def set_verdicts(run, marks):
    """Many verdicts at once: marks = {key: "M", "N", "U" or ""}; comments stay.  Returns an error text, or ''."""
    if any(v not in VERDICTS + ("",) for v in marks.values()):
        raise ValueError("a verdict must be M, N, U or empty")
    with LOCK:
        rv = load_review(run)
        for k, v in marks.items():
            if v:
                rv[k] = dict(v=v, comment=(rv.get(k) or {}).get("comment", ""), t=time.strftime("%Y-%m-%d %H:%M:%S"))
            else:
                rv.pop(k, None)
        save_json(app_dir(run) / "review.json", rv)
        return write_meteors(run, rv)


def set_verdict(run, key, v, comment=""):
    if v not in VERDICTS + ("",):
        raise ValueError(f"unknown verdict {v!r}")
    with LOCK:
        rv = load_review(run)
        if v:
            rv[key] = dict(v=v, comment=(comment or "").strip(), t=time.strftime("%Y-%m-%d %H:%M:%S"))
        else:
            rv.pop(key, None)
        save_json(app_dir(run) / "review.json", rv)
        return write_meteors(run, rv)


def set_marks(run, marks):
    """set_verdict for several candidates [{key, verdict, comment}, ...], written once (the review page sends all that waited)."""
    for m in marks:
        if m.get("verdict", "") not in VERDICTS + ("",):
            raise ValueError(f"unknown verdict {m['verdict']!r}")
    with LOCK:
        rv = load_review(run)
        for m in marks:
            if m.get("verdict"):
                rv[m["key"]] = dict(v=m["verdict"], comment=(m.get("comment") or "").strip(), t=time.strftime("%Y-%m-%d %H:%M:%S"))
            else:
                rv.pop(m["key"], None)
        save_json(app_dir(run) / "review.json", rv)
        return write_meteors(run, rv)


def counts(run, keys=None):
    rv = load_review(run, save=False)
    if keys is None:
        keys = [row_key(r) for r in read_meteors(run)[1]]
    c = Counter(rv[k]["v"] if k in rv else "unchecked" for k in keys)
    return {v: c.get(v, 0) for v in ("M", "N", "U", "unchecked")} | {"total": len(keys)}
