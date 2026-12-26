"""Test of the app on this computer, with a report as one plain text file.  Made for the Mac app, which was packed on Windows; runs on Windows too.

    python selftest.py [--photos <folder with RAW photos>] [--report <file>] [--open] [--no-window]
    on a Mac:  the menu "Meteor App" > "Test this Mac...", or in Terminal
               "/Applications/Meteor App.app/Contents/MacOS/Meteor App" selftest

    This computer          system, processor, memory
    Packages               every package calculates something small; the picture formats are written and read again
    RAW reader             an artificial RAW file (DNG); with --photos two files of every camera type in that folder
    Worker processes       start, answer, and how much faster several are than one
    The finder             its own test (meteor_finder/mf/selftest.py)
    A small full run       8 artificial photos of the real star sky with 4 meteors, and an artificial sky picture through another lens: every stage from the
                           search to the TIFF, by requests to the app's server as the page sends them.  Known beforehand: where each meteor must come out
    The window             opens for some seconds and reports what it shows

All files lie in a temporary folder, which is deleted at the end.  The report holds no names, no folder names and no photos.  It goes to the desktop; when
that is not allowed, into the folder "Meteor App" in the user's folder.
"""
import argparse
import contextlib
import io
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
MAC = sys.platform == "darwin"
HEAD = """METEOR APP: TEST REPORT
If a check failed, please report it at https://github.com/HaoxinHuang/Meteor-Shower-App/issues and add this file.
It holds no names, no folder names and no photos.
如果有检查没有通过，请在上面的网页报告，并附上这个文件。里面没有姓名、文件夹名，也没有照片。
合格しなかった項目がある場合は、上のページで報告し、このファイルを添付してください。名前、フォルダー名、写真は入っていません。
"""
TEXT, FAILS, N, T0 = [], [], [0], time.time()


# ------------------------------------------------------------------------------------------------- report
def clean(s):
    """Without the user's folder, the user's name and the name of this computer."""
    s = str(s)
    for word, new in ((str(Path.home()), "~"), (str(Path.home()).replace("\\", "\\\\"), "~"), (Path.home().name, "<user>"), (platform.node(), "<computer>"), (platform.node().split(".")[0], "<computer>")):
        if len(word) > 2:
            s = re.sub(re.escape(word), lambda m: new, s, flags=re.I)
    return s


def say(line=""):
    line = clean(line)
    TEXT.append(line)
    with contextlib.suppress(OSError, ValueError, AttributeError):       # (started by a click there is no terminal)
        print(line, flush=True)


def part(title):
    say(f"\n{title}  [{time.time() - T0:.0f} s after the start]")


def check(name, ok, note=""):
    N[0] += 1
    if not ok:
        FAILS.append(name)
    say(f"  {'ok  ' if ok else 'FAIL'}  {name}{': ' if note != '' else ''}{note}")
    return ok


@contextlib.contextmanager
def step(name):
    """One part of the test: an error is written down and the next part goes on."""
    part(name)
    try:
        yield
    except Exception as e:
        check(name, False, f"stopped by an error: {e!r}")
        for line in traceback.format_exc().splitlines()[-14:]:
            say("        " + line)


def command_line(*args):
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


# ------------------------------------------------------------------------------------------------- artificial sky
T_START = datetime(2026, 12, 14, 2, 0, 0)
W, H, F_PX = 3000, 2000, 2000.0                                  # the photos: a 24 mm lens on full frame, 74 x 53 degrees
BW, BH, BF = 3600, 2400, 2500.0                                  # the sky picture: another lens, turned and moved by some degrees
AIM, BASE_AIM = (97.0, 14.0, 12.0), (94.0, 16.0, -9.0)           # right ascension, declination, roll (degrees): between Orion and Gemini
METEORS = [(2, (80.0, 22.0), 9.0, 0.30), (3, (102.0, 5.0), 8.0, 0.22), (4, (88.0, 8.0), 7.0, 0.35), (5, (113.0, 12.0), 6.5, 0.25)]      # photo, start, length, light


def unit(ra, dec):
    ra, dec = np.radians(ra), np.radians(dec)
    return np.array([np.cos(dec) * np.cos(ra), np.cos(dec) * np.sin(ra), np.sin(dec)])


