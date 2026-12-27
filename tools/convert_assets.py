"""Convert Coraline (Wii) assets into standard formats.

usage: python -I convert_assets.py <game files dir> <out dir> [options]

  --only textures,levels,characters,animations   parts to run (default: all)
  --levels l_d1ow,l_d2nw                         restrict levels
  --characters character_player,...              restrict characters
  --embed-anims                                  also put every clip inside each character .glb
  --jobs N                                       worker processes (default: CPU count)

Output:
  textures/<folder>/<key>[_<name>].png + index.json   every TexRom as RGBA PNG
  levels/<level>.glb                                  every placed object of the level, textured,
                                                      with the baked vertex lighting
  characters/<character>.glb                          skinned mesh + skeleton in bind pose
  animations/<skeleton>.glb                           skeleton + every animation clip for it
  catalog.json                                        index used by viewer/index.html
"""
import sys, os, re, glob, json, struct, time, hashlib, argparse, collections, traceback
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np
from concurrent.futures import ProcessPoolExecutor, as_completed

from coraline import hashes, descs
from coraline.vaps import Vaps
from coraline.gamedata import (GlobalData, LevelData, Dataset, Container, LEVELS, T_TEX, T_MESH, T_MESHDATA,
                               T_INST, T_BONES, T_SKIN, T_SKELANIM, T_TRACK)
from coraline.assets import (RomInstance, Grid, BoneArray, Skin4Rom, SkelAnim, AnimTrack, Ics, gltf_quat)
from coraline.gamedata import T_ICS, T_GRID
from coraline import scenes as scenes_mod
from coraline.texture import TexRom
from coraline.gltf import GLTF
from coraline.export import (SceneBuilder, PngCache, Names, add_skeleton, inverse_bind_matrices,
                             animation_channels, unique_bone_names, safe_name, hexkey)

HERE = os.path.dirname(os.path.abspath(__file__))
LEVEL_TITLES = {'l_titl': 'Title screen', 'l_cred': 'Credits', 'l_d1ow': 'Day 1, Other World',
                'l_d1nw': 'Day 1, Normal World', 'l_d2ow': 'Day 2, Other World', 'l_d2nw': 'Day 2, Normal World',
                'l_d2dw': 'Day 2, Dream World', 'l_d3ow': 'Day 3, Other World', 'l_d3nw': 'Day 3, Normal World',
                'l_d3dw': 'Day 3, Dream World', 'l_d4ow': 'Day 4, Other World', 'l_d4nw': 'Day 4, Normal World',
                'l_d4dw': 'Day 4, Dream World'}
PLAYER_SKELETON = 0x68731fef
FOG_ZONE = 0x2615AF68                       # FogZoneComponent
FOG_DEFAULT = {'color': [0.0941, 0.0784, 0.0863], 'start': 10.0, 'end': 400.0}   # SetPersonSimDefaults (@20851..5)
# characters that appear in numbers (spawn points of these are all shown; other characters show once)
CROWD_CHARACTERS = {'character_rat', 'character_mouse', 'character_spider', 'character_dogbat', 'character_snapdragon',
                    'character_porcupine', 'character_valdo', 'character_dog', 'character_dog_02', 'character_dog_sit',
                    'character_pinturtle'} | {f'character_juggle_0{i}' for i in range(1, 6)}
INSTANCE_TYPE = {0: 'static', 2: 'static', 4: 'helper', 6: 'other', 7: 'light', 17: 'object'}

np.seterr(all='ignore')
_db = None


def load_db():
    global _db
    if _db is None:
        p = os.path.join(HERE, 'hashdb.json')
        _db = hashes.HashDB.load(p) if os.path.exists(p) else None
    return _db


def bone_type_names():
    return json.load(open(os.path.join(HERE, 'schemas.json'), encoding='utf-8'))['bone_types']


# ============================================================================ textures

def texture_containers(files):
    """(output folder, label, Container) for every texture array on the disc."""
    out = []
    g = os.path.join(files, 'global')
    out.append(('global', 'gtex_s.wii', Container(Vaps(os.path.join(g, 'gtex_s.wii')), 'gtex_s.wii')))
    for ds in ('global.wii', 'legal.wii'):
        d = Dataset(os.path.join(g, ds))
        if d.get(T_TEX): out.append(('global', ds, d.get(T_TEX)))
    for lv in LEVELS:
        base = os.path.join(files, lv)
        p = os.path.join(base, f'{lv}_t.wii')
        if os.path.exists(p):
            out.append((lv, os.path.basename(p), Container(Vaps(p), os.path.basename(p))))
        p = os.path.join(base, f'g_{lv[2:]}.wii')
        if os.path.exists(p):
            d = Dataset(p)
            if d.get(T_TEX): out.append((lv, os.path.basename(p), d.get(T_TEX)))
    return out


def convert_textures_folder(files, out, folder):
    names = Names(load_db())
    os.makedirs(os.path.join(out, 'textures', folder), exist_ok=True)
    index, seen = [], set()
    for f, label, c in texture_containers(files):
        if f != folder: continue
        for i, (key, blob) in enumerate(c.entries):
            t = TexRom(blob, key)
            nm = names.exact(key)
            fname = f'{key:08x}' + (f'_{safe_name(nm)}' if nm else '') + '.png'
            rec = {'key': hexkey(key), 'name': nm, 'source': label, 'index': i, 'width': t.width, 'height': t.height,
                   'format': f'0x{t.pixtype:08x}', 'wrapS': t.wrap_s, 'wrapT': t.wrap_t, 'animated': t.animated}
            if t.runtime or t.pixtype != 0x30818000:
                rec['file'] = None; rec['note'] = 'run-time render target placeholder (no stored pixels)'
            else:
                rec['alpha'] = t.alpha_mode()
                rec['file'] = fname
                if fname not in seen:
                    from coraline.texture import save_png
                    save_png(t, os.path.join(out, 'textures', folder, fname))
                    seen.add(fname)
            index.append(rec)
    with open(os.path.join(out, 'textures', folder, 'index.json'), 'w', encoding='utf-8') as fh:
        json.dump(index, fh, indent=0)
    return folder, len(seen), len(index)


# ============================================================================ levels

