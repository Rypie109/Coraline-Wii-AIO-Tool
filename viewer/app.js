import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import * as SkeletonUtils from 'three/addons/utils/SkeletonUtils.js';
import { characterWithClips, extractNode, zipParts, safeName } from './export.js';

const DATA = '../converted/';
const $ = (id) => document.getElementById(id);
const el = (tag, cls, html) => { const e = document.createElement(tag); if (cls) e.className = cls; if (html != null) e.innerHTML = html; return e; };
const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const fmtMB = (b) => (b / 1048576).toFixed(1) + ' MB';
const fmtN = (n) => (n ?? 0).toLocaleString();
const fmtT = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`;
const OUTFITS = { character_player: 'Outfit 1 (raincoat)', character_player_02: 'Outfit 2', character_player_03: 'Outfit 3',
  character_player_04: 'Outfit 4', character_player_05: 'Outfit 5' };
const LANGS = { eng: 'English', fre: 'Français', ger: 'Deutsch', ita: 'Italiano', spa: 'Español' };

// ------------------------------------------------------------------ renderer / scene
const canvas = $('c');
const renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
renderer.outputColorSpace = THREE.SRGBColorSpace;
const scene = new THREE.Scene();
scene.background = new THREE.Color(0x1d2230);
const camera = new THREE.PerspectiveCamera(55, 1, 0.05, 4000);
const skyScene = new THREE.Scene();              // the level's sky dome, rendered behind the level
camera.position.set(4, 3, 6);
const hemi = new THREE.HemisphereLight(0xffffff, 0x3a3428, 2.2);
const sun = new THREE.DirectionalLight(0xffffff, 2.0);
sun.position.set(3, 6, 4);
scene.add(hemi, sun);
const clock = new THREE.Clock();
const loader = new GLTFLoader();
loader.register(() => ({ name: 'clipExtras', afterRoot: async (gltf) => {
  const defs = gltf.parser.json.animations || [];
  gltf.animations.forEach((clip, i) => { clip.userData = (defs[i] && defs[i].extras) || {}; });
} }));

function resize() {
  const r = $('main').getBoundingClientRect();
  renderer.setSize(r.width, r.height, false);
  camera.aspect = r.width / Math.max(1, r.height);
  camera.updateProjectionMatrix();
}
window.addEventListener('resize', resize);

// ------------------------------------------------------------------ fly camera (levels)
class FlyCam {
  constructor(cam, dom) {
    this.cam = cam; this.dom = dom; this.enabled = false; this.speed = 8;
    this.keys = new Set(); this.yaw = 0; this.pitch = 0; this.drag = null; this.onClick = null;
    dom.addEventListener('contextmenu', (e) => e.preventDefault());
    dom.addEventListener('pointerdown', (e) => {
      if (!this.enabled) return;
      this.drag = { x: e.clientX, y: e.clientY, moved: 0, button: e.button };
      dom.setPointerCapture(e.pointerId);
    });
    dom.addEventListener('pointermove', (e) => {
      if (!this.enabled || !this.drag) return;
      const dx = e.clientX - this.drag.x, dy = e.clientY - this.drag.y;
      this.drag.moved += Math.abs(dx) + Math.abs(dy);
      this.drag.x = e.clientX; this.drag.y = e.clientY;
      this.yaw -= dx * 0.0035; this.pitch = Math.max(-1.55, Math.min(1.55, this.pitch - dy * 0.0035));
      this.apply();
      if (this.onLook) this.onLook();
    });
    dom.addEventListener('pointerup', (e) => {
      if (!this.enabled || !this.drag) return;
      const click = this.drag.moved < 5 && this.drag.button === 0;
      this.drag = null;
      if (click && this.onClick) this.onClick(e);
    });
    dom.addEventListener('wheel', (e) => {
      if (!this.enabled) return;
      e.preventDefault();
      this.speed = Math.max(0.25, Math.min(400, this.speed * Math.pow(1.12, -Math.sign(e.deltaY))));
      updateHelp();
    }, { passive: false });
    window.addEventListener('keydown', (e) => { if (!['INPUT', 'SELECT'].includes(e.target.tagName)) this.keys.add(e.code); });
    window.addEventListener('keyup', (e) => this.keys.delete(e.code));
    window.addEventListener('blur', () => this.keys.clear());
  }
  lookFrom(pos, target) {
    this.cam.position.copy(pos);
    const d = new THREE.Vector3().subVectors(target, pos).normalize();
    this.yaw = Math.atan2(-d.x, -d.z); this.pitch = Math.asin(Math.max(-1, Math.min(1, d.y)));
    this.apply();
  }
  syncFromCamera() {
    const e = new THREE.Euler().setFromQuaternion(this.cam.quaternion, 'YXZ');
    this.yaw = e.y; this.pitch = e.x;
  }
  apply() { this.cam.quaternion.setFromEuler(new THREE.Euler(this.pitch, this.yaw, 0, 'YXZ')); }
  moving() { return ['KeyW', 'KeyA', 'KeyS', 'KeyD', 'KeyQ', 'KeyE', 'ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight'].some((k) => this.keys.has(k)); }
  update(dt) {
    if (!this.enabled) return;
    const k = this.keys, v = new THREE.Vector3();
    if (k.has('KeyW') || k.has('ArrowUp')) v.z -= 1;
    if (k.has('KeyS') || k.has('ArrowDown')) v.z += 1;
    if (k.has('KeyA') || k.has('ArrowLeft')) v.x -= 1;
    if (k.has('KeyD') || k.has('ArrowRight')) v.x += 1;
    if (k.has('KeyE')) v.y += 1;
    if (k.has('KeyQ')) v.y -= 1;
    if (v.lengthSq() === 0) return;
    const fast = k.has('ShiftLeft') || k.has('ShiftRight') ? 4 : 1;
    v.normalize().multiplyScalar(this.speed * fast * dt);
    const up = v.y; v.y = 0;
    v.applyQuaternion(this.cam.quaternion);
    this.cam.position.add(v); this.cam.position.y += up;
  }
}
const fly = new FlyCam(camera, canvas);
const orbit = new OrbitControls(camera, canvas);
orbit.enableDamping = true; orbit.dampingFactor = 0.12; orbit.enabled = false;

// ------------------------------------------------------------------ state
const S = {
  tab: 'levels', catalog: null, root: null, kind: null, rec: null,
  mixer: null, action: null, clips: [], clip: null, playing: true, scrubbing: false,
  skelHelper: null, grid: null, picked: null, pickBox: null, texFolder: null, texIndex: [],
  levelDoc: null, levelAudio: null, placed: null, collision: null, objActions: [], cut: null, lang: 'eng',
  audioFolder: null, audioIndex: [], videoRec: null, outfit: 'character_player', objByKey: null, globalAudio: null,
  opts: { vcol: true, textures: true, wire: false, gameplay: true, unplaced: false, skeleton: false,
          characters: true, allspawns: false, skyfree: false, loadedonly: false, ambient: true, alltracks: false, collision: false, cutcam: true, subtitles: true },
};

// ------------------------------------------------------------------ loading
function progress(text, frac) {
  const p = $('progress');
  if (text == null) { p.style.display = 'none'; return; }
  p.style.display = 'block'; $('progress-text').textContent = text;
  $('progress-bar').style.width = `${Math.round((frac ?? 0) * 100)}%`;
}

function loadGLB(url, label) {
  return new Promise((resolve, reject) => {
    loader.load(url, resolve, (e) => { if (e.total && label) progress(label, e.loaded / e.total); }, reject);
  });
}

async function fetchJSON(url) { const r = await fetch(url); if (!r.ok) throw new Error(`${url}: ${r.status}`); return r.json(); }

function disposeTree(obj) {
  obj.traverse((o) => {
    if (o.geometry) o.geometry.dispose();
    if (o.material) for (const m of [].concat(o.material)) {
      for (const k of ['map', 'alphaMap']) if (m[k]) m[k].dispose();
      m.dispose();
    }
  });
}

function clearScene() {
  stopWalk();
  stopCutscene();
  if (S.root) { scene.remove(S.root); if (S.kind === 'level') disposeTree(S.root); }   // characters share cached GPU data
  for (const k of ['skelHelper', 'grid', 'pickBox', 'placed', 'collision']) if (S[k]) { scene.remove(S[k]); S[k] = null; }
  if (S.sky) { skyScene.remove(S.sky); S.sky = null; }
  S.skyRec = null;
  S.root = null; S.kind = null; S.mixer = null; S.action = null; S.clips = []; S.clip = null; S.picked = null;
  S.levelDoc = null; S.objActions = [];
  $('info').style.display = 'none'; $('timeline').style.display = 'none'; $('stats').textContent = '';
  stopVideo(); stopSound();
}

// Materials: the converter stores the engine's blend mode / depth-write flags as extras.
function prepareMaterials(root) {
  const seen = new Set();
  root.traverse((o) => {
    if (!o.isMesh) return;
    for (const m of [].concat(o.material)) {
      if (seen.has(m) || m.userData._prepared) continue; seen.add(m);
      const u = m.userData || {};
      if (u.blend === 'add') { m.transparent = true; m.blending = THREE.AdditiveBlending; m.depthWrite = false; }
      else if (u.blend === 'multiply') {
        m.transparent = true; m.blending = THREE.CustomBlending; m.blendEquation = THREE.AddEquation;
        m.blendSrc = THREE.ZeroFactor; m.blendDst = THREE.SrcColorFactor; m.depthWrite = false;
      }
      if (u.depthWrite === false) m.depthWrite = false;
      if (m.transparent) o.renderOrder = 1;
      m.userData._vcol = m.vertexColors; m.userData._map = m.map; m.userData._prepared = true;
    }
  });
}

function applyMaterialOptions(root = S.root) {
  if (!root) return;
  const seen = new Set();
  const roots = [root, S.placed, W.inst && W.inst.group, ...(S.cut ? S.cut.actors.map((a) => a.group) : [])].filter(Boolean);
  for (const r of roots) r.traverse((o) => {
    if (!o.isMesh) return;
    for (const m of [].concat(o.material)) {
      if (seen.has(m)) continue; seen.add(m);
      const vc = m.userData._vcol && S.opts.vcol, map = S.opts.textures ? m.userData._map : null;
      if (m.vertexColors !== vc || m.map !== map) { m.vertexColors = vc; m.map = map; m.needsUpdate = true; }
      m.wireframe = S.opts.wire;
    }
  });
}

// ------------------------------------------------------------------ characters (shared by levels and scenes)
const charCache = new Map();
function charRec(id) { return (S.catalog.characters || []).find((c) => c.id === id); }
function loadCharacter(id) {
  if (!charCache.has(id)) {
    const rec = charRec(id);
    if (!rec) return Promise.resolve(null);
    charCache.set(id, (async () => {
      const [g, lib] = await Promise.all([loadGLB(DATA + rec.file), rec.animations ? loadGLB(DATA + rec.animations) : null]);
      prepareMaterials(g.scene);
      const clips = (lib ? lib.animations : []).concat(g.animations || []);
      const byKey = new Map();
      for (const c of clips) for (const k of (c.userData.keys || [])) byKey.set(k, c);
      return { rec, gltf: g, clips, byKey };
    })());
  }
  return charCache.get(id);
}

function instantiate(ch) {
  const obj = SkeletonUtils.clone(ch.gltf.scene);
  obj.traverse((o) => { if (o.isSkinnedMesh) o.frustumCulled = false; });
  const group = new THREE.Group(); group.add(obj);
  return { group, obj, mixer: new THREE.AnimationMixer(obj) };
}

// person:attachobject(marker, object): a copy of a level object pinned to one of the character's skeleton
// markers (exported as 'marker<n>' nodes under their bone, extras.markerType), e.g. Mr Bobinsky's vine
function attachProps(inst, attachments) {
  for (const at of attachments || []) {
    const src = S.nodeByKey && S.nodeByKey.get(at.object);
    let marker = null;
    inst.obj.traverse((o) => { if (!marker && o.userData && o.userData.markerType === at.markerType) marker = o; });
    if (!src || !marker) continue;
    const prop = src.clone(true);
    prop.position.set(0, 0, 0); prop.quaternion.identity(); prop.scale.set(1, 1, 1);
    prop.visible = true; prop.traverse((o) => { o.visible = true; });
    prop.userData = { ...prop.userData, attachedProp: true };
    marker.add(prop);
  }
}

function idleClip(clips) {
  return clips.find((a) => /^idle/i.test(a.name)) || clips.find((a) => /idle/i.test(a.name)) || clips.find((a) => /talk|walk/i.test(a.name)) || clips[0];
}

// ------------------------------------------------------------------ levels
async function openLevel(rec) {
  clearScene(); setView('canvas'); S.rec = rec;
  progress(`Loading ${rec.title}…`, 0);
  let gltf;
  try {
    [gltf, S.levelDoc] = await Promise.all([
      loadGLB(DATA + rec.file, `Loading ${rec.title}…`),
      fetchJSON(`${DATA}scenes/${rec.id}.json`).catch(() => null)]);
  } catch (e) { progress(null); showError(`Could not load ${rec.file}: ${e.message || e}`); return; }
  progress('Preparing scene…', 1);
  await new Promise((r) => setTimeout(r, 0));
  S.root = gltf.scene; S.kind = 'level';
  S.nodeIndex = (o) => gltf.parser.associations.get(o)?.nodes;
  prepareMaterials(S.root); applyMaterialOptions(); applyGroupVisibility();
  scene.add(S.root);
  loadSky(rec, skiesOf(rec)[0]);
  scene.background = new THREE.Color(0x10131a);
  orbit.enabled = false; fly.enabled = true;
  S.mixer = new THREE.AnimationMixer(S.root);
  S.objActions = gltf.animations.filter((c) => c.name.startsWith('object:')).map((c) => S.mixer.clipAction(c));
  S.objByKey = new Map(S.objActions.map((a) => [a.getClip().userData.object, a]));
  S.nodeByKey = new Map();
  S.root.traverse((o) => { if (o.userData && o.userData.key && !S.nodeByKey.has(o.userData.key)) S.nodeByKey.set(o.userData.key, o); });
  S.ambient = { objects: objectGroups(S.levelDoc ? S.levelDoc.ambient : []) };
  S.levelT = 0;
  applyObjectAnims();
  frameLevel(true);
  progress(null);
  buildToolbar(); renderList();
  $('stats').innerHTML = `${esc(rec.title)} · ${fmtN(rec.instances)} objects · ${fmtN(rec.triangles)} triangles · ` +
    `${(S.levelDoc?.scenes || []).length} scenes · ${(S.levelDoc?.placedCharacters || []).length} placed characters`;
  updateHelp();
  if (S.opts.characters) spawnPlaced();
  if (S.opts.collision) toggleCollision();
  S.levelAudio = null;
  fetchJSON(`${DATA}audio/${rec.id}/index.json`).then((a) => { if (S.rec === rec) S.levelAudio = a; }).catch(() => {});
  if (!S.globalAudio) fetchJSON(`${DATA}audio/global/index.json`).then((a) => { S.globalAudio = a; }).catch(() => {});
}

// 'All object tracks' is a debug view: every object track looping, including things the game only
// moves when triggered (cabinets, doors). Normal viewing uses ambient motion + scene triggers.
function applyObjectAnims() {
  for (const a of S.objActions) {
    if (S.opts.alltracks && !S.cut) { a.paused = false; a.setLoop(THREE.LoopRepeat); a.play(); } else a.stop();
  }
}

window.viewerState = S;                          // for debugging from the browser console
window.viewerDebug = { get camera() { return camera; }, get scene() { return scene; }, THREE };

async function spawnPlaced() {
  if (S.placed) { scene.remove(S.placed); S.placed = null; }
  if (!S.opts.characters || !S.levelDoc || S.kind !== 'level') return;
  const group = new THREE.Group(); group.name = 'placed_characters'; S.placed = group; scene.add(group);
  const level = S.rec;
  // Most placements are spawn points a mission switches on at one moment of the story: one-of-a-kind
  // characters show at their main spot ('primary'), crowds at all of theirs, unless "All spawn points" is on.
  // Coraline's own start markers are never drawn as extra Coralines.
  const list = (S.levelDoc.placedCharacters || []).filter((p) => p.character !== 'character_player' &&
    (S.opts.allspawns || p.primary !== false));
  for (const p of list) {
    const ch = await loadCharacter(p.character).catch(() => null);
    if (!ch || S.placed !== group || S.rec !== level) return;
    const inst = instantiate(ch);
    attachProps(inst, p.attachments);
    inst.group.position.fromArray(p.position); inst.group.quaternion.fromArray(p.rotation);
    inst.group.userData = { key: p.key, kind: 'character', type: 'placed', archetype: p.character };
    inst.group.name = p.name || p.character;
    const idle = idleClip(ch.clips);
    if (idle) { const a = inst.mixer.clipAction(idle); a.time = Math.random() * idle.duration; a.play(); }
    group.userData.mixers = (group.userData.mixers || []).concat(inst.mixer);
    if (S.cut) inst.group.visible = !S.cut.actorChars.has(p.character);    // loaded after a scene started
    group.add(inst.group);
  }
  applyMaterialOptions();
}

async function toggleCollision() {
  if (S.collision) { scene.remove(S.collision); disposeTree(S.collision); S.collision = null; }
  if (!S.opts.collision || S.kind !== 'level' || !S.rec.collision) return;
  const rec = S.rec;
  const g = await loadGLB(DATA + rec.collision.file).catch(() => null);
  if (!g || S.rec !== rec || !S.opts.collision) return;
  S.collision = g.scene; scene.add(S.collision);
}

function frameLevel(atStart) {
  const ps = S.levelDoc && S.levelDoc.playerStart;
  if (atStart && ps) {                     // start where the game puts Coraline, a few steps behind her
    const p = new THREE.Vector3().fromArray(ps.position), q = new THREE.Quaternion().fromArray(ps.rotation);
    const back = new THREE.Vector3(0, 0, -1).applyQuaternion(q).setY(0).normalize();
    fly.speed = 6;
    fly.lookFrom(p.clone().addScaledVector(back, 5).add(new THREE.Vector3(0, 2.6, 0)), p.clone().add(new THREE.Vector3(0, 1.2, 0)));
    return;
  }
  const world = S.root.getObjectByName('world') || S.root;
  S.root.updateMatrixWorld(true);
  const pts = [];
  world.traverse((o) => { if (o.isMesh) { o.geometry.computeBoundingSphere(); pts.push(o.geometry.boundingSphere.center.clone().applyMatrix4(o.matrixWorld)); } });
  const box = new THREE.Box3();
  if (!pts.length) box.setFromObject(world); else {
    const ax = (i) => pts.map((p) => p.getComponent(i)).sort((a, b) => a - b);
    const q = (arr, f) => arr[Math.min(arr.length - 1, Math.max(0, Math.round(f * (arr.length - 1))))];
    const xs = ax(0), ys = ax(1), zs = ax(2);
    box.min.set(q(xs, 0.03), q(ys, 0.03), q(zs, 0.03)); box.max.set(q(xs, 0.97), q(ys, 0.97), q(zs, 0.97));
  }
  const c = box.getCenter(new THREE.Vector3()), s = box.getSize(new THREE.Vector3());
  const r = Math.max(s.x, s.z, 4);
  fly.speed = Math.max(2, r / 18);
  fly.lookFrom(new THREE.Vector3(c.x + r * 0.35, box.max.y + r * 0.25, c.z + r * 0.55), c);
}

function applyGroupVisibility() {
  if (!S.root || S.kind !== 'level') return;
  const gp = S.root.getObjectByName('gameplay_objects'); if (gp) gp.visible = S.opts.gameplay;
  const up = S.root.getObjectByName('unplaced_objects'); if (up) up.visible = S.opts.unplaced;
  S.cellView = null;                              // re-run the map cell filter (applyMapCells) next frame
  if (S.sky) S.sky.visible = !!S.cut || S.opts.skyfree;
}

// Map cells (levelDoc.map): the game draws only the map objects of the cell the player is in and of the cells
// linked to it, so from the garden the house's interior sets (another cell) are not there. In cutscenes this
// follows the camera; in free flight only with "Current map cell only".
function cellGroups(map) {
  if (map._groups) return map._groups;
  const parent = map.cells.map((_, i) => i);
  const find = (i) => (parent[i] === i ? i : (parent[i] = find(parent[i])));
  map.cells.forEach((c, i) => { for (const j of c.links) parent[find(j)] = find(i); });
  const listed = new Set(); for (const s of map.objectSets) for (const k of s) listed.add(k);
  const filled = new Set(); map.cells.forEach((c, i) => { if (map.objectSets[c.objects].length) filled.add(find(i)); });
  return (map._groups = { find, listed, filled });
}
function activeCells(map, p) {
  const { find, filled } = cellGroups(map);
  const outside = (c) => Math.max(...c.planes.map(([x, y, z, d]) => x * p.x + y * p.y + z * p.z - d));
  const usable = map.cells.map((c, i) => i).filter((i) => filled.has(find(i)));    // empty cells load nothing
  let hit = usable.filter((i) => outside(map.cells[i]) <= 0.5);
  if (!hit.length) {                              // camera outside every cell: the nearest one
    let best = -1, bd = Infinity;
    for (const i of usable) { const o = outside(map.cells[i]); if (o < bd) { bd = o; best = i; } }
    if (best >= 0) hit = [best];
  }
  const roots = new Set(hit.map(find));
  return map.cells.map((_, i) => i).filter((i) => roots.has(find(i)));
}
function applyMapCells() {
  const map = S.levelDoc && S.levelDoc.map, world = S.root && S.root.getObjectByName('world');
  if (!world) return;
  const on = !!map && (!!S.cut || S.opts.loadedonly);
  const cells = on ? activeCells(map, camera.position) : null;
  const view = cells ? cells.join(',') : '';
  if (view === S.cellView) return;
  S.cellView = view;
  let keep = null;
  if (cells) { keep = new Set(); for (const i of cells) for (const k of map.objectSets[map.cells[i].objects]) keep.add(k); }
  const { listed } = map ? cellGroups(map) : { listed: new Set() };
  for (const n of world.children) {
    const k = n.userData && n.userData.key; if (!k) continue;
    const out = !!keep && listed.has(k) && !keep.has(k);
    if (out !== !!n.userData.cellHidden) { n.userData.cellHidden = out; n.visible = !out; }
  }
}

// Fog as the game sets it (FogZoneComponent): the zone the camera is in, else the engine default. With the
// sky, in cutscenes, and in free flight when "Sky and fog" is on.
const levelFog = new THREE.Fog(0x000000, 10, 400);
function applyFog() {
  const on = (!!S.cut || S.opts.skyfree) && S.levelDoc && S.levelDoc.fog;
  if (!on) { if (scene.fog) scene.fog = null; return; }
  const p = camera.position, f = S.levelDoc.fog;
  const z = (f.zones || []).find((z) => p.x >= z.min[0] && p.x <= z.max[0] && p.y >= z.min[1] && p.y <= z.max[1] && p.z >= z.min[2] && p.z <= z.max[2]) || f.default;
  levelFog.color.setRGB(z.color[0], z.color[1], z.color[2], THREE.SRGBColorSpace);
  levelFog.near = Math.max(0, z.start); levelFog.far = Math.max(levelFog.near + 1, z.end);
  if (scene.fog !== levelFog) scene.fog = levelFog;
}

// The game's sky (Skydome): a mesh drawn around the camera behind everything, without depth. Shown in
// cutscenes, and in free flight when "Sky and fog" is on.
// Most levels have one; Day 4's Other World changes to a plain dark one for the crawl and the climb.
const SKY_NAMES = { '10b154aa': 'Night sky', a103e366: 'Crawl and climb sky' };
const skiesOf = (rec) => rec.skies || (rec.sky ? [rec.sky] : []);
async function loadSky(rec, sky) {
  if (!sky) return;
  S.skyRec = sky;
  const g = await loadGLB(DATA + sky.file).catch(() => null);
  if (!g || S.rec !== rec || S.skyRec !== sky) return;
  if (S.sky) { skyScene.remove(S.sky); disposeTree(S.sky); }
  S.sky = g.scene; S.sky.name = 'sky';
  prepareMaterials(S.sky);
  S.sky.traverse((o) => {                       // drawn in its own pass before the level (see the render loop)
    o.frustumCulled = false;
    if (o.isMesh) for (const m of [].concat(o.material)) { m.depthTest = false; m.depthWrite = false; m.side = THREE.DoubleSide; m.fog = false; }
  });
  skyScene.add(S.sky);
  applyGroupVisibility();
}

const raycaster = new THREE.Raycaster();
fly.onClick = (e) => {
  if (S.kind !== 'level') return;
  const r = canvas.getBoundingClientRect();
  const p = new THREE.Vector2(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1);
  raycaster.setFromCamera(p, camera);
  const targets = [S.root, S.placed].filter(Boolean);
  const hits = raycaster.intersectObjects(targets, true).filter((h) => isVisible(h.object));
  pick(hits.length ? hits[0].object : null);
};
fly.onLook = () => { if (S.cut && S.opts.cutcam) { S.opts.cutcam = false; buildToolbar(); } };

function isVisible(o) { for (; o; o = o.parent) if (!o.visible) return false; return true; }

function pick(obj) {
  if (S.pickBox) { scene.remove(S.pickBox); S.pickBox = null; }
  let node = obj;
  while (node && !(node.userData && node.userData.key && node.userData.kind)) node = node.parent;   // meshes carry a key too
  if (!node) { $('info').style.display = 'none'; return; }
  S.pickBox = new THREE.BoxHelper(node, 0xffd166); scene.add(S.pickBox);
  const u = node.userData, wp = node.getWorldPosition(new THREE.Vector3());
  const chain = []; for (let p = node.parent; p && p !== S.root; p = p.parent) if (p.userData && p.userData.key) chain.push(p.name);
  const rows = [['key', u.key], ['kind', `${u.kind} (type ${u.type})`], ['archetype', u.archetype], ['meshes', (u.meshes || []).join(', ')],
    ['activation', u.activation], ['animated', u.animated ? (S.ambient && S.ambient.objects.has(u.key) ? 'yes (ambient)' : 'when triggered (scenes / scripts)') : null], ['parent', chain.join(' › ')],
    ['position', `${wp.x.toFixed(2)}, ${wp.y.toFixed(2)}, ${wp.z.toFixed(2)}`]].filter((r) => r[1]);
  const info = $('info');
  info.innerHTML = `<h3>${esc(node.name)}</h3><table>${rows.map((r) => `<tr><td>${r[0]}</td><td>${esc(r[1])}</td></tr>`).join('')}</table>
    <div style="margin-top:8px;display:flex;gap:6px"><button id="pk-focus">Fly to</button><button id="pk-hide">Hide</button><button id="pk-export" title="Save this object as a .glb file">Export</button><button id="pk-close">Close</button></div>`;
  info.style.display = 'block';
  $('pk-close').onclick = () => pick(null);
  $('pk-export').onclick = () => exportObject(node);
  $('pk-hide').onclick = () => { node.visible = false; pick(null); };
  $('pk-focus').onclick = () => {
    const b = new THREE.Box3().setFromObject(node), c = b.getCenter(new THREE.Vector3());
    const d = Math.max(1.5, b.getSize(new THREE.Vector3()).length() * 1.2);
    const dir = new THREE.Vector3().subVectors(camera.position, c).normalize();
    fly.lookFrom(c.clone().addScaledVector(dir, d), c);
  };
}

// ------------------------------------------------------------------ cutscenes
function lerpTrack(tr, t, out, quat) {
  const T = tr.t, V = tr.v, n = T.length;
  const scalar = !out.isVector3 && !out.isQuaternion;
  if (t <= T[0]) return scalar ? V[0][0] : out.fromArray(V[0]);
  if (t >= T[n - 1]) return scalar ? V[n - 1][0] : out.fromArray(V[n - 1]);
  let lo = 0, hi = n - 1;
  while (hi - lo > 1) { const m = (lo + hi) >> 1; if (T[m] <= t) lo = m; else hi = m; }
  const f = (t - T[lo]) / Math.max(1e-9, T[hi] - T[lo]);
  if (quat) { const a = new THREE.Quaternion().fromArray(V[lo]), b = new THREE.Quaternion().fromArray(V[hi]); return out.copy(a.slerp(b, f)); }
  if (out.isVector3) return out.fromArray(V[lo]).lerp(new THREE.Vector3().fromArray(V[hi]), f);
  return V[lo][0] + (V[hi][0] - V[lo][0]) * f;
}
const scalarAt = (tr, t) => lerpTrack(tr, t, {}, false);

async function playCutscene(sc) {
  stopWalk();
  stopCutscene();
  if (S.kind !== 'level') return;
  progress(`Loading ${sc.name}…`, 0.2);
  const cut = { sc, t: 0, playing: true, actors: [], cams: sc.cameras, voice: [], group: new THREE.Group(), duration: sc.duration };
  cut.camStart = Math.min(...sc.cameras.flatMap((c) => Object.values(c.tracks).map((tr) => tr.t[0])), Infinity);
  if (!isFinite(cut.camStart)) cut.camStart = 0;
  for (const a of sc.actors) {
    const cid = a.character === 'character_player' ? S.outfit : a.character;
    const ch = cid ? await loadCharacter(cid).catch(() => null) : null;
    if (!ch) continue;
    const inst = instantiate(ch);
    attachProps(inst, a.attachments);
    inst.group.position.fromArray(a.start); inst.group.quaternion.fromArray(a.rotation);
    const seq = a.clips.map((c) => ({ ...c, clip: ch.byKey.get(c.key) || ch.clips.find((x) => x.name === c.name) }));
    cut.actors.push({ rec: a, ...inst, seq, current: null });
    cut.group.add(inst.group);
    for (const v of a.voice) {
      if (v.time == null || !v.sample) continue;
      cut.voice.push({ time: v.time, sample: v.sample, who: actorName(a), audio: null, dur: 4 });
    }
  }
  for (const snd of sc.sounds || []) {
    const f = effectFile(snd.samples);
    if (f) cut.voice.push({ time: snd.time, sample: snd.samples[0], who: null, sfx: true, audio: null, dur: f.rec.seconds, url: f.url });
  }
  cut.voice.sort((x, y) => x.time - y.time);
  loadVoiceAudio(cut);
  // level objects the scene moves (doors, props): grouped per object, in time order
  // objects the scene's scripts move: they leave ambient control while the scene runs
  cut.objects = objectGroups(sc.objects);
  // objects the scene removes ('destroy': picked beets, a vine once it has grown)
  cut.hides = (sc.hides || []).map((h) => ({ time: h.time, node: S.nodeByKey && S.nodeByKey.get(h.object) })).filter((h) => h.node);
  cut.actorChars = new Set(sc.actors.map((a) => a.character));
  progress(null);
  S.cut = cut;
  applyGroupVisibility();
  scene.add(cut.group);
  setPlacedForScene(cut);
  applyMaterialOptions();
  S.opts.cutcam = sc.cameras.length > 0;
  $('timeline').style.display = 'flex';
  $('tl-name').textContent = `${sc.name} · ${sc.actors.map(actorName).join(', ') || 'camera only'}`;
  $('tl-play').textContent = 'Pause';
  buildToolbar(); renderList(); updateHelp();
  seekCutscene(0);
}

const CHAR_NAMES = { character_player: 'Coraline' };
function actorName(a) {
  if (a.labelName && !/^[0-9a-f]{8}$/.test(a.labelName)) return a.labelName;
  return CHAR_NAMES[a.character] || (a.character || '?').replace(/^character_/, '').replace(/_/g, ' ');
}

// placed NPCs who perform in the scene are hidden (the actor replaces them); everyone else stays
function setPlacedForScene(cut) {
  if (!S.placed) return;
  for (const g of S.placed.children) g.visible = !cut || !cut.actorChars.has(g.userData.archetype);
}

function effectFile(samples) {
  for (const name of samples || []) {
    for (const [idx, folder] of [[S.levelAudio, S.rec.id], [S.globalAudio, 'global']]) {
      const r = (idx || []).find((x) => x.kind === 'effects' && x.name.toLowerCase() === name.toLowerCase());
      if (r) return { url: `${DATA}audio/${folder}/${r.file}`, rec: r };
    }
  }
  return null;
}

// event list -> Map(object key -> {targets, events}); an animator plays its object's whole subtree
function objectGroups(events) {
  const groups = new Map();
  for (const ev of events || []) {
    if (!groups.has(ev.object)) {
      const node = S.nodeByKey && S.nodeByKey.get(ev.object), targets = [];
      if (node) node.traverse((o) => {
        const a = o.userData && o.userData.key && S.objByKey.get(o.userData.key);
        if (a && !targets.some((x) => x.action === a)) {
          const ud = a.getClip().userData || {};
          targets.push({ action: a, start: ud.start || 0, dur: a.getClip().duration });
        }
      });
      if (!targets.length) continue;
      groups.set(ev.object, { targets, events: [] });
    }
    groups.get(ev.object).events.push(ev);
  }
  return groups;
}

// clock time -> object track time, following the game's AnimatorComponent (fractions of the track)
function poseObjects(cut, t, skip) {
  for (const [key, { targets, events }] of cut.objects) {
    if (skip && skip.has(key)) continue;
    const D = events[0].trackSeconds || targets[0].dur;
    let pos = null;                         // track fraction; null = rest pose
    for (const ev of events) {
      if (ev.time > t) break;
      const start = ev.from != null ? ev.from : (pos ?? 0);
      const el = (t - ev.time) / Math.max(D, 1e-6);
      if (ev.mode === 'set') pos = ev.to;
      else if (ev.mode === 'loop') pos = (start + el) % 1;
      else pos = ev.to >= start ? Math.min(ev.to, start + el) : Math.max(ev.to, start - el);
    }
    if (pos == null) { for (const x of targets) x.action.stop(); continue; }
    const secs = pos * D + (events[0].trackStart || 0);
    for (const x of targets) {
      if (!x.action.isRunning()) { x.action.reset(); x.action.play(); }
      x.action.paused = true; x.action.time = Math.min(Math.max(0, secs - x.start), x.dur);
    }
  }
  S.mixer.update(0);
}

function voiceFile(sample, lang) {
  const idx = S.levelAudio || [];
  const r = idx.find((x) => x.kind === 'voice' && x.language === lang && x.name === sample) || idx.find((x) => x.kind === 'voice' && x.name === sample);
  return r ? { url: `${DATA}audio/${S.rec.id}/${r.file}`, rec: r } : null;
}

function loadVoiceAudio(cut) {
  for (const v of cut.voice) {
    if (v.sfx) { if (!v.audio) { v.audio = new Audio(v.url); v.audio.preload = 'auto'; } continue; }
    if (v.audio) { v.audio.pause(); v.audio = null; }
    const f = voiceFile(v.sample, S.lang);
    if (!f) continue;
    v.audio = new Audio(f.url); v.audio.preload = 'auto';
    v.dur = f.rec.seconds; v.subtitle = f.rec.subtitle || '';
  }
}

function stopCutscene() {
  const cut = S.cut; if (!cut) return;
  for (const v of cut.voice) if (v.audio) v.audio.pause();
  scene.remove(cut.group);
  for (const { targets } of (cut.objects || new Map()).values()) for (const x of targets) x.action.stop();
  for (const h of cut.hides || []) h.node.visible = !h.node.userData.cellHidden;
  S.cut = null;
  applyGroupVisibility();
  setPlacedForScene(null);
  applyObjectAnims();
  $('subs').style.display = 'none';
  if (S.kind === 'level') { $('timeline').style.display = 'none'; fly.syncFromCamera(); }
  buildToolbar(); renderList();
}

function seekCutscene(t) {
  const cut = S.cut; if (!cut) return;
  cut.t = Math.max(0, Math.min(t, cut.duration));
  for (const v of cut.voice) {
    if (!v.audio) continue;
    const local = cut.t - v.time;
    if (cut.playing && local >= 0 && local < v.dur) { try { v.audio.currentTime = local; v.audio.play().catch(() => {}); } catch (e) {} v.started = true; }
    else { v.audio.pause(); v.started = local >= v.dur; }
  }
  poseCutscene();
}

function poseCutscene() {
  const cut = S.cut, t = cut.t;
  for (const a of cut.actors) {
    let item = null;
    for (const s of a.seq) if (s.clip && t >= s.start) item = s;
    if (!item) item = a.seq.find((s) => s.clip);
    if (item !== a.current) { a.mixer.stopAllAction(); a.current = item; if (item) { a.action = a.mixer.clipAction(item.clip); a.action.play(); a.action.paused = true; } }
    if (item && a.action) { a.action.time = Math.min(Math.max(0, t - item.start), item.clip.duration); a.mixer.update(0); }
    let vis = !a.rec.hiddenAtStart;
    for (const x of a.rec.renderToggles) if (x <= t) vis = !vis;
    a.group.visible = vis;
  }
  if (cut.objects && cut.objects.size) poseObjects(cut, t);
  for (const h of cut.hides) h.node.visible = t < h.time && !h.node.userData.cellHidden;
  if (S.opts.cutcam && cut.cams.length) applyCutCamera(t + cut.camStart);
  // subtitles
  const sub = $('subs');
  const cur = cut.voice.filter((v) => !v.sfx).map((v) => [v, subtitleAt(v.subtitle, t - v.time, v.dur)]).filter(([v, s]) => s != null);
  if (S.opts.subtitles && cur.length) {
    sub.innerHTML = cur.map(([v, s]) => `<b>${esc(v.who)}:</b> ${esc(s || '(' + v.sample + ')')}`).join('<br>');
    sub.style.display = 'block';
  } else sub.style.display = 'none';
  $('tl-range').value = String(Math.round((t / Math.max(cut.duration, 1e-6)) * 1000));
  $('tl-time').textContent = `${t.toFixed(2)} / ${cut.duration.toFixed(2)} s`;
}


// Subtitle text carries the game's pacing: 'part one{3} part two[7]' = show part one for 3 s, total 7 s.
function parseSubtitle(text) {
  const m = /\[([\d.]+)\]\s*$/.exec(text || ''); const total = m ? Number(m[1]) : null;
  const body = (text || '').replace(/\[[\d.]+\]\s*$/, '');
  const parts = body.split(/\{([\d.]+)\}/); const segs = [];
  for (let i = 0; i < parts.length; i += 2) segs.push({ text: parts[i].trim(), dur: i + 1 < parts.length ? Number(parts[i + 1]) : null });
  return { segs, total };
}
function subtitleAt(text, local, audioDur) {
  if (local < 0) return null;
  if (!text) return local < audioDur ? '' : null;
  const { segs, total } = parseSubtitle(text);
  const end = Math.max(total ?? 0, audioDur, segs.reduce((a, s) => a + (s.dur || 0), 0));
  if (local >= end) return null;
  let t = 0;
  for (const s of segs) { if (s.dur == null || local < t + s.dur) return s.text; t += s.dur; }
  return segs[segs.length - 1].text;
}
const cleanSubtitle = (text) => parseSubtitle(text).segs.map((s) => s.text).join(' ');

const _v1 = new THREE.Vector3(), _v2 = new THREE.Vector3(), _q = new THREE.Quaternion(), _pq = new THREE.Quaternion();
function applyCutCamera(t) {
  const cams = S.cut.cams;
  let cam = cams.find((c) => !c.tracks.on || scalarAt(c.tracks.on, t) !== 0) || cams[0];
  _pq.fromArray(cam.parentRotation);
  const ppos = new THREE.Vector3().fromArray(cam.parentPosition);
  const eye = cam.tracks.eye ? lerpTrack(cam.tracks.eye, t, _v1, false) : _v1.fromArray(cam.eye);
  eye.applyQuaternion(_pq).add(ppos);
  camera.position.copy(eye);
  if (cam.mode === 'quaternion' && (cam.tracks.rotation || cam.rotation)) {
    if (cam.tracks.rotation) lerpTrack(cam.tracks.rotation, t, _q, true); else _q.fromArray(cam.rotation);
    camera.quaternion.copy(_pq).multiply(_q);
  } else {
    const tgt = cam.tracks.target ? lerpTrack(cam.tracks.target, t, _v2, false) : _v2.fromArray(cam.target);
    tgt.applyQuaternion(_pq).add(ppos);
    camera.up.set(0, 1, 0);
    camera.lookAt(tgt);
    const roll = cam.tracks.roll ? scalarAt(cam.tracks.roll, t) : 0;
    if (roll) camera.rotateZ(roll);
  }
  const fovH = cam.tracks.fov ? scalarAt(cam.tracks.fov, t) : cam.fovH;
  const vfov = THREE.MathUtils.radToDeg(fovH / (cam.aspect || 1.333));
  if (Math.abs(camera.fov - vfov) > 1e-3) { camera.fov = vfov; camera.updateProjectionMatrix(); }
}

function resetCameraFov() { if (camera.fov !== 55) { camera.fov = 55; camera.updateProjectionMatrix(); } }

function tickCutscene(dt) {
  const cut = S.cut;
  if (!cut.playing || S.scrubbing) return;
  const speed = Number($('tl-speed').value);
  const prev = cut.t;
  cut.t += dt * speed;
  for (const v of cut.voice) {
    if (v.audio && !v.started && prev <= v.time && cut.t >= v.time) { v.audio.currentTime = 0; v.audio.playbackRate = speed; v.audio.play().catch(() => {}); v.started = true; }
  }
  if (cut.t >= cut.duration) {
    cut.t = cut.duration; cut.playing = false; $('tl-play').textContent = 'Replay';
  }
  poseCutscene();
}

// ------------------------------------------------------------------ characters tab
async function openCharacter(rec) {
  clearScene(); setView('canvas'); S.rec = rec;
  progress(`Loading ${rec.id}…`, 0.3);
  let ch;
  try { ch = await loadCharacter(rec.id); } catch (e) { progress(null); showError(`Could not load ${rec.file}: ${e.message || e}`); return; }
  progress(null);
  const inst = instantiate(ch);
  S.root = inst.group; S.kind = 'character';
  applyMaterialOptions();
  scene.add(S.root);
  scene.background = new THREE.Color(0x1d2230);
  S.mixer = inst.mixer;
  S.clips = ch.clips;
  S.skelHelper = new THREE.SkeletonHelper(inst.obj); S.skelHelper.visible = S.opts.skeleton; scene.add(S.skelHelper);
  const box = new THREE.Box3().setFromObject(S.root, true);
  const size = box.getSize(new THREE.Vector3()), c = box.getCenter(new THREE.Vector3());
  const h = Math.max(size.y, size.x, size.z, 0.5);
  S.grid = new THREE.GridHelper(h * 4, 16, 0x3a4256, 0x2a3040); S.grid.position.y = box.min.y; scene.add(S.grid);
  fly.enabled = false; orbit.enabled = true;
  orbit.target.copy(c); camera.position.set(c.x + h * 0.9, c.y + h * 0.35, c.z + h * 1.6); orbit.update();
  buildToolbar(); renderList();
  $('stats').innerHTML = `${esc(rec.id)} · ${rec.bones} bones · ${fmtN(rec.triangles)} triangles · ${S.clips.length} clips · from ${esc(rec.level)}`;
  updateHelp();
  const idle = idleClip(S.clips);
  if (idle) playClip(idle);
}

function playClip(clip) {
  if (!S.mixer) return;
  S.mixer.stopAllAction();
  resetPose();
  S.clip = clip;
  S.action = S.mixer.clipAction(clip);
  S.action.reset(); S.action.setLoop(THREE.LoopRepeat); S.action.timeScale = Number($('tl-speed').value);
  S.action.play(); S.action.paused = !S.playing;
  $('timeline').style.display = 'flex';
  $('tl-name').textContent = clip.name; $('tl-name').title = clip.name;
  document.querySelectorAll('.item.clip').forEach((n) => n.classList.toggle('sel', n.dataset.name === clip.name));
}

const bindPose = new WeakMap();
function resetPose() {
  if (!S.root) return;
  S.root.traverse((o) => {
    if (!o.isBone) return;
    let p = bindPose.get(o);
    if (!p) { p = { p: o.position.clone(), q: o.quaternion.clone(), s: o.scale.clone() }; bindPose.set(o, p); return; }
    o.position.copy(p.p); o.quaternion.copy(p.q); o.scale.copy(p.s);
  });
}

$('tl-play').onclick = () => {
  if (S.cut) {
    const cut = S.cut;
    if (!cut.playing && cut.t >= cut.duration) cut.t = 0;
    cut.playing = !cut.playing; $('tl-play').textContent = cut.playing ? 'Pause' : 'Play';
    seekCutscene(cut.t); return;
  }
  S.playing = !S.playing; $('tl-play').textContent = S.playing ? 'Pause' : 'Play';
  if (S.action) S.action.paused = !S.playing;
};
$('tl-speed').oninput = () => { if (S.action) S.action.timeScale = Number($('tl-speed').value); };
$('tl-range').addEventListener('pointerdown', () => { S.scrubbing = true; });
window.addEventListener('pointerup', () => { if (S.scrubbing && S.cut) seekCutscene(S.cut.t); S.scrubbing = false; });
$('tl-range').oninput = () => {
  const f = Number($('tl-range').value) / 1000;
  if (S.cut) { S.cut.t = f * S.cut.duration; for (const v of S.cut.voice) if (v.audio) v.audio.pause(); poseCutscene(); return; }
  if (!S.action || !S.clip) return;
  S.action.time = f * S.clip.duration; S.mixer.update(0);
};

// ------------------------------------------------------------------ export
function toast(msg) {
  progress(msg, 1); clearTimeout(toast.t); toast.t = setTimeout(() => progress(null), 5000);
}

function saveAs(href, name) {
  const a = el('a'); a.href = href; a.download = name; document.body.appendChild(a); a.click(); a.remove();
}
function saveBlob(parts, name, type) {
  const url = URL.createObjectURL(new Blob(parts, { type }));
  saveAs(url, name); setTimeout(() => URL.revokeObjectURL(url), 60000);
}

async function fetchBytes(url) {
  const r = await fetch(url); if (!r.ok) throw new Error(`${url}: ${r.status}`);
  return new Uint8Array(await r.arrayBuffer());
}

let exporting = false;
async function runExport(label, job) {           // one export at a time; errors are shown, not lost
  if (exporting) return;
  exporting = true; clearTimeout(toast.t); progress(label, 0);
  await sleep(0);
  try { toast(`Saved ${await job((f) => progress(label, f))}`); } catch (e) { toast(`Export failed: ${e.message || e}`); }
  exporting = false;
}

// files: [{ url, name }] fetched a few at a time into one zip
function exportZip(files, zipName) {
  return runExport(`Packing ${fmtN(files.length)} files…`, async (step) => {
    const out = new Array(files.length); let next = 0, done = 0;
    await Promise.all(Array.from({ length: 8 }, async () => {
      while (next < files.length) {
        const i = next++;
        out[i] = { name: files[i].name, data: await fetchBytes(files[i].url) };
        step(++done / files.length);
      }
    }));
    saveBlob(zipParts(out), zipName, 'application/zip');
    return zipName;
  });
}

// Ticked clips, kept per skeleton: Coraline's outfits share theirs
const ticks = new Map();
const tickedFor = (rec) => { const k = rec.animations || rec.id; if (!ticks.has(k)) ticks.set(k, new Set()); return ticks.get(k); };
const tickedClips = () => { const t = tickedFor(S.rec); return S.clips.filter((c) => t.has(c.name)).map((c) => c.name); };

function exportCharacter() {
  const rec = S.rec, names = tickedClips(), base = safeName(rec.id.replace(/^character_/, 'coraline_'));
  const each = S.exportEach && names.length > 1;
  return runExport(`Exporting ${charTitle(rec.id)}…`, async (step) => {
    const [char, anims] = await Promise.all([fetchBytes(DATA + rec.file), names.length && rec.animations ? fetchBytes(DATA + rec.animations) : null]);
    if (!each) {
      const name = `${base}${names.length === 1 ? '_' + safeName(names[0]) : ''}.glb`;
      saveBlob([characterWithClips(char, anims, names)], name, 'model/gltf-binary');
      return name;
    }
    const files = [];
    for (const n of names) {
      files.push({ name: `${base}_${safeName(n)}.glb`, data: characterWithClips(char, anims, [n]) });
      step(files.length / names.length); await sleep(0);
    }
    saveBlob(zipParts(files), `${base}_animations.zip`, 'application/zip');
    return `${base}_animations.zip`;
  });
}

function exportObject(node) {
  const rec = S.rec, index = S.nodeIndex(node), name = `${safeName(rec.id)}_${safeName(node.name)}.glb`;
  return runExport(`Exporting ${node.name}…`, async () => {
    if (index == null) throw new Error('this object is not part of the map file');
    saveBlob([extractNode(await fetchBytes(DATA + rec.file), index)], name, 'model/gltf-binary');
    return name;
  });
}

// What the game uses some of Coraline's clips for, where the name doesn't say: her jump button plays the ledge
// moves of her table in player.ddf (ledge_in, ledge_pullup, and ledge_pullup_fail when no ledge is in reach).
// Shown in the clip list and found by the filter, so searching "jump" finds her jump.
const CLIP_USE = { pullup_02: 'jump on the spot', pullup_in_01: 'jump to a ledge, part 1', pullup_01: 'jump to a ledge, part 2 (climbs up)',
  fall_01: 'in the air', landstand_01: 'landing, standing', landwalk_01: 'landing, walking', landrun_01: 'landing, running' };
const clipUse = (c) => (OUTFITS[S.rec.id] && CLIP_USE[c.name]) || '';
const clipMatches = (c, q) => !q || `${c.name} ${clipUse(c)}`.toLowerCase().includes(q);

// The panel above a character's clip list
function exportPanel(shown) {
  const box = el('div', 'export'), t = tickedFor(S.rec);
  const basics = ['idle', 'walk', 'run'].map((k) => pickClip(S.clips, k)).filter(Boolean);
  const row = el('div', 'row'), hint = el('div', 'hint');
  const btn = (label, title, fn) => { const b = el('button', null, label); b.title = title; b.onclick = () => { const y = $('list').scrollTop; fn(); renderList(); $('list').scrollTop = y; }; row.append(b); return b; };
  if (basics.length) btn('Idle / walk / run', `Tick only ${basics.map((c) => c.name).join(', ')}`, () => { t.clear(); basics.forEach((c) => t.add(c.name)); });
  btn($('search').value.trim() ? 'Tick shown' : 'Tick all', 'Tick every animation in the list below', () => shown.forEach((c) => t.add(c.name)));
  btn('None', 'Untick everything', () => t.clear());
  const mode = select({ one: 'All in one .glb', each: 'One .glb per animation (.zip)' }, S.exportEach ? 'each' : 'one', (v) => { S.exportEach = v === 'each'; });
  const go = el('button', 'primary'); go.onclick = exportCharacter;
  box.refresh = () => {
    const names = tickedClips(), n = names.length;
    hint.textContent = !n ? 'Tick the animations to include. Click a name to preview it.'
      : `Ticked: ${names.slice(0, 5).join(', ')}${n > 5 ? ` and ${n - 5} more` : ''}`;
    hint.title = names.join('\n');
    go.textContent = n ? `Export character + ${n} animation${n > 1 ? 's' : ''}` : 'Export character without animations';
    mode.disabled = n < 2;
  };
  box.append(el('div', 'h', 'Export'), hint, row, mode, go);
  box.refresh();
  return box;
}

// ------------------------------------------------------------------ textures
const shownTextures = () => {
  const q = $('search').value.trim().toLowerCase();
  return S.texIndex.filter((t) => t.file && (!q || `${t.key} ${t.name || ''} ${t.source}`.toLowerCase().includes(q)));
};

async function openTextures(folderRec) {
  clearScene(); setView('tex'); S.rec = folderRec; S.texFolder = folderRec.folder;
  $('texgrid').innerHTML = '';
  try { S.texIndex = await fetchJSON(DATA + folderRec.index); } catch (e) { showError(`Could not load ${folderRec.index}`); return; }
  buildToolbar(); renderTextures();
  $('stats').innerHTML = `${esc(folderRec.folder)} · ${fmtN(folderRec.images)} images`;
  updateHelp();
}

function renderTextures() {
  const grid = $('texgrid'); grid.innerHTML = '';
  const frag = document.createDocumentFragment();
  const shown = shownTextures();
  updateZipButton(shown.length);
  for (const t of shown) {
    const tile = el('div', 'tile');
    const box = el('div', 'img'); const img = el('img'); img.loading = 'lazy'; img.alt = t.key;
    img.src = `${DATA}textures/${S.texFolder}/${t.file}`; box.appendChild(img); tile.appendChild(box);
    tile.appendChild(el('div', 'cap', `${esc(t.name || t.key)} · ${t.width}×${t.height}`));
    tile.onclick = () => showTexture(t);
    frag.appendChild(tile);
  }
  grid.appendChild(frag);
}

function showTexture(t) {
  $('modal-img').src = `${DATA}textures/${S.texFolder}/${t.file}`;
  const rows = [['key', t.key], ['name', t.name || '—'], ['size', `${t.width} × ${t.height}`], ['alpha', t.alpha],
    ['wrap', `${t.wrapS ? 'repeat' : 'clamp'} / ${t.wrapT ? 'repeat' : 'clamp'}`], ['animated', t.animated ? 'yes' : 'no'],
    ['source', `${t.source} #${t.index}`], ['file', t.file]];
  $('modal-info').innerHTML = `<table>${rows.map((r) => `<tr><td>${r[0]}</td><td>${esc(r[1])}</td></tr>`).join('')}</table>
    <p><a href="${DATA}textures/${S.texFolder}/${t.file}" download style="color:var(--accent)">Download PNG</a></p>`;
  $('modal').style.display = 'flex';
}
$('modal').onclick = () => { $('modal').style.display = 'none'; };