def camera(aim, seconds=0.0):
    """Rotation sky -> camera (x right, y down, z ahead) of a camera on the ground, seconds after the first photo."""
    z = unit(*aim[:2])
    x = np.cross(z, [0, 0, 1])
    x /= np.linalg.norm(x)
    y = np.cross(z, x)
    r = np.radians(aim[2])
    x, y = np.cos(r) * x + np.sin(r) * y, -np.sin(r) * x + np.cos(r) * y
    a = 7.2921159e-5 * seconds
    return np.stack([x, y, z]) @ np.array([[np.cos(a), np.sin(a), 0], [-np.sin(a), np.cos(a), 0], [0, 0, 1]])


def meteor_line(start, length, n=400):
    """Points (n, 3) of a Geminid: from the start away from the radiant."""
    import showers
    rad = np.asarray(showers.radiant("GEM", T_START), float)
    r, s = unit(*rad[:2]) if len(rad) == 2 else rad / np.linalg.norm(rad), unit(*start)
    axis = np.cross(r, s)
    axis /= np.linalg.norm(axis)
    a = np.radians(np.linspace(0, length, n))[:, None]
    return s * np.cos(a) + np.cross(axis, s) * np.sin(a)


def picture(lens, w, h, rng, sky, noise, width, star, meteors=()):
    """Linear RGB: real stars to magnitude 9, a dark sky with noise, meteors [(points of the sky in camera directions, light)]."""
    from scipy import ndimage as ndi
    dirs, mag = star
    img = np.zeros((h, w), np.float32)

    def put(p, v):
        ok = np.isfinite(p).all(1) & (p[:, 0] > 1) & (p[:, 1] > 1) & (p[:, 0] < w - 2) & (p[:, 1] < h - 2)
        p, v = p[ok], np.broadcast_to(v, len(ok))[ok]
        i = np.floor(p).astype(int)
        u = p - i
        for dx, dy in ((0, 0), (1, 0), (0, 1), (1, 1)):
            np.add.at(img, (i[:, 1] + dy, i[:, 0] + dx), v * np.abs(1 - dx - u[:, 0]) * np.abs(1 - dy - u[:, 1]))
    put(lens.project(dirs), 0.055 * 10 ** (-0.4 * (mag - 6.0)) * 2 * np.pi * width ** 2)          # a star of magnitude 6 has a peak of 0.055
    for d, light in meteors:
        p = lens.project(d)
        q = np.linspace(0, len(p) - 1, 6 * len(p))
        p = np.c_[np.interp(q, np.arange(len(p)), p[:, 0]), np.interp(q, np.arange(len(p)), p[:, 1])]
        per_px = len(p) / np.hypot(*np.diff(p, axis=0).T).sum()
        put(p, light * np.sin(np.pi * np.linspace(0, 1, len(p))) ** 0.7 / per_px * np.sqrt(2 * np.pi) * width)
    img = ndi.gaussian_filter(img, width) + sky
    out = np.empty((h, w, 3), np.float32)
    for c, k in enumerate((1.05, 1.0, 1.1)):
        out[..., c] = img * k + rng.normal(0, noise, (h, w)).astype(np.float32)
    return out


def srgb(v):
    v = np.clip(v, 0, 1)
    return np.where(v <= 0.0031308, v * 12.92, 1.055 * np.power(v, 1 / 2.4, dtype=np.float32) - 0.055)


def make_photos(folder, base):
    """The photos, the sky picture, and the true lines of the meteors in both: {file: (line in the photo, line in the sky picture)}."""
    import tifffile
    from PIL import Image
    from PIL.TiffImagePlugin import IFDRational
    import skygeom as G
    z = np.load(HERE / "data" / "basestars.npz")
    V, mag, rng = z["v"], z["m"], np.random.default_rng(7)
    lens, big, truth = G.ideal_lens("rectilinear", F_PX, (H, W)), G.ideal_lens("rectilinear", BF, (BH, BW)), {}
    KB = camera(BASE_AIM)
    for k in range(8):
        K = camera(AIM, 10 * k)
        lines = [(meteor_line(s, n), light) for f, s, n, light in METEORS if f == k]
        img = picture(lens, W, H, rng, 0.012, 0.0025, 1.0, (V @ K.T, mag), [(d @ K.T, light) for d, light in lines])
        when, ex = T_START + timedelta(seconds=10 * k), Image.Exif()
        ex[0x010F], ex[0x0110] = "Meteor App", "Test camera"
        ex.get_ifd(0x8769).update({0x9003: when.strftime("%Y:%m:%d %H:%M:%S"), 0x829A: IFDRational(8), 0x8827: 3200, 0x829D: IFDRational(28, 10),
                                   0x920A: IFDRational(24), 0xA405: 24})      # time, exposure, ISO, aperture, focal length, the same on full frame
        name = f"TEST{k:04d}.JPG"
        Image.fromarray(np.round(srgb(img) * 255).astype(np.uint8)).save(folder / name, quality=95, exif=ex)
        for d, _ in lines:
            truth[name] = (lens.project(d @ K.T), big.project(d @ KB.T))
    img = picture(big, BW, BH, rng, 0.015, 0.0015, 1.2, (V @ KB.T, mag))
    tifffile.imwrite(base, np.round(srgb(img) * 65535).astype(np.uint16), photometric="rgb", compression="zlib")
    return truth


