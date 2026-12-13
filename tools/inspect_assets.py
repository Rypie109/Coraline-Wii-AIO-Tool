"""Structural inspection and spec validation for extracted asset entries.

usage:
  python -I inspect_assets.py <entry file or folder>       structural summary (headers only)
  python -I inspect_assets.py --validate <extracted dir>   check every entry's size against the
                                                           layout rules in FORMATS.md
Reports counts, formats, hierarchy and track types. It never decodes geometry, pixels or
animation values.
"""
import sys, os, glob, json, struct, collections
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from coraline import hashes

def u8(b, o): return b[o]
def u16(b, o): return struct.unpack_from('>H', b, o)[0]
def u32(b, o): return struct.unpack_from('>I', b, o)[0]
def s32(b, o): return struct.unpack_from('>i', b, o)[0]
def f32(b, o): return struct.unpack_from('>f', b, o)[0]

TICKS_PER_SEC = 4800.0          # 3ds Max ticks; packed keys store frames (x160 ticks)
KEY_TYPES = {0: 'LinF', 1: 'LinV', 2: 'LinQ', 3: 'LinQV', 4: 'BezF', 5: 'BezV', 8: 'TcbQ', 9: 'SplV',
             10: 'Note', 11: 'LinQ16', 12: 'LinV2', 13: 'BezV2', 14: 'LinQ8', 15: 'CatV', 16: 'LinQ14',
             17: 'StpV'}
SKIN_RECORD = {5: (16, 1), 6: (32, 1), 3: (48, 2), 4: (80, 2)}     # bytes per record, vertices per record
TEX_KIND = {3: 'CI8, 2x256 16-bit palette', 4: 'RGB', 5: 'RGBA8', 6: 'CMPR', 7: 'CMPR+alpha', 8: 'packed'}

def pad32(n, mask=31):
    return 32 - (n & mask)

# ----------------------------------------------------------------------------- per type

def mesh3ddata(b):
    flags, nv = u32(b, 0), u32(b, 4)
    nidx, ngroups = u32(b, 20), u16(b, 28)
    fmt = flags & 0xF
    size = 124 + 12 * nv + pad32(12 * nv)
    if fmt in (3, 0xB): size += 12 * nv + pad32(12 * nv)
    if fmt in (9, 0xB): size += 8 * nv + pad32(8 * nv, 0x18)
    groups_at = size
    size += 32 * ngroups + 2 * nidx
    texs = [u32(b, groups_at + 32 * g) for g in range(ngroups)] if groups_at + 32 * ngroups <= len(b) else []
    info = {'vertices': nv, 'indices': nidx, 'groups': ngroups,
            'attributes': 'pos' + (' nrm' if fmt in (3, 0xB) else '') + (' uv' if fmt in (9, 0xB) else ''),
            'lighting': {0: 'none', 0x10000: 'vertex colour', 0x20000: 'normals', 0x30000: 'normals+colour'}[flags & 0x30000],
            'primitive': 'tristrip' if flags & 0x800 else 'triangles', 'textures': texs}
    return info, size

def mesh3d(b):
    flags, n = u16(b, 0), u8(b, 2)
    return {'flags': f'0x{flags:04x}', 'extra_words': n, 'meshdata': u32(b, 8),
            'colour_bytes': len(b) - 16 - 4 * n}, None

def texrom(b):
    pt, fl, w, h = u32(b, 0), u16(b, 4), u16(b, 6), u16(b, 8)
    kind = pt >> 28
    bpp = (pt >> 20) & 0xFF
    bw, bh = (8, 8) if kind in (6, 7) or pt == 0x80528004 else (4, 4) if kind in (4, 5) else (1, 1)
    lvl0 = max(w, bw) * max(h, bh) * bpp // 8
    size = 128 + lvl0 + u32(b, 12) + (1024 if kind == 3 else 0)
    runtime = bool(fl & 0x400)          # GL_AddTexRom skips upload: filled at run time, stored pixels unused
    return {'format': f'0x{pt:08x} ({TEX_KIND.get(kind, "?")}, {bpp} bpp)', 'size': f'{w}x{h}', 'flags': f'0x{fl:04x}',
            'wrap_s': bool(fl & 8), 'wrap_t': bool(fl & 16), 'runtime_texture': runtime}, (None if runtime else size)

