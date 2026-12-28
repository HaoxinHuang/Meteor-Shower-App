"""Meteor app: a local web page to find the meteor frames in a folder of night-sky photos, check them by eye
and copy them (step 1, finder_job.py), then place the chosen meteors on a base picture and export one 16-bit
layer (steps 2-6, compose_job.py, page /compose).

    python app.py [--port 8765] [--no-browser]
    python start_window.py                         the same with the page in a window of its own
    package\\build.py                              packs everything as a Windows app that needs no Python
    package\\build_mac.py                          the same as an app for Macs; what is different there is in mac.py

The server listens on 127.0.0.1 only (this PC); the page opens in the default browser.  The work is done
by finder_job.py in a separate process, so a search goes on when the browser tab is closed; closing this
server window does not stop it either (the page shows it again when the server is started anew).
Photo folders are only read.  Results go to meteor_app\\runs\\<folder name> unless another folder is chosen;
copies go to <photo folder>_filter unless another folder is chosen.
"""
import argparse
import csv
import json
import os
import queue
import socketserver
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import psutil

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "meteor_finder"))
sys.path.insert(0, str(HERE))
import verdicts    # noqa: E402
from workers import full_speed    # noqa: E402

MAC = sys.platform == "darwin"
if MAC:
    import mac     # noqa: E402

VERSION = "1.3.2"
PACKED = getattr(sys, "frozen", False) or (MAC and (HERE / "build.txt").is_file())      # the packed app: results and settings lie in the user's own folders
OWN_HOME = os.environ.get("METEOR_APP_HOME")                                              # tests: a folder of their own, also from source
HOME = Path(OWN_HOME or Path.home() / "Meteor App") if PACKED or OWN_HOME else HERE
SETTINGS = (HOME / "settings" if OWN_HOME else (mac.SUPPORT if MAC else Path(os.environ.get("LOCALAPPDATA") or HOME)) / "MeteorApp") if PACKED or OWN_HOME else HERE
WEB = HERE / "web"
RUNS = HOME if PACKED or OWN_HOME else HERE / "runs"
STATE = SETTINGS / "app_state.json"
WINDOW = None              # set by start_window.py: function that shows a page of the app in its window
WINDOW_TITLE = None        # set by start_window.py: function that writes the title of a page's window
OWN_WINDOW = False         # set by start_window.py: the page is not in a browser
CHOOSER = None             # set by start_window.py on a Mac: function that shows the folder and file chooser in the app's own window process
LONG_JOB_MIN = 30          # searches estimated longer than this get a job record (job_note.ps1)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
NEW_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
RENDER = threading.Semaphore(3)
LOADING = threading.Lock()
LIGHT = ("/api/window", "/api/window/open", "/api/window/title", "/api/state", "/api/job", "/api/run", "/api/stop", "/api/compose/picture")       # requests that need none of load_rest


def load_rest():
    """The modules with scipy (0.5 to 2 s).  Before 1.2 they were loaded before the server started and at the first request that needed
    them; now beside the start (prepare), so the window is up sooner.  A request that needs them waits here until they are complete; the
    lock keeps two threads from loading them at the same time."""
    with LOADING:
        import finder_job, compose_job, layerview, strips      # noqa: E401, F401


# ------------------------------------------------------------------ helpers
def command(name, *args):
    """Command line that runs one of the app's scripts in its own process; in the packed app the worker program does it."""
    if PACKED and not MAC:                                      # on a Mac the app's program is Python itself, see package/build_mac.py
        return [str(Path(sys.executable).with_name("meteor_worker.exe")), name, *args]
    return [sys.executable, str(HERE / name), *args]


def norm(p):
    return str(Path(p).expanduser().resolve()) if p else ""


def samecase(p):
    """The path as a key: equal for two spellings of one folder.  A Mac ignores upper and lower case as Windows does, and writes letters
    with accents or dots in one or in two parts."""
    return unicodedata.normalize("NFC", p).casefold() if MAC else os.path.normcase(p)


def inside(p, folder):
    try:
        p, folder = Path(p).resolve(), Path(folder).resolve()
        if MAC:
            p, folder = Path(samecase(str(p))), Path(samecase(str(folder)))
        p.relative_to(folder)
        return True
    except ValueError:
        return False


def read_json(p, default=None):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except Exception:
        return default


KEPT = {}


def kept(p, make):
    """make(contents of the JSON file p), or None without the file.  Kept until the file changes: the page asks for the same state again
    and again, and measure.json alone takes 0.1 s to read."""
    try:
        s = Path(p).stat()
    except OSError:
        return None
    key, now = (str(p), make.__qualname__), (s.st_mtime_ns, s.st_size)
    if KEPT.get(key, (None,))[0] != now:
        j = read_json(p)
        if j is None:
            return None
        KEPT[key] = now, make(j)
    return KEPT[key][1]


def whole(j):
    return j


def count_lines(p):
    """Number of lines of a text file; 0 without the file.  (As sum(1 for _ in open(p)), 20 times quicker.)"""
    try:
        with open(p, "rb") as fh:
            n, last = 0, b"\n"
            while b := fh.read(1 << 20):
                n, last = n + b.count(b"\n"), b
            return n + (last[-1:] != b"\n")
    except FileNotFoundError:
        return 0


def tail(path, n=200):
    if n <= 0:
        return []
    try:
        with open(path, "rb") as fh:
            fh.seek(0, 2)
            size = fh.tell()
            fh.seek(max(0, size - 200 * n))
            lines = fh.read().decode("utf-8", "replace").splitlines()
        return lines[-n:]
    except FileNotFoundError:
        return []


def run_settings(run):
    return read_json(Path(run) / "work" / "settings.json", {}) or {}


def same_path(a, b):
    return bool(a) and bool(b) and samecase(norm(a)) == samecase(norm(b))


def run_input(run):
    """The photo folder whose results are in this results folder ('' if none yet)."""
    st = run_settings(run)
    scan = read_json(Path(run) / "app" / "scan.json", {}) or {}
    return st.get("input") or scan.get("input") or ""


# Index of the results folders: photo folder -> results folder, so that picking a photo folder again finds its
# saved scan, search and verdicts, also when the results were put in a folder of the user's choice.  The photo
# folders themselves are never written to, so no mark is left there.
INDEX = RUNS / "index.json"
INDEX_LOCK = threading.Lock()