def make_dng(path, w=2400, h=1600):
    """A small artificial RAW file: a grey ramp with a bright square, colour filter RGGB.  Returns the values written."""
    import tifffile
    y, x = np.mgrid[:h, :w]
    a = (1000 + 6000 * x / w).astype(np.uint16)
    a[700:900, 1100:1300] = 20000
    t = [(271, 2, 0, "Meteor App", True), (272, 2, 0, "Test camera", True), (33421, 3, 2, (2, 2), True), (33422, 1, 4, bytes([0, 1, 1, 2]), True), (50706, 1, 4, bytes([1, 4, 0, 0]), True),
         (50708, 2, 0, "Meteor App Test camera", True), (50714, 4, 1, 0, True), (50717, 4, 1, 32000, True), (50778, 3, 1, 21, True),
         (50721, 10, 9, (1, 1, 0, 1, 0, 1, 0, 1, 1, 1, 0, 1, 0, 1, 0, 1, 1, 1), True), (50728, 5, 3, (1, 1, 1, 1, 1, 1), True),
         (33434, 5, 1, (8, 1), True), (36867, 2, 0, "2026:12:14 02:00:00", True), (37386, 5, 1, (24, 1), True)]
    tifffile.imwrite(path, a, photometric=32803, extratags=t, metadata=None, software=None)
    return a


# ------------------------------------------------------------------------------------------------- the parts of the test
def about_this_computer(a):
    import psutil
    import app
    v = psutil.virtual_memory()
    say(f"  Meteor App {app.VERSION}, {'packed' if app.PACKED else 'from source'}, Python {platform.python_version()}, {datetime.now():%Y-%m-%d}")
    if MAC:
        g = lambda k: command_line("/usr/sbin/sysctl", "-n", k)
        say(f"  macOS {platform.mac_ver()[0]}, {g('hw.model')}, {g('machdep.cpu.brand_string')}, {g('hw.perflevel0.physicalcpu')} fast and {g('hw.perflevel1.physicalcpu') or 0} small cores")
        check("the program runs on the Apple chip itself, not through Rosetta", platform.machine() == "arm64" and g("sysctl.proc_translated") in ("0", ""), platform.machine())
        where = str(HERE)
        say("  the app lies in " + ("the Applications folder" if where.startswith("/Applications/") else "a read-only copy made by macOS: move the app to Applications" if "/AppTranslocation/" in where else "another folder"))
        import mac
        say(f"  language of the system: {mac.language()}")
        if app.PACKED:                                           # does the signature still fit?  (after unpacking, copying, a cleaning program)
            p = subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(HERE.parents[2])], capture_output=True, text=True, stdin=subprocess.DEVNULL)
            check("the signature of the app fits its files", p.returncode == 0, p.stderr.strip()[-300:])
    else:
        say(f"  {platform.platform()}, {platform.processor()}")
    say(f"  {psutil.cpu_count(logical=False)} cores ({psutil.cpu_count()} threads), memory {v.total / 2 ** 30:.0f} GB, {v.available / 2 ** 30:.1f} GB free; disk {shutil.disk_usage(Path.home()).free / 1e9:.0f} GB free")


