// Coraline Level Editor: the 3D page. Talks to level_editor.py (/api/*), which converts levels for display and
// writes the edited game files. Positions are in the parent's space (as the game stores them); the glTF
// rotation of a node is the engine quaternion with x, y, z negated (coraline.assets.gltf_quat).
import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';

const $ = (id) => document.getElementById(id);
const canvas = $('c');
const renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
renderer.outputColorSpace = THREE.SRGBColorSpace;
const scene = new THREE.Scene();
scene.background = new THREE.Color(0x1a1d24);
const camera = new THREE.PerspectiveCamera(55, 1, 0.05, 5000);
camera.position.set(10, 8, 10);
scene.add(new THREE.HemisphereLight(0xffffff, 0x3a3428, 2.2));
const sun = new THREE.DirectionalLight(0xffffff, 2.0); sun.position.set(30, 60, 20); scene.add(sun);
const orbit = new OrbitControls(camera, canvas);
orbit.enableDamping = true; orbit.dampingFactor = 0.15; orbit.screenSpacePanning = true;
orbit.mouseButtons = { LEFT: THREE.MOUSE.ROTATE, MIDDLE: THREE.MOUSE.PAN, RIGHT: THREE.MOUSE.PAN };
const loader = new GLTFLoader();
const selBox = new THREE.Box3Helper(new THREE.Box3(), 0xf2c94c); selBox.visible = false; scene.add(selBox);
const ghostMat = new THREE.MeshBasicMaterial({ color: 0xef7d7d, wireframe: true, transparent: true, opacity: 0.35, depthWrite: false });

const S = {
  state: null, level: null, root: null,
  objs: new Map(),          // key -> { nodes: [Object3D], info, orig: {pos, quat}, name, group }
  edits: new Map(),         // key -> { pos: [x,y,z], quat: [x,y,z,w] (glTF), hidden: bool } (only changed fields)
  sel: null, undo: [], redo: [], showHidden: false, mode: 'folder',
};
window.editorState = S;     // for debugging from the console

// ------------------------------------------------------------------ server
async function api(path, body) {
  const headers = { 'X-Coraline-Editor': '1' };     // the server answers only requests carrying this header
  const r = await fetch(path, body === undefined ? { headers } : { method: 'POST', headers, body: JSON.stringify(body) });
  const j = await r.json();
  if (!r.ok || j.error) throw new Error(j.error || r.statusText);
  return j;
}

function message(text, kind = '', ms = 0) {
  const m = $('msg'); m.textContent = text; m.className = 'on ' + kind;
  clearTimeout(message.t); if (ms) message.t = setTimeout(() => (m.className = ''), ms);
}
$('msg').addEventListener('click', () => ($('msg').className = ''));
function busy(text) { $('busy').textContent = text || ''; $('busy').classList.toggle('on', !!text); }

// ------------------------------------------------------------------ materials (as the viewer does)
function prepareMaterials(root) {
  root.traverse((o) => {
    if (!o.isMesh) return;
    for (const m of [].concat(o.material)) {
      const u = m.userData || {};
      if (u.blend === 'add') { m.transparent = true; m.blending = THREE.AdditiveBlending; m.depthWrite = false; }
      else if (u.blend === 'multiply') {
        m.transparent = true; m.blending = THREE.CustomBlending; m.blendEquation = THREE.AddEquation;
        m.blendSrc = THREE.ZeroFactor; m.blendDst = THREE.SrcColorFactor; m.depthWrite = false;
      }
      if (u.depthWrite === false) m.depthWrite = false;
      if (m.transparent) o.renderOrder = 1;
    }
  });
}

// ------------------------------------------------------------------ levels
async function init() {
  S.state = await api('/api/state');
  $('game').textContent = S.state.game ? S.state.game : 'No game folder: pick one in the editor window.';
  const sel = $('level'); sel.innerHTML = '';
  for (const l of S.state.levels) {
    const o = document.createElement('option'); o.value = l.id; o.textContent = `${l.title}  (${l.id})`; sel.appendChild(o);
  }
  $('folder').value = S.state.exportFolder || ''; $('riivo').value = S.state.riivoFolder || ''; $('wbfs').value = S.state.wbfs || '';
  $('wbfs-row').style.display = S.state.wit ? '' : 'none';
  $('wbfs-path-row').style.display = S.state.wit ? '' : 'none';
  updateExportUI();
}