// ------------------------------------------------------------------ audio tab
const player = new Audio();
let playingBtn = null;
function stopSound() { player.pause(); if (playingBtn) { playingBtn.textContent = '▶'; playingBtn = null; } }
player.onended = () => stopSound();

async function openAudio(rec) {
  clearScene(); setView('audio'); S.rec = rec; S.audioFolder = rec.folder;
  try { S.audioIndex = await fetchJSON(DATA + rec.index); } catch (e) { showError(`Could not load ${rec.index}`); return; }
  buildToolbar(); renderAudio();
  $('stats').innerHTML = `${esc(rec.folder)} · ${fmtN(rec.sounds)} sounds · ${fmtT(rec.seconds)}`;
  updateHelp();
}

function shownSounds() {
  const q = $('search').value.trim().toLowerCase();
  const kind = S.audioKind || 'all', lang = S.audioLang || 'all';
  return S.audioIndex.filter((r) => !r.error && (kind === 'all' || r.kind === kind) &&
    (r.kind !== 'voice' || lang === 'all' || r.language === lang) &&
    (!q || `${r.name} ${r.bank} ${r.subtitle || ''}`.toLowerCase().includes(q)));
}

function renderAudio() {
  const box = $('audioview'); box.innerHTML = '';
  const frag = document.createDocumentFragment();
  const shown = shownSounds();
  updateZipButton(shown.length);
  for (const r of shown.slice(0, 1500)) {
    const row = el('div', 'snd');
    const b = el('button', null, '▶');
    b.onclick = () => {
      if (playingBtn === b) { stopSound(); return; }
      stopSound(); player.src = `${DATA}audio/${S.audioFolder}/${r.file}`; player.play(); b.textContent = '■'; playingBtn = b;
    };
    const mid = el('div', null, `<div class="n">${esc(r.name)}</div><div class="s">${esc(cleanSubtitle(r.subtitle))}</div>`);
    const meta = el('div', 'meta', `${r.kind}${r.language ? ' · ' + r.language : ''} · ${r.seconds.toFixed(1)} s · ${r.rate} Hz${r.channels > 1 ? ' stereo' : ''}${r.loop ? ' · loop' : ''}
      · <a href="${DATA}audio/${S.audioFolder}/${r.file}" download style="color:var(--accent)">wav</a>`);
    row.append(b, mid, meta); frag.appendChild(row);
  }
  box.appendChild(frag);
}

