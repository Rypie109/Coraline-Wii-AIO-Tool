// Export helpers for the viewer. Everything works on the converted files' bytes (no re-encoding, so an
// export is exactly what the converter wrote) and touches no page elements, so it also runs in Node.

// ------------------------------------------------------------------ GLB container
export function parseGLB(buf) {
  const u8 = buf instanceof Uint8Array ? buf : new Uint8Array(buf);
  const dv = new DataView(u8.buffer, u8.byteOffset, u8.byteLength);
  if (u8.byteLength < 20 || dv.getUint32(0, true) !== 0x46546c67) throw new Error('not a .glb file');
  const n = dv.getUint32(12, true);
  const json = JSON.parse(new TextDecoder().decode(u8.subarray(20, 20 + n)));
  const bin = 28 + n <= u8.byteLength ? u8.subarray(28 + n, 28 + n + dv.getUint32(20 + n, true)) : new Uint8Array(0);
  return { json, bin };
}

function writeGLB(json, chunks, size) {
  json.buffers = [{ byteLength: size }];
  let js = new TextEncoder().encode(JSON.stringify(json));
  const jn = (js.length + 3) & ~3, total = 28 + jn + size;
  const out = new Uint8Array(total), dv = new DataView(out.buffer);
  dv.setUint32(0, 0x46546c67, true); dv.setUint32(4, 2, true); dv.setUint32(8, total, true);
  dv.setUint32(12, jn, true); dv.setUint32(16, 0x4e4f534a, true);
  out.fill(0x20, 20, 20 + jn); out.set(js, 20);
  dv.setUint32(20 + jn, size, true); dv.setUint32(24 + jn, 0x004e4942, true);
  for (const [at, bytes] of chunks) out.set(bytes, 28 + jn + at);
  return out;
}

// Copies accessors / buffer views from one GLB into another being built, each at most once.
class Copier {
  constructor(src, dst) { this.src = src; this.dst = dst; this.views = new Map(); this.accs = new Map(); }
  view(i) {
    if (!this.views.has(i)) {
      const v = this.src.json.bufferViews[i], d = this.dst, at = v.byteOffset || 0;
      const off = (d.size + 3) & ~3;
      d.chunks.push([off, this.src.bin.subarray(at, at + v.byteLength)]); d.size = (off + v.byteLength + 3) & ~3;
      this.views.set(i, d.json.bufferViews.push({ ...v, buffer: 0, byteOffset: off }) - 1);
    }
    return this.views.get(i);
  }
  accessor(i) {
    if (!this.accs.has(i)) {
      const a = { ...this.src.json.accessors[i] };
      if (a.bufferView != null) a.bufferView = this.view(a.bufferView);
      this.accs.set(i, this.dst.json.accessors.push(a) - 1);
    }
    return this.accs.get(i);
  }
  // an animation with its channels moved to other nodes: nodeOf(source node index) -> node index or null
  animation(a, nodeOf) {
    const samplers = [], channels = [];
    for (const c of a.channels) {
      const node = nodeOf(c.target.node);
      if (node == null) continue;
      const s = a.samplers[c.sampler];
      samplers.push({ ...s, input: this.accessor(s.input), output: this.accessor(s.output) });
      channels.push({ ...c, sampler: samplers.length - 1, target: { ...c.target, node } });
    }
    return channels.length ? { ...a, samplers, channels } : null;
  }
}