function storageKey(level) { return `cledit:${S.state.game}:${level}`; }

async function openLevel(level, editsToApply) {
  if (S.level && S.edits.size && level !== S.level) save_local();
  busy(`Opening ${level}... (the first time a level is converted for display, about 5-20 s)`);
  try {
    const res = await api('/api/open-level', { level });
    const gltf = await new Promise((ok, bad) => loader.load(res.glb, ok, undefined, bad));
    if (S.root) { scene.remove(S.root); disposeTree(S.root); }
    S.root = gltf.scene; prepareMaterials(S.root); scene.add(S.root);
    S.level = level; S.objs.clear(); S.edits.clear(); S.undo = []; S.redo = []; select(null);
    S.root.traverse((o) => {
      const key = o.userData && o.userData.key;
      if (!key || !res.objects[key]) return;
      if (o.parent && o.parent.userData && o.parent.userData.key === key) return;   // a mesh piece of the object
      let rec = S.objs.get(key);
      if (!rec) {
        let group = 'world';
        for (let p = o.parent; p; p = p.parent) if (p.userData && p.userData.group) { group = p.userData.group; break; }
        const arch = o.userData.archetype;
        const name = /^inst_[0-9a-f]{8}$/.test(o.name) && arch ? (/^[0-9a-f]{8}$/.test(arch) ? `object of kind ${arch}` : arch) : o.name;
        rec = { nodes: [], info: res.objects[key], name, group,
                orig: { pos: o.position.toArray(), quat: o.quaternion.toArray() } };
        S.objs.set(key, rec);
      }
      rec.nodes.push(o);
    });
    applyUnplacedVisibility();
    fitView();
    const saved = editsToApply || JSON.parse(localStorage.getItem(storageKey(level)) || 'null');
    if (saved && Object.keys(saved).length) {
      for (const [k, e] of Object.entries(saved)) if (S.objs.has(k)) { S.edits.set(k, e); applyToNodes(k); }
      if (!editsToApply) message(`Restored ${S.edits.size} unsaved edits from your last session on this level.`, 'ok', 5000);
    }
    $('level').value = level;
    $('proj-save').disabled = false;
    refreshList(); updateExportUI();
  } catch (e) { message('Could not open the level:\n' + e.message, 'err'); }
  busy('');
}

function disposeTree(root) {
  root.traverse((o) => {
    if (o.geometry) o.geometry.dispose();
    if (o.material) for (const m of [].concat(o.material)) { for (const v of Object.values(m)) if (v && v.isTexture) v.dispose(); m.dispose(); }
  });
}

function applyUnplacedVisibility() {
  if (!S.root) return;
  S.root.traverse((o) => { if (o.userData && o.userData.group === 'unplaced') o.visible = $('show-unplaced').checked; });
}

function fitView(obj) {
  const box = new THREE.Box3();
  if (obj) box.setFromObject(obj); else S.root.traverse((o) => { if (o.userData && o.userData.group === 'world') box.expandByObject(o); });
  if (box.isEmpty()) box.setFromObject(S.root);
  const c = box.getCenter(new THREE.Vector3()), size = box.getSize(new THREE.Vector3()).length() || 2;
  const dir = camera.position.clone().sub(orbit.target).normalize();
  if (!obj) dir.set(1, 0.8, 1).normalize();
  const dist = obj ? Math.max(size * 1.4, 2.5) : size * 0.45;
  orbit.target.copy(c); camera.position.copy(c).addScaledVector(dir, dist);
  camera.near = Math.max(0.02, dist / 2000); camera.far = Math.max(2000, dist * 20); camera.updateProjectionMatrix();
}

// ------------------------------------------------------------------ edits
function snapshot(key) {
  const rec = S.objs.get(key), n = rec.nodes[0], e = S.edits.get(key) || {};
  return { pos: n.position.toArray(), quat: n.quaternion.toArray(), hidden: !!e.hidden };
}
function same(a, b, eps = 1e-5) { return a.every((x, i) => Math.abs(x - b[i]) < eps); }

function setState(key, st) {
  const rec = S.objs.get(key);
  const e = {};
  if (!same(st.pos, rec.orig.pos)) e.pos = st.pos;
  if (!same(st.quat, rec.orig.quat) && !same(st.quat, rec.orig.quat.map((x) => -x))) e.quat = st.quat;
  if (st.hidden) e.hidden = true;
  if (Object.keys(e).length) S.edits.set(key, e); else S.edits.delete(key);
  applyToNodes(key, st);
}

