"""Find the pictures, read their camera data (EXIF), and group them into sessions.

A session is a run of frames taken with the same settings and without a long
break, so that each frame can be compared with the frame before and after it.
Files are only read.

RAW files.  A RAW file with no JPEG/TIFF/PNG of the same name is read through the JPEG
preview that the camera stores inside it (Python package rawpy).  The preview is the camera's
own rendering, with its noise reduction, like the camera JPEG for which the search was tuned.
A preview between 2600 and 4000 px wide (Olympus E-M1 III: 3200 x 2400) is resized to 2600 px,
so that one working pixel covers about the same angle as in the tuning (a 5184 px JPEG read at
half size); a larger one (Canon EOS R6: full size) is read at half size like a JPEG.

Tested on the 13 Dec 2026 card (1407 frames, 183 meteors checked by eye in the camera JPEGs):
the preview at 3200 px found 175.  Decoding the RAW data itself at half size found only 107:
without the camera's noise reduction the noise is white, and the brightest neighbour value in
the 7 x 7 px window lies far above the sky, so faint trails break up; a Gaussian blur of
0.7-1.4 px recovered only 9 of 16 missed meteors.  So the RAW data are not decoded.
"""
import io
import os
from collections import defaultdict
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from PIL import Image, ExifTags

IMAGE_EXT = {".jpg", ".jpeg", ".tif", ".tiff", ".png"}
RAW_EXT = {".orf", ".ori", ".cr2", ".cr3", ".crw", ".nef", ".nrw", ".arw", ".srf", ".sr2", ".raf", ".rw2",
           ".dng", ".pef", ".srw", ".x3f", ".3fr", ".iiq", ".rwl", ".erf", ".mef", ".mos", ".kdc"}
TAG = {v: k for k, v in ExifTags.TAGS.items()}
PREVIEW_LAST = {".ori"}        # Olympus: the .ORI file is the plain frame kept beside a high-res shot
MIN_PREVIEW = 1500             # px, long side; a smaller RAW preview is too coarse for the search
PREVIEW_SIDE = 2600            # px; previews of 2600-4000 px are resized to this long side


def inside(p, folder):
    try:
        Path(p).resolve().relative_to(Path(folder).resolve())
        return True
    except ValueError:
        return False


def is_raw(path):
    return Path(path).suffix.lower() in RAW_EXT


def find_images(root, exclude=None, recursive=True, raw=True):
    """All JPEG/TIFF/PNG files below root (the output folder is left out), plus each RAW file that
    has no such picture of the same name (one per name; an Olympus .ORI only if nothing else)."""
    root = Path(root)
    it = root.rglob("*") if recursive else root.iterdir()
    pics, raws = [], defaultdict(list)
    for p in it:
        if not p.is_file() or p.name.startswith("._") or (exclude and inside(p, exclude)):
            continue
        if p.suffix.lower() in IMAGE_EXT:
            pics.append(p)
        elif raw and is_raw(p):
            raws[(p.parent, p.stem.lower())].append(p)
    have = {(p.parent, p.stem.lower()) for p in pics}
    for k, ps in raws.items():
        if k not in have:
            pics.append(min(ps, key=lambda q: (q.suffix.lower() in PREVIEW_LAST, q.name)))
    return sorted(pics)


def _rawpy():
    try:
        import rawpy
        return rawpy
    except ImportError:
        raise RuntimeError("reading RAW files needs the Python package rawpy (pip install rawpy), "
                           "or export the RAW files as JPEG first")


def open_picture(path):
    """The picture as a PIL image; for a RAW file, the JPEG preview stored inside it."""
    p = Path(path)
    if not is_raw(p):
        return Image.open(io.BytesIO(p.read_bytes()))
    rawpy = _rawpy()
    with rawpy.imread(str(p)) as r:
        th = r.extract_thumb()
    if th.format == rawpy.ThumbFormat.JPEG:
        return Image.open(io.BytesIO(th.data))
    return Image.fromarray(th.data)


def preview_size(w, h):
    """Size at which a RAW preview of w x h px is searched (see the top)."""
    L = max(w, h)
    if PREVIEW_SIDE < L < 4000:
        k = PREVIEW_SIDE / L
        return int(round(w * k)), int(round(h * k))
    return w, h