def packages(tmp):
    from scipy import fft, ndimage, optimize, signal, spatial
    rng = np.random.default_rng(1)
    a = rng.random((600, 600))
    check("numpy", np.allclose(np.linalg.solve(a, a @ np.ones(600)), 1), np.__version__)
    import scipy
    d, _ = spatial.cKDTree(rng.random((1000, 3))).query(rng.random((10, 3)))
    x = optimize.least_squares(lambda p: [p[0] - 3, 10 * (p[1] + 1)], [0, 0]).x
    b = fft.irfft2(fft.rfft2(a), a.shape)
    g = ndimage.gaussian_filter(a, 2)
    check("scipy", np.isfinite(d).all() and np.allclose(x, [3, -1]) and np.allclose(a, b) and abs(g.mean() - a.mean()) < 0.01
          and signal.fftconvolve(a, np.ones((3, 3)), "same").shape == a.shape, scipy.__version__)
    import PIL
    import imagecodecs
    import tifffile
    from PIL import Image
    im = (g[:512, :512] * 65535).astype(np.uint16)
    rgb = np.repeat((im >> 8).astype(np.uint8)[..., None], 3, -1)
    for f in ("JPEG", "PNG"):
        q = io.BytesIO()
        Image.fromarray(rgb).save(q, f, **({"quality": 95} if f == "JPEG" else {}))
        check(f"Pillow {f}", np.abs(np.asarray(Image.open(io.BytesIO(q.getvalue()))).astype(int) - rgb).mean() < 2, PIL.__version__ if f == "JPEG" else "")
    for c in ("zlib", "lzw", "zstd", "lzma", "webp", "jpeg", "packbits", "deflate"):
        data = rgb if c in ("webp", "jpeg") else im
        try:
            tifffile.imwrite(tmp / "t.tif", data, compression=c, compressionargs={"lossless": True} if c == "webp" else None)
            r = tifffile.imread(tmp / "t.tif")
            check(f"TIFF {c}", r.shape == data.shape and (np.abs(r.astype(int) - data).mean() < 2 if c == "jpeg" else np.array_equal(r, data)),
                  f"tifffile {tifffile.__version__}, imagecodecs {imagecodecs.__version__}" if c == "zlib" else "")
        except Exception as e:
            check(f"TIFF {c}", False, repr(e))
    if not getattr(sys, "frozen", False) and not MAC:              # as start_window.py: pywebview lies in the app's own folder
        sys.path.append(str(HERE / "package" / "window_lib"))
    import webview
    check("pywebview", hasattr(webview, "create_window"))
    if MAC:
        import AppKit
        import WebKit
        from PyObjCTools import AppHelper
        check("PyObjC", bool(AppKit.NSWorkspace.sharedWorkspace()) and hasattr(WebKit, "WKWebView") and hasattr(AppHelper, "callAfter"))


def raw_reader(tmp, photos):
    import rawpy
    import cameras as CAM
    import skygeom as G
    from mf import exif
    f = tmp / "ramp.dng"
    a = make_dng(f)
    r = CAM.read_exif(f, tmp)
    check("camera data of a RAW file", not r.get("error") and r.get("exposure_s") == 8 and r.get("model"), f"{r.get('error') or ''}{r.get('exposure_s')} s, {r.get('focal_mm')} mm")
    with rawpy.imread(str(f)) as q:
        b = q.raw_image_visible.copy()
    check("RAW data", np.array_equal(a, b), f"rawpy {rawpy.__version__}, LibRaw {'.'.join(map(str, rawpy.libraw_version))}")
    im = CAM.open_picture(f)
    check("picture developed from RAW data", max(im.size) == 2400, im.size)
    lin = G.load_raw(f)
    check("linear light", lin.shape == (1600, 2400, 3) and 2 < lin[800, 1200, 1] / lin[800, 600, 1] < 20, f"{lin.shape}, ratio {lin[800, 1200, 1] / lin[800, 600, 1]:.2f}")
    if not photos:
        return
    seen = {}
    for p in sorted(Path(photos).expanduser().rglob("*")):
        if p.suffix.lower() in exif.RAW_EXT and p.is_file() and not p.name.startswith("."):
            seen.setdefault((p.suffix.upper(), str(p.parent)), []).append(p)
    say(f"  RAW files in the folder named: {sum(map(len, seen.values()))}")
    for (kind, _), files in list(seen.items())[:12]:
        for p in files[:2]:
            t = [time.time()]
            try:
                r = CAM.read_exif(p, p.parent)
                t.append(time.time())
                im = CAM.open_picture(p)
                im.load()
                size, im = im.size, None                                # one large picture at a time, as in the app
                t.append(time.time())
                lin, how = CAM.load_linear(p)
                shape, lin = lin.shape, None
                t.append(time.time())
                k = np.diff(t)
                check(f"{kind[1:]} of {r.get('model')}", not r.get("error") and how == "RAW", f"{r.get('error') or ''}camera data {k[0]:.2f} s, picture {size[0]} x {size[1]} {k[1]:.2f} s, {how} data {shape[1]} x {shape[0]} {k[2]:.2f} s")
            except Exception as e:
                check(f"{kind[1:]} file", False, repr(e).replace(str(p), "<file>").replace(p.name, "<file>"))


