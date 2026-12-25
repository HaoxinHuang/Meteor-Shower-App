"""Checks a finished Mac ZIP on Windows.            python test_mac.py <ZIP> <empty work folder> [<folder with the modules used on Windows>]

                                                   python test_mac.py --log <empty folder>

The list of modules: --log writes a file sitecustomize.py into the folder.  With PYTHONPATH = that folder, run selftest.py; every Python process then
writes the names of the modules it loads into the folder.  Give the folder as the third argument.

A Mac program cannot run here.  These checks replace what can be replaced:
    unpack        names, folders and Unix permissions as a Mac will see them; no links; the lists Info.plist and InfoPlist.strings
    check_app     build_mac.check_app on the unpacked files: processor, macOS version, libraries, every signature
    start         the changed first instructions of the program, run by a small ARM emulator (10 kinds of instructions) with several argument lists
    paths         where Python will look for its own files: the program's own path search (getpath.py, taken as compiled code out of the program) is run
                  here with a file system that holds only the app
    sitecustomize what mac_start.py does with several command lines
    symbols       every function that a library expects from Python or from another library of the app exists there
    .pyc          each fits its .py and carries the number of the Mac's Python
    imports       the import lines are followed from the app's scripts, the window package, PyObjC and Python's own parts for worker processes: each module
                  named outside "try" is in the app or part of the program
    modules       (with the third argument) every module that the app loaded on Windows is there as well
"""
import ast
import importlib.util
import marshal
import plistlib
import re
import runpy
import struct
import sys
import types
import zipfile
from pathlib import Path, PurePosixPath

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True
import build_mac                   # noqa: E402
import macho                       # noqa: E402

DONE = []


def ok(what, good, note=""):
    print(f"  {'ok  ' if good else 'FAIL'}  {what}{': ' if note != '' else ''}{note}", flush=True)
    DONE.append(bool(good))


def unpack(z, out):
    with zipfile.ZipFile(z) as q:
        assert q.testzip() is None
        names = q.namelist()
        ok("names in UTF-8 and without \\, .. or a leading /", all("\\" not in n and not n.startswith("/") and ".." not in n.split("/") and (n.isascii() or i.flag_bits & 0x800) for n, i in zip(names, q.infolist())), len(names))
        ok("one folder at the top", {n.split("/")[0] for n in names} == {build_mac.NAME})
        ok("no two names that a Mac takes for one", len({n.casefold() for n in names}) == len(names))
        wrong = []
        for i in q.infolist():
            mode = i.external_attr >> 16
            head = b"" if i.is_dir() else q.open(i).read(8)
            want = 0o40755 if i.is_dir() else 0o100755 if macho.is_macho(head) else 0o100644
            if mode != want or i.create_system != 3:
                wrong.append((i.filename, oct(mode)))
            f = out / i.filename
            if i.is_dir():
                f.mkdir(parents=True, exist_ok=True)
            else:
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_bytes(q.read(i))
        ok("Unix permissions: folders 755, programs and libraries 755, other files 644, no links", not wrong, wrong[:3] or "")
    app = out / build_mac.NAME / f"{build_mac.NAME}.app"
    p = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    ok("Info.plist", (app / "Contents/MacOS" / p["CFBundleExecutable"]).is_file() and (app / "Contents/Resources" / (p["CFBundleIconFile"] + ".icns")).read_bytes()[:4] == b"icns",
       f"{p['CFBundleIdentifier']} {p['CFBundleShortVersionString']}, macOS {p['LSMinimumSystemVersion']} or newer")
    for k in p["CFBundleLocalizations"]:
        s = plistlib.loads((app / f"Contents/Resources/{k}.lproj/InfoPlist.strings").read_bytes())
        ok(f"reasons for access in {k}", set(s) == set(build_mac.FOLDERS) and all(s.values()))
    return app