def cell_listed_objects(files, level, grid_keys):
    """Grid object keys that some map cell of the Wii build loads (its permanent list or one of its view
    lists; _s table 0, FORMATS.md 3.11). The levels share the house's map, and objects no cell lists are
    never shown in that level (Day 2 Normal World lists 517 of its 2,207). None if there is no cell table."""
    from coraline.vaps import HashCompact
    p = os.path.join(files, level, f'{level}_s.wii')
    if not os.path.exists(p):
        return None
    s = open(p, 'rb').read()
    try:
        hc = HashCompact(s, 0)
    except Exception:
        return None
    idx = set()
    for k, off, size in hc.elems:
        c = s[off:off + size]
        if len(c) < 0x70:
            continue
        pn, po = struct.unpack_from('>H', c, 0x66)[0], struct.unpack_from('>I', c, 0x68)[0]
        if po + 2 * pn <= len(c):
            idx |= set(struct.unpack_from(f'>{pn}H', c, po))
        for v in range(c[3]):
            vo = struct.unpack_from('>I', c, 0x6C + 4 * v)[0]
            if vo + 2 > len(c):
                continue
            n = struct.unpack_from('>H', c, vo)[0]
            if vo + 2 + 2 * n <= len(c):
                idx |= set(struct.unpack_from(f'>{n}H', c, vo + 2))
    if not idx:
        return None
    return {grid_keys[i] for i in idx if i < len(grid_keys)}


def map_cells(files, level):
    """The level's map cells (stream `_c`, little-endian; FORMATS.md 3.11). The game draws the map objects
    of the cell the player is in (MapCellMgr::GetCell) and of the cells it links to (its cell key list:
    the house's rooms load together); the rest of the shared map, such as the house interiors seen from
    the garden, is not loaded. Each cell: its six bounding planes (n.p <= d inside), the indices of the
    cells it links to, and an index into 'objectSets' (the grid instance keys it loads; several cells
    share one set). None if the level has no cells."""
    from coraline.vaps import Vaps
    p = os.path.join(files, level, f'{level}_c.wii')
    if not os.path.exists(p):
        return None
    try:
        v = Vaps(p)
    except Exception:
        return None
    raw = []
    for key, size, off in v.entries:
        c = v.get(key)
        if not c or len(c) < 0x70:
            continue
        offs = struct.unpack_from('<8I', c, 4)
        counts = [struct.unpack_from('<H', c, 0x24 + 4 * i + 2)[0] for i in range(6)]
        if offs[0] + 96 > len(c):
            continue
        pl = struct.unpack_from('<24f', c, offs[0])
        planes = [[round(x, 4) for x in pl[i:i + 4]] for i in range(0, 24, 4)]

        def keys(i):
            n, o = counts[i], offs[2 + i]
            return list(struct.unpack_from(f'<{n}I', c, o)) if n and o + 4 * n <= len(c) else []
        raw.append((key, planes, keys(0), sorted(keys(1))))
    if not raw:
        return None
    index = {k: i for i, (k, *_r) in enumerate(raw)}
    sets, set_index, cells = [], {}, []
    for key, planes, links, objs in raw:
        t = tuple(objs)
        if t not in set_index:
            set_index[t] = len(sets); sets.append([hexkey(x) for x in objs])
        cells.append({'key': hexkey(key), 'planes': planes,
                      'links': [index[x] for x in links if x in index and x != key],
                      'objects': set_index[t]})
    return {'cells': cells, 'objectSets': sets}


def level_skies(files, L, level):
    """The level's sky dome meshes (Skydome: drawn around the camera behind everything), the one it starts
    with first: every world:changeskybox() in the level's scripts, else a dome-shaped mesh of the level
    (radius ~1000). Keys whose mesh is not on the disc (dae22221 in l_d4ow) are left out."""
    from coraline.dscript import Script
    folder = os.path.join(files, level, 'scripts')
    scripts = sorted(f for f in os.listdir(folder) if f.lower().endswith('.ds')) if os.path.isdir(folder) else []
    scripts.sort(key=lambda f: f.lower() != f'{level}.ds')              # the level's own script first
    want, found = hashes.crc('changeskybox'), []
    for f in scripts:
        try:
            sc = Script(open(os.path.join(folder, f), 'rb').read())
            for fn in sc.funcs:
                ins = fn.ins
                for i, x in enumerate(ins):
                    if x.ext and want in x.ext:                           # world.changeskybox(...)
                        for y in ins[i - 6 if i > 6 else 0:i + 8]:
                            if y.op == 5 and y.ext and L.get(T_MESH, y.ext[0]):
                                if y.ext[0] not in found: found.append(y.ext[0])
                                break
        except Exception:
            continue
    if found:
        return found
    from coraline.assets import Mesh3d, Mesh3dData
    for k, b in L.streams[T_MESH].entries:
        try:
            m = Mesh3d(b, k)
            db = L.get(T_MESHDATA, m.meshdata)
            if not db:
                continue
            p = np.array(Mesh3dData(db, m.meshdata).positions)
            if len(p) < 20:
                continue
            r = np.linalg.norm(p, axis=1)
            if r.min() > 400 and r.max() > 800 and np.abs(p.mean(0)[[0, 2]]).max() < 200:
                return [k]
        except Exception:
            continue
    return []


def write_skies(files, out, L, level, names):
    """levels/<level>_sky.glb is the sky the level starts with; any further one gets its key in the name."""
    os.makedirs(os.path.join(out, 'levels'), exist_ok=True)
    recs = []
    for sky in level_skies(files, L, level):
        gs = GLTF()
        mi = SceneBuilder(gs, L.get, PngCache(), names).mesh(sky, name=f'sky_{sky:08x}')
        if mi is None:
            continue
        gs.node(name=f'{level}_sky', mesh=mi, root=True, extras={'sky': hexkey(sky)})
        file = f'levels/{level}_sky{"_" + hexkey(sky) if recs else ""}.glb'
        recs.append({'file': file, 'key': hexkey(sky), 'bytes': gs.write_glb(os.path.join(out, file))})
    return recs


def convert_skies(files, out, level):
    return level, write_skies(files, out, LevelData(files, level, GlobalData(files)), level, Names(load_db()))


