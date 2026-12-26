"""Packs the Meteor App as a Windows folder and a ZIP that need no Python.      python build.py [folder for the work files] [--stage]

    dist/Meteor-App-<version>-windows.zip     Meteor App.exe, meteor_worker.exe (runs the scripts), program/, guides, licences

    window_lib/                               pywebview (the app's own window) and its helpers.  To get them again:
        python -m pip install --no-deps --target window_lib pywebview==6.2.1 pythonnet==3.2.1 clr_loader==0.3.1 bottle==0.13.5 cffi==2.1.1 pycparser==3.12 proxy_tools==0.1.0

    Copy the app's scripts, the finder and the shared modules to <work>/src
            │
            ├─ overlay_soft.py, overlay_meteors.py: only the functions the app uses, unchanged (the rest needs folders of this PC)
            └─ four small changes, only in the copy: see PATCHES
            ▼
    PyInstaller collects the scripts, Python and the packages
            ▼
    Search every file and module for private paths of this PC
            ├─ one found → nothing is packed
            ▼
    ZIP
"""
import ast
import hashlib
import importlib.metadata as M
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP, ROOT = HERE.parent, HERE.parent.parent
sys.dont_write_bytecode = True
VERSION = re.search(r'^VERSION = "(.+)"', (APP / "app.py").read_text(encoding="utf-8"), re.M).group(1)
SCRIPTS = ("app", "fileput", "start_window", "dialog", "compose_job", "finder_job", "strips", "verdicts", "starpick", "skygeom", "basemap", "patterns", "layerview", "colour", "meteorstate", "showers", "cameras", "workers", "fastframes", "fasttests", "starfind", "mac", "selftest")
SHARED = ("stars", "camera", "astrometry", "meteor")                           # from ../meteor_registration
GLOW = ("trail_coords", "soften_arrays", "saturate", "blur_gauss", "moffat_kernel", "REL")        # from ../meteor_search_card/overlay_soft.py
PACKAGES = ("numpy", "scipy", "PIL", "tifffile", "imagecodecs", "rawpy", "psutil", "webview")
MAC_ONLY = ("AppKit", "Foundation", "WebKit", "UniformTypeIdentifiers", "PyObjCTools")      # loaded only on a Mac (mac.py, selftest.py); see build_mac.py
WINDOW_LIB = HERE / "window_lib"
CODECS = ("_shared", "_shared_cython", "_imcd", "_zlib", "_deflate", "_zstd", "_lzma", "_jpeg", "_webp", "_png", "_ccitt")
PATCHES = {                                                          # file: (old text, new text), each found exactly once
    "skygeom.py": [("ROOT = HERE.parent\n", "ROOT = HERE\n")],       # the two lists of named stars lie inside the package
    "meteorstate.py": [('Path(__file__).resolve(), HERE / "basemap.py", HERE / "skygeom.py",\n              SOFT / "overlay_soft.py"):', 'HERE / "build.txt"):')],
    "starpick.py": [("(D:\\\\Photoshop_Addin), which", ", which")],
    "finder_job.py": [("on F:\\\\Geminid\\\\cannon_1 the app", "on a folder of one camera the app")],
}
SPEC = r'''
import os
S = {src!r}
a = Analysis([os.path.join(S, "meteor_main.py")], pathex=[S, {window!r}],
             datas=[(os.path.join(S, "web"), "web"), (os.path.join(S, "data"), "data"), (os.path.join(S, "meteor_registration"), "meteor_registration"),
                    (os.path.join(S, "meteor_search_card"), "meteor_search_card"), (os.path.join(S, "build.txt"), ".")],
             hiddenimports={mods!r} + ["rawpy", "tifffile", "tkinter.filedialog"] + ["imagecodecs." + c for c in {codecs!r}],
             excludes=["matplotlib", "cv2", "torch", "pandas", "astropy", "photutils", "skimage", "IPython", "PyQt5", "PyQt6", "PySide6", "sympy", "numba", "pytest",
                       "zarr", "fsspec", "dask", "xarray", "h5py", "lxml", "PIL.AvifImagePlugin", "PIL._avif", "scipy.io.matlab", "setuptools", "pip",
                       "webview.platforms.android", "webview.platforms.cef", "webview.platforms.cocoa", "webview.platforms.gtk", "webview.platforms.qt",
                       "webview.platforms.mshtml", "cryptography"], noarchive=False)
keep = tuple({codecs!r})
a.binaries = [b for b in a.binaries if not (b[0].replace("\\", "/").startswith("imagecodecs/_") and os.path.basename(b[0]).split(".")[0] not in keep)]
a.datas = [d for d in a.datas if not d[0].endswith((".jar", ".pdb"))]
pyz = PYZ(a.pure)
exe = lambda name, console: EXE(pyz, a.scripts, [], exclude_binaries=True, name=name, console=console, icon={icon!r}, upx=False, contents_directory="program")
COLLECT(exe("Meteor App", False), exe("meteor_worker", True), a.binaries, a.datas, name="Meteor App", upx=False)
'''
# Windows marks files that were unpacked from a downloaded ZIP; .NET then refuses to load the window package unless the program says that it wants
# its own files (documented by Microsoft: <loadFromRemoteSources>).  The file must lie beside the program and carry its name.
CONFIG = '''<?xml version="1.0" encoding="utf-8"?>
<configuration>
  <runtime>
    <loadFromRemoteSources enabled="true"/>
  </runtime>
</configuration>
'''
PAGE = "https://github.com/HaoxinHuang/Meteor-Shower-App"                          # the public page
MIT = """Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files
(the "Software"), to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge,
publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so,
subject to the following conditions:

The above copyright notice and this permission notice shall be included in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR
ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH
THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE."""
OWN = f"MIT License\n\nCopyright (c) 2026 HaoxinHuang\n\n{MIT}"                # the licence of the app itself; github_copy.py writes it to LICENSE
CREDIT = '''Meteor App {v}: licences

{own}

The app contains the following work of others.

STAR DATA
  HYG star database v4.0 by David Nash, https://github.com/astronexus/HYG-Database
  Licence: Creative Commons Attribution-ShareAlike 4.0, https://creativecommons.org/licenses/by-sa/4.0/
  Changed: only stars to visual magnitude 9; positions moved to the year 2025 with the proper motion; stars closer than
  30 arc seconds joined to one.  The changed list (program/data/basestars.npz) is under the same licence.

SOFTWARE
{list}
The full texts follow.
'''


