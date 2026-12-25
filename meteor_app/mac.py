"""What is different on a Mac (macOS 12.3 or newer).  Used by app.py, start_window.py and dialog.py only there; Windows never loads this file.

    Windows            the app's windows: a WKWebView (part of macOS) through the package pywebview, with a menu bar
    choose             the system's folder and file chooser, shown by the app itself
    choose_by_script   the same by a system script (osascript), when the page is in a browser and the app has no window
    small_window       page in the browser: a small system dialog that stays open while the app runs
    keep_awake         no sleep of the Mac while a job runs
    message, language

The Mac app is packed by package/build_mac.py.  Its program is Python itself, so the scripts and their workers start as with Python.
"""
import os
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path

HERE = Path(__file__).resolve().parent
SUPPORT = Path.home() / "Library" / "Application Support"            # where programs keep their settings
os.environ.setdefault("no_proxy", "127.0.0.1,localhost")             # the app speaks only with itself: never through the proxy set in macOS
QUIET = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
TEXT = dict(
    en=dict(browser="Meteor App is running in your web browser. Press Quit to end the program. A running job goes on.", open="Open the page", quit="Quit",
            test="Test this Mac…", testing="The test runs in the background for some minutes. Its report then opens by itself."),
    zh=dict(browser="Meteor App 正在网页浏览器中运行。点“退出”即可结束程序。正在运行的任务会继续。", open="打开页面", quit="退出",
            test="测试这台 Mac…", testing="测试在后台运行，需要几分钟。完成后会自动打开报告。"),
    ja=dict(browser="Meteor App はウェブブラウザーで実行中です。「終了」を押すと終了します。実行中の処理は続きます。", open="ページを開く", quit="終了",
            test="この Mac をテスト…", testing="テストはバックグラウンドで数分かかります。終わるとレポートが自動で開きます。"))
MENU = dict(                                                          # the menu bar, names as in pywebview's localization.py
    en={"cocoa.menu.fullscreen": "Enter Full Screen"},
    zh={"global.ok": "好", "global.quit": "退出", "global.cancel": "取消", "global.saveFile": "存储文件", "cocoa.menu.about": "关于", "cocoa.menu.services": "服务",
        "cocoa.menu.view": "显示", "cocoa.menu.edit": "编辑", "cocoa.menu.hide": "隐藏", "cocoa.menu.hideOthers": "隐藏其他", "cocoa.menu.showAll": "全部显示",
        "cocoa.menu.quit": "退出", "cocoa.menu.fullscreen": "进入全屏幕", "cocoa.menu.cut": "剪切", "cocoa.menu.copy": "拷贝", "cocoa.menu.paste": "粘贴",
        "cocoa.menu.selectAll": "全选"},
    ja={"global.ok": "OK", "global.quit": "終了", "global.cancel": "キャンセル", "global.saveFile": "ファイルを保存", "cocoa.menu.about": "このアプリについて：",
        "cocoa.menu.services": "サービス", "cocoa.menu.view": "表示", "cocoa.menu.edit": "編集", "cocoa.menu.hide": "隠す：", "cocoa.menu.hideOthers": "ほかを隠す",
        "cocoa.menu.showAll": "すべてを表示", "cocoa.menu.quit": "終了：", "cocoa.menu.fullscreen": "フルスクリーンにする", "cocoa.menu.cut": "カット",
        "cocoa.menu.copy": "コピー", "cocoa.menu.paste": "ペースト", "cocoa.menu.selectAll": "すべてを選択"})


def language():
    """zh, ja or en: the first language of the user's list in the system settings."""
    try:
        s = subprocess.run(["/usr/bin/defaults", "read", "-g", "AppleLanguages"], capture_output=True, text=True, timeout=5).stdout
        first = next(x.strip(' ",') for x in s.splitlines() if x.strip(' ",()'))
    except (OSError, subprocess.SubprocessError, StopIteration):
        return "en"
    return first[:2] if first[:2] in ("zh", "ja") else "en"


# ------------------------------------------------------------------ dialogs by a system script
def script(text, *args, timeout=None):
    """Runs an AppleScript.  The arguments are handed over as they are (item n of argv), never written into the script.  Returns (code, answer)."""
    p = subprocess.run(["/usr/bin/osascript", "-e", text, *map(str, args)], capture_output=True, text=True, encoding="utf-8", stdin=subprocess.DEVNULL, timeout=timeout)
    return p.returncode, (p.stdout[:-1] if p.stdout.endswith("\n") else p.stdout)


def message(text, title="Meteor App"):
    try:
        script('on run argv\nactivate\ndisplay alert (item 1 of argv) message (item 2 of argv)\nend run', title, text)
    except OSError:
        print(title, text, file=sys.stderr)


def start_folder(p):
    """The folder a chooser begins in: p itself, the folder of the file p, or the nearest folder above that is there."""
    q = Path(p).expanduser() if p else Path.home()
    if not q.is_absolute():
        return str(Path.home())
    while not q.is_dir() and q != q.parent:
        q = q.parent
    return str(Path.home() if q == q.parent else q)


CHOOSE = '''on run argv
    set startAt to (POSIX file (item 2 of argv)) as alias
    activate
    if item 1 of argv is "folder" then
        set f to choose folder with prompt (item 3 of argv) default location startAt
    else
        set f to choose file with prompt (item 3 of argv) of type {"public.tiff", "public.png", "public.jpeg"} default location startAt
    end if
    return POSIX path of f
end run'''