// ------------------------------------------------------------------ video tab (MJPEG AVI player)
const V = { rec: null, frames: [], buf: null, audio: null, raf: 0, fps: 30, last: -1, decoding: false, playing: false };

function parseAvi(buf) {
  const dv = new DataView(buf); const u8 = new Uint8Array(buf);
  const fourcc = (o) => String.fromCharCode(u8[o], u8[o + 1], u8[o + 2], u8[o + 3]);
  let o = 12, movi = -1; const frames = [];
  while (o + 8 <= buf.byteLength) {
    const id = fourcc(o), size = dv.getUint32(o + 4, true);
    if (id === 'LIST' && fourcc(o + 8) === 'movi') { movi = o + 8; o += 8 + size + (size & 1); continue; }
    if (id === 'idx1') {
      for (let p = o + 8; p + 16 <= o + 8 + size; p += 16) {
        if (fourcc(p) === '00dc') frames.push([movi + dv.getUint32(p + 8, true) + 8, dv.getUint32(p + 12, true)]);
      }
    }
    o += 8 + size + (size & 1);
  }
  return frames;
}

async function openVideo(rec) {
  clearScene(); setView('video'); S.rec = rec; V.rec = rec;
  progress(`Loading ${rec.id}…`, 0);
  const resp = await fetch(DATA + 'video/' + rec.file);
  const total = Number(resp.headers.get('content-length')) || rec.bytes;
  const reader = resp.body.getReader(); const chunks = []; let got = 0;
  for (;;) { const { done, value } = await reader.read(); if (done) break; chunks.push(value); got += value.length; progress(`Loading ${rec.id}…`, got / total); }
  const buf = new Uint8Array(got); let p = 0; for (const c of chunks) { buf.set(c, p); p += c.length; }
  progress(null);
  if (V.rec !== rec) return;
  V.buf = buf.buffer; V.frames = parseAvi(V.buf); V.fps = rec.fps; V.last = -1;
  const cv = $('vcanvas'); cv.width = rec.width; cv.height = rec.height;
  V.audio = rec.audioFile ? new Audio(DATA + 'video/' + rec.audioFile) : null;
  V.t0 = performance.now(); V.pausedAt = 0; V.playing = false;
  $('stats').innerHTML = `${esc(rec.id)} · ${rec.width}×${rec.height} · ${rec.fps} fps · ${rec.frames} frames · ${rec.duration}s · ${esc(rec.language)}`;
  drawFrame(0); buildToolbar(); updateHelp();
  toggleVideo();
}