def read(p):
    return Path(p).read_text(encoding="utf-8").replace("\r\n", "\n")


def pick(src, names):
    """The source text of the named functions and constants, and of everything in the same file that they use, unchanged and in the
    order of the file."""
    lines, nodes = src.split("\n"), []
    for n in ast.parse(src).body:
        own = {n.name} if isinstance(n, (ast.FunctionDef, ast.ClassDef)) else \
              {t.id for a in n.targets for t in ast.walk(a) if isinstance(t, ast.Name)} if isinstance(n, ast.Assign) else set()
        if own:
            nodes.append((own, {t.id for t in ast.walk(n) if isinstance(t, ast.Name)}, n))
    every, want = set().union(*(o for o, _, _ in nodes)), set(names)
    assert want <= every, f"not found: {want - every}"
    while True:
        more = want | {u for own, used, _ in nodes if own & want for u in used & every}
        if more == want:
            break
        want = more
    print("taken:", ", ".join(sorted(want)))
    return "\n\n\n".join("\n".join(lines[n.lineno - 1:n.end_lineno]) for own, _, n in nodes if own & want) + "\n"


def stage(src):
    """All sources and data of the app in one folder."""
    shutil.rmtree(src, ignore_errors=True)
    src.mkdir(parents=True)
    files = {f"{n}.py": read(APP / f"{n}.py") for n in SCRIPTS} | {f"{n}.py": read(ROOT / "meteor_registration" / f"{n}.py") for n in SHARED}
    files["find_meteors.py"] = read(ROOT / "meteor_finder" / "find_meteors.py")
    files |= {f"mf/{p.name}": read(p) for p in sorted((ROOT / "meteor_finder" / "mf").glob("*.py"))}
    files["meteor_main.py"] = read(HERE / "meteor_main.py")
    lum = re.search(r"^LUM = (np\.array\(.+\))$", read(ROOT / "meteor_registration" / "meteor.py"), re.M).group(1)
    glow = pick(read(ROOT / "meteor_search_card" / "overlay_soft.py"), GLOW)
    assert glow.count("met.LUM") == 1, "LUM of overlay_soft.py changed"
    files["overlay_soft.py"] = ('"""Denoising and glow of one meteor: the functions of the approved glow, taken unchanged by package/build.py."""\n'
                                "import numpy as np\nfrom scipy import ndimage as ndi\nfrom scipy.signal import fftconvolve\n\n") + glow.replace("met.LUM", lum)
    files["overlay_meteors.py"] = ('"""Streaks on one line, and the part of a track inside the picture; taken unchanged by package/build.py."""\nimport numpy as np\n\n'
                                   + pick(read(ROOT / "meteor_search_card" / "overlay_meteors.py"), set(re.findall(r"\bom\.(\w+)", files["compose_job.py"]))))
    for f, pairs in PATCHES.items():
        for a, b in pairs:
            assert files[f].count(a) == 1, f"{f}: {files[f].count(a)} times instead of once: {a}"
            files[f] = files[f].replace(a, b)
    for p in sorted((APP / "web").iterdir()):
        t = p.read_bytes()
        if p.suffix != ".png":
            t = t.replace(b"\r\n", b"\n").replace(rb" (D:\Photoshop_Addin)", b"")
        (src / "web").mkdir(exist_ok=True)
        (src / "web" / p.name).write_bytes(t)
    (src / "mf").mkdir()
    for f, t in files.items():
        ast.parse(t)
        (src / f).write_text(t, encoding="utf-8", newline="\n")
    for d, names in ((APP / "data", ("basestars.npz", "refstars.npz")), (ROOT / "meteor_registration", ("bright_stars.csv",)),
                     (ROOT / "meteor_search_card", ("bright_stars_winter.csv",))):
        (src / d.name).mkdir()
        for n in names:
            shutil.copy(d / n, src / d.name)
    h = hashlib.sha256("".join(files[f] for f in sorted(files)).encode("utf-8")).hexdigest()
    (src / "build.txt").write_text(f"Meteor App {VERSION}\n{h}\n", encoding="utf-8")          # part of the name of the saved states (meteorstate.py)
    mods = [f[:-3].replace("/", ".").removesuffix(".__init__") for f in files if f != "meteor_main.py"]
    lost = {}                                                                     # every import, also those inside functions, must be there
    for f, t in files.items():
        for n in ast.walk(ast.parse(t)):
            for m in [x.name for x in n.names] if isinstance(n, ast.Import) else [n.module] if isinstance(n, ast.ImportFrom) and not n.level else []:
                if m not in mods and m.split(".")[0] not in sys.stdlib_module_names and m.split(".")[0] not in PACKAGES + MAC_ONLY:
                    lost.setdefault(m, set()).add(f)
    assert not lost, f"modules that are not packed: {lost}"
    return mods