def convert_level(files, out, level):
    t0 = time.time()
    names = Names(load_db())
    glob_data = GlobalData(files)
    L = LevelData(files, level, glob_data)
    g = GLTF()
    gc = GLTF()                                 # collision geometry, same hierarchy
    sb = SceneBuilder(g, L.get, PngCache(), names)
    grid = Grid(L.grid())
    reached = set()
    counts = collections.Counter()
    missing_inst = set()
    col_mesh = {}
    col_mat = {'hull': gc.material('collision_hull', base=(0.2, 0.85, 1.0, 0.35), alpha_mode='BLEND', double_sided=True, unlit=True),
               'mesh': gc.material('collision_mesh', base=(1.0, 0.6, 0.15, 0.35), alpha_mode='BLEND', double_sided=True, unlit=True)}
    obj_anims = []                              # (name, channels, duration)
    col_tris = [0]

    def collision_mesh(key):
        if key in col_mesh: return col_mesh[key]
        blob = L.get(T_ICS, key)
        idx = None
        if blob is not None:
            try:
                ics = Ics(blob)
                prims = []
                for kind, v, t in ics.shapes:
                    if len(t) == 0: continue
                    prims.append({'attributes': {'POSITION': gc.accessor(v, minmax=True, target=34962)},
                                  'indices': gc.accessor(t.reshape(-1), 5125, 34963), 'material': col_mat[kind], 'mode': 4})
                    col_tris[0] += len(t)
                if prims: idx = gc.mesh(f'ics_{key:08x}', prims)
            except Exception:
                idx = None
        col_mesh[key] = idx
        return idx

    def track_channels(ri, node):
        """Channels on one time base: clip time 0 = the object's first key ('start' seconds)."""
        chans, end = [], 0.0
        firsts = [ri.track(k).times[0] for k in (21, 22, 23, 24, 25) if ri.track(k) is not None and ri.track(k).count]
        base = min(firsts) if firsts else 0.0
        for kind, path, quat in ((21, 'translation', False), (22, 'rotation', True), (25, 'scale', False)):
            t = ri.track(kind)
            if t is None or t.count < 2 or t.values is None: continue
            if t.is_quat != quat or (not quat and t.values.shape[1] != 3): continue
            s, e = t.times[0], t.times[-1]
            if e <= s: continue
            ts = t.sample_times(s, e)
            vals = np.array([gltf_quat(t.eval(x)) if quat else t.eval(x) for x in ts], np.float64)
            if quat:
                vals /= np.linalg.norm(vals, axis=1, keepdims=True)
                for i in range(1, len(vals)):
                    if np.dot(vals[i], vals[i - 1]) < 0: vals[i] = -vals[i]
            if np.abs(vals - vals[0]).max() < 1e-6: continue
            chans.append((node, path, (np.array(ts) - base) / 4800.0, vals, 'STEP' if t.type == 17 else 'LINEAR'))
            end = max(end, (e - base) / 4800.0)
        return chans, (end, base / 4800.0)

    def build(key, depth=0):
        """(visual node or None, collision node or None) for an instance."""
        if depth > 16:
            return None, None
        blob = L.get(T_INST, key)
        if blob is None:
            missing_inst.add(key)
            return None, None
        reached.add(key)
        ri = RomInstance(blob)
        mesh_ids = [m for m in (sb.mesh(k) for k in ri.meshes) if m is not None]
        kid_pairs = [build(ck, depth + 1) for ck in ri.children]
        kids = [a for a, b in kid_pairs if a is not None]
        ckids = [b for a, b in kid_pairs if b is not None]
        cp = ri.entry(2)
        cmesh = collision_mesh(struct.unpack_from('>I', cp, 0)[0]) if cp is not None and len(cp) >= 4 else None
        nm = names.exact(ri.key) or (names.exact(ri.meshes[0]) if ri.meshes else None) or f'inst_{ri.key:08x}'
        rot = gltf_quat(ri.rotation) if ri.has_rotation else None
        extras = {'key': hexkey(ri.key), 'type': ri.type, 'kind': INSTANCE_TYPE.get(ri.type, 'other')}
        n = cn = None
        if mesh_ids or kids:
            counts[INSTANCE_TYPE.get(ri.type, str(ri.type))] += 1
            if ri.archetype:
                extras['archetype'] = names.exact(ri.archetype) or hexkey(ri.archetype)
            if ri.meshes:
                extras['meshes'] = [hexkey(k) for k in ri.meshes]
            if ri.activation:
                extras['activation'] = hexkey(ri.activation)
            chans, dur = track_channels(ri, None)
            if chans: extras['animated'] = True
            n = g.node(name=nm, mesh=mesh_ids[0] if mesh_ids else None, translation=ri.position, rotation=rot,
                       extras=extras)
            for extra_mesh in mesh_ids[1:]:
                g.add_child(n, g.node(name=f'{nm}_mesh', mesh=extra_mesh))
            for k in kids:
                g.add_child(n, k)
            if chans:
                obj_anims.append((nm, [(n,) + c[1:] for c in chans], dur, ri.key))
        if cmesh is not None or ckids:
            cn = gc.node(name=nm, mesh=cmesh, translation=ri.position, rotation=rot, extras={'key': hexkey(ri.key)})
            for k in ckids:
                gc.add_child(cn, k)
        return n, cn

    root = g.node(name=level, root=True, extras={'level': level, 'title': LEVEL_TITLES.get(level, level)})
    croot = gc.node(name=f'{level}_collision', root=True)
    groups = {}

    def group(name, extra):
        if name not in groups:
            groups[name] = (g.node(name=name, extras={'group': extra}), gc.node(name=name))
            g.add_child(root, groups[name][0]); gc.add_child(croot, groups[name][1])
        return groups[name]

    listed = cell_listed_objects(files, level, grid.keys)
    for key in grid.keys:
        n, cn = build(key)
        if n is not None and listed is not None:
            g.j['nodes'][n].setdefault('extras', {})['cellListed'] = key in listed
        if n is not None: g.add_child(group('world', 'world')[0], n)
        if cn is not None: gc.add_child(group('world', 'world')[1], cn)
    if L.gameplay and L.gameplay.get(T_INST):
        for key, blob in L.gameplay.get(T_INST).entries:
            if key in reached: continue
            n, cn = build(key)
            if n is not None: g.add_child(group('gameplay_objects', 'gameplay')[0], n)
            if cn is not None: gc.add_child(group('gameplay_objects', 'gameplay')[1], cn)
    # streamed instances never reached from the grid (spawned by scripts)
    for key, blob in L.streams[T_INST].entries:
        if key in reached: continue
        n, cn = build(key)
        if n is not None: g.add_child(group('unplaced_objects', 'unplaced')[0], n)
        if cn is not None: gc.add_child(group('unplaced_objects', 'unplaced')[1], cn)
    for nm, chans, dur, key in obj_anims:
        g.animation(f'object:{nm}', chans, extras={'object': hexkey(key), 'duration': dur[0], 'start': round(dur[1], 4)})
    os.makedirs(os.path.join(out, 'levels'), exist_ok=True)
    skies = write_skies(files, out, L, level, names)
    path = os.path.join(out, 'levels', f'{level}.glb')
    size = g.write_glb(path)
    csize = gc.write_glb(os.path.join(out, 'levels', f'{level}_collision.glb'))
    info = {'id': level, 'title': LEVEL_TITLES.get(level, level), 'file': f'levels/{level}.glb', 'bytes': size,
            'instances': sum(counts.values()), 'instanceKinds': dict(counts), 'meshes': len(g.j['meshes']),
            'materials': len(g.j['materials']), 'textures': len(g.j['textures']),
            'triangles': sb.stats['triangles'], 'objectAnimations': len(obj_anims),
            'collision': {'file': f'levels/{level}_collision.glb', 'bytes': csize, 'triangles': col_tris[0]},
            'sky': skies[0] if skies else None, 'skies': skies, 'cellListed': None if listed is None else len(listed),
            'missing': {k: [hexkey(x) for x in sorted(v)] for k, v in sb.missing.items() if v},
            'missingInstances': [hexkey(x) for x in sorted(missing_inst)], 'seconds': round(time.time() - t0, 1)}
    return info