def index_load():
    return read_json(INDEX, {}) or {}


def remember(folder, run):
    with INDEX_LOCK:
        d = index_load()
        d[samecase(norm(folder))] = dict(folder=norm(folder), run=norm(run), used=time.strftime("%Y-%m-%d %H:%M:%S"))
        RUNS.mkdir(exist_ok=True)
        verdicts.save_json(INDEX, d)


def lookup(folder):
    e = index_load().get(samecase(norm(folder)))
    if e and Path(e["run"]).is_dir() and same_path(run_input(e["run"]), folder):
        return e["run"]
    return ""


def default_run_dir(folder):
    """The results folder remembered for this photo folder; else meteor_app\\runs\\<folder name>, with another number
    added when that name is taken by another photo folder."""
    known = lookup(folder)
    if known:
        return Path(known)
    name = Path(folder).name if not MAC else unicodedata.normalize("NFC", Path(folder).name)
    name = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in name) or "photos"
    for k in range(1, 100):
        d = RUNS / (name if k == 1 else f"{name}_{k}")
        used = run_input(d)
        if not d.exists() or not used or same_path(used, folder):
            return d
    raise RuntimeError("no free results folder name")


def folder_changes(run, scan):
    """What changed in the photo folder since the scan: files by type now against then.  None if nothing."""
    import finder_job
    inp = scan.get("input")
    if not inp or not Path(inp).is_dir():
        return dict(text=f"the photo folder {inp} is not found now (drive not connected?)", missing=True)
    now, newest = finder_job.folder_state(inp, run)
    then = scan.get("files_by_type", {})
    diff = [f"{k} {then.get(k, 0)} → {now.get(k, 0)}" for k in sorted(set(now) | set(then)) if now.get(k, 0) != then.get(k, 0)]
    newer = scan.get("newest_mtime") and newest > scan["newest_mtime"] + 1
    if not diff and not newer:
        return None
    return dict(text=("files " + ", ".join(diff)) if diff else "some files are newer than the scan",
                files_then=sum(then.values()), files_now=sum(now.values()))


def default_copy_dir(folder):
    p = Path(folder)
    if p.parent == p:
        return ""
    return str(p.parent / (p.name + "_filter"))


def run_summary(run, check_folder=False):
    run = Path(run)
    st = run_settings(run)
    scan = read_json(run / "app" / "scan.json")
    changes = None
    if check_folder and scan:
        try:
            changes = folder_changes(run, scan)
        except Exception as e:
            changes = dict(text=f"cannot check the photo folder: {e}")
    out = dict(dir=str(run), name=run.name, input=st.get("input") or (scan or {}).get("input", ""),
               scan=scan, searched=(run / "meteors.csv").exists(), cameras=read_json(run / "cameras.json"),
               copy_report=read_json(run / "app" / "copy_report.json"), copy_to=st.get("copy_to", ""), changes=changes,
               exists=run.is_dir())
    if out["searched"]:
        try:
            out["counts"] = verdicts.counts(run)
        except Exception as e:
            out["counts_error"] = repr(e)
        out["searched_at"] = time.strftime("%Y-%m-%d %H:%M", time.localtime((run / "summary.md").stat().st_mtime)) \
            if (run / "summary.md").exists() else ""
    out["cache_frames"] = count_lines(run / "work" / "frames.jsonl")
    if out["input"]:
        out["default_copy_to"] = default_copy_dir(out["input"])
    return out


def known_runs():
    out = []
    dirs = {samecase(str(d)): d for d in RUNS.glob("*") if d.is_dir()} if RUNS.exists() else {}
    for e in index_load().values():                       # results folders chosen by the user, outside runs\
        if Path(e["run"]).is_dir():
            dirs.setdefault(samecase(e["run"]), Path(e["run"]))
    for d in sorted(dirs.values(), key=lambda p: -p.stat().st_mtime):
        if (d / "work" / "settings.json").exists() or (d / "app" / "scan.json").exists():
            s = run_summary(d)
            out.append({k: s.get(k) for k in ("dir", "name", "input", "searched", "counts", "searched_at")})
    return out


def browse(initial, title):
    """A folder chooser on this PC (dialog.py)."""
    return dialog("folder", initial or "", title or "Choose a folder")


def dialog(*args):
    p = CHOOSER(*args) if CHOOSER else subprocess.run(command("dialog.py", *args), capture_output=True, text=True, encoding="utf-8", timeout=1800,       # utf-8: names in any language
                       creationflags=NO_WINDOW).stdout.strip()
    return str(Path(p)) if p else ""


def browse_file(initial, title, kinds=None):
    """A file chooser on this PC (the base picture).  kinds: the names of the two file types, in the page's language."""
    kinds = [str(k) for k in kinds] if isinstance(kinds, list) and len(kinds) == 2 else ["pictures", "all files"]
    return dialog("picture", initial or "", title or "Choose the base picture", *kinds)


def job_tool():
    """The script that writes the job records, named in local.json; '' on a PC without one (also in the packed app)."""
    t = "" if PACKED else (read_json(HERE / "local.json") or {}).get("job_note", "")
    return t if t and Path(t).is_file() else ""


def job_note(*args):
    """Job record for a long search (see CLAUDE.md).  Never blocks or stops the job."""
    tool = job_tool()

    def go():
        try:
            subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", tool, *args],
                           capture_output=True, text=True, timeout=60, creationflags=NO_WINDOW)
        except Exception as e:
            print(f"job record failed: {e!r}", flush=True)
    if tool:
        threading.Thread(target=go, daemon=True).start()


# ------------------------------------------------------------------ the one background job
def kill_tree(pid):
    """End a process this app has started, with its workers."""
    try:
        p = psutil.Process(pid)
        for k in p.children(recursive=True) + [p]:
            try:
                k.kill()
            except psutil.NoSuchProcess:
                pass
    except psutil.NoSuchProcess:
        pass


