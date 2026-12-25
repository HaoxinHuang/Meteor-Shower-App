"""Pictures of any camera, for the search (stages 1-4) and for the RAW measurement (stage 5).

Import this module before any picture is opened: it replaces functions of the finder's module mf.exif (the finder's files stay
as they are).  For a camera whose RAW files hold a large preview with its camera data, nothing changes.

What it adds:
- A RAW file with no preview, or one under MIN_PREVIEW px (DNG files written by Adobe programs, several drones and phones), was
  refused.  Now the picture is developed from the RAW data (develop) and searched like a preview.
- Camera data that the preview does not carry (model, time, exposure, focal length) are read from the RAW file itself.
- The width of the sensor, which the lens search needs, comes from the camera data (sensor_width).  Before, every model but
  seven was taken as full frame: a factor 1.5 wrong for APS-C, 2 for Micro Four Thirds.
- load_linear, for stage 5: a JPEG or TIFF frame uses the RAW file of the same name next to it; with none, or when LibRaw cannot
  decode it (a very new camera), the picture itself is used, brought back to linear light.  The camera's tone curve stays in it,
  so the meteor's brightness is less exact; its place is not.
"""
import hashlib
import io
import os
import struct
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
for _p in (HERE.parent / "meteor_finder", HERE):
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
from fileput import put                                              # noqa: E402
from workers import full_speed                                       # noqa: E402
from mf import exif, frames as _fr                                  # noqa: E402

MIN_PREVIEW = exif.MIN_PREVIEW      # px, long side
DEVELOP_SIDE = exif.PREVIEW_SIDE    # px, long side of a developed picture: the size at which RAW previews are searched
HEIF_EXT = {".heic", ".heif", ".hif"}                               # not readable here: the scan says so
exif.RAW_EXT.update({".gpr", ".fff", ".dcr", ".k25", ".cap"})
ALWAYS = os.environ.get("METEOR_DEVELOP") == "1"                    # test: develop every RAW file, whatever its preview


full_speed()                                                        # every process of the app that works on pictures imports this module


# ------------------------------------------------------------------------------------- camera data from the RAW file itself
TAGS = {0x010F: "make", 0x0110: "model", 0x0112: "orient", 0x0132: "time0", 0x8769: "_exif", 0x829A: "exposure_s", 0x829D: "fnumber",
        0x8827: "iso", 0x9003: "time", 0x920A: "focal_mm", 0xA002: "px_wide", 0xA20E: "px_per_unit", 0xA210: "unit", 0xA405: "focal35",
        0xA431: "serial", 0xA434: "lens"}
SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1, 9: 4, 10: 8, 13: 4}


def _ifd(fh, at, order, base=0):
    """The wanted tags of one TIFF directory."""
    fh.seek(base + at)
    n = struct.unpack(order + "H", fh.read(2))[0]
    if n > 1000:
        raise ValueError("not a directory")
    raw, out = fh.read(12 * n), {}
    for k in range(n):
        tag, typ, cnt = struct.unpack_from(order + "HHI", raw, 12 * k)
        if tag not in TAGS or typ not in SIZE or cnt > 65536:
            continue
        size = SIZE[typ] * cnt
        if size <= 4:
            b = raw[12 * k + 8: 12 * k + 8 + size]
        else:
            fh.seek(base + struct.unpack_from(order + "I", raw, 12 * k + 8)[0])
            b = fh.read(size)
        if len(b) < size or not cnt:
            continue
        if typ == 2:
            v = b.split(b"\0")[0].decode("utf-8", "replace").strip()
        elif typ in (5, 10):
            p, q = struct.unpack_from(order + ("II" if typ == 5 else "ii"), b)
            v = p / q if q else None
        elif typ in (3, 4, 9, 13):
            v = struct.unpack_from(order + {3: "H", 4: "I", 9: "i", 13: "I"}[typ], b)[0]
        else:
            v = b[0]
        out[TAGS[tag]] = v
    return out