# ------------------------------------------------------------------------------------ the first instructions
def run_arm(b, pc, x, mem):
    """The few ARM instructions of build_mac.no_psn.  x: registers, mem: {address: byte}.  Returns the address at which it leaves the new part."""
    first, flags, steps = pc, None, 0
    load = lambda a, n: int.from_bytes(bytes(mem[a + i] for i in range(n)), "little")
    reg = lambda n: 0 if n == 31 else x[n]
    while first <= pc < first + 44:
        w = struct.unpack_from("<I", b, pc)[0]
        steps += 1
        nxt = pc + 4
        s32 = lambda v: v - 2 ** 32 if v & 0x80000000 else v
        if w & 0xFFC0001F == 0x7100001F:                              # cmp w, #n
            flags = s32(reg(w >> 5 & 31) & 0xFFFFFFFF) - (w >> 10 & 0xFFF)
        elif w & 0xFFE0FC1F == 0x6B00001F:                            # cmp w, w
            flags = s32(reg(w >> 5 & 31) & 0xFFFFFFFF) - s32(reg(w >> 16 & 31) & 0xFFFFFFFF)
        elif w & 0xFF000010 == 0x54000000:                            # b.cond
            cond, off = w & 15, w >> 5 & 0x7FFFF
            off -= 2 ** 19 if off & 0x40000 else 0
            if {0: flags == 0, 1: flags != 0, 0xB: flags < 0}[cond]:
                nxt = pc + 4 * off
        elif w & 0xFFC00000 == 0xF9400000:                            # ldr x
            x[w & 31] = load(reg(w >> 5 & 31) + 8 * (w >> 10 & 0xFFF), 8)
        elif w & 0xFFC00000 == 0xB9400000:                            # ldr w
            x[w & 31] = load(reg(w >> 5 & 31) + 4 * (w >> 10 & 0xFFF), 4)
        elif w & 0xFFC00000 == 0xF9000000:                            # str x
            a = reg(w >> 5 & 31) + 8 * (w >> 10 & 0xFFF)
            mem.update({a + i: v for i, v in enumerate(reg(w & 31).to_bytes(8, "little"))})
        elif w & 0xFF800000 == 0x52800000:                            # movz w
            x[w & 31] = (w >> 5 & 0xFFFF) << 16 * (w >> 21 & 3)
        elif w & 0xFF800000 == 0x72800000:                            # movk w
            k = 16 * (w >> 21 & 3)
            x[w & 31] = x[w & 31] & ~(0xFFFF << k) & 0xFFFFFFFF | (w >> 5 & 0xFFFF) << k
        elif w & 0xFC000000 == 0x14000000:                            # b
            off = w & 0x3FFFFFF
            nxt = pc + 4 * (off - 2 ** 26 if off & 0x2000000 else off)
        else:
            raise ValueError(f"unknown instruction {w:08x}")
        pc = nxt
        assert steps < 50
    return pc


