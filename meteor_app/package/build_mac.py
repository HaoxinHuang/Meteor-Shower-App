"""Packs the Meteor App for Macs with Apple chips (macOS 12.3 or newer), on Windows.          python build_mac.py [folder for the work files]

    dist/Meteor-App-<version>-mac-apple-chip.zip     Meteor App.app, guides, licences

    mac_parts/python, wheels      Python and the packages as made for these Macs (SOURCES.json: where they come from, with check sums)
    mac_parts/signer              rcodesign, signs Mac programs on Windows

    build.stage: the same scripts as in the Windows app
            ▼
    Meteor App.app/Contents
            MacOS/Meteor App                 Python 3.13 itself (it carries its own library), with a small change of its start: see no_psn
            lib/python3.13                   Python's files; the program finds them there by its own rule: it walks up from its folder until it sees
                                             lib/python3.13/os.py.  sitecustomize.py (mac_start.py) starts the app.  site-packages: the packages
            Resources/app                    the app's scripts and data
            Info.plist, *.lproj, icon.icns   name, version, icon, and the reasons shown when macOS asks for access to a folder
            ▼
    Compile every .py (nothing may be written into the app later)  →  sign  →  check everything again (check_app)  →  search for private paths  →  ZIP

Tested on Windows by test_mac.py.  Only a Mac can show that it runs: "Meteor App" selftest (selftest.py).
"""
import compileall
import hashlib
import io
import json
import os
import plistlib
import py_compile
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True
import build                        # noqa: E402
import icon                         # noqa: E402
import macho                        # noqa: E402

VERSION = build.VERSION
PARTS = Path(os.environ.get("METEOR_MAC_PARTS") or HERE / "mac_parts")
NAME, IDENT = "Meteor App", "app.meteorapp.MeteorApp"
MIN_MACOS = "12.3"               # scipy 1.18.0 is built for 12.3 (its package name says 12.0); check_app compares every file with this
PY = "lib/python3.13"
# Python's own files that the app does not need: its editor and window toolkit, its installer, files for C compilers, test modules
PY_OUT = re.compile(r"^lib/python3\.13/(test|idlelib|tkinter|turtledemo|ensurepip|venv|config-3\.13-darwin|pydoc_data|site-packages|lib2to3|sqlite3)/|/__pycache__/|"
                    r"^lib/python3\.13/(turtle|antigravity|this)\.py$|/lib-dynload/(_tkinter|_xxtestfuzz|xxsubtype|_sqlite3|_dbm|readline)\.")
# files of the packages that are not needed (numpy.f2py is: "from numpy import *" in scipy loads it, and so is pydoc of Python): tests, headers, sources, and what belongs to other systems
PACK_OUT = re.compile(r"(^|/)(tests|test|__pycache__|__pyinstaller|include|_pyinstaller)/|\.(pyi|pyx|pxd|h|c|cpp|hpp|f|f90|a|lib|dll|jar|pdb|exe|build|typed|src|toml|cmake|pc|pth)$|"
                      r"^webview/(lib/|platforms/(?!__init__|cocoa))|^PIL/(AvifImagePlugin|_avif|_imagingtk|ImageTk|_tkinter_finder)|^bin/|^numpy/_pyinstaller|"
                      r"^rawpy/libraw_r(\.25\.0\.0)?\.dylib$|^imagecodecs/licenses/|^PyObjCTools/TestSupport")
