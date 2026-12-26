"""Live view of the meteor layer (step 6b).

The build (compose_job.layer) places every meteor marked M or U once and keeps each one on its own, so the page can
choose the meteors, weigh the three parts and set the display without a new build.  Only the glow sizes need one.

    layer = sum over the chosen meteors m of  g_m (w_T T_m + sat(w_C C_m + w_H H_m, s))  light per base pixel
    g_m = 1, or with the slider "Uniform brightness" the factor of even_gain, which makes the meteors alike
    With a white balance (colour.py) every meteor's parts are first multiplied by its 3 x 3 colour matrix
    sat(c, s) = max(Y + s (c - Y), 0.05 Y),  Y = 0.3 c_r + 0.5 c_g + 0.2 c_b          glow saturation s, 1 = approved
    shown = gain * 0.5 * (layer / p_ref)^gamma, clipped to [0, 1]                     (compose_job.render_out)
    preview = 1 - (1 - base)(1 - shown)                                               Screen blend

Files in RUN/compose (the full layer, step 6c) and in RUN/compose/quick (the quick test, step 6b), written by one
build and named by its id (a build never overwrites files the page has open):
    layer.json                          meteors[i].view = {"scale": [s_T, s_C, s_H], "L1": [off, x0, y0, x1, y1], ...}
    layer_<id>_blocks_L<L>.f16          float16; for each placed meteor its 3 parts x (h, w, 3), divided by the
                                        part's maximum s_p (so the values are in [0, 1], where float16 keeps
                                        3 significant digits)
    RUN/compose/viewbase_<key>_L<L>.npy the base, uint8 RGB, reduced L times; key from the base file's path, size and
                                        time, shared by both layers (builds before 2026-12-20 15:00 kept their own
                                        copy, layer_<id>_base_L<L>.npy)
Level L: one stored pixel is the mean of L x L base pixels, on the grid x = L i, y = L j.  A mean (not a sum) keeps
the light per base pixel, so the same display mapping applies at every level; levels above 1 are approximate,
because the mapping is not linear (the mean of a power is not the power of the mean).
"""
import json
import os
import shutil
import threading
import time
from collections import OrderedDict, deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

import colour as CO
from fileput import put
from skygeom import LUM

PARTS = ("trail", "core", "halo")
OVERVIEW_PX = 3000          # the coarsest level is the first power of 2 that makes the base at most this wide
MAX_REGION_PX = 16_000_000  # largest region (stored pixels of one level) one view request may ask for


def levels_for(W):
    """Levels 1, 2, 4, ..., F with W / F <= OVERVIEW_PX."""
    out = [1]
    while W / out[-1] > OVERVIEW_PX:
        out.append(out[-1] * 2)
    return out


def files(out, bid):
    return lambda kind, L: Path(out) / f"layer_{bid}_{kind}_L{L}.{'f16' if kind == 'blocks' else 'npy'}"


def new_build_id():
    """Name of a build's files.  With milliseconds: two quick tests may finish within one second."""
    t = time.time()
    return time.strftime("%Y%m%d_%H%M%S", time.localtime(t)) + f"{int(t * 1000) % 1000:03d}"