# ============================================================================ characters and animations

def character_descriptors(files):
    recs = descs.parse_ddf(open(os.path.join(files, 'global', 'scripts', 'char.ddf'), 'rb').read())
    ct = hashes.crc('character')
    out = []
    for r in recs:
        if r['type'] != ct: continue
        d = r['data']
        name = d[:32].split(b'\0')[0].decode('latin1')
        meshes = struct.unpack_from('>4I', d, 0x24)
        skels = struct.unpack_from('>4I', d, 0x44)
        out.append({'name': name, 'mesh': meshes[0], 'skeleton': skels[0], 'animtable': struct.unpack_from('>I', d, 0x174)[0]})
    return out


def find_character_sources(files, glob_data, chars):
    """For each character: the first level holding its mesh, skin and skeleton."""
    found = {}
    for lv in LEVELS:
        L = LevelData(files, lv, glob_data)
        for c in chars:
            if c['name'] in found: continue
            if L.get(T_MESH, c['mesh']) and L.get(T_SKIN, c['mesh']) and L.get(T_BONES, c['skeleton']):
                found[c['name']] = lv
    return found


def skin_fit(skin, skel):
    """How far a skin's bone groups sit from the bones they are bound to: mean distance between the
    centroid of each bone's (mostly) bound vertices and that bone's bind position, over the model's size.
    About 0.03-0.06 for a matching skeleton; a skin made for another bone order scores far worse."""
    bp = np.array([w[3, :3] for w in skel.world_matrices()])
    P = (np.c_[skin.positions, np.ones(len(skin.positions))] @ skin.matrix)[:, :3]
    j, w = skin.joints[:, 0], skin.weights[:, 0]
    if not len(j) or j.max() >= len(bp):
        return float('inf')
    errs = [np.linalg.norm(P[(j == b) & (w > 0.5)].mean(0) - bp[b]) for b in set(j[w > 0.5].tolist())]
    size = np.linalg.norm(P.max(0) - P.min(0))
    return float(np.mean(errs) / max(size, 1e-6)) if errs else float('inf')


def find_skin_skeletons(files, glob_data, chars, src):
    """char.ddf names the normal dog's skeleton for character_dog_02, but its skin is bound to another
    40-bone dog rig of its level (6e435e38: the same bone types in another order, a slightly different
    build), so the dog's clips tore it apart. A character whose skin fits its listed skeleton badly gets
    'skinSkeleton': the level skeleton the skin was made for (see remap_skin_joints)."""
    for c in chars:
        lv = src.get(c['name'])
        if lv is None:
            continue
        L = LevelData(files, lv, glob_data)
        try:
            skin = Skin4Rom(L.get(T_SKIN, c['mesh']), c['mesh'])
            base = skin_fit(skin, BoneArray(L.get(T_BONES, c['skeleton']), c['skeleton']))
        except Exception:
            continue
        if base < 0.1:
            continue
        best = (base, c['skeleton'])
        for k, blob in L.main.get(T_BONES).entries:
            try:
                e = skin_fit(skin, BoneArray(blob, k))
            except Exception:
                continue
            if e < best[0]:
                best = (e, k)
        if best[1] != c['skeleton'] and best[0] < 0.5 * base:
            print(f'  {c["name"]}: skin made for skeleton {best[1]:08x} ({best[0]:.3f}), not {c["skeleton"]:08x} '
                  f'({base:.3f}); rebinding it by bone type', flush=True)
            c['skinSkeleton'] = best[1]


def remap_skin_joints(skin, made_for, target):
    """Rebinds a skin made for skeleton made_for to the bones of target with the same bone type (walking
    up made_for's parents for a type target lacks). Vertex positions stay as they are, bound with target's
    bind pose, so the model keeps its shape and follows target's clips (pivots differ by a few cm)."""
    by_type = {}
    for j, b in enumerate(target.bones):
        by_type.setdefault(b.type, j)
    remap = []
    for i in range(len(made_for.bones)):
        k = i
        while k is not None and made_for.bones[k].type not in by_type:
            k = made_for.bones[k].parent
        remap.append(by_type[made_for.bones[k].type] if k is not None else 0)
    remap = np.array(remap, np.int32)
    skin.joints = remap[np.clip(skin.joints, 0, len(remap) - 1)]


def all_animations(files, glob_data):
    """[(source label, SkelAnim)] from every animation container on the disc."""
    out = []
    pa = glob_data.player_anims
    tr = [AnimTrack(b) for k, b in pa.get(T_TRACK).entries]
    for k, b in pa.get(T_SKELANIM).entries:
        out.append(('a_plyr', SkelAnim(b, tr, key=k)))
    for k, b in glob_data.streamed_anims.entries:
        out.append(('a_strm_s', SkelAnim(b, streamed=True, key=k)))
    for lv in LEVELS:
        p = os.path.join(files, lv, f'a_{lv[2:]}.wii')
        if not os.path.exists(p): continue
        d = Dataset(p)
        tr = [AnimTrack(b) for k, b in d.get(T_TRACK).entries]
        for k, b in d.get(T_SKELANIM).entries:
            out.append((lv, SkelAnim(b, tr, key=k)))
    return out


