"""Starts the Meteor App with its page in a window of its own (the packed app starts here; also:  python start_window.py).

    Is the app running already?
            │
            ├─ yes → that copy shows its window again; this one ends
            ▼
    Start the server of app.py on this PC (127.0.0.1)
            ▼
    Open the page in the app's own window (package pywebview; it uses WebView2, the page view that is part of Windows 11 and of most
            │                              PCs with Windows 10)
            ├─ no WebView2, or no page after 40 s → the default browser, and a small window with "Quit"
            ▼
    Wait until every window of the app is closed, then end
            └─ a job that still runs goes on by itself; the next start shows it again

On a Mac the window is a WKWebView (part of macOS); that part of the program is in mac.py.

The window has no account and copies nothing from a browser.  The page's settings (language, folders, sliders) lie in SETTINGS/window.
"""
import argparse
import ctypes
import json
import os
import sys
import threading
import urllib.request
import webbrowser

import app

if app.MAC:
    import mac
if not app.PACKED:
    sys.path.append(str(app.HERE / "package" / "window_lib"))        # pywebview and its helpers, see package/build.py

PORTS = range(8787, 8807)            # not the ports of app.py, so both can run on one PC; the first is nearly always free
TEXT = dict(
    en=("Meteor App is running", "It works in your web browser. Close this window to end the program.\nA running job goes on.", "Open the page", "Quit"),
    zh=("Meteor App 正在运行", "程序的页面在网页浏览器里。关闭这个小窗口即可结束程序。\n正在运行的任务会继续。", "打开页面", "退出"),
    ja=("Meteor App は実行中です", "画面はウェブブラウザーに表示されます。このウィンドウを閉じると終了します。\n実行中の処理は続きます。", "ページを開く", "終了"))


def windows_language():
    try:
        return {0x04: "zh", 0x11: "ja"}.get(ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF, "en")
    except (AttributeError, OSError):
        return "en"


class Windows:
    """The app's windows: the stages, the review page and the check sheet each have one; a link shows the window that is there already."""

    def __init__(self, url):
        import webview
        from webview.platforms import edgechromium, winforms
        if winforms.renderer != "edgechromium":
            raise RuntimeError("WebView2 is not on this PC")
        self.webview, self.url, self.open, self.up = webview, url.rstrip("/"), {}, threading.Event()
        load = edgechromium.EdgeChrome.load_url

        def load_url(view, page):                                    # right-click menu (paste), F5 and Ctrl+F as in a browser
            s = view.webview.CoreWebView2.Settings
            s.AreDefaultContextMenusEnabled = s.AreBrowserAcceleratorKeysEnabled = True
            load(view, page)
        edgechromium.EdgeChrome.load_url = load_url

    def new(self, name, page):
        u = ctypes.windll.user32
        k = u.GetDpiForSystem() / 96                                 # the size is given in units of 1/96 inch
        w, h = (min(n, int(u.GetSystemMetrics(i) / k * 0.92)) for n, i in ((1500, 0), (950, 1)))
        v = self.webview.create_window("Meteor App", self.url + page, width=w, height=h, min_size=(700, 450), background_color="#14181d",
                                       text_select=True, zoomable=True)
        self.open[name] = v
        v.events.closed += lambda: self.open.pop(name, None)
        v.events.loaded += lambda: (self.up.set(), v.set_title(v.evaluate_js("document.title") or "Meteor App"))

    def show(self, page=""):
        """page: address on this server; '' = the window as it is (second start of the app)."""
        name = page.split("?")[0].split("#")[0] or "/"
        v = self.open.get(name)
        if v is None:
            return self.new(name, page or "/")
        if v.native is None or not self.up.is_set():                 # still coming up (the app was started twice)
            return
        if page:
            v.load_url(self.url + page)
        h = v.native.Handle.ToInt64()
        if ctypes.windll.user32.IsIconic(h):
            ctypes.windll.user32.ShowWindow(h, 9)                    # 9 = restore
        ctypes.windll.user32.SetForegroundWindow(h)
        if name == "/" and page and "/review" in self.open:          # "Home" on the review page
            self.open["/review"].destroy()

    def title(self, name, text):
        """The page has another title now, in another language."""
        v = self.open.get(name)
        if v is not None and v.native is not None and self.up.is_set():
            v.set_title(text)

    def run(self):
        """Until every window is closed.  False: no page came up."""
        late = []

        def watch():
            if not self.up.wait(40) and self.open:
                late.append(True)
                for v in list(self.open.values()):
                    v.destroy()
        self.new("/", "/")
        self.webview.start(watch, gui="edgechromium", private_mode=False, storage_path=str(app.SETTINGS / "window"),
                           localization={"global.quitConfirmation": ""})
        return not late