def pack(bx0, by0, blks, levels, n=64):
    """A meteor's parts (trail, core glow, halo glow, each (h, w, 3) float32 in base pixels) as they are stored:
    (scales, {level: (x0, y0, float16 block)}).  Made in the workers: the packed form is smaller.
    A block at level L holds the means over the L x L squares of the level's grid (pixels outside the meteor's box count as 0).
    Before 1.2 every level was made from the whole box; now in bands of n rows, each only as wide as its light (the trail and its core
    glow fill a small share of the box; the rest is 0 in every level).  The L x L pixels of a square are added in the order of the rows,
    as numpy's mean over a block (3, y, L, x, L, 3) adds them, so the result is the same to the last bit."""
    sc = [m if m > 0 else 1.0 for m in (float(b.max()) for b in blks)]
    h, w = blks[0].shape[:2]
    out = {}
    for L in levels:
        x0, y0 = int(bx0) // L, int(by0) // L
        out[L] = (x0, y0, np.zeros((3, -(-(int(by0) + h) // L) - y0, -(-(int(bx0) + w) // L) - x0, 3), np.float16))
    F = levels[-1]
    n, dy, dx = max(n, F), int(by0) % F, int(bx0) % F
    for k, (b, m) in enumerate(zip(blks, sc)):
        for g in range(0, dy + h, n):                    # rows g ... g + n of the coarsest level's grid, which begins dy rows before the box
            y, e = max(g - dy, 0), min(g + n - dy, h)
            lit = np.flatnonzero(b[y:e].max(0).max(1))
            if not len(lit):
                continue
            c, d = (lit[0] + dx) // F * F, -(-(lit[-1] + 1 + dx) // F) * F
            x, z = max(c - dx, 0), min(d - dx, w)
            t = b[y:e, x:z] / np.float32(m)
            out[1][2][k, y:e, x:z] = t
            if F == 1:
                continue
            p = np.zeros((3, -(-(e + dy - g) // F) * F, d - c), np.float32)
            p[:, y + dy - g:e + dy - g, x + dx - c:z + dx - c] = np.moveaxis(t, -1, 0)
            for L in levels[1:]:
                s = p[:, ::L, ::L].copy()
                for q in range(1, L * L):
                    s += p[:, q // L::L, q % L::L]
                s /= L * L
                x0, y0, o = out[L]
                r, v = (int(by0) - dy + g) // L - y0, (int(bx0) - dx + c) // L - x0      # place of s in the block; it may begin before the block
                o = o[k, max(r, 0):r + s.shape[1], max(v, 0):v + s.shape[2]]
                o[...] = np.moveaxis(s[:, max(-r, 0):, max(-v, 0):][:, :o.shape[0], :o.shape[1]], 0, -1)
    return sc, out


class BlockWriter:
    """Used by the build: appends each placed meteor's parts to one file per level.  The worker processes may also write their blocks
    themselves (write_blocks); then the main process only opens the files here and gives them their names at the end."""

    def __init__(self, out, bid, levels):
        self.name = files(out, bid)
        self.levels = levels
        self.fh = {L: open(str(self.name("blocks", L)) + ".part", "wb") for L in levels}
        self.n = {L: 0 for L in levels}                      # float16 values written so far

    def add(self, packed):
        """packed: from pack().  Returns the meteor's entry of layer.json (where its blocks are)."""
        sc, blocks = packed
        view = dict(scale=sc)
        for L in self.levels:
            x0, y0, a = blocks[L]
            self.fh[L].write(a.tobytes())
            view[f"L{L}"] = [self.n[L], x0, y0, x0 + a.shape[2], y0 + a.shape[1]]
            self.n[L] += a.size
        return view

    def close(self):
        for L, fh in self.fh.items():
            fh.close()
            put(str(self.name("blocks", L)) + ".part", self.name("blocks", L))


def write_blocks(out, bid, packed, room):
    """BlockWriter.add in a worker process: the blocks go straight to the build's files, not through the main process, which would
    have to receive and write some GB alone.  room: shared counters, float16 values given away so far in the file of each level."""
    sc, blocks = packed
    with room.get_lock():                                    # this meteor's place in every file
        at = room[:len(blocks)]
        for k, L in enumerate(blocks):
            room[k] = at[k] + blocks[L][2].size
    view, name = dict(scale=sc), files(out, bid)
    for off, (L, (x0, y0, a)) in zip(at, blocks.items()):
        with open(str(name("blocks", L)) + ".part", "r+b") as fh:
            fh.seek(2 * off)
            fh.write(a)
        view[f"L{L}"] = [off, x0, y0, x0 + a.shape[2], y0 + a.shape[1]]
    return view


def base_file(cdir, key, L):
    return Path(cdir) / f"viewbase_{key}_L{L}.npy"


def ensure_base_levels(cdir, key, base_path, levels, log=None):
    """The base as uint8 RGB at every level (the preview is 8-bit; the exported layer does not use the base).
    Made once per base file and shared by the full layer and the quick test.  The picture is read and reduced in small pieces by
    several threads (before: all of it at once as float32, 5 GB and more for a panorama); the numbers are the same."""
    if all(base_file(cdir, key, L).exists() for L in levels):
        return
    import basemap as B
    img = B.BaseFile(base_path)
    H, W = img.shape[:2]
    if not img.whole and img.a.ndim == 3 and img.a.shape[-1] > 3:                       # 32-bit numbers with alpha: the brightest colour counts, not alpha
        top = max(float(img.a[y:y + 1024, :, :3].max()) for y in range(0, H, 1024))
        img.top = np.float32(top) if top > 1.5 else 1
    part = {L: base_file(cdir, key, L).with_suffix(".part.npy") for L in levels}
    maps = {L: np.lib.format.open_memmap(part[L], "w+", np.uint8, (H // L, W // L, 3)) for L in levels}

    def piece(y, x):
        a = img.block(y, min(y + h, H), x, min(x + w, W))
        np.clip(a, 0, 1, out=a)
        for L in levels:
            if L > 1:                                        # the mean of 2 x 2 pixels of the level before, rounded as numpy's mean
                a = a[:a.shape[0] // 2 * 2, :a.shape[1] // 2 * 2]
                s = a[0::2, 0::2] + a[0::2, 1::2]
                if a.strides[2] > a.strides[1]:              # a TIFF that keeps its three colours one after the other
                    s += a[1::2, 0::2] + a[1::2, 1::2]
                else:
                    s += a[1::2, 0::2]
                    s += a[1::2, 1::2]
                a = s / 4
            maps[L][y // L:y // L + a.shape[0], x // L:x // L + a.shape[1]] = (a * 255 + 0.5).astype(np.uint8)
    h, w = max(64, levels[-1]), max(1024, levels[-1])        # multiples of every level
    with ThreadPoolExecutor(min(8, os.cpu_count() or 1)) as ex:
        list(ex.map(piece, *zip(*((y, x) for y in range(0, H, h) for x in range(0, W, w)))))
    maps.clear()                                             # closes the files
    for L in levels:
        put(part[L], base_file(cdir, key, L))
    if log:
        log(f"  reduced copies of the base written (viewbase_{key}_L*.npy)")


def cleanup(out, keep_bid, log=None, keep_base=None):
    """Remove the files of older builds (and of the older single-sum format) in `out`; with keep_base (a set of base
    keys), also the reduced bases of other base pictures.  A file the page still has open is left for the next
    build (Windows does not delete an open mapped file)."""
    out = Path(out)
    old = list(out.glob("layer_*_blocks_L*.f16*")) + list(out.glob("layer_*_base_L*.npy")) + \
        [out / n for n in ("layer_full.npz", "layer_small.npz", "layer_only_preview.jpg", "layer_preview_live.jpg")]
    old = [p for p in old if f"layer_{keep_bid}_" not in p.name]
    if keep_base is not None:
        old += [p for p in out.glob("viewbase_*_L*.npy") if not any(f"viewbase_{k}_" in p.name for k in keep_base)]
    for p in old:
        if p.exists():
            try:
                p.unlink()
            except OSError as e:
                if log:
                    log(f"  (left for later, still open: {p.name}: {e.__class__.__name__})")


def render_out(layer, gain, gamma, p_ref):
    """As compose_job.render_out: out = gain * 0.5 * (layer / p_ref)^gamma, clipped to [0, 1] (float32, a new array)."""
    if abs(gamma - 1) > 1e-9:
        x = np.maximum(layer, 0) * np.float32(1 / max(p_ref, 1e-30))
        np.power(x, np.float32(gamma), out=x)
        x *= np.float32(gain * 0.5)
    else:
        x = np.maximum(layer, 0) * np.float32(gain * 0.5 / max(p_ref, 1e-30))
    return np.minimum(x, 1, out=x)


def screen(b, m):
    return 1 - (1 - b) * (1 - m)


def saturate(c, s):
    """Colour saturation of light c (..., 3) about its own grey: max(Y + s (c - Y), 0.05 Y), Y = c . LUM, the formula of the
    approved glow (overlay_soft.saturate).  s = 0: grey, 1: unchanged, above 1: stronger colour.  The brightness Y stays the
    same, except where a colour channel would fall below 0.05 Y and stops there.  The stored glows already carry the
    approved saturation 1.4 (meteorstate.GLOW), so s is a factor on it: the glow gets 1.4 s."""
    y = np.repeat(np.ravel(c @ LUM), 3).reshape(c.shape)     # Y for each colour: whole arrays of one shape are several times quicker than (..., 1)
    out = c - y
    out *= np.float32(s)
    out += y
    y *= np.float32(0.05)
    return np.maximum(out, y, out=out)


EVEN_SNR = (0.7, 1.3)                                    # signal / noise of a trail: not raised below the first, fully raised above the second
EVEN_MAX = 10.0                                          # no meteor is raised more than this


def even_gain(peak, ref, snr, even):
    """Factor on a whole meteor (trail and glows together) that brings its trail's peak towards `ref`, the median meteor's:
        g = (ref / peak)^even                                even = 0: 1, natural; even = 1: every trail peaks at ref
    The rule of the glowing stars in the Photoshop add-in, shown ~ (own light)^gamma, with gamma = 1 - even.  A bright meteor gets darker, a
    faint one brighter.  A faint one is raised only as far as its photo allows, g -> 1 + a (g - 1) with a = 0 ... 1 between the two values
    of EVEN_SNR: a trail weaker than the noise is a row of spots, and raising it shows only the spots (measured: docs/version_1_3.md).
    snr: mean light within 2 px of the path / noise of one pixel, both of the RAW photo (compose_job.extract_streak); None: not known."""
    g = min((ref / max(peak, 1e-30)) ** min(max(even, 0.0), 1.0), EVEN_MAX)
    if g <= 1 or snr is None:
        return g
    a = (snr - EVEN_SNR[0]) / (EVEN_SNR[1] - EVEN_SNR[0]) if snr == snr else 0.0          # (nan: no light was measured)
    return 1 + min(max(a, 0.0), 1.0) * (g - 1)


def lit(acc):
    """The numbers of the pixels of acc (h, w, 3) that are not zero; most of a layer is dark."""
    return np.flatnonzero((acc[..., 0] != 0) | (acc[..., 1] != 0) | (acc[..., 2] != 0))


_THREADS = []


def threads():
    """The threads that share the work on one picture of the page."""
    if not _THREADS:
        _THREADS.append(ThreadPoolExecutor(min(8, os.cpu_count() or 1)))
    return _THREADS[0]


def bands(h, least=64):
    """[0, h) cut into one part per thread, none lower than `least` rows (more parts were not quicker: many small meteors keep Python busy)."""
    n = max(1, min(h // least, 8, os.cpu_count() or 1))
    e = [h * i // n for i in range(n + 1)]
    return list(zip(e[:-1], e[1:]))


BACKGROUNDS = ("black", "transparent")                   # of the exported layer


class LayerView:
    """One build of the layer, opened for the page (or for the export)."""

    def __init__(self, run, pick=None, sub=""):
        self.cdir = Path(run) / "compose"
        self.out = self.cdir / sub if sub else self.cdir
        self.fixed = bool(sub)                         # the quick test: its meteors are fixed, no filter
        j = json.loads((self.out / "layer.json").read_text(encoding="utf-8"))
        v = j.get("view")
        if not v:
            raise ValueError("this layer was built by an older version of the app: build it again")
        self.made, self.bid = j["made"], v["id"]
        self.W, self.H = v["size"]
        self.levels = list(v["levels"])
        self.F = self.levels[-1]
        self.p_ref = float(j["summary"]["p_ref"])
        self.sizes = dict(core=j["summary"].get("core_size", 1.0), halo=j["summary"].get("halo_size", 1.0))
        self.rows = {m["uid"]: m for m in j["meteors"] if m.get("placed") and m.get("view")}
        name = files(self.out, self.bid)
        self.data = {L: np.memmap(name("blocks", L), np.float16, "r") if name("blocks", L).stat().st_size
                     else np.zeros(0, np.float16) for L in self.levels[:-1]}
        self.data[self.F] = np.fromfile(name("blocks", self.F), np.float16)          # the overview: in memory
        bname = (lambda L: base_file(self.cdir, v["base_key"], L)) if v.get("base_key") else (lambda L: name("base", L))
        if not all(bname(L).exists() for L in self.levels):
            raise ValueError("the reduced copies of the base are missing: build again")
        self.base = {L: np.load(bname(L), mmap_mode="r") for L in self.levels[:-1]}
        self.base[self.F] = np.load(bname(self.F))
        self._pick = pick
        self._sel = (None, None)
        self._gains = (0.0, {})                         # the last uniform setting and its factor for every meteor
        self._colours = (None, {})                      # the last white balance (and saturation) and its matrices for every meteor
        self._lock = threading.Lock()
        self._cache = OrderedDict()                     # (filters, weights, level, box) -> linear layer, only its pixels with light
        self._cache_bytes = 0

    # ---- which meteors
    def select(self):
        p = self.cdir / "select.json"
        mt = p.stat().st_mtime
        if self._sel[0] != mt:
            self._sel = (mt, json.loads(p.read_text(encoding="utf-8")))
        return self._sel[1]

    def picks(self, spec):
        """The page's filter (compose_job.pick), among the placed meteors; a duplicate group shows its longest placed view.
        The quick test: all its placed meteors, brightest first (the filter was applied when it was built)."""
        if self.fixed:
            rows = {r["uid"]: r for r in self.select()["meteors"]}
            return [rows[u] for u in self.rows if u in rows]
        pick = self._pick
        if pick is None:
            from compose_job import pick
        return pick(self.select(), spec=spec, among=set(self.rows))

    def gains(self, even):
        """{uid: even_gain} of the placed meteors; empty for even = 0.  It needs no new build: the trail's peak is in layer.json, the
        signal to noise in measure.json."""
        if even == self._gains[0]:
            return self._gains[1]
        snr = {}
        try:
            for fr in json.loads((self.cdir / "measure.json").read_text(encoding="utf-8"))["frames"]:
                for m in fr.get("meteors") or []:
                    if m.get("cut_file"):                                                 # cut_<uid>.npz
                        snr[m["cut_file"][4:-4]] = (m.get("extraction") or {}).get("snr_mean")
        except (OSError, ValueError):                                                    # it is being written: only the limit EVEN_MAX acts
            pass
        from compose_job import P_REF_KAPPA
        ref = self.p_ref / P_REF_KAPPA                                                   # the median meteor's trail peak
        g = {u: even_gain(m["peak_trail"], ref, snr.get(u), even) for u, m in self.rows.items()} if even > 0 else {}
        self._gains = (even, g)
        return g

    def colours(self, colour, sat):
        """{uid: (matrix of the trail, matrix of the glows), float32, transposed}; empty when the white balance changes nothing."""
        s = CO.setting(colour)
        if CO.neutral(s):
            return {}
        key = json.dumps([s, float(sat)])
        if key == self._colours[0]:
            return self._colours[1]
        from compose_job import body_of
        from meteorstate import GLOW
        day = CO.known(self.cdir) if s["match"] else {}
        if s["match"] and any(m["file"] not in day for m in self.rows.values()):
            raise ValueError("the white balance of the photos has not been read yet: run the step colours first")
        out = {}
        for u, m in self.rows.items():
            A = CO.matrix(s, body_of(m["file"]), day.get(m["file"]))
            out[u] = A.T.astype(np.float32), CO.glow_matrix(A, sat, GLOW["saturation"]).T.astype(np.float32)
        self._colours = (key, out)
        return out

    # ---- the linear layer of a region
    def size(self, L):
        return self.base[L].shape[1], self.base[L].shape[0]

    def region(self, uids, wts, L, x0, y0, x1, y1, sat=1.0, even=0.0, colour=None):
        """Light per base pixel of the meteors `uids` in [x0, x1) x [y0, y1) of level L, float32 (h, w, 3).
        wts: strengths of trail, core glow and halo glow; sat: colour saturation of the two glows (not of the trail); even: how much
        the meteors are made alike in brightness (even_gain); colour: the white balance (colour.setting)."""
        gains, colours = self.gains(even), self.colours(colour, sat)
        acc = np.zeros((y1 - y0, x1 - x0, 3), np.float32)
        w = np.asarray(wts, np.float32)
        d = self.data[L]
        for u in uids:
            v = self.rows[u]["view"]
            off, bx0, by0, bx1, by1 = v[f"L{L}"]
            ix0, iy0, ix1, iy1 = max(bx0, x0), max(by0, y0), min(bx1, x1), min(by1, y1)
            if ix0 >= ix1 or iy0 >= iy1:
                continue
            h, wd = by1 - by0, bx1 - bx0
            k = w * np.asarray(v["scale"], np.float32)
            if gains:
                k = k * np.float32(gains[u])
            blk = np.asarray(d[off:off + 9 * h * wd].reshape(3, h, wd, 3)[:, iy0 - by0:iy1 - by0, ix0 - bx0:ix1 - bx0], np.float32)
            if colours:
                T, Gl = colours[u]
                g = np.tensordot(k[1:], blk[1:], 1) @ Gl
                add = np.maximum(k[0] * blk[0] @ T, 0) + np.maximum(g, np.float32(0.05) * (g @ LUM.astype(np.float32))[..., None])      # the floor of saturate
            elif sat == 1:
                add = np.tensordot(k, blk, 1)                                           # sum over p of k_p blk_p
            else:
                add = k[0] * blk[0] + saturate(np.tensordot(k[1:], blk[1:], 1), sat)
            acc[iy0 - y0:iy1 - y0, ix0 - x0:ix1 - x0] += add
        return acc

    def _layer(self, spec, wts, L, box, sat=1.0, even=0.0, colour=None):
        key = (json.dumps(spec, sort_keys=True), tuple(float(x) for x in wts), float(sat), float(even), json.dumps(CO.setting(colour)), L, box)
        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
                return self._cache[key]
        picks = self.picks(spec)
        uids = [r["uid"] for r in picks]
        x0, y0, x1, y1 = box
        self.gains(even), self.colours(colour, sat)      # once, before the threads ask for them

        def rows(a, b):
            """The pixels with light of the rows [a, b) of the box: (a, b, their numbers in these rows, their light)."""
            acc = self.region(uids, wts, L, x0, y0 + a, x1, y0 + b, sat, even, colour)
            k = lit(acc)
            return a, b, k, acc.reshape(-1, 3)[k]
        parts = list(threads().map(rows, *zip(*bands(y1 - y0))))
        size = sum(k.nbytes + v.nbytes for _, _, k, v in parts)
        res = (parts, len(picks), size)
        with self._lock:
            self._cache_bytes += size - self._cache.pop(key, (0, 0, 0))[2]                 # (two requests may have made the same one)
            self._cache[key] = res
            while self._cache_bytes > 400e6 and len(self._cache) > 1:
                self._cache_bytes -= self._cache.popitem(last=False)[1][2]
        return res

    def image(self, spec, wts, gain, gamma, L=None, box=None, mode="screen", sat=1.0, even=0.0, colour=None):
        """The preview of a region of level L (default: the whole base at the coarsest level) as uint8 RGB.
        Returns (image, box, number of meteors shown, milliseconds)."""
        t0 = time.perf_counter()
        L = self.F if L is None else int(L)
        if L not in self.levels:
            raise ValueError(f"level {L} not stored (levels {self.levels})")
        Wl, Hl = self.size(L)
        x0, y0, x1, y1 = box or (0, 0, Wl, Hl)
        x0, y0 = max(0, int(x0)), max(0, int(y0))
        x1, y1 = min(Wl, int(x1)), min(Hl, int(y1))
        if x1 <= x0 or y1 <= y0:
            raise ValueError("empty region")
        if (x1 - x0) * (y1 - y0) > MAX_REGION_PX:
            raise ValueError("region too large for this level")
        parts, n, _ = self._layer(spec, wts, L, (x0, y0, x1, y1), sat, even, colour)
        img = np.empty((y1 - y0, x1 - x0, 3), np.uint8)

        def draw(part):
            """A pixel without light shows the base as it is, so only the others are calculated."""
            r0, r1, k, v = part
            out = img[r0:r1].reshape(-1, 3)
            if mode == "layer":
                out[:] = 0
            else:
                img[r0:r1] = self.base[L][y0 + r0:y0 + r1, x0:x1]
            lay = render_out(v, gain, gamma, self.p_ref)                  # a new array: the cached light is unchanged
            lay *= 255
            if mode != "layer":                 # Screen, in 0-255 units: out = b + m (255 - b) / 255
                b = out[k].astype(np.float32)
                lay *= (255 - b) / 255
                lay += b
            lay += 0.5
            out[k] = lay.astype(np.uint8)
        list(threads().map(draw, parts))
        return img, (x0, y0, x1, y1), n, (time.perf_counter() - t0) * 1000

    def jpeg(self, *args, quality=90, **kw):
        import io
        from PIL import Image
        img, box, n, ms = self.image(*args, **kw)
        bio = io.BytesIO()
        Image.fromarray(img).save(bio, "JPEG", quality=quality, subsampling=0 if quality >= 92 else 2)
        return bio.getvalue(), box, n, ms

    # ---- the 16-bit layer for the user's editor
    def export(self, spec, wts, gain, gamma, path, log=None, background="black", sat=1.0, even=0.0, colour=None):
        """The full-size layer m of the chosen meteors, uint16 TIFF (zlib), built, compressed and written in bands of rows by several
        threads.  Before, the whole layer (3-4 GB for a panorama) was built in memory first; the file is the same to the last byte.
        background "black": RGB = m.  "transparent": the same RGB = m and a fourth channel, the opacity
        alpha = max(m_r, m_g, m_b), marked as associated alpha (the RGB is already multiplied by it; Photoshop reads
        this as transparency).  It is the smallest opacity that can carry m (colour m / alpha <= 1).  In Screen mode
        both files give b + m (1 - b); in Normal mode the transparent one gives m + (1 - alpha) b.
        Writes next to it a JSON list of the meteors and settings used.  Returns the number of meteors."""
        import tifffile
        if background not in BACKGROUNDS:
            raise ValueError(f"background must be one of {', '.join(BACKGROUNDS)}")
        clear = background == "transparent"
        picks = self.picks(spec)
        uids = [r["uid"] for r in picks]
        self.gains(even), self.colours(colour, sat)
        n = 4 if clear else 3
        strip = min(max(262144 // (2 * n * self.W), 1), self.H)         # rows per strip of the TIFF: tifffile's own choice
        band = strip * -(-64 // strip)
        zlib = tifffile.TIFF.COMPRESSORS[8]                             # the compressor that tifffile uses for "zlib"
        dark = {h: zlib(np.zeros((h, self.W, n), np.uint16)) for h in {strip, self.H % strip or strip}}

        def rows(y0):
            """The compressed strips of the rows [y0, y0 + band)."""
            y1 = min(self.H, y0 + band)
            box = [b for b in (self.rows[u]["view"]["L1"][1:] for u in uids) if b[1] < y1 and b[3] > y0]
            strips = [(y, min(y + strip, y1)) for y in range(y0, y1, strip)]
            if not box:
                return [dark[b - a] for a, b in strips]
            x0, x1 = max(min(b[0] for b in box), 0), min(max(b[2] for b in box), self.W)
            acc = self.region(uids, wts, 1, x0, y0, x1, y1, sat, even, colour)
            k = lit(acc)
            v = (render_out(acc.reshape(-1, 3)[k], gain, gamma, self.p_ref) * 65535 + 0.5).astype(np.uint16)
            if clear:
                v = np.c_[v, np.maximum(np.maximum(v[:, 0], v[:, 1]), v[:, 2])]
            part, out = np.zeros((acc.shape[0] * acc.shape[1], n), np.uint16), np.zeros((y1 - y0, self.W, n), np.uint16)
            part[k] = v
            out[:, x0:x1] = part.reshape(y1 - y0, x1 - x0, n)
            return [zlib(out[a - y0:b - y0]) for a, b in strips]

        def strips():
            """All strips from the top to the bottom, made by several threads; at most two bands per thread wait to be written."""
            nt = min(8, os.cpu_count() or 1)
            with ThreadPoolExecutor(nt) as ex:
                todo, wait = iter(range(0, self.H, band)), deque()
                for y0 in todo:
                    wait.append((y0, ex.submit(rows, y0)))
                    if len(wait) == 2 * nt:
                        break
                while wait:
                    y0, f = wait.popleft()
                    yield from f.result()
                    y1 = min(y0 + band, self.H)
                    if log and y1 < self.H and y0 // 1024 != y1 // 1024:
                        log(f"PROGRESS {y1}/{self.H} rows")
                    y0 = next(todo, None)
                    if y0 is not None:
                        wait.append((y0, ex.submit(rows, y0)))
        for p in Path(path).parent.glob("*.tif.part"):                  # left by an export that was stopped
            p.unlink(missing_ok=True)
        tmp = Path(str(path) + ".part")                                 # an export that is stopped leaves the older file as it was
        try:
            tifffile.imwrite(tmp, strips(), shape=(self.H, self.W, n), dtype=np.uint16, photometric="rgb", compression="zlib", rowsperstrip=strip,
                             **(dict(extrasamples=["assocalpha"]) if clear else {}))
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        if log:
            log(f"PROGRESS {self.H}/{self.H} rows")
        try:
            put(tmp, path)
        except PermissionError:                                         # open in another program: into the open file, as before 1.2, if that program allows it
            try:
                shutil.copyfile(tmp, path)
            except PermissionError:
                raise SystemExit(f"{Path(path).name} is open in another program: close it there and export again (the new layer is kept as {tmp.name})")
            tmp.unlink(missing_ok=True)
        info = dict(made=time.strftime("%Y-%m-%d %H:%M:%S"), layer_built=self.made, tiff=Path(path).name, background=background,
                    filters=spec, strengths=dict(zip(PARTS, (float(x) for x in wts))), glow_saturation=float(sat), uniform=float(even), white_balance=CO.setting(colour), glow_sizes=self.sizes, gain=gain, gamma=gamma,
                    p_ref=self.p_ref, size=[self.W, self.H], meteors=len(uids),
                    list=[dict(uid=r["uid"], file=r["file"], ids=r["ids"], time=r["time"], geminid=r["geminid"], showers=r.get("showers"),
                               arc_deg=r["arc_deg"], body=r.get("body"), **(dict(factor=round(self.gains(even)[r["uid"]], 3)) if even else {})) for r in picks])
        Path(path).with_suffix(".json").write_text(json.dumps(info, indent=1), encoding="utf-8")
        return len(uids)
