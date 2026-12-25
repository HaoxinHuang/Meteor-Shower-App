"""Runs the Mac part of the app on Windows with stand-ins for macOS.      python sim_mac.py <folder Contents/Resources/app> <empty work folder> [<folder of pywebview for the Mac>]

The app's own files are the ones in the finished Mac app.  Replaced: sys.platform, the user's folder, the programs in /usr/bin, AppKit and its relatives,
and the window package.  The replaced window asks the app's server for its page, so the server, the chooser, the second window, a job and the end of the
program run as they will on a Mac, only without a picture.  With the third argument the calls to the window package are compared with its real source text.
"""
import inspect
import io
import json
import os
import queue
import re
import socket
import subprocess
import sys
import threading
import time
import types
import unicodedata
import urllib.request
from pathlib import Path

APP, WORK = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
REAL = sys.argv[3] if len(sys.argv) > 3 else ""
HOME = WORK / "home"
HOME.mkdir(parents=True, exist_ok=True)
os.environ["USERPROFILE"] = str(HOME)
os.environ.pop("METEOR_APP_HOME", None)
sys.platform = "darwin"
del socket.SO_EXCLUSIVEADDRUSE                                       # only Windows has it
sys.dont_write_bytecode = True
sys.path.insert(0, str(APP))
DONE, CALLS, ANSWERS, MAIN = [], [], {}, queue.Queue()


def ok(what, good, note=""):
    print(f"  {'ok  ' if good else 'FAIL'}  {what}{': ' if note != '' else ''}{note}", flush=True)
    DONE.append(bool(good))


# ------------------------------------------------------------------------------------ /usr/bin
_run, _Popen = subprocess.run, subprocess.Popen


def run(args, **k):
    if str(args[0]).startswith("/usr/"):
        CALLS.append((args, k))
        a = ANSWERS.get(Path(args[0]).name, (0, ""))
        a = a(args) if callable(a) else a
        return subprocess.CompletedProcess(args, a[0], a[1], "")
    return _run(args, **k)


class Popen(_Popen):
    def __init__(self, args, **k):
        CALLS.append((args, dict(k)))
        self.fake = str(args[0]).startswith("/usr/")
        if self.fake:
            self.pid, self.returncode = 0, 0
            return
        super().__init__(args, **k)

    def __del__(self, **k):
        if not self.fake:
            super().__del__()


subprocess.run, subprocess.Popen = run, Popen


# ------------------------------------------------------------------------------------ AppKit and relatives, the window package
class Obj:
    """Takes every call and notes it."""

    def __init__(self, name="", **k):
        self.__dict__.update(k, _name=name)

    def __getattr__(self, n):
        if n.startswith("__"):
            raise AttributeError(n)
        return lambda *a: (CALLS.append((f"{self._name}.{n}", a)), Obj(f"{self._name}.{n}"))[1]


def module(name, **k):
    m = types.ModuleType(name)
    m.__dict__.update(k)
    sys.modules[name] = m
    return m


class Panel(Obj):
    def runModal(self):
        ok("the chooser runs on the main thread", threading.current_thread() is threading.main_thread())
        CALLS.append(("panel", {n: a for n, a in CALLS if str(n).startswith("panel.")}))
        return 1 if ANSWERS["panel"] else 0

    def URL(self):
        return Obj("url", path=lambda: ANSWERS["panel"])


screen = Obj("screen", visibleFrame=lambda: Obj("frame", size=types.SimpleNamespace(width=1440.0, height=875.0)))
module("AppKit", NSOpenPanel=Obj("NSOpenPanel", openPanel=lambda: Panel("panel")), NSApplication=Obj("NSApplication"), NSAppearance=Obj("NSAppearance"),
       NSScreen=Obj("NSScreen", mainScreen=lambda: screen))
module("Foundation", NSURL=Obj("NSURL", fileURLWithPath_isDirectory_=lambda p, d: ("url", p, d)))
module("UniformTypeIdentifiers", UTType=Obj("UTType", typeWithIdentifier_=lambda s: s))
helper = module("PyObjCTools.AppHelper", callAfter=lambda f, *a: MAIN.put((f, a)))
module("PyObjCTools", AppHelper=helper)


class Event(list):
    def __iadd__(self, f):
        self.append(f)
        return self

    def fire(self):
        for f in self:
            threading.Thread(target=f).start()


