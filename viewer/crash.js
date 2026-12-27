// Crash reports for the launcher's crash_log.txt (tools/coraline/crashlog.py). Loaded before app.js so that a
// viewer that cannot even start is reported too. Without the launcher (serve_viewer.py) nothing is sent.
(() => {
  const id = Math.random().toString(36).slice(2, 12), opened = performance.now(), seen = new Map();
  let seq = 0, on = true, gone = false, reports = 0, place = '', placeAt = opened, lastKey = '', lastBeat = -1e9, gpu = '';
  const mins = (t) => { const s = Math.round((performance.now() - t) / 1000); return s < 60 ? `${s} s` : `${Math.floor(s / 60)} min ${s % 60} s`; };
  const V = () => window.__viewer;

  function browser() {
    const b = navigator.userAgentData && navigator.userAgentData.brands;
    const named = b && b.filter((x) => !/not.?a.?brand/i.test(x.brand)).map((x) => `${x.brand} ${x.version}`).join(', ');
    return named || navigator.userAgent;
  }
  function describe() {
    const v = V(), info = { browser: browser(), open: mins(opened) };
    try {
      if (performance.memory) info.memory = `${Math.round(performance.memory.usedJSHeapSize / 1048576)} MB of ${Math.round(performance.memory.jsHeapSizeLimit / 1048576)} MB`;
      if (!v) { info.where = 'starting up'; return info; }
      const { S, W } = v, r = S.rec;
      info.where = S.kind && r ? `${r.title || ''} (${r.id})`.trim() : S.tab ? `${S.tab} list` : 'no level open';
      if (S.kind === 'level') {
        const p = v.camera.position; info.where += ` at ${p.x.toFixed(1)}, ${p.y.toFixed(1)}, ${p.z.toFixed(1)}`;
      }
      info.doing = S.cut ? `playing cutscene ${S.cut.sc ? S.cut.sc.name : ''}` : W.active ? `walking as ${W.charId}` : S.kind === 'level' ? 'flying around' :
        S.kind === 'character' && S.clip ? `animation ${S.clip.name}` : '';
      const key = `${S.kind}/${r && r.id}`;
      if (key !== place) { place = key; placeAt = performance.now(); }
      info.inlevel = mins(placeAt);
      const m = v.renderer.info; info.scene = `${m.memory.textures} textures, ${m.memory.geometries} meshes, ${m.render.triangles} triangles drawn`;
      if (!gpu) {
        const gl = v.renderer.getContext(), x = gl.isContextLost() ? null : gl.getExtension('WEBGL_debug_renderer_info');
        gpu = String((x && gl.getParameter(x.UNMASKED_RENDERER_WEBGL)) || '');
      }
      info.gpu = gpu;
    } catch (e) { /* a report with less detail is still a report */ }
    return info;
  }
  function send(kind, text, beacon) {
    if (!on || gone) return;
    const body = JSON.stringify({ id, seq: seq++, kind, text, hidden: document.hidden, info: describe() });
    lastBeat = performance.now();
    if (beacon) { navigator.sendBeacon('/api/crash', body); return; }
    fetch('/api/crash', { method: 'POST', body }).then((r) => { if (r.status === 404 || r.status === 501) on = false; }).catch(() => {});
  }
  function report(text) {
    const n = (seen.get(text) || 0) + 1; seen.set(text, n);
    if (n > 1 || reports >= 25) return;             // an error in the drawing loop comes 60 times a second
    reports++; send('error', text);
  }
  function trace(e, fallback) {
    if (!e || !e.stack) return fallback;
    return e.stack.includes(e.message) ? e.stack : `${e.name}: ${e.message}\n${e.stack}`;
  }
  window.reportViewerError = report;
  window.addEventListener('error', (e) => {
    if (!e.message || /ResizeObserver loop/.test(e.message)) return;
    report(trace(e.error, `${e.message} (${e.filename}:${e.lineno})`));
    if (!V()) notice('The viewer could not start', `${e.message}\nIf this mentions WebGL, update the graphics driver or turn on hardware acceleration in the browser's settings.`);
  });
  window.addEventListener('unhandledrejection', (e) => {
    const r = e.reason;
    if (r && (r.name === 'AbortError' || r.name === 'NotAllowedError')) return;     // a sound that was stopped or not allowed yet
    report(trace(r, String(r)));
  });

  // ---- the graphics driver stopping: say so instead of leaving a blank picture
  let box = null;
  function notice(title, text) {
    if (!box) {
      box = document.createElement('div'); box.id = 'crash-notice'; box.setAttribute('role', 'alert');
      const h = document.createElement('h2'), p = document.createElement('p'), b = document.createElement('button');
      b.textContent = 'Reload the page'; b.className = 'primary'; b.onclick = () => location.reload(); box.append(h, p, b);
      document.body.append(box);
    }
    box.children[0].textContent = title;
    box.children[1].textContent = text + (on ? '\nDetails are in the crash log: More > Open the crash log, in the Coraline Wii AIO Tool window.' : '');
  }
  let lostAt = 0;
  document.addEventListener('webglcontextlost', (e) => {
    if (e.target.id !== 'c') return;
    lostAt = performance.now(); send('gpulost', e.statusMessage || '');
    notice('The 3D view lost its picture', 'The graphics driver stopped or ran out of memory. It often comes back by itself in a few seconds; if not, reload the page.');
  }, true);
  document.addEventListener('webglcontextrestored', (e) => {
    if (e.target.id !== 'c') return;
    send('gpuback', `After ${mins(lostAt)}.`); if (box) { box.remove(); box = null; }
  }, true);

  // ---- heartbeat: right away when the place or activity changes, else every 10 s
  setInterval(() => {
    if (!on) return;
    const v = V(), k = v ? [v.S.kind, v.S.rec && v.S.rec.id, v.W.active, v.S.cut && v.S.cut.sc && v.S.cut.sc.name].join() : '';
    if (k !== lastKey || performance.now() - lastBeat > 9500) { lastKey = k; send('beat'); }
  }, 1000);
  document.addEventListener('visibilitychange', () => send('beat', '', document.hidden));
  window.addEventListener('pagehide', () => { send('bye', '', true); gone = true; });
  window.addEventListener('pageshow', (e) => { if (e.persisted) { gone = false; send('beat'); } });    // back from the browser's page cache
  send('beat');
})();