def busy(i):
    """Work of the kind the search does, for one worker."""
    from scipy import ndimage as ndi
    a = np.random.default_rng(i).random((900, 1400), np.float32)
    for _ in range(8):
        a = ndi.gaussian_filter(a, 2.0) + ndi.maximum_filter(a, 7) * 0.1
    return os.getpid(), float(a.mean())


def workers():
    n = max(2, min(8, (os.cpu_count() or 2) - 2))
    t = time.time()
    r = [busy(i)[1] for i in range(n)]
    one = time.time() - t
    t = time.time()
    with ProcessPoolExecutor(n) as ex:
        ids = {p for p, _ in ex.map(busy, range(2 * n))}                          # the start of the workers
        up = time.time() - t
        t = time.time()
        q = [v for _, v in ex.map(busy, range(n))]
        many = time.time() - t
    check("worker processes", len(ids) > 1 and q == r, f"{len(ids)} worked, started in {up:.1f} s; {n} pieces of work: {one:.2f} s in one process, {many:.2f} s in {n}")


def finder(tmp):
    from mf import selftest as st
    with contextlib.redirect_stdout(io.StringIO()) as out:
        bad = st.main(None)
    for line in out.getvalue().split("self-test:")[-1].splitlines():
        if line.strip():
            say("  " + line)
    check("the finder's own test", bad == 0)


class App:
    """The app's server in its own process, without a window, asked as the page asks it."""

    def __init__(self, tmp):
        import socket
        import app
        self.tmp, self.command = tmp, app.command
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self.net = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self.start()

    def start(self):
        env = dict(os.environ, METEOR_APP_HOME=str(self.tmp / "app"), PYTHONIOENCODING="utf-8")
        self.log = open(self.tmp / "server.log", "a", encoding="utf-8")
        t = time.time()
        self.p = subprocess.Popen(self.command("start_window.py", "--no-window", "--port", str(self.port)), stdin=subprocess.DEVNULL, stdout=self.log, stderr=subprocess.STDOUT, env=env,
                                  cwd=str(self.tmp), creationflags=0x08000000 if os.name == "nt" else 0)
        while True:
            try:
                self.get("/api/window")
                break
            except OSError:
                if self.p.poll() is not None or time.time() - t > 90:
                    self.log.close()
                    raise RuntimeError("the server does not answer; it wrote: " + (self.tmp / "server.log").read_text(encoding="utf-8", errors="replace")[-1500:])
                time.sleep(0.1)
        self.up = time.time() - t

    def close(self):
        self.p.kill()
        self.p.wait()
        self.log.close()

    def get(self, p, raw=False):
        with self.net.open(self.url + p, timeout=300) as r:
            b = r.read()
            return (b, dict(r.headers)) if raw else json.loads(b)

    def post(self, p, **b):
        try:
            with self.net.open(urllib.request.Request(self.url + p, json.dumps(b).encode(), {"Content-Type": "application/json"}), timeout=300) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            return json.loads(e.read())

    def wait(self, limit=1200):
        t = time.time()
        while True:
            j = self.get("/api/job?lines=400")["job"]
            if j["status"] != "running":
                return j
            if time.time() - t > limit:
                self.post("/api/stop")
                raise RuntimeError("a job did not end; its last lines: " + " | ".join(j["log"][-5:]))
            time.sleep(0.1)

    def job(self, name, p, /, **b):
        t = time.time()
        r = self.post(p, **b)
        if "error" in r:
            raise RuntimeError(f"{name}: {r['error']}")
        j = self.wait()
        check(name, j["status"] == "finished", f"{time.time() - t:.1f} s")
        if j["status"] != "finished":
            for line in j["log"][-25:]:
                say("        " + line)
            raise RuntimeError(f"{name}: {j['status']}")
        return j