class Window:
    every = []

    def __init__(self, title, url, **k):
        self.url, self.k, self.title, self.native, self.page = url, k, title, None, ""
        self.events = types.SimpleNamespace(closed=Event(), loaded=Event(), shown=threading.Event())
        Window.every.append(self)
        MAIN.put((self.load, ()))

    def load(self):
        self.native = object()
        self.page = urllib.request.urlopen(self.url, timeout=20).read().decode("utf-8")
        self.events.loaded.fire()

    def load_url(self, url):
        self.url = url
        MAIN.put((self.load, ()))

    def evaluate_js(self, s):
        if threading.current_thread() is threading.main_thread():
            ok("evaluate_js not on the main thread (it would wait for ever)", False)
        CALLS.append(("js", s))
        return re.search(r"<title>(.*?)</title>", self.page)[1] if "document.title" in s else None

    def set_title(self, t):
        self.title = t

    def restore(self):
        CALLS.append(("restore", self.url))

    def show(self):
        CALLS.append(("show", self.url))

    def destroy(self):
        def close():
            Window.every.remove(self)
            self.events.closed.fire()
        MAIN.put((close, ()))


def start(func=None, args=None, **k):
    CALLS.append(("start", k))
    if func:
        threading.Thread(target=func, daemon=True).start()
    while Window.every:
        try:
            f, a = MAIN.get(timeout=0.2)
        except queue.Empty:
            continue
        f(*a)


webview = module("webview", create_window=lambda title, url, **k: Window(title, url, **k), start=start)
module("webview.menu", Menu=lambda t, i: (t, i), MenuAction=lambda t, f: (t, f))
cocoa = module("webview.platforms.cocoa", BrowserView=Obj("BrowserView", app=Obj("app")))
module("webview.platforms", cocoa=cocoa)


# ------------------------------------------------------------------------------------ the checks
def names(app):
    import mac
    ok("the app is taken as packed", app.PACKED and app.HOME == HOME / "Meteor App" and app.SETTINGS == HOME / "Library/Application Support/MeteorApp", f"results ~/{app.HOME.relative_to(HOME).as_posix()}, settings ~/{app.SETTINGS.relative_to(HOME).as_posix()}")
    ok("a script is started by Python itself", app.command("finder_job.py", "run", "x") == [sys.executable, str(APP / "finder_job.py"), "run", "x"])
    a, b = "/Volumes/Fotos/März ガ", "/volumes/fotos/" + unicodedata.normalize("NFD", "MÄRZ ガ")
    ok("two spellings of one folder are one", app.same_path(a, b) and app.inside(b + "/x", a) and not app.inside(a, b + "/x") and not app.same_path(a, a + "2"))
    d1, d2 = app.default_run_dir(str(HOME / "März ガ")), app.default_run_dir(str(HOME / unicodedata.normalize("NFD", "März ガ")))
    ok("the results folder keeps its name", d1 == d2 and d1.name == "März_ガ", d1.name)
    for text, want in (('(\n    "zh-Hans-US",\n    "en-US"\n)\n', "zh"), ('(\n    ja,\n    "en-US"\n)\n', "ja"), ('(\n    "de-DE",\n    "ja-JP"\n)\n', "en"), ("", "en")):
        ANSWERS["defaults"] = (0, text)
        ok(f"language from {text.split()[1:2] or 'nothing'}", mac.language() == want, mac.language())
    ANSWERS["defaults"] = (0, '(\n    "ja-JP"\n)\n')
    deep = HOME / "Photos/2026"
    deep.mkdir(parents=True, exist_ok=True)
    ok("where the chooser starts", mac.start_folder(str(deep)) == str(deep) and mac.start_folder(str(deep / "gone/x")) == str(deep) and mac.start_folder("") == str(HOME) and mac.start_folder("abc") == str(HOME))
    ANSWERS["osascript"] = lambda a: (0, "/Volumes/A “B” \\ 'c'\n")
    ok("chooser by script", mac.choose_by_script("folder", str(deep), 'Titel "x"') == "/Volumes/A “B” \\ 'c'" and CALLS[-1][0][3:] == ["folder", str(deep), 'Titel "x"'] and "Titel" not in CALLS[-1][0][2])
    ANSWERS["osascript"] = (1, "")
    ok("chooser by script, cancelled", mac.choose_by_script("picture", "", "t") == "")
    import dialog
    old, sys.argv, out = sys.argv, ["dialog.py", "folder", "", "t"], io.TextIOWrapper(io.BytesIO(), encoding="ascii")
    ANSWERS["osascript"] = (0, "/x y/ü\n")
    sys.stdout, keep = out, sys.stdout
    try:
        dialog.main()
    finally:
        sys.stdout, sys.argv = keep, old
    out.flush()
    got = out.buffer.getvalue().decode("utf-8")
    ok("dialog.py", got.strip() == "/x y/ü", repr(got))