class Job:
    """One process of finder_job.py (scan, run, strips or copy) at a time."""

    def __init__(self, kind, run, args, label, record=None, pid=None, started=None, log=None, script="finder_job.py"):
        self.kind, self.run, self.label, self.record, self.script = kind, str(run), label, record, script
        self.status, self.returncode, self.stopped = "running", None, False
        self.started = started or time.time()
        self.ended = None
        self.log = log or str(Path(run) / "app" / f"job_{kind}.log")
        if pid is None:
            Path(self.log).parent.mkdir(parents=True, exist_ok=True)
            fh = open(self.log, "w", encoding="utf-8")
            env = dict(os.environ, OPENBLAS_NUM_THREADS="1", PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
            cmd = kind.split("_", 1)[1] if script == "compose_job.py" else kind
            p = subprocess.Popen(command(script, cmd, *args), cwd=str(HERE), stdout=fh,
                                 stderr=subprocess.STDOUT, env=env, creationflags=NO_WINDOW | NEW_GROUP, start_new_session=MAC)
            fh.close()                                          # (new session: macOS ends what is left of an app's own group when the app ends)
            self.pid = p.pid
            self._popen = p
            if MAC:
                mac.keep_awake(p.pid)
        else:
            self.pid, self._popen = pid, None
        self.save()
        if record and pid is None:
            job_note("-Name", record, "-Description", label, "-Chat", "meteor app (local page)", "-ProcessId", str(self.pid),
                     "-Note", f"results in {self.run}")
        threading.Thread(target=self._wait, daemon=True).start()

    def save(self):
        d = dict(kind=self.kind, run=self.run, label=self.label, record=self.record, pid=self.pid, started=self.started,
                 ended=self.ended, status=self.status, returncode=self.returncode, log=self.log, script=self.script)
        STATE.write_text(json.dumps(d, indent=1), encoding="utf-8")

    def _wait(self):
        if self._popen is not None:
            rc = self._popen.wait()
        else:
            try:
                rc = psutil.Process(self.pid).wait()
            except psutil.NoSuchProcess:
                rc = None
        self.returncode, self.ended = rc, time.time()
        if self.stopped:
            self.status = "stopped"
        elif rc == 0 or (rc is None and any("search finished" in s or "scan done" in s or "copy done" in s
                                            or "review pictures done" in s or " done" in s[8:30] or "written:" in s
                                            for s in tail(self.log, 5))):
            self.status = "finished"
        else:
            self.status = "failed"
        self.save()
        if self.record:
            job_note("-Name", self.record, "-Status", self.status,
                     "-Note", (tail(self.log, 1) or [""])[0][-200:] or f"exit code {rc}")

    def stop(self):
        self.stopped = True
        kill_tree(self.pid)

    def info(self, lines=200):
        d = dict(kind=self.kind, run=self.run, label=self.label, status=self.status, returncode=self.returncode,
                 started=time.strftime("%H:%M:%S", time.localtime(self.started)),
                 elapsed_min=round(((self.ended or time.time()) - self.started) / 60, 1), log=tail(self.log, lines))
        d["progress"] = progress(self)
        return d


def progress(job):
    """Share of the frame pass done (from work/frames.jsonl), or of the review pictures, for the bar."""
    log = tail(job.log, 400)
    if job.kind.startswith("compose_"):
        for s in reversed(log):
            if "PROGRESS" in s:
                try:
                    n, m = s.split("PROGRESS")[1].split()[0].split("/")
                    return dict(phase=job.kind[8:], frames_done=int(n), frames_todo=int(m))
                except (IndexError, ValueError):
                    break
        return dict(phase=job.kind[8:])
    if job.kind != "run":
        return None
    todo = before = None
    for s in log:
        if "frame pass:" in s:
            try:
                todo = int(s.split("frame pass:")[1].split()[0])
                before = int(s.split("(")[1].split()[0])
            except (IndexError, ValueError):
                pass
    phase = "reading camera data"
    for s in log:
        for key, ph in (("frame pass:", "frame pass"), ("streaks;", "streak tests"), ("pixel tests", "pixel tests done"),
                        ("contact sheets", "contact sheets"), ("review pictures:", "review pictures"),
                        ("search finished", "finished")):
            if key in s:
                phase = ph
    out = dict(phase=phase)
    if todo is not None:
        n = count_lines(Path(job.run) / "work" / "frames.jsonl")
        out.update(frames_done=max(0, min(n - (before or 0), todo)), frames_todo=todo)
    return out


JOB = None
MARKS = [0]                                                     # goes up with every change of a mark: the page then reads its counts again
JOB_LOCK = threading.Lock()


def reattach():
    """A job started by an earlier server that is still running."""
    global JOB
    st = read_json(STATE)
    if not st or st.get("status") != "running":
        return
    try:
        p = psutil.Process(st["pid"])
        script = st.get("script", "finder_job.py")
        if script in " ".join(p.cmdline()):
            JOB = Job(st["kind"], st["run"], [], st["label"], st.get("record"), pid=st["pid"], started=st["started"],
                      log=st["log"], script=script)
            return
    except (psutil.NoSuchProcess, psutil.AccessDenied, KeyError):
        pass
    st["status"] = "ended while the app was closed"
    STATE.write_text(json.dumps(st, indent=1), encoding="utf-8")


def start_job(kind, run, args, label, record=None, script="finder_job.py"):
    global JOB
    with JOB_LOCK:
        if JOB is not None and JOB.status == "running":
            raise RuntimeError(f"another job is running: {JOB.label}. Wait for it, or stop it first.")
        with GLOW_LOCK:                          # a new job may change what the glow helper has read, and needs the memory
            close_glow_helper()
            JOB = Job(kind, run, args, label, record, script=script)
        return JOB


# ------------------------------------------------------------------ step 6b: a new glow size in 1-3 s
class GlowHelper:
    """A process (compose_job.py glowserver) that keeps its workers running while the glow sizes are changed on page
    6b.  It ends itself after some minutes without a request, and when this app ends."""

    def __init__(self, run):
        self.run, self.answers = str(run), queue.Queue()
        env = dict(os.environ, OPENBLAS_NUM_THREADS="1", PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
        with open(Path(run) / "compose" / "job_glow.log", "w", encoding="utf-8") as fh:
            self.p = subprocess.Popen(command("compose_job.py", "glowserver", "--output", str(run)), cwd=str(HERE),
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=fh, env=env, text=True,
                                      encoding="utf-8", creationflags=NO_WINDOW | NEW_GROUP)
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.p.stdout:
            self.answers.put(line)
        self.answers.put(None)

    def alive(self):
        return self.p.poll() is None

    def ask(self, req, timeout=120):
        try:
            self.p.stdin.write(json.dumps(req) + "\n")
            self.p.stdin.flush()
            line = self.answers.get(timeout=timeout)
        except (OSError, queue.Empty):
            line = None
        if line is None:
            self.close(wait=0)
            raise RuntimeError("the glow helper stopped (see compose/job_glow.log): press Test the glow")
        return json.loads(line)

    def close(self, wait=5):
        try:
            self.p.stdin.close()                 # the helper ends when its input ends
        except OSError:
            pass
        try:
            self.p.wait(wait)
        except subprocess.TimeoutExpired:
            kill_tree(self.p.pid)


GLOW_HELPER = None
GLOW_LOCK = threading.Lock()                     # one request at a time


def close_glow_helper():
    global GLOW_HELPER
    if GLOW_HELPER is not None:
        GLOW_HELPER.close()
        GLOW_HELPER = None


def ready_glow_helper(run):
    """The person has taken hold of a glow size slider: the helper and its workers start now, not with the first new size."""
    global GLOW_HELPER
    if GLOW_LOCK.acquire(blocking=False):                # taken: a new size is being made already
        try:
            if JOB is not None and JOB.status == "running" or not (Path(run) / "compose" / "quick" / "layer.json").exists():
                return
            if GLOW_HELPER is None or GLOW_HELPER.run != str(run) or not GLOW_HELPER.alive():
                close_glow_helper()
                GLOW_HELPER = GlowHelper(run)
                GLOW_HELPER.ask(dict(ready=True))
        except (OSError, RuntimeError):                  # the request with the new size says what is wrong
            close_glow_helper()
        finally:
            GLOW_LOCK.release()


def new_glow_size(run, core_size, halo_size):
    """The meteors of the present quick test with new glow sizes; returns the test's new state for the page."""
    global GLOW_HELPER
    for v in (core_size, halo_size):
        if not 0.05 <= v <= 10:
            raise ValueError("a glow size must lie between 0.05 and 10")
    if not (Path(run) / "compose" / "quick" / "layer.json").exists():
        raise ValueError("no quick test yet: press Test the glow")
    with GLOW_LOCK:
        if JOB is not None and JOB.status == "running":
            raise RuntimeError(f"another job is running: {JOB.label}")
        if GLOW_HELPER is not None and (GLOW_HELPER.run != str(run) or not GLOW_HELPER.alive()):
            close_glow_helper()
        for _ in range(2):                       # a helper that ended itself just now is started again once
            fresh = GLOW_HELPER is None
            if fresh:
                GLOW_HELPER = GlowHelper(run)
            try:
                r = GLOW_HELPER.ask(dict(core_size=core_size, halo_size=halo_size))
                break
            except RuntimeError:
                close_glow_helper()
                if fresh:
                    raise
        if r.get("error"):
            raise ValueError(r["error"])
    return dict(quick=quick_state(Path(run) / "compose"), seconds=r["seconds"])


# ------------------------------------------------------------------ checks of the folders the page sends
def check_photo_folder(folder):
    if not folder:
        raise ValueError("choose a photo folder first")
    p = Path(folder)
    if not p.is_dir():
        raise ValueError(f"photo folder not found: {folder}")
    if MAC:                                    # without the permission the folder would look empty
        try:
            next(os.scandir(p), None)
        except PermissionError:
            raise ValueError("macOS does not let the app read this folder. Allow it in System Settings > Privacy & Security > Files and Folders > Meteor App")
    return norm(p)


def check_run_dir(folder, run):
    run = norm(run) if run else str(default_run_dir(folder))
    if same_path(run, folder) or inside(run, folder) or inside(folder, run):
        raise ValueError("the results folder must lie outside the photo folder")
    used = run_input(run)
    if used and not same_path(used, folder):
        raise ValueError(f"this results folder holds the results of another photo folder ({used}); "
                         "choose another results folder, or clear the Results field")
    return run


def candidates(run):
    import finder_job                                  # the finder modules are loaded only when needed
    import strips
    rows = finder_job.load_candidates(run)
    rv = verdicts.load_review(run)
    sdir = Path(run) / "app" / "strips"
    there = set(os.listdir(sdir)) if sdir.is_dir() else set()
    for r in rows:
        e = rv.get(r["key"], {})
        r["verdict"], r["comment"] = e.get("v", ""), e.get("comment", "")
        r["strip_ready"] = strips.name(r["key"]) in there
        try:
            r["zoom_in"], r["zoom_out"] = strips.zoom_steps(r)         # the page shows its zoom only with these,
            r["cuts"] = strips.zoom_cuts(r)                            # and lets its pictures be dragged only with this
        except (KeyError, ValueError, TypeError, ZeroDivisionError):
            pass
    return rows


def candidate(run, key):
    import finder_job
    for c in finder_job.load_candidates(run):
        if c["key"] == key:
            return c
    raise KeyError("candidate not found; the search may have been run again. Reload the page.")


def picture(run, key, kind):
    import strips
    d = verdicts.app_dir(run) / "strips"
    d.mkdir(exist_ok=True)
    p = d / strips.name(key, kind)
    if not p.exists():
        c = candidate(run, key)
        with RENDER:
            if not p.exists():
                if kind == "strip":
                    strips.render_one(c, d)
                else:
                    strips.render_overview(c, p)
    return p.read_bytes()


ZOOMED = [None, None]            # (results folder, candidate, its files) and the three pictures of the candidate zoomed last: the next step is then quick
ZOOM_LOCK = threading.Lock()


def zoomed(run, key, step, at=None):
    """The strip of a candidate with a wider or narrower cut-out, or one around the photo px at = (x, y) (zoom and dragging on the review
    page), as JPEG bytes.  Writes no file."""
    import strips
    c = candidate(run, key)
    what = (str(run), key, c.get("prev_path"), c["path"], c.get("next_path"))
    with ZOOM_LOCK:
        if ZOOMED[0] != what:
            ZOOMED[:] = None, None
            with RENDER:
                ZOOMED[:] = what, strips.zoom_frames(c)
        return strips.render_zoomed(c, ZOOMED[1], step, at)


# ------------------------------------------------------------------ steps 2-6 (compose_job.py)
COMPOSE_STEPS = ("lenses", "measure", "select", "base", "quick", "layer", "colours", "export")
COMPOSE_PICTURES = {"base_check": "base_check.jpg", "layer_preview": "layer_preview.jpg", "layer_check": "layer_check.jpg"}
VIEWS = {}                 # (results folder, "" or "quick") -> (layer.json mtime, layerview.LayerView): steps 6b, 6c
VIEWS_LOCK = threading.Lock()


def layer_view(run, sub=""):
    """The opened layer build of a results folder (sub "": the full layer of 6c; "quick": the quick test of 6b),
    opened again when its layer.json changes; None if there is none."""
    import layerview
    import compose_job
    p = Path(run) / "compose" / sub / "layer.json"
    if not p.exists():
        return None
    mt = p.stat().st_mtime
    key = (str(run), sub)
    with VIEWS_LOCK:
        v = VIEWS.get(key)
        if v is None or v[0] != mt:
            old = VIEWS.pop(key, None)
            v = (mt, layerview.LayerView(run, pick=compose_job.pick, sub=sub))
            VIEWS[key] = v
            if old is not None:
                del old
                if not (GLOW_LOCK.locked() or JOB and JOB.status == "running" and JOB.kind in ("compose_layer", "compose_quick")):   # never during a build
                    layerview.cleanup(Path(run) / "compose" / sub, v[1].bid)    # files of older builds, if closed
        return v[1]


def quick_state(c):
    """The quick test (6b) in the compose folder c, for the page; None if there is none."""
    return kept(c / "quick" / "layer.json", _quick_part)


def _quick_part(qj):
    import compose_job
    if not qj:
        return None
    return dict(made=qj.get("made"), base=qj.get("base"), view=qj.get("view"), glow=qj.get("glow"),
                filters=qj.get("filters"), summary=qj.get("summary"),
                meteors=[dict(uid=m["uid"], file=m["file"], ids=m["ids"], geminid=m["geminid"], showers=compose_job.showers_of(m), arc_deg=m["arc_deg"],
                              box=m["box"], b=(m.get("glow") or {}).get("b"))
                         for m in qj.get("meteors", []) if m.get("placed")])


def _lenses_part(lj):
    return {k: dict(ok=g.get("ok"), family=g.get("family"), f_mm=g.get("f_mm_estimated"),
                    rms_px=(g.get("fit") or {}).get("rms_px"), holdout_px=(g.get("holdout") or {}).get("rms_px"),
                    stars_found=(g.get("fit") or {}).get("stars_found"), why=g.get("why"),
                    frames=(g.get("fit") or {}).get("frames"))
            for k, g in lj.get("groups", {}).items()} if lj else None


def _measure_part(mj):
    fr = mj.get("frames", [])
    ms = [m for f in fr for m in f.get("meteors", [])]
    return dict(made=mj.get("made"), frames=len(fr), solved=sum(1 for f in fr if f.get("ok")),
                meteors=len(ms), measured=sum(1 for m in ms if m.get("ok")),
                short=any(f.get("ok") and f.get("meteors") and (f.get("ends") or 0) < 2 for f in mj["frames"])) if mj else None       # short: measured before 1.3.2


def _select_part(sj):
    import compose_job
    from collections import Counter
    ms = sj.get("meteors", [])
    return dict(made=sj.get("made"), summary=sj.get("summary"), settings=sj.get("settings"),
                clock_offsets=sj.get("clock_offsets"), showers=compose_job.shower_counts(ms),
                old=any("showers" not in r for r in ms),           # sorted before version 1.1: Geminids only
                bodies=sorted(Counter(r["body"] for r in ms).items(), key=lambda kv: -kv[1]),
                nights=sorted(Counter(compose_job.night_of(r["time"]) for r in ms).items()),
                arc_deg=[round(float(r["arc_deg"]), 2) for r in ms]) if sj else None


def _base_part(bj):
    rep = bj.get("report") or {}
    return dict(made=bj.get("made"), base=bj.get("base"), size=bj.get("size"), seed=bj.get("seed"),
                ok=bool(bj.get("map")), why=rep.get("why"), tiles_solved=rep.get("tiles_solved"),
                tiles_total=rep.get("tiles_total"), rms_px=rep.get("rms_median"),
                holdout_px=rep.get("holdout_rms_median"), stars=rep.get("stars"), star_list=bj.get("star_list")) if bj else None


def _placed_files(yj):
    return {m["file"] for m in yj.get("meteors", []) if m.get("placed")}


def _layer_part(yj):
    return dict(made=yj.get("made"), base=yj.get("base"), filters=yj.get("filters"), display=yj.get("display"),
                glow=yj.get("glow"), summary=yj.get("summary"), view=yj.get("view")) if yj else None


def compose_state(run):
    """What the steps 2-6 have written in RUN/compose, for the page.  Each part is read again only when its file has changed."""
    c = Path(run) / "compose"
    out = dict(run=str(run), have={})
    for name, make in (("lenses", _lenses_part), ("measure", _measure_part), ("select", _select_part), ("base", _base_part), ("layer", _layer_part)):
        part = kept(c / f"{name}.json", make)
        if part:
            out[name] = part
    if "layer" in out:
        out["layer"] = dict(out["layer"], tiffs=sorted((p.name for p in c.glob("*.tif") if not p.name.startswith("._")), key=lambda n: (c / n).stat().st_mtime))
    q = quick_state(c)
    if q:
        out["quick"] = q
    files = (kept(c / "layer.json", _placed_files) or set()) | (kept(c / "quick" / "layer.json", _placed_files) or set())
    if files:
        import colour                                            # the white balance: photos with a meteor on the picture, those read, those without RAW data
        day = kept(c / colour.FILE, whole) or {}
        out["colour"] = dict(photos=len(files), known=sum(f in day for f in files), plain=sum(f in day and day[f] is None for f in files))
    for k, n in COMPOSE_PICTURES.items():
        p = c / n
        if p.exists():
            out["have"][k] = int(p.stat().st_mtime)
    return out


def compose_filters(b):
    """The page's meteor filter, checked: a dict with compose_job.FILTER_DEFAULT keys."""
    import compose_job
    f = dict(compose_job.FILTER_DEFAULT)
    g = b.get("filters") or {}
    if g.get("shower", "both") not in ("geminid", "shower", "other", "both"):
        raise ValueError("shower must be shower, other or both")
    if g.get("code", "GEM") not in compose_job.SH.SHOWERS:
        raise ValueError(f"unknown meteor shower: {g['code']}")
    f.update(shower=g.get("shower", "both"), code=g.get("code", "GEM"), min_deg=float(g.get("min_deg") or 0), max_deg=float(g.get("max_deg") or 0),
             bright_min_pct=min(max(float(g.get("bright_min_pct") or 0), 0.0), 99.0),
             bodies=[str(x) for x in g.get("bodies") or []], nights=[str(x) for x in g.get("nights") or []],
             drop_edge=bool(g.get("drop_edge")), dedupe=bool(g.get("dedupe", True)))
    return f


def compose_picks(run, b):
    """How many meteors the filter keeps, and how they split by shower, camera and night (for the page).
    n_sorted: among all sorted meteors; n (and the split): among those placed on the base, when a layer is built."""
    import compose_job
    from collections import Counter
    sj = kept(Path(run) / "compose" / "select.json", whole)
    if not sj:
        return dict(n=0, n_sorted=0)
    f = compose_filters(b)
    n_sorted = len(compose_job.pick(sj, spec=f))
    lv = None
    try:
        lv = layer_view(run)
    except ValueError:                       # a layer built by an older version: no placed set
        pass
    p = lv.picks(f) if lv else compose_job.pick(sj, spec=f)
    return dict(n=len(p), n_sorted=n_sorted, placed=len(lv.rows) if lv else None, built=lv is not None,
                code=f["code"], shower=sum(1 for r in p if f["code"] in compose_job.showers_of(r)),
                other=sum(1 for r in p if f["code"] not in compose_job.showers_of(r)),
                bodies=dict(Counter(r["body"] for r in p)), nights=dict(Counter(compose_job.night_of(r["time"]) for r in p)),
                arc_deg=[round(float(r["arc_deg"]), 2) for r in p], filters=f)


def compose_args(run, step, b):
    """Command line of compose_job.py for one step, from the page's fields (numbers checked here)."""
    import colour
    args = ["--output", run]
    if step == "measure" and b.get("redo"):
        args.append("--redo")
    if step == "base":
        base = b.get("base") or ""
        if not Path(base).is_file():
            raise ValueError(f"base picture not found: {base}")
        args += ["--base", str(Path(base))]
        stars = b.get("stars") or []
        if stars:
            if len(stars) != 2:
                raise ValueError("click exactly two stars, or none")
            args += ["--stars", ";".join(f"{float(s['x']):.1f},{float(s['y']):.1f},{s['name']}" for s in stars)]
    num = lambda k, d=1.0: str(float(b[k]) if b.get(k) is not None else d)
    even, balance = str(min(max(float(num("even", 0.0)), 0.0), 1.0)), json.dumps(colour.setting(b.get("colour")))
    if step == "quick":
        args += ["--n", str(min(max(int(b.get("n") or 30), 1), 300)), "--filters", json.dumps(compose_filters(b)),
                 "--core-size", num("core_size"), "--halo-size", num("halo_size")]
    if step == "layer":
        args += ["--filters", json.dumps(compose_filters(b)), "--core-size", num("core_size"), "--halo-size", num("halo_size"),
                 "--gain", num("gain"), "--gamma", num("gamma"), "--trail", num("trail"), "--core", num("core"), "--halo", num("halo"), "--sat", num("sat"), "--even", even, "--colour", balance]
    if step == "export":
        args += ["--filters", json.dumps(compose_filters(b)), "--gain", num("gain"), "--gamma", num("gamma"),
                 "--trail", num("trail"), "--core", num("core"), "--halo", num("halo"), "--sat", num("sat"), "--even", even, "--colour", balance]
        bg = b.get("background") or "black"
        if bg not in ("black", "transparent"):
            raise ValueError("the background must be black or transparent")
        args += ["--background", bg]
        if (b.get("name") or "").strip():
            import compose_job
            name = compose_job.clean_tiff_name(b["name"])
            if (Path(run) / "compose" / name).exists() and not b.get("overwrite"):
                raise ValueError(f"{name} already exists in the compose folder: choose another name, or confirm to replace it")
            args += ["--name", name]
    return args


def base_thumb(path, width=2400):
    """The base picture reduced, for picking two stars; returns JPEG bytes and the scale (thumb px per base px).
    starpick keeps the picture in memory, so the zoom window's crops that follow are quick."""
    import starpick
    return starpick.thumb(path, width)


# ------------------------------------------------------------------ the web server
class Handler(BaseHTTPRequestHandler):
    server_version = "MeteorApp/1"

    def log_message(self, fmt, *args):
        pass

    def _host_ok(self):
        h = (self.headers.get("Host") or "").split(":")[0]
        return h in ("127.0.0.1", "localhost")

    def _send(self, code, body, ctype="application/json; charset=utf-8", cache=False):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode("utf-8")
        elif isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "max-age=3600" if cache else "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _err(self, e, code=400):
        self._send(code, {"error": str(e)})

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}") if n else {}

    def do_GET(self):
        if not self._host_ok():
            return self._err("forbidden", 403)
        u = urllib.parse.urlparse(self.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        try:
            if u.path.startswith("/api/") and u.path not in LIGHT:
                load_rest()
            if u.path in ("/", "/index.html"):
                return self._send(200, (WEB / "index.html").read_bytes(), "text/html; charset=utf-8")
            if u.path in ("/review", "/review.html"):
                return self._send(200, (WEB / "review.html").read_bytes(), "text/html; charset=utf-8")
            if u.path.startswith("/web/"):
                f = (WEB / u.path[5:]).resolve()
                if not inside(f, WEB) or not f.is_file():
                    return self._err("not found", 404)
                if f.suffix == ".png":
                    return self._send(200, f.read_bytes(), "image/png", cache=True)
                ct = {".css": "text/css", ".js": "text/javascript"}.get(f.suffix, "application/octet-stream")
                return self._send(200, f.read_bytes(), ct + "; charset=utf-8")
            if u.path in ("/compose", "/compose.html"):             # steps 5-6 are now panels of the one page
                return self._send(200, (WEB / "index.html").read_bytes(), "text/html; charset=utf-8")
            if u.path == "/api/compose/state":
                return self._send(200, compose_state(norm(q["dir"])))
            if u.path == "/api/compose/picture":
                name = COMPOSE_PICTURES.get(q.get("name", ""))
                if not name:
                    return self._err("unknown picture", 404)
                p = Path(norm(q["dir"])) / "compose" / name
                return self._send(200, p.read_bytes(), "image/jpeg")
            if u.path == "/api/compose/view":                       # steps 6b, 6c: the live picture (overview or a detail)
                lv = layer_view(norm(q["dir"]), "quick" if q.get("quick") == "1" else "")
                if lv is None:
                    return self._err("no meteor layer built yet", 404)
                import colour
                f = compose_filters(dict(filters=json.loads(q.get("f") or "{}")))
                L = int(q.get("level") or lv.F)
                box = tuple(int(float(q[k])) for k in ("x0", "y0", "x1", "y1")) if "x0" in q else None
                with RENDER:
                    jpg, box, n, ms = lv.jpeg(f, tuple(float(q.get(k, 1)) for k in ("trail", "core", "halo")),
                                              float(q.get("gain", 1)), float(q.get("gamma", 1)), L=L, box=box,
                                              mode=q.get("mode", "screen"), quality=94 if L < lv.F else 88,
                                              sat=min(max(float(q.get("sat", 1)), 0), 10), even=min(max(float(q.get("even", 0)), 0), 1), colour=colour.setting(q.get("colour")))
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(jpg)))
                self.send_header("X-Box", ",".join(map(str, box)))
                self.send_header("X-Level", str(L))
                self.send_header("X-Count", str(n))
                self.send_header("X-Ms", f"{ms:.0f}")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(jpg)
                return
            if u.path == "/api/compose/picks":
                return self._send(200, compose_picks(norm(q["dir"]), dict(filters=json.loads(q.get("f") or "{}"))))
            if u.path == "/api/compose/stars":
                import skygeom
                return self._send(200, dict(names=sorted(str(n) for n in skygeom.named_stars()["names"])))
            if u.path == "/api/compose/crop":                       # zoom window of the star picker
                import starpick
                jpg, (x0, y0) = starpick.crop(q["path"], float(q["x"]), float(q["y"]), int(float(q.get("half", 100))),
                                              int(float(q.get("zoom", 2))))
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(jpg)))
                self.send_header("X-Origin", f"{x0},{y0}")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(jpg)
                return
            if u.path == "/api/compose/snap":                       # the star nearest to a click
                import starpick
                return self._send(200, dict(star=starpick.snap(q["path"], float(q["x"]), float(q["y"]), float(q.get("r", 12)))))
            if u.path == "/api/compose/base_thumb":
                jpg, sc, W, H = base_thumb(q["path"])
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(jpg)))
                self.send_header("X-Scale", f"{sc:.8f}")
                self.send_header("X-Size", f"{W}x{H}")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(jpg)
                return
            if u.path == "/api/window":                              # web/window.js and a second start of the app ask this
                return self._send(200, dict(app="Meteor App", version=VERSION, window=WINDOW is not None, own=OWN_WINDOW))
            if u.path == "/api/state":
                return self._send(200, dict(job=JOB.info(0) if JOB else None, runs=known_runs(), runs_dir=str(RUNS)))
            if u.path == "/api/job":
                end = time.time() + min(float(q.get("wait") or 0), 240)      # wait=60: answer when the job has ended, or after 60 s
                while JOB and JOB.status == "running" and time.time() < end:
                    time.sleep(0.2)
                return self._send(200, dict(job=JOB.info(int(q.get("lines", 200))) if JOB else None, marks=MARKS[0]))
            if u.path == "/api/run":
                return self._send(200, run_summary(norm(q["dir"])))
            if u.path == "/api/candidates":
                run = norm(q["dir"])
                return self._send(200, dict(run=run_summary(run), rows=candidates(run)))
            if u.path in ("/api/strip", "/api/overview"):
                kind = "strip" if u.path == "/api/strip" else "overview"
                if kind == "strip" and (int(q.get("zoom") or 0) or "x" in q):
                    at = (float(q["x"]), float(q["y"])) if "x" in q else None
                    return self._send(200, zoomed(norm(q["dir"]), q["key"], int(q.get("zoom") or 0), at), "image/jpeg", cache=True)
                return self._send(200, picture(norm(q["dir"]), q["key"], kind), "image/jpeg", cache=True)
            return self._err("not found", 404)
        except Exception as e:
            return self._err(e, 500 if not isinstance(e, (KeyError, ValueError)) else 400)

    def do_POST(self):
        if not self._host_ok() or (self.headers.get("Origin") and urllib.parse.urlparse(self.headers["Origin"]).hostname
                                   not in ("127.0.0.1", "localhost")):
            return self._err("forbidden", 403)
        u = urllib.parse.urlparse(self.path)
        try:
            b = self._body()
            if u.path not in LIGHT:
                load_rest()
            if u.path == "/api/window/title" and WINDOW_TITLE:       # another language was chosen (web/window.js)
                WINDOW_TITLE(str(b.get("page")), str(b.get("title"))[:200])
                return self._send(200, dict(ok=True))
            if u.path == "/api/window/open" and WINDOW:              # a second start of the app, or a link to a second page
                page = str(b.get("page") or "")
                if page and (page[0] != "/" or page[:2] == "//"):
                    raise ValueError("not a page of this app")
                WINDOW(page)
                return self._send(200, dict(ok=True))
            if u.path == "/api/browse":
                return self._send(200, dict(folder=browse(b.get("initial", ""), b.get("title", ""))))
            if u.path == "/api/plan":
                folder = check_photo_folder(b.get("folder"))
                run = check_run_dir(folder, b.get("run"))
                saved = same_path(run_input(run), folder)
                if saved:
                    remember(folder, run)
                return self._send(200, dict(folder=folder, run=run, saved=saved, summary=run_summary(run, check_folder=True),
                                            default_copy_to=default_copy_dir(folder)))
            if u.path == "/api/scan":
                folder = check_photo_folder(b.get("folder"))
                run = check_run_dir(folder, b.get("run"))
                args = ["--input", folder, "--output", run, "--workers", str(int(b.get("workers") or 0))]
                job = start_job("scan", run, args, f"scan of {folder}")
                remember(folder, run)
                return self._send(200, dict(job=job.info()))
            if u.path == "/api/search":
                folder = check_photo_folder(b.get("folder"))
                run = check_run_dir(folder, b.get("run"))
                args = ["--input", folder, "--output", run, "--workers", str(int(b.get("workers") or 0)),
                        "--max-sky", str(float(b.get("max_sky") or 40)), "--min-star-share", str(float(b.get("min_star_share") or 0.10))]
                for k in ("start", "end"):
                    if (b.get(k) or "").strip():
                        args += [f"--{k}", b[k].strip().replace("T", " ")]
                scan = read_json(Path(run) / "app" / "scan.json", {}) or {}
                import finder_job                                # its rule for the number of workers, its time per frame
                nw = finder_job.workers(int(b.get("workers") or 0))
                est = scan.get("readable", 0) * finder_job.SEC_PER_FRAME * 12 / max(nw, 1) / 60
                record = None
                if est > LONG_JOB_MIN and job_tool():
                    record = "meteor_app_" + Path(run).name
                job = start_job("run", run, args, f"meteor search of {folder}", record)
                remember(folder, run)
                return self._send(200, dict(job=job.info(), est_minutes=round(est, 1), record=record))
            if u.path == "/api/browse_file":
                return self._send(200, dict(file=browse_file(b.get("initial", ""), b.get("title", ""), b.get("kinds"))))
            if u.path == "/api/compose/run":
                run = norm(b["dir"])
                step = b.get("step")
                if step not in COMPOSE_STEPS:
                    raise ValueError(f"unknown step {step}")
                if not (Path(run) / "app" / "candidates.json").exists():
                    raise ValueError("this results folder has no finished search (step 1)")
                if verdicts.missing(run, step):
                    raise ValueError(verdicts.missing(run, step))
                args = compose_args(run, step, b)
                if step in ("layer", "quick"):
                    with VIEWS_LOCK:                 # close the old build's files, so the new build can remove them
                        VIEWS.pop((str(run), "quick" if step == "quick" else ""), None)
                record = None
                if job_tool() and (step == "measure" or (step == "layer" and int(b.get("n_meteors") or 0) > 1500)):
                    record = f"meteor_app_{step}_" + Path(run).name           # may run longer than 30 min
                labels = dict(lenses="step 5: lens of every camera", measure="step 5: measure the meteors in the RAW files",
                              select="step 5: sort the meteors (shower, duplicates)", base="step 6a: base picture coordinates",
                              quick="step 6b: quick test of the glow", layer="step 6c: place every meteor on the base",
                              colours="step 6: read the white balance of the photos", export="step 6c: write the 16-bit TIFF layer")
                job = start_job("compose_" + step, run, args, labels[step], record, script="compose_job.py")
                return self._send(200, dict(job=job.info()))
            if u.path == "/api/compose/glow":                       # step 6b: new glow sizes for the test meteors
                if b.get("ready"):
                    threading.Thread(target=ready_glow_helper, args=(norm(b["dir"]),), daemon=True).start()
                    return self._send(200, dict(ok=True))
                return self._send(200, new_glow_size(norm(b["dir"]), float(b["core_size"]), float(b["halo_size"])))
            if u.path == "/api/strips":
                run = norm(b["dir"])
                return self._send(200, dict(job=start_job("strips", run, ["--output", run], f"review pictures for {run}").info()))
            if u.path == "/api/stop":
                if JOB and JOB.status == "running":
                    JOB.stop()
                return self._send(200, dict(ok=True))
            if u.path == "/api/verdict":
                run = norm(b["dir"])
                warn = verdicts.set_marks(run, b.get("marks") or [b])
                MARKS[0] += 1
                return self._send(200, dict(ok=True, warning=warn, counts=verdicts.counts(run)))
            if u.path == "/api/verdicts":                           # many at once, by candidate number: for an AI or a script (AI_GUIDE.md)
                run = norm(b["dir"])
                ids = {str(c["id"]): c["key"] for c in candidates(run)}
                marks = {str(i): v for v in ("M", "N", "U") for i in b.get(v) or []}
                if [i for i in marks if i not in ids]:
                    raise ValueError(f"unknown candidate numbers: {', '.join(i for i in marks if i not in ids)}")
                warn = verdicts.set_verdicts(run, {ids[i]: v for i, v in marks.items()})
                MARKS[0] += 1
                return self._send(200, dict(ok=True, warning=warn, counts=verdicts.counts(run)))
            if u.path == "/api/copy":
                run = norm(b["dir"])
                st = run_settings(run)
                if not st.get("input"):
                    raise ValueError("this results folder has no finished search")
                dest = norm(b.get("dest") or default_copy_dir(st["input"]))
                if not dest:
                    raise ValueError("choose a folder for the copies")
                inc = [v for v in b.get("include", ["M", "U"]) if v in ("M", "U", "N", "unchecked")]
                if not inc:
                    raise ValueError("choose at least one verdict to copy")
                args = ["--output", run, "--copy-to", dest, "--include", ",".join(inc)]
                return self._send(200, dict(job=start_job("copy", run, args, f"copy to {dest}").info()))
            return self._err("not found", 404)
        except Exception as e:
            return self._err(e)


