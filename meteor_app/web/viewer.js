// Pan-and-zoom viewer of the meteor layer on the base (stage 6b).
//
// The server keeps the layer at levels L = 1, 2, 4, ..., F: one stored pixel is the mean of L x L photo pixels.
// The viewer always shows the coarsest level F (the overview, the whole picture) and, when that is enlarged on screen,
// a detail of the visible part at the finest level that is not finer than needed:
//     L = the largest stored level with L <= 1 / z          z = screen pixels per photo pixel (device pixels)
// Level 1 is exact; above 1 the picture is approximate (the display mapping is applied to the mean).
//
//   new LayerViewer(canvas, {url: (level, [x0, y0, x1, y1]) => '...', onInfo: text => ...})
//   viewer.setLayer({W, H, levels, key})  a new build (or another results folder): fit the whole picture if the size
//                                     changed; a new key (another layer) drops the pictures of the old one
//   viewer.refresh()                  the settings changed: load the picture on screen again (the detail, then the overview below it)
//   viewer.live()                     the same while a slider moves: when a picture is still on its way, once more after it
//   viewer.paused = true              load nothing (while the layer is being built its files are replaced)
class LayerViewer {
  constructor(canvas, opts) {
    this.cv = canvas; this.ctx = canvas.getContext('2d'); this.o = opts;
    this.W = 0; this.H = 0; this.levels = [1]; this.F = 1;
    this.z = 1; this.cx = 0; this.cy = 0;            // zoom (device px per photo px) and the photo point at the centre
    this.ov = null; this.det = null;                  // {bmp, L, box (level px), ver}
    this.ver = 0; this.fitted = false; this.pending = null; this.detTimer = null; this.lastMs = '';
    this.key = null; this.paused = false;
    this._resize = new ResizeObserver(() => this.resize()); this._resize.observe(canvas.parentElement);
    this._events();
  }
  get dpr() { return window.devicePixelRatio || 1; }

  setLayer(info) {
    const same = this.W === info.W && this.H === info.H;
    this.W = info.W; this.H = info.H; this.levels = info.levels.slice().sort((a, b) => a - b); this.F = this.levels[this.levels.length - 1];
    if (!same || info.key !== this.key) for (const k in this.pending || {}) { this.pending[k].ctl.abort(); delete this.pending[k]; }   // pictures of the old layer
    if (!same) { this.fitted = false; this.ov = null; this.det = null; }
    if (info.key !== this.key) { this.ov = null; this.det = null; this.key = info.key; }
    this.resize(); this.refresh();
  }
  resize() {
    const r = this.cv.parentElement.getBoundingClientRect();
    const w = Math.max(1, Math.round(r.width * this.dpr)), h = Math.max(1, Math.round(r.height * this.dpr));
    if (this.cv.width !== w || this.cv.height !== h) { this.cv.width = w; this.cv.height = h; }
    if (!this.fitted && this.W && r.width > 10) { this.fit(); this.fitted = true; }
    this.draw(); this._wantDetail();
  }
  fitZoom() { return Math.min(this.cv.width / this.W, this.cv.height / this.H) * 0.98; }
  fit() { if (!this.W) return; this.z = this.fitZoom(); this.cx = this.W / 2; this.cy = this.H / 2; this.draw(); this._wantDetail(); }
  zoomTo(z, px, py) {                  // keep the photo point under the device pixel (px, py) in place
    if (!this.W) return;
    z = Math.min(32, Math.max(this.fitZoom() / 2, z));
    if (px === undefined) { px = this.cv.width / 2; py = this.cv.height / 2; }
    const bx = this.cx + (px - this.cv.width / 2) / this.z, by = this.cy + (py - this.cv.height / 2) / this.z;
    this.z = z; this.cx = bx - (px - this.cv.width / 2) / z; this.cy = by - (py - this.cv.height / 2) / z;
    this.draw(); this._wantDetail();
  }
  showBox(x0, y0, x1, y1, maxZ = 2) {   // centre a photo rectangle, as large as fits (at most maxZ)
    if (!this.W) return;
    const w = Math.max(x1 - x0, 40), h = Math.max(y1 - y0, 40);
    this.z = Math.min(maxZ, Math.max(this.fitZoom(), Math.min(this.cv.width / (w * 1.4), this.cv.height / (h * 1.4))));
    this.cx = (x0 + x1) / 2; this.cy = (y0 + y1) / 2;
    this.draw(); this._wantDetail();
  }
  visible() {                          // the photo rectangle on screen
    const hw = this.cv.width / 2 / this.z, hh = this.cv.height / 2 / this.z;
    return [this.cx - hw, this.cy - hh, this.cx + hw, this.cy + hh];
  }