def _tiff(fh, base=0):
    fh.seek(base)
    h = fh.read(8)
    order = {b"II": "<", b"MM": ">"}.get(h[:2])
    if order is None:                                  # (the two bytes after the order differ: Olympus "RO"/"RS", Panasonic "U\0")
        raise ValueError("not a TIFF header")
    d = _ifd(fh, struct.unpack(order + "I", h[4:])[0], order, base)
    if d.get("_exif"):
        d.update({k: v for k, v in _ifd(fh, d["_exif"], order, base).items() if v not in (None, "")})
    return d


def file_exif(path):
    """Camera data straight from the file: TIFF-like RAW files (NEF, ARW, CR2, DNG, ORF, RW2, PEF, SRW, 3FR, IIQ ...), Canon CR3,
    Fujifilm RAF, and JPEG.  {} when nothing is found."""
    d = {}
    try:
        with open(path, "rb") as fh:
            head = fh.read(131072)
            if head[:2] in (b"II", b"MM"):
                d = _tiff(fh)
            elif head[4:8] == b"ftyp":                 # CR3: the boxes CMT1 (camera) and CMT2 (exposure) hold small TIFF blocks
                for name in (b"CMT1", b"CMT2"):
                    i = head.find(name)
                    if i > 0:
                        d.update({k: v for k, v in _tiff(fh, i + 4).items() if v not in (None, "")})
            elif head[:8] == b"FUJIFILM":              # RAF: the JPEG inside carries the data
                at = struct.unpack(">I", head[84:88])[0]
                fh.seek(at)
                j = fh.read(65536)
                i = j.find(b"Exif\0\0")
                if i > 0:
                    d = _tiff(fh, at + i + 6)
                d.setdefault("model", head[28:60].split(b"\0")[0].decode("latin-1").strip())
            elif head[:2] == b"\xff\xd8":
                i = head.find(b"Exif\0\0")
                if i > 0:
                    d = _tiff(fh, i + 6)
    except Exception:                                  # a damaged header: the other sources are used
        pass
    d.pop("_exif", None)
    return {k: v for k, v in d.items() if v not in (None, "")}


def _when(t):
    try:
        return datetime.strptime(str(t).strip()[:19], "%Y:%m:%d %H:%M:%S")
    except (TypeError, ValueError):
        return None


def sensor_width(path):
    """Width of the sensor in mm (the picture's long side) from the camera data, or None.  From the focal length and its
    35 mm equivalent (36 mm x f / f35: rounded numbers, good to about 5 %), or from the pixels per mm in the focal plane;
    when both are there and agree within 12 %, the second one, which is more exact."""
    files = [Path(path)] + (exif.raw_siblings(path) if not exif.is_raw(path) else [])
    a = b = None
    for p in files:
        d = file_exif(p)
        f, f35, res, px = (float(d.get(k) or 0) for k in ("focal_mm", "focal35", "px_per_unit", "px_wide"))
        if a is None and f > 0 and f35 > 0:
            a = 36.0 * f / f35
        mm = {2: 25.4, 3: 10.0, 4: 1.0, 5: 0.001}.get(d.get("unit", 2))
        if b is None and res > 0 and px > 0 and mm:
            b = px * mm / res
    ok = [x for x in (a, b) if x and 3.5 <= x <= 60]
    if a and b and len(ok) == 2:
        return b if abs(b / a - 1) < 0.12 else a
    return ok[0] if ok else None


# --------------------------------------------------------------------------------------------------- the picture to search
class SmallPreview(ValueError):
    pass


_look_only = False                                     # read_exif: no developing, only a look at the preview


def _light(v):
    """sRGB display values 0-1 -> linear light."""
    return np.where(v <= 0.04045, v / 12.92, ((v + 0.055) / 1.055) ** 2.4).astype(np.float32)


def _srgb(x):
    """Linear light -> sRGB display values."""
    return np.where(x <= 0.0031308, 12.92 * x, 1.055 * np.maximum(x, 1e-9) ** (1 / 2.4) - 0.055).astype(np.float32)