def licences(path):
    out, short = [], []
    say = lambda title, text: out.append(f"\n{'=' * 100}\n{title}\n{'=' * 100}\n{text.strip()}\n")
    say(f"Python {sys.version.split()[0]}", Path(sys.base_prefix, "LICENSE.txt").read_text(encoding="utf-8", errors="replace"))
    say("Tcl/Tk", next(Path(sys.base_prefix, "tcl").glob("tk8*/license.terms")).read_text(encoding="utf-8", errors="replace"))
    short += [f"  Python {sys.version.split()[0]} (PSF licence), Tcl/Tk (BSD style)"]
    own = {d.metadata["Name"].lower().replace("-", "_"): d for d in M.distributions(path=[str(WINDOW_LIB)])}
    short.append("  Microsoft.Web.WebView2 (BSD-3-Clause)")
    say("Microsoft.Web.WebView2", read(HERE / "webview2_licence.txt"))
    for n in ("numpy", "scipy", "Pillow", "tifffile", "imagecodecs", "rawpy", "psutil", "pyinstaller", "pywebview", "pythonnet", "clr_loader", "bottle", "cffi", "pycparser", "proxy_tools"):
        d = own.get(n) or M.distribution(n)
        kind = d.metadata.get("License-Expression") or (d.metadata.get("License") or "see below").strip().splitlines()[0]
        short.append(f"  {n} {d.version} ({'BSD-3-Clause' if n == 'scipy' else kind[:90]})")
        for f in d.files or []:
            t = str(f).replace("\\", "/")
            if re.search(r"(license|copying|notice)[^/]*$", t, re.I) and not t.endswith((".py", ".pyc")):
                if n == "imagecodecs" and "licenses/LICENSE-" in t and not re.search(r"-(zlib|jpeg$|libdeflate|zstd|liblzma|xz|libjpeg|mozjpeg|libwebp|webp|libpng|png)", t, re.I):
                    continue                                                       # codecs that are not packed
                say(f"{n} {d.version}: {t.split('/')[-1]}", Path(d.locate_file(f)).read_text(encoding="utf-8", errors="replace"))
    path.write_text(CREDIT.format(v=VERSION, own=OWN, list="\n".join(short)) + "".join(out), encoding="utf-8")