function applyToNodes(key, st) {
  const rec = S.objs.get(key), e = S.edits.get(key) || {};
  st = st || { pos: e.pos || rec.orig.pos, quat: e.quat || rec.orig.quat, hidden: !!e.hidden };
  for (const n of rec.nodes) {
    n.position.fromArray(st.pos); n.quaternion.fromArray(st.quat); n.updateMatrixWorld(true);
    setHiddenLook(n, st.hidden);
  }
}

function setHiddenLook(node, hidden) {
  node.userData._hidden = hidden;
  node.traverse((o) => {
    if (!o.isMesh) return;
    if (hidden) { if (!o.userData._mat) o.userData._mat = o.material; o.material = ghostMat; }
    else if (o.userData._mat) { o.material = o.userData._mat; delete o.userData._mat; }
  });
  node.visible = !hidden || S.showHidden || S.sel === node.userData.key;
}

function commit(key, before, after) {
  if (same(before.pos, after.pos) && same(before.quat, after.quat) && before.hidden === after.hidden) return;
  S.undo.push({ key, before, after }); S.redo = [];
  setState(key, after); changed();
}

function changed() {
  $('undo').disabled = !S.undo.length; $('redo').disabled = !S.redo.length;
  save_local(); refreshList(); showSelection(); updateExportUI();
}
function save_local() {
  if (!S.level) return;
  const o = Object.fromEntries(S.edits);
  if (Object.keys(o).length) localStorage.setItem(storageKey(S.level), JSON.stringify(o));
  else localStorage.removeItem(storageKey(S.level));
}

function undo() { const u = S.undo.pop(); if (!u) return; S.redo.push(u); setState(u.key, u.before); select(u.key, false); changed(); }
function redo() { const u = S.redo.pop(); if (!u) return; S.undo.push(u); setState(u.key, u.after); select(u.key, false); changed(); }

// ------------------------------------------------------------------ selection
function select(key, focus = false) {
  const prev = S.sel; S.sel = key;
  if (prev && S.objs.has(prev)) for (const n of S.objs.get(prev).nodes) n.visible = !n.userData._hidden || S.showHidden;
  if (key) for (const n of S.objs.get(key).nodes) n.visible = true;
  if (key && focus) fitView(S.objs.get(key).nodes[0]);
  showSelection(); highlightList();
}

function showSelection() {
  const key = S.sel, rec = key && S.objs.get(key);
  $('sel-none').style.display = rec ? 'none' : ''; $('sel-box').style.display = rec ? '' : 'none';
  if (!rec) { selBox.visible = false; return; }
  const n = rec.nodes[0], e = S.edits.get(key) || {};
  $('sel-name').textContent = rec.name; $('sel-key').textContent = key;
  const kinds = { stream: 'map object', gameplay: 'gameplay object' };
  $('sel-kind').textContent = `${kinds[rec.info.source] || rec.info.source}, type ${rec.info.type}` +
    (rec.group === 'unplaced' ? ', spawned by script' : '') + (n.parent && n.parent.userData && n.parent.userData.key ? ', attached to a parent' : '');
  const p = n.position, eu = new THREE.Euler().setFromQuaternion(n.quaternion, 'YXZ');
  const deg = (r) => +(r * 180 / Math.PI).toFixed(2);
  for (const [id, v] of [['px', p.x], ['py', p.y], ['pz', p.z], ['ry', deg(eu.y)], ['rx', deg(eu.x)], ['rz', deg(eu.z)]])
    if (document.activeElement !== $(id)) $(id).value = +(+v).toFixed(3);
  for (const id of ['ry', 'rx', 'rz']) $(id).disabled = !rec.info.rotatable;
  $('hide').checked = !!e.hidden;
  $('parent').disabled = !(n.parent && n.parent.userData && n.parent.userData.key && S.objs.has(n.parent.userData.key));
  const w = [];
  if (rec.info.animated) w.push('This object moves along an animation track, so the game may ignore its placement.');
  if (!rec.info.rotatable) w.push('Lights and cameras keep other data in the rotation slot, so they can only be moved.');
  if (rec.group === 'unplaced') w.push('A script places this object when it appears, so moving it may have no effect.');
  $('sel-warn').textContent = w.join(' ');
  selBox.box.setFromObject(n); selBox.visible = !selBox.box.isEmpty();
}