def folders(app):
    import finder_job
    d = WORK / "card"
    for p in ("DCIM/a.jpg", "DCIM/._a.jpg", "DCIM/.DS_Store", ".Trashes/501/gone.jpg", ".fseventsd/x", ".Spotlight-V100/y.jpg", "DCIM/b.jpg"):
        (d / p).parent.mkdir(parents=True, exist_ok=True)
        (d / p).write_bytes(p.encode())
    got = [p.relative_to(d).as_posix() for p in finder_job.exif.find_images(d)]
    ok("photos on a memory card", got == ["DCIM/a.jpg", "DCIM/b.jpg"], got)
    n, _ = finder_job.folder_state(d)
    ok("files counted", n == {".JPG": 2}, n)
    scan, os.scandir = os.scandir, lambda p: (_ for _ in ()).throw(PermissionError(1, "Operation not permitted"))
    try:
        app.check_photo_folder(str(d))
        ok("a folder that macOS keeps closed", False)
    except ValueError as e:
        ok("a folder that macOS keeps closed", "System Settings" in str(e), e)
    finally:
        os.scandir = scan


class Ended(BaseException):
    pass


def main_to_end(start_window, ended):
    """start_window.main() until it ends the process; os._exit is replaced."""
    def end(code):
        ended.append(code)
        raise Ended
    os._exit = end
    try:
        start_window.main()
    except Ended:
        pass


def wait(what, limit=30):
    t = time.time()
    while time.time() - t < limit:
        v = what()
        if v:
            return v
        time.sleep(0.05)


def windows(app):
    import start_window
    ended = []
    port, note = 8866, {}
    url = f"http://127.0.0.1:{port}"
    ask = lambda p, **b: json.loads(urllib.request.urlopen(urllib.request.Request(url + p, json.dumps(b).encode() if b is not None else None, {"Content-Type": "application/json"}), timeout=60).read())
    get = lambda p: json.loads(urllib.request.urlopen(url + p, timeout=60).read())
    photo = WORK / "photos"
    photo.mkdir(exist_ok=True)
    from PIL import Image
    Image.new("RGB", (600, 400)).save(photo / "P1.jpg")

    def user():
        try:
            wait(lambda: Window.every and Window.every[0].title != "Meteor App" or len(CALLS) > 400, 10)
            note["title"] = Window.every[0].title
            note["own"] = get("/api/window")
            ANSWERS["panel"] = "/Volumes/Karte 1/夜空"
            note["folder"] = ask("/api/browse", initial=str(photo), title="写真フォルダーを選択")
            note["calls"] = [c for c in CALLS if str(c[0]).startswith("panel.")]
            ANSWERS["panel"] = ""
            note["none"] = ask("/api/browse_file", initial="", title="t", kinds=["a", "b"])
            note["calls2"] = [c for c in CALLS if str(c[0]).startswith("panel.")][len(note["calls"]):]
            n = len(CALLS)
            note["job"] = ask("/api/scan", folder=str(photo), run=str(WORK / "results"))
            note["end"] = wait(lambda: (j := get("/api/job")["job"])["status"] != "running" and j, 90)
            note["job calls"] = CALLS[n:]
            ask("/api/window/open", page="/review?dir=x")
            wait(lambda: len(Window.every) == 2)
            time.sleep(1)
            note["two"] = [w.url for w in Window.every]
            n = len(CALLS)
            ask("/api/window/open", page="/?dir=x#s3")
            time.sleep(1.5)
            note["home"] = [w.url for w in Window.every], [c[0] for c in CALLS[n:]]
            ask("/api/window/open")
        except Exception as e:
            note["error"] = repr(e)
        finally:
            for w in list(Window.every):
                w.destroy()
    threading.Thread(target=user, daemon=True).start()
    sys.argv = ["start_window.py", "--port", str(port)]
    main_to_end(start_window, ended)
    ok("no error on the way", "error" not in note, note.get("error", ""))
    ok("the window shows the page of the server", note.get("title") not in (None, ""), note.get("title"))
    k = next(c[1] for c in CALLS if c[0] == "start")
    ok("menu and language", k["gui"] == "cocoa" and k["private_mode"] is False and k["localization"]["cocoa.menu.copy"] == "コピー" and k["menu"][0][0] == "__app__" and "テスト" in k["menu"][0][1][0][0])
    ok("window size fits the screen", Window and any(c[0] == "NSAppearance.appearanceNamed_" for c in CALLS))
    ok("folder chosen", note["folder"] == dict(folder=str(Path("/Volumes/Karte 1/夜空"))), note["folder"])
    d = {n: a for n, a in note["calls"]}
    ok("chooser for a folder", d["panel.setCanChooseDirectories_"] == (True,) and d["panel.setCanChooseFiles_"] == (False,) and d["panel.setMessage_"] == ("写真フォルダーを選択",) and d["panel.setDirectoryURL_"][0][1] == str(photo) and "panel.setAllowedContentTypes_" not in d)
    d = {n: a for n, a in note["calls2"]}
    ok("chooser for a picture, cancelled", note["none"] == dict(file="") and d["panel.setCanChooseFiles_"] == (True,) and d["panel.setAllowedContentTypes_"] == (["public.tiff", "public.png", "public.jpeg"],))
    job = [c for c in note["job calls"] if len(c[0]) > 2 and "finder_job" in str(c[0][1])]
    ok("a job in a session of its own", len(job) == 1 and job[0][1]["start_new_session"] is True and job[0][0][0] == sys.executable, note["end"]["status"])
    awake = [c for c in note["job calls"] if "caffeinate" in str(c[0][0])]
    ok("the Mac is kept awake for it", len(awake) == 1 and awake[0][0][1:3] == ["-i", "-w"] and awake[0][0][3].isdigit())
    ok("second window", len(note["two"]) == 2 and note["two"][1] == f"{url}/review?dir=x", note["two"])
    ok("a link back to the stages closes the review window", note["home"][0] == [f"{url}/?dir=x#s3"] and {"restore", "show"} <= set(note["home"][1]), note["home"])
    ok("the program ends", ended == [0], ended)