def first_instructions(app, have):
    import tarfile
    with tarfile.open(next(f for k, f in have.items() if k.startswith("cpython-"))) as t:
        old = t.extractfile("python/bin/python3.13").read()
    new = (app / "Contents/MacOS" / build_mac.NAME).read_bytes()
    a, b = macho.info(old), macho.info(new)
    at = b["entry"]
    ok("only the start address, the new instructions and the signature differ from the original program", all(
        x == y or 32 <= i < 2560 or at <= i < at + 44 for i, (x, y) in enumerate(zip(old[:a["sig"][0]], new[:a["sig"][0]])) if x != y), f"start at {at:#x}, then {a['entry']:#x}")
    ok("no other command of the head differs", sorted(k for k in a if a[k] != b[k] and k != "sig") == ["entry"])
    for args in (["M"], ["M", "-psn_0_12345"], ["M", "-psn_0_12345", "x"], ["M", "-c", "import x"], ["M", "-"], ["M", ""], ["M", "/A b/x.py", "run"], ["M", "selftest"], ["M", "-p"]):
        mem, p, at_text = {}, 0x1000, 0x9000
        for i, s in enumerate(args):
            mem.update({p + 8 * i + j: v for j, v in enumerate(at_text.to_bytes(8, "little"))})
            mem.update({at_text + j: v for j, v in enumerate(s.encode() + b"\0")})
            at_text += len(s) + 1
        mem.update({p + 8 * len(args) + j: 0 for j in range(8)})
        mem.update({at_text + j: 0x41 for j in range(8)})                                     # what follows the last text (the environment)
        x = {i: 0xDEAD0000 + i for i in range(31)}
        x.update({0: len(args), 1: p, 2: 0x2000, 3: 0x3000})
        keep = dict(x)
        end = run_arm(new, at, x, mem)
        n = 1 if len(args) > 1 and args[1].startswith("-psn") else len(args)
        after = int.from_bytes(bytes(mem[p + 8 * n + j] for j in range(8)), "little")
        ok(f"start with {args[1:]}", end == a["entry"] and x[0] & 0xFFFFFFFF == n and after == 0 and all(x[i] == keep[i] for i in range(31) if i not in (0, 8, 9, 10)), f"{n} argument(s) go on to Python")


# ------------------------------------------------------------------------------------ Python's search for its files
def frozen_getpath(b):
    i = b.find(b"STDLIB_LANDMARKS")
    for j in range(i, i - 60000, -1):
        if b[j] == 0xE3:
            try:
                c = marshal.loads(b[j:j + 200000])
            except Exception:
                continue
            if isinstance(c, types.CodeType) and "getpath" in c.co_filename and c.co_name == "<module>":
                return c
    raise ValueError("getpath not found in the program")


def python_paths(app, where, env=()):
    """config as Python 3.13 calculates it for the program of this app lying at `where` (a path of the Mac)."""
    con = app / "Contents"
    root = f"{where}/{app.name}/Contents"
    files = {root + "/" + f.relative_to(con).as_posix(): f for f in con.rglob("*")}
    dirs = {str(q) for k in files for q in PurePosixPath(k).parents} | {k for k, f in files.items() if f.is_dir()}
    exe = f"{root}/MacOS/{build_mac.NAME}"
    P = PurePosixPath

    def readlines(p):
        if p not in files:
            raise FileNotFoundError(p)
        return files[p].read_text(encoding="utf-8").splitlines()
    c = dict.fromkeys(("home", "module_search_paths", "executable", "base_executable", "prefix", "exec_prefix", "base_prefix", "base_exec_prefix", "platlibdir", "pythonpath_env", "stdlib_dir", "platstdlib_dir"))
    c.update(program_name=exe, use_environment=1, module_search_paths_set=0, isolated=0, site_import=1, safe_path=0, _is_python_build=0, orig_argv=[exe], argv=[exe])
    ns = dict(config=c, os_name="darwin", PREFIX="/install", EXEC_PREFIX="/install", PYTHONPATH="", VPATH="", PLATLIBDIR="lib", PYDEBUGEXT="", ABI_THREAD="", VERSION_MAJOR=3, VERSION_MINOR=13, EXE_SUFFIX=None,
              PYWINVER=None, WITH_NEXT_FRAMEWORK=0, ENV_PATH="/usr/bin:/bin:/usr/sbin:/sbin", ENV_PYTHONHOME=None, ENV_PYTHONPATH=None, ENV_PYTHONEXECUTABLE=None, ENV___PYVENV_LAUNCHER__=None, argv0=None,
              py_setpath=None, real_executable=exe, executable_dir=None, library=None, winreg=None, build_prefix=None, venv_prefix=None,
              abspath=lambda p: str(P(p)), basename=lambda p: P(p).name, dirname=lambda p: "" if p in ("", "/") else str(P(p).parent), hassuffix=lambda p, s: p.endswith(s), isabs=lambda p: p.startswith("/"),
              isdir=lambda p: str(P(p)) in dirs, isfile=lambda p: p in files and files[p].is_file(), isxfile=lambda p: p in files and macho.is_macho(files[p].read_bytes()[:8]), joinpath=lambda *a: str(P(*a)),
              readlines=readlines, realpath=lambda p: p, warn=lambda s: ns["_warned"].append(s), _warned=[])
    ns.update(env)
    exec(frozen_getpath((con / "MacOS" / build_mac.NAME).read_bytes()), ns)
    return root, exe, ns["config"], ns["_warned"]