def bones(b, names):
    nb, nm = u16(b, 2), u8(b, 5)
    tree = []
    for i in range(nb):
        o = 12 + 44 * i
        if o + 44 > len(b): break
        p, t = u8(b, o + 40), u16(b, o + 42)
        tree.append((i, None if p == 255 else p, names[t] if t < len(names) else t))
    markers = []
    for m in range(nm):
        o = 12 + 44 * nb + 32 * m
        if o + 32 <= len(b): markers.append(u8(b, o + 28))
    return {'bones': nb, 'markers': nm, 'types_hash': u32(b, 8), 'hierarchy': tree, 'marker_parents': markers}, \
        12 + 44 * nb + 32 * nm

def skin4rom(b):
    t, n = u8(b, 68), u32(b, 72)
    rec, per = SKIN_RECORD.get(t, (0, 0))
    return {'skin_type': t, 'records': n, 'vertices': n * per,
            'influences': 1 if t in (5, 6) else 2, 'normals': t in (4, 6)}, 96 + n * rec if rec else None

def skelanim(b, names, streamed=False):
    n = u32(b, 72)
    start, end = f32(b, 64), f32(b, 68)
    name = b[:64].split(b'\0', 1)[0].decode('latin1')
    ch = []
    for i in range(min(n, 64)):
        t = u16(b, 88 + 2 * i)
        refs = [s32(b, 216 + 12 * i + 4 * k) for k in range(3)]
        ch.append((names[t] if t < len(names) else t, refs))
    info = {'name': name, 'channels': n, 'start_s': start / TICKS_PER_SEC, 'duration_s': (end - start) / TICKS_PER_SEC,
            'notetrack': s32(b, 80), 'types_hash': u32(b, 84), 'refs': 'byte offsets' if streamed else 'track indices',
            'channel_bones': ch}
    if not streamed:
        return info, 216 + 12 * n
    # streamed: tracks follow the header; every offset must land on a valid track
    ok = True
    for _, refs in ch:
        for r in refs:
            if r != -1:
                if not (216 + 12 * n <= r < len(b)): ok = False; continue
                _, tsz = animtrack(b[r:])
                if r + tsz > len(b): ok = False
    info['tracks_inside_entry'] = ok
    return info, None

def animtrack(b):
    t, stride, flags, n = u8(b, 0), u8(b, 1), u8(b, 2), u16(b, 4)
    info = {'key_type': KEY_TYPES.get(t, t), 'keys': n, 'key_words': stride,
            'pre_loop': flags & 3, 'post_loop': (flags >> 2) & 3}
    return info, 8 + 4 * n * stride

INSTANCE_KINDS = {0: 'mesh', 1: 'mesh', 2: 'collision', 4: 'light', 5: 'camera', 8: 'ref', 12: 'tree',
                  14: 'components', 19: 'cell info', 20: 'children', 21: 'position track',
                  22: 'rotation track', 23: 'notetrack', 24: 'spline path', 25: 'vector track'}

def rominstance(b):
    import math
    nw = u32(b, 0x68); o, end = 0x6C, 0x6C + 4 * u32(b, 0x68)
    entries, ok = [], end == len(b)
    while ok and o < end:
        k, ln = u32(b, o), u32(b, o + 4)
        if ln < 2 or o + 4 * ln > end: ok = False; break
        if 21 <= k <= 25:                                   # embedded AnimTrack must fill the entry
            pl = b[o + 8: o + 4 * ln]
            _, tsz = animtrack(pl)
            if not (tsz <= len(pl) < tsz + 4): ok = False
        entries.append((INSTANCE_KINDS.get(k, k), ln - 2))
        o += 4 * ln
    itype = u32(b, 4)
    q = struct.unpack_from('>4f', b, 0x28)
    has_cam = any(k == 'camera' for k, _ in entries)
    if itype not in (6, 7) and not has_cam:                 # lights store no rotation, cameras other values
        n = math.sqrt(sum(x * x for x in q)) if all(abs(x) < 1e18 for x in q) else 1e30
        ok = ok and abs(n - 1) <= 1e-3
    mn, mx = struct.unpack_from('>3f', b, 0x50), struct.unpack_from('>3f', b, 0x5C)
    ok = ok and all(a <= c + 1e-4 for a, c in zip(mn, mx))
    return {'key': f'{u32(b, 0):08x}', 'instance_type': itype, 'archetype': u32(b, 0x18),
            'position': struct.unpack_from('>3f', b, 0x1C), 'rotation': q, 'radius': f32(b, 0x4C),
            'entries': entries, 'valid': ok}, None

