// StarPicker: pick stars by hand on a large picture, with an overview and a zoom window.
// Used by step 6a (two clicked stars) and shared, read only, with the Photoshop add-in (D:\Photoshop_Addin).
// Plain DOM, no framework.  It needs three server calls (meteor_app/starpick.py does the work):
//   urls.thumb()                -> image; headers X-Scale (overview px per picture px), X-Size "WxH"
//   urls.crop(x, y, half, zoom) -> image of picture px [x0, x0 + 2 half) x [y0, ...) enlarged zoom times;
//                                  header X-Origin "x0,y0"
//   urls.snap(x, y, r)          -> JSON {star: {x, y, fwhm, snr, sigma, flux} | null}
// Coordinates: picture px, x right, y down, (0, 0) the centre of the top-left pixel.
// Use:  const sp = new StarPicker(div, {urls, max: 2, onChange: picks => ...});  await sp.load();
//       optional: tr(text, value0, value1, ...) translates a text with {0}, {1} ...; nameOf(name) a star's name; sp.relabel() writes the
//       texts again after the language was changed.  Without them the texts are English.
//       sp.picks = [{x, y, fwhm, snr, name}];  sp.remove(i);  sp.setName(i, name);
(function () {
  const css = `
  .sp { display: flex; gap: 12px; align-items: flex-start; flex-wrap: wrap; margin-top: 8px; }
  .sp-over { position: relative; flex: 1 1 560px; min-width: 360px; cursor: crosshair; user-select: none; }
  .sp-over img { width: 100%; display: block; border: 1px solid #333; }
  .sp-box { position: absolute; border: 1px solid #4f8ff7; pointer-events: none; box-shadow: 0 0 0 1px rgba(0,0,0,.5); }
  .sp-box.pinned { border: 2px solid #ffd400; }
  .sp-mk { position: absolute; width: 16px; height: 16px; margin: -9px 0 0 -9px; border: 2px solid #ffd400; border-radius: 50%;
           pointer-events: none; }
  .sp-mk span { position: absolute; left: 18px; top: -5px; color: #ffd400; font: 12px sans-serif; white-space: nowrap;
                text-shadow: 0 0 3px #000; }
  .sp-loupe { flex: 0 0 auto; }
  .sp-view { position: relative; width: 400px; height: 400px; border: 1px solid #333; background: #000; overflow: hidden;
             cursor: crosshair; user-select: none; }
  .sp-view img, .sp-view canvas { position: absolute; left: 0; top: 0; width: 400px; height: 400px; image-rendering: pixelated; }
  .sp-bar { display: flex; gap: 6px; align-items: center; margin-top: 4px; font: 12px sans-serif; color: #aab; }
  .sp-bar button { padding: 1px 8px; }
  .sp-info { font: 12px sans-serif; color: #aab; margin-top: 4px; width: 400px; min-height: 32px; }`;
  if (!document.getElementById('starpick-css')) {
    const st = document.createElement('style'); st.id = 'starpick-css'; st.textContent = css; document.head.appendChild(st);
  }
  const ZOOMS = [1, 2, 4, 8, 16], VIEW = 400;

  class StarPicker {
    constructor(root, opt) {
      this.tr = opt.tr || ((s, ...a) => s.replace(/\{(\d)\}/g, (_, i) => a[i])); this.nameOf = opt.nameOf || (n => n);
      this.root = root; this.urls = opt.urls; this.max = opt.max || 2; this.onChange = opt.onChange || (() => {});
      this.picks = []; this.scale = 1; this.W = 0; this.H = 0;
      this.c = {x: 0, y: 0}; this.zoom = 4; this.pinned = false; this.origin = {x: 0, y: 0}; this.seq = 0;
      const T = this.tr;
      root.innerHTML = `<div class="sp">
        <div class="sp-over"><img alt="${T('overview')}"><div class="sp-box"></div></div>
        <div class="sp-loupe">
          <div class="sp-view"><img alt="${T('zoom window')}"><canvas width="${VIEW}" height="${VIEW}"></canvas></div>
          <div class="sp-bar"><button data-z="-1">−</button><span class="sp-z"></span><button data-z="1">+</button>
            <span style="flex:1"></span><span class="sp-pin"></span><button class="sp-follow" hidden></button></div>
          <div class="sp-info"></div>
        </div></div>`;
      this.ov = root.querySelector('.sp-over'); this.ovImg = this.ov.querySelector('img'); this.box = this.ov.querySelector('.sp-box');
      this.view = root.querySelector('.sp-view'); this.vImg = this.view.querySelector('img'); this.cv = this.view.querySelector('canvas');
      this.info = root.querySelector('.sp-info');
      this._wire(); this.relabel();
    }

    relabel() {                                  // the fixed texts, in the language of tr
      const T = this.tr;
      this.root.querySelector('.sp-follow').textContent = T('Follow the mouse');
      this.info.textContent = T('Move over the overview: the zoom window follows. Click the overview to hold it there, then click a star in the zoom window. Wheel: zoom; drag: move.');
      if (this.W) this._draw();
    }

    async load() {
      const r = await fetch(this.urls.thumb());
      if (!r.ok) throw new Error((await r.json()).error || r.statusText);
      this.scale = Number(r.headers.get('X-Scale'));
      [this.W, this.H] = r.headers.get('X-Size').split('x').map(Number);
      this.ovImg.src = URL.createObjectURL(await r.blob());
      await new Promise(res => this.ovImg.onload = res);
      this.c = {x: this.W / 2, y: this.H / 2}; this.pinned = false;
      this._crop(); this._draw();
      return {W: this.W, H: this.H};
    }

    // overview px (on screen) <-> picture px
    _ovToPic(ev) {
      const rc = this.ovImg.getBoundingClientRect(), k = this.ovImg.naturalWidth / rc.width / this.scale;
      return {x: (ev.clientX - rc.left) * k, y: (ev.clientY - rc.top) * k};
    }
    _picToOv(p) {
      const k = this.ovImg.clientWidth / this.ovImg.naturalWidth * this.scale;
      return {x: p.x * k, y: p.y * k};
    }
    // zoom-window px <-> picture px (pixel i is shown over [(i - x0) z, (i - x0 + 1) z))
    _viewToPic(u, v) { return {x: this.origin.x + u / this.zoom - 0.5, y: this.origin.y + v / this.zoom - 0.5}; }
    _picToView(p) { return {u: (p.x - this.origin.x + 0.5) * this.zoom, v: (p.y - this.origin.y + 0.5) * this.zoom}; }

    _wire() {
      let tm = null;
      this.ov.onmousemove = ev => {
        if (this.pinned || !this.W) return;
        this.c = this._ovToPic(ev); this._draw();
        clearTimeout(tm); tm = setTimeout(() => this._crop(), 60);
      };
      this.ov.onclick = ev => {
        if (!this.W) return;
        this.c = this._ovToPic(ev); this.pinned = true; this._crop(); this._draw();
      };
      this.root.querySelectorAll('.sp-bar button[data-z]').forEach(b => b.onclick = () => this._setZoom(Number(b.dataset.z)));
      this.root.querySelector('.sp-follow').onclick = () => { this.pinned = false; this._draw(); };
      const mac = /^Mac/.test(navigator.platform || ''); let turned = 0, last = 0, pinch = 1;
      this.view.onwheel = ev => {
        ev.preventDefault();
        if (mac) {                               // a Mac sends many small steps, and more after the fingers have left: one zoom step for every 60 px, the first at once
          if (ev.timeStamp - last > 300) turned = 60 * Math.sign(ev.deltaY); else turned += ev.deltaY;
          last = ev.timeStamp;
          if (Math.abs(turned) < 60) return;
          turned = 0;
        }
        this._setZoom(ev.deltaY < 0 ? 1 : -1, ev);
      };
      this.view.addEventListener('gesturestart', ev => { ev.preventDefault(); pinch = 1; });          // two fingers on a Mac's trackpad
      this.view.addEventListener('gesturechange', ev => {
        ev.preventDefault();
        const k = ev.scale / pinch;
        if (k > 1.5 || k < 1 / 1.5) { pinch = ev.scale; this._setZoom(k > 1 ? 1 : -1, ev); }
      });
      let drag = null;
      this.view.onmousedown = ev => { drag = {x: ev.clientX, y: ev.clientY, c: {...this.c}, moved: false}; };
      window.addEventListener('mousemove', ev => {
        if (!drag) return;
        const dx = ev.clientX - drag.x, dy = ev.clientY - drag.y;
        if (Math.abs(dx) + Math.abs(dy) > 3) drag.moved = true;
        if (drag.moved) {
          this.c = {x: drag.c.x - dx / this.zoom, y: drag.c.y - dy / this.zoom}; this.pinned = true;
          this._draw(); clearTimeout(tm); tm = setTimeout(() => this._crop(), 60);
        }
      });
      window.addEventListener('mouseup', ev => {
        if (!drag) return;
        const d = drag; drag = null;
        if (!d.moved && this.view.contains(ev.target)) this._click(ev);
      });
    }

    _setZoom(step, ev) {
      const i = Math.max(0, Math.min(ZOOMS.length - 1, ZOOMS.indexOf(this.zoom) + step));
      if (ev) {                                  // keep the picture point under the mouse where it is
        const rc = this.view.getBoundingClientRect(), p = this._viewToPic(ev.clientX - rc.left, ev.clientY - rc.top);
        const z = ZOOMS[i];
        this.c = {x: p.x - (ev.clientX - rc.left - VIEW / 2) / z, y: p.y - (ev.clientY - rc.top - VIEW / 2) / z};
      }
      this.zoom = ZOOMS[i]; this.pinned = true; this._crop(); this._draw();
    }

    async _crop() {
      const n = ++this.seq, half = VIEW / 2 / this.zoom;
      const r = await fetch(this.urls.crop(this.c.x, this.c.y, half, this.zoom));
      if (!r.ok || n !== this.seq) return;
      const [x0, y0] = r.headers.get('X-Origin').split(',').map(Number);
      const url = URL.createObjectURL(await r.blob());
      if (n !== this.seq) return;
      this.vImg.onload = () => URL.revokeObjectURL(url);
      this.vImg.src = url; this.origin = {x: x0, y: y0}; this._drawView();
    }

    async _click(ev) {
      const rc = this.view.getBoundingClientRect(), p = this._viewToPic(ev.clientX - rc.left, ev.clientY - rc.top);
      const r = Math.max(4, 14 / Math.sqrt(this.zoom));                       // search radius, picture px
      const T = this.tr;
      this.info.textContent = T('Finding the star…');
      const j = await (await fetch(this.urls.snap(p.x, p.y, r))).json();
      if (!j.star) { this.info.textContent = T('No star within {0} px of ({1}, {2}): click closer to one.', r.toFixed(0), p.x.toFixed(1), p.y.toFixed(1)); return; }
      const s = j.star;
      const near = this.picks.findIndex(q => Math.hypot(q.x - s.x, q.y - s.y) < 3);
      if (near >= 0) { this.info.textContent = T('Star {0} is already this star.', near + 1); return; }
      const pick = {x: s.x, y: s.y, fwhm: s.fwhm, snr: s.snr, name: ''};
      if (this.picks.length >= this.max) this.picks[this.max - 1] = pick; else this.picks.push(pick);
      this.info.innerHTML = T('Star {0}: centre ({1}, {2}) px, FWHM {3} px, S/N {4}. Name it below.', this.picks.indexOf(pick) + 1, s.x.toFixed(1), s.y.toFixed(1),
        s.fwhm.toFixed(1), s.snr.toFixed(0));
      this._draw(); this.onChange(this.picks);
    }

    remove(i) { this.picks.splice(i, 1); this._draw(); this.onChange(this.picks); }
    setName(i, name) { this.picks[i].name = name; this._draw(); }
    clear() { this.picks = []; this._draw(); this.onChange(this.picks); }

    _draw() {
      // the zoom window's area on the overview, and the picks
      const half = VIEW / 2 / this.zoom, a = this._picToOv({x: this.c.x - half, y: this.c.y - half}),
            b = this._picToOv({x: this.c.x + half, y: this.c.y + half});
      const bw = Math.max(12, b.x - a.x), bh = Math.max(12, b.y - a.y), mx = (a.x + b.x) / 2, my = (a.y + b.y) / 2;   // at least 12 px, to be seen
      Object.assign(this.box.style, {left: mx - bw / 2 + 'px', top: my - bh / 2 + 'px', width: bw + 'px', height: bh + 'px'});
      this.box.classList.toggle('pinned', this.pinned);
      this.ov.querySelectorAll('.sp-mk').forEach(m => m.remove());
      this.picks.forEach((q, i) => {
        const o = this._picToOv(q), m = document.createElement('div');
        m.className = 'sp-mk'; m.style.left = o.x + 'px'; m.style.top = o.y + 'px';
        m.innerHTML = `<span>${i + 1} ${q.name ? this.nameOf(q.name).replace(/[<&>]/g, '') : ''}</span>`; this.ov.appendChild(m);
      });
      this.root.querySelector('.sp-z').textContent = this.tr('zoom {0}× ({1} px)', this.zoom, (2 * half).toFixed(0));
      this.root.querySelector('.sp-pin').textContent = this.pinned ? this.tr('held here') : this.tr('following the mouse');
      this.root.querySelector('.sp-follow').hidden = !this.pinned;
      this._drawView();
    }

    _drawView() {
      const g = this.cv.getContext('2d');
      g.clearRect(0, 0, VIEW, VIEW);
      g.strokeStyle = 'rgba(79,143,247,.6)'; g.beginPath(); g.moveTo(VIEW / 2 - 8, VIEW / 2); g.lineTo(VIEW / 2 + 8, VIEW / 2);
      g.moveTo(VIEW / 2, VIEW / 2 - 8); g.lineTo(VIEW / 2, VIEW / 2 + 8); g.stroke();
      this.picks.forEach((q, i) => {
        const p = this._picToView(q), rad = Math.max(6, (q.fwhm || 3) * this.zoom);
        g.strokeStyle = '#ffd400'; g.lineWidth = 2; g.beginPath(); g.arc(p.u, p.v, rad, 0, 2 * Math.PI); g.stroke();
        g.beginPath(); g.moveTo(p.u - 3, p.v); g.lineTo(p.u + 3, p.v); g.moveTo(p.u, p.v - 3); g.lineTo(p.u, p.v + 3); g.stroke();
        g.fillStyle = '#ffd400'; g.font = '13px sans-serif'; g.fillText(`${i + 1} ${this.nameOf(q.name || '')}`, p.u + rad + 4, p.v - 4);
      });
    }
  }
  window.StarPicker = StarPicker;
})();