def paths(app):
    for where in ("/Applications", "/Users/me/Downloads/Meteor App", "/private/var/folders/x1/T/AppTranslocation/0A-1/d", "/Volumes/照片 1"):
        root, exe, c, warned = python_paths(app, where)
        ok(f"Python finds its files in {where}", c["module_search_paths"] == [f"{root}/lib/python313.zip", f"{root}/lib/python3.13", f"{root}/lib/python3.13/lib-dynload"] and c["prefix"] == root == c["exec_prefix"]
           and c["executable"] == exe and not warned, c["module_search_paths"][1] if where == "/Applications" else warned or "")


# ------------------------------------------------------------------------------------ sitecustomize
def starts(app):
    """Runs sitecustomize.py with several command lines; the parts that would start something are replaced."""
    import os
    src = app / "Contents/lib/python3.13/sitecustomize.py"
    lib = str(src.parent)
    for args, want in (([], "app"), (["selftest"], "selftest"), (["selftest", "--photos", "/x y"], "selftest"), (["-c", "from multiprocessing.spawn import spawn_main; spawn_main(5)", "--multiprocessing-fork"], ""),
                       ([str(app / "Contents/Resources/app/finder_job.py"), "run", "--input", "selftest"], ""), (["-u", "-B", "selftest"], "")):
        got, old = [], (sys.path[:], sys.argv[:], sys.orig_argv[:], dict(os.environ), os.execv, os._exit, sys.modules.get("start_window"), sys.dont_write_bytecode)
        fake = types.ModuleType("start_window")
        fake.main = lambda: got.append(("app", sys.argv[:], sys.path[:3]))
        sys.modules["start_window"] = fake
        os.execv = lambda exe, a: got.append(("selftest", a))
        os._exit = lambda code: got.append(("exit", code))
        os.environ["PYTHONPATH"] = "/Users/me/lib"
        sys.path[:] = ["/Users/me/Library/Python/3.13/lib/python/site-packages", lib, lib + "/site-packages", lib + "/lib-dynload"]
        sys.orig_argv[:] = ["Meteor App", *args]
        try:
            runpy.run_path(str(src))
            path, py = sys.path[:], os.environ.get("PYTHONPATH")
        finally:
            sys.path[:], sys.argv[:], sys.orig_argv[:] = old[:3]
            os.environ.clear()
            os.environ.update(old[3])
            os.execv, os._exit, sys.dont_write_bytecode = old[4], old[5], old[7]
            sys.modules.pop("start_window", None)
            if old[6]:
                sys.modules["start_window"] = old[6]
        first = got[0][0] if got else ""
        good = first == want and py is None and not any("/Users/me" in p for p in path)
        if want == "app":
            good &= got[1] == ("exit", 0) and Path(got[0][2][0]) == app / "Contents/Resources/app" and Path(got[0][1][0]).is_file()
        if want == "selftest":
            good &= Path(got[0][1][1]) == app / "Contents/Resources/app/selftest.py" and got[0][1][2:] == args[1:]
        ok(f"command line {str(args)[:60]}", good, want or "goes on as Python")


# ------------------------------------------------------------------------------------ symbols
def commands(b):
    at = 32
    for _ in range(struct.unpack_from("<I", b, 16)[0]):
        c, n = struct.unpack_from("<II", b, at)
        yield c, at
        at += n