def count_raw(root, recursive=True):
    root = Path(root)
    it = root.rglob("*") if recursive else root.iterdir()
    return sum(1 for p in it if p.is_file() and p.suffix.lower() in RAW_EXT)


@lru_cache(maxsize=256)
def _raw_by_stem(folder):
    """RAW files of one folder by lower-case name stem.  One listing per folder: a memory card
    folder can hold thousands of files, and listing it for every frame is slow."""
    out = defaultdict(list)
    with os.scandir(folder) as it:
        for e in it:
            stem, ext = os.path.splitext(e.name)
            if ext.lower() in RAW_EXT and e.is_file():
                out[stem.lower()].append(e.path)
    return dict(out)


def raw_siblings(p):
    """RAW files with the same name stem in the same folder (P1234.JPG -> P1234.ORF)."""
    p = Path(p)
    return sorted(Path(q) for q in _raw_by_stem(str(p.parent)).get(p.stem.lower(), []))


def _num(v):
    if v is None:
        return None
    if isinstance(v, (tuple, list)):
        v = v[0] if v else None
    try:
        return float(v)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _text(v):
    if isinstance(v, bytes):
        v = v.decode("latin-1", "replace")
    return str(v or "").replace("\x00", "").strip()


def read_exif(path, root):
    """Camera data of one picture.  Missing values are None; a missing time falls back to the file time."""
    p = Path(path)
    row = dict(path=str(p), file=str(p.relative_to(root)) if inside(p, root) else p.name)
    try:
        with (open_picture(p) if is_raw(p) else Image.open(p)) as im:
            row.update(w=im.width, h=im.height, format=im.format, mode=im.mode)
            if is_raw(p):
                if max(im.width, im.height) < MIN_PREVIEW:
                    raise ValueError(f"the JPEG preview inside this RAW file is only {im.width} x {im.height} px; "
                                     "export the RAW files as JPEG first")
                w, h = preview_size(im.width, im.height)
                row.update(w=w, h=h, format=f"RAW preview {im.width}x{im.height}")
            e = im.getexif()
            x = e.get_ifd(0x8769)
            g = lambda k: x.get(TAG[k], e.get(TAG[k]))
            t = g("DateTimeOriginal") or g("DateTime")
            sub = x.get(TAG["SubsecTimeOriginal"])
            when = None
            if isinstance(t, str):
                try:
                    when = datetime.strptime(t.strip()[:19], "%Y:%m:%d %H:%M:%S")
                    if sub and str(sub).strip().isdigit():
                        s = str(sub).strip()
                        when = when.replace(microsecond=int(round(int(s) / 10 ** len(s) * 1e6)) % 1000000)
                except ValueError:
                    when = None
            row.update(exposure_s=_num(g("ExposureTime")), iso=_num(g("ISOSpeedRatings")), fnumber=_num(g("FNumber")),
                       focal_mm=_num(g("FocalLength")), model=_text(e.get(TAG["Model"])),
                       lens=_text(g("LensModel")), orient=e.get(TAG["Orientation"], 1) or 1)
    except Exception as err:                       # unreadable file: reported, never fatal
        row.update(error=repr(err))
        return row
    if when is None:
        when = datetime.fromtimestamp(p.stat().st_mtime)
        row["time_source"] = "file time"
    else:
        row["time_source"] = "exif"
    row["time"] = when
    return row


def sessions(rows):
    """Split the frames (sorted by time) into sessions.

    A new session starts when the exposure, ISO, picture size or orientation changes,
    or when the break between two frames is longer than max(3 t_exp + 10 s, 40 s).
    """
    rows = sorted([r for r in rows if "time" in r and not r.get("error")], key=lambda r: (r["time"], r["file"]))
    if not rows:
        return []
    key = lambda r: (r.get("exposure_s"), r.get("iso"), r.get("w"), r.get("h"), r.get("orient"))
    out, cur = [], [rows[0]]
    for a, b in zip(rows, rows[1:]):
        t_exp = a.get("exposure_s") or 1.0
        gap = (b["time"] - a["time"]).total_seconds()
        if key(a) != key(b) or gap > max(3 * t_exp + 10, 40):
            out.append(cur)
            cur = []
        cur.append(b)
    out.append(cur)
    for k, s in enumerate(out):
        for i, r in enumerate(s):
            r["session"], r["pos"] = k, i
    return out