def choose_by_script(kind, start, title):
    """The chosen path, or '' when the dialog was cancelled."""
    code, p = script(CHOOSE, kind, start_folder(start), title)
    return p if code == 0 else ""


def small_window(url):
    """The page in the default browser; a system dialog stays open while the app runs."""
    t = TEXT[language()]
    webbrowser.open(url)
    while True:
        code, _ = script('on run argv\nactivate\ndisplay dialog (item 1 of argv) with title "Meteor App" buttons {item 2 of argv, item 3 of argv} '
                         'default button 2 cancel button 1\nend run', t["browser"], t["quit"], t["open"])
        if code:                                                      # the cancel button, "Quit"
            return
        webbrowser.open(url)


# ------------------------------------------------------------------ a job
def keep_awake(pid):
    """The Mac does not go to sleep by itself while process pid runs (caffeinate is part of macOS and ends together with that process).
    The screen may still switch off."""
    try:
        subprocess.Popen(["/usr/bin/caffeinate", "-i", "-w", str(pid)], start_new_session=True, **QUIET)
    except OSError:
        pass


# ------------------------------------------------------------------ the app's own window
def choose(kind, start, title, *types):
    """The system's chooser as a panel of the app.  Asked from a thread of the server; the panel itself runs on the main thread, as all of
    AppKit must.  Returns the path, or '' when cancelled.  A folder chosen here may be read without a further question of macOS."""
    from PyObjCTools import AppHelper
    out, done = [None], threading.Event()

    def ask():
        try:
            import AppKit
            import Foundation
            p = AppKit.NSOpenPanel.openPanel()
            p.setCanChooseDirectories_(kind == "folder")
            p.setCanChooseFiles_(kind != "folder")
            p.setCanCreateDirectories_(kind == "folder")              # a new results folder
            p.setAllowsMultipleSelection_(False)
            p.setMessage_(title)                                      # (macOS 11 and newer show no title on these panels)
            if kind != "folder":
                import UniformTypeIdentifiers as U
                p.setAllowedContentTypes_([U.UTType.typeWithIdentifier_(t) for t in ("public.tiff", "public.png", "public.jpeg")])
            p.setDirectoryURL_(Foundation.NSURL.fileURLWithPath_isDirectory_(start_folder(start), True))
            AppKit.NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
            out[0] = str(p.URL().path()) if p.runModal() == 1 else ""                       # 1 = NSModalResponseOK
        finally:
            done.set()
    AppHelper.callAfter(ask)
    done.wait()
    return choose_by_script(kind, start, title) if out[0] is None else out[0]


class Windows:
    """The app's windows on a Mac, as start_window.Windows: the stages, the review page and the check sheet each have one; a link shows the
    window that is there already.  A second start of the app is caught by macOS itself: it brings the running app to the front."""

    def __init__(self, url):
        import AppKit
        import webview
        from webview.platforms import cocoa                           # an error here: the page comes in the browser, see start_window.main
        self.webview, self.url, self.open, self.up = webview, url.rstrip("/"), {}, threading.Event()
        self.lang = language()
        s = AppKit.NSScreen.mainScreen().visibleFrame().size          # without the menu bar and the Dock
        self.size = [int(min(n, 0.96 * m)) for n, m in ((1500, s.width), (950, s.height))]
        try:                                                          # the pages are dark: title bar and scroll bars too
            cocoa.BrowserView.app.setAppearance_(AppKit.NSAppearance.appearanceNamed_("NSAppearanceNameDarkAqua"))
        except Exception as e:
            print(f"no dark title bar: {e!r}", file=sys.stderr)

    def new(self, name, page):
        v = self.webview.create_window("Meteor App", self.url + page, width=self.size[0], height=self.size[1], min_size=(700, 450), background_color="#14181d",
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
        if v.native is None or not self.up.is_set():                  # still coming up
            return
        if page:
            v.load_url(self.url + page)
        v.restore()                                                   # out of the Dock
        v.show()                                                      # and to the front
        if name == "/" and page and "/review" in self.open:           # "Home" on the review page
            self.open["/review"].destroy()

    def title(self, name, text):
        """The page has another title now, in another language."""
        v = self.open.get(name)
        if v is not None and v.native is not None and self.up.is_set():
            v.set_title(text)

    def test(self):
        """Menu "Test this Mac": selftest.py in a process of its own; it opens its report when it is done."""
        p = subprocess.Popen([sys.executable, str(HERE / "selftest.py"), "--open"], start_new_session=True, **QUIET)
        keep_awake(p.pid)
        v = next(iter(self.open.values()), None)
        if v:
            import json
            v.evaluate_js(f"setTimeout(() => alert({json.dumps(TEXT[self.lang]['testing'])}), 50)")
        p.wait()

    def run(self):
        """Until every window is closed.  False: no page came up."""
        from webview.menu import Menu, MenuAction
        late = []

        def watch():
            if not self.up.wait(40) and self.open:
                late.append(True)
                for v in list(self.open.values()):
                    v.destroy()
        self.new("/", "/")
        self.webview.start(watch, gui="cocoa", private_mode=False, localization={**MENU[self.lang], "global.quitConfirmation": ""},
                           menu=[Menu("__app__", [MenuAction(TEXT[self.lang]["test"], self.test)])])
        return not late
