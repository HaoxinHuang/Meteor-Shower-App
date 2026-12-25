"""Contact sheets for checking by eye, copying the meteor frames, and the summary."""
import shutil
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from . import exif
from . import frames as fr

TILE = 240


def _crop(path, scale, shape, cx, cy, half):
    raw = fr.load(path, scale, shape)[0]
    H, W = raw.shape[:2]
    x0, y0 = int(np.clip(cx - half, 0, max(W - 2 * half, 0))), int(np.clip(cy - half, 0, max(H - 2 * half, 0)))
    c = raw[y0:y0 + 2 * half, x0:x0 + 2 * half].astype(np.float32)
    return c, x0, y0


def sheet_rows(job):
    """One contact sheet: for each streak, frame before | frame | frame after (same stretch).
    The streak is marked by two small ticks beyond its ends, in the middle tile only."""
    rows, out_path, title = job
    strips = []
    for r in rows:
        s, shape = r["scale"], (r["work_h"], r["work_w"])
        p0 = (np.array([r["x0"], r["y0"]]) - (s - 1) / 2) / s
        p1 = (np.array([r["x1"], r["y1"]]) - (s - 1) / 2) / s
        L = np.hypot(*(p1 - p0))
        # wide enough to show where a satellite's trail would be in the frames before and after
        # (about 1.5-2 trail lengths from the centre)
        half = int(max(55, min(2.2 * L, L / 2 + 300)))
        cx, cy = (p0 + p1) / 2
        tiles = []
        for k, path in enumerate((r.get("prev_path"), r["path"], r.get("next_path"))):
            if not path:
                tiles.append(Image.new("RGB", (TILE, TILE), (25, 25, 25)))
                continue
            try:
                c, x0, y0 = _crop(path, s, shape, cx, cy, half)
            except Exception:
                tiles.append(Image.new("RGB", (TILE, TILE), (60, 0, 0)))
                continue
            sky = np.median(c, (0, 1))
            c = np.clip((c - sky) * 2.5 + sky * 1.5, 0, 255).astype(np.uint8)
            im = Image.fromarray(c).resize((TILE, TILE), Image.LANCZOS)
            if k == 1:
                f = TILE / (2 * half)
                u = (p1 - p0) / max(L, 1e-9)
                d = ImageDraw.Draw(im)
                for e, sgn in ((p0, -1), (p1, 1)):
                    a = (e - [x0, y0] + sgn * u * 6) * f
                    b = (e - [x0, y0] + sgn * u * 16) * f
                    d.line([tuple(a), tuple(b)], fill=(255, 200, 0), width=2)
            tiles.append(im)
        strip = Image.new("RGB", (3 * TILE + 8, TILE + 16), (15, 15, 15))
        for k, t in enumerate(tiles):
            strip.paste(t, (k * (TILE + 4), 16))
        ImageDraw.Draw(strip).text((3, 2), f"#{r['id']} {Path(r['file']).name} {r['time']}  L {r['length_px']:.0f} px  "
                                   f"snr {r['peak_snr']:.0f}  {r['label']}", fill=(235, 235, 235))
        strips.append(strip)
    if not strips:
        return None
    head = 18
    out = Image.new("RGB", (strips[0].width, head + sum(s.height + 4 for s in strips)), (0, 0, 0))
    ImageDraw.Draw(out).text((3, 3), title + "   (frame before | frame | frame after)", fill=(255, 255, 255))
    y = head
    for s in strips:
        out.paste(s, (0, y))
        y += s.height + 4
    out.save(out_path, quality=90)
    return str(out_path)


def copy_frame(path, dest, with_raw=True, prefix=""):
    """Copy a picture (and its RAW files) into dest.  Existing copies of the same size are kept.
    prefix is put before the file name when two source folders hold files with the same name."""
    dest.mkdir(parents=True, exist_ok=True)
    done = []
    for p in dict.fromkeys([Path(path)] + (exif.raw_siblings(path) if with_raw else [])):   # a RAW frame is its own sibling
        q = dest / (prefix + p.name)
        if q.exists() and q.stat().st_size == p.stat().st_size:
            done.append(q.name)
            continue
        shutil.copy2(p, q)
        done.append(q.name)
    return done
