"""Loaded by the Python inside "Meteor App.app" at every start, before anything else: build_mac.py puts this file into Contents/lib/python3.13 under the
name sitecustomize.py, which Python looks for by itself.

    the program without arguments (double click)     the app: start_window.py
    the program with the word selftest               selftest.py, the test of this Mac
    the program with a script or with -c             nothing here: Python goes on.  The jobs and their worker processes are started this way

The program "Meteor App" is Python under another name.  It must be a real program for Apple chips: with a shell script in its place macOS would ask for
Rosetta, and the signature of a script is lost in a ZIP.
"""
import os
import sys

CONTENTS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
APP = os.path.join(CONTENTS, "Resources", "app")

# Only the Python files of the app count, not packages that somebody has installed on this Mac.  And nothing is written into the app: its signature
# covers every file, and with a changed or new file macOS calls the app damaged.
sys.dont_write_bytecode = True
os.environ.update(PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1", PYTHONUTF8="1")
for _k in ("PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP", "PYTHONINSPECT", "PYTHONPYCACHEPREFIX"):
    os.environ.pop(_k, None)
sys.path[:] = [p for p in sys.path if p.startswith(CONTENTS + os.sep)]


def start():
    """The app.  Ends the process."""
    try:                                                              # an app started by a click may open only 256 files at a time; the jobs take over this number
        import resource
        most = resource.getrlimit(resource.RLIMIT_NOFILE)[1]
        resource.setrlimit(resource.RLIMIT_NOFILE, (4096 if most == resource.RLIM_INFINITY else min(4096, most), most))
    except (ImportError, OSError, ValueError):
        pass
    sys.path.insert(0, APP)
    sys.argv[:] = [os.path.join(APP, "start_window.py")]
    code = 1
    try:
        import start_window
        start_window.main()
        code = 0
    except BaseException:
        import traceback
        text = traceback.format_exc()
        try:
            print(text, file=sys.stderr, flush=True)
            import app
            app.SETTINGS.mkdir(parents=True, exist_ok=True)
            (app.SETTINGS / "error.txt").write_text(text, encoding="utf-8")
        except Exception:
            pass
        try:
            import mac
            mac.message(text[-900:], "Meteor App could not start.")
        except Exception:
            pass
    os._exit(code)


_args = getattr(sys, "orig_argv", [""])[1:]
if not _args:
    start()
elif _args[0] == "selftest":
    os.execv(sys.executable, [sys.executable, os.path.join(APP, "selftest.py"), *_args[1:]])