// ------------------------------------------------------------------ character + chosen animations
// char: the character's .glb, anims: its skeleton's animation .glb (or null), names: clips to include.
export function characterWithClips(char, anims, names) {
  const c = parseGLB(char), json = c.json;
  const dst = { json, chunks: [[0, c.bin]], size: (c.bin.byteLength + 3) & ~3 };
  const want = new Set(names);
  const list = (json.animations || []).filter((a) => want.has(a.name));
  if (anims && want.size) {
    const s = parseGLB(anims), copy = new Copier(s, dst);
    const byName = new Map(json.nodes.map((n, i) => [n.name, i]));
    const nodeOf = (i) => byName.get(s.json.nodes[i].name);
    for (const a of s.json.animations || []) {
      if (!want.has(a.name) || list.some((x) => x.name === a.name)) continue;
      const b = copy.animation(a, nodeOf);
      if (b) list.push(b);
    }
  }
  const missing = names.filter((n) => !list.some((a) => a.name === n));
  if (missing.length) throw new Error(`animation not found: ${missing.join(', ')}`);
  if (list.length) json.animations = list; else delete json.animations;
  return writeGLB(json, dst.chunks, dst.size);
}

// ------------------------------------------------------------------ one object out of a level
const mul = (a, b) => {                         // column-major 4x4
  const o = new Array(16);
  for (let c = 0; c < 4; c++) for (let r = 0; r < 4; r++) o[c * 4 + r] = a[r] * b[c * 4] + a[4 + r] * b[c * 4 + 1] + a[8 + r] * b[c * 4 + 2] + a[12 + r] * b[c * 4 + 3];
  return o;
};
function localMatrix(n) {
  if (n.matrix) return n.matrix;
  const [x, y, z, w] = n.rotation || [0, 0, 0, 1], [sx, sy, sz] = n.scale || [1, 1, 1], t = n.translation || [0, 0, 0];
  return [(1 - 2 * (y * y + z * z)) * sx, 2 * (x * y + z * w) * sx, 2 * (x * z - y * w) * sx, 0,
    2 * (x * y - z * w) * sy, (1 - 2 * (x * x + z * z)) * sy, 2 * (y * z + x * w) * sy, 0,
    2 * (x * z + y * w) * sz, 2 * (y * z - x * w) * sz, (1 - 2 * (x * x + y * y)) * sz, 0, t[0], t[1], t[2], 1];
}

// The node and everything under it, with only the meshes, textures and object animations it uses. It keeps
// its turn and size from the map but stands at the origin: a parent node takes the map position away, so
// the object's own transform (and any animation of it) stays as it was.
export function extractNode(level, index) {
  const s = parseGLB(level), J = s.json;
  const parent = new Map();
  J.nodes.forEach((n, i) => (n.children || []).forEach((k) => parent.set(k, i)));
  let up = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1];
  for (let p = parent.get(index); p != null; p = parent.get(p)) up = mul(localMatrix(J.nodes[p]), up);
  const world = mul(up, localMatrix(J.nodes[index]));

  const json = { asset: J.asset, scene: 0, scenes: [{ nodes: [0] }], nodes: [{}], meshes: [], accessors: [], bufferViews: [] };
  const dst = { json, chunks: [], size: 0 }, copy = new Copier(s, dst);
  const once = (key, make) => {                 // copy an item of a top-level list the first time it is used
    const map = new Map();
    return (i) => {
      if (!map.has(i)) { const v = make(J[key][i]); map.set(i, (json[key] = json[key] || []).push(v) - 1); }
      return map.get(i);
    };
  };
  const sampler = once('samplers', (x) => ({ ...x }));
  const image = once('images', (x) => (x.bufferView == null ? { ...x } : { ...x, bufferView: copy.view(x.bufferView) }));
  const texture = once('textures', (x) => ({ ...x, source: image(x.source), ...(x.sampler == null ? {} : { sampler: sampler(x.sampler) }) }));
  const textures = (o) => {                     // every *Texture slot of a material, extensions included
    if (Array.isArray(o) || !o || typeof o !== 'object') return o;
    return Object.fromEntries(Object.entries(o).map(([k, v]) =>
      [k, k === 'extras' ? v : /Texture$/.test(k) && v && v.index != null ? { ...v, index: texture(v.index) } : textures(v)]));
  };
  const material = once('materials', textures);
  const mesh = once('meshes', (m) => ({ ...m, primitives: m.primitives.map((p) => ({ ...p,
    attributes: Object.fromEntries(Object.entries(p.attributes).map(([k, v]) => [k, copy.accessor(v)])),
    ...(p.indices == null ? {} : { indices: copy.accessor(p.indices) }),
    ...(p.material == null ? {} : { material: material(p.material) }) })) }));
  const nodes = new Map();
  const node = (i) => {
    const n = { ...J.nodes[i] }, at = json.nodes.push(n) - 1;
    nodes.set(i, at);
    if (n.mesh != null) n.mesh = mesh(n.mesh);
    if (n.children) n.children = n.children.map(node);
    return at;
  };
  const top = node(index);
  json.nodes[0] = { name: `${J.nodes[index].name || 'object'}_origin`, children: [top],
    matrix: mul([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, -world[12], -world[13], -world[14], 1], up) };
  const anims = (J.animations || []).map((a) => copy.animation(a, (i) => nodes.get(i))).filter(Boolean);
  if (anims.length) json.animations = anims;
  for (const k of ['meshes', 'accessors', 'bufferViews']) if (!json[k].length) delete json[k];
  if (J.extensionsUsed) json.extensionsUsed = J.extensionsUsed;
  return writeGLB(json, dst.chunks, dst.size);
}