function fromInputs() {
  const key = S.sel; if (!key) return;
  const rec = S.objs.get(key), before = snapshot(key);
  // a field keeps its exact value unless its (rounded) text was changed
  const n = rec.nodes[0], eu = new THREE.Euler().setFromQuaternion(n.quaternion, 'YXZ');
  const cur = { px: n.position.x, py: n.position.y, pz: n.position.z,
                ry: eu.y * 180 / Math.PI, rx: eu.x * 180 / Math.PI, rz: eu.z * 180 / Math.PI };
  const val = (id) => { const t = parseFloat($(id).value); return isNaN(t) || Math.abs(t - cur[id]) < 6e-4 ? cur[id] : t; };
  const after = { ...before, pos: [val('px'), val('py'), val('pz')] };
  const rotChanged = ['rx', 'ry', 'rz'].some((id) => val(id) !== cur[id]);
  if (rec.info.rotatable && rotChanged) {
    const r = (id) => val(id) * Math.PI / 180;
    after.quat = new THREE.Quaternion().setFromEuler(new THREE.Euler(r('rx'), r('ry'), r('rz'), 'YXZ')).toArray();
  }
  commit(key, before, after);
}
for (const id of ['px', 'py', 'pz', 'rx', 'ry', 'rz']) $(id).addEventListener('change', fromInputs);
$('hide').addEventListener('change', () => toggleHide($('hide').checked));
function toggleHide(v) {
  const key = S.sel; if (!key) return;
  const before = snapshot(key); commit(key, before, { ...before, hidden: v === undefined ? !before.hidden : v });
}
$('reset').addEventListener('click', () => {
  const key = S.sel; if (!key) return; const rec = S.objs.get(key);
  commit(key, snapshot(key), { pos: rec.orig.pos, quat: rec.orig.quat, hidden: false });
});
$('focus').addEventListener('click', () => S.sel && fitView(S.objs.get(S.sel).nodes[0]));
$('parent').addEventListener('click', () => {
  const n = S.sel && S.objs.get(S.sel).nodes[0];
  if (n && n.parent && n.parent.userData.key) select(n.parent.userData.key);
});

// ------------------------------------------------------------------ list
function refreshList() {
  const q = $('filter').value.trim().toLowerCase(), only = $('only-edited').checked, unpl = $('show-unplaced').checked;
  const rows = [];
  for (const [k, r] of S.objs) {
    if (only && !S.edits.has(k)) continue;
    if (!unpl && r.group === 'unplaced' && !S.edits.has(k)) continue;
    if (q && !r.name.toLowerCase().includes(q) && !k.includes(q)) continue;
    rows.push([k, r]);
  }
  rows.sort((a, b) => (S.edits.has(b[0]) - S.edits.has(a[0])) || a[1].name.localeCompare(b[1].name));
  const list = $('list'); list.innerHTML = '';
  const frag = document.createDocumentFragment();
  for (const [k, r] of rows.slice(0, 500)) {
    const d = document.createElement('div'); d.className = 'item'; d.dataset.key = k;
    const e = S.edits.get(k);
    d.innerHTML = `<span class="nm"></span>${e ? `<span class="badge ${e.hidden ? 'hid' : 'ed'}">${e.hidden ? 'hidden' : 'edited'}</span>` : ''}` +
      `${r.info.animated ? '<span class="badge an">anim</span>' : ''}<span class="k">${k}</span>`;
    d.querySelector('.nm').textContent = r.name;
    d.addEventListener('click', () => select(k, true));
    frag.appendChild(d);
  }
  list.appendChild(frag);
  $('count').textContent = rows.length > 500 ? `500 of ${rows.length}` : `${rows.length}`;
  highlightList();
}
function highlightList() {
  for (const d of $('list').children) d.classList.toggle('sel', d.dataset.key === S.sel);
}
$('filter').addEventListener('input', refreshList);
$('only-edited').addEventListener('change', refreshList);
$('show-unplaced').addEventListener('change', () => { applyUnplacedVisibility(); refreshList(); });