def anim_signature(a: SkelAnim):
    h = hashlib.sha1()
    h.update(struct.pack('>ff', *a.interval()))
    for bt, *ts in a.channels:
        h.update(struct.pack('>H', bt))
        for t in ts:
            h.update(b'-' if t is None else bytes([t.type]) + t.raw)
    return h.hexdigest()


def pose_error(a: SkelAnim, skel):
    """Median distance between a clip's first-frame bone positions and the skeleton's bind positions (bones
    matched by type), or None when the clip moves no bone it shares with the skeleton. Clips made for
    another rig with the same bone types (e.g. the big Other Father) are far off and play stretched."""
    by_type = {}
    for b in skel.bones:
        by_type.setdefault(b.type, b)
    start = a.interval()[0]
    errs = []
    for bt, p, r, s in a.channels:
        b = by_type.get(bt)
        if b is None or b.parent is None or b.parent < 0 or p is None or p.count == 0 or p.values is None:
            continue
        if p.values.ndim != 2 or p.values.shape[1] != 3:
            continue
        v = p.eval(start)
        if v is None: continue
        errs.append(float(np.abs(np.asarray(v, np.float64)[:3] - np.asarray(b.t, np.float64)).sum()))
    return float(np.median(errs)) if errs else None    # median: a few moving bones (movers) do not count


POSE_TOLERANCE = 0.5     # bind-pose distance above which a clip is treated as made for another rig


def assign_animations(anims, skeletons):
    """skeleton key -> [(source, SkelAnim)] using exact bone-type-set hashes, then bone-type overlap; clips
    whose bone positions do not fit a skeleton (made for a differently proportioned rig) are left out."""
    types = {k: set(b.type for b in s.bones) for k, s in skeletons.items()}
    out = collections.defaultdict(list)
    for src, a in anims:
        exact = [k for k, s in skeletons.items() if s.types_hash == a.types_hash]
        if exact:
            targets = exact
        elif src == 'a_plyr' and PLAYER_SKELETON in skeletons:
            targets = [PLAYER_SKELETON]
        else:
            at = set(a.bone_types)
            best, targets = None, []
            for k, st in types.items():
                cov = len(at & st) / max(1, len(at)); cov2 = len(at & st) / max(1, len(st))
                if cov < 0.9 or cov2 < 0.5: continue
                sc = (round(cov, 4), round(cov2, 4))
                if best is None or sc > best: best, targets = sc, [k]
                elif sc == best: targets.append(k)
        fits = [k for k in targets if (pose_error(a, skeletons[k]) or 0.0) <= POSE_TOLERANCE]
        for k in fits:
            out[k].append((src, a))
    return out


def add_clips(g, anims, skel, joint_nodes):
    """Adds de-duplicated clips; returns their catalog records."""
    seen, by_name, clips = set(), collections.Counter(), []
    keys_of = collections.defaultdict(list)          # every SkelAnim key that holds this clip
    for src, a in anims:
        sig = anim_signature(a)
        if a.key is not None and f'{a.key:08x}' not in keys_of[sig]:
            keys_of[sig].append(f'{a.key:08x}')
        if sig in seen: continue
        seen.add(sig)
        by_name[a.name] += 1
    used = collections.Counter()
    seen = set()
    for src, a in anims:
        sig = anim_signature(a)
        if sig in seen: continue
        seen.add(sig)
        name = a.name or f'anim_{a.key:08x}'
        if by_name[a.name] > 1:
            used[a.name] += 1
            name = f'{name} [{src}{"" if used[a.name] == 1 else " " + str(used[a.name])}]'
        chans, dur = animation_channels(a, skel, joint_nodes)
        if not chans: continue
        g.animation(name, chans, extras={'source': src, 'duration': dur, 'channels': a.nchannels, 'keys': keys_of[sig]})
        clips.append({'name': name, 'source': src, 'duration': round(dur, 3), 'channels': a.nchannels,
                      'keys': keys_of[sig]})
    return clips


def convert_character(files, out, char, level, anims_for_skel, embed_anims):
    t0 = time.time()
    names = Names(load_db())
    bnames = bone_type_names()
    glob_data = GlobalData(files)
    L = LevelData(files, level, glob_data)
    skel = BoneArray(L.get(T_BONES, char['skeleton']), char['skeleton'])
    skin = Skin4Rom(L.get(T_SKIN, char['mesh']), char['mesh'])
    if char.get('skinSkeleton'):
        remap_skin_joints(skin, BoneArray(L.get(T_BONES, char['skinSkeleton']), char['skinSkeleton']), skel)
    g = GLTF()
    sb = SceneBuilder(g, L.get, PngCache(), names)
    sb.min_alpha = 1.0       # the ghost boy's body is stored at alpha 0, which no script changes: drawn solid
    root, joints = add_skeleton(g, skel, bnames, root_name=f'{char["name"]}_skeleton')
    sk = g.skin(joints, inverse_bind_matrices(skel, skin), skeleton=root, name=char['name'])
    mesh = sb.mesh(char['mesh'], name=f'{char["name"]}_mesh', skin=skin)
    g.node(name=char['name'], mesh=mesh, skin=sk, root=True,
           extras={'character': char['name'], 'mesh': hexkey(char['mesh']), 'skeleton': hexkey(char['skeleton']),
                   'sourceLevel': level})
    clips = add_clips(g, anims_for_skel, skel, joints) if embed_anims else []
    os.makedirs(os.path.join(out, 'characters'), exist_ok=True)
    fn = f'characters/{safe_name(char["name"])}.glb'
    size = g.write_glb(os.path.join(out, fn))
    return {'id': char['name'], 'file': fn, 'bytes': size, 'level': level, 'mesh': hexkey(char['mesh']),
            'skeleton': hexkey(char['skeleton']), 'bones': len(skel.bones), 'vertices': sb.stats['vertices'],
            'triangles': sb.stats['triangles'], 'skinType': skin.type, 'embeddedClips': len(clips),
            'missing': {k: [hexkey(x) for x in sorted(v)] for k, v in sb.missing.items() if v},
            'seconds': round(time.time() - t0, 1)}