// ------------------------------------------------------------------ zip (stored: PNG, WAV and GLB hardly shrink)
let CRC = null;
function crc32(u8) {
  if (!CRC) CRC = Uint32Array.from({ length: 256 }, (_, n) => { for (let k = 0; k < 8; k++) n = n & 1 ? 0xedb88320 ^ (n >>> 1) : n >>> 1; return n; });
  let c = 0xffffffff;
  for (let i = 0; i < u8.length; i++) c = CRC[(c ^ u8[i]) & 255] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}

// files: [{ name, data: Uint8Array }] -> the zip as a list of parts, ready for new Blob(parts)
export function zipParts(files, when = new Date()) {
  const time = (when.getHours() << 11) | (when.getMinutes() << 5) | (when.getSeconds() >> 1);
  const date = ((when.getFullYear() - 1980) << 9) | ((when.getMonth() + 1) << 5) | when.getDate();
  const parts = [], central = []; let at = 0, csize = 0;
  for (const f of files) {
    const name = new TextEncoder().encode(f.name), crc = crc32(f.data), n = f.data.length;
    const fields = (dv, o) => {
      dv.setUint16(o, 20, true); dv.setUint16(o + 2, 0x0800, true); dv.setUint16(o + 4, 0, true);
      dv.setUint16(o + 6, time, true); dv.setUint16(o + 8, date, true); dv.setUint32(o + 10, crc, true);
      dv.setUint32(o + 14, n, true); dv.setUint32(o + 18, n, true); dv.setUint16(o + 22, name.length, true);
    };
    const h = new Uint8Array(30 + name.length), hv = new DataView(h.buffer);
    hv.setUint32(0, 0x04034b50, true); fields(hv, 4); h.set(name, 30);
    const c = new Uint8Array(46 + name.length), cv = new DataView(c.buffer);
    cv.setUint32(0, 0x02014b50, true); cv.setUint16(4, 20, true); fields(cv, 6); cv.setUint32(42, at, true); c.set(name, 46);
    parts.push(h, f.data); central.push(c); at += h.length + n; csize += c.length;
  }
  if (at + csize > 0xfffffff0 || files.length > 0xfffe) throw new Error('too much for one zip file; filter the list to a smaller part');
  const e = new Uint8Array(22), ev = new DataView(e.buffer);
  ev.setUint32(0, 0x06054b50, true); ev.setUint16(8, files.length, true); ev.setUint16(10, files.length, true);
  ev.setUint32(12, csize, true); ev.setUint32(16, at, true);
  return [...parts, ...central, e];
}

export const safeName = (s) => String(s).replace(/[<>:"/\\|?*\x00-\x1f]+/g, '_').replace(/[. ]+$/, '') || 'export';