def undefined(b):
    """[(symbol, number of the library it is expected in, may be missing)]"""
    out = []
    for c, at in commands(b):
        if c == 2:
            so, n, st, _ = struct.unpack_from("<4I", b, at + 8)
            for i in range(n):
                x, t, _, desc, v = struct.unpack_from("<IBBHQ", b, so + 16 * i)
                if not t & 0xE0 and t & 0xE == 0 and t & 1 and not v:
                    out.append((b[st + x:b.index(b"\0", st + x)].decode(), desc >> 8 & 255, bool(desc & 0x40)))
    return out


def exports(b):
    """All names that a program or library offers, from its export list (a prefix tree)."""
    for c, at in commands(b):
        off, size = struct.unpack_from("<II", b, at + 40) if c in (0x22, 0x80000022) else struct.unpack_from("<II", b, at + 8) if c == 0x80000033 else (0, 0)
        if size:
            t, out, todo = b[off:off + size], set(), [(0, b"")]

            def num(p):
                v = k = 0
                while True:
                    v |= (t[p] & 127) << k
                    k += 7
                    p += 1
                    if not t[p - 1] & 128:
                        return v, p
            while todo:
                p, name = todo.pop()
                n, p = num(p)
                if n:
                    out.add(name.decode())
                p += n
                kids, p = t[p], p + 1
                for _ in range(kids):
                    e = t.index(b"\0", p)
                    q, nxt = num(e + 1)
                    todo.append((q, name + t[p:e]))
                    p = nxt
            return out
    return set()


def symbols(app):
    con, have, bad, n, system = app / "Contents", {}, [], 0, set()
    main = con / "MacOS" / build_mac.NAME

    def offers(f):
        if f not in have:
            have[f] = exports(f.read_bytes())
        return have[f]

    def all_of(f, seen):                                              # also what a library hands on from the ones it loads (reexport)
        if f in seen:
            return set()
        seen.add(f)
        return offers(f).union(*(all_of(q, seen) for lib, kind in macho.info(f.read_bytes())["libs"] if kind == "reexport" for q in [build_mac.find_library(lib, f, con)] if q))
    for f in con.rglob("*"):
        if f.suffix not in (".so", ".dylib"):
            continue
        b = f.read_bytes()
        libs = [build_mac.find_library(lib, f, con) for lib, _ in macho.info(b)["libs"]]
        libs = [(q.name, all_of(q, set())) if q else None for q in libs]
        for name, k, weak in undefined(b):
            if weak:
                continue
            n += 1
            if k in (0xFE, 0xFF):                                     # looked up in the program when it is loaded
                if name not in offers(main) and re.match(r"_+Py", name):
                    bad.append(f"{f.name}: {name} is not in the program")
                elif name not in offers(main):                        # the packages for windows take these from whatever part of macOS is loaded
                    system.add(name)
            elif 0 < k <= len(libs) and libs[k - 1] and name not in libs[k - 1][1]:
                bad.append(f"{f.name}: {name} is not in {libs[k - 1][0]}")
    ok("every function a library expects is there", not bad, f"{n} looked up, {len(bad)} missing {bad[:4] if bad else ''}")
    print(f"        looked up in the loaded parts of macOS (cannot be checked here): {', '.join(sorted(system))}")


# ------------------------------------------------------------------------------------ .pyc, modules
def compiled(app):
    con, bad, n = app / "Contents", [], 0
    magic = int(re.search(r"^MAGIC_NUMBER = \((\d+)\)", (con / "lib/python3.13/importlib/_bootstrap_external.py").read_text(encoding="utf-8"), re.M).group(1))
    for f in con.rglob("*.py"):
        n += 1
        c = f.parent / "__pycache__" / f"{f.stem}.cpython-313.pyc"
        if not c.is_file():
            bad.append(f"{f.name}: not compiled")
            continue
        b = c.read_bytes()
        if b[:4] != magic.to_bytes(2, "little") + b"\r\n" or struct.unpack_from("<I", b, 4)[0] != 1 or b[8:16] != importlib.util.source_hash(f.read_bytes()):
            bad.append(f"{f.name}: does not fit")
        elif ":\\" in marshal.loads(b[16:]).co_filename:
            bad.append(f"{f.name}: names a folder of this PC")
    ok("every .py has a fitting compiled file", not bad, f"{n} files {bad[:3] if bad else ''}")