PACK_KEEP = re.compile(r"^numpy/_core/tests/_natype\.py$|^numpy/_core/tests/__init__\.py$")          # used by numpy.testing
DIST_INFO = re.compile(r"\.dist-info/(?!METADATA$)")
PATCHES = {                                                           # file in site-packages: (old text, new text), found exactly once
    # With names in several languages in the app the dictionary asked for here cannot be changed, and the import would stop.  What pywebview wants to
    # write into it stands in our Info.plist.
    "webview/platforms/cocoa.py": [("info = bundle.localizedInfoDictionary() or bundle.infoDictionary()\n"
                                    "info['NSAppTransportSecurity'] = {'NSAllowsArbitraryLoads': Foundation.YES}\n"
                                    "info['NSRequiresAquaSystemAppearance'] = Foundation.NO  # Enable dark mode support for Mojave\n",
                                    "info = bundle.infoDictionary()          # (Meteor App: what was added to it here stands in Info.plist)\n"),
                                   # the menu of the right mouse button: copy, paste and reload stay, what opens or loads files goes
                                   ("            if not _state['debug']:\n                menu.removeAllItems()\n",
                                    "            for item in list(menu.itemArray()):\n"
                                    "                if any(w in str(item.identifier() or '') for w in ('InNewWindow', 'Download', 'Share', 'GoBack', 'GoForward', 'OpenLink')):\n"
                                    "                    menu.removeItem_(item)\n")],
}
WHY = {                                                               # shown by macOS when it asks for access to a folder
    "en": "Meteor App reads the photos in the folder you choose and writes its results into the results folder.",
    "zh-Hans": "Meteor App 读取你选择的文件夹中的照片，并把结果写入结果文件夹。",
    "zh-Hant": "Meteor App 會讀取你選擇的檔案夾中的照片，並把結果寫入結果檔案夾。",
    "ja": "Meteor App は、選んだフォルダーの写真を読み込み、結果を結果フォルダーに保存します。",
}
FOLDERS = ("NSDesktopFolderUsageDescription", "NSDocumentsFolderUsageDescription", "NSDownloadsFolderUsageDescription", "NSRemovableVolumesUsageDescription",
           "NSNetworkVolumesUsageDescription")
SYSTEM = ("/usr/lib/", "/System/Library/Frameworks/")
CREDIT = '''Meteor App {v} for Mac: licences

{own}

The app contains the following work of others.

STAR DATA
  HYG star database v4.0 by David Nash, https://github.com/astronexus/HYG-Database
  Licence: Creative Commons Attribution-ShareAlike 4.0, https://creativecommons.org/licenses/by-sa/4.0/
  Changed: only stars to visual magnitude 9; positions moved to the year 2025 with the proper motion; stars closer than
  30 arc seconds joined to one.  The changed list (Contents/Resources/app/data/basestars.npz) is under the same licence.

SOFTWARE
{list}
The full texts follow.
'''
MIT = build.MIT
BSD2 = """Redistribution and use in source and binary forms, with or without modification, are permitted provided that the following conditions
are met:
1. Redistributions of source code must retain the above copyright notice, this list of conditions and the following disclaimer.
2. Redistributions in binary form must reproduce the above copyright notice, this list of conditions and the following disclaimer in the
   documentation and/or other materials provided with the distribution.

THIS SOFTWARE IS PROVIDED BY THE AUTHOR AND CONTRIBUTORS "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO,
THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE AUTHOR OR
CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO,
PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF
LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF THIS
SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE."""


# ---------------------------------------------------------------------------------------------------- the parts
def parts():
    """The files of mac_parts by name; each must have the check sum written down when it was downloaded."""
    have = {f.name: f for f in PARTS.rglob("*") if f.is_file()}
    for s in json.loads((PARTS / "SOURCES.json").read_text(encoding="utf-8")):
        f = have.get(s["file"])
        assert f, f"missing in mac_parts: {s['file']}"
        assert hashlib.sha256(f.read_bytes()).hexdigest() == s["sha256"], f"{s['file']} is not the file that was downloaded"
    return have


def arm64_only(b):
    """The part for Apple chips of a library made for two processors; it keeps its own signature."""
    if macho.is_macho(b):
        for cpu, at, n in macho.slices(b):
            if cpu == macho.ARM64:
                return b[at:at + n]
        raise ValueError("no code for Apple chips")
    return b