def smooth_noise(a, k=(1.5, 1.5, 1.0), k_colour=5.0, stay=0.35):
    """Noise reduction as cameras do it in their JPEGs, for a picture a (h, w, 3) in display values (there the noise is about the
    same in dark and bright parts).

    Brightness y = sum of w_c a_c with w_c ~ 1/noise_c^2 (red and blue are noisier than green); colours = a_c - y.  Each is split
    into details of 1, 2 and 4 px (a trous wavelets, B3 spline).  In every layer the noise s is measured (1.4826 x median |d|) and
    a detail d is multiplied by max(stay, 1 - (k s / d)^2): noise shrinks, stars and trails stay.  A part of the noise must stay:
    in a perfectly flat sky the finder's measurement of the star motion gives random values."""
    from scipy.ndimage import convolve1d

    def clean(c, kk, stay):
        keep = np.zeros_like(c)
        for j, q in enumerate(kk):
            h = np.zeros(4 * 2 ** j + 1, np.float32)
            h[:: 2 ** j] = np.array([1, 4, 6, 4, 1], np.float32) / 16
            low = convolve1d(convolve1d(c, h, axis=0, mode="nearest"), h, axis=1, mode="nearest")
            d = c - low
            s = 1.4826 * float(np.median(np.abs(d[::3, ::3])))
            keep += d * np.maximum(stay, 1 - (q * s) ** 2 / np.maximum(d * d, 1e-12))
            c = low
        return keep + c
    s = np.median(np.abs(a[1::3, 1:-1:3] - a[1::3, 2::3]), axis=(0, 1))
    w = (1 / np.maximum(s, 1e-4) ** 2).astype(np.float32)
    w /= w.sum()
    y = a @ w
    r, b = (clean(a[..., c] - y, (k_colour,) * len(k), 0.15) for c in (0, 2))
    g = -(w[0] * r + w[2] * b) / w[1]
    y = clean(y, k, stay)
    return np.stack([y + r, y + g, y + b], -1)


def camera_look(a, p=3.0):
    """Linear light a (h, w, 3; 0-1) -> 8-bit picture: less noise, and a tone curve as steep around the sky as in camera JPEGs,
    L' = L0 (L / L0)^p above the sky level L0 (below: L' = L): the sky keeps its brightness, faint trails stand out more.  L0 = 70th percentile of
    the picture, because a dark foreground often fills a part of it.
    The rounding to whole numbers is random (dither).  Without it a black foreground becomes zeros with a few single pixels, which
    match by chance in two frames, and the finder measures a star motion of 100 px.
    Tested 2026-12-23.  Only the finder's first test, 42 meteors of three cameras: found on the previews 34, on this picture 27
    (p = 1 and stronger noise reduction 18-22, without any 16-18).  The whole search, 32 meteors known from the previews (Nikon Z 8,
    60 frames; Olympus E-M1 III, 149 frames): 9 of 16 and 14 of 16, when trails under 16 px are
    left out (finder_job.SHORT_DEVELOPED); without this rule 10 and 14, but with 52 more false candidates."""
    x = np.clip(smooth_noise(_srgb(np.clip(a, 0, 1))), 0, 1)
    L = _light(x)
    Y = np.maximum(L.mean(-1, keepdims=True), 1e-6)
    y = Y[::4, ::4]
    lo, L0, hi = np.percentile(y, (40, 70, 95))
    L0 = float(np.clip(L0, 0.003, 0.08))
    f = np.maximum(Y / L0, 1) ** (p - 1)
    sky = (y > lo) & (y < hi)
    f *= y[sky].mean() / (y * f[::4, ::4])[sky].mean() if sky.any() else 1       # the curve lifts bright noise: the mean of the sky stays
    v = 255 * _srgb(np.clip(L * f, 0, 1))
    rng = np.random.default_rng(int(1e9 * abs(float(a[::16, ::16].sum())) % 2 ** 32))        # the same picture gives the same result
    return np.clip(v + rng.random(v.shape, np.float32), 0, 255).astype(np.uint8)