function videoTime() { return V.audio ? V.audio.currentTime : (V.playing ? (performance.now() - V.t0) / 1000 : V.pausedAt); }
async function drawFrame(i) {
  if (!V.frames.length || V.decoding || i === V.last) return;
  i = Math.max(0, Math.min(V.frames.length - 1, i));
  V.decoding = true;
  const [off, size] = V.frames[i];
  try {
    const bmp = await createImageBitmap(new Blob([new Uint8Array(V.buf, off, size)], { type: 'image/jpeg' }));
    $('vcanvas').getContext('2d').drawImage(bmp, 0, 0); bmp.close(); V.last = i;
  } catch (e) { V.last = i; }
  V.decoding = false;
}
function videoLoop() {
  if (!V.rec) return;
  const t = videoTime();
  drawFrame(Math.floor(t * V.fps));
  const dur = V.rec.duration;
  if (!V.scrub) $('v-range').value = String(Math.round((t / dur) * 1000));
  $('v-time').textContent = `${fmtT(t)} / ${fmtT(dur)}`;
  if (V.playing && t >= dur) { V.playing = false; $('v-play').textContent = 'Play'; }
  V.raf = requestAnimationFrame(videoLoop);
}
function toggleVideo() {
  if (!V.rec) return;
  V.playing = !V.playing; $('v-play').textContent = V.playing ? 'Pause' : 'Play';
  if (V.audio) { if (V.playing) { if (V.audio.ended) V.audio.currentTime = 0; V.audio.play(); } else V.audio.pause(); }
  else if (V.playing) V.t0 = performance.now() - V.pausedAt * 1000; else V.pausedAt = videoTime();
  cancelAnimationFrame(V.raf); V.raf = requestAnimationFrame(videoLoop);
}
function stopVideo() { if (V.audio) V.audio.pause(); V.audio = null; V.rec = null; V.buf = null; V.frames = []; cancelAnimationFrame(V.raf); }
$('v-play').onclick = toggleVideo;
$('v-range').addEventListener('pointerdown', () => { V.scrub = true; });
$('v-range').addEventListener('pointerup', () => { V.scrub = false; });
$('v-range').oninput = () => {
  if (!V.rec) return;
  const t = (Number($('v-range').value) / 1000) * V.rec.duration;
  if (V.audio) V.audio.currentTime = t; else { V.pausedAt = t; V.t0 = performance.now() - t * 1000; }
  V.last = -1;
};

