"""Sky side of the problem: bright-star coordinates, zenith, refraction and the
blind search for a rotation from star triangles."""
import csv
import itertools
from datetime import datetime, timezone

import numpy as np
from scipy.spatial import cKDTree

from camera import kabsch


# ---------------------------------------------------------------- coordinates
def radec_to_vec(ra, dec):
    """Right ascension and declination (rad) -> unit vectors (N, 3)."""
    return np.stack([np.cos(dec) * np.cos(ra), np.cos(dec) * np.sin(ra), np.sin(dec)], -1)


def vec_to_radec_deg(v):
    return np.degrees(np.arctan2(v[..., 1], v[..., 0])) % 360, np.degrees(np.arcsin(v[..., 2]))


def load_bright_stars(path):
    rows = list(csv.DictReader(line for line in open(path, encoding="utf8") if line[0] != "#"))
    ra = [np.radians(15 * (float(r["rah"]) + float(r["ram"]) / 60 + float(r["ras"]) / 3600)) for r in rows]
    dec = [np.radians((1 if r["sign"] == "+" else -1) *
                      (float(r["decd"]) + float(r["decm"]) / 60 + float(r["decs"]) / 3600)) for r in rows]
    return np.array([r["name"] for r in rows]), radec_to_vec(np.array(ra), np.array(dec))


def zenith_vector(when, lat_deg, lon_deg):
    """Direction of the zenith on the celestial sphere at a given time."""
    days = (when.astimezone(timezone.utc) - datetime(2000, 1, 1, 12, tzinfo=timezone.utc)).total_seconds() / 86400
    lst = np.radians((280.46062 + 360.98564737 * days + lon_deg) % 360)   # local sidereal time
    return radec_to_vec(lst, np.radians(lat_deg))


# ----------------------------------------------------------------- refraction
def refract(d, zenith, scale, sign):
    """Bend directions by atmospheric refraction.

    sign = +1: true -> apparent (toward the zenith, Saemundsson formula)
    sign = -1: apparent -> true (away from the zenith, Bennett formula)
    The angle is about 1 arcmin * scale / tan(altitude).
    """
    if scale == 0:
        return d
    s = np.clip(d @ zenith, -1, 1)
    h = np.maximum(np.degrees(np.arcsin(s)), 0.5)
    if sign > 0:
        r = 1.02 / np.tan(np.radians(h + 10.3 / (h + 5.11)))
    else:
        r = 1.00 / np.tan(np.radians(h + 7.31 / (h + 4.4)))
    t = zenith - s[..., None] * d
    t /= np.maximum(np.linalg.norm(t, axis=-1, keepdims=True), 1e-12)
    a = np.radians(sign * scale * r / 60)[..., None]
    return np.cos(a) * d + np.sin(a) * t


# --------------------------------------------------------------- blind search
def _triangles(v, smin, smax):
    g = np.degrees(np.arccos(np.clip(v @ v.T, -1, 1)))
    i, j, k = np.array(list(itertools.combinations(range(len(v)), 3))).T
    side = np.c_[g[j, k], g[i, k], g[i, j]]           # side opposite to each corner
    order = np.argsort(side, 1)
    corner = np.take_along_axis(np.c_[i, j, k], order, 1)
    side = np.take_along_axis(side, order, 1)
    ok = (side[:, 0] > smin) & (side[:, 2] < smax) & (np.diff(side, axis=1) > 1).all(1)
    return side[ok], corner[ok]


def blind_rotation(va, vb, tol_side, tol_fit, tol_vote, n_tri=(90, 90), n_vote=(800, 200)):
    """Find R with va ~ R vb from two brightness-ordered direction lists.

    Triangles with equal angular sides propose rotations; each rotation is then
    scored by how many of the first n_vote[1] stars of list b fall on a star of
    list a.  Angles in degrees.  Returns R, its score, and the best score of any
    clearly different rotation (the runner-up).
    """
    sa, ia = _triangles(va[:n_tri[0]], 3, 42)
    sb, ib = _triangles(vb[:n_tri[1]], 3, 42)
    near = cKDTree(sb).query_ball_point(sa, tol_side)
    I = np.repeat(np.arange(len(sa)), [len(q) for q in near])
    J = np.concatenate([np.array(q, int) for q in near])
    P, Q = va[ia[I]], vb[ib[J]]
    ok = np.linalg.det(P) * np.linalg.det(Q) > 0      # same handedness
    P, Q = P[ok], Q[ok]
    R = kabsch(P, Q)
    err = np.sqrt(((P - np.einsum("mij,mkj->mki", R, Q)) ** 2).sum((1, 2)) / 3)
    R = R[err < np.radians(tol_fit)]
    tree, score = cKDTree(va[:n_vote[0]]), []
    for s in range(0, len(R), 4000):
        q = np.einsum("mij,kj->mki", R[s:s + 4000], vb[:n_vote[1]])
        score.append(np.isfinite(tree.query(q, distance_upper_bound=np.radians(tol_vote))[0]).sum(1))
    score = np.concatenate(score)
    best = R[score.argmax()]
    angle = np.degrees(np.arccos(np.clip((np.einsum("mij,ij->m", R, best) - 1) / 2, -1, 1)))
    other = score[angle > 3]
    return best, int(score.max()), int(other.max()) if len(other) else 0
