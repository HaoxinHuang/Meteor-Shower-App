"""Meteor showers: which shower a meteor can belong to, from its track on the sky and its date.

Source of the table: International Meteor Organization, 2026 Meteor Shower Calendar (IMO_INFO(3-25)): Table 5, the working
list of visual meteor showers (activity, maximum, radiant, speed), and Table 6, the radiant positions during the year.
Left out: the antihelion source (a wide area, not a point) and the two daytime showers (ARI, DSX).  The dates move by less
than a day from year to year.

A meteor of a shower seems to come from the shower's radiant r.  Test of one meteor with the ends a, b (unit vectors, J2000):
    off = angle between r and the great circle through a and b        must be <= tol
    the radiant must lie behind the meteor, not between a and b
and the date must lie in the shower's activity.  About sin(tol) of the meteors that have nothing to do with the shower pass
by chance (5 % for 3 degrees), so a weak shower always holds some strangers.

tol.  3 degrees was approved with the Geminids (35 km/s).  The Earth's gravity bends the paths of slow meteors and lifts the
radiant towards the zenith by dz = 2 atan( (v - g)/(v + g) tan(z/2) ), v = speed at the atmosphere, g = sqrt(v^2 - 11.2^2),
z = zenith distance.  For z = 60 degrees this is 1.8 degrees for the Geminids and 6 for the Draconids (20 km/s).  The place of
the camera is not known, so the shift is not corrected; the tolerance of slow showers is wider: max(3, 1.2 + dz(60 degrees)).
"""
from datetime import datetime, timedelta

import numpy as np