// ------------------------------------------------------------------ walk mode: explore a level as any character
// Movement and collision run here (the game's walk cycles are in place); the level's own collision mesh
// (ICS hulls + grids, levels/<id>_collision.glb) is bucketed into a 2D grid for fast queries.
class CollisionGrid {
  // sources: [{ root, skip(object) -> true to leave out that object and everything under it }]
  constructor(sources, cell = 2) {
    const tris = [], v = new THREE.Vector3();
    const add = (o) => {
      const pos = o.geometry.attributes.position, idx = o.geometry.index;
      const n = idx ? idx.count : pos.count;
      for (let i = 0; i + 2 < n; i += 3) for (let k = 0; k < 3; k++) {
        v.fromBufferAttribute(pos, idx ? idx.getX(i + k) : i + k).applyMatrix4(o.matrixWorld);
        tris.push(v.x, v.y, v.z);
      }
    };
    for (const { root, skip } of sources) {
      root.updateMatrixWorld(true);
      const walk = (o) => { if (skip && skip(o)) return; if (o.isMesh && !o.isSkinnedMesh) add(o); for (const c of o.children) walk(c); };
      walk(root);
    }
    this.T = new Float32Array(tris); this.count = this.T.length / 9; this.cell = cell;
    this.N = new Float32Array(this.count * 3); this.cells = new Map(); this.big = [];
    this.stamp = new Uint32Array(this.count); this.gen = 1;
    this.minY = Infinity;
    const T = this.T, a = new THREE.Vector3(), b = new THREE.Vector3(), c = new THREE.Vector3();
    for (let t = 0; t < this.count; t++) {
      a.fromArray(T, t * 9); b.fromArray(T, t * 9 + 3); c.fromArray(T, t * 9 + 6);
      const nrm = new THREE.Vector3().subVectors(c, b).cross(v.subVectors(a, b)).normalize();
      this.N.set([nrm.x, nrm.y, nrm.z], t * 3);
      this.minY = Math.min(this.minY, a.y, b.y, c.y);
      const x0 = Math.floor(Math.min(a.x, b.x, c.x) / cell), x1 = Math.floor(Math.max(a.x, b.x, c.x) / cell);
      const z0 = Math.floor(Math.min(a.z, b.z, c.z) / cell), z1 = Math.floor(Math.max(a.z, b.z, c.z) / cell);
      if ((x1 - x0 + 1) * (z1 - z0 + 1) > 900) { this.big.push(t); continue; }
      for (let x = x0; x <= x1; x++) for (let z = z0; z <= z1; z++) {
        const k = x * 73856093 ^ z * 19349663;
        let l = this.cells.get(k); if (!l) this.cells.set(k, (l = [])); l.push(t);
      }
    }
  }
  query(minx, minz, maxx, maxz) {
    const out = [], g = ++this.gen, cs = this.cell;
    for (let x = Math.floor(minx / cs); x <= Math.floor(maxx / cs); x++) for (let z = Math.floor(minz / cs); z <= Math.floor(maxz / cs); z++) {
      const l = this.cells.get(x * 73856093 ^ z * 19349663);
      if (l) for (const t of l) if (this.stamp[t] !== g) { this.stamp[t] = g; out.push(t); }
    }
    for (const t of this.big) out.push(t);
    return out;
  }
  // highest walkable surface under (x, z) that is not above yTop
  groundAt(x, z, yTop) {
    const T = this.T; let best = null;
    for (const t of this.query(x, z, x, z)) {
      if (Math.abs(this.N[t * 3 + 1]) < 0.55) continue;
      const o = t * 9, ax = T[o], az = T[o + 2], bx = T[o + 3], bz = T[o + 5], cx = T[o + 6], cz = T[o + 8];
      const d = (bz - cz) * (ax - cx) + (cx - bx) * (az - cz);
      if (Math.abs(d) < 1e-9) continue;
      const w1 = ((bz - cz) * (x - cx) + (cx - bx) * (z - cz)) / d, w2 = ((cz - az) * (x - cx) + (ax - cx) * (z - cz)) / d, w3 = 1 - w1 - w2;
      if (w1 < -1e-4 || w2 < -1e-4 || w3 < -1e-4) continue;
      const y = w1 * T[o + 1] + w2 * T[o + 4] + w3 * T[o + 7];
      if (y <= yTop && (best === null || y > best)) best = y;
    }
    return best;
  }
  // pushes a vertical capsule (radius r, from y0 to y1) out of steep triangles; returns true if it touched a wall
  pushOut(p, r, y0, y1) {
    const T = this.T, tri = this._tri || (this._tri = new THREE.Triangle()), cp = new THREE.Vector3(), s = new THREE.Vector3();
    let hit = false;
    const hs = []; const n = Math.max(2, Math.ceil((y1 - y0) / r)); for (let i = 0; i <= n; i++) hs.push(y0 + ((y1 - y0) * i) / n);
    for (let iter = 0; iter < 3; iter++) {
      let moved = false;
      for (const t of this.query(p.x - r, p.z - r, p.x + r, p.z + r)) {
        if (Math.abs(this.N[t * 3 + 1]) >= 0.55) continue;
        tri.a.fromArray(T, t * 9); tri.b.fromArray(T, t * 9 + 3); tri.c.fromArray(T, t * 9 + 6);
        for (const h of hs) {
          s.set(p.x, p.y + h, p.z);
          tri.closestPointToPoint(s, cp);
          const dx = s.x - cp.x, dz = s.z - cp.z, dy = s.y - cp.y;
          const d2 = dx * dx + dz * dz;
          if (d2 + dy * dy >= r * r) continue;
          let d = Math.sqrt(d2), nx = dx, nz = dz;
          if (d < 1e-5) { nx = this.N[t * 3]; nz = this.N[t * 3 + 2]; d = Math.hypot(nx, nz) || 1; nx /= d; nz /= d; d = 0; } else { nx /= d; nz /= d; }
          const push = Math.sqrt(r * r - dy * dy) - d;
          if (push > 1e-5) { p.x += nx * push; p.z += nz * push; moved = hit = true; }
        }
      }
      if (!moved) break;
    }
    return hit;
  }
  // fraction (0..1) along a→b of the first triangle hit, or 1
  segment(a, b) {
    const T = this.T, ray = new THREE.Ray(a.clone(), new THREE.Vector3().subVectors(b, a)), len = ray.direction.length();
    if (len < 1e-6) return 1;
    ray.direction.divideScalar(len);
    const A = new THREE.Vector3(), B = new THREE.Vector3(), C = new THREE.Vector3(), hit = new THREE.Vector3();
    let best = 1;
    for (const t of this.query(Math.min(a.x, b.x), Math.min(a.z, b.z), Math.max(a.x, b.x), Math.max(a.z, b.z))) {
      A.fromArray(T, t * 9); B.fromArray(T, t * 9 + 3); C.fromArray(T, t * 9 + 6);
      if (ray.intersectTriangle(A, B, C, false, hit)) best = Math.min(best, hit.distanceTo(a) / len);
    }
    return best;
  }
}