  // ---- loading
  refresh() {
    if (!this.W) return;
    this.ver++; this.again = false;
    if (this.det) this.det.stale = true;          // drawn until the new detail arrives
    if (this._level() < this.F) this._wantDetail(0);
    if (this._level() >= this.F || !this.ov) this._wantOverview();
  }
  live() {                             // one picture at a time, always with the newest settings: requests that overtake each other make all of them late
    if (this.pending && Object.keys(this.pending).length) this.again = true; else this.refresh();
  }
  _wantOverview() { if ((!this.ov || this.ov.ver !== this.ver) && this.failed !== this.ver) this._load(this.F, null, 'ov'); }
  _done() {                            // a picture has arrived, or none is needed
    if (this.pending && Object.keys(this.pending).length) return;
    if (this.again) this.refresh(); else this._wantOverview();
  }
  _level() {                           // the coarsest stored level that is still fine enough: L <= max(1, 1/z)
    const lim = Math.max(1, 1 / this.z) + 1e-9;
    let L = 1;
    for (const l of this.levels) if (l <= lim) L = l;
    return L;                          // F: the overview is enough
  }
  _wantDetail(delay = 140) {
    clearTimeout(this.detTimer);
    this.detTimer = setTimeout(() => {
      if (!this.W) return;
      const [a, b, c, d] = this.visible(), fits = b => (b[2] - b[0]) * (b[3] - b[1]) <= 16e6;               // layerview.MAX_REGION_PX
      const part = (L, m) => [Math.floor(Math.max(0, a - m * (c - a)) / L), Math.floor(Math.max(0, b - m * (d - b)) / L),
                              Math.ceil(Math.min(this.W, c + m * (c - a)) / L), Math.ceil(Math.min(this.H, d + m * (d - b)) / L)];
      let L = this._level(), box = null;
      for (; L < this.F; L = this.levels[this.levels.indexOf(L) + 1]) {      // too large for the server (large screens): a narrower margin, then a coarser level
        if (fits(box = part(L, 0.25)) || fits(box = part(L, 0.03))) break;
      }
      if (L >= this.F) {                                         // the overview is fine enough, or the part is too large at every finer level
        if (this._level() < this.F) {
          if (this.pending && this.pending.det) { this.pending.det.ctl.abort(); delete this.pending.det; }       // it would lie over the overview for good
          this.det = null; this.draw();
        }
        return this._done();
      }
      const need = [Math.max(0, a), Math.max(0, b), Math.min(this.W, c), Math.min(this.H, d)].map(v => v / L);
      const det = this.det;
      if (det && !det.stale && det.ver === this.ver && det.L === L && det.box[0] <= Math.floor(need[0]) && det.box[1] <= Math.floor(need[1]) &&
          det.box[2] >= Math.ceil(need[2]) - 1 && det.box[3] >= Math.ceil(need[3]) - 1) return this._done();   // already loaded
      this._load(L, box, 'det');
    }, delay);
  }
  async _load(L, box, slot) {
    if (this.paused) return;
    const key = slot + this.ver + ':' + L + ':' + (box || []).join(',');
    if (this.pending && this.pending[slot] && this.pending[slot].key === key) return;
    if (this.pending && this.pending[slot]) this.pending[slot].ctl.abort();
    this.pending = this.pending || {};
    const ctl = new AbortController(), ver = this.ver;
    this.pending[slot] = {key, ctl};
    this._info();
    try {
      const r = await fetch(this.o.url(L, box), {signal: ctl.signal});
      if (!r.ok) { const j = await r.json().catch(() => ({})); throw new Error(said(j.error || r.statusText)); }
      const bx = (r.headers.get('X-Box') || '').split(',').map(Number);
      const bmp = await createImageBitmap(await r.blob());
      if (ctl.signal.aborted) return;
      this.lastMs = r.headers.get('X-Ms'); this.count = r.headers.get('X-Count');
      if (ver !== this.ver && slot === 'ov') return;             // (_done follows below)
      const item = {bmp, L, box: bx, ver, stale: ver !== this.ver}, old = this[slot];
      this[slot] = item;
      if (old) old.bmp.close();                                  // 30 MB each: a moving slider makes several per second
      this.err = '';
    } catch (e) {
      if (e.name === 'AbortError') return;
      this.err = e.message; if (slot === 'ov') this.failed = ver;                   // not tried again before a setting changes
    } finally {
      if (this.pending[slot] && this.pending[slot].key === key) { delete this.pending[slot]; setTimeout(() => this._done(), 0); }
    }
    this.draw();
  }