# code: name, first and last day, maximum (month, day), radiant at the maximum (RA, Dec; degrees), speed (km/s), hourly rate (0: varies),
#       then Table 6: (month, day, RA, Dec) ...
_T = {
    "QUA": ("Quadrantids", (12, 28), (1, 12), (1, 3), 230, 49, 41, 80, "12/30 226 50, 1/0 228 50, 1/5 231 49, 1/10 234 48"),
    "GUM": ("gamma Ursae Minorids", (1, 10), (1, 22), (1, 18), 228, 67, 31, 3, "1/10 220 71, 1/15 224 69, 1/20 228 67, 1/25 232 65"),
    "ACE": ("alpha Centaurids", (1, 31), (2, 20), (2, 8), 211, -58, 58, 6, "1/30 199 -56, 2/5 206 -58, 2/10 213 -59, 2/15 219 -61, 2/20 224 -62"),
    "LYR": ("April Lyrids", (4, 14), (4, 30), (4, 22), 271, 34, 49, 18, "4/15 263 34, 4/20 269 34, 4/25 274 34, 4/30 279 34"),
    "PPU": ("pi Puppids", (4, 15), (4, 28), (4, 24), 110, -45, 18, 0, "4/15 106 -44, 4/20 109 -45, 4/25 111 -45"),
    "ETA": ("eta Aquariids", (4, 19), (5, 28), (5, 6), 338, -1, 66, 50,
            "4/20 323 -7, 4/25 328 -5, 4/30 332 -3, 5/5 337 -1, 5/10 341 1, 5/15 345 3, 5/20 349 5, 5/25 353 7"),
    "ELY": ("eta Lyrids", (5, 3), (5, 14), (5, 11), 291, 43, 43, 3, "5/5 286 43, 5/10 291 43, 5/15 296 44"),
    "JBO": ("June Bootids", (6, 22), (7, 2), (6, 22), 221, 48, 18, 0, "6/25 221 48, 6/30 222 47"),
    "JPE": ("July Pegasids", (7, 1), (7, 20), (7, 10), 347, 11, 63, 3, "7/5 343 10, 7/10 347 11, 7/15 351 12, 7/20 356 13"),
    "GDR": ("July gamma Draconids", (7, 25), (7, 31), (7, 28), 280, 51, 27, 5, "7/25 277 51, 7/30 282 51"),
    "SDA": ("Southern delta Aquariids", (7, 12), (8, 23), (7, 31), 340, -16, 41, 25,
            "7/10 325 -19, 7/15 329 -19, 7/20 333 -18, 7/25 337 -17, 7/30 340 -16, 8/5 345 -14, 8/10 349 -13, 8/15 352 -12, 8/20 356 -11"),
    "CAP": ("alpha Capricornids", (7, 3), (8, 15), (7, 31), 307, -10, 23, 5,
            "7/5 285 -16, 7/10 289 -15, 7/15 294 -14, 7/20 299 -12, 7/25 303 -11, 7/30 307 -10, 8/5 313 -8, 8/10 318 -6"),
    "ERI": ("eta Eridanids", (7, 31), (8, 19), (8, 7), 41, -11, 64, 3, "8/5 39 -14, 8/10 44 -12, 8/15 48 -10, 8/20 52 -9"),
    "PER": ("Perseids", (7, 17), (8, 24), (8, 13), 48, 58, 59, 100,
            "7/15 6 50, 7/20 11 52, 7/25 22 53, 7/30 29 54, 8/5 37 56, 8/10 45 57, 8/15 51 58, 8/20 57 58, 8/25 63 58"),
    "KCG": ("kappa Cygnids", (8, 3), (8, 28), (8, 17), 286, 59, 23, 3, "8/5 281 45, 8/10 284 49, 8/15 287 53, 8/20 289 56, 8/25 291 59, 8/30 293 62"),
    "AUR": ("Aurigids", (8, 28), (9, 5), (9, 1), 91, 39, 66, 6, "8/25 85 40, 8/30 90 39, 9/5 96 39, 9/10 102 39"),
    "SPE": ("September epsilon Perseids", (9, 5), (9, 21), (9, 9), 48, 40, 64, 8, "9/5 43 40, 9/10 48 40, 9/15 53 40, 9/20 59 41"),
    "SLY": ("September Lyncids", (9, 10), (10, 8), (9, 13), 113, 56, 60, 3, "9/20 120 48, 9/25 127 47, 9/30 133 46, 10/5 140 45, 10/10 147 44"),
    "OCT": ("October Camelopardalids", (10, 5), (10, 6), (10, 6), 164, 79, 47, 5, "10/5 164 79"),
    "DRA": ("Draconids", (10, 6), (10, 10), (10, 9), 262, 54, 20, 5, "10/10 262 54"),
    "EGE": ("epsilon Geminids", (10, 14), (10, 27), (10, 18), 102, 27, 70, 3, "10/15 99 27, 10/20 104 27, 10/25 109 27"),
    "ORI": ("Orionids", (10, 2), (11, 7), (10, 21), 95, 16, 66, 20,
            "10/5 85 14, 10/10 88 15, 10/15 91 15, 10/20 94 16, 10/25 98 16, 10/30 101 16, 11/5 105 17"),
    "LMI": ("Leonis Minorids", (10, 19), (10, 27), (10, 24), 162, 37, 62, 2, "10/20 158 39, 10/25 163 37, 10/30 168 35"),
    "STA": ("Southern Taurids", (9, 20), (11, 20), (11, 5), 52, 15, 27, 7,
            "9/20 18 5, 9/25 21 6, 9/30 25 7, 10/5 28 8, 10/10 32 9, 10/15 36 11, 10/20 40 12, 10/25 43 13, 10/30 47 14, 11/5 52 15, 11/10 56 15, "
            "11/15 60 16, 11/20 64 16"),
    "NTA": ("Northern Taurids", (10, 20), (12, 10), (11, 12), 58, 22, 29, 5,
            "10/20 38 18, 10/25 43 19, 10/30 47 20, 11/5 52 21, 11/10 56 22, 11/15 61 23, 11/20 65 24, 11/25 70 24, 11/30 74 24"),
    "LEO": ("Leonids", (11, 6), (11, 30), (11, 17), 152, 22, 71, 15, "11/10 147 24, 11/15 150 23, 11/20 153 21, 11/25 156 20, 11/30 159 19"),
    "AMO": ("alpha Monocerotids", (11, 15), (11, 25), (11, 22), 117, 1, 65, 0, "11/15 112 2, 11/20 116 1, 11/25 120 0"),
    "NOO": ("November Orionids", (11, 13), (12, 6), (11, 28), 91, 16, 44, 3, "11/15 81 16, 11/20 84 16, 11/25 88 16, 11/30 92 16"),
    "PHO": ("Phoenicids", (12, 1), (12, 5), (12, 2), 8, -27, 15, 0, "11/30 7 -27, 12/5 10 -27, 12/10 13 -28"),
    "PUP": ("Puppid-Velids", (12, 1), (12, 15), (12, 7), 123, -45, 44, 10, "11/30 119 -45, 12/5 122 -45, 12/10 125 -45, 12/15 128 -45"),
    "MON": ("Monocerotids", (12, 1), (12, 19), (12, 9), 100, 8, 41, 3, "11/30 91 8, 12/5 98 9, 12/10 101 8, 12/15 105 7, 12/20 108 7"),
    "HYD": ("sigma Hydrids", (12, 3), (12, 20), (12, 9), 125, 2, 58, 7, "12/5 122 3, 12/10 126 2, 12/15 130 1, 12/20 134 0"),
    "GEM": ("Geminids", (12, 4), (12, 20), (12, 14), 112, 33, 35, 150, "12/5 103 33, 12/10 108 33, 12/15 113 33, 12/20 118 32"),
    "COM": ("Comae Berenicids", (12, 4), (1, 30), (12, 23), 164, 29, 65, 3,
            "12/5 148 35, 12/10 152 34, 12/15 157 32, 12/20 161 30, 12/25 166 28, 12/30 170 26, 1/5 176 24, 1/10 180 23, 1/15 185 21, 1/20 189 19, "
            "1/25 194 17, 1/30 198 16"),
    "URS": ("Ursids", (12, 17), (12, 26), (12, 22), 217, 76, 33, 10, "12/20 217 76, 12/25 217 74"),
}