const CLIP_SKIP = /box|beet|land|strafe|slingshot|item|flashlight|hide|pancake|piano|attack|swing|juggle|struggle|sit|tightrope|patrol|bike|big|cower|fail|talk|out|in$/i;
const clipBase = (n) => n.replace(/\s*\[.*\]$/, '');
function pickClip(clips, kind) {
  const re = new RegExp(`(^|_)${kind}_0\\d$`, 'i');
  const c = clips.filter((a) => { const n = clipBase(a.name); return re.test(n) && !CLIP_SKIP.test(n.replace(re, '')); });
  c.sort((a, b) => clipBase(a.name).length - clipBase(b.name).length || a.name.localeCompare(b.name));
  return c[0] || null;
}

function charTitle(id) {
  if (OUTFITS[id]) return `Coraline · ${OUTFITS[id]}`;
  return id.replace(/^character_/, '').replace(/_0?(\d+)$/, ' $1').replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());
}

// height, capsule and stride-matched speeds, measured once per character
function walkProfile(ch) {
  if (ch.walk) return ch.walk;
  const clips = { idle: pickClip(ch.clips, 'idle') || idleClip(ch.clips), walk: pickClip(ch.clips, 'walk'), run: pickClip(ch.clips, 'run'),
    fall: ch.clips.find((c) => /^fall_0\d$/.test(clipBase(c.name))), land: ch.clips.find((c) => /^landstand_0\d$/.test(clipBase(c.name))) };
  const inst = instantiate(ch);
  inst.group.updateMatrixWorld(true);
  const box = new THREE.Box3().setFromObject(inst.obj, true);
  const height = Math.max(0.2, box.max.y - Math.min(0, box.min.y)), depth = box.max.z - box.min.z;   // x is inflated by T-posed arms
  const feet = [];
  inst.obj.traverse((o) => { if (o.isBone && /^(l|r)_(foot|ankle)$|foot$/i.test(o.name)) feet.push(o); });
  const stride = (clip, k) => {
    if (!clip || feet.length < 2) return null;
    const a = inst.mixer.clipAction(clip); a.reset().play();
    const lo = feet.map(() => [Infinity, Infinity]), hi = feet.map(() => [-Infinity, -Infinity]), p = new THREE.Vector3();
    for (let i = 0; i < 32; i++) {
      inst.mixer.setTime((i / 32) * clip.duration); inst.group.updateMatrixWorld(true);
      feet.forEach((f, j) => { inst.group.worldToLocal(f.getWorldPosition(p)); lo[j][0] = Math.min(lo[j][0], p.x); lo[j][1] = Math.min(lo[j][1], p.z); hi[j][0] = Math.max(hi[j][0], p.x); hi[j][1] = Math.max(hi[j][1], p.z); });
    }
    a.stop();
    const range = feet.reduce((m, _, j) => m + Math.max(hi[j][0] - lo[j][0], hi[j][1] - lo[j][1]), 0) / feet.length;
    return (k * range) / Math.max(clip.duration, 0.1);
  };
  const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
  let walk = stride(clips.walk, 1.7), run = stride(clips.run, 2.4);
  walk = clamp(walk || height * 0.9, height * 0.35, height * 2.2);
  run = clamp(run || walk * 2.4, walk * 1.4, Math.min(walk * 3.2, height * 6));
  if (!clips.walk && !clips.run) { walk = height * 1.0; run = height * 2.6; }
  ch.walk = { clips, height, radius: clamp(Math.max(height * 0.18, depth * 0.35), 0.1, 2.5), walk, run };
  return ch.walk;
}

const W = { active: false, charId: 'character_player', inst: null, prof: null, grid: null, gridRec: null,
  pos: new THREE.Vector3(), vy: 0, facing: 0, moveDir: new THREE.Vector3(), speed: 0, onGround: true, air: 0,
  camYaw: 0, camPitch: 0.35, camDist: 4, drag: null, state: null, actions: {}, landUntil: 0, safe: null, safeT: 0, loading: false };

// What you can stand on and bump into: the level's collision hulls plus its solid, static visible
// geometry (the game's terrain collision is not part of the exported hulls). See-through things (foliage,
// water, effects), hidden helper objects and anything that moves (doors, cabinets) are left out.
async function walkGrid(rec) {
  if (W.gridRec === rec && W.grid) return W.grid;
  const moving = new Set();
  S.root.traverse((o) => { if (o.userData && o.userData.animated && o.userData.key) moving.add(o.userData.key); });
  const solid = (m) => !m.transparent && !(m.alphaTest > 0) && !(m.userData && m.userData.blend) && m.depthWrite !== false;
  const sources = [{ root: S.root, skip: (o) => (o.userData && o.userData.animated) || o.name === 'unplaced_objects' ||
    (o.isMesh && ![].concat(o.material).every(solid)) }];
  const g = rec.collision ? await loadGLB(DATA + rec.collision.file).catch(() => null) : null;
  if (g) sources.push({ root: g.scene, skip: (o) => o.userData && moving.has(o.userData.key) });
  if (S.rec !== rec) return null;
  W.grid = new CollisionGrid(sources); W.gridRec = rec;
  if (g) disposeTree(g.scene);
  return W.grid;
}

async function startWalk(charId = W.charId) {
  if (S.kind !== 'level' || W.loading) return;
  if (S.cut) { stopCutscene(); resetCameraFov(); }
  W.loading = true;
  progress(`Loading ${charTitle(charId)}…`, 0.3);
  const rec = S.rec;
  const [grid, ch] = await Promise.all([walkGrid(rec), loadCharacter(charId).catch(() => null)]);
  progress(null); W.loading = false;
  if (S.rec !== rec || S.kind !== 'level') return;
  if (!ch) { showError(`Could not load ${charId}`); return; }
  const keepPlace = W.active && W.inst;
  if (W.inst) scene.remove(W.inst.group);
  W.charId = charId; W.prof = walkProfile(ch); W.grid = grid;
  W.inst = instantiate(ch); W.actions = {}; W.state = null; W.cur = null;
  for (const [k, c] of Object.entries(W.prof.clips)) if (c) W.actions[k] = W.inst.mixer.clipAction(c);
  if (W.actions.land) { W.actions.land.setLoop(THREE.LoopOnce); W.actions.land.clampWhenFinished = true; }
  scene.add(W.inst.group);
  if (!keepPlace) { W.safeGrounded = false; placeWalker(); }
  W.camDist = W.prof.height * 3.2; W.camPitch = 0.3; W.camYaw = W.facing + Math.PI;
  W.active = true; fly.enabled = false; W.vy = 0; W.speed = 0; W.air = 0; W.cur = null;
  if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
  pick(null); applyMaterialOptions(); setWalkState('idle', 0);
  buildToolbar(); updateHelp();
}

// Where to start: where the camera is looking, else the game's player start, else where Coraline starts
// in the level's scenes, else next to a placed character. Always on solid ground.
function spawnCandidates(useView) {
  const out = [], d = S.levelDoc || {}, fwd = (q) => { const f = new THREE.Vector3(0, 0, 1).applyQuaternion(new THREE.Quaternion().fromArray(q)); return Math.atan2(f.x, f.z); };
  if (useView && W.grid) {
    const dir = new THREE.Vector3(); camera.getWorldDirection(dir);
    const end = camera.position.clone().addScaledVector(dir, 150);
    const f = W.grid.segment(camera.position, end);
    if (f < 1) out.push({ p: camera.position.clone().lerp(end, f), facing: Math.atan2(dir.x, dir.z), up: 0.5 });
  }
  if (d.playerStart) out.push({ p: new THREE.Vector3().fromArray(d.playerStart.position), facing: fwd(d.playerStart.rotation), up: 1 });
  for (const sc of d.scenes || []) for (const a of sc.actors) if (a.character === 'character_player' && a.start) out.push({ p: new THREE.Vector3().fromArray(a.start), facing: fwd(a.rotation), up: 1 });
  for (const pc of d.placedCharacters || []) out.push({ p: new THREE.Vector3().fromArray(pc.position).add(new THREE.Vector3(1.5, 0, 1.5)), facing: fwd(pc.rotation), up: 1 });
  return out;
}

function placeWalker(useView = true) {
  const g = W.grid, h = W.prof.height;
  for (const c of spawnCandidates(useView)) {
    const y = g ? g.groundAt(c.p.x, c.p.z, c.p.y + h * c.up) : c.p.y;
    if (y === null) continue;
    W.pos.set(c.p.x, y, c.p.z); W.facing = c.facing; W.onGround = true; W.safe = W.pos.clone();
    return true;
  }
  const p = camera.position.clone(), y = g ? g.groundAt(p.x, p.z, 1e9) : null;
  W.pos.set(p.x, y ?? p.y, p.z); W.facing = 0; W.onGround = y !== null; W.safe = W.pos.clone();
  return y !== null;
}

function stopWalk() {
  if (!W.active) return;
  W.active = false;
  if (W.inst) { scene.remove(W.inst.group); W.inst = null; }
  fly.enabled = S.kind === 'level'; fly.syncFromCamera();
  if (S.kind === 'level') { buildToolbar(); updateHelp(); }
}

function setWalkState(st, fade = 0.2) {
  if (W.state === st) return;
  const A = W.actions;
  const next = A[st] || (st === 'run' ? A.walk : st === 'walk' ? A.run : null) || A.idle;
  const prev = W.cur;
  W.state = st;
  if (next === prev) return;
  if (next) { next.reset(); next.enabled = true; next.setEffectiveWeight(1); next.play(); if (prev) next.crossFadeFrom(prev, fade, false); }
  else if (prev) prev.fadeOut(fade);
  W.cur = next;
}

const _wf = new THREE.Vector3(), _wr = new THREE.Vector3(), _wt = new THREE.Vector3(), _wc = new THREE.Vector3();
function walkUpdate(dt) {
  const P = W.prof, k = fly.keys, g = W.grid, h = P.height, r = P.radius;
  const f = (k.has('KeyW') || k.has('ArrowUp') ? 1 : 0) - (k.has('KeyS') || k.has('ArrowDown') ? 1 : 0);
  const s = (k.has('KeyD') || k.has('ArrowRight') ? 1 : 0) - (k.has('KeyA') || k.has('ArrowLeft') ? 1 : 0);
  const running = k.has('ShiftLeft') || k.has('ShiftRight');
  _wf.set(-Math.sin(W.camYaw), 0, -Math.cos(W.camYaw)); _wr.set(Math.cos(W.camYaw), 0, -Math.sin(W.camYaw));
  const want = _wt.set(0, 0, 0).addScaledVector(_wf, f).addScaledVector(_wr, s);
  const target = want.lengthSq() > 0 ? (running ? P.run : P.walk) : 0;
  if (want.lengthSq() > 0) W.moveDir.copy(want.normalize());
  const accel = (target > W.speed ? 4 : 6) * P.walk * (W.onGround ? 1 : 0.35);
  W.speed = target > W.speed ? Math.min(target, W.speed + accel * dt) : Math.max(target, W.speed - accel * dt);
  if (want.lengthSq() > 0) {                         // turn to face the way we're going
    const aim = Math.atan2(W.moveDir.x, W.moveDir.z);
    let d = aim - W.facing; d = Math.atan2(Math.sin(d), Math.cos(d));
    W.facing += d * Math.min(1, dt * 12);
  }
  // horizontal move in sub-steps, each pushed out of walls
  const total = W.speed * dt, steps = Math.max(1, Math.ceil(total / (r * 0.5)));
  for (let i = 0; i < steps; i++) {
    W.pos.addScaledVector(W.moveDir, total / steps);
    if (g) g.pushOut(W.pos, r, Math.min(h * 0.3, r + h * 0.15), Math.max(h * 0.9, r * 2));
  }
  // ground / gravity / jumping
  const GRAV = 22, stepUp = h * 0.32, stepDown = h * 0.45;
  if (W.onGround && k.has('Space') && !W.jumpHeld) { W.vy = Math.sqrt(2 * GRAV * Math.min(2.5, Math.max(0.35, h * 0.45))); W.onGround = false; W.air = 0; }
  W.jumpHeld = k.has('Space');
  const ground = g ? g.groundAt(W.pos.x, W.pos.z, W.pos.y + stepUp) : W.pos.y;
  if (W.onGround) {
    if (ground !== null && W.pos.y - ground <= stepDown) W.pos.y = ground;
    else { W.onGround = false; W.vy = 0; W.air = 0; }
  }
  if (!W.onGround) {
    W.air += dt; W.vy -= GRAV * dt; W.pos.y += W.vy * dt;
    if (ground !== null && W.vy <= 0 && W.pos.y <= ground) {
      W.pos.y = ground; W.onGround = true;
      if (W.air > 0.45 && W.actions.land && W.speed < P.walk * 0.5) { W.state = null; setWalkState('land', 0.08); W.landUntil = clock.elapsedTime + Math.min(0.5, W.actions.land.getClip().duration); }
    }
  }
  if (g && W.pos.y < g.minY - 20) {               // fell out of the level: back to the last solid ground
    if (W.safeGrounded) W.pos.copy(W.safe); else placeWalker(false);
    W.vy = 0; W.speed = 0; W.onGround = true;
  }
  if (W.onGround && ground !== null) { W.safeT += dt; if (W.safeT > 0.5) { W.safeT = 0; W.safe.copy(W.pos); W.safeGrounded = true; } }
  // animation
  let st;
  if (!W.onGround && W.air > 0.25) st = W.actions.fall ? 'fall' : (W.state || 'idle');
  else if (clock.elapsedTime < W.landUntil && W.speed < P.walk * 0.5) st = 'land';
  else st = W.speed > (P.walk + P.run) / 2 ? 'run' : W.speed > P.walk * 0.08 ? 'walk' : 'idle';
  setWalkState(st, st === 'fall' ? 0.3 : 0.2);
  if (W.cur) {
    const ref = W.cur === W.actions.run ? P.run : W.cur === W.actions.walk ? P.walk : 0;
    W.cur.timeScale = ref && (st === 'walk' || st === 'run') ? Math.min(1.6, Math.max(0.5, W.speed / ref)) : 1;
  }
  W.inst.mixer.update(dt);
  W.inst.group.position.copy(W.pos);
  W.inst.group.rotation.set(0, W.facing, 0);
  // third-person camera, pulled in when something is in the way
  const head = _wc.set(W.pos.x, W.pos.y + h * 0.8, W.pos.z);
  const off = new THREE.Vector3(Math.sin(W.camYaw) * Math.cos(W.camPitch), Math.sin(W.camPitch), Math.cos(W.camYaw) * Math.cos(W.camPitch));
  const want2 = head.clone().addScaledVector(off, W.camDist);
  const frac = g ? g.segment(head, want2) : 1;
  const dist = Math.max(h * 0.4, W.camDist * frac - (frac < 1 ? r * 0.5 : 0));
  camera.position.copy(head).addScaledVector(off, dist);
  camera.lookAt(head);
}