def convert_anim_library(files, out, skel_key, level, anims_for_skel, users):
    t0 = time.time()
    bnames = bone_type_names()
    glob_data = GlobalData(files)
    L = LevelData(files, level, glob_data)
    skel = BoneArray(L.get(T_BONES, skel_key), skel_key)
    g = GLTF()
    root, joints = add_skeleton(g, skel, bnames, root_name=f'skeleton_{skel_key:08x}')
    clips = add_clips(g, anims_for_skel, skel, joints)
    os.makedirs(os.path.join(out, 'animations'), exist_ok=True)
    fn = f'animations/{skel_key:08x}.glb'
    size = g.write_glb(os.path.join(out, fn))
    return {'skeleton': hexkey(skel_key), 'file': fn, 'bytes': size, 'characters': users, 'clips': clips,
            'seconds': round(time.time() - t0, 1)}


# ============================================================================ scenes

def _tokens(s):
    return set(t for t in re.split(r'[^a-z0-9]+', (s or '').lower()) if t and not t.isdigit() and t not in ('character', 'd1ow', 'd1nw', 'd2ow', 'd2nw', 'd2dw', 'd3ow', 'd3nw', 'd3dw', 'd4ow', 'd4nw', 'd4dw'))


def convert_scenes(files, out, level, chars, anim_skels):
    """scenes/<level>.json: placed characters, the player start and every in-engine cutscene."""
    from coraline.audio import parse_fsb4
    t0 = time.time()
    db = load_db()
    names = Names(db)
    glob_data = GlobalData(files)
    L = LevelData(files, level, glob_data)
    insts = {k: RomInstance(b) for k, b in L.streams[T_INST].entries}
    if L.gameplay and L.gameplay.get(T_INST):
        for k, b in L.gameplay.get(T_INST).entries: insts.setdefault(k, RomInstance(b))
    anim_by_key = {}
    for src, a in all_animations(files, glob_data):
        anim_by_key.setdefault(a.key, a)
    tracks_by_key = collections.defaultdict(list)
    for ds in (L.main, L.gameplay):
        if ds is not None and ds.get(T_TRACK):
            for k, b in ds.get(T_TRACK).entries:
                tracks_by_key[k].append(AnimTrack(b))
    code = level[2:]
    vo_map = {}
    for sp in sorted(glob.glob(os.path.join(files, level, 'scripts', '*.ds'))) + sorted(glob.glob(os.path.join(files, 'global', 'scripts', '*.ds'))):
        for ev, smp in scenes_mod.vo_event_map(open(sp, 'rb').read()).items():
            vo_map.setdefault(ev, smp)
    vo_samples = {}
    for p in glob.glob(os.path.join(files, level, 'vo', '*.wii')):
        for s in parse_fsb4(open(p, 'rb').read()):
            n = os.path.splitext(s.name)[0]
            vo_samples[hashes.crc(n)] = n
    by_name = {c['name']: c for c in chars}

    def char_for_anim(anim, label, is_player):
        if is_player:
            return 'character_player'
        skels = set(anim_skels.get(anim.key, []))
        cands = [c['name'] for c in chars if c['skeleton'] in skels]
        if not cands:
            return None
        want = _tokens(anim.name) | _tokens(names.exact(label) or '')
        return max(cands, key=lambda n: (len(_tokens(n) & want) - 0.01 * len(_tokens(n) - want), -len(n)))

    schemas = json.load(open(os.path.join(HERE, 'schemas.json'), encoding='utf-8'))
    arch = descs.parse_at_structured(open(os.path.join(files, 'global', 'scripts', 'archetyp.at'), 'rb').read(), schemas)
    blobs = [open(p, 'rb').read() for p in sorted(glob.glob(os.path.join(files, 'global', 'scripts', '*.ds')))]
    blobs += [open(p, 'rb').read() for p in sorted(glob.glob(os.path.join(files, level, 'scripts', '*.ds')))]
    scripts = scenes_mod.script_actions(blobs)
    from coraline.nintendo import fev_strings
    fev = os.path.join(files, 'global', 'snd_wii', 'coraline.fev')
    sound_events = scenes_mod.fev_event_sounds(fev_strings(open(fev, 'rb').read())) if os.path.exists(fev) else {}
    ex = scenes_mod.SceneExtractor(level, insts, anim_by_key, tracks_by_key, vo_map, vo_samples, char_for_anim,
                                   arch, scripts, sound_events)
    scenes = ex.run()
    for s in scenes:
        for a in s['actors']:
            nm = names.exact(a['label']) if a['label'] != scenes_mod.ACTOR else None
            a['labelName'] = nm or ('Coraline' if a['character'] == 'character_player' else
                                    (a['character'] or '').replace('character_', '').replace('_', ' ') or f'{a["label"]:08x}')
            a['label'] = f'{a["label"]:08x}'
    seen_names = collections.Counter(s['name'] for s in scenes)
    numbered = collections.Counter()
    for s in sorted(scenes, key=lambda s: (s['name'], s['position'])):       # 'door', 'door 2', ...
        if seen_names[s['name']] > 1:
            numbered[s['name']] += 1
            s['baseName'] = s['name']
            if numbered[s['name']] > 1: s['name'] = f"{s['name']} {numbered[s['name']]}"
    scenes.sort(key=lambda s: (s.get('baseName', s['name']), s['name'] != s.get('baseName', s['name']),
                               int(s['name'].rsplit(' ', 1)[1]) if ' ' in s['name'] and s['name'].rsplit(' ', 1)[1].isdigit() else 0))
    # characters placed by archetype (NPCs, enemies, the player start)
    char_ids = {hashes.crc(c['name']): c['name'] for c in chars}
    recs = descs.parse_ddf(open(os.path.join(files, 'global', 'scripts', 'char.ddf'), 'rb').read())
    rid_names = {r['id']: r['data'][:32].split(b'\0')[0].decode('latin1') for r in recs if r['type'] == hashes.crc('character')}
    arch_char = {}
    cf = hashes.crc('character')
    for a, comps in arch.items():
        for ctype, body, fields in comps:
            for fl in fields:
                if int(fl['name_hash'], 16) == cf and fl['offset'] + 4 <= len(body):
                    v = struct.unpack_from('>I', body, fl['offset'])[0]
                    if v in rid_names: arch_char[a] = rid_names[v]
    # Most of these are AI spawn points (AiCreateComponent) that a mission script switches on at one moment
    # of the story; only a set first field ('create at start', PersistenceReset) spawns with the level. So
    # one story character can have several spawn points that never coexist. Each one-of-a-kind character
    # gets one 'primary' spawn point (the one the level's scripts use most); crowds keep all of theirs.
    script_text = b''.join(blobs)
    AI_CREATE = 0x59593722
    placed, player_start = [], None
    for ri in insts.values():
        ch = None
        for ctype, d in ex.components(ri):          # per-instance value overrides the archetype default
            v = d.get(cf)
            if v is not None and len(v) >= 4 and struct.unpack_from('>I', v)[0] in rid_names:
                ch = rid_names[struct.unpack_from('>I', v)[0]]
        ch = ch or arch_char.get(ri.archetype)
        if ch is None or ch not in by_name: continue
        pos, rot = ex.world(ri)
        comps = dict(ex.components(ri))
        at_start = bool(comps.get(AI_CREATE, {}).get(0x8ddaf3ee, b'\0').strip(b'\0')) if AI_CREATE in comps else True
        rec = {'key': hexkey(ri.key), 'character': ch, 'position': [round(x, 5) for x in pos],
               'rotation': [round(x, 6) for x in rot], 'name': names.exact(ri.key),
               'atStart': at_start, '_refs': script_text.count(struct.pack('>I', ri.key))}
        cb = comps.get(AI_CREATE, {}).get(scenes_mod.F_AI_CREATECB)
        attach = ex.attachments(struct.unpack_from('>I', cb)[0]) if cb and len(cb) >= 4 else []
        if attach:
            rec['attachments'] = attach
        if ch == 'character_player':
            player_start = rec
        placed.append(rec)
    best = {}
    for r in placed:
        if r['character'] in CROWD_CHARACTERS or r['character'] == 'character_player':
            continue
        cur = best.get(r['character'])
        if cur is None or (r['atStart'], r['_refs']) > (cur['atStart'], cur['_refs']):
            best[r['character']] = r
    for r in placed:
        r['primary'] = r['character'] != 'character_player' and (r['character'] in CROWD_CHARACTERS or best.get(r['character']) is r)
        del r['_refs']
    os.makedirs(os.path.join(out, 'scenes'), exist_ok=True)
    # fog (FogZoneComponent::UpdatePersonSim -> RenderMgr_SetFog): while the player is inside a zone's box the
    # level is fogged with its colour (0xRRGGBB), linear from 'start' to 'end'; elsewhere the executable's
    # defaults. The sky dome is drawn without fog (Skydome::RenderCB turns it off).
    fog_zones = []
    for ri in insts.values():
        for ctype, d in ex.components(ri):
            if ctype != FOG_ZONE or not d.get(0x8DDAF3EE, b'\0').strip(b'\0'):
                continue
            col = struct.unpack_from('>I', d[0x665648E9])[0] if 0x665648E9 in d else 0x808080
            st = struct.unpack_from('>f', d[0x9F79558F])[0] if 0x9F79558F in d else 10.0
            en = struct.unpack_from('>f', d[0x00FC33B1])[0] if 0x00FC33B1 in d else 400.0
            pos = ex.world(ri)[0]
            lo, hi = ri.aabb
            fog_zones.append({'key': hexkey(ri.key), 'color': [((col >> s_) & 255) / 255 for s_ in (16, 8, 0)],
                              'start': round(st, 3), 'end': round(en, 3),
                              'min': [round(pos[i] + lo[i], 3) for i in range(3)],
                              'max': [round(pos[i] + hi[i], 3) for i in range(3)]})
    doc = {'level': level, 'title': LEVEL_TITLES.get(level, level), 'playerStart': player_start,
           'placedCharacters': placed, 'ambient': ex.ambient(), 'scenes': scenes,
           'fog': {'zones': fog_zones, 'default': FOG_DEFAULT}, 'map': map_cells(files, level)}
    with open(os.path.join(out, 'scenes', f'{level}.json'), 'w', encoding='utf-8') as fh:
        json.dump(doc, fh, separators=(',', ':'))
    vo_total = sum(len(a['voice']) for s in scenes for a in s['actors'])
    vo_timed = sum(1 for s in scenes for a in s['actors'] for v in a['voice'] if v['time'] is not None and v['sample'])
    return {'level': level, 'file': f'scenes/{level}.json', 'scenes': len(scenes), 'placed': len(placed),
            'actors': sum(len(s['actors']) for s in scenes), 'voice': vo_total, 'voiceTimed': vo_timed,
            'unresolvedActors': sum(1 for s in scenes for a in s['actors'] if not a['character']),
            'missingClips': sum(1 for s in scenes for a in s['actors'] for c in a['clips'] if c.get('missing')),
            'objectEvents': sum(len(s['objects']) for s in scenes), 'soundEvents': sum(len(s['sounds']) for s in scenes),
            'redirected': sum(1 for s in scenes for o in s['objects'] if 'redirectedFrom' in o),
            'ambient': len(doc['ambient']),
            'seconds': round(time.time() - t0, 1)}


