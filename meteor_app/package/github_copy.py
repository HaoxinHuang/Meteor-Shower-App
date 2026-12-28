"""Refreshes the copy of the app that goes to GitHub.      python github_copy.py <folder of the Git repository>

    Only the four folders below and LICENSE are replaced in the copy; README.md, requirements.txt, CREDITS.md, pictures and the Git files
    there stay.  Nothing is committed or pushed.

    Copy the app, the finder and the shared modules (a list of allowed files, so results and photos never get in)
            │
            └─ overlay_soft.py, overlay_meteors.py: only the functions the app uses, unchanged (the rest needs folders of this PC)
            ▼
    Change the texts of public_texts.json, turn links to files that are not in the copy into plain text
            ▼
    Search the copy for private words
            └─ one found → exit code 1
"""
import json
import os
import re
import shutil
import sys
from pathlib import Path

import build
from build import APP, GLOW, ROOT, SHARED, pick, read

FOLDERS = ("meteor_app", "meteor_finder", "meteor_registration", "meteor_search_card")
APP_FILES = ("*.py", "README.md", "start_app.bat", "data/*.json", "data/*.npz", "docs/*.md", "web/*", "package/*.py", "package/webview2_licence.txt",
             "package/mac_parts/SOURCES.json", "package/guides/*.*", "package/guides/mac/*.*")
FINDER_FILES = ("find_meteors.py", "README.md", "SKILL.md", "VALIDATION.md", "requirements.txt", "mf/*.py")
NOTE = '"""{0}  Taken unchanged from a longer script by package/github_copy.py."""\n'


def files():
    out = {}
    for top, patterns in ((APP, APP_FILES), (ROOT / "meteor_finder", FINDER_FILES)):
        for pat in patterns:
            found = [p for p in top.glob(pat) if p.is_file()]
            assert found, f"nothing found for {top.name}/{pat}"
            out |= {f"{top.name}/{p.relative_to(top).as_posix()}": p for p in found}
    out |= {f"meteor_registration/{n}.py": ROOT / "meteor_registration" / f"{n}.py" for n in SHARED}
    out["meteor_registration/bright_stars.csv"] = ROOT / "meteor_registration" / "bright_stars.csv"
    out["meteor_search_card/bright_stars_winter.csv"] = ROOT / "meteor_search_card" / "bright_stars_winter.csv"
    return out


def public(repo):
    """The texts of public_texts.json (a file of this PC, if there is one) -> its words that must not be in the copy."""
    own = json.loads((APP / "package" / "public_texts.json").read_text(encoding="utf-8")) if (APP / "package" / "public_texts.json").is_file() else {"words": [], "texts": {}}
    for name, pairs in own["texts"].items():
        t = read(repo / name)
        for a, b, *more in pairs:
            assert t.count(a) == 1 or more and a in t, f"{name}: {t.count(a)} times instead of once: {a[:90]}"
            t = t.replace(a, b)
        (repo / name).write_text(t, encoding="utf-8", newline="\n")
    for p in (p for d in FOLDERS for p in (repo / d).rglob("*.md")):
        t = read(p)
        gone = lambda m: m[0] if "://" in m[2] or (p.parent / m[2]).exists() else m[1]
        (p).write_text(re.sub(r"!?\[([^\]]*)\]\(([^)#\s]+)(?:#[^)]*)?\)", gone, t), encoding="utf-8", newline="\n")
    return own["words"]


def main():
    repo = Path(sys.argv[1]).resolve()
    if not (repo / ".git").is_dir() or repo in (ROOT, APP) or APP.is_relative_to(repo):
        sys.exit(f"{repo} is not a separate Git repository")
    for d in FOLDERS:
        if (repo / d).exists():
            shutil.rmtree(repo / d)
    todo = files()
    for name, src in todo.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, repo / name)
    card = ROOT / "meteor_search_card"
    soft = pick(read(card / "overlay_soft.py"), GLOW)
    line = pick(read(card / "overlay_meteors.py"), set(re.findall(r"\bom\.(\w+)", read(APP / "compose_job.py"))))
    (repo / "meteor_search_card" / "overlay_soft.py").write_text(
        NOTE.format("Denoising and glow of one meteor: the functions of the approved glow.")
        + "import numpy as np\nfrom scipy import ndimage as ndi\nfrom scipy.signal import fftconvolve\n\nimport meteor as met\n\n\n" + soft, encoding="utf-8", newline="\n")
    (repo / "meteor_search_card" / "overlay_meteors.py").write_text(
        NOTE.format("Streaks on one line, and the part of a track inside the picture.") + "import numpy as np\n\n\n" + line, encoding="utf-8", newline="\n")
    (repo / "LICENSE").write_text(build.OWN + "\n", encoding="utf-8", newline="\n")
    own = public(repo)
    user = os.environ.get("USERNAME", "")
    words = re.compile("|".join([rf"Users[\\/]+{re.escape(user)}\b", r"OneDrive[\\/]", r"[\w.]+@[\w-]+\.\w+", *map(re.escape, own)]), re.I)
    bad = [(p.relative_to(repo).as_posix(), m.group()) for p in sorted(repo.rglob("*"))
           if p.is_file() and ".git" not in p.relative_to(repo).parts and p.suffix not in (".npz", ".png", ".jpg", ".mp4")
           for m in words.finditer(p.read_bytes().decode("utf-8", "replace"))]
    n = [p for d in FOLDERS for p in (repo / d).rglob("*") if p.is_file()]
    print(f"{len(n)} files, {sum(p.stat().st_size for p in n) / 1e6:.1f} MB, version {build.VERSION}")
    for f, w in bad:
        print("PRIVATE:", f, w)
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