def developed_size(w, h):
    k = min(1.0, DEVELOP_SIDE / max(w, h))
    return max(1, round(w * k)), max(1, round(h * k))


def develop(path):
    """The RAW data as an 8-bit picture, long side DEVELOP_SIDE px at most: camera white balance and the brightness of the RAW data
    (the sky of camera previews of six models lies within a factor 0.7-1.5 of it), then camera_look.  As in a preview, the pixels
    are not turned for upright frames."""
    import rawpy
    with rawpy.imread(str(path)) as r:
        s = r.sizes
        half = max(s.width, s.height) // 2 >= 0.75 * DEVELOP_SIDE
        a = r.postprocess(half_size=half, gamma=(1, 1), no_auto_bright=True, output_bps=16, use_camera_wb=True, bright=1.0, user_flip=0)
        w, h = developed_size(s.width, s.height)
    im = [Image.fromarray(a[..., c].astype(np.float32) / 65535, "F").resize((w, h), Image.BOX if a.shape[1] > w else Image.BICUBIC) for c in range(3)]
    return Image.fromarray(camera_look(np.stack([np.asarray(c) for c in im], -1)))


def keep_developed(folder):
    """From now on developed pictures are kept in this folder (also by the worker processes started later): developing takes 2-3 s
    and a search opens a picture several times.  None: not kept."""
    os.environ["METEOR_DEVELOPED"] = str(folder or "")


def drop_developed(folder):
    """Delete the pictures that keep_developed has put into this folder."""
    keep_developed(None)
    for f in Path(folder).glob("*.jpg"):
        f.unlink(missing_ok=True)
    try:
        Path(folder).rmdir()
    except OSError:
        pass


def developed(path):
    """develop(), or the picture kept from before."""
    folder = os.environ.get("METEOR_DEVELOPED")
    if not folder:
        return develop(path)
    st = os.stat(path)
    f = Path(folder) / (hashlib.sha1(f"{path}|{st.st_size}|{st.st_mtime_ns}".encode("utf-8")).hexdigest()[:20] + ".jpg")
    try:
        return Image.open(io.BytesIO(f.read_bytes()))
    except OSError:
        pass
    q = io.BytesIO()
    develop(path).save(q, "JPEG", quality=90)
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(f".{os.getpid()}")
        tmp.write_bytes(q.getvalue())
        put(tmp, f)
    except OSError:                                    # disk full: go on without
        pass
    return Image.open(q)


held = None                                            # a dict while the camera data of one file are read: its preview, for the second look


def _preview(path):
    """The JPEG (or bitmap) preview inside a RAW file, or None."""
    import rawpy
    if held and str(path) in held:
        return Image.open(io.BytesIO(held[str(path)]))
    try:
        with rawpy.imread(str(path)) as r:
            th = r.extract_thumb()
        if held is not None and th.format == rawpy.ThumbFormat.JPEG:
            held[str(path)] = th.data
        return Image.open(io.BytesIO(th.data)) if th.format == rawpy.ThumbFormat.JPEG else Image.fromarray(th.data)
    except (rawpy.LibRawNoThumbnailError, rawpy.LibRawUnsupportedThumbnailError):
        return None


def open_picture(path):
    """mf.exif.open_picture, with a developed picture for a RAW file whose preview is missing or small."""
    p = Path(path)
    if not exif.is_raw(p):
        return Image.open(io.BytesIO(p.read_bytes()))
    im = None if ALWAYS and not _look_only else _preview(p)
    if im is not None and max(im.size) >= MIN_PREVIEW and not ALWAYS:
        return im
    if _look_only:
        raise SmallPreview("no preview" if im is None else f"preview {im.width} x {im.height}")
    return developed(p)


_read_exif = exif.read_exif
_decoded = set()                                       # file type and camera model of RAW files that LibRaw can decode