def _days(month, day, at):
    """Days from the maximum `at` = (month, day) to a date, in (-183, 183]; day 0 of January is 31 December."""
    d = (datetime(2025, month, 1) + timedelta(days=day - 1) - datetime(2025, *at)).days
    return (d + 182) % 365 - 182


def _tolerance(v):
    g = np.sqrt(v * v - 11.2 ** 2)
    dz = np.degrees(2 * np.arctan((v - g) / (v + g) * np.tan(np.radians(30))))
    return round(float(max(3.0, 1.2 + dz)), 1)


SHOWERS = {}
for _c, (_n, _a, _b, _m, _ra, _de, _v, _z, _tab) in _T.items():
    _p = [(_days(*map(int, d.split("/")), _m), float(r), float(e)) for d, r, e in (x.split() for x in _tab.split(","))]
    SHOWERS[_c] = dict(code=_c, name=_n, start=_a, end=_b, max=_m, ra=_ra, dec=_de, v=_v, zhr=_z, tol=_tolerance(_v), table=_p)


def table_radiant(code, days):
    """RA, Dec (degrees) `days` after the maximum: Table 6, straight lines between its dates, moved so that it gives Table 5's
    radiant at the maximum (the two tables differ by at most 2.2 degrees, but by 5 for KCG and 9 for SLY); one date: no motion."""
    s = SHOWERS[code]
    t, ra, de = np.array(s["table"]).T

    def at(x, y):
        if len(t) == 1:
            return y[0]
        i = int(np.clip(np.searchsorted(t, x) - 1, 0, len(t) - 2))           # outside the table: its last piece goes on
        return y[i] + (y[i + 1] - y[i]) * (x - t[i]) / (t[i + 1] - t[i])
    return s["ra"] + at(days, ra) - at(0.0, ra), s["dec"] + at(days, de) - at(0.0, de)


def days_from_max(code, t):
    s = SHOWERS[code]
    d = min((t - datetime(y, *s["max"]) for y in (t.year - 1, t.year, t.year + 1)), key=abs)
    return d.total_seconds() / 86400


def active(code, t):
    """Is the shower active at the time t?  Its first to its last day, one day more at both ends (time zones, years)."""
    s, d = SHOWERS[code], days_from_max(code, t)
    return _days(*s["start"], s["max"]) - 1 <= d <= _days(*s["end"], s["max"]) + 2


def radiant(code, t):
    """Radiant of the shower at the time t, unit vector J2000."""
    d = days_from_max(code, t)
    if code == "GEM":                        # as approved on 13-20 Dec 2026 (0.5 degrees from the table): RA 112 + 1 per day, Dec 32.5
        ra, de = 112.0 + d, 32.5
    else:
        ra, de = table_radiant(code, d)
    ra, de = np.radians(ra), np.radians(de)
    return np.array([np.cos(de) * np.cos(ra), np.cos(de) * np.sin(ra), np.sin(de)])


def circle_frame(a, b):
    """Great circle through a, b: unit normal n and in-plane axes (e1 = a, e2), arc length (deg) from a to b."""
    n = np.cross(a, b)
    n /= np.linalg.norm(n)
    e1 = a / np.linalg.norm(a)
    e2 = np.cross(n, e1)
    arc = np.degrees(np.arctan2(b @ e2, b @ e1))
    return n, e1, e2, arc


def radiant_test(sky, r, tol):
    """One meteor (J2000 track sky[0..N-1]) and the radiant r:
        off  = angle between r and the meteor's great circle                  (must be <= tol)
        r_p  = r projected on the circle; the meteor arc must not contain r_p (the radiant is behind the meteor)
        ext  = angle along the circle from the meteor's nearer end to r_p     (length of the backward extension)"""
    n, e1, e2, arc = circle_frame(np.asarray(sky[0]), np.asarray(sky[-1]))
    off = float(np.degrees(np.arcsin(abs(np.clip(n @ r, -1, 1)))))
    ang = float(np.degrees(np.arctan2(r @ e2, r @ e1))) % 360.0
    inside = 0.0 <= ang <= arc
    ext = 0.0 if inside else float(min(360.0 - ang, ang - arc))
    return dict(ok=bool(off <= tol and not inside), off=off, inside=bool(inside), ext=ext)


def possible(sky, t, tol=None):
    """Codes of the showers this meteor can belong to, the best fit (smallest off / tol) first.
    tol: a tolerance for every shower instead of its own."""
    out = []
    for c, s in SHOWERS.items():
        if active(c, t):
            x = radiant_test(sky, radiant(c, t), tol or s["tol"])
            if x["ok"]:
                out.append((x["off"] / (tol or s["tol"]), c))
    return [c for _, c in sorted(out)]
