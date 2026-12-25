"""Checks that every text of the pages has a Chinese and a Japanese translation in web/lang.js.        python check_lang.py [web folder]

Texts are found in the HTML files (text and title, placeholder, alt) and in the calls T('...'), tr('...') of the scripts.  Texts that a
script picks from a list or gets from the server are named in FROM_LISTS.  Also checked: the values {0}, {1} ... and the tags of a
translation are those of the English text, and no translation is left over.  Needs node (only this check, not the app).
"""
import json
import re
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from showers import SHOWERS                                 # noqa: E402

WEB = Path(sys.argv[1]) if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else Path(__file__).resolve().parent / "web"
FROM_LISTS = """camera|frames|first / last|folders|picture searched|exposure|lens|sessions|running|finished|failed|stopped|unchecked
reading camera data|frame pass|streak tests|pixel tests done|contact sheets|review pictures|rectilinear|equisolid|equidistant|stereographic
file|time|length|peak S/N|light|pieces|sky|finder|unreadable|exposure too short|no light|twilight or bright sky|cloudy|partly cloudy|dark, partly hidden|dark"""
FROM_LISTS += "\n" + "|".join(x["name"] for x in SHOWERS.values())          # showers.py
SAME = {"Meteor App", "English", "中文", "日本語", "M", "N", "U", "6a", "6b", "6c", ".tif"}          # names and signs: the same in every language
SIGNS = (".", ", ", "; ", "{0} {1}")                        # signs between the parts of a sentence, and "number reason"
norm = lambda s: re.sub(r"\s+", " ", s).strip()


class Texts(HTMLParser):
    def __init__(self):
        super().__init__()
        self.out, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        self.skip += tag in ("script", "style", "pre", "kbd")
        self.out += [norm(v) for k, v in attrs if k in ("title", "placeholder", "alt") and v]

    def handle_endtag(self, tag):
        self.skip -= tag in ("script", "style", "pre", "kbd")

    def handle_data(self, d):
        if not self.skip:
            self.out.append(norm(d))


def needed():
    keys = {}
    for f in sorted(WEB.glob("*.html")):
        p = Texts()
        p.feed(f.read_text(encoding="utf-8"))
        for t in p.out:
            keys.setdefault(t, f.name)
    for f in sorted([*WEB.glob("*.js"), *WEB.glob("*.html")]):
        if f.name == "lang.js":
            continue
        s = f.read_text(encoding="utf-8")
        for m in re.finditer(r"""\b(?:T|tr)\(\s*('(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*")""", s):
            keys.setdefault(norm(m.group(1)[1:-1].replace("\\'", "'").replace('\\"', '"')), f.name)
        for m in re.finditer(r"const BG_HINT = \{(.*?)\};", s, re.S):
            for t in re.findall(r":\s*((?:'[^']*'(?:\s*\+\s*)?)+)", m.group(1)):
                keys.setdefault(norm("".join(re.findall(r"'([^']*)'", t))), f.name)
    for t in FROM_LISTS.replace("\n", "|").split("|"):
        keys.setdefault(t, "lists")
    return {k: v for k, v in keys.items() if re.search(r"[A-Za-z]", k) and k not in SAME}


if __name__ == "__main__":
    need = needed()
    if "--list" in sys.argv:
        for i, (k, v) in enumerate(need.items()):
            print(i, "|", k)
        sys.exit()
    js = (WEB / "lang.js").read_text(encoding="utf-8")
    js = "var localStorage={getItem:()=>null},window={addEventListener(){}},document=null;" + js + ";console.log(JSON.stringify({t:TEXTS,s:SAID.map(x=>[x[0].source,x[1],x[2]])}))"
    d = json.loads(subprocess.run(["node", "-"], input=js, capture_output=True, text=True, encoding="utf-8", check=True).stdout)
    have = {t[0]: t[1:] for t in d["t"] if t[0] not in SIGNS}
    bad = [f"no translation ({v}): {k}" for k, v in need.items() if k not in have] + [f"not used any more: {k}" for k in have if k not in need]
    parts = lambda s: sorted(re.findall(r"\{\d+\}|</?(?:b|br|code|span|i)\b", s))
    for k, v in have.items():
        for lang, t in zip(("zh", "ja"), v):
            if not t or parts(t) != parts(k):
                bad.append(f"{lang}: values or tags differ: {k} -> {t}")
    if len(have) != len(d["t"]) - len(SIGNS):
        bad.append("a text is listed twice")
    for p, zh, ja in d["s"]:
        n = len(re.findall(r"(?<!\\)\((?!\?)", p))
        for t in (zh, ja):
            if any(int(i) >= n for i in re.findall(r"\{(\d+)\}", t)):
                bad.append(f"message pattern without that value: {p} -> {t}")
    print("\n".join(bad) or f"all {len(need)} texts have both translations; {len(d['s'])} patterns for messages of the program")
    sys.exit(bool(bad))