def finder(app):
    """Two functions: is a module there?  And its file, None if it is no .py."""
    con = app / "Contents"
    b = (con / "MacOS" / build_mac.NAME).read_bytes()
    built_in = {m.decode() for m in re.findall(rb"_PyInit_(\w+)\0", b)} | {"sys", "builtins", "_imp", "marshal", "_frozen_importlib", "_frozen_importlib_external", "_warnings"}
    roots = [con / "lib/python3.13", con / "lib/python3.13/lib-dynload", con / "lib/python3.13/site-packages", con / "Resources/app"]

    def source(m):
        rel = m.replace(".", "/")
        return next((f for r in roots for f in (r / f"{rel}.py", r / rel / "__init__.py") if f.is_file()), None)

    def there(m):
        if m in ("os.path", "collections.abc", "__main__"):
            return True
        rel = m.replace(".", "/")
        return m in built_in or any((r / rel).with_name(rel.split("/")[-1] + s).is_file() for r in roots for s in (".py", ".cpython-313-darwin.so", ".abi3.so")) or any((r / rel / "__init__.py").is_file() for r in roots) \
            or any((r / rel).is_dir() for r in roots)
    return there, source


OTHER_SYSTEM = {"_winapi", "msvcrt", "nt", "winreg", "_overlapped", "_wmi", "clr", "System", "java", "android", "_android_support", "jnius", "gi", "qtpy", "cefpython3", "_ios_support", "vms_lib",
                "cupy", "torch", "dask", "jax", "zarr"}                    # (the last ones: other array packages, which scipy and tifffile load only when the program uses them)


def imports(app):
    there, source = finder(app)
    todo = [f.stem for f in (app / "Contents/Resources/app").glob("*.py")] + ["sitecustomize", "site", "webview.platforms.cocoa", "webview.menu", "AppKit", "Foundation", "WebKit", "UniformTypeIdentifiers", "Quartz", "Security",
            "PyObjCTools.AppHelper", "objc._lazyimport", "multiprocessing.popen_spawn_posix", "multiprocessing.resource_tracker", "multiprocessing.synchronize", "multiprocessing.shared_memory", "concurrent.futures.process",
            "psutil._psosx", "numpy.f2py", "encodings.utf_8", "encodings.idna", "encodings.ascii", "encodings.latin_1"]
    seen, lost = set(), {}

    def named(body, m, pack):
        """Modules that an import line outside try, function and "if" names."""
        for n in body:
            if isinstance(n, ast.Import):
                yield from (a.name for a in n.names)
            elif isinstance(n, ast.ImportFrom):
                base = ".".join(pack.split(".")[:len(pack.split(".")) - n.level + 1]) if n.level else ""
                full = ".".join(x for x in (base, n.module) if x)
                yield full
                yield from ("?" + full + "." + a.name for a in n.names)           # a module or only a name in it
            elif isinstance(n, (ast.If, ast.With, ast.ClassDef)):
                yield from ("!" * isinstance(n, ast.If) + x for x in named(n.body + getattr(n, "orelse", []), m, pack))
            elif isinstance(n, (ast.Try, ast.FunctionDef, ast.AsyncFunctionDef)):
                yield from ("?" + x.lstrip("?!") for x in named([q for q in ast.walk(n) if isinstance(q, (ast.Import, ast.ImportFrom))], m, pack))
    while todo:
        m = todo.pop()
        if m in seen:
            continue
        seen.add(m)
        if "." in m:
            todo.append(m.rpartition(".")[0])
        f = source(m)
        if f is None:
            continue
        for x in named(ast.parse(f.read_bytes()).body, m, m if f.name == "__init__.py" else m.rpartition(".")[0]):
            name = x.lstrip("?!")
            if there(name):
                todo.append(name)
            elif "?" not in x and name.split(".")[0] not in OTHER_SYSTEM and not name.startswith(("psutil._psutil_windows", "numpy.distutils")):      # (numpy.distutils is gone since Python 3.12)
                lost.setdefault(("(if) " if x.startswith("!") else "") + name, set()).add(m)
    ok("every import line outside try finds its module", not [k for k in lost if not k.startswith("(if)")], f"{len(seen)} modules followed; missing: { {k: sorted(v)[:3] for k, v in sorted(lost.items())} or 'none'}")