// ------------------------------------------------------------------ picking and dragging
const ray = new THREE.Raycaster(), mouse = new THREE.Vector2();
function setMouse(ev) {
  const r = canvas.getBoundingClientRect();
  mouse.set(((ev.clientX - r.left) / r.width) * 2 - 1, -((ev.clientY - r.top) / r.height) * 2 + 1);
  ray.setFromCamera(mouse, camera);
}
function keyOf(o) { for (; o; o = o.parent) if (o.userData && o.userData.key && S.objs.has(o.userData.key)) return o.userData.key; return null; }
function visibleChain(o) { for (; o; o = o.parent) if (!o.visible) return false; return true; }
function pick(ev) {
  setMouse(ev);
  if (!S.root) return null;
  const hits = ray.intersectObject(S.root, true).filter((h) => h.object.isMesh && visibleChain(h.object));
  for (const h of hits) { const k = keyOf(h.object); if (k) return { key: k, point: h.point }; }
  return null;
}

let drag = null, down = null;
canvas.addEventListener('pointerdown', (ev) => {
  down = { x: ev.clientX, y: ev.clientY };
  if (ev.button !== 0 || !S.sel) return;
  const hit = pick(ev);
  if (!hit || hit.key !== S.sel) return;
  const rec = S.objs.get(S.sel), n = rec.nodes[0];
  const wp = n.getWorldPosition(new THREE.Vector3());
  const mode = ev.ctrlKey ? (rec.info.rotatable ? 'turn' : null) : ev.shiftKey ? 'lift' : 'slide';
  if (!mode) return;
  const normal = mode === 'lift' ? camera.getWorldDirection(new THREE.Vector3()).setY(0).normalize().negate() : new THREE.Vector3(0, 1, 0);
  if (normal.lengthSq() < 1e-6) normal.set(0, 0, 1);
  const plane = new THREE.Plane().setFromNormalAndCoplanarPoint(normal, mode === 'slide' ? wp : hit.point);
  const start = ray.ray.intersectPlane(plane, new THREE.Vector3()) || hit.point.clone();
  drag = { key: S.sel, mode, plane, start, wp, x0: ev.clientX, before: snapshot(S.sel), q0: n.quaternion.clone() };
  orbit.enabled = false; canvas.setPointerCapture(ev.pointerId); ev.preventDefault();
});
canvas.addEventListener('pointermove', (ev) => {
  if (!drag) { hover(ev); return; }
  const rec = S.objs.get(drag.key), n = rec.nodes[0], step = $('snap').checked;
  if (drag.mode === 'turn') {
    let a = (ev.clientX - drag.x0) * 0.01;
    if (step) a = Math.round(a / (Math.PI / 12)) * (Math.PI / 12);
    const pq = n.parent ? n.parent.getWorldQuaternion(new THREE.Quaternion()) : new THREE.Quaternion();
    const yaw = new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(0, 1, 0), a);
    const q = pq.clone().invert().multiply(yaw).multiply(pq).multiply(drag.q0);
    for (const m of rec.nodes) m.quaternion.copy(q);
  } else {
    setMouse(ev);
    const p = ray.ray.intersectPlane(drag.plane, new THREE.Vector3()); if (!p) return;
    const w = drag.wp.clone();
    if (drag.mode === 'slide') { w.x += p.x - drag.start.x; w.z += p.z - drag.start.z; }
    else w.y += p.y - drag.start.y;
    if (step) { const g = 0.25; w.x = Math.round(w.x / g) * g; w.z = Math.round(w.z / g) * g; if (drag.mode === 'lift') w.y = Math.round(w.y / g) * g; }
    const local = n.parent ? n.parent.worldToLocal(w) : w;
    for (const m of rec.nodes) m.position.copy(local);
  }
  for (const m of rec.nodes) m.updateMatrixWorld(true);
  showSelection();
});
function endDrag(ev) {
  if (drag) {
    const d = drag; drag = null; orbit.enabled = true;
    commit(d.key, d.before, snapshot(d.key));
    return;
  }
  if (down && ev.button === 0 && Math.hypot(ev.clientX - down.x, ev.clientY - down.y) < 4) {
    const hit = pick(ev); select(hit ? hit.key : null);
  }
  down = null;
}
canvas.addEventListener('pointerup', endDrag);
canvas.addEventListener('dblclick', () => S.sel && fitView(S.objs.get(S.sel).nodes[0]));
let hoverKey = null;
function hover(ev) {
  if (ev.buttons) return;
  const now = performance.now(); if (now - (hover.t || 0) < 60) return; hover.t = now;
  const hit = pick(ev); hoverKey = hit ? hit.key : null;
  canvas.style.cursor = hit && hit.key === S.sel ? 'move' : hit ? 'pointer' : 'default';
}