class AppServer(ThreadingHTTPServer):
    """A port already used by another program (an older copy of this app) counts as taken. The standard server sets
    SO_REUSEADDR, which on Windows lets a second program listen on the same port: the browser then reaches either copy."""
    allow_reuse_address = MAC          # on a Mac it means something else: the port may be taken again at once after the app was closed
    allow_reuse_port = False
    request_queue_size = 128           # connections that may wait; with the standard 5, a page that opens while a job starts can lose a script

    def server_bind(self):
        import socket
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        if MAC:                        # as HTTPServer.server_bind, without asking the network for this computer's name (can take many seconds)
            socketserver.TCPServer.server_bind(self)
            self.server_name, self.server_port = self.server_address[:2]
            return
        super().server_bind()


def prepare():
    """Folders for results and settings; a job of an earlier start that still runs is shown again."""
    full_speed()                                                # the live pictures are made in this process
    RUNS.mkdir(parents=True, exist_ok=True)
    SETTINGS.mkdir(parents=True, exist_ok=True)
    reattach()
    threading.Thread(target=load_rest, daemon=True).start()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args()
    prepare()
    srv = None
    for port in range(a.port, a.port + 20):
        try:
            srv = AppServer(("127.0.0.1", port), Handler)
            break
        except OSError:
            continue
    if srv is None:
        raise SystemExit("no free port")
    url = f"http://127.0.0.1:{srv.server_port}/"
    print(f"Meteor app running at {url}  (close this window or press Ctrl+C to stop the app; a running search goes on)", flush=True)
    if not a.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        with GLOW_LOCK:
            close_glow_helper()


if __name__ == "__main__":
    main()