  // ---- drawing
  draw() {
    const g = this.ctx, W = this.cv.width, H = this.cv.height;
    g.setTransform(1, 0, 0, 1, 0, 0); g.fillStyle = '#08090b'; g.fillRect(0, 0, W, H);
    if (!this.W) { this._info(); return; }
    const sx = bx => (bx - this.cx) * this.z + W / 2, sy = by => (by - this.cy) * this.z + H / 2;
    const put = it => {
      const L = it.L, [x0, y0, x1, y1] = it.box;
      g.imageSmoothingEnabled = this.z * L < 2; g.imageSmoothingQuality = 'high';
      g.drawImage(it.bmp, sx(x0 * L), sy(y0 * L), (x1 - x0) * L * this.z, (y1 - y0) * L * this.z);
    };
    if (this.ov) put(this.ov);
    const L = this._level();
    if (this.det && L < this.F && this.det.L <= Math.max(L, 1) * 2) put(this.det);
    g.strokeStyle = '#2a2f37'; g.lineWidth = 1; g.strokeRect(sx(0) - 0.5, sy(0) - 0.5, this.W * this.z + 1, this.H * this.z + 1);
    this._info();
  }
  _info() {
    if (!this.o.onInfo) return;
    if (!this.W) { this.lastMs = ''; this.count = ''; this.err = ''; this.o.onInfo({zoom: '', note: '', time: '', count: ''}); return; }
    const z = this.z, pct = z * 100;
    const p = pct >= 10 ? pct.toFixed(pct < 100 ? 1 : 0) : pct.toFixed(2);
    const frac = z === 1 ? T('one photo pixel = 1 screen pixel')
      : z > 1 ? T('one photo pixel = {0} screen pixels', +(z.toFixed(z < 10 ? 2 : 1)))
      : T('one photo pixel = 1/{0} screen pixel', +((1 / z).toFixed(1 / z < 10 ? 2 : 1)));
    const L = this._level();
    const shown = this.det && L < this.F && !this.det.stale && this.det.ver === this.ver ? this.det.L : (this.ov ? this.ov.L : this.F);
    const exact = shown === 1 && z >= 1 - 1e-9;
    const busy = this.pending && Object.keys(this.pending).length;
    this.o.onInfo({zoom: `${p} % (${frac})`, note: this.err ? T('error: {0}', this.err) :
      exact ? T('full resolution') : (z < 1 ? T('overview: approximate – judge the look at 100 % or more') : T('loading the full-resolution detail…')),
      time: (busy ? T('rendering… ') : '') + (this.lastMs ? `${this.lastMs} ms` : ''), count: this.count});
  }

  // ---- mouse
  _events() {
    const cv = this.cv;
    let drag = null;
    cv.addEventListener('pointerdown', e => {
      if (e.button !== 0) return;
      cv.setPointerCapture(e.pointerId); drag = {x: e.clientX, y: e.clientY, cx: this.cx, cy: this.cy}; cv.classList.add('drag');
    });
    cv.addEventListener('pointermove', e => {
      if (!drag) return;
      this.cx = drag.cx - (e.clientX - drag.x) * this.dpr / this.z; this.cy = drag.cy - (e.clientY - drag.y) * this.dpr / this.z;
      this.draw();
    });
    const end = () => { if (drag) { drag = null; cv.classList.remove('drag'); this._wantDetail(); } };
    cv.addEventListener('pointerup', end); cv.addEventListener('pointercancel', end);
    cv.addEventListener('wheel', e => {
      e.preventDefault();
      const r = cv.getBoundingClientRect(), px = (e.clientX - r.left) * this.dpr, py = (e.clientY - r.top) * this.dpr;
      const dy = e.deltaMode === 1 ? e.deltaY * 40 : e.deltaY;
      this.zoomTo(this.z * Math.pow(2, -dy / 400), px, py);
    }, {passive: false});
    let z0 = 1;                          // two fingers on the trackpad of a Mac (only WebKit has these events)
    cv.addEventListener('gesturestart', e => { e.preventDefault(); z0 = this.z; });
    cv.addEventListener('gesturechange', e => {
      e.preventDefault();
      const r = cv.getBoundingClientRect();
      this.zoomTo(z0 * e.scale, (e.clientX - r.left) * this.dpr, (e.clientY - r.top) * this.dpr);
    });
    cv.addEventListener('dblclick', e => {
      const r = cv.getBoundingClientRect();
      if (this.z < 0.999) this.zoomTo(1, (e.clientX - r.left) * this.dpr, (e.clientY - r.top) * this.dpr); else this.fit();
    });
  }
}