def off_line(line, x, y):
    """Distance (px) of a point from a line of points."""
    return float(np.hypot(line[:, 0] - x, line[:, 1] - y).min())


def full_run(tmp, window=True):
    import psutil
    import tifffile
    from PIL import Image
    photos, base = tmp / "Photos ü 流星", tmp / "sky.tif"                          # names with letters of several languages
    photos.mkdir()
    t = time.time()
    truth = make_photos(photos, base)
    say(f"  8 photos ({W} x {H}) and a sky picture ({BW} x {BH}) made in {time.time() - t:.1f} s")
    s = App(tmp)
    try:
        check("the server answers", s.get("/api/window")["app"] == "Meteor App", f"{s.up:.1f} s after its start")
        for p in ("/", "/review", "/web/lang.js", "/web/app.css", "/web/icon.png"):
            if len(s.get(p, True)[0]) < 300:
                check(f"page {p}", False, "empty")
        f = dict(folder=str(photos), run=str(tmp / "results"), workers=0)
        r = s.post("/api/plan", **f)
        check("the photo folder is accepted", "error" not in r, r.get("error", ""))
        s.job("reading the camera data", "/api/scan", **f)
        go = dict(f, start="", end="", max_sky=40, min_star_share=0.1)
        # a job goes on when the app is closed, and is shown again; then it is stopped with all its workers
        s.post("/api/search", **go)
        s.close()
        time.sleep(1)
        s.start()
        j = s.get("/api/job?lines=400")["job"]
        check("a job goes on while the app is closed", bool(j) and j["status"] in ("running", "finished"), j and j["status"])
        kids = [p for p in psutil.process_iter(["cmdline"]) if "finder_job" in (c := " ".join(p.info["cmdline"] or [])) and tmp.name in c]
        kids += [c for p in kids for c in p.children(recursive=True)]
        if MAC:
            say(f"  keeping the Mac awake: {sum(1 for p in psutil.process_iter(['name']) if p.info['name'] == 'caffeinate')} caffeinate process(es)")
        s.post("/api/stop")
        j = s.wait(60)
        _, left = psutil.wait_procs(kids, 10)
        check("Stop ends the job and its workers", not left, f"{j['status']}; {len(kids)} processes, {len(left)} left")
        s.job("search", "/api/search", **go)
        D = "dir=" + urllib.parse.quote(f["run"])
        rows = s.get("/api/candidates?" + D)["rows"]
        hit = {}
        for c in rows:
            k = Path(c["file"]).name
            x, y = (float(c["x0"]) + float(c["x1"])) / 2, (float(c["y0"]) + float(c["y1"])) / 2
            if k in truth and off_line(truth[k][0], x, y) < 12 and k not in hit:
                hit[k] = c["id"]
        check("the meteors are found", len(hit) == len(truth), f"{len(hit)} of {len(truth)}, and {len(rows) - len(hit)} other lines")
        for c in rows[:2]:
            for kind in ("strip", "overview"):
                b = s.get(f"/api/{kind}?{D}&key={urllib.parse.quote(c['key'])}", True)[0]
                if b[:2] != b"\xff\xd8":
                    check(f"review picture ({kind})", False)
        r = s.post("/api/verdicts", dir=f["run"], M=list(hit.values()), N=[c["id"] for c in rows if c["id"] not in hit.values()], U=[])
        check("marks are saved", r.get("ok"), r.get("error", ""))
        s.job("copy of the photos with meteors", "/api/copy", dir=f["run"], dest=str(tmp / "copies"), include=["M", "U"])
        c = lambda what, step, **b: s.job(what, "/api/compose/run", dir=f["run"], step=step, **b)
        c("lens found from the stars", "lenses")
        st = s.get("/api/compose/state?" + D)
        g = json.loads((tmp / "results" / "compose" / "lenses.json").read_text(encoding="utf-8"))["groups"]
        L = next(iter(g.values()))
        check("the lens is right", L["ok"] and abs(L["lens"]["f"] / F_PX - 1) < 0.01, L.get("why") or f"focal length {L['lens']['f']:.1f} px, true {F_PX:.0f}; {L['fit']['pairs']} stars, {L['fit']['rms_px']:.2f} px")
        c("meteors measured", "measure")
        c("showers and duplicates", "select")
        c("stars of the sky picture", "base", base=str(base))
        st = s.get("/api/compose/state?" + D)
        check("the sky picture is solved", st["base"]["ok"] and st["base"]["rms_px"] < 0.5, st["base"].get("why") or f"{st['base']['tiles_solved']} of {st['base']['tiles_total']} tiles, {st['base']['rms_px']:.3f} px")
        say(f"  showers: {[(x['code'], x['n']) for x in st['select']['showers']][:4]}")
        every = dict(shower="both", min_deg=0, max_deg=0, bright_min_pct=0, bodies=[], nights=[], drop_edge=False, dedupe=True)
        look = dict(gain=1.0, gamma=1.0, trail=1.0, core=1.0, halo=1.0, sat=1.0)
        c("quick test of the glow", "quick", n=3, filters=every, core_size=1, halo_size=1)
        r = s.post("/api/compose/glow", dir=f["run"], core_size=1.5, halo_size=0.8)
        check("a new glow size", bool(r.get("quick")), r.get("error") or f"{r['seconds']} s")
        c("layer", "layer", filters=every, core_size=1, halo_size=1, **look)
        t = time.time()
        b, head = s.get(f"/api/compose/view?{D}&gain=1", True)
        check("live picture", b[:2] == b"\xff\xd8" and int(head.get("X-Count", 0)) == len(truth), f"{head.get('X-Count')} meteors, {time.time() - t:.2f} s")
        c("white balance of the photos", "colours")
        ratio = {}
        for name, t in (("cool", -50), ("warm", 50)):
            q = urllib.parse.quote(json.dumps(dict(match=True, all=[t, 0])))
            b = s.get(f"/api/compose/view?{D}&mode=layer&even=0.8&colour={q}", True)[0]
            r, _, v = np.asarray(Image.open(io.BytesIO(b)).convert("RGB"), float).sum((0, 1))
            ratio[name] = r / max(v, 1)
        check("temperature changes the colour", ratio["warm"] > 1.5 * ratio["cool"], f"red / blue {ratio['cool']:.2f} cool, {ratio['warm']:.2f} warm")
        c("export", "export", filters=every, background="black", name="流星 test", **look)
        a = tifffile.imread(tmp / "results" / "compose" / "流星 test.tif")
        check("the TIFF has the size of the sky picture", a.shape == (BH, BW, 3) and a.dtype == np.uint16, f"{a.shape} {a.dtype}")
        lum, off = a.astype(np.float32).sum(-1), []
        for line, p in truth.values():                                            # the light across the true line, for the middle part of each meteor
            q = p[80:320:4]
            t = np.gradient(q, axis=0)
            n = np.c_[-t[:, 1], t[:, 0]] / np.hypot(*t.T)[:, None]
            d = np.arange(-40, 41)
            xy = np.round(q[:, None] + n[:, None] * d[None, :, None]).astype(int)
            v = lum[xy[..., 1].clip(0, BH - 1), xy[..., 0].clip(0, BW - 1)].sum(0)
            off.append(float((v * d)[abs(d - d[v.argmax()]) <= 3].sum() / max(v[abs(d - d[v.argmax()]) <= 3].sum(), 1)) if v.max() > 0 else 99.0)
        check("every meteor lies at its true place", max(map(abs, off)) < 1.5, "off by " + ", ".join(f"{x:+.2f}" for x in off) + " px")
        if window:
            show_window(tmp, s.url, f"/review?{D}")
        else:
            say("  the window was not tried")
    finally:
        s.close()