def small_window(url):
    """For the default browser: a small window that stays open while the app runs."""
    import tkinter as tk
    n = windows_language()
    title, text, page, end = TEXT[n]
    font = dict(zh="Microsoft YaHei UI", ja="Yu Gothic UI").get(n, "Segoe UI")
    r = tk.Tk()
    r.title("Meteor App")
    r.resizable(False, False)
    r.configure(bg="#14181d", padx=22, pady=16)
    tk.Label(r, text=title, fg="#f4f6f8", bg="#14181d", font=(font, 13, "bold")).pack(anchor="w")
    tk.Label(r, text=text, fg="#aab4bf", bg="#14181d", font=(font, 10), justify="left").pack(anchor="w", pady=(2, 12))
    f = tk.Frame(r, bg="#14181d")
    f.pack(anchor="w")
    tk.Button(f, text=page, command=lambda: webbrowser.open(url), padx=14, pady=4, font=(font, 10)).pack(side="left", padx=(0, 10))
    tk.Button(f, text=end, command=r.destroy, padx=14, pady=4, font=(font, 10)).pack(side="left")
    webbrowser.open(url)
    r.mainloop()


def running_copy(port):
    """True if this app already runs on that port; it then shows its window again."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/window", timeout=4) as q:
            d = json.loads(q.read())
        if d.get("app") != "Meteor App" or not d.get("window"):
            return False
        if not app.MAC:
            ctypes.windll.user32.AllowSetForegroundWindow(-1)        # Windows lets only the program just started put a window in front
        urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}/api/window/open", b"{}", method="POST"), timeout=9).close()
        return True
    except (OSError, ValueError):
        return False


def main():
    ap = argparse.ArgumentParser(prog="Meteor App")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--browser", action="store_true", help="the page in the default browser instead of a window of its own")
    ap.add_argument("--no-window", action="store_true", help="only the server (for tests)")
    a = ap.parse_args()
    srv = None
    for port in [a.port] if a.port else PORTS:
        try:
            srv = app.AppServer(("127.0.0.1", port), app.Handler)
            break
        except OSError:
            if running_copy(port):
                return
    if srv is None:
        raise RuntimeError("no free port on this PC")
    app.prepare()
    srv.daemon_threads = True
    url = f"http://127.0.0.1:{srv.server_port}/"
    app.WINDOW = lambda page="": None                                # a second start of the app at this moment: the window comes anyway
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        if a.no_window:
            threading.Event().wait()
        done = False
        if not a.browser:
            try:
                w = (mac.Windows if app.MAC else Windows)(url)
                app.WINDOW, app.WINDOW_TITLE, app.OWN_WINDOW = w.show, w.title, True
                app.CHOOSER = mac.choose if app.MAC else None
                done = w.run()
            except Exception as e:                                   # the reason is kept; the app then works in the browser
                (app.SETTINGS / "window_error.txt").write_text(repr(e), encoding="utf-8")
            app.OWN_WINDOW, app.WINDOW_TITLE, app.CHOOSER = False, None, None
        if not done:
            app.WINDOW = lambda page="": webbrowser.open(url)
            (mac.small_window if app.MAC else small_window)(url)
    finally:
        with app.GLOW_LOCK:
            app.close_glow_helper()
    if app.MAC:
        os._exit(0)
    k = ctypes.windll.kernel32                                       # end at once: .NET would need up to 10 s to clean up, and a new start in that
    k.GetCurrentProcess.restype = ctypes.c_void_p                    # time would find this copy, which has no window any more
    k.TerminateProcess(ctypes.c_void_p(k.GetCurrentProcess()), 0)


if __name__ == "__main__":
    main()
