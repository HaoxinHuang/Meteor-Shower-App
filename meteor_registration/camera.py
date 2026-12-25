"""Camera model: pixel <-> unit direction on the sphere.

Camera frame: X right, Y down (same sense as the pixel axes), Z along the
optical axis.  theta = angle from the optical axis (rad), r = distance from the
principal point (px).

    r(theta) = 2 f sin(theta/2) * (1 + k1 s^2 + k2 s^4 + k3 s^6),  s = sin(theta/2)

The first factor is the equisolid-angle fisheye, the k's are small corrections.
Two decentring terms (p1, p2) describe a lens that is not exactly coaxial with
the sensor.
"""
import numpy as np

NAMES = ("f", "cx", "cy", "k1", "k2", "k3", "p1", "p2")


class Camera:
    def __init__(self, f, cx, cy, k1=0.0, k2=0.0, k3=0.0, p1=0.0, p2=0.0):
        self.p = np.array([f, cx, cy, k1, k2, k3, p1, p2], float)

    @classmethod
    def from_vector(cls, v):
        return cls(*v)

    # s = sin(theta/2);  rho(s) = r / f
    def _rho(self, s):
        k1, k2, k3 = self.p[3:6]
        u = s * s
        return 2 * s * (1 + u * (k1 + u * (k2 + u * k3)))

    def _drho(self, s):
        k1, k2, k3 = self.p[3:6]
        u = s * s
        return 2 * (1 + u * (3 * k1 + u * (5 * k2 + u * 7 * k3)))

    def project(self, d):
        """Unit directions (N, 3) -> pixels (N, 2)."""
        f, cx, cy = self.p[:3]
        p1, p2 = self.p[6:8]
        s = np.sqrt(np.clip((1 - d[..., 2]) / 2, 0, 1))
        h = np.maximum(np.hypot(d[..., 0], d[..., 1]), 1e-12)
        rho = self._rho(s)
        x, y = rho * d[..., 0] / h, rho * d[..., 1] / h
        r2 = x * x + y * y
        dx = 2 * p1 * x * y + p2 * (r2 + 2 * x * x)
        dy = p1 * (r2 + 2 * y * y) + 2 * p2 * x * y
        return np.stack([cx + f * (x + dx), cy + f * (y + dy)], -1)

    def unproject(self, p):
        """Pixels (N, 2) -> unit directions (N, 3). Newton inversion of r(theta)."""
        f, cx, cy = self.p[:3]
        p1, p2 = self.p[6:8]
        X, Y = (p[..., 0] - cx) / f, (p[..., 1] - cy) / f
        x, y = X, Y
        for _ in range(4):                       # decentring is tiny: fixed point
            r2 = x * x + y * y
            x, y = (X - 2 * p1 * x * y - p2 * (r2 + 2 * x * x),
                    Y - p1 * (r2 + 2 * y * y) - 2 * p2 * x * y)
        rho = np.hypot(x, y)
        s = rho / 2
        for _ in range(8):
            s = np.clip(s - (self._rho(s) - rho) / self._drho(s), 0, 1)
        c = np.sqrt(1 - s * s)
        h = np.maximum(rho, 1e-12)
        st = 2 * s * c                           # sin(theta)
        return np.stack([st * x / h, st * y / h, 1 - 2 * s * s], -1)

    def scale_at(self, theta):
        """Radial and tangential image scale (px per rad) at angle theta."""
        s, c = np.sin(theta / 2), np.cos(theta / 2)
        f = self.p[0]
        return f * self._drho(s) * c / 2, f * self._rho(s) / np.maximum(np.sin(theta), 1e-9)


def rotvec_to_matrix(w):
    """Rodrigues formula: rotation vector (rad) -> 3 x 3 rotation matrix."""
    a = np.linalg.norm(w)
    if a < 1e-15:
        return np.eye(3)
    k = np.asarray(w) / a
    K = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
    return np.eye(3) + np.sin(a) * K + (1 - np.cos(a)) * K @ K


def kabsch(P, Q):
    """Best rotations R with P = R Q for a batch of point sets (m, n, 3)."""
    U, _, Vt = np.linalg.svd(np.einsum("mki,mkj->mij", P, Q))
    U = U.copy()
    U[:, :, 2] *= np.linalg.det(U @ Vt)[:, None]
    return U @ Vt