canvas.addEventListener('pointerdown', (e) => { if (W.active) { W.drag = { x: e.clientX, y: e.clientY }; canvas.setPointerCapture(e.pointerId); } });
canvas.addEventListener('pointermove', (e) => {
  if (!W.active || !W.drag) return;
  W.camYaw -= (e.clientX - W.drag.x) * 0.005;
  W.camPitch = Math.max(-0.5, Math.min(1.35, W.camPitch + (e.clientY - W.drag.y) * 0.005));
  W.drag.x = e.clientX; W.drag.y = e.clientY;
});
canvas.addEventListener('pointerup', () => { W.drag = null; });
canvas.addEventListener('wheel', (e) => {
  if (!W.active) return;
  e.preventDefault();
  W.camDist = Math.max(W.prof.height * 1.0, Math.min(W.prof.height * 14, W.camDist * Math.pow(1.12, Math.sign(e.deltaY))));
}, { passive: false });
window.addEventListener('keydown', (e) => {
  if (!W.active || ['INPUT', 'SELECT', 'TEXTAREA'].includes(e.target.tagName)) return;
  if (['Space', 'ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight'].includes(e.code)) e.preventDefault();
  if (e.code === 'Escape') stopWalk();
}, true);

// ------------------------------------------------------------------ UI
function setView(which) {
  $('c').style.display = which === 'canvas' ? 'block' : 'none';
  $('texview').style.display = which === 'tex' ? 'block' : 'none';
  $('audioview').style.display = which === 'audio' ? 'block' : 'none';
  $('videoview').style.display = which === 'video' ? 'flex' : 'none';
  $('empty').style.display = 'none';
  if (which !== 'canvas') resetCameraFov();
  if (which === 'canvas') resize();
}

function showError(msg) {
  if (window.reportViewerError) window.reportViewerError(msg);
  progress(null);
  $('empty').style.display = 'block';
  $('empty').innerHTML = `<h2>Something went wrong</h2>${esc(msg)}`;
}

function toggle(label, key, fn) {
  const l = el('label'); const c = el('input'); c.type = 'checkbox'; c.checked = S.opts[key];
  c.onchange = () => { S.opts[key] = c.checked; fn(); };
  l.append(c, document.createTextNode(label)); return l;
}

function select(options, value, onchange) {
  const s = el('select');
  for (const [v, t] of Object.entries(options)) { const o = el('option', null, esc(t)); o.value = v; if (v === value) o.selected = true; s.appendChild(o); }
  s.onchange = () => onchange(s.value);
  return s;
}

// Texture and sound pages: a button that saves everything the filters leave in view
function zipButton(what, onclick) {
  const b = el('button', 'primary'); b.id = 'zip-btn'; b.dataset.what = what; b.onclick = onclick;
  b.title = 'Saves everything listed below; use the filters to narrow it down'; return b;
}
function updateZipButton(n) {
  const b = $('zip-btn'); if (!b) return;
  b.textContent = `Export ${fmtN(n)} ${b.dataset.what}${n === 1 ? '' : 's'} (.zip)`; b.disabled = !n;
}
function exportGroup(...buttons) {
  const g = el('div', 'grp'); g.append(el('span', 'lbl', 'Export'));
  for (const [label, title, fn] of buttons) { const b = el('button', null, label); b.title = title; b.onclick = fn; g.append(b); }
  return g;
}