def read_exif(path, root):
    """mf.exif.read_exif; camera data missing in the preview come from the RAW file; a RAW file without a large preview is
    accepted with the size of its developed picture."""
    global _look_only
    p = Path(path)
    if not exif.is_raw(p):
        return _read_exif(path, root)
    _look_only = True
    try:
        row = _read_exif(path, root)
    finally:
        _look_only = False
    small = "SmallPreview" in str(row.get("error", ""))
    if row.get("error") and not small:
        return row
    d = file_exif(p)
    row["lens"] = row.get("lens") or exif._text(d.get("lens"))                 # most previews do not name the lens
    if not small and row.get("model") and row.get("exposure_s") and row.get("focal_mm") is not None and row.get("time_source") == "exif":
        return row
    try:
        import rawpy
        with rawpy.imread(str(p)) as r:
            s, o, lens = r.sizes, r.other, r.lens
            kind = (p.suffix.lower(), d.get("model"))
            if small and kind not in _decoded:         # can LibRaw decode it?  one file of a camera is enough: this reads all its data
                r.raw_image_visible if r.raw_type == rawpy.RawType.Flat else r.raw_image
                _decoded.add(kind)
        d.setdefault("exposure_s", o.shutter_speed or None)
        d.setdefault("iso", o.iso_speed or None)
        d.setdefault("fnumber", o.aperture or None)
        d.setdefault("focal_mm", o.focal_length or None)
        d.setdefault("lens", lens.model or "")
        stamp = o.timestamp if o.timestamp and o.timestamp.year > 1990 else None
    except Exception as err:
        if small:
            row.update(error=f"no large preview in this RAW file, and its data cannot be decoded ({err!r}): export the pictures as JPEG or TIFF")
            return row
        s = stamp = None
    if small:
        row.pop("error", None)
        w, h = developed_size(s.width, s.height)
        row.update(w=w, h=h, format="developed from the RAW data", mode="RGB", orient=int(d.get("orient") or 1))
    for k in ("exposure_s", "iso", "fnumber", "focal_mm"):
        if not row.get(k):
            row[k] = exif._num(d.get(k))
    for k in ("model", "lens"):
        if not row.get(k):
            row[k] = exif._text(d.get(k))
    if row.get("time_source") != "exif":
        when = _when(d.get("time") or d.get("time0")) or stamp
        row["time"] = when or datetime.fromtimestamp(p.stat().st_mtime)
        row["time_source"] = "exif" if when else "file time"
    return row


exif.open_picture = open_picture
exif.read_exif = read_exif
_fr.open_picture = open_picture


# -------------------------------------------------------------------------------------------------- linear light, for stage 5
def load_linear(path):
    """Linear RGB for the measurement (skygeom.Light: float32 where it is asked for), and how it was made: "RAW", "preview" or
    "picture".  See the top."""
    import skygeom as G
    p = Path(path)
    for q in ([p] if exif.is_raw(p) else exif.raw_siblings(p)):
        try:
            return G.load_light(q), "RAW"
        except Exception:
            im = _preview(q) if exif.is_raw(p) else None
            if im is not None and max(im.size) >= 2 * MIN_PREVIEW:
                return _linear(im), "preview"
            if exif.is_raw(p):
                raise
    return _linear(Image.open(io.BytesIO(p.read_bytes()))), "picture"


def _linear(im):
    """The picture as skygeom.Light.  The sRGB curve is worked out once for each of the 256 (16 bit: 65536) values a pixel can have,
    not for every pixel."""
    import skygeom as G
    a = np.asarray(im)
    if a.dtype == np.uint16 or im.mode.startswith("I"):
        a = np.repeat(a[..., None], 3, -1) if a.ndim == 2 else a[..., :3]
        if a.dtype == np.uint16:
            return G.Light(a, _light(np.arange(65536, dtype=np.float32) / 65535))
        return G.Light(_light(a.astype(np.float32) / 65535))
    return G.Light(np.asarray(im.convert("RGB")), _light(np.arange(256, dtype=np.float32) / 255))