# ------------------------------------------------------------------------------------------------- the window
def show_window(tmp, url, page):
    """The app's window in a process of its own: a window needs the main thread of its program."""
    import app
    part("The window")
    out = tmp / "window.json"
    p = subprocess.Popen(app.command("selftest.py", "--window-test", url, page, str(out)), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                         errors="replace", env=dict(os.environ, METEOR_APP_HOME=str(tmp / "app"), PYTHONIOENCODING="utf-8"), creationflags=0x08000000 if os.name == "nt" else 0)
    try:
        text = p.communicate(timeout=90)[0]
    except subprocess.TimeoutExpired:
        p.kill()
        text = p.communicate()[0]
        check("the window", False, "it did not close within 90 s")
    d = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}
    if check("the window shows the page", bool(d.get("title")), f"{d.get('seconds')} s after its start"):
        say(f"  {d['agent']}")
        check("the page works in it", d["buttons"] > 5 and not d["missing"], f"{d['buttons']} buttons, language {d['lang']}, {d['w']} x {d['h']}, scale {d['dpr']}; missing: {d['missing'] or 'nothing'}")
        check("a second window (the review page)", bool(d.get("review")), d.get("review"))
    if text.strip() and not d.get("review"):
        for line in text.strip().splitlines()[-15:]:
            say("        " + line)