def modules(app, used):
    """used: module names loaded on Windows."""
    there, _ = finder(app)
    lost = sorted(m for m in used if not there(m))
    print(f"        {len(used)} modules were loaded on Windows; not in the Mac app, all of them only for Windows unless named below: {', '.join(lost)}")
    return lost


WINDOWS_ONLY = re.compile(r"^(winreg|msvcrt|_winapi|nt|ntpath|nturl2path|_overlapped|_wmi|clr|clr_loader.*|pythonnet.*|_cffi_backend|cffi.*|pycparser.*|webview\.platforms\.(winforms|edgechromium|win32|mshtml).*|webview\.lib.*|"
                          r"psutil\._ps(windows|util_windows)|multiprocessing\.popen_spawn_win32|asyncio\.windows_.*|numpy\.libs|_distributor_init.*|encodings\.(mbcs|cp\d+|gbk|oem)|_multibytecodec|_codecs_cn|"
                          r"_distutils_hack|System.*|Microsoft.*|win32.*|pywintypes|pythoncom|tkinter.*|_tkinter|_ctypes_test)$")


LOG = '''"""Written by test_mac.py --log: notes every module that this process finds."""
import os
import sys


class Note:
    def __init__(self):
        self.busy, self.f = False, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), f"{os.getpid()}.txt"), "a", encoding="utf-8", buffering=1)
        self.f.writelines(m + "\\n" for m in list(sys.modules))

    def find_spec(self, name, path=None, target=None):
        for q in sys.meta_path:
            if q is not self and hasattr(q, "find_spec"):
                s = q.find_spec(name, path, target)
                if s is not None:
                    self.f.write(name + "\\n")
                    return s


sys.meta_path.insert(0, Note())
'''


def main():
    if sys.argv[1] == "--log":
        Path(sys.argv[2]).mkdir(parents=True, exist_ok=True)
        return (Path(sys.argv[2]) / "sitecustomize.py").write_text(LOG, encoding="utf-8") and 0
    z, out = Path(sys.argv[1]), Path(sys.argv[2]).resolve()
    have = build_mac.parts()
    print("unpacked as a Mac does it")
    app = unpack(z, out)
    build_mac.check_app(app)
    ok("processor, macOS version, libraries, signatures (build_mac.check_app)", True)
    print("the first instructions of the program")
    first_instructions(app, have)
    print("Python's search for its own files")
    paths(app)
    print("what sitecustomize.py starts")
    starts(app)
    print("the files")
    symbols(app)
    compiled(app)
    for f in app.rglob("*.py"):
        ast.parse(f.read_bytes())
    ok("every .py can be read", True)
    imports(app)
    if len(sys.argv) > 3:
        lost = modules(app, {m for f in Path(sys.argv[3]).glob("*.txt") for m in f.read_text(encoding="utf-8").split()} - {"__main__", "__mp_main__", "sitecustomize", "usercustomize"})
        lost = [m for m in lost if not WINDOWS_ONLY.search(m)]
        ok("every module the app loads is there", not lost, lost or "")
    print(f"\n{sum(DONE)} of {len(DONE)} checks passed")
    return not all(DONE)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