function buildToolbar() {
  const tb = $('toolbar'); tb.innerHTML = '';
  if (S.kind === 'level') {
    const g = el('div', 'grp');
    g.append(toggle('Vertex lighting', 'vcol', () => applyMaterialOptions()), toggle('Textures', 'textures', () => applyMaterialOptions()),
      toggle('Wireframe', 'wire', () => applyMaterialOptions()), toggle('Gameplay objects', 'gameplay', applyGroupVisibility),
      toggle('Unplaced', 'unplaced', applyGroupVisibility), toggle('Characters', 'characters', spawnPlaced),
      toggle('All spawn points', 'allspawns', spawnPlaced),
      toggle('Sky and fog', 'skyfree', applyGroupVisibility), toggle('Current map cell only', 'loadedonly', applyGroupVisibility),
      toggle('Ambient motion', 'ambient', applyObjectAnims), toggle('Collision', 'collision', toggleCollision),
      toggle('All object tracks (debug)', 'alltracks', applyObjectAnims));
    const g2 = el('div', 'grp'); const b = el('button', null, 'Reset view'); b.onclick = () => { if (S.cut) S.opts.cutcam = false; stopWalk(); frameLevel(); buildToolbar(); }; g2.append(b);
    tb.append(g, g2);
    const skies = skiesOf(S.rec);
    if (skies.length > 1) {                        // picking one also shows it
      const gs = el('div', 'grp');
      const sel = select(Object.fromEntries(skies.map((s) => [`sky_${s.key}`, SKY_NAMES[s.key] || s.key])), `sky_${(S.skyRec || skies[0]).key}`, (v) => {
        S.opts.skyfree = true; loadSky(S.rec, skies.find((s) => `sky_${s.key}` === v)); applyGroupVisibility(); buildToolbar(); });
      sel.id = 'sky-select'; sel.title = 'The game switches between these skies in this level';
      gs.append(el('span', 'lbl', 'Sky'), sel); tb.append(gs);
    }
    if (!S.cut) {
      const rec = S.rec, base = safeName(`${rec.id} ${rec.title}`);
      const files = [['Whole map', 'The map with its textures and object animations, as one .glb file', () => saveAs(DATA + rec.file, `${base}.glb`)]];
      if (rec.collision) files.push(['Collision', 'The invisible collision shapes, as a .glb file', () => saveAs(DATA + rec.collision.file, `${base} collision.glb`)]);
      if (S.skyRec) files.push(['Sky', 'The sky dome with its textures, as a .glb file', () => saveAs(DATA + S.skyRec.file, `${base} ${skiesOf(rec).length > 1 ? SKY_NAMES[S.skyRec.key] || `sky ${S.skyRec.key}` : 'sky'}.glb`)]);
      tb.append(exportGroup(...files));
    }
    if (!S.cut) {                                  // walk around as any character
      const g4 = el('div', 'grp walk');
      const ids = (S.catalog.characters || []).map((c) => c.id)
        .sort((a, b) => (OUTFITS[b] ? 1 : 0) - (OUTFITS[a] ? 1 : 0) || charTitle(a).localeCompare(charTitle(b)));
      const opts = Object.fromEntries(ids.map((id) => [id, charTitle(id)]));
      const sel = select(opts, W.charId, (v) => { W.charId = v; if (W.active) startWalk(v); });
      sel.title = 'Character to walk around as';
      const wb = el('button', W.active ? 'on' : 'primary', W.active ? 'Stop walking' : 'Walk around');
      wb.onclick = () => (W.active ? stopWalk() : startWalk(sel.value));
      g4.append(el('span', 'lbl', 'Explore as'), sel, wb); tb.append(g4);
    }
    if (S.cut) {
      const g3 = el('div', 'grp');
      g3.append(toggle('Cutscene camera', 'cutcam', () => { if (!S.opts.cutcam) { resetCameraFov(); fly.syncFromCamera(); } poseCutscene(); }),
        toggle('Subtitles', 'subtitles', poseCutscene),
        select(LANGS, S.lang, (v) => { S.lang = v; loadVoiceAudio(S.cut); seekCutscene(S.cut.t); }),
        select(OUTFITS, S.outfit, async (v) => { S.outfit = v; const t = S.cut.t, sc = S.cut.sc; await playCutscene(sc); S.cut.playing = false; $('tl-play').textContent = 'Play'; seekCutscene(t); }));
      const stop = el('button', null, 'Exit scene'); stop.onclick = () => { stopCutscene(); resetCameraFov(); };
      g3.append(stop); tb.append(g3);
    }
  } else if (S.kind === 'character') {
    const g = el('div', 'grp');
    g.append(toggle('Skeleton', 'skeleton', () => { if (S.skelHelper) S.skelHelper.visible = S.opts.skeleton; }),
      toggle('Textures', 'textures', () => applyMaterialOptions()), toggle('Wireframe', 'wire', () => applyMaterialOptions()));
    const g2 = el('div', 'grp'); const b = el('button', null, 'Bind pose');
    b.onclick = () => { if (S.mixer) S.mixer.stopAllAction(); S.action = null; S.clip = null; resetPose(); $('timeline').style.display = 'none';
      document.querySelectorAll('.item.clip').forEach((n) => n.classList.remove('sel')); };
    g2.append(b); tb.append(g, g2);
  } else if (S.tab === 'audio' && S.audioFolder) {
    const g = el('div', 'grp');
    g.append(select({ all: 'All kinds', music: 'Music', voice: 'Voice', effects: 'Effects' }, S.audioKind || 'all', (v) => { S.audioKind = v; renderAudio(); }),
      select({ all: 'All languages', ...LANGS }, S.audioLang || 'eng', (v) => { S.audioLang = v; renderAudio(); }),
      zipButton('sound', () => exportZip(shownSounds().map((r) => ({ url: `${DATA}audio/${S.audioFolder}/${r.file}`, name: r.file })), `coraline_${S.audioFolder}_sounds.zip`)));
    tb.append(g);
  } else if (S.tab === 'textures' && S.texFolder) {
    const g = el('div', 'grp'); g.append(el('span', null, `<span style="padding:4px 6px;display:inline-block">${esc(S.texFolder)} — click a texture for details</span>`),
      zipButton('texture', () => exportZip(shownTextures().map((t) => ({ url: `${DATA}textures/${S.texFolder}/${t.file}`, name: t.file })), `coraline_${S.texFolder}_textures.zip`)));
    tb.append(g);
  } else if (S.tab === 'video' && V.rec) {
    const rec = V.rec, base = safeName(rec.id.replace(/^fmv[^/]*\//, '').replace(/.*\//, '') + (rec.language === 'english' ? '' : `_${rec.language}`));
    const files = [['Video (.avi)', 'The movie with its sound', () => saveAs(DATA + 'video/' + rec.file, `${base}.avi`)]];
    if (rec.audioFile) files.push(['Sound only (.wav)', 'Just the soundtrack', () => saveAs(DATA + 'video/' + rec.audioFile, `${base}.wav`)]);
    tb.append(exportGroup(...files));
  }
}

function updateHelp() {
  const h = $('help');
  if (S.kind === 'level' && S.cut) h.innerHTML = `<b>Scene</b>: play / pause / scrub below<br>Drag to look around freely (turns off the cutscene camera)`;
  else if (S.kind === 'level' && W.active) {
    const P = W.prof, c = P.clips;
    h.innerHTML = `<b>Walk</b>: <kbd>W</kbd><kbd>A</kbd><kbd>S</kbd><kbd>D</kbd> · <b>Run</b>: hold <kbd>Shift</kbd> · <b>Jump</b>: <kbd>Space</kbd><br>` +
      `<b>Camera</b>: drag · zoom: wheel · <kbd>Esc</kbd> stop walking` +
      (!c.walk && !c.run ? `<br><i>${esc(charTitle(W.charId))} has no walk animation, so it glides</i>` : !c.run ? `<br><i>No run animation: running speeds up the walk</i>` : '');
  }
  else if (S.kind === 'level') h.innerHTML = `<b>Walk around</b>: pick a character at the top · <b>Fly</b>: <kbd>W</kbd><kbd>A</kbd><kbd>S</kbd><kbd>D</kbd> move · <kbd>E</kbd>/<kbd>Q</kbd> up/down · <kbd>Shift</kbd> fast<br><b>Look</b>: drag · <b>Speed</b>: wheel (${fly.speed.toFixed(1)}/s)<br><b>Inspect / export</b>: click an object · <b>Scenes</b>: list on the left`;
  else if (S.kind === 'character') h.innerHTML = `<b>Orbit</b>: left drag · <b>Pan</b>: right drag · <b>Zoom</b>: wheel<br>Click a clip to play it, tick clips to export them`;
  else h.innerHTML = '';
  h.style.display = h.innerHTML ? 'block' : 'none';
}

function renderList() {
  const list = $('list'); list.innerHTML = '';
  const q = $('search').value.trim().toLowerCase();
  const cat = S.catalog || {};
  const add = (title, meta, onclick, sel, extraCls) => {
    const it = el('div', 'item' + (sel ? ' sel' : '') + (extraCls ? ' ' + extraCls : ''));
    it.innerHTML = `<div class="t">${esc(title)}</div>${meta ? `<div class="m">${meta}</div>` : ''}`;
    it.onclick = onclick; list.appendChild(it); return it;
  };
  if (S.tab === 'levels') {
    if (S.kind === 'level' && S.levelDoc) {
      const back = add('← All levels', null, () => { clearScene(); renderList(); $('empty').style.display = 'block'; resetCameraFov(); });
      back.style.color = 'var(--accent)';
      list.appendChild(el('div', 'sect', `${esc(S.rec.title)} — ${S.levelDoc.scenes.length} scenes`));
      for (const sc of S.levelDoc.scenes) {
        const who = sc.actors.map(actorName).filter(Boolean).join(', ');
        const nvo = sc.actors.reduce((n, a) => n + a.voice.filter((v) => v.sample).length, 0);
        if (q && !`${sc.name} ${who}`.toLowerCase().includes(q)) continue;
        add(sc.name, `${sc.duration.toFixed(1)} s · ${who || 'camera only'}${nvo ? ` · ${nvo} lines` : ''}`, () => playCutscene(sc),
          S.cut && S.cut.sc === sc, 'scene');
      }
      return;
    }
    for (const r of cat.levels || []) {
      if (q && !`${r.id} ${r.title}`.toLowerCase().includes(q)) continue;
      const sc = (cat.scenes || []).find((s) => s.level === r.id);
      add(r.title, `${r.id} · ${fmtN(r.instances)} objects · ${sc ? sc.scenes + ' scenes · ' : ''}${fmtMB(r.bytes)}`, () => { S.rec = r; openLevel(r); },
        S.kind === 'level' && S.rec === r);
    }
  } else if (S.tab === 'characters') {
    if (S.kind === 'character' && S.clips.length) {
      list.appendChild(el('div', 'sect', `${esc(S.rec.id)} — ${S.clips.length} clips`));
      const back = add('← All characters', null, () => { clearScene(); renderList(); $('empty').style.display = 'block'; });
      back.style.color = 'var(--accent)';
      const shown = S.clips.filter((c) => clipMatches(c, q)), t = tickedFor(S.rec);
      const panel = exportPanel(shown); list.appendChild(panel);
      for (const c of shown) {
        const src = (c.userData && c.userData.source) || '';
        const it = add(c.name, `${c.duration.toFixed(2)} s${src ? ' · ' + esc(src) : ''}${clipUse(c) ? ' · ' + clipUse(c) : ''}`, () => playClip(c), S.clip === c, 'clip');
        it.dataset.name = c.name;
        const cb = el('input'); cb.type = 'checkbox'; cb.checked = t.has(c.name); cb.title = 'Include in the export';
        cb.onclick = (e) => e.stopPropagation();
        cb.onchange = () => { if (cb.checked) t.add(c.name); else t.delete(c.name); panel.refresh(); };
        it.prepend(cb);
      }
    } else {
      for (const r of cat.characters || []) {
        if (q && !r.id.toLowerCase().includes(q)) continue;
        add(r.id.replace(/^character_/, ''), `${r.bones} bones · ${fmtN(r.triangles)} tris · ${r.clipCount || 0} clips`, () => openCharacter(r));
      }
    }
  } else if (S.tab === 'audio') {
    for (const r of cat.audio || []) {
      const title = r.folder === 'global' ? 'Global' : (cat.levels || []).find((l) => l.id === r.folder)?.title || r.folder;
      if (q && S.audioFolder !== r.folder && !`${r.folder} ${title}`.toLowerCase().includes(q)) continue;
      add(title, `${r.folder} · ${fmtN(r.sounds)} sounds · ${fmtT(r.seconds)}`, () => { openAudio(r).then(renderList); }, S.audioFolder === r.folder && S.tab === 'audio');
    }
  } else if (S.tab === 'video') {
    for (const r of cat.video || []) {
      if (q && !r.id.toLowerCase().includes(q)) continue;
      add(r.id.replace(/^fmv[^/]*\//, ''), `${r.language} · ${r.duration}s · ${r.width}×${r.height}${r.audio ? '' : ' · no sound'}`, () => { openVideo(r).then(renderList); },
        V.rec === r);
    }
  } else {
    for (const r of cat.textures || []) {
      if (q && !r.folder.toLowerCase().includes(q) && S.texFolder !== r.folder) continue;
      const title = r.folder === 'global' ? 'Global' : (cat.levels || []).find((l) => l.id === r.folder)?.title || r.folder;
      add(title, `${r.folder} · ${fmtN(r.images)} images`, () => { openTextures(r).then(renderList); }, S.texFolder === r.folder);
    }
  }
}

document.querySelectorAll('.tabs button').forEach((b) => {
  b.onclick = () => {
    document.querySelectorAll('.tabs button').forEach((x) => x.classList.toggle('on', x === b));
    S.tab = b.dataset.tab; $('search').value = '';
    $('search').placeholder = { textures: 'Filter folders / textures…', audio: 'Filter sounds / subtitles…' }[S.tab] || 'Filter…';
    if (S.tab === 'audio') S.audioLang = S.audioLang || 'eng';
    renderList();
  };
});
$('search').oninput = () => {
  renderList();
  if (S.tab === 'textures' && S.texFolder && $('texview').style.display === 'block') renderTextures();
  if (S.tab === 'audio' && S.audioFolder && $('audioview').style.display === 'block') renderAudio();
};

// ------------------------------------------------------------------ main loop
function tick() {
  requestAnimationFrame(tick);
  const dt = Math.min(clock.getDelta(), 0.1);
  if (S.cut && S.opts.cutcam && fly.moving()) { S.opts.cutcam = false; resetCameraFov(); fly.syncFromCamera(); buildToolbar(); }
  fly.update(dt);
  if (W.active && W.inst) walkUpdate(dt);
  if (orbit.enabled) orbit.update();
  if (S.cut) tickCutscene(dt);
  if (S.kind === 'level' && S.ambient && S.opts.ambient && !S.opts.alltracks) {
    S.levelT += dt;
    poseObjects(S.ambient, S.levelT, S.cut ? S.cut.objects : null);
  }
  if (S.mixer) {
    S.mixer.update(S.scrubbing && !S.cut ? 0 : dt);
    if (S.kind === 'character' && S.action && S.clip && !S.scrubbing) {
      const t = S.action.time % Math.max(S.clip.duration, 1e-6);
      $('tl-range').value = String(Math.round((t / Math.max(S.clip.duration, 1e-6)) * 1000));
      $('tl-time').textContent = `${t.toFixed(2)} / ${S.clip.duration.toFixed(2)} s`;
    }
  }
  if (S.placed && S.placed.visible) for (const m of S.placed.userData.mixers || []) m.update(dt);
  if (S.pickBox) S.pickBox.update();
  if (S.kind === 'level') { applyFog(); applyMapCells(); }
  if ($('c').style.display !== 'none') {
    if (S.sky && S.sky.visible) {               // the sky first, centred on the camera, then the level over it
      S.sky.position.copy(camera.position);
      S.sky.scale.setScalar(Math.min(1, camera.far * 0.45 / 1250));
      renderer.autoClear = false; renderer.clear();
      renderer.render(skyScene, camera);
      renderer.clearDepth();
      const bg = scene.background; scene.background = null;
      renderer.render(scene, camera);
      scene.background = bg; renderer.autoClear = true;
    } else renderer.render(scene, camera);
  }
}

// ------------------------------------------------------------------ launcher (coraline_app.py) conversion status
async function appStatus() {
  try { const r = await fetch('/api/status', { cache: 'no-store' }); return r.ok ? await r.json() : null; } catch (e) { return null; }
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function showConversion(s) {
  const e = $('empty'); e.style.display = 'block'; e.style.maxWidth = '640px';
  if (s.state === 'nogame') { e.innerHTML = '<h2>Welcome</h2>Choose your extracted copy of the game in the <b>Coraline Viewer</b> window to begin.'; return; }
  if (s.state === 'idle' || s.state === 'stopped') { e.innerHTML = `<h2>Not converted yet</h2>Choose <b>Convert</b> in the Coraline Viewer window. This page continues on its own once the levels are ready.`; return; }
  if (s.state === 'error') { e.innerHTML = `<h2>Conversion failed</h2>${esc(s.error)}<pre style="text-align:left;white-space:pre-wrap;font-size:11px">${esc(s.log.join('\n'))}</pre>`; return; }
  const pct = Math.round((100 * s.done) / Math.max(1, s.total));
  e.innerHTML = `<h2>Converting your copy of the game…</h2>
    <div>${esc(s.stageLabel || 'Starting')} · ${s.done} / ${s.total} · ${Math.round(s.elapsed)} s</div>
    <div style="height:6px;background:var(--panel2);border-radius:3px;overflow:hidden;margin:10px 0"><i style="display:block;height:100%;width:${pct}%;background:var(--accent)"></i></div>
    <pre style="text-align:left;white-space:pre-wrap;font-size:11px;max-height:160px;overflow:hidden;color:var(--dim)">${esc(s.log.join('\n'))}</pre>
    <div style="font-size:12px">This only happens once (about two minutes). The converted files are kept in<br><code>${esc(s.cache)}</code></div>`;
}

async function loadCatalog() {
  try {
    S.catalog = await fetchJSON(DATA + 'catalog.json');
    const c = S.catalog;
    const nsc = (c.scenes || []).reduce((a, r) => a + r.scenes, 0);
    $('side').querySelector('.sub').textContent = `${(c.levels || []).length} levels · ${nsc} scenes · ${(c.characters || []).length} characters · ` +
      `${(c.audio || []).reduce((a, r) => a + r.sounds, 0).toLocaleString()} sounds · ${(c.video || []).length} videos`;
  } catch (e) { S.catalog = {}; }
}

// keep in step with the launcher: refresh the lists when audio / movies finish converting, reload when
// another game folder is chosen or the converted files are deleted
async function watchApp(st) {
  const gen = st.generation;
  let running = st.state === 'running', gone = false;
  for (;;) {
    await sleep(running ? 2000 : 4000);
    const s = await appStatus();
    const sub = $('side').querySelector('.sub');
    if (!s) { if (!gone) sub.textContent = 'The Coraline Viewer window was closed. Start it again to keep browsing.'; gone = true; continue; }
    if (s.generation !== gen) { location.reload(); return; }
    if (gone) { gone = false; await loadCatalog(); }
    if (s.state === 'running') { sub.textContent = `Still converting: ${s.stageLabel} (${s.done}/${s.total})…`; running = true; }
    else if (running) { running = false; await loadCatalog(); renderList(); }
  }
}

async function init() {
  resize();
  let st = await appStatus();
  const gen0 = st && st.generation;
  while (st && !st.assetsReady) {
    showConversion(st);
    await sleep(1000);
    st = await appStatus();
    if (st && st.generation !== gen0) { location.reload(); return; }
  }
  if (st) { $('empty').style.maxWidth = ''; $('empty').innerHTML = '<h2>Ready</h2>Pick a level, character, sound, movie or texture folder on the left.'; }
  await loadCatalog();
  renderList(); updateHelp();
  tick();
  if (st) watchApp(st);
  const hash = decodeURIComponent(location.hash.slice(1));
  if (hash) {
    const [id, sceneName] = hash.split('/');
    const lv = (S.catalog.levels || []).find((r) => r.id === id);
    const ch = (S.catalog.characters || []).find((r) => r.id === id);
    if (lv) { await openLevel(lv); if (sceneName) { const sc = S.levelDoc?.scenes.find((s) => s.name === sceneName || s.id === sceneName); if (sc) playCutscene(sc); } }
    else if (ch) { document.querySelector('[data-tab=characters]').click(); openCharacter(ch); }
  }
}
init();
window.__viewer = { exportCharacter, exportObject, tickedFor, S, W, THREE, scene, camera, renderer, fly, openLevel, openCharacter, playClip, playCutscene, seekCutscene, V, startWalk, stopWalk };
window.addEventListener('hashchange', () => location.reload());