// ------------------------------------------------------------------ keyboard
addEventListener('keydown', (ev) => {
  if (ev.target.tagName === 'INPUT' || ev.target.tagName === 'SELECT') return;
  const k = ev.key.toLowerCase();
  if ((ev.ctrlKey || ev.metaKey) && k === 'z') { undo(); ev.preventDefault(); return; }
  if ((ev.ctrlKey || ev.metaKey) && k === 'y') { redo(); ev.preventDefault(); return; }
  if ((ev.ctrlKey || ev.metaKey) && k === 's') { saveProject(); ev.preventDefault(); return; }
  if (k === 'escape') { select(null); return; }
  if (!S.sel) return;
  const rec = S.objs.get(S.sel), n = rec.nodes[0];
  if (k === 'f') { fitView(n); return; }
  if (k === 'h' || k === 'delete') { toggleHide(); return; }
  const stepM = ev.shiftKey ? 1 : 0.1, before = snapshot(S.sel);
  const fwd = camera.getWorldDirection(new THREE.Vector3()).setY(0).normalize(), right = new THREE.Vector3().crossVectors(fwd, new THREE.Vector3(0, 1, 0));
  const w = n.getWorldPosition(new THREE.Vector3());
  let moved = true;
  if (k === 'arrowup') w.addScaledVector(fwd, stepM); else if (k === 'arrowdown') w.addScaledVector(fwd, -stepM);
  else if (k === 'arrowleft') w.addScaledVector(right, -stepM); else if (k === 'arrowright') w.addScaledVector(right, stepM);
  else if (k === 'pageup') w.y += stepM; else if (k === 'pagedown') w.y -= stepM;
  else moved = false;
  if (moved) {
    const local = n.parent ? n.parent.worldToLocal(w) : w;
    commit(S.sel, before, { ...before, pos: local.toArray() }); ev.preventDefault(); return;
  }
  if ((k === 'q' || k === 'e') && rec.info.rotatable) {
    const a = (k === 'q' ? 1 : -1) * (ev.shiftKey ? 90 : 15) * Math.PI / 180;
    const pq = n.parent ? n.parent.getWorldQuaternion(new THREE.Quaternion()) : new THREE.Quaternion();
    const yaw = new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(0, 1, 0), a);
    const q = pq.clone().invert().multiply(yaw).multiply(pq).multiply(n.quaternion.clone());
    commit(S.sel, before, { ...before, quat: q.toArray() });
  }
});

// ------------------------------------------------------------------ toolbar
$('undo').addEventListener('click', undo);
$('redo').addEventListener('click', redo);
$('show-hidden').addEventListener('click', () => {
  S.showHidden = !S.showHidden; $('show-hidden').classList.toggle('on', S.showHidden);
  for (const [k] of S.edits) applyToNodes(k);
});
$('help-btn').addEventListener('click', () => message(
  'Left drag: orbit    Right / middle drag: pan    Wheel: zoom\n' +
  'Click: select    Double-click or F: focus on the selection    Esc: deselect\n\n' +
  'Drag the selected object: move it along the ground\n' +
  'Shift + drag: raise or lower it    Ctrl + drag: turn it\n' +
  'Arrow keys: nudge 0.1 m (Shift: 1 m)    Page Up / Down: up / down\n' +
  'Q / E: turn 15° (Shift: 90°)    H or Delete: hide / show\n' +
  'Ctrl+Z / Ctrl+Y: undo / redo    Ctrl+S: save project\n\n' +
  'Snap: moves in 0.25 m steps and turns in 15° steps while dragging.\n' +
  'Hidden objects are removed from the game (no model, no collision); "Show hidden" draws them as red wireframes.\n' +
  'Keep moved objects near where they were: the game streams each object with the part of the map it came from.', ''));

