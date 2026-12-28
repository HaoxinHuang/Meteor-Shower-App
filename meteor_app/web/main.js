// Meteor app, one page: a menu of the stages on the left, one panel per stage.
//   1-4  find the meteor frames, check them by eye, copy them        (finder_job.py)
//   5    lenses, meteor tracks from the RAW files, sorting            (compose_job.py lenses / measure / select)
//   6a   base picture coordinates                                     (compose_job.py base)
//   6b   quick test of the glow: the brightest meteors placed in a few seconds (compose_job.py quick); a new glow size shows after 1-3 s
//   6c   meteors on the picture: choose them, weigh the parts, set the display while watching (layerview.py),
//        build again only for the glow sizes, export the 16-bit layer.  6b and 6c share one panel and its settings.
'use strict';
const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
const enc = encodeURIComponent;
const fx = (v, n = 2) => (v === null || v === undefined || isNaN(v)) ? '–' : Number(v).toFixed(n);
async function api(path, body) {
  const r = await fetch(path, body === undefined ? {} : {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
  const j = await r.json();
  if (!r.ok) throw new Error(said(j.error || r.statusText));
  return j;
}
function fmtTime(s) { return (s || '').replace('T', ' ').slice(0, 19); }
const run = () => $('run').value.trim();
let plan = null, S = null, lastJob = null, lastStatus = null;
let building = '';                      // 'quick' or 'full' while that layer is being built (its old files are removed)

// ================================================================== the stage menu
const STAGES = ['s1', 's2', 's3', 's4', 's5', 's6a', 's6b', 's6c'];
const PANELS = ['s1', 's2', 's3', 's4', 's5', 's6a', 's6'];
const PANEL = {s6b: 's6', s6c: 's6'};                 // 6b and 6c share one panel
const OLD = {step5: 's5', step5b: 's6c', step6: 's6a', step6b: 's6c'};
let viewMode = 'full';                                // 'quick' (6b) or 'full' (6c)
function showStage(id) {
  id = OLD[id] || id;
  if (!STAGES.includes(id)) id = localStorage.getItem('stage') || 's1';
  if (!STAGES.includes(id)) id = 's1';
  const panel = PANEL[id] || id;
  for (const s of PANELS) $(s).hidden = s !== panel;
  document.querySelectorAll('#nav a').forEach(a => a.classList.toggle('active', a.getAttribute('href') === '#' + id));
  localStorage.setItem('stage', id);
  if (panel === 's6') { setMode(id === 's6b' ? 'quick' : 'full'); requestAnimationFrame(() => viewer.resize()); }
}
window.addEventListener('hashchange', () => { showStage(location.hash.slice(1)); fresh(); });
// marks from the review page or from an assistant change the counts of stages 1 and 4.  The page itself is not loaded again (its fields
// stay as they are).  Asked when the window comes to the front, and by poll() when the server has counted a new mark
let freshAt = 0, marksSeen = null;
async function fresh(now) {
  if (now !== true && (document.hidden || Date.now() - freshAt < 1000)) return;
  freshAt = Date.now();
  const p = plan;
  if (p) {
    let s = null;
    try { s = await api('/api/run?dir=' + enc(p.run)); } catch (e) { }
    if (s && plan === p && p.summary) { p.summary.counts = s.counts; renderPlan(); renderFind(); }
  }
  loadRuns();
}
window.addEventListener('focus', fresh);
document.addEventListener('visibilitychange', fresh);
const JOB_STAGE = {scan: 's2', run: 's3', strips: 's4', copy: 's4', compose_lenses: 's5', compose_measure: 's5', compose_select: 's5',
                   compose_base: 's6a', compose_quick: 's6b', compose_layer: 's6c', compose_export: 's6c', compose_colours: 's6c'};
function renderNav() {
  const sum = plan && plan.summary, c = sum && sum.counts;
  const st = {};
  st.s1 = run() ? 'done' : '';
  st.s2 = sum && sum.scan ? 'done' : '';
  st.s3 = sum && sum.searched ? 'done' : '';
  st.s4 = c ? (c.unchecked === 0 ? 'done' : (c.unchecked < c.total ? 'part' : '')) : '';
  if (S) {
    const n5 = [S.lenses, S.measure, S.select].filter(Boolean).length;
    st.s5 = n5 === 3 ? 'done' : n5 ? 'part' : '';
    st.s6a = S.base ? (S.base.ok ? 'done' : 'part') : '';
    st.s6b = S.quick ? 'done' : '';
    st.s6c = S.layer ? (S.layer.view ? 'done' : 'part') : '';
    if (!st.s4 && S.select) st.s4 = 'done';
  }
  if (lastJob && lastJob.status === 'running' && JOB_STAGE[lastJob.kind]) st[JOB_STAGE[lastJob.kind]] = 'run';
  const mark = {done: '✓', part: '◐', run: '●', '': ''};
  for (const s of STAGES) { const e = $('st-' + s); e.textContent = mark[st[s] || '']; e.className = 'st ' + (st[s] || ''); }
  const r = run();
  $('hdr-run').textContent = r ? r.split(/[\\/]/).filter(Boolean).slice(-2).join(MAC ? '/' : '\\') : '';
  $('hdr-run').title = r;
}

// ================================================================== 1-4: find, check, copy
async function browse(target, title) {                  // title: translated here, the dialog is shown by the server
  try {
    const r = await api('/api/browse', {initial: $(target).value, title});
    if (r.folder) { $(target).value = r.folder; if (target === 'folder') $('run').value = ''; await doPlan(); }
  } catch (e) { alert(e.message); }
}
$('browse').onclick = () => browse('folder', T('Choose the photo folder'));
$('browse-run').onclick = () => browse('run', T('Choose the results folder'));
$('folder').onchange = () => { $('run').value = ''; doPlan(); };
$('run').onchange = () => ($('folder').value.trim() ? doPlan() : loadCompose());

async function doPlan() {
  const folder = $('folder').value.trim();
  if (!folder) { plan = null; renderFind(); loadCompose(); return; }
  try {
    plan = await api('/api/plan', {folder, run: $('run').value.trim()});
    $('folder').value = plan.folder; $('run').value = plan.run;
    localStorage.setItem('folder', plan.folder); localStorage.setItem('run', plan.run);
    renderPlan();
  } catch (e) { plan = null; $('plan').innerHTML = `<span class="err">${esc(e.message)}</span>`; }
  renderFind();
  loadCompose();
}

function renderPlan() {
  const s = plan.summary, c = s.counts;
  $('plan').innerHTML = plan.saved
    ? T('<span class="ok">Saved results found for this folder</span> in <code>{0}</code>: {1}. You go on where you stopped.', esc(plan.run),
        [s.scan ? T('scan of {0}', esc(s.scan.made)) : T('no scan'), s.searched ? T('search of {0}', esc(s.searched_at)) : T('not searched yet'),
         s.searched && c ? T('{0} candidates, {1} checked', c.total, c.total - c.unchecked) : ''].filter(Boolean).join(T(', ')))
    : T('No saved results for this folder yet. They will be kept in <code>{0}</code> and found again when you pick this folder.', esc(plan.run));
}
function renderScan(s) {
  if (!s) return `<div class="hint">${T('Not scanned yet.')}</div>`;
  const types = Object.entries(s.files_by_type).map(([k, v]) => `<span>${esc(k)} ${v}</span>`).join('');
  const cams = s.cameras.map(c => `<tr><td><b>${esc(c.camera)}</b></td><td>${c.frames}</td><td>${esc(c.first)}<br>${esc(c.last)}</td>
    <td>${c.folders.map(esc).join('<br>')}</td><td>${Object.keys(c.preview).map(k => esc(said(k))).join('<br>')}</td>
    <td>${c.exposure_s.join(', ')} s<br>ISO ${c.iso.join(', ')}</td><td>${c.focal_mm.length ? c.focal_mm.join(', ') + ' mm' : `<span class="hint">${T('no focal length')}</span>`}<br>${c.lens.map(esc).join(', ')}</td>
    <td>${c.sessions}${c.single_frame_sessions ? ` <span class="hint">${T('({0} single frames, not searched)', c.single_frame_sessions)}</span>` : ''}</td></tr>`).join('');
  let h = `<div class="hint" style="margin-top:8px">${T("Scanned {0}: {1} pictures to search (a JPEG is used where it exists, else the RAW file's preview), {2} readable.", esc(s.made), s.pictures, s.readable)}</div>
    <div class="chips">${types}</div>
    <table class="t"><tr>${['camera', 'frames', 'first / last', 'folders', 'picture searched', 'exposure', 'lens', 'sessions'].map(x => `<th>${T(x)}</th>`).join('')}</tr>${cams}</table>`;
  if (s.duplicates) h += `<details style="margin-top:6px"><summary>${T('{0} pictures are copies of pictures in other folders (same name, size and content) and are searched once: {1}',
      s.duplicates, Object.entries(s.duplicate_folders).map(([f, n]) => `${esc(f)} ${n}`).join(', '))}</summary>
    <table class="t">${s.duplicate_examples.slice(0, 30).map(d => `<tr><td>${esc(d.copy)}</td><td>= ${esc(d.kept)}</td></tr>`).join('')}</table></details>`;
  if (s.warnings && s.warnings.length) h += s.warnings.map(w => `<div class="warn">⚠ ${esc(said(w))}</div>`).join('');
  if (s.unreadable.length) h += `<details style="margin-top:6px"><summary class="warn">${T('{0} pictures cannot be read (not searched)', s.unreadable.length)}</summary>
    <table class="t">${s.unreadable.slice(0, 50).map(u => `<tr><td>${esc(u.file)}</td><td>${esc(u.error)}</td></tr>`).join('')}</table></details>`;
  h += `<div style="margin-top:6px">${T('Search time: about <b>{0} min</b> with {1} workers <span class="hint">(estimate for a fast PC; a slower one needs longer)</span>', Math.max(1, Math.round(s.est_minutes)), s.workers)}</div>`;
  return h;
}

function renderFind() {
  const sum = plan && plan.summary;
  const running = lastJob && lastJob.status === 'running';
  $('scan').disabled = !plan || running;
  const ch = sum && sum.changes;
  $('scan-out').innerHTML = (ch ? `<div class="warn" style="margin-top:8px">⚠ ${ch.missing ? esc(said(ch.text)) + T('.') : sum.searched
      ? T('The photo folder has changed since the scan: {0}. Scan again, then search again (frames already read are not read again, and your verdicts are kept).', esc(said(ch.text)))
      : T('The photo folder has changed since the scan: {0}. Scan again, then search again.', esc(said(ch.text)))}</div>` : '') +
    (sum ? renderScan(sum.scan) : `<div class="hint">${T('Choose the photo folder first (1).')}</div>`);
  const scanned = !!(sum && sum.scan);
  $('search').disabled = !scanned || running;
  let hint = '';
  if (sum && scanned) {
    if (sum.searched) { $('search').textContent = T('Search again'); hint = T('Verdicts already given are kept (matched by frame and streak).'); }
    else if (sum.cache_frames > 0) { $('search').textContent = T('Continue the search'); hint = T('{0} frames were read before; they are not read again.', sum.cache_frames); }
    else $('search').textContent = T('Start the search');
    if (sum.scan.cameras.length) {
      const firsts = sum.scan.cameras.map(c => c.first).sort(), lasts = sum.scan.cameras.map(c => c.last).sort();
      $('t-range').textContent = T('The frames run from {0} to {1}.', firsts[0], lasts[lasts.length - 1]);
    }
  } else if (plan) { hint = T('Scan the folder first (2).'); $('t-range').textContent = ''; }
  $('search-hint').textContent = hint;
  if (sum && sum.searched && sum.counts) {
    const c = sum.counts;
    $('review-out').innerHTML = `<div class="counts">${T('Search of {0}: <b>{1}</b> candidates', esc(sum.searched_at), c.total)} ·
      <span class="badge M">M</span> ${c.M} · <span class="badge N">N</span> ${c.N} · <span class="badge U">U</span> ${c.U} ·
      ${T('not checked')} ${c.unchecked}</div>`;
    $('open-review').hidden = false;
    $('open-review').href = '/review?dir=' + enc(sum.dir);
    $('open-review').textContent = c.unchecked === c.total ? T('Open the review page') : T('Continue the check by eye');
  } else {
    $('review-out').textContent = sum && sum.searched === false ? T('No search in this results folder yet.') : (sum ? '' : T('Choose the photo folder first (1).'));
    $('open-review').hidden = true;
  }
  const r = sum && sum.copy_report;
  $('copy-out').innerHTML = r ? `<div style="margin-top:8px">${T('Last copy {0}: <b>{1}</b> files ({2} GB, {3} frames with verdicts {4}) to <code>{5}</code>; {6} of {1} sizes checked equal to the originals.',
        esc(r.made), r.files, (r.bytes / 1e9).toFixed(2), r.frames, r.include.map(v => T(v)).join(', '), esc(r.dest), r.size_checked)}` +
    `${r.size_mismatch.length ? ` <span class="err">${T('{0} sizes differ.', r.size_mismatch.length)}</span>` : ''}</div>` : '';
  renderNav();
}

$('scan').onclick = async () => {
  try { await api('/api/scan', {folder: $('folder').value, run: $('run').value, workers: +$('workers').value}); poll(); }
  catch (e) { alert(e.message); }
};
$('search').onclick = async () => {
  const half = ['t-start', 't-end'].find(id => $(id).validity.badInput);      // typed only in part: the browser gives '' for it, which would mean all frames
  if (half) { alert(T('The time range is not complete. Fill in every part of the date and the time, or empty the field.')); $(half).focus(); return; }
  try {
    const r = await api('/api/search', {folder: $('folder').value, run: $('run').value, workers: +$('workers').value,
      start: fmtTime($('t-start').value), end: fmtTime($('t-end').value), max_sky: +$('max-sky').value, min_star_share: +$('min-share').value});
    if (r.record) $('search-hint').textContent = T('Long search (about {0} min): job record {1} written.', Math.round(r.est_minutes), r.record);
    poll();
  } catch (e) { alert(e.message); }
};

async function loadRuns() {
  let s;
  try { s = await api('/api/state'); } catch (e) { return; }
  $('run').placeholder = s.runs_dir + (MAC ? '/' : '\\') + T('<folder name>');
  $('runs').innerHTML = s.runs.length ? `<table class="t"><tr><th>${T('results')}</th><th>${T('photo folder')}</th><th>${T('candidates')}</th><th></th></tr>` +
    s.runs.map(r => `<tr><td>${esc(r.name)}</td><td><code>${esc(r.input)}</code></td><td>${r.counts ? T('{0} ({1} not checked)', r.counts.total, r.counts.unchecked) : (r.searched ? '' : T('scanned only'))}</td>
      <td><a href="#" data-in="${esc(r.input)}" data-run="${esc(r.dir)}">${T('open')}</a>${r.searched ? ` · <a href="/review?dir=${enc(r.dir)}" target="_blank">${T('review')}</a>` : ''}</td></tr>`).join('') + '</table>'
    : T('none');
  $('runs').querySelectorAll('a[data-run]').forEach(a => a.onclick = ev => {
    ev.preventDefault(); $('folder').value = a.dataset.in; $('run').value = a.dataset.run; doPlan();
  });
}

// ================================================================== the running job (bottom bar)
$('stop').onclick = async () => {
  if (!confirm(T('Stop the running job? A stopped search continues where it stopped when started again.'))) return;
  await api('/api/stop', {}); poll();
};
$('log-toggle').onclick = () => { $('log').hidden = !$('log').hidden; if (!$('log').hidden) $('log').scrollTop = $('log').scrollHeight; };
async function poll() {
  clearTimeout(poll.t);
  let job = null;
  try {
    const r = await api('/api/job?lines=300');
    job = r.job;
    if (marksSeen !== null && r.marks !== marksSeen) fresh(true);
    marksSeen = r.marks;
  } catch (e) { poll.t = setTimeout(poll, 5000); return; }
  lastJob = job;
  const running = !!(job && job.status === 'running');
  const b = running ? ({compose_quick: 'quick', compose_layer: 'full'}[job.kind] || '') : '';
  if (b !== building) { building = b; if (!b) viewer.paused = false; else applyView(); }
  $('jobbar').hidden = !job;
  if (job) {
    $('job-label').innerHTML = `<b>${esc(said(job.label))}</b> · <span class="${job.status === 'failed' ? 'err' : job.status === 'finished' ? 'ok' : 'warn'}">${esc(T(job.status))}</span>`;
    $('job-time').textContent = T('started {0}, {1} min', job.started, job.elapsed_min);
    $('job-chip').textContent = running ? T('running: {0}', said(job.label)) : '';
    const log = $('log'), atEnd = log.scrollTop + log.clientHeight >= log.scrollHeight - 20;
    log.textContent = job.log.join('\n');
    if (atEnd) log.scrollTop = log.scrollHeight;
    const p = job.progress;
    if (p && p.frames_todo) {
      $('prog-row').hidden = false;
      const f = p.phase === 'frame pass' || job.kind.startsWith('compose_') ? p.frames_done / Math.max(p.frames_todo, 1) : 1;
      $('prog').style.width = (100 * f).toFixed(1) + '%';
      $('prog-text').textContent = job.kind.startsWith('compose_') ? `${p.frames_done} / ${p.frames_todo}` : T('{0}: {1} of {2} frames', T(p.phase), p.frames_done, p.frames_todo);
    } else { $('prog-row').hidden = true; $('prog-text').textContent = p && p.phase && !job.kind.startsWith('compose_') ? T(p.phase) : ''; }
    $('stop').hidden = !running;
  } else $('job-chip').textContent = '';
  if (lastStatus === 'running' && !running) {
    if (job && job.kind.startsWith('compose_')) await loadCompose();       // steps 5 and 6 change nothing in the photo folder: its files need no look
    else { await doPlan(); loadRuns(); }
  }
  lastStatus = job ? job.status : null;
  renderFind();
  poll.t = setTimeout(poll, running ? (job.elapsed_min < 0.5 ? 400 : 1500) : 6000);      // a short job shows its result at once
}

// ================================================================== 5, 6a, 6b: state of the results folder
async function loadCompose() {
  if (!run()) { S = null; renderCompose(); return; }
  try { S = await api('/api/compose/state?dir=' + enc(run())); } catch (e) { S = null; }
  renderCompose();
}
let builtFor = '';
function renderCompose() {
  renderNav();
  if (!S) {
    for (const id of ['lenses-out', 'measure-out', 'select-out', 'base-out', 'layer-out', 'pick-count', 'export-out']) $(id).innerHTML = '';
    $('lenses-out').innerHTML = `<div class="hint">${T('Choose the photo folder or the results folder first (1).')}</div>`;
    applyView();
    return;
  }
  // 5
  if (S.lenses) {
    let h = `<table class="t"><tr><th>${T('camera')}</th><th>${T('lens')}</th><th>${T('focal length')}</th>` +
      `<th title="${T('Share of the bright stars of the star list that are really in the picture where this lens puts them. A lens below 50 % is refused.')}">${T('bright stars found')}</th>` +
      `<th>${T('fit rms')}</th><th>${T('hold-out frame')}</th></tr>`;
    for (const [k, g] of Object.entries(S.lenses))
      h += `<tr><td>${esc(said(k))}</td><td>${g.ok ? esc(T(g.family)) : `<span class="err">${T('not found')}${g.why ? ': ' + esc(said(g.why)) : ''}</span>`}</td><td>${fx(g.f_mm, 1)} mm</td>` +
           `<td>${g.stars_found ? fx(100 * g.stars_found, 0) + ' %' : '–'}</td><td>${fx(g.rms_px)} px</td><td>${g.holdout_px ? fx(g.holdout_px) + ' px' : '–'}</td></tr>`;
    $('lenses-out').innerHTML = h + '</table>';
  } else $('lenses-out').innerHTML = `<div class="hint">${T('Lenses not found yet.')}</div>`;
  $('measure-out').innerHTML = S.measure ? T('Measured {0}: {1} of {2} frames solved from their stars; {3} of {4} meteors measured (pieces of one streak joined).',
    esc(S.measure.made), S.measure.solved, S.measure.frames, S.measure.measured, S.measure.meteors) +
    (S.measure.short ? `<br><span class="warn">${T('Measured with an older version, which cut long meteors short. Measure and sort them again, then build the layer again.')}</span>` : '') : T('Meteors not measured yet.');
  if (S.select) {
    const s = S.select.summary, off = Object.entries(S.select.clock_offsets || {}).filter(([b, o]) => o.pairs);
    $('select-out').innerHTML = T('Sorted {0}: {1} meteors; {2} seen by two cameras or more, {3} left with one view each.',
        esc(S.select.made), s.meteors, s.duplicate_groups, s.kept_after_dedupe) + ' ' +
      (S.select.showers.length ? T('Fitting a shower: {0}.', S.select.showers.map(x =>
        T('{0} {1} (about {2} by chance)', T(x.name), x.n, x.chance)).join(T(', '))) + ' ' : T('No shower of the list was active on these nights.') + ' ') +
      (S.select.old ? `<span class="warn">${T('Sorted by an older version: press Sort the meteors to compare with all showers.')}</span> ` : '') +
      (!off.length ? '' : T('Clock offsets against {0}: {1}.', esc(S.select.settings.reference_body), off
        .map(([b, o]) => T('{0} {1} s ({2} common meteors)', esc(b), (o.offset_s > 0 ? '+' : '') + fx(o.offset_s, 0), o.pairs)).join(T(', '))));
  } else $('select-out').textContent = T('Meteors not sorted yet.');
  // 6a
  if (S.base) {
    const b = S.base;
    if (!$('base').value) $('base').value = b.base || '';
    $('base-out').innerHTML = b.ok ? T('Solved {0} ({1}): {2} of {3} tiles, fit {4} px, hold-out {5} px (rms, median over tiles); {6} stars found. Green: sky with a trusted map. Yellow circles: named stars where the map puts them.',
        esc(b.made), b.seed === 'blind' ? T('blind') : T('from two picked stars'), b.tiles_solved, b.tiles_total, fx(b.rms_px), fx(b.holdout_px), b.stars)
        + (b.star_list ? '' : '<br>' + T('<b>Solved with the old star list.</b> Solve it again, then build the layer again: the new list places more meteors low in the sky.'))
      : `<span class="err">${T('Not solved: {0}', esc(said(b.why || '')))}</span>`;
  } else $('base-out').innerHTML = '';
  if (S.have.base_check) { $('base-check').src = `/api/compose/picture?dir=${enc(run())}&name=base_check&t=${S.have.base_check}`; $('base-check').hidden = false; }
  else $('base-check').hidden = true;
  // 6b
  buildFilterBoxes();
  loadDisplay();
  renderBalance();
  if (S.layer) {
    const y = S.layer.summary, g = S.layer.glow;
    if (builtFor !== S.layer.made) {                // a new build: the sliders show what it was built and shown with
      const first = !builtFor;
      builtFor = S.layer.made;
      if (g) { setPair('s-core', g.core_size); setPair('s-halo', g.halo_size); }
      if (!first || !localStorage.getItem('display:' + run())) {
        const d = S.layer.display || {};
        for (const k of ['trail', 'core', 'halo']) if (d[k] !== undefined) setPair('w-' + k, d[k]);
        setPair('sat', d.sat === undefined ? 1 : d.sat);        // not kept before version 1.1
        setPair('even', d.even || 0); setBalance(d.colour);     // not kept before version 1.3
        if (d.gain !== undefined) setPair('gain', d.gain);
        if (d.gamma !== undefined) setPair('gamma', d.gamma);
      }
    }
    const why = Object.entries(y.skipped_why || {}).map(([k, n]) => T('{0} {1}', n, esc(said(k)))).join(T('; '));
    $('layer-out').innerHTML = S.layer.view
      ? T('Built {0}: <b>{1}</b> of {2} meteors placed (every meteor marked M or U, every view); glow sizes core ×{3}, halo ×{4}; local star fits median {5} stars, {6} px rms.',
          esc(S.layer.made), y.placed, y.candidates, fx(g.core_size), fx(g.halo_size), fx(y.local_fit_stars_median, 0), fx(y.local_fit_rms_median)) +
        (why ? ' ' + T('Left out: {0}.', why) : '')
      : `<span class="warn">${T('The layer of {0} was built by an older version of the app, with the meteors summed into one picture: build it again to choose the meteors while you watch.', esc(S.layer.made))}</span>`;
    $('open-check').hidden = !S.have.layer_check;
    $('open-check').href = `/api/compose/picture?dir=${enc(run())}&name=layer_check&t=${S.have.layer_check}`;
    $('export-out').innerHTML = S.layer.tiffs.length ? T('Written (in the compose folder of the results):') + '<br>' +
      S.layer.tiffs.slice(-6).reverse().map(t => `<code>${esc(t)}</code>`).join('<br>') : '';
  } else {
    $('layer-out').innerHTML = S.base && S.base.ok ? T('Not built yet.') : T('Solve the base picture first (6a).');
    $('open-check').hidden = true; $('export-out').innerHTML = '';
  }
  $('do-export').disabled = !(S.layer && S.layer.view);
  renderQuick();
  applyView();
  countPicks();
  if (WB.match && wbReady() !== wbShown) { wbShown = wbReady(); liveRefresh(); }      // the white balance has just been read
  readBalance();
}
function viewerEmpty(text) {
  $('v-empty').hidden = false; $('v-empty').textContent = text;
  viewer.setLayer({W: 0, H: 0, levels: [1]});
}
// the picture shows the quick test (6b) or the full layer (6c)
function applyView() {
  $('s6').dataset.mode = viewMode;
  const lay = S && (viewMode === 'quick' ? S.quick : S.layer);
  const busy = building === viewMode;
  viewer.paused = busy;
  $('v-busy').hidden = !busy;
  $('v-busy').textContent = busy ? (viewMode === 'quick' ? T('Testing the glow: the picture changes when the test is done.')
                                                         : T('Building the layer: the picture changes when the build is done.')) : '';
  if (lay && lay.view) {
    $('v-empty').hidden = true;
    viewer.setLayer({W: lay.view.size[0], H: lay.view.size[1], levels: lay.view.levels, key: viewMode});
  } else viewerEmpty(!S ? T('Choose the results folder first (1).')
    : !(S.base && S.base.ok) ? T('Solve the base picture first (6a).')
    : viewMode === 'quick' ? T('No quick test yet: press Test the glow (left).')
    : S.layer ? T('This layer was built by an older version of the app: build it again (left, under Glow size).')
    : T('No meteor layer yet: build it (left, under Glow size).'));
  buildNote();
}
function setMode(m) {
  if (m === viewMode && $('s6').dataset.mode === m) return;
  viewMode = m;
  applyView();
}

// ---- 6b: the quick test
let qIndex = -1;
function renderQuick() {
  const q = S && S.quick;
  $('q-nav').hidden = !(q && q.meteors.length);
  if (!q) {
    $('quick-out').innerHTML = S && S.base && S.base.ok ? T('Not tested yet.') : T('Solve the base picture first (6a).');
    $('q-info').textContent = ''; return;
  }
  const y = q.summary;
  $('quick-out').innerHTML = T('Tested {0}: <b>{1}</b> meteors placed ({2} tried, {3} s); glow sizes core ×{4}, halo ×{5}; brightness scale: {6}.',
      esc(q.made), y.placed, y.tried, fx(y.seconds, 0), fx(q.glow.core_size), fx(q.glow.halo_size), esc(said(y.p_ref_from))) +
    (S.base && q.base !== S.base.base ? ` <span class="warn">${T('Made on another base picture: test again.')}</span>` : '');
  if (qIndex >= q.meteors.length) qIndex = -1;
  showQ(false);
}
function showQ(move) {
  const q = S && S.quick;
  if (!q || !q.meteors.length) return;
  if (qIndex < 0) {
    $('q-pos').textContent = T('{0} test meteors', q.meteors.length); $('q-info').textContent = '';
    if (move) viewer.fit(); return;
  }
  const m = q.meteors[qIndex];
  $('q-pos').textContent = T('meteor {0} of {1}', qIndex + 1, q.meteors.length);
  $('q-info').innerHTML = `${esc(String(m.file).split(/[\\/]/).pop())} #${esc((m.ids || []).join(','))} · ${m.showers.length ? m.showers.map(showerName).join(' / ') : T('other')} ·
    ${T('{0}° long', fx(m.arc_deg, 1))}${m.b ? ' · ' + T('{0} × the light per degree of the median meteor', fx(m.b, 1)) : ''}`;
  if (move) viewer.showBox(...m.box);
}
$('q-next').onclick = () => { const n = S.quick.meteors.length; qIndex = (qIndex + 1) % n; showQ(true); };
$('q-prev').onclick = () => { const n = S.quick.meteors.length; qIndex = qIndex <= 0 ? n - 1 : qIndex - 1; showQ(true); };
$('q-all').onclick = () => { qIndex = -1; showQ(true); };
$('do-quick').onclick = () => start('quick', {n: Math.max(1, Math.round(+$('q-n').value || 30)), filters: filters(),
  core_size: val('s-core'), halo_size: val('s-halo')});

// a new glow size in 6b: the server makes the glow of the same test meteors again from their saved trails (1-3 s;
// a few seconds more the first time, while its workers start).  Only one request runs; the last sizes win.
let glowBusy = false, glowTimer = null, glowErr = '';
const quickSizesDiffer = () => Math.abs(val('s-core') - S.quick.glow.core_size) > 1e-6 || Math.abs(val('s-halo') - S.quick.glow.halo_size) > 1e-6;
const quickUsable = () => !!(S && S.quick && S.quick.view && S.base && S.base.ok && S.quick.base === S.base.base && S.quick.view.base_made === S.base.made);
function sizeChanged() {
  glowErr = '';
  buildNote();
  clearTimeout(glowTimer);
  if (viewMode === 'quick') glowTimer = setTimeout(glowAgain, 250);
}
async function glowAgain() {
  if (glowBusy || building || viewMode !== 'quick' || !quickUsable() || !quickSizesDiffer()) return;
  const dir = run(), sizes = {core_size: val('s-core'), halo_size: val('s-halo')};
  if (!(sizes.core_size > 0 && sizes.halo_size > 0)) return;
  glowBusy = true; buildNote();
  try {
    const r = await api('/api/compose/glow', Object.assign({dir}, sizes));
    if (dir === run() && S) { S.quick = r.quick; renderQuick(); if (viewMode === 'quick') viewer.refresh(); }
  } catch (e) { glowErr = e.message; }
  glowBusy = false; buildNote();
  if (!glowErr) glowAgain();                     // the sizes were moved again meanwhile
}

// ---- 6c: which meteors (the server applies the filter: compose_job.pick, among the meteors placed on the base)
function filters() {
  const on = id => [...document.querySelectorAll(`#${id} input:checked`)].map(e => e.value);
  const all = id => document.querySelectorAll(`#${id} input`).length;
  const bodies = on('f-bodies'), nights = on('f-nights');
  return {shower: document.querySelector('input[name=shower]:checked').value, code: $('shower-code').value || 'GEM', min_deg: Number($('min-deg').value || 0),
          max_deg: Number($('max-deg').value || 0), bright_min_pct: Number($('bright-n').value || 0), dedupe: $('dedupe').checked,
          drop_edge: $('drop-edge').checked,
          bodies: bodies.length === all('f-bodies') ? [] : bodies, nights: nights.length === all('f-nights') ? [] : nights};
}
const showerName = c => { const x = S && S.select && S.select.showers.find(x => x.code === c); return x ? T(x.name) : c; };
function showerList() {                  // the showers active on these nights; the one with the most meteors above chance first
  const L = S.select.showers, now = $('shower-code').value;
  $('shower-code').innerHTML = L.map(x => `<option value="${x.code}">${esc(T('{0}: {1} meteors', T(x.name), x.n))}</option>`).join('') || `<option value="">${T('none active on these nights')}</option>`;
  if (L.some(x => x.code === now)) $('shower-code').value = now;
  $('shower-code').disabled = document.querySelector('input[name=shower][value=shower]').disabled = document.querySelector('input[name=shower][value=other]').disabled = !L.length;
}
function showerNote() {
  const x = S && S.select && S.select.showers.find(x => x.code === $('shower-code').value);
  $('shower-note').textContent = !x ? '' : T('within {0}° of the radiant; about {1} fit by chance', x.tol, x.chance) +
    (S.select.old ? ' · ' + T('for other showers: sort the meteors again (5)') : '');
}
let filterBoxesFor = null;
function buildFilterBoxes() {
  if (!S || !S.select || filterBoxesFor === run() + S.select.made) return;
  filterBoxesFor = run() + S.select.made;
  const saved = JSON.parse(localStorage.getItem('filters:' + run()) || 'null');
  const box = (id, items, chosen) => $(id).innerHTML = (items || []).map(([k, n]) =>
    `<label><input type="checkbox" value="${esc(k)}" ${!chosen || !chosen.length || chosen.includes(k) ? 'checked' : ''}> ${esc(k)} <span class="n">${n}</span></label>`).join('');
  box('f-bodies', S.select.bodies, saved && saved.bodies);
  box('f-nights', S.select.nights, saved && saved.nights);
  showerList();
  if (saved) {
    if (saved.code && S.select.showers.some(x => x.code === saved.code)) $('shower-code').value = saved.code;
    const how = saved.shower === 'geminid' ? 'shower' : saved.shower;                 // before version 1.1
    const r = document.querySelector(`input[name=shower][value=${how}]`); if (r) (S.select.showers.length ? r : document.querySelector('input[name=shower][value=both]')).checked = true;
    $('min-deg').value = saved.min_deg || 0; $('max-deg').value = saved.max_deg || 0;
    $('bright').value = $('bright-n').value = saved.bright_min_pct || 0;
    $('dedupe').checked = saved.dedupe !== false; $('drop-edge').checked = !!saved.drop_edge;
  }
  document.querySelectorAll('#f-bodies input, #f-nights input').forEach(e => e.onchange = filtersChanged);
}
function filtersChanged() {
  if (run()) localStorage.setItem('filters:' + run(), JSON.stringify(filters()));
  countPicks();
  liveRefresh();
}
for (const id of ['min-deg', 'max-deg', 'dedupe', 'drop-edge']) $(id).onchange = filtersChanged;
document.querySelectorAll('input[name=shower]').forEach(e => e.onchange = filtersChanged);
$('shower-code').onchange = () => {      // another shower: show it, unless "others" was chosen
  if (document.querySelector('input[name=shower]:checked').value === 'both') document.querySelector('input[name=shower][value=shower]').checked = true;
  filtersChanged();
};
$('bright').oninput = () => { $('bright-n').value = $('bright').value; filtersChanged(); };
$('bright-n').onchange = () => { $('bright').value = $('bright-n').value; filtersChanged(); };
$('f-reset').onclick = () => {
  document.querySelector('input[name=shower][value=both]').checked = true;
  $('min-deg').value = 0; $('max-deg').value = 0; $('bright').value = $('bright-n').value = 0; $('dedupe').checked = true; $('drop-edge').checked = false;
  document.querySelectorAll('#f-bodies input, #f-nights input').forEach(e => e.checked = true);
  filtersChanged();
};
let lastPick = null, pickTimer = null;
function countPicks() {
  if (!S || !S.select) { $('pick-count').innerHTML = `<span class="hint">${T('Sort the meteors first (5).')}</span>`; $('len-hist').setAttribute('hidden', ''); return; }
  const f = filters();
  showerNote();
  clearTimeout(pickTimer);
  pickTimer = setTimeout(async () => {
    let p;
    try { p = await api(`/api/compose/picks?dir=${enc(run())}&f=${enc(JSON.stringify(f))}`); } catch (e) { return; }
    lastPick = p;
    $('q-from').textContent = p.built ? T('the brightest of the {0} meteors the filter of 6c keeps on the picture', p.n) : T('the brightest of the {0} meteors the filter of 6c keeps', p.n);
    const parts = o => Object.entries(o || {}).sort((a, b) => b[1] - a[1]).map(([k, n]) => `${esc(k)} ${n}`).join(', ');
    $('pick-count').innerHTML = (p.built
      ? T('<b>{0}</b> meteors on the picture · {1}: {2} · others: {3}', p.n, showerName(p.code), p.shower, p.other) + '<br><span class="n">' +
        T('{0} of the sorted meteors pass the filter; {1} of all meteors could be placed on this picture (the others are outside its solved sky, or the stars near them did not fit)',
          p.n_sorted, p.placed) + '</span>'
      : T('<b>{0}</b> meteors pass the filter · {1}: {2} · others: {3}', p.n, showerName(p.code), p.shower, p.other) + `<br><span class="n">${T('build the layer to see them on the picture')}</span>`) +
      `<br><span class="n">${T('cameras: {0}', parts(p.bodies))}</span>`;
    drawHist(S.select.arc_deg, p.arc_deg);
  }, 120);
}
function drawHist(all, chosen) {
  // length of the meteors on the sky: all sorted meteors (grey) and the meteors shown (blue), 0.5-degree bins, last bin 15+
  const bins = 31, bw = 0.5, W = 340, H = 110, L = 26, B = 18;
  const count = a => { const c = new Array(bins).fill(0); (a || []).forEach(v => c[Math.min(bins - 1, Math.floor(v / bw))]++); return c; };
  const ca = count(all), cc = count(chosen), m = Math.max(1, ...ca);
  const x = i => L + i * (W - L - 4) / bins, y = n => H - B - (H - B - 14) * n / m, w = (W - L - 4) / bins - 1;
  let h = `<text x="${L}" y="10" font-size="10" fill="#8a8f98">${T('length on the sky (deg): grey all, blue shown')}</text>`;
  for (let i = 0; i < bins; i++) {
    h += `<rect x="${x(i)}" y="${y(ca[i])}" width="${w}" height="${H - B - y(ca[i])}" fill="#3a3f48"/>`;
    h += `<rect x="${x(i)}" y="${y(cc[i])}" width="${w}" height="${H - B - y(cc[i])}" fill="#4f8ff7"/>`;
  }
  for (const t of [0, 2, 4, 6, 8, 10, 12]) h += `<text x="${x(t / bw) - 3}" y="${H - 5}" font-size="10" fill="#8a8f98">${t}</text>`;
  h += `<text x="${x(bins - 1) - 6}" y="${H - 5}" font-size="10" fill="#8a8f98">15+</text><text x="0" y="${y(m) + 4}" font-size="10" fill="#8a8f98">${m}</text>`;
  $('len-hist').innerHTML = h; $('len-hist').removeAttribute('hidden');      // (an svg element has no .hidden)
}

// ---- 6b, 6c: strengths, display and glow sizes (shared): a range slider and a number box for each
const GAIN = {toNum: v => Math.exp(v), fromNum: v => Math.log(Math.max(v, 0.01))};
function pair(id, onChange, conv = {}) {
  const r = $(id), n = $(id + '-n'), to = conv.toNum || (v => v), from = conv.fromNum || (v => v), digits = conv.digits ?? 2;
  r.addEventListener('input', () => { n.value = (+to(+r.value)).toFixed(digits); onChange(); });
  n.addEventListener('change', () => { r.value = from(+n.value); onChange(); });
  pair.conv[id] = {to, from, digits};
}
pair.conv = {};
function setPair(id, v) { $(id + '-n').value = (+v).toFixed(pair.conv[id].digits); $(id).value = pair.conv[id].from(+v); }
const val = id => Number($(id + '-n').value);
const strengths = () => ({trail: val('w-trail'), core: val('w-core'), halo: val('w-halo'), sat: val('sat'), even: val('even'), colour: balance()});
function displayChanged() {
  if (run()) localStorage.setItem('display:' + run(), JSON.stringify({trail: val('w-trail'), core: val('w-core'), halo: val('w-halo'), sat: val('sat'), even: val('even'), colour: WB,
    gain: val('gain'), gamma: val('gamma'), layerOnly: $('layer-only').checked}));
  liveRefresh();
}
let displayFor = null;
function loadDisplay() {
  if (displayFor === run()) return;
  displayFor = run();
  const d = JSON.parse(localStorage.getItem('display:' + run()) || 'null');
  if (!d) return;
  for (const k of ['trail', 'core', 'halo']) if (d[k] !== undefined) setPair('w-' + k, d[k]);
  setPair('sat', d.sat === undefined ? 1 : d.sat);              // not kept before version 1.1
  setPair('even', d.even || 0); setBalance(d.colour);           // not kept before version 1.3
  if (d.gain !== undefined) setPair('gain', d.gain);
  if (d.gamma !== undefined) setPair('gamma', d.gamma);
  $('layer-only').checked = !!d.layerOnly;
}
for (const id of ['w-trail', 'w-core', 'w-halo', 'sat', 'even', 'gamma']) pair(id, displayChanged);
pair('gain', displayChanged, GAIN);

// white balance: for all cameras and for each one; "same for all cameras" needs the settings kept in the RAW files, read once per photo
let WB = {match: false, all: [0, 0], cams: {}};
const wbReady = () => !!(S && S.colour && S.colour.known >= S.colour.photos);
const balance = () => Object.assign({}, WB, {match: WB.match && wbReady()});        // what the picture can show now
const wbNow = () => $('wb-cam').value ? WB.cams[$('wb-cam').value] || [0, 0] : WB.all;
function setBalance(c) {
  WB = {match: !!(c && c.match), all: c && c.all || [0, 0], cams: Object.assign({}, c && c.cams)};
  renderBalance();
}
function renderBalance() {
  const sel = $('wb-cam'), now = sel.value, sign = v => (v > 0 ? '+' : '') + v;
  const row = (v, name, w) => `<option value="${esc(v)}">${esc(name)}${w && (w[0] || w[1]) ? ` (${sign(w[0])}, ${sign(w[1])})` : ''}</option>`;
  const cams = S && S.select ? S.select.bodies.map(b => b[0]) : [];
  sel.innerHTML = row('', T('all cameras'), WB.all) + cams.map(k => row(k, k, WB.cams[k])).join('');
  sel.value = cams.includes(now) ? now : '';
  $('wb-match').checked = WB.match;
  setPair('temp', wbNow()[0]); setPair('tint', wbNow()[1]);
  const c = S && S.colour;
  const lost = lastJob && lastJob.kind === 'compose_colours' && ['failed', 'stopped'].includes(lastJob.status);
  $('wb-note').className = lost && WB.match && !wbReady() ? 'warn' : 'hint';
  $('wb-note').textContent = !WB.match || !c ? '' : !wbReady() && lost ? T('The white balance could not be read. Connect the drive with the photos, then tick the box again.') : !wbReady() ? T('Reading the white balance of {0} photos, once…', c.photos - c.known)
    : c.plain ? T('{0} of {1} photos have no RAW data and keep their colour: use the sliders for them.', c.plain, c.photos) : '';
}
let wbShown = null, wbAsked = '';                                    // once per build: a drive that is away must not start the job again and again
function readBalance() {
  const key = run() + (S && S.layer ? S.layer.made : '') + (S && S.quick ? S.quick.made : '');
  if (!WB.match || !S || !S.colour || wbReady() || building || wbAsked === key || lastJob && lastJob.status === 'running') return;
  wbAsked = key;
  start('colours');
}
function balanceChanged() {
  const v = [val('temp'), val('tint')], k = $('wb-cam').value;
  if (!k) WB.all = v; else if (v[0] || v[1]) WB.cams[k] = v; else delete WB.cams[k];
  renderBalance(); displayChanged();
}
for (const id of ['temp', 'tint']) pair(id, balanceChanged, {digits: 0});
$('wb-cam').onchange = renderBalance;
$('wb-match').onchange = () => { WB.match = $('wb-match').checked; wbAsked = ''; renderBalance(); displayChanged(); readBalance(); };
$('wb-reset').onclick = () => { setBalance(null); displayChanged(); };
for (const id of ['s-core', 's-halo']) {
  pair(id, sizeChanged);
  $(id).addEventListener('pointerdown', () => {      // the helper's workers need 2-4 s to start: begin while the slider is still moving
    if (viewMode === 'quick' && quickUsable() && !glowBusy && !building) api('/api/compose/glow', {dir: run(), ready: true}).catch(() => {});
  });
}
$('layer-only').onchange = displayChanged;
$('glow-reset').onclick = () => { for (const id of ['w-trail', 'w-core', 'w-halo', 'sat', 'gain', 'gamma']) setPair(id, 1); setPair('even', 0); displayChanged(); };
const liveRefresh = () => viewer.live();

function buildNote() {
  if (!S || !S.select) { $('build-note').textContent = ''; return; }
  if (viewMode === 'quick') {
    if (!S.quick) { $('build-note').textContent = T('The test places the brightest meteors only: under half a minute.'); return; }
    $('build-note').innerHTML = glowErr ? `<span class="err">${esc(glowErr)}</span>`
      : glowBusy ? `<span class="warn">${T('Making the new glow…')}</span>`
      : !quickUsable() ? `<span class="warn">${T('The base picture was changed or solved again: press Test the glow.')}</span>`
      : quickSizesDiffer() ? `<span class="warn">${T('Glow size changed since the test: move a size slider or press Test the glow.')}</span>`
      : T('A new glow size shows after 1–3 s (a few seconds more the first time); strengths, saturation, white balance, brightness and stretch at once.');
    return;
  }
  const n = S.select.summary.meteors, est = Math.max(10, Math.round(n * 0.03 / 10) * 10);
  const what = T('The build places every meteor marked M or U ({0}) on the base: about {1} s the first time on a base picture, then a little less.', n, est);
  if (!S.layer || !S.layer.view) { $('build-note').textContent = what; return; }
  const g = S.layer.glow || {core_size: 1, halo_size: 1};
  const changed = Math.abs(val('s-core') - g.core_size) > 1e-6 || Math.abs(val('s-halo') - g.halo_size) > 1e-6;
  $('build-note').innerHTML = changed ? `<span class="warn">${T('Glow size changed since the build: build again to see it.')}</span> ${what}`
    : T('The meteor choice, strengths, saturation, white balance, brightness and stretch show at once; only the glow sizes need a new build.');
}

// ---- 6b, 6c: the picture (web/viewer.js)
const viewer = new LayerViewer($('v-canvas'), {
  url: (L, box) => {
    const w = strengths();
    let u = `/api/compose/view?dir=${enc(run())}${viewMode === 'quick' ? '&quick=1' : ''}&f=${enc(JSON.stringify(filters()))}&trail=${w.trail}&core=${w.core}&halo=${w.halo}&sat=${w.sat}&even=${w.even}&colour=${enc(JSON.stringify(w.colour))}` +
            `&gain=${val('gain')}&gamma=${val('gamma')}&mode=${$('layer-only').checked ? 'layer' : 'screen'}&level=${L}`;
    if (box) u += `&x0=${box[0]}&y0=${box[1]}&x1=${box[2]}&y1=${box[3]}`;
    return u;
  },
  onInfo: i => { $('v-zoom').textContent = i.zoom; $('v-note').textContent = i.note;
                 $('v-time').textContent = (i.count ? T('{0} meteors', i.count) + ' · ' : '') + i.time; }});
$('v-fit').onclick = () => viewer.fit();
$('v-100').onclick = () => viewer.zoomTo(1);

// ---- jobs of steps 5 and 6
async function start(step, extra = {}) {
  const b = {quick: 'quick', layer: 'full'}[step] || '';
  if (b) { building = b; applyView(); }           // the server removes the old build's files when the build starts
  try { await api('/api/compose/run', Object.assign({dir: run(), step}, extra)); }
  catch (e) { alert(e.message); building = ''; applyView(); }
  poll();
}
$('do-lenses').onclick = () => start('lenses');
$('do-measure').onclick = () => start('measure', {redo: $('redo').checked});
$('do-select').onclick = () => start('select');
$('do-base').onclick = () => start('base', {base: $('base').value.trim()});
$('do-base-clicks').onclick = () => start('base', {base: $('base').value.trim(), stars: clicks});
$('do-layer').onclick = () => start('layer', Object.assign({filters: filters(), core_size: val('s-core'), halo_size: val('s-halo'),
  gain: val('gain'), gamma: val('gamma'), n_meteors: S && S.select ? S.select.summary.meteors : 0}, strengths()));
$('do-export').onclick = () => {
  // file name: typed (the server checks it), or empty for a name from the settings; ask before replacing a file
  const name = $('exp-name').value.trim();
  let overwrite = false;
  if (name) {
    const fn = name.replace(/\.tiff?$/i, '').trim() + '.tif';
    if (S && S.layer && S.layer.tiffs.some(t => t.toLowerCase() === fn.toLowerCase())) {
      if (!confirm(T('{0} is already in the compose folder. Replace it (and its .json list)?', fn))) return;
      overwrite = true;
    }
  }
  start('export', Object.assign({filters: filters(), gain: val('gain'), gamma: val('gamma'), name, overwrite,
    background: exportBg()}, strengths()));
};
// background of the exported layer; the last choice is remembered
const exportBg = () => document.querySelector('input[name=exp-bg]:checked').value;
const BG_HINT = {
  black: 'Black background: set the blend mode to <b>Screen</b>.',
  transparent: 'Transparent background: <b>Screen</b> looks the same as the black one; <b>Normal</b> also works, ' +
    'with coloured meteors a little darker over bright parts of the picture.'};
function bgChanged() { $('exp-bg-hint').innerHTML = T(BG_HINT[exportBg()]); localStorage.setItem('export-bg', exportBg()); }
document.querySelectorAll('input[name=exp-bg]').forEach(e => {
  e.checked = e.value === (localStorage.getItem('export-bg') === 'transparent' ? 'transparent' : 'black');
  e.onchange = bgChanged;
});
bgChanged();
$('exp-suggest').onclick = () => {
  // a name from the filter: shower, length range, faintest share left out, cameras, nights, number of meteors
  const f = filters(), sh = S && S.select && S.select.showers.find(x => x.code === f.code),
    parts = [f.shower === 'both' || !sh ? 'all' : (f.shower === 'other' ? 'not_' : '') + sh.name.toLowerCase().replace(/ /g, '_')];
  if (f.min_deg || f.max_deg) parts.push(`${f.min_deg}-${f.max_deg || 'up'}deg`);
  if (f.bright_min_pct) parts.push(`no_faintest${f.bright_min_pct}pct`);
  if (f.bodies.length) parts.push(f.bodies.join('+'));
  if (f.nights.length) parts.push(f.nights.join('+'));
  if (lastPick) parts.push(`${lastPick.n}meteors`);
  if (exportBg() === 'transparent') parts.push('transparent');
  $('exp-name').value = parts.join('_').replace(/[^\w\-. ()+,=]/g, '_').slice(0, 120);
};

// ---- 6a: picking two stars by hand: overview + zoom window (web/starpick.js, shared with the Photoshop add-in)
let picker = null, clicks = [];
$('browse-base').onclick = async () => {
  try { const r = await api('/api/browse_file', {initial: $('base').value, title: T('Choose the base picture'), kinds: [T('pictures'), T('all files')]}); if (r.file) $('base').value = r.file; }
  catch (e) { alert(e.message); }
};
$('show-base').onclick = async () => {
  const p = $('base').value.trim(); if (!p) return;
  const e = enc(p);
  $('base-out').textContent = T('Reading the picture…');
  picker = new StarPicker($('picker'), {max: 2, tr: T, nameOf: starName, onChange: picks => { clicks = picks; drawClicks(); }, urls: {
    thumb: () => `/api/compose/base_thumb?path=${e}`,
    crop: (x, y, half, zoom) => `/api/compose/crop?path=${e}&x=${x.toFixed(1)}&y=${y.toFixed(1)}&half=${Math.round(half)}&zoom=${zoom}`,
    snap: (x, y, r) => `/api/compose/snap?path=${e}&x=${x.toFixed(2)}&y=${y.toFixed(2)}&r=${r.toFixed(1)}`}});
  try { const s = await picker.load(); $('base-out').textContent = T('Picture {0} x {1} px.', s.W, s.H); }
  catch (err) { $('base-out').textContent = err.message; return; }
  $('picker').hidden = false; $('click-help').hidden = false;
  clicks = []; drawClicks();
  if (!starNames.length) { starNames = (await api('/api/compose/stars')).names; fillStarNames(); }
};
let starNames = [];                      // the names the server knows; shown in the page's language where there is a name
function fillStarNames() { $('star-names').innerHTML = starNames.map(x => `<option value="${esc(starName(x))}">${starName(x) === x ? '' : esc(x)}</option>`).join(''); }
function drawClicks() {
  $('stars-list').innerHTML = clicks.map((c, i) => `<div class="row"><label>${T('Star {0}', i + 1)}</label>
      <span class="hint">${T('centre ({0}, {1}) px', c.x.toFixed(1), c.y.toFixed(1))}${c.fwhm ? `, FWHM ${c.fwhm.toFixed(1)} px` : ''}</span>
      <input type="text" list="star-names" data-i="${i}" value="${esc(starName(c.name))}" placeholder="${T('name, e.g. Regulus')}" style="width:180px;flex:none;min-width:0">
      <button data-del="${i}">${T('Remove')}</button></div>`).join('');
  document.querySelectorAll('#stars-list input').forEach(e => e.onchange = () => { picker.setName(+e.dataset.i, starKey(e.value.trim())); drawClicks(); });
  document.querySelectorAll('#stars-list button').forEach(e => e.onclick = () => picker.remove(+e.dataset.del));
  $('do-base-clicks').disabled = !(clicks.length === 2 && clicks.every(c => c.name));
}

// ================================================================== the language (web/lang.js): every text the scripts wrote is written again
Lang.onChange = () => {
  if (plan) renderPlan();
  renderFind(); renderCompose(); bgChanged(); loadRuns(); poll();
  if (S && S.select) { showerList(); countPicks(); }
  if (starNames.length) fillStarNames();
  if (picker) { picker.relabel(); drawClicks(); }
};

// a Mac writes today's date in grey into an empty time field, which looks like a chosen time: hidden while nothing is typed (app.css)
for (const id of ['t-start', 't-end']) { const e = $(id), look = () => e.classList.toggle('blank', !e.value && !e.validity.badInput); e.oninput = e.onchange = e.onkeyup = e.onblur = look; look(); }

// ================================================================== start
(async () => {
  const Q = new URLSearchParams(location.search), q = Q.get('dir');    // a link with ?dir= names the results folder
  if (q && (Q.get('look') || Q.get('f'))) {                            // &look= and &f=: the look and the filter that an assistant wants to show
    for (const [k, name] of [['look', 'display:'], ['f', 'filters:']]) {
      try {
        const v = JSON.parse(Q.get(k) || 'null'); if (!v || typeof v !== 'object') continue;
        if (k === 'f' && !['shower', 'other', 'both'].includes(v.shower)) delete v.shower;
        localStorage.setItem(name + q, JSON.stringify(Object.assign({shower: 'both'}, JSON.parse(localStorage.getItem(name + q) || '{}'), v)));
      } catch (e) { console.log(e); }
    }
    history.replaceState(null, '', '/?dir=' + enc(q) + location.hash); // once: a reload keeps what the person changes afterwards
  }
  $('folder').value = localStorage.getItem('folder') || '';
  $('run').value = localStorage.getItem('run') || '';
  if (q) {
    $('run').value = q;
    try { const r = await api('/api/run?dir=' + enc(q)); $('folder').value = r.input || ''; } catch (e) { $('folder').value = ''; }
  }
  showStage(location.hash.slice(1));
  if ($('folder').value) await doPlan(); else { renderFind(); loadCompose(); }
  loadRuns(); poll();
})();