def window_test(url, page, out):
    """Opens the windows as the app does, asks the page some questions, closes them."""
    import app
    if MAC:
        import mac
        w = mac.Windows(url)
    else:
        import start_window
        w = start_window.Windows(url)
    d, t = {}, time.time()

    def ask():
        if not w.up.wait(40):
            return
        d["seconds"] = round(time.time() - t, 1)
        try:
            v = w.open["/"]
            time.sleep(1.5)
            d.update(json.loads(v.evaluate_js("""JSON.stringify({title: document.title, agent: navigator.userAgent, buttons: document.querySelectorAll('button').length,
                lang: document.documentElement.lang, w: innerWidth, h: innerHeight, dpr: devicePixelRatio,
                missing: ['fetch','ResizeObserver','createImageBitmap','structuredClone'].filter(k => !(k in window)).concat('showModal' in HTMLElement.prototype || 'HTMLDialogElement' in window ? [] : ['dialog'])})""")))
            w.show(page)
            for _ in range(100):
                time.sleep(0.1)
                r = w.open.get("/review")
                if r is not None and r.events.loaded.is_set():
                    time.sleep(1.5)
                    d["review"] = r.evaluate_js("document.title + ', ' + document.images.length + ' pictures'")
                    break
        finally:
            Path(out).write_text(json.dumps(d), encoding="utf-8")
            for v in list(w.open.values()):
                v.destroy()
    threading.Thread(target=ask, daemon=True).start()
    w.run()
    Path(out).write_text(json.dumps(d), encoding="utf-8")
    os._exit(0)


# ------------------------------------------------------------------------------------------------- start
def write_report(path):
    head = HEAD + "\nRESULT: " + (f"all {N[0]} checks passed" if not FAILS else f"{len(FAILS)} of {N[0]} checks FAILED: " + "; ".join(FAILS)) + "\n"
    text = clean(head) + "\n".join(TEXT) + "\n"
    name = f"Meteor App test {datetime.now():%Y-%m-%d %H%M}.txt"
    for f in [Path(path)] if path else [Path.home() / "Desktop" / name, Path.home() / "Meteor App" / name]:
        try:
            if path or f.parent.name != "Desktop":
                f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(text, encoding="utf-8-sig")
            return f
        except OSError:                                          # no desktop here, or macOS was told not to let the app write there
            pass
    return None


def main():
    ap = argparse.ArgumentParser(prog="selftest", description="Tests the Meteor App on this computer and writes a report.")
    ap.add_argument("--photos", help="a folder with RAW photos: two files of every camera type are read as well")
    ap.add_argument("--report", help="the file to write; default: on the desktop")
    ap.add_argument("--open", action="store_true", help="show the report at the end")
    ap.add_argument("--no-window", action="store_true")
    ap.add_argument("--window-test", nargs=3, help=argparse.SUPPRESS)
    a = ap.parse_args()
    if a.window_test:
        return window_test(*a.window_test)
    os.environ["OPENBLAS_NUM_THREADS"] = "1"
    tmp = Path(tempfile.mkdtemp(prefix="meteor_test_"))
    try:
        with step("This computer"):
            about_this_computer(a)
        with step("Packages"):
            packages(tmp)
        with step("RAW reader"):
            raw_reader(tmp, a.photos)
        with step("Worker processes"):
            workers()
        with step("The finder"):
            finder(tmp)
        with step("A small full run"):
            full_run(tmp, not a.no_window)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    say(f"\nend of the test after {time.time() - T0:.0f} s")
    f = write_report(a.report)
    print(f"\n{'all checks passed' if not FAILS else 'FAILED: ' + '; '.join(FAILS)}\nreport: {f}")
    if a.open and f:
        if MAC:
            subprocess.run(["/usr/bin/open", "-e", str(f)], stdin=subprocess.DEVNULL)
        else:
            os.startfile(f)
    return bool(FAILS)


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):
        if _s:
            _s.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