// ------------------------------------------------------------------ projects and export
function editsForServer() {
  const out = {};
  for (const [k, e] of S.edits) {
    const rec = S.objs.get(k), o = {};
    if (e.pos) o.pos = e.pos;
    if (e.quat && rec.info.rotatable) { const [x, y, z, w] = e.quat; o.rot = [-x, -y, -z, w]; }
    if (e.hidden) o.hidden = true;
    out[k] = o;
  }
  return out;
}
async function saveProject() {
  if (!S.level) return;
  try {
    const { path } = await api('/api/pick', { kind: 'save', project: true, title: 'Save level edits', initial: `${S.level}.cledit.json` });
    if (!path) return;
    await api('/api/project/save', { path, project: { format: 'coraline-level-edit', version: 1, level: S.level, edits: Object.fromEntries(S.edits) } });
    message('Saved ' + path, 'ok', 4000);
  } catch (e) { message(e.message, 'err'); }
}
async function loadProject() {
  try {
    const { path } = await api('/api/pick', { kind: 'open', project: true, title: 'Open level edits' });
    if (!path) return;
    const { project } = await api('/api/project/load', { path });
    if (project.format !== 'coraline-level-edit') throw new Error('not a level edit project');
    await openLevel(project.level, project.edits || {});
    save_local();
    message(`Loaded ${Object.keys(project.edits || {}).length} edits for ${project.level}.`, 'ok', 4000);
  } catch (e) { message(e.message, 'err'); }
}
$('proj-save').addEventListener('click', saveProject);
$('proj-load').addEventListener('click', loadProject);

function updateExportUI() {
  $('edit-count').textContent = S.edits.size ? `${S.edits.size} edited` : '';
  $('edit-count').style.display = S.edits.size ? '' : 'none';
  $('export').disabled = !S.edits.size; $('reset-all').disabled = !S.edits.size;
  $('m-folder').classList.toggle('on', S.mode === 'folder'); $('m-riivo').classList.toggle('on', S.mode === 'riivolution');
  $('x-folder').style.display = S.mode === 'folder' ? '' : 'none'; $('x-riivo').style.display = S.mode === 'riivolution' ? '' : 'none';
  $('wbfs').disabled = !$('wbfs-on').checked; $('wbfs-pick').disabled = !$('wbfs-on').checked;
}
$('m-folder').addEventListener('click', () => { S.mode = 'folder'; updateExportUI(); });
$('m-riivo').addEventListener('click', () => { S.mode = 'riivolution'; updateExportUI(); });
$('wbfs-on').addEventListener('change', updateExportUI);
async function pickInto(id, kind, title, extra = {}) {
  try { const { path } = await api('/api/pick', { kind, title, initial: $(id).value, ...extra }); if (path) $(id).value = path; }
  catch (e) { message(e.message, 'err'); }
}
$('folder-pick').addEventListener('click', () => pickInto('folder', 'folder', 'Pick the extracted disc to write into'));
$('riivo-pick').addEventListener('click', () => pickInto('riivo', 'folder', 'Pick where the Riivolution patch goes'));
$('wbfs-pick').addEventListener('click', () => pickInto('wbfs', 'save', 'Save the WBFS image as'));
$('reset-all').addEventListener('click', () => {
  if (!confirm(`Undo all ${S.edits.size} edits on this level?`)) return;
  for (const k of [...S.edits.keys()]) { const rec = S.objs.get(k); setState(k, { pos: rec.orig.pos, quat: rec.orig.quat, hidden: false }); }
  S.undo = []; S.redo = []; changed();
});
$('export').addEventListener('click', async () => {
  const req = { level: S.level, edits: editsForServer(), mode: S.mode,
                target: S.mode === 'folder' ? $('folder').value.trim() : $('riivo').value.trim() };
  if (S.mode === 'folder' && $('wbfs-on').checked) req.wbfs = $('wbfs').value.trim();
  busy(req.wbfs ? 'Exporting and building the WBFS (a few minutes)...' : 'Exporting...');
  try {
    const r = await api('/api/export', req);
    message('Exported.\n\n' + r.report.join('\n'), 'ok');
  } catch (e) { message('Export failed:\n' + e.message, 'err'); }
  busy('');
});
$('open').addEventListener('click', () => $('level').value && openLevel($('level').value));

// ------------------------------------------------------------------ render loop
function resize() {
  const r = canvas.parentElement.getBoundingClientRect();
  renderer.setSize(r.width, r.height, false); camera.aspect = r.width / Math.max(1, r.height); camera.updateProjectionMatrix();
}
addEventListener('resize', resize);
function frame() {
  requestAnimationFrame(frame);
  orbit.update();
  $('hud').textContent = S.level ? `${S.level}   ${S.objs.size} objects   ${S.edits.size} edited` +
    (hoverKey ? `   ·   ${S.objs.get(hoverKey).name}` : '') : '';
  renderer.render(scene, camera);
}
resize(); frame();
init().catch((e) => message('Could not reach the editor: ' + e.message, 'err'));
addEventListener('beforeunload', save_local);
