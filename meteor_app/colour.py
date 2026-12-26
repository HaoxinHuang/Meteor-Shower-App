"""White balance of the meteors (steps 6b and 6c): one 3 x 3 matrix per meteor on its stored light, no new build.

A RAW photo is developed with the white balance the camera was set to:  c = M diag(w) raw,  w the three factors in the file, M the
camera's colour matrix (camera -> linear sRGB, white stays white).  So two cameras with different settings, or one on automatic, give
meteors of different colour.  With the factors w0 of daylight (D65) instead:

    c' = M diag(w0) raw = D c,      D = M diag(w0 / w) M^-1                       "same white balance for all cameras"

which needs only numbers from the head of the RAW file.  Then the sliders, temperature t and tint m (-100 ... 100), for all cameras (a)
and for one camera (k), with t = t_a + t_k, m = m_a + m_k:

    c'' = diag(2^(t/100), 2^(-m/100), 2^(-t/100)) D c                             t > 0 warmer, m > 0 towards magenta

The product is scaled so that grey light keeps its brightness LUM . c.  The light scale of a photo comes from its stars, whose light is
near grey, so the scale stays right.
The settings are a dict {"match": bool, "all": [t, m], "cams": {camera folder: [t, m]}}.
"""
import json
from pathlib import Path

import numpy as np

LUM = np.array([0.30, 0.50, 0.20])                       # skygeom.LUM
XYZ_RGB = np.array([[0.412453, 0.357580, 0.180423],      # linear sRGB (D65) -> XYZ, LibRaw's numbers
                    [0.212671, 0.715160, 0.072169],
                    [0.019334, 0.119193, 0.950227]])
FILE = "photo_colour.json"                               # in RUN/compose: {photo: the nine numbers of D, or null: not a RAW photo}


def setting(d):
    """The settings checked and complete; ValueError when they are not numbers.  Cameras at 0, 0 are left out."""
    if isinstance(d, str):
        d = json.loads(d or "{}")
    d = d or {}
    if not isinstance(d, dict) or not isinstance(d.get("cams") or {}, dict):
        raise ValueError('colour must look like {"match": true, "all": [0, 0], "cams": {"camera folder": [10, -5]}}')

    def two(v):
        try:
            t, m = (float(x) for x in (v or (0, 0)))
        except (TypeError, ValueError):
            raise ValueError("colour: temperature and tint must be two numbers, -100 to 100") from None
        if not (np.isfinite(t) and np.isfinite(m)):
            raise ValueError("colour: temperature and tint must be two numbers, -100 to 100")
        return [min(max(x, -100.0), 100.0) for x in (t, m)]
    cams = {str(k): two(v) for k, v in (d.get("cams") or {}).items()}
    return dict(match=bool(d.get("match")), all=two(d.get("all")), cams={k: v for k, v in sorted(cams.items()) if any(v)})


def neutral(s):
    """True when the settings change nothing."""
    return not (s["match"] or any(s["all"]) or s["cams"])


def matrix(s, camera, day=None):
    """The 3 x 3 matrix for a meteor of this camera folder; day: D of its photo (used with "match"), None: unknown, no change."""
    t, m = np.add(s["all"], s["cams"].get(camera, (0, 0)))
    A = np.diag(2.0 ** (np.array([t, -m, -t]) / 100))
    if s["match"] and day is not None:
        A = A @ np.reshape(day, (3, 3))
    return A / (LUM @ A.sum(1))


def saturation(s):
    """The matrix of a colour saturation s about the grey of equal brightness: (1 - s) LUM . c + s c."""
    return (1 - s) * np.outer(np.ones(3), LUM) + s * np.eye(3)


def glow_matrix(A, sat, stored):
    """The same for the glows.  They are stored with the approved saturation `stored`; it is taken out, the colour changed, and the
    saturation put on again, times the page's factor sat."""
    return saturation(stored * sat) @ A @ saturation(1 / stored)


def daylight(path):
    """D of one photo as nine numbers, from the head of its RAW file (the RAW file of the same name for a JPEG or TIFF); None when there
    is no RAW file or it does not say.  The picture itself is not decoded."""
    import rawpy
    from cameras import exif
    p = Path(path)
    for q in ([p] if exif.is_raw(p) else exif.raw_siblings(p)):
        r = rawpy.RawPy()
        try:
            r.open_file(str(q))
            w, X = np.array(r.camera_whitebalance[:3], float), np.array(r.rgb_xyz_matrix, float)[:3]
        except rawpy.LibRawError:
            return None
        finally:
            r.close()
        if (w > 0).all() and np.isfinite(w).all() and np.abs(X).sum() > 0:
            C = X @ XYZ_RGB                              # linear sRGB -> camera
            s = C.sum(1)                                 # the camera's answer to white; 1 / s are the daylight factors
            if (s > 0).all():
                M = np.linalg.inv(C / s[:, None])
                D = M @ np.diag(1 / (s * w)) @ np.linalg.inv(M)
                return (D / (LUM @ D.sum(1))).round(6).ravel().tolist()
        return None
    return None


def known(cdir):
    """What read has found so far: {photo: nine numbers or None}."""
    try:
        return json.loads((Path(cdir) / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def read(cdir, root, files, log=print):
    """Reads D of the photos `files` (names under the photo folder root) that are not known yet, and keeps them in cdir/FILE.
    About 0.06 s per photo with 8 threads."""
    from concurrent.futures import ThreadPoolExecutor
    from fileput import put
    have, root = known(cdir), Path(root)
    todo = sorted(set(files) - set(have))
    if not todo:
        return have
    gone = [f for f in todo if not (root / f).exists()]
    if gone:
        raise SystemExit(f"{len(gone)} photos are not in the photo folder any more, for example {gone[0]}: connect the drive or put them back")
    with ThreadPoolExecutor(8) as ex:
        for n, (f, D) in enumerate(zip(todo, ex.map(lambda f: daylight(root / f), todo)), 1):
            have[f] = D
            if n % 25 == 0 or n == len(todo):
                log(f"PROGRESS {n}/{len(todo)} photos")
    tmp = Path(cdir) / (FILE + ".part")
    tmp.write_text(json.dumps(have, ensure_ascii=False), encoding="utf-8")
    put(tmp, Path(cdir) / FILE)
    plain = sum(have[f] is None for f in todo)
    log(f"white balance read from {len(todo) - plain} photos" + (f"; {plain} photos without RAW data keep their colour" if plain else ""))
    return have
