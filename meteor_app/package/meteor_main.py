"""Start of the two programs of the packed app:

    Meteor App.exe                                    the window (start_window.py)
    meteor_worker.exe <script.py> <arguments>         one of the app's scripts in its own process, as  python <script.py> <arguments>

A script is run with runpy under the name __main__, so its worker processes load it first, exactly as with Python.  That matters:
finder_job.py replaces some functions of the finder when it is loaded.
"""
import sys

for _s in (sys.stdout, sys.stderr):
    if _s:
        _s.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)

if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()                                         # a worker process of a script ends in here
    from pathlib import Path
    if Path(sys.executable).stem.lower() == "meteor_worker":
        import runpy
        if len(sys.argv) < 2:
            sys.exit("meteor_worker.exe is started by Meteor App.exe")
        del sys.argv[0]
        runpy.run_module(Path(sys.argv[0]).stem, run_name="__main__", alter_sys=True)
    else:
        try:
            import start_window
            start_window.main()
        except Exception:
            import ctypes
            import traceback
            text = traceback.format_exc()
            try:
                import app
                (app.SETTINGS / "error.txt").write_text(text, encoding="utf-8")
            except Exception:
                pass
            ctypes.windll.user32.MessageBoxW(None, "Meteor App could not start.\n\n" + text[-900:], "Meteor App", 0x10)
            sys.exit(1)