def ics(b):
    ok = u32(b, 0) == 0x1EE7BABE
    n, o, shapes = u32(b, 52), 64, []
    for _ in range(n):
        if o + 16 > len(b): ok = False; break
        kind, h = u32(b, o), o + 4
        if kind == 1:
            V, T, M = u32(b, h), u32(b, h + 4), u32(b, h + 8)
            shapes.append(('triangle soup', V, T)); o = h + 28 + 12 * V + 6 * T + (2 if T & 1 else 0) + ((M + 15) & ~15)
        else:
            N, nv, P = u32(b, h), u32(b, h + 4), u32(b, h + 8)
            shapes.append(('convex hull', nv, P)); o = h + 44 + 48 * N + 16 * P
    return {'shapes': len(shapes), 'kinds': collections.Counter(s[0] for s in shapes),
            'valid': ok and o == len(b)}, None

def grid(b):
    n, n2 = u32(b, 0), u16(b, 8)
    return {'instances': n, 'second_table': n2, 'valid': 16 + 12 * n + 8 * n2 == len(b)}, None

def cell(b, big_endian, ninst=None):
    e = '>' if big_endian else '<'
    U16 = lambda o: struct.unpack_from(e + 'H', b, o)[0]
    U32 = lambda o: struct.unpack_from(e + 'I', b, o)[0]
    ok, views = True, b[3]
    names = ('cells', 'instances', 'collision', 'meshes', 'mesh data', 'textures')
    counts = {}
    for i, nm in enumerate(names):
        off, cnt = U32(12 + 4 * i), U16(38 + 4 * i)
        counts[nm] = cnt
        ok = ok and off + 4 * cnt <= len(b)
    for li, off in enumerate([U32(108 + 4 * v) for v in range(views)] + [U32(104)]):
        c, o = (U16(off), off + 2) if li < views else (U16(102), off)
        if o + 2 * c > len(b) or (ninst and any(U16(o + 2 * k) >= ninst for k in range(c))): ok = False
    return {'byte_order': 'big-endian (Wii)' if big_endian else 'little-endian (PS2, unconverted)',
            'views': views, 'resource_keys': counts, 'permanent_objects': U16(102), 'valid': ok}, None

def area(b):
    w = struct.unpack_from('>16I', b, 0)
    data = 64 + w[12] + 4 * w[7]
    if not w[10]:
        return {'key': f'{w[0]:08x}', 'navigation': False, 'valid': data <= len(b)}, None
    d = struct.unpack_from('>13I', b, data)
    secbase = data + 52 + d[5]
    end = secbase + d[6] + 4 * d[1] + 28 * d[2] + 8 * d[3]
    offs = struct.unpack_from(f'>{d[0]}I', b, data + 52) if d[0] else ()
    return {'key': f'{w[0]:08x}', 'navigation': True, 'sectors': d[0], 'neighbours': d[1], 'portals': d[2],
            'saved_portals': d[3], 'valid': end == len(b) and all(o + 36 <= d[6] for o in offs)}, None

# ----------------------------------------------------------------------------- driver

def kind_of(path):
    return os.path.splitext(path)[1][1:]

def inspect(path, names, db):
    b = open(path, 'rb').read()
    k = kind_of(path)
    if k == 'mesh3ddata': return mesh3ddata(b)
    if k == 'mesh3d': return mesh3d(b)
    if k == 'texrom': return texrom(b)
    if k == 'bones': return bones(b, names)
    if k == 'skin4rom': return skin4rom(b)
    if k == 'skelanim': return skelanim(b, names)
    if k == 'skelanimstr': return skelanim(b, names, streamed=True)
    if k == 'animtrack': return animtrack(b)
    if k == 'rominstance': return rominstance(b)
    if k == 'ics': return ics(b)
    if k == 'grid': return grid(b)
    if k == 'area': return area(b)
    if k == 'cell':
        q = path.replace(os.sep, '/')
        lvl = os.path.relpath(path, ROOT).replace(os.sep, '/').split('/')[0] if ROOT else None
        return cell(b, big_endian='_s/cell/' in q, ninst=GRID_SIZES.get(lvl))
    return None, None

GRID_SIZES = {}   # level folder -> grid instance count, filled by validate()
ROOT = None       # extracted root, set by validate() so cells can find their level's grid