def no_psn(b):
    """The start of the program changed so that an argument -psn_... is dropped.  Why: some versions of macOS hand such a number to a program at its first
    start after a download.  Python does not know this option and would end at once, with nothing on the screen.

    The start address of the program (LC_MAIN) is moved to these 11 instructions, written into the empty end of the code segment; they end with a jump to
    the old address.  w0: number of arguments, x1: list of arguments.
        if w0 >= 2 and the first 4 letters of argument 1 are "-psn":  w0 = 1, end of the list after argument 0"""
    d = macho.info(b)
    seg_end = min(v[1] for k, v in d["sections"].items() if k.startswith("__DATA") and v[1])
    at = (max(v[0] + v[1] for k, v in d["sections"].items() if k.startswith("__TEXT,")) + 63) // 16 * 16
    code = [0x7100081F,                                               # cmp  w0, #2
            0x54000000 | (9 << 5) | 0xB,                              # b.lt end
            0xF9400428,                                               # ldr  x8, [x1, #8]
            0xB9400109,                                               # ldr  w9, [x8]
            0x52800000 | (0x702D << 5) | 10,                          # movz w10, #0x702d          "-p"
            0x72A00000 | (0x6E73 << 5) | 10,                          # movk w10, #0x6e73, lsl 16  "sn"
            0x6B0A013F,                                               # cmp  w9, w10
            0x54000000 | (3 << 5) | 0x1,                              # b.ne end
            0x52800020,                                               # mov  w0, #1
            0xF900043F]                                               # str  xzr, [x1, #8]
    code.append(0x14000000 | ((d["entry"] - at - 4 * len(code)) // 4 & 0x3FFFFFF))                                                      # end: b main
    new = struct.pack(f"<{len(code)}I", *code)
    assert at + len(new) <= seg_end and not any(b[at - 16:seg_end]), "the end of the code segment is not empty"
    out = bytearray(b)
    out[at:at + len(new)] = new
    k = 32
    while struct.unpack_from("<I", b, k)[0] != 0x80000028:            # LC_MAIN
        k += struct.unpack_from("<I", b, k + 4)[0]
    struct.pack_into("<Q", out, k + 8, at)
    return bytes(out)


def fill(con, have):
    """Python and the packages, into Contents."""
    n = 0

    def put(rel, b):
        nonlocal n
        f = con / rel
        assert rel.isascii() and not f.exists(), rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(arm64_only(b))
        n += 1
    with tarfile.open(next(f for k, f in have.items() if k.startswith("cpython-"))) as t:
        for m in t.getmembers():
            rel = m.name.removeprefix("python/")
            if m.isfile() and rel == "bin/python3.13":
                put(f"MacOS/{NAME}", no_psn(t.extractfile(m).read()))
            elif m.isfile() and rel.startswith(PY + "/") and not PY_OUT.search(rel):
                put(rel, t.extractfile(m).read())
    site = f"{PY}/site-packages/"
    for k, f in sorted(have.items()):
        if k.endswith(".whl"):
            with zipfile.ZipFile(f) as z:
                for i in z.infolist():
                    if not i.is_dir() and (PACK_KEEP.search(i.filename) or not PACK_OUT.search(i.filename)) and not DIST_INFO.search(i.filename) and ".data/" not in i.filename:
                        put(site + i.filename, z.read(i))
    with tarfile.open(next(f for k, f in have.items() if k.startswith("proxy_tools-"))) as t:
        m = next(m for m in t.getmembers() if m.name.endswith("/proxy_tools/__init__.py"))
        put(site + "proxy_tools/__init__.py", t.extractfile(m).read())
    for f, pairs in PATCHES.items():
        p = con / site / f
        s = p.read_text(encoding="utf-8")
        for a, b in pairs:
            assert s.count(a) == 1, f"{f}: {s.count(a)} times instead of once: {a}"
            s = s.replace(a, b)
        p.write_text(s, encoding="utf-8", newline="\n")
    (con / PY / "sitecustomize.py").write_text(build.read(HERE / "mac_start.py"), encoding="utf-8", newline="\n")
    im = con / site / "imagecodecs"                                   # only the picture formats of the app, as in the Windows app
    for f in im.glob("_*.so"):
        if f.name.split(".")[0] not in build.CODECS:
            f.unlink()
    # libraries beside the packages that nothing loads any more
    used, look = set(), [f for f in con.rglob("*.so")] + [con / "MacOS" / NAME]
    while look:
        f = look.pop()
        for lib, _ in macho.info(f.read_bytes())["libs"]:
            q = find_library(lib, f, con)
            if q and q not in used:
                used.add(q)
                look.append(q)
    gone = [f for f in con.rglob("*.dylib") if f.resolve() not in used]
    for f in gone:
        f.unlink()
    print(f"{n} files of Python and the packages taken, {len(gone)} libraries that nothing loads left out")


def find_library(lib, f, con):
    """The file that a library name in file f means; None for a part of macOS.  No rule beyond the ones used here: @loader_path, @executable_path, @rpath."""
    if lib.startswith(SYSTEM):
        return None
    if lib.startswith("@loader_path/"):
        q = f.parent / lib[13:]
    elif lib.startswith("@executable_path/"):
        q = con / "MacOS" / lib[17:]
    elif lib.startswith("@rpath/"):
        q = next((r for p in macho.info(f.read_bytes())["rpaths"] for r in [Path(p.replace("@loader_path", str(f.parent)).replace("@executable_path", str(con / "MacOS"))) / lib[7:]] if r.is_file()), Path(lib))
    else:
        raise ValueError(f"{f.name} loads {lib}, which is neither in the app nor a part of macOS")
    q = Path(os.path.normpath(q))
    if not q.is_file():
        raise ValueError(f"{f.name} loads {lib}, which is missing")
    return q.resolve()


# ---------------------------------------------------------------------------------------------------- the app
def info_plist():
    p = dict(CFBundleName=NAME, CFBundleDisplayName=NAME, CFBundleExecutable=NAME, CFBundleIdentifier=IDENT, CFBundleIconFile="icon", CFBundlePackageType="APPL",
             CFBundleInfoDictionaryVersion="6.0", CFBundleShortVersionString=VERSION, CFBundleVersion=VERSION, CFBundleSignature="????",
             CFBundleDevelopmentRegion="en", CFBundleLocalizations=list(WHY), CFBundleSupportedPlatforms=["MacOSX"],
             LSMinimumSystemVersion=MIN_MACOS, LSArchitecturePriority=["arm64"], LSRequiresNativeExecution=True, LSApplicationCategoryType="public.app-category.photography",
             NSHighResolutionCapable=True, NSPrincipalClass="NSApplication", NSSupportsAutomaticGraphicsSwitching=True,
             NSSupportsAutomaticTermination=False, NSSupportsSuddenTermination=False,
             LSAppNapIsDisabled=True, NSAppSleepDisabled=True,        # a job must not slow down when the window is covered
             NSAppTransportSecurity=dict(NSAllowsArbitraryLoads=True),       # the page comes from the app itself: http://127.0.0.1
             NSHumanReadableCopyright="Finds the meteors in a night of photos and places them on your sky picture. Licences: LICENSES.txt")
    return p | {k: WHY["en"] for k in FOLDERS}


def compile_all(con):
    """A compiled file beside every .py.  "Unchecked": Python takes it without looking at the date of the .py, and never writes a new one.  Python 3.13 on
    Windows and on a Mac write the same code: the number at its beginning is compared in test_mac.py."""
    ok = compileall.compile_dir(con, quiet=1, force=True, stripdir=str(con), prependdir="Contents", invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH, maxlevels=30)
    assert ok, "a file could not be compiled"


def sign(app, have, work):
    """Signs the app without a certificate ("ad hoc"), which is what Apple chips ask of every program at least."""
    tool = work / "signer"
    with zipfile.ZipFile(next(f for k, f in have.items() if k.startswith("apple-codesign-"))) as z:
        z.extractall(tool)
    exe = next(tool.rglob("rcodesign.exe"))
    p = subprocess.run([str(exe), "sign", "--timestamp-url", "none", str(app)], capture_output=True, text=True, encoding="utf-8", errors="replace")
    (work / "sign.log").write_text(p.stdout + p.stderr, encoding="utf-8")
    if p.returncode:
        raise SystemExit("signing failed:\n" + (p.stdout + p.stderr)[-3000:])
    return exe


def rules_name(rel):
    """How CodeResources names a file: from Contents, with /."""
    return rel.as_posix()


def check_app(app):
    """Everything that can be seen without a Mac; stops at the first fault.  The signature is calculated again here, not with the tool that made it."""
    con = app / "Contents"
    files = sorted(f for f in con.rglob("*") if f.is_file())
    assert not [f for f in con.rglob("*") if f.is_symlink()], "links in the app"
    ipl = plistlib.loads((con / "Info.plist").read_bytes())
    main = con / "MacOS" / ipl["CFBundleExecutable"]
    assert [f for f in files if f.parent == main.parent] == [main], "MacOS holds other files than the program"
    res = plistlib.loads((con / "_CodeSignature" / "CodeResources").read_bytes())
    n = 0
    for f in files:
        b = f.read_bytes()
        if macho.is_macho(b):
            n += 1
            assert [c for c, _, _ in macho.slices(b)] == [macho.ARM64], f"{f}: not for Apple chips only"
            d = macho.info(b)
            assert d["platform"] == 1 and d["minos"][:2] <= tuple(map(int, ipl["LSMinimumSystemVersion"].split("."))), f"{f}: needs macOS {d['minos']}"
            for lib, _ in d["libs"]:
                find_library(lib, f, con)
            special = {1: (con / "Info.plist").read_bytes(), 3: (con / "_CodeSignature" / "CodeResources").read_bytes()} if f == main else None
            bad = macho.check_signature(b, d, special)
            assert not bad, f"{f}: signature: {bad}"
    c = [macho.code_directory(c) for c in macho.signature(main.read_bytes()).values() if c[:4] == b"\xfa\xde\x0c\x02"]
    assert c and all(x["ident"] == IDENT and x["adhoc"] and not x["linker"] and x["flags"] == 2 and 1 in x["special"] and 3 in x["special"] for x in c), "signature of the program"
    want = {rules_name(f.relative_to(con)): f for f in files if f != main and f.relative_to(con).as_posix() not in ("Info.plist", "PkgInfo", "_CodeSignature/CodeResources")}
    have = res["files2"]
    assert set(want) == set(have), f"files and signature differ: {sorted(set(want) ^ set(have))[:5]}"
    for k, f in want.items():
        assert have[k].get("hash2") == hashlib.sha256(f.read_bytes()).digest(), f"{k}: another sum in the signature"
    print(f"checked: {len(files)} files, {n} of them programs or libraries, all for Apple chips and macOS {ipl['LSMinimumSystemVersion']} or older; every signature and every sum fits")
    return n


def licences(path, have):
    """LICENSES.txt: the texts that come with Python and the packages."""
    out, short = [], []
    say = lambda title, text: out.append(f"\n{'=' * 100}\n{title}\n{'=' * 100}\n{text.strip()}\n")
    with tarfile.open(next(f for k, f in have.items() if k.startswith("cpython-"))) as t:
        say("Python 3.13.18", t.extractfile("python/lib/python3.13/LICENSE.txt").read().decode("utf-8", "replace"))
    # parts inside the program; Python's own text for the Mac does not repeat their licences, the one of Python for Windows does
    own = build.read(Path(sys.base_prefix, "LICENSE.txt"))
    own = own[own.index('This program, "bzip2"'):own.index("END OF TERMS AND CONDITIONS")]
    say("in Python: bzip2, libffi, OpenSSL (Apache License)", own.replace("Apache License\n", "OpenSSL: Apache License\n", 1) + "END OF TERMS AND CONDITIONS")
    say("in Python: Expat", "Copyright (c) 1998-2000 Thai Open Source Software Center Ltd and Clark Cooper\nCopyright (c) 2001-2025 Expat maintainers\n\n" + MIT)
    say("in Python: mpdecimal", "Copyright (c) 2008-2020 Stefan Krah. All rights reserved.\n\n" + BSD2)
    say("proxy_tools 0.1.0", "Copyright (c) 2013 by Armin Ronacher (adapted by Jonathan Tushman 2014).\nhttp://github.com/jtushman/proxy_tools, licence as stated there: MIT; in the source: BSD\n\n" + MIT)
    short.append("  Python 3.13.18 for macOS, made by the project python-build-standalone (PSF licence).  It contains OpenSSL 3.5 (Apache License 2.0),\n"
                 "  libffi (MIT), Expat (MIT), mpdecimal (BSD), SQLite (public domain), zlib, bzip2 and XZ Utils")
    codecs = re.compile(r"LICENSE-(zlib|jpeg|libjpeg|mozjpeg|libjpeg-turbo|libdeflate|zstd|liblzma|bzip2|libwebp|libpng|libtiff|openjpeg|lcms2|brotli)$")
    for k, f in sorted(have.items()):
        if k.endswith(".whl"):
            with zipfile.ZipFile(f) as z:
                meta = z.read(next(n for n in z.namelist() if n.endswith(".dist-info/METADATA"))).decode("utf-8")
                g = lambda w: (re.search(rf"^{w}: (.+)$", meta, re.M) or [0, ""])[1]
                name = f"{g('Name')} {g('Version')}"
                short.append(f"  {name} ({'BSD-3-Clause' if g('Name') == 'scipy' else (g('License-Expression') or g('License') or 'see below')[:90]})")
                for n in z.namelist():
                    if re.search(r"(license|copying|notice)[^/]*$", n, re.I) and not n.endswith((".py", ".pyc", "/")) and ("dist-info" in n or codecs.search(n)):
                        say(f"{name}: {n.split('/')[-1]}", z.read(n).decode("utf-8", "replace"))
    short.append("  proxy_tools 0.1.0 (MIT)")
    path.write_text(CREDIT.format(v=VERSION, own=build.OWN, list="\n".join(short)) + "".join(out), encoding="utf-8", newline="\n")


def zip_mac(folder, z, top):
    """ZIP as a Mac makes it: Unix permissions, names in UTF-8.  Programs and libraries may be run (755), other files not (644)."""
    part = z.with_suffix(".part")
    with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as q:
        for f in [folder, *sorted(folder.rglob("*"))]:
            rel = (Path(top) / f.relative_to(folder)).as_posix()
            i = zipfile.ZipInfo(rel + "/" if f.is_dir() else rel, date_time=(2026, 1, 1, 12, 0, 0))
            i.create_system = 3                                       # Unix: only then the permissions are read
            if f.is_dir():
                i.external_attr = (0o40755 << 16) | 0x10
                q.writestr(i, b"")
            else:
                b = f.read_bytes()
                i.external_attr = (0o100755 if macho.is_macho(b) else 0o100644) << 16
                i.compress_type = zipfile.ZIP_DEFLATED
                q.writestr(i, b, compresslevel=9)
    os.replace(part, z)


def main():
    a = [x for x in sys.argv[1:] if not x.startswith("--")]
    work = Path(a[0] if a else tempfile.mkdtemp(prefix="meteor_mac_build_")).resolve()
    work.mkdir(parents=True, exist_ok=True)
    have = parts()
    build.stage(work / "src")
    out = work / "out" / NAME
    shutil.rmtree(work / "out", ignore_errors=True)
    app = out / f"{NAME}.app"
    con = app / "Contents"
    con.mkdir(parents=True)
    fill(con, have)
    shutil.copytree(work / "src", con / "Resources" / "app", ignore=shutil.ignore_patterns("meteor_main.py"))
    pic = io.BytesIO()
    icon.draw(1024).save(pic, "ICNS")
    (con / "Resources" / "icon.icns").write_bytes(pic.getvalue())
    for k, text in WHY.items():
        d = con / "Resources" / f"{k}.lproj"
        d.mkdir()
        (d / "InfoPlist.strings").write_bytes(plistlib.dumps({f: text for f in FOLDERS}, fmt=plistlib.FMT_BINARY))
    (con / "Info.plist").write_bytes(plistlib.dumps(info_plist(), sort_keys=False))
    (con / "PkgInfo").write_bytes(b"APPL????")
    compile_all(con)
    sign(app, have, work)
    check_app(app)
    for g in (HERE / "guides" / "mac").glob("*.txt"):
        (out / g.name).write_text(build.read(g), encoding="utf-8-sig", newline="\n")
    (out / "AI_GUIDE.md").write_text(build.read(HERE / "guides" / "mac" / "AI_GUIDE.md"), encoding="utf-8", newline="\n")
    licences(out / "LICENSES.txt", have)
    bad = build.private(out)
    for f, w in bad:
        print("PRIVATE:", f, w)
    if bad:
        sys.exit("not packed: private paths found")
    dist = Path(os.environ.get("METEOR_DIST") or HERE / "dist")
    dist.mkdir(exist_ok=True)
    z = dist / f"Meteor-App-{VERSION}-mac-apple-chip.zip"
    zip_mac(out, z, NAME)
    size = sum(f.stat().st_size for f in out.rglob("*") if f.is_file())
    print(f"{out}: {size / 1e6:.0f} MB, {sum(1 for f in out.rglob('*') if f.is_file())} files\n{z}: {z.stat().st_size / 1e6:.0f} MB")


if __name__ == "__main__":
    main()