def no_window(app):
    """The window package cannot start: the page in the browser, a dialog with Open and Quit."""
    import start_window
    import webbrowser
    ended, opened, asked = [], [], []
    webbrowser.open = lambda u, *a: opened.append(u)
    cocoa.BrowserView = None
    webview.create_window = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no window server"))
    ANSWERS["osascript"] = lambda a: (asked.append(a), (0, "") if len(asked) < 3 else (1, ""))[1]
    sys.argv = ["start_window.py", "--port", "8867"]
    main_to_end(start_window, ended)
    ok("without a window: browser and dialog, Open twice, then Quit", ended == [0] and opened == ["http://127.0.0.1:8867/"] * 3 and len(asked) == 3 and asked[0][4:] == ["終了", "ページを開く"], opened)
    ok("the reason is kept", "no window server" in (app.SETTINGS / "window_error.txt").read_text(encoding="utf-8"))


def real_package(folder):
    """Every call that mac.py makes to a window is there in the real package, with these argument names."""
    import ast
    src = (Path(folder) / "webview/window.py").read_text(encoding="utf-8")
    have = {f.name for c in ast.parse(src).body if isinstance(c, ast.ClassDef) and c.name == "Window" for f in c.body if isinstance(f, ast.FunctionDef)}
    ok("calls to a window", {"load_url", "restore", "show", "destroy", "evaluate_js", "set_title"} <= have)
    init = (Path(folder) / "webview/__init__.py").read_text(encoding="utf-8")
    fn = {f.name: {a.arg for a in f.args.args + f.args.kwonlyargs} for f in ast.parse(init).body if isinstance(f, ast.FunctionDef)}
    ok("arguments of create_window and start", {"title", "url", "width", "height", "min_size", "background_color", "text_select", "zoomable"} <= fn["create_window"] and {"func", "gui", "private_mode", "localization", "menu"} <= fn["start"])
    import mac
    loc = (Path(folder) / "webview/localization.py").read_text(encoding="utf-8")
    ok("names of the menu texts", all(f"'{k}'" in loc for d in mac.MENU.values() for k in d), [k for d in mac.MENU.values() for k in d if f"'{k}'" not in loc] or "")


sys.stdout.reconfigure(encoding="utf-8")
import app                          # noqa: E402
print("names and folders")
names(app)
folders(app)
print("the program with its window")
windows(app)
print("the program without a window")
no_window(app)
if REAL:
    print("the real window package")
    real_package(REAL)
print(f"\n{sum(DONE)} of {len(DONE)} checks passed")
sys.stdout.flush()
import ctypes                       # noqa: E402
ctypes.windll.kernel32.TerminateProcess(ctypes.c_void_p(-1), int(not all(DONE)))