def private(folder):
    """Files that carry a path or a folder name of this PC; also looks into the compressed Python archive of the programs."""
    from PyInstaller.archive.readers import CArchiveReader
    user = os.environ.get("USERNAME", "")
    words = {f"Users/{user}", f"/{user}/", str(HERE), str(ROOT), "E:/Figs", "F:/Geminid", "Photoshop_Addin", "WideField_Astro", "OneDrive", "PixInsight", "job_registry"}
    forms = {v.encode(c) for w in words for v in (w.replace("\\", "/"), w.replace("/", "\\"), w.replace("\\", "/").replace("/", "\\\\")) for c in ("utf-8", "utf-16-le")}
    pat = re.compile(b"|".join(map(re.escape, forms)), re.I)
    bad, n = [], 0

    def look(name, b):
        nonlocal n
        n += 1
        q = pat.search(b)
        if q:
            bad.append((name, b[max(0, q.start() - 40):q.end() + 40]))
    for f in folder.rglob("*"):
        if f.is_file():
            look(str(f.relative_to(folder)), f.read_bytes())
            if f.suffix == ".exe":
                a = CArchiveReader(str(f))
                for name in a.toc:
                    if name.lower().endswith(".pyz"):
                        z = a.open_embedded_archive(name)
                        for m in z.toc:
                            look(f"{f.name}: {m}", z.extract(m, raw=True) or b"")
                    else:
                        look(f"{f.name}: {name}", a.extract(name))
    print(f"searched {n} files and modules for private paths: {len(bad)} found")
    return bad


def main():
    a = [x for x in sys.argv[1:] if not x.startswith("--")]
    work = Path(a[0] if a else tempfile.mkdtemp(prefix="meteor_app_build_")).resolve()
    work.mkdir(parents=True, exist_ok=True)
    mods = stage(work / "src")
    if "--stage" in sys.argv:
        return print(work / "src")
    import icon
    lic, ico, spec = work / "LICENSES.txt", work / "meteor_app.ico", work / "meteor_app.spec"
    licences(lic)
    icon.draw().save(ico, sizes=[(n, n) for n in (16, 24, 32, 48, 64, 128, 256)])
    spec.write_text(SPEC.format(src=str(work / "src"), icon=str(ico), codecs=CODECS, mods=mods, window=str(WINDOW_LIB)), encoding="utf-8")
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONHASHSEED="1", PYTHONPATH=str(WINDOW_LIB))
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--log-level", "WARN", "--distpath", str(work / "out"), "--workpath", str(work / "tmp"), str(spec)],
                   check=True, env=env, cwd=work)
    out = work / "out" / "Meteor App"
    for g in (HERE / "guides").glob("*.txt"):                                      # with a mark (utf-8-sig), so that every editor reads them right
        (out / g.name).write_text(read(g), encoding="utf-8-sig")
    (out / "AI_GUIDE.md").write_text(read(HERE / "guides" / "AI_GUIDE.md"), encoding="utf-8")
    shutil.copy(lic, out)
    (out / "Meteor App.exe.config").write_text(CONFIG, encoding="utf-8")
    bad = private(out)
    for f, w in bad:
        print("PRIVATE:", f, w)
    if bad:
        sys.exit("not packed: private paths found")
    dist = HERE / "dist"
    dist.mkdir(exist_ok=True)
    z = dist / f"Meteor-App-{VERSION}-windows.zip"
    part = z.with_suffix(".part")                                                 # a stopped run never leaves half a ZIP
    with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as q:
        for f in sorted(out.rglob("*")):
            if f.is_file():
                q.write(f, Path("Meteor App") / f.relative_to(out))
    for i in range(20):                                                           # the old ZIP may be open for a moment (virus scanner, a copy)
        try:
            os.replace(part, z)
            break
        except PermissionError:
            if i == 19:
                raise
            time.sleep(1)
    size = sum(f.stat().st_size for f in out.rglob("*") if f.is_file())
    print(f"{out}: {size / 1e6:.0f} MB, {sum(1 for f in out.rglob('*') if f.is_file())} files\n{z}: {z.stat().st_size / 1e6:.0f} MB")


if __name__ == "__main__":
    main()