def paired_meshdata_dir(folder):
    """Folder holding the Mesh3dData that a folder of Mesh3d entries refers to."""
    parent, base = os.path.split(folder)
    if base.endswith('_m'): return os.path.join(parent, base[:-2] + '_d')          # streamed l_xxxx_m
    if base == '03_mesh3d': return os.path.join(parent, '04_mesh3ddata')           # dataset slot
    return None

def validate(root, names, db):
    global ROOT
    ROOT = root
    stats = collections.defaultdict(lambda: [0, 0, 0])      # type -> [checked, ok, mismatch]
    bad = collections.defaultdict(list)
    unpaired = 0
    for p in glob.glob(os.path.join(root, '**', '*.grid'), recursive=True):
        lvl = os.path.relpath(p, root).replace(os.sep, '/').split('/')[0]
        GRID_SIZES[lvl] = u32(open(p, 'rb').read(4), 0)
    meshdata_nv = {}
    for p in glob.glob(os.path.join(root, '**', '*.mesh3ddata'), recursive=True):
        b = open(p, 'rb').read(8)
        meshdata_nv[(os.path.dirname(p), os.path.basename(p).split('_', 1)[1].rsplit('.', 1)[0])] = u32(b, 4)
    for p in glob.glob(os.path.join(root, '**', '*.*'), recursive=True):
        k = kind_of(p)
        if k in ('csv', 'txt', 'bin'): continue
        b = open(p, 'rb').read()
        try:
            info, expect = inspect(p, names, db)
        except Exception as ex:
            stats[k][2] += 1; bad[k].append((p, str(ex))); continue
        if info is None: continue
        st = stats[k]; st[0] += 1
        if k == 'mesh3d':                       # colours = 4 bytes per vertex of the paired mesh data
            d = paired_meshdata_dir(os.path.dirname(p))
            nv = meshdata_nv.get((d, f'{info["meshdata"]:08x}')) if d else None
            if nv is None:                       # mesh data lives in another container: not checkable
                st[0] -= 1; unpaired += 1; continue
            # byte +2 = n switchable external lights: n light ids, then 2^n precomputed per-vertex
            # RGBA sets (one for every on/off combination of those lights)
            ok = info['colour_bytes'] in (0, 4 * nv * (1 << info['extra_words']))
        elif 'valid' in info:
            ok = info['valid']
        elif k == 'skelanimstr':
            ok = info['tracks_inside_entry']
        elif expect is None:
            ok = len(b) >= 128 if k == 'texrom' else True
        else:
            ok = expect == len(b) or (expect <= len(b) < expect + 32 and not any(b[expect:]))   # tail padding
        if ok: st[1] += 1
        else:
            st[2] += 1
            if len(bad[k]) < 8: bad[k].append((p, f'expected {expect}, size {len(b)}'))
    for k in sorted(stats):
        c, o, m = stats[k]
        print(f'{k:12s} checked {c:6d}   match {o:6d}   mismatch {m:4d}')
    if unpaired:
        print(f'  ({unpaired} mesh3d entries not checked: their mesh data is in another container)')
    for k, items in bad.items():
        for p, why in items:
            print(f'  {k}: {os.path.relpath(p, root)}: {why}')

def main():
    here = os.path.dirname(os.path.abspath(__file__))
    schemas = json.load(open(os.path.join(here, 'schemas.json'), encoding='utf-8'))
    names = schemas['bone_types']
    dbp = os.path.join(here, 'hashdb.json')
    db = hashes.HashDB.load(dbp) if os.path.exists(dbp) else None
    if len(sys.argv) < 2 or (sys.argv[1] == '--validate' and len(sys.argv) < 3):
        print(__doc__); sys.exit(2)
    if sys.argv[1] == '--validate':
        validate(sys.argv[2], names, db); return
    target = sys.argv[1]
    files = [target] if os.path.isfile(target) else sorted(glob.glob(os.path.join(target, '*.*')))
    for p in files:
        info, _ = inspect(p, names, db)
        if info is None: continue
        print(os.path.basename(p))
        for k, v in info.items():
            if k in ('hierarchy', 'channel_bones'):
                print(f'  {k}:')
                for row in v: print('    ', row)
            elif k == 'textures':
                print(f'  textures: ' + ', '.join((db.get(t) if db and db.get(t) else f'#{t:08x}') for t in v))
            else:
                print(f'  {k}: {v}')

if __name__ == '__main__':
    main()
