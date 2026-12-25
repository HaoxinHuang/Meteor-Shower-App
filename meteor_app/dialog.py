"""The folder and file choosers of the app, in a process of their own (started by app.py).

    python dialog.py folder  <start folder> <title>
    python dialog.py picture <start folder> <title> <name of the type "pictures"> <name of the type "all files">

Prints the chosen path (UTF-8), or an empty line when the dialog was cancelled.
On a Mac the app's own window shows the chooser (mac.choose); this file is used there when the page is in a browser.
"""
import sys


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    kind, start, title, *types = sys.argv[1:]
    if sys.platform == "darwin":
        import mac
        return print(mac.choose_by_script(kind, start, title), flush=True)
    import tkinter as tk
    import tkinter.filedialog as fd
    r = tk.Tk()
    r.withdraw()
    r.attributes("-topmost", True)
    r.update()
    if kind == "folder":
        p = fd.askdirectory(parent=r, initialdir=start or None, title=title, mustexist=True)
    else:
        p = fd.askopenfilename(parent=r, initialdir=start or None, title=title,
                               filetypes=[(types[0], "*.tif *.tiff *.png *.jpg *.jpeg"), (types[1], "*.*")])
    print(p or "", flush=True)


if __name__ == "__main__":
    main()
