"""Streaks on one line, and the part of a track inside the picture.  Taken unchanged from a longer script by package/github_copy.py."""
import numpy as np


def same_line(a, b, ang=6.0, dist=6.0):
    """Two pieces of one streak: same direction, and the shorter one lies on the line of the longer one."""
    if np.linalg.norm(a[1] - a[0]) < np.linalg.norm(b[1] - b[0]):
        a, b = b, a
    ua, ub = a[1] - a[0], b[1] - b[0]
    c = abs(ua @ ub) / np.linalg.norm(ua) / np.linalg.norm(ub)
    n = np.array([-ua[1], ua[0]]) / np.linalg.norm(ua)
    return np.degrees(np.arccos(min(c, 1))) < ang and max(abs((b - a[0]) @ n)) < dist


def along_inside(p, u, shape, ext=40.0, margin=3):
    """Point p moved by up to `ext` px along u, staying on the line and inside the picture."""
    H, W = shape[:2]
    for e in np.arange(ext, -60, -1.0):              # negative e: move inward if p itself is outside
        q = p + e * u
        if margin <= q[0] <= W - 1 - margin and margin <= q[1] <= H - 1 - margin:
            return q
    return p