# ============================================================================ driver

def run(args):
    files, out = args.files, args.out
    os.makedirs(out, exist_ok=True)
    parts = set(args.only.split(',')) if args.only else {'textures', 'levels', 'characters', 'animations', 'scenes'}
    levels = args.levels.split(',') if args.levels else LEVELS
    cat_path = os.path.join(out, 'catalog.json')
    catalog = json.load(open(cat_path, encoding='utf-8')) if os.path.exists(cat_path) else {}
    catalog.setdefault('levels', []); catalog.setdefault('characters', []); catalog.setdefault('animations', [])
    catalog.setdefault('textures', []); catalog.setdefault('scenes', [])
    jobs = args.jobs or os.cpu_count()
    t0 = time.time()

    def merge(listname, recs, key):
        old = {r[key]: r for r in catalog[listname]}
        for r in recs: old[r[key]] = r
        catalog[listname] = list(old.values())

    with ProcessPoolExecutor(max_workers=jobs) as ex:
        futs = {}
        if 'textures' in parts:
            for folder in ['global'] + [lv for lv in LEVELS if lv in levels or not args.levels]:
                futs[ex.submit(convert_textures_folder, files, out, folder)] = ('textures', folder)
        if 'levels' in parts:
            for lv in levels:
                futs[ex.submit(convert_level, files, out, lv)] = ('level', lv)
        if 'skies' in parts:                    # only the sky domes, for files converted before 'skies' existed
            for lv in levels:
                futs[ex.submit(convert_skies, files, out, lv)] = ('skies', lv)
        char_futs = {}
        if parts & {'characters', 'animations', 'scenes'}:
            glob_data = GlobalData(files)
            chars = character_descriptors(files)
            if args.characters:
                want = set(args.characters.split(','))
                chars_sel = [c for c in chars if c['name'] in want]
            else:
                chars_sel = chars
            src = find_character_sources(files, glob_data, chars)
            find_skin_skeletons(files, glob_data, chars, src)
            skeletons, skel_level = {}, {}
            for c in chars:
                lv = src.get(c['name'])
                if lv is None: continue
                if c['skeleton'] not in skeletons:
                    L = LevelData(files, lv, glob_data)
                    skeletons[c['skeleton']] = BoneArray(L.get(T_BONES, c['skeleton']), c['skeleton'])
                    skel_level[c['skeleton']] = lv
            print(f'{len(chars)} characters, {len(src)} with mesh+skin+skeleton, {len(skeletons)} skeletons', flush=True)
            anims = all_animations(files, glob_data)
            assigned = assign_animations(anims, skeletons)
            print(f'{len(anims)} animations; assigned: ' +
                  ', '.join(f'{k:08x}:{len(v)}' for k, v in sorted(assigned.items(), key=lambda kv: -len(kv[1]))), flush=True)
            users = collections.defaultdict(list)
            for c in chars:
                if c['name'] in src: users[c['skeleton']].append(c['name'])
            if 'characters' in parts:
                for c in chars_sel:
                    lv = src.get(c['name'])
                    if lv is None:
                        print(f'  skip {c["name"]}: mesh/skin/skeleton not found on the disc'); continue
                    futs[ex.submit(convert_character, files, out, c, lv, assigned.get(c['skeleton'], []),
                                   args.embed_anims)] = ('character', c['name'])
            if 'scenes' in parts:
                anim_skels = collections.defaultdict(list)
                for sk, lst in assigned.items():
                    for _, a in lst:
                        if sk not in anim_skels[a.key]: anim_skels[a.key].append(sk)
                cinfo = [{'name': c['name'], 'skeleton': c['skeleton']} for c in chars if c['name'] in src]
                for lv in levels:
                    futs[ex.submit(convert_scenes, files, out, lv, cinfo, dict(anim_skels))] = ('scenes', lv)
            if 'animations' in parts:
                want_sk = {c['skeleton'] for c in chars_sel if c['name'] in src}
                for sk in want_sk:
                    if not assigned.get(sk): continue
                    futs[ex.submit(convert_anim_library, files, out, sk, skel_level[sk], assigned[sk],
                                   users[sk])] = ('animations', f'{sk:08x}')
        tex_recs, lvl_recs, chr_recs, anim_recs, scn_recs = [], [], [], [], []
        for f in as_completed(futs):
            kind, name = futs[f]
            try:
                r = f.result()
            except Exception:
                print(f'FAILED {kind} {name}:\n{traceback.format_exc()}', flush=True)
                continue
            if kind == 'textures':
                tex_recs.append({'folder': r[0], 'images': r[1], 'entries': r[2], 'index': f'textures/{r[0]}/index.json'})
                print(f'textures {r[0]}: {r[1]} PNG', flush=True)
            elif kind == 'level':
                lvl_recs.append(r)
                print(f'level {name}: {r["instances"]} objects, {r["meshes"]} meshes, {r["triangles"]} tris, '
                      f'{r["textures"]} textures, {r["bytes"] / 1e6:.1f} MB, {r["seconds"]}s'
                      + (f', missing {sum(len(v) for v in r["missing"].values())}' if r['missing'] else ''), flush=True)
            elif kind == 'skies':
                for rec in catalog['levels']:
                    if rec['id'] == r[0]: rec['sky'], rec['skies'] = (r[1][0] if r[1] else None), r[1]
                print(f'skies {name}: {len(r[1])}', flush=True)
            elif kind == 'scenes':
                scn_recs.append(r)
                print(f'scenes {name}: {r["scenes"]} scenes, {r["actors"]} actors, voice {r["voiceTimed"]}/{r["voice"]} timed, '
                      f'{r["placed"]} placed characters, object events {r["objectEvents"]} ({r["redirected"]} redirected), sounds {r["soundEvents"]}, unresolved actors {r["unresolvedActors"]}, missing clips {r["missingClips"]}', flush=True)
            elif kind == 'character':
                chr_recs.append(r)
                print(f'character {name}: {r["bones"]} bones, {r["triangles"]} tris, {r["bytes"] / 1e6:.1f} MB', flush=True)
            else:
                anim_recs.append(r)
                print(f'animations {name}: {len(r["clips"])} clips, {r["bytes"] / 1e6:.1f} MB, {r["seconds"]}s', flush=True)
    merge('textures', tex_recs, 'folder')
    merge('levels', lvl_recs, 'id')
    merge('animations', anim_recs, 'skeleton')
    merge('scenes', scn_recs, 'level')
    for r in chr_recs:
        r['animations'] = f'animations/{r["skeleton"]}.glb'
    merge('characters', chr_recs, 'id')
    order = {lv: i for i, lv in enumerate(LEVELS)}
    catalog['levels'].sort(key=lambda r: order.get(r['id'], 99))
    catalog['characters'].sort(key=lambda r: r['id'])
    catalog['textures'].sort(key=lambda r: (r['folder'] != 'global', order.get(r['folder'], 99)))
    lib = {r['file']: r for r in catalog['animations']}
    for r in catalog['characters']:
        a = lib.get(r.get('animations'))
        r['clipCount'] = len(a['clips']) if a else 0
        if not a: r['animations'] = None
    with open(cat_path + '.tmp', 'w', encoding='utf-8') as fh:
        json.dump(catalog, fh, indent=1)
    os.replace(cat_path + '.tmp', cat_path)     # an interrupted run never leaves half a catalog
    print(f'done in {time.time() - t0:.0f}s -> {out}')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('files'); ap.add_argument('out')
    ap.add_argument('--only'); ap.add_argument('--levels'); ap.add_argument('--characters')
    ap.add_argument('--embed-anims', action='store_true'); ap.add_argument('--jobs', type=int)
    run(ap.parse_args())


if __name__ == '__main__':
    main()
