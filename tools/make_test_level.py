"""Builds l_test, the level of the developers' unused "test" mission, as a character gallery.

universe.ddf and wissions.ddf still describe a 12th world, "test" (city l_test, script
l_test/scripts/l_test.ds, Day 1 Normal World's gameplay data), but the l_test folder is not on the disc.
This module makes one:

  * l_test = Day 1 Normal World (l_d1nw), the level the test mission borrows from, with every character's
    skeleton and skin added to its main dataset and every character's meshes (all LODs), mesh data and
    textures added to its streamed files. The engine builds a character from data already loaded for the
    level (Character::Character -> DB_GetBones / DB_GetSkin, Mesh3dStr / TexRomStr from the level's
    streams), so this is what lets one level hold all of them.
  * a new l_test.ds with the mission's functions (wissions.ddf names them test_preload, test_startup, ...)
    and a gallery: characters are spawned in pages with mission:aicreatetable() (the call the game uses
    for scripted NPCs, physical = 'never' so they stay put), beamed into a grid in front of the start
    marker, and play clips with person:playanim(<SkelAnim key>), which queues the clip directly
    (PersonSim::StateUserAnim -> Character::PlayAnim user overload).
  * a patched wissions.ddf: the test record's script list gets l_camera.ds (its camera callback forwards
    to Day 1 Normal World's) and its checkpoint uses Day 1 Normal World's start marker.

Container format: FORMATS.md 2.1-2.5 (VarArray 'vaps' + HashCompact; a Dataset is a VarArray of VarArrays).
"""
import os, sys, struct, shutil, collections
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from coraline.vaps import Vaps
from coraline.hashes import crc

BASE = 'l_d1nw'
START_MARKER = 0x6bf0f4f6          # Day 1 Normal World's first checkpoint marker (a RomInstance in l_d1nw_r)
PERSON_DESC = 0xa4119e94           # a [person] descriptor the game uses for scripted NPCs
AI_CLASS = 0x011e1670              # the AI class of the game's scripted NPCs
PAGE = 6                           # characters per gallery page (SkelAnimCache holds 32 streamed clips)
MAX_CLIPS = 60                     # clips per character in the gallery's animation lists
MAX_STREAMED_CLIP = 100 * 1024     # bigger streamed clips (cutscenes) are left out: see MEMORY below
PRELOAD_CANDIDATES = ('character_dog', 'character_dog_02', 'character_rat', 'character_mouse',
                      'character_other_mother_hand', 'character_valdo', 'character_cat',
                      'character_floppy_bobinski', 'character_other_spink', 'character_dogbat',
                      'character_dog_sit', 'character_pinturtle')
PRELOADS = 9
# MEMORY: the level runs close to the end of the game's main heap. Removed characters' models stay
# cached in PersonSimMgr's pool of 25 (dropped only when it fills) and the clip cache keeps up to 32
# streamed clips, some of them 300+ KB cutscene clips; together they ran the heap out after a few pages
# (a 12-byte allocation in SkelAnimCache::GetAnim failed). So streamed clips over MAX_STREAMED_CLIP are
# skipped, and PRELOADS small characters (whose animation tables are level clips) are preloaded for good:
# that leaves the pool about 15 slots for the pages, so old pages' models are dropped much sooner.
RUNTIME_ANIM_SOURCES = {'a_strm_s', 'a_plyr', BASE}   # clips the game can load in l_test


# ---------------------------------------------------------------------------------------- containers
def build_vaps(entries, align_shift, type_id=0, conv=0, flags16=0x0c00, pad_to=0):
    """VarArray bytes for [(key, blob)] (element order = HashCompact bucket order, as the game's files)."""
    n = len(entries)
    nb = max(4, n // 4)
    buckets = collections.defaultdict(list)
    for key, blob in entries:
        buckets[key % nb].append((key, blob))
    ordered, first = [], []
    for b in range(nb):
        first.append(len(ordered))
        ordered += buckets[b]
    table = struct.pack('>6I', nb, n, 0x20, 0x20 + 4 * nb, 12, 0x01000000) + b'\0' * 8
    table += struct.pack(f'>{nb}I', *first)
    align = 1 << align_shift
    elem_tbl = bytearray()
    data = bytearray()
    for key, blob in ordered:
        off = len(data)
        elem_tbl += struct.pack('>III', key, len(blob), off)
        data += blob
        data += b'\0' * (-len(data) % align)
    table += elem_tbl
    data_off = 0x20 + len(table)
    data_off += -data_off % align
    head = b'vaps' + struct.pack('>HHIHHIIII', 1, 3, n, align_shift, flags16, len(data), type_id, conv, data_off)
    out = bytearray(head + table)
    out += b'\0' * (data_off - len(out))
    out += data
    if pad_to:
        out += b'\0' * (-len(out) % pad_to)
    return bytes(out)


def read_vaps(blob):
    v = Vaps(blob)
    shift, flags16 = struct.unpack_from('>HH', blob, 0x0C)
    return v, shift, flags16


def vaps_entries(v):
    """[(key, blob)] in element (HashCompact) order."""
    return [(k, v.data[v.header_size + off: v.header_size + off + size]) for k, size, off in v.entries]


def extend_vaps(blob, extra, pad_to=0):
    """The same VarArray with extra (key, blob) entries whose keys it does not have yet."""
    v, shift, flags16 = read_vaps(blob)
    have = {k for k, _, _ in v.entries}
    entries = vaps_entries(v) + [(k, b) for k, b in extra if k not in have]
    return build_vaps(entries, shift, v.unk14, v.unk18, flags16, pad_to), len(entries) - len(v.entries)


def rekey_vaps(blob, old, new, transform=None):
    """The same VarArray with entry key old renamed to new (and its blob passed through transform)."""
    v, shift, flags16 = read_vaps(blob)
    entries = [(new, transform(b) if transform else b) if k == old else (k, b) for k, b in vaps_entries(v)]
    if not any(k == new for k, _ in entries):
        raise SystemExit(f'no entry {old:08x} to rename')
    return build_vaps(entries, shift, v.unk14, v.unk18, flags16)


def extend_dataset(blob, extra_by_type, rekey=None):
    """A Dataset (VarArray of VarArrays keyed by type) with extra entries in the given nested types;
    rekey = {type: (old key, new key)} renames an entry of a nested type."""
    v, shift, flags16 = read_vaps(blob)
    out, added = [], 0
    for key, sub in vaps_entries(v):
        t = struct.unpack_from('>I', sub, 0x14)[0]
        if rekey and t in rekey:
            sub = rekey_vaps(sub, *rekey[t])
        if t in extra_by_type:
            sub, n = extend_vaps(sub, extra_by_type.pop(t))
            added += n
        out.append((key, sub))
    if extra_by_type:
        raise SystemExit(f'{BASE}.wii has no nested array of type {sorted(extra_by_type)}')
    return build_vaps(out, shift, v.unk14, v.unk18, flags16), added


# ---------------------------------------------------------------------------------------- assets
def gallery_characters(files):
    """[(descriptor name, source level, descriptor)] for every character the disc has mesh+skin+bones for."""
    import convert_assets as ca
    from coraline.gamedata import GlobalData
    gd = GlobalData(files)
    chars = ca.character_descriptors(files)
    src = ca.find_character_sources(files, gd, chars)
    from make_debug_mod import PLAY_AS
    order = [s for _, lst in PLAY_AS for _, s in lst]
    names = [c['name'] for c in chars if c['name'] in src]
    names.sort(key=lambda n: (order.index(n) if n in order else len(order), n))
    by = {c['name']: c for c in chars}
    return gd, [(n, src[n], by[n]) for n in names]


def collect_assets(files, gd, gallery):
    """{type: [(key, blob)]} of everything the gallery characters need, from their source levels."""
    from coraline.gamedata import LevelData, T_MESH, T_MESHDATA, T_TEX, T_SKIN, T_BONES
    from coraline.assets import Mesh3d, Mesh3dData
    raw = open(os.path.join(files, 'global', 'scripts', 'char.ddf'), 'rb').read()
    from coraline.descs import parse_ddf
    descs = {r['data'][:32].split(b'\0')[0].decode('latin1'): r['data']
             for r in parse_ddf(raw) if r['type'] == crc('character')}
    out = collections.defaultdict(dict)
    levels = {}
    for name, lv, c in gallery:
        L = levels.get(lv) or levels.setdefault(lv, LevelData(files, lv, gd))
        d = descs[name]
        out[T_BONES][c['skeleton']] = L.get(T_BONES, c['skeleton'])
        out[T_SKIN][c['mesh']] = L.get(T_SKIN, c['mesh'])
        tex = set()
        for mk in struct.unpack_from('>4I', d, 0x24):
            mb = L.get(T_MESH, mk) if mk else None
            if not mb:
                continue
            out[T_MESH][mk] = mb
            m = Mesh3d(mb, mk)
            db = L.get(T_MESHDATA, m.meshdata)
            if db:
                out[T_MESHDATA][m.meshdata] = db
                tex |= {g.tex for g in Mesh3dData(db).groups if g.tex}
        ntex = struct.unpack_from('>I', d, 0x58)[0]
        if 0 < ntex <= 7:
            tex |= set(struct.unpack_from(f'>{ntex}I', d, 0x5C)) - {0}
        for t in tex:
            if gd.gtex.get(t) or (gd.global_ds.get(T_TEX) and gd.global_ds.get(T_TEX).get(t)):
                continue                                     # global texture: always available
            b = L.get(T_TEX, t)
            if b:
                out[T_TEX][t] = b
    return {t: sorted(v.items()) for t, v in out.items()}


def gallery_clips(files, gd, gallery):
    """{descriptor name: [SkelAnim key]} of clips that fit the character and are loadable in l_test."""
    import convert_assets as ca
    from coraline.gamedata import LevelData, T_BONES
    from coraline.assets import BoneArray
    skels = {}
    for name, lv, c in gallery:
        if c['skeleton'] not in skels:
            skels[c['skeleton']] = BoneArray(LevelData(files, lv, gd).get(T_BONES, c['skeleton']), c['skeleton'])
    anims = [(s, a) for s, a in ca.all_animations(files, gd) if s in RUNTIME_ANIM_SOURCES]
    assigned = ca.assign_animations(anims, skels)
    static = {a.key for s, a in anims if s in STATIC_ANIM_SOURCES}
    streamed_size = {k: len(b) for k, b in gd.streamed_anims.entries}
    out = {}
    for name, lv, c in gallery:
        keys, seen = [], set()
        for src, a in assigned.get(c['skeleton'], []):
            if a.key is None or a.key in seen:
                continue
            if a.key not in static and streamed_size.get(a.key, 0) > MAX_STREAMED_CLIP:
                continue
            seen.add(a.key)
            keys.append(a.key)
        keys.sort(key=lambda k: k not in static)      # level clips first: they take no cache slot
        out[name] = keys[:MAX_CLIPS]
    safe_animtables(files, gallery, static, {a.key: a for s, a in anims}, assigned, {n for n, k in out.items() if k})
    return out


# The game's streamed-clip cache (SkelAnimCache) has 32 slots and crashes when all are in use. Every clip
# in a character's animation table takes one while the character's data stays in PersonSimMgr's pool (it
# is only evicted when that pool of 25 fills), even a clip that isn't in this level. Paging through the
# gallery piled these up (2, 12, 19, 31, 51 by page 5). Characters whose table names any clip l_test does
# not hold as level data get another of the game's tables made only of level clips: one whose clips fit
# the character's skeleton if there is one, otherwise Mr Bobinsky's (the character's own clip is played
# over it straight away). Characters with no playable clip keep their own table: any other table's idle would
# bend their body, and their own (unloadable) clips just leave them in their default pose.
STATIC_ANIM_SOURCES = {'a_plyr', BASE}
ANIMTABLE_TYPE = 0xf23f5e29
FALLBACK_ANIMTABLE = 0x6d40fa0e      # Mr Bobinsky's: one clip, part of l_d1nw


def animtables(blob):
    """{table key: [clip key]} for every animation table descriptor in ai_descs.ddf."""
    out, tag = {}, struct.pack('>I', ANIMTABLE_TYPE)
    i = blob.find(tag)
    while i >= 0:
        if i % 4 == 0 and i >= 4:
            n = struct.unpack_from('>I', blob, i + 0x14)[0]
            if n < 200:
                out[struct.unpack_from('>I', blob, i - 4)[0]] = [
                    struct.unpack_from('>I', blob, i + 0x18 + 28 * j + 4)[0] for j in range(n)]
        i = blob.find(tag, i + 1)
    return out


def safe_animtables(files, gallery, static, anim_by_key, assigned, playable):
    """Points each gallery character's descriptor at an animation table made only of level clips.
    Returns {name: (old table, new table, 'fits' | 'fallback')} for the ones changed."""
    tables = animtables(open(os.path.join(files, 'global', 'scripts', 'ai_descs.ddf'), 'rb').read())
    level = {k: v for k, v in tables.items() if v and set(v) <= static and all(c in anim_by_key for c in v)}
    if FALLBACK_ANIMTABLE not in level:
        raise SystemExit('the gallery fallback animation table is not made of level clips')
    changed = {}
    for name, _, c in gallery:
        own = tables.get(c['animtable'])
        c['static_table'] = bool(own) and set(own) <= static
        if not own or set(own) <= static:
            continue
        fits = {a.key for _, a in assigned.get(c['skeleton'], [])}
        if name not in playable:    # no clip of its own to play: keep its table (default pose, no borrowed idle)
            continue
        good = sorted(k for k, v in level.items() if set(v) <= fits)
        pick = good[0] if good else FALLBACK_ANIMTABLE      # its own clip plays over this idle at once
        changed[name] = (c['animtable'], pick, 'fits' if good else 'fallback')
        c['animtable'] = pick
        c['static_table'] = True
    return changed


# ---------------------------------------------------------------------------------------- level files
def write_new(path, data):
    """Writes a fresh file (removing any old one first: it may be a hard link to the original game data)."""
    if os.path.exists(path):
        os.remove(path)
    with open(path, 'wb') as fh:
        fh.write(data)


def link_or_copy(src, dst):
    if os.path.exists(dst):
        os.remove(dst)
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


# ---------------------------------------------------------------------------------------- flat world
# Day 1 Normal World's map with every placed object made invisible and intangible, plus one big floor.
# All edits keep sizes, so object indices, cells and the _s duplicates stay valid: each object's mesh
# entries point at an empty mesh and its collision entries at a tiny box 1 km below; the kitchen floor
# tile next to the start marker becomes a 200 x 200 m floor (its kitchen tile texture repeated per metre).
FLOOR_INSTANCE = 0x3882baa0
FLOOR_HALF = 100.0                  # visible floor: 200 x 200 m
FLOOR_COLLISION_HALF = 40.0         # solid part: 80 x 80 m around the start
FLOOR_Y = -4.5                      # the start marker's height
FLOOR_TEX = 0x80193a38              # the kitchen's green patterned floor, repeated every 2 m
K = {n: crc('gallery_' + n) for n in ('empty_mesh', 'empty_md', 'empty_ics', 'floor_mesh', 'floor_md', 'floor_ics',
                                     'floor_obj')}


def mesh3d_blob(md_key):
    return struct.pack('>HBBIII', 0, 0, 0, 0, md_key, 0)


def meshdata_blob(positions, uvs, groups, indices):
    """Mesh3dData: positions + UVs (format 9), triangle list, no lighting. groups = [(tex, first, count, flags)]."""
    V, I, G = len(positions), len(indices), len(groups)
    lo = [min(p[k] for p in positions) for k in range(3)]
    hi = [max(p[k] for p in positions) for k in range(3)]
    c = [(a + b) / 2 for a, b in zip(lo, hi)]
    ext = [(b - a) / 2 for a, b in zip(lo, hi)]
    radius = sum(e * e for e in ext) ** 0.5
    # +0x2C: bounding sphere (centre, radius), then three rows (axis, half-extent): as the game's meshes
    bounds = struct.pack('>4f', *c, radius) + b''.join(
        struct.pack('>4f', *[1.0 if k == r else 0.0 for k in range(3)], ext[r]) for r in range(3))
    head = struct.pack('>IIIIIIIHHIII', 0x9, V, 0, 0, 0, I, 0, G, 0, 0, 0, 0) + bounds   # +0x20 ptr, +0x24/28 UV scroll
    head += bytes(0x7C - len(head))
    data = b''.join(struct.pack('>3f', *p) for p in positions)
    data += b'\0' * (32 - (12 * V & 31))
    data += b''.join(struct.pack('>2f', *t) for t in uvs)
    data += b'\0' * (32 - (8 * V & 0x18))
    for tex, first, count, flags in groups:
        data += struct.pack('>IffIHHH', tex, 1.0, 0.0, flags, first, count, 1) + b'\0' * 10
    data += struct.pack(f'>{I}H', *indices)
    out = head + data
    return out + b'\0' * (-len(out) % 32)


def box_ics(lo, hi, template):
    """ICS with one convex hull (kind 0): an axis-aligned box. Header words copied from a game box."""
    c = [(a + b) / 2 for a, b in zip(lo, hi)]
    head = bytearray(template[:0x40])
    struct.pack_into('>3f', head, 4, *c)
    struct.pack_into('>I', head, 0x34, 1)
    body = struct.pack('>IIII', 0, 2, 8, 6) + struct.pack('>8f', lo[0], lo[1], lo[2], 0, hi[0], hi[1], hi[2], 0)
    for x in (lo[0], hi[0]):
        ys, zs = (lo[1], lo[1], hi[1], hi[1]), (lo[2], hi[2], lo[2], hi[2])
        body += struct.pack('>12f', x, x, x, x, *ys, *zs)
    for n, w in (((-1, 0, 0), lo[0]), ((0, -1, 0), lo[1]), ((0, 0, -1), lo[2]),
                 ((0, 0, 1), -hi[2]), ((0, 1, 0), -hi[1]), ((1, 0, 0), -hi[0])):
        body += struct.pack('>4f', *n, w)
    return bytes(head) + body


def instance_entries(b):
    n = struct.unpack_from('>I', b, 0x68)[0]
    o, out = 0x6C, []
    while o < 0x6C + 4 * n:
        kind, ln = struct.unpack_from('>II', b, o)
        out.append((kind, b[o + 8: o + 4 * ln]))
        o += 4 * ln
    return out


def flat_assets(files, gd):
    """{type: [(key, blob)]} for the empty mesh, the floor mesh and their collision boxes."""
    from coraline.gamedata import LevelData, T_MESH, T_MESHDATA, T_ICS, T_TEX
    L = LevelData(files, BASE, gd)
    template = L.streams[T_ICS].get(0x429049c0)            # a small box from the kitchen
    if not L.get(T_TEX, FLOOR_TEX):
        raise SystemExit(f'{BASE} has no texture {FLOOR_TEX:08x} for the gallery floor')
    # The floor reuses the kitchen tile's own mesh data and collision keys (rewritten in place, same
    # size): a map cell preloads the resources on its key lists, so data under new keys would only
    # stream in after the player has already fallen through.
    from coraline.gamedata import T_INST
    from coraline.assets import Mesh3d
    tile = L.streams[T_INST].get(FLOOR_INSTANCE)
    ents = dict((kind, pay) for kind, pay in reversed(instance_entries(tile)))
    md_key = Mesh3d(L.get(T_MESH, struct.unpack_from('>I', ents[0], 4)[0])).meshdata
    ics_key = struct.unpack_from('>I', ents[2], 4)[0]
    old_md, old_ics = L.get(T_MESHDATA, md_key), L.get(T_ICS, ics_key)
    h = FLOOR_HALF
    quad = [(-h, 0, -h), (h, 0, -h), (h, 0, h), (-h, 0, h)]
    floor_md = meshdata_blob(quad, [(x / 2, z / 2) for x, _, z in quad], [(FLOOR_TEX, 0, 6, 2)], [0, 1, 2, 0, 2, 3])
    c = FLOOR_COLLISION_HALF                                # Havok drops bodies outside its world bounds
    floor_ics = box_ics((-c, -1.0, -c), (c, 0.0, c), template)
    if len(floor_md) > len(old_md) or len(floor_ics) != len(old_ics):
        raise SystemExit('the floor does not fit the kitchen tile it replaces')
    floor_md += b'\0' * (len(old_md) - len(floor_md))
    empty_md = meshdata_blob([(0, 0, 0)] * 3, [(0, 0)] * 3, [], [0, 0, 0])
    extra = {T_MESH: [(K['empty_mesh'], mesh3d_blob(K['empty_md']))],
             T_MESHDATA: [(K['empty_md'], empty_md)],
             T_ICS: [(K['empty_ics'], box_ics((-0.1, -1000.2, -0.1), (0.1, -1000.0, 0.1), template))]}
    # The floor the level script spawns (componentmgr:createfromrominstance, as the game does with gameplay
    # props): an object in the always-loaded gameplay dataset with its own resident mesh, texture and box.
    obj = bytearray(tile)
    struct.pack_into('>I', obj, 0, K['floor_obj'])
    struct.pack_into('>3f', obj, 0x1C, 0, 0, 0)
    struct.pack_into('>f', obj, 0x4C, h * 1.5)
    struct.pack_into('>6f', obj, 0x50, -h, -1.0, -h, h, 0.5, h)
    n = struct.unpack_from('>I', obj, 0x68)[0]
    o = 0x6C
    while o < 0x6C + 4 * n:
        kind, ln = struct.unpack_from('>II', obj, o)
        if kind in (0, 1):
            struct.pack_into('>II', obj, o + 8, K['floor_mesh'], K['floor_mesh'])
        elif kind == 2:
            struct.pack_into('>II', obj, o + 8, K['floor_ics'], K['floor_ics'])
        o += 4 * ln
    spawn = {T_INST: [(K['floor_obj'], bytes(obj))],
             T_MESH: [(K['floor_mesh'], mesh3d_blob(K['floor_md']))],
             T_MESHDATA: [(K['floor_md'], meshdata_blob(quad, [(x / 2, z / 2) for x, _, z in quad],
                                                        [(FLOOR_TEX, 0, 6, 2)], [0, 1, 2, 0, 2, 3]))],
             T_TEX: [(FLOOR_TEX, L.get(T_TEX, FLOOR_TEX))],
             T_ICS: [(K['floor_ics'], floor_ics)]}
    return extra, [], spawn            # (the kitchen tile is no longer rewritten: see is_ground_floor)


def flatten_instance(b, floor_pos=None):
    """The same RomInstance with its meshes and collision replaced (empty, or the floor)."""
    b = bytearray(b)
    n = struct.unpack_from('>I', b, 0x68)[0]
    o = 0x6C
    while o < 0x6C + 4 * n and not floor_pos:                 # the floor keeps its (rewritten) mesh and box
        kind, ln = struct.unpack_from('>II', b, o)
        if kind in (0, 1):                                    # key + name (MeshComponent uses the name)
            struct.pack_into('>II', b, o + 8, K['empty_mesh'], K['empty_mesh'])
        elif kind == 2:                                       # key + name (RomInstance_IcsName)
            struct.pack_into('>II', b, o + 8, K['empty_ics'], K['empty_ics'])
        o += 4 * ln
    if floor_pos:
        h = FLOOR_HALF
        struct.pack_into('>3f', b, 0x1C, *floor_pos)
        struct.pack_into('>4f', b, 0x28, 0, 0, 0, 1)
        struct.pack_into('>f', b, 0x4C, h * 1.5)
        struct.pack_into('>6f', b, 0x50, -h, -2.0, -h, h, 0.5, h)
    return bytes(b)


def is_ground_floor(b):
    """The house's own ground-floor surfaces (flat, unrotated except about Y, top at the start marker's
    height). They stay visible and solid: original data the map's cells already preload, render and collide."""
    kinds = {k for k, _ in instance_entries(b)}
    if not (0 in kinds and 2 in kinds):
        return False
    p = struct.unpack_from('>3f', b, 0x1C)
    q = struct.unpack_from('>4f', b, 0x28)
    lo = struct.unpack_from('>3f', b, 0x50)
    hi = struct.unpack_from('>3f', b, 0x5C)
    return abs(q[0]) < 1e-3 and abs(q[2]) < 1e-3 and hi[1] - lo[1] < 0.35 and -4.75 < p[1] + hi[1] < -4.3


TILE_SOURCE = 0x683b1c7b           # the living room's wooden floor (17.5 x 13.7 m, flat, top at the start's height)
TILE_GRID = (range(-5, 7), range(-5, 6))   # columns x rows of copies around it: about 210 x 150 m


def floor_tiles(L):
    """{key: blob}: hidden objects built exactly like the wooden floor (same entry layout, so same size)
    turned into copies of it, side by side in a grid around the original. Each keeps its own key, so the
    map's cells still list it; the object nearest each grid spot is used, so tiles stay near their cells."""
    from coraline.gamedata import T_INST
    src = L.streams[T_INST].get(TILE_SOURCE)
    sig = lambda b: [(k, len(p)) for k, p in instance_entries(b)]
    lo, hi = struct.unpack_from('>3f', src, 0x50), struct.unpack_from('>3f', src, 0x5C)
    x0, y0, z0 = struct.unpack_from('>3f', src, 0x1C)
    spots = [(x0 + i * (hi[0] - lo[0]), z0 + j * (hi[2] - lo[2])) for i in TILE_GRID[0] for j in TILE_GRID[1]
             if (i, j) != (0, 0)]
    cands = {k: struct.unpack_from('>3f', b, 0x1C) for k, b in L.streams[T_INST].entries
             if k != TILE_SOURCE and k != START_MARKER and sig(b) == sig(src)}
    if len(cands) < len(spots):
        raise SystemExit(f'only {len(cands)} objects can become floor tiles, {len(spots)} needed')
    pairs = sorted(((p[0] - sx) ** 2 + (p[2] - sz) ** 2, k, n) for k, p in cands.items()
                   for n, (sx, sz) in enumerate(spots))
    out, used = {}, set()
    for _, k, n in pairs:
        if k in out or n in used:
            continue
        b = bytearray(src)
        struct.pack_into('>I', b, 0, k)
        struct.pack_into('>3f', b, 0x1C, spots[n][0], y0, spots[n][1])
        out[k] = bytes(b); used.add(n)
    return out


def flatten_streams(files, gd, dst_dir, replace):
    """Writes l_test_r and l_test_s with every RomInstance flattened (in place, both copies)."""
    from coraline.gamedata import LevelData, T_INST
    from coraline.vaps import HashCompact
    L = LevelData(files, BASE, gd)
    start = L.streams[T_INST].get(START_MARKER)
    sx, _, sz = struct.unpack_from('>3f', start, 0x1C)
    floor_pos = (sx, FLOOR_Y, sz)
    r = bytearray(open(os.path.join(files, BASE, BASE + '_r.wii'), 'rb').read())
    v = Vaps(bytes(r))
    tiles = floor_tiles(L)
    new = {}
    for k, size, off in v.entries:
        o = v.header_size + off
        if k in tiles:
            blob = tiles[k]
        elif k == TILE_SOURCE:
            blob = bytes(r[o:o + size])
        else:
            blob = flatten_instance(r[o:o + size])
        r[o:o + size] = blob
        new[k] = blob
    sdup = bytearray(open(os.path.join(files, BASE, BASE + '_s.wii'), 'rb').read())
    o, tabs = 0, []
    for i in range(6):
        hc = HashCompact(bytes(sdup), o); tabs.append(hc); o += hc.size
    # the _s file keeps one copy of an object per map cell that uses it (read in one pass per cell), and
    # its index points at only one of them, so every copy is patched
    import numpy as np
    orig = open(os.path.join(files, BASE, BASE + '_r.wii'), 'rb').read()
    old = {k: orig[v.header_size + off: v.header_size + off + size] for k, size, off in v.entries}
    words = np.frombuffer(bytes(sdup[:len(sdup) // 4 * 4]), '>u4')
    patched = 0
    for idx in np.nonzero(np.isin(words, np.array(list(old), dtype=np.uint32)))[0]:
        pos, k = int(idx) * 4, int(words[idx])
        if sdup[pos:pos + len(old[k])] == old[k] and old[k] != new[k]:
            sdup[pos:pos + len(old[k])] = new[k]; patched += 1
    for old_b, new_b in replace:                              # every copy of the floor's mesh data / box
        sdup = sdup.replace(old_b, new_b)
    for suffix, data in (('_r', r), ('_s', sdup)):
        write_new(os.path.join(dst_dir, 'l_test' + suffix + '.wii'), data)
    return len(new), patched


def flatten_gameplay(files, dst_dir, extra, spawn):
    """l_test/g_test.wii: Day 1 Normal World's gameplay dataset with its objects flattened too, plus the
    spawnable floor (object, mesh, mesh data, texture, and a new collision array for its box)."""
    from coraline.gamedata import T_INST, T_MESH, T_MESHDATA, T_ICS
    raw = open(os.path.join(files, BASE, 'g_d1nw.wii'), 'rb').read()
    v, shift, flags16 = read_vaps(raw)
    out, sub_fmt = [], None
    spawn = dict(spawn)
    for key, sub in vaps_entries(v):
        t = struct.unpack_from('>I', sub, 0x14)[0]
        sv, ss, sf = read_vaps(sub)
        sub_fmt = sub_fmt or (ss, sf)
        ents = vaps_entries(sv)
        if t == T_INST:
            ents = [(k, flatten_instance(b)) for k, b in ents]
        if t in (T_MESH, T_MESHDATA):
            ents += [e for e in extra[t] if e[0] in (K['empty_mesh'], K['empty_md'])]
        have = {k for k, _ in ents}
        ents += [e for e in spawn.pop(t, []) if e[0] not in have]
        out.append((key, build_vaps(ents, ss, sv.unk14, sv.unk18, sf)))
    for t, ents in spawn.items():                             # types the dataset did not have (collision)
        out.append((t, build_vaps(ents, sub_fmt[0], t, 0, sub_fmt[1])))
    write_new(os.path.join(dst_dir, 'g_test.wii'), build_vaps(out, shift, v.unk14, v.unk18, flags16))


# The grid's second table sizes the streamer's memory pools: (block size, count) bins reserved out of the
# stream heap when the level starts (StreamMgrMemory::InitMemPools; at least 3 MB is taken either way).
# Day 1 Normal World reserves 9.3 MB for its house. The gallery streams almost none of that, but its
# characters' models and clips (not in those bins) are allocated from what is left of the same heap; when
# that ran out, StreamMgr::StreamEntry read data into a null buffer and memory got corrupted (missing
# models, then a crash in the clip cache). The bins are scaled down to the 3 MB minimum.
STREAM_POOL_BUDGET = 0x300000


def shrink_stream_pools(grid):
    b = bytearray(grid)
    n, m = struct.unpack_from('>IH', b, 0)[0], struct.unpack_from('>H', b, 8)[0]
    off = 16 + 12 * n
    if off + 8 * m != len(b):
        raise SystemExit('unexpected grid layout')
    bins = [struct.unpack_from('>IH', b, off + 8 * i) for i in range(m)]
    total = sum(size * cnt for size, cnt in bins)
    scale = min(1.0, STREAM_POOL_BUDGET / total)
    for i, (size, cnt) in enumerate(bins):
        struct.pack_into('>H', b, off + 8 * i + 4, int(cnt * scale))
    left = sum(size * struct.unpack_from('>H', b, off + 8 * i + 4)[0] for i, (size, _) in enumerate(bins))
    assert left <= STREAM_POOL_BUDGET
    return bytes(b)


def build_level_folder(files, dest_files, assets):
    """Writes dest_files/l_test from files/l_d1nw plus the gallery assets. Returns a short report."""
    from coraline.gamedata import T_MESH, T_MESHDATA, T_TEX, T_SKIN, T_BONES
    src_dir = os.path.join(files, BASE)
    dst_dir = os.path.join(dest_files, 'l_test')
    os.makedirs(dst_dir, exist_ok=True)
    report = []
    for dp, dns, fns in os.walk(src_dir):
        rel = os.path.relpath(dp, src_dir)
        if rel.split(os.sep)[0] == 'scripts':
            continue                                         # l_test gets its own script
        os.makedirs(os.path.join(dst_dir, rel), exist_ok=True)
        for f in fns:
            g = f.replace(BASE, 'l_test').replace('a_d1nw', 'a_test')
            if rel == '.' and g in ('l_test.wii', 'l_test_m.wii', 'l_test_d.wii', 'l_test_t.wii', 'l_test_i.wii',
                                    'l_test_r.wii', 'l_test_s.wii'):
                continue                                     # rebuilt below
            if rel == '.' and f == 'g_d1nw.wii':
                continue                                     # the mission loads l_d1nw/g_d1nw itself
            link_or_copy(os.path.join(dp, f), os.path.join(dst_dir, rel, g))
    main = open(os.path.join(src_dir, BASE + '.wii'), 'rb').read()
    # the level's grid (type 5) is looked up by the city name: DB_GetCityGrid(Crc32("l_test"))
    blob, n = extend_dataset(main, {T_BONES: assets.get(T_BONES, []), T_SKIN: assets.get(T_SKIN, [])},
                             rekey={5: (crc(BASE), crc('l_test'), shrink_stream_pools)})
    write_new(os.path.join(dst_dir, 'l_test.wii'), blob)
    report.append(f'l_test.wii: +{n} skeletons/skins, {len(blob) / 1e6:.2f} MB (was {len(main) / 1e6:.2f})')
    from coraline.gamedata import GlobalData, T_ICS
    gd = GlobalData(files)
    flat, replace, spawn = flat_assets(files, gd)
    n_inst, n_dup = flatten_streams(files, gd, dst_dir, replace)
    flatten_gameplay(files, dst_dir, flat, spawn)
    report.append(f'flat world: {n_inst} objects hidden ({n_dup} duplicate copies), {len(TILE_GRID[0])} x {len(TILE_GRID[1])} wooden floor tiles')
    for suf, t in (('_m', T_MESH), ('_d', T_MESHDATA), ('_t', T_TEX), ('_i', T_ICS)):
        raw = open(os.path.join(src_dir, BASE + suf + '.wii'), 'rb').read()
        blob, n = extend_vaps(raw, assets.get(t, []) + flat.get(t, []), pad_to=2048)
        for old_b, new_b in replace:
            blob = blob.replace(old_b, new_b)
        write_new(os.path.join(dst_dir, 'l_test' + suf + '.wii'), blob)
        report.append(f'l_test{suf}.wii: +{n} entries')
    return report


def patch_wissions(files):
    """wissions.ddf with the test mission's script list and checkpoint fixed up."""
    from coraline.descs import parse_ddf
    raw = bytearray(open(os.path.join(files, 'global', 'scripts', 'wissions.ddf'), 'rb').read())
    p = 4
    while p < len(raw):
        rid = struct.unpack_from('>I', raw, p)[0]
        size = struct.unpack_from('>I', raw, p + 20)[0]
        if rid == crc('test'):
            d = p + 24
            rows = ['l_test/scripts/l_test.ds', 'global/scripts/l_camera.ds', 'global/scripts/ai_gen.ds',
                    'l_test/g_test', 'l_test/a_test']
            if raw[d + 0x184: d + 0x184 + 8] != b'l_test/s' or struct.unpack_from('>I', raw, d + 0xB1C)[0] != 0xae06cf76:
                raise SystemExit('wissions.ddf: the test mission record is not the expected retail one')
            struct.pack_into('>I', raw, d + 0x180, len(rows))
            for i, r in enumerate(rows):
                raw[d + 0x184 + 0x80 * i: d + 0x184 + 0x80 * (i + 1)] = r.encode('latin1').ljust(0x80, b'\0')
            struct.pack_into('>I', raw, d + 0xB1C, START_MARKER)
            parse_ddf(bytes(raw))
            return bytes(raw)
        p += 24 + size
    raise SystemExit('wissions.ddf has no test mission')


# ---------------------------------------------------------------------------------------- l_test.ds
F_CAMUPDATE_D1NW = 0xe697bfda       # l_camera.ds: Day 1 Normal World's camera-zone callback
MISSION_FUNCS = {'startup': 0x38cf843e, 'camupdate': 0xdebd27de, 'player1create': 0xec82462a,
                 'player2create': 0x758b1790}


def preloads(gallery):
    """Small characters kept loaded for the whole visit (see MEMORY): only ones whose animation table is
    made of level clips, so they pin no clip-cache slots."""
    by = {n: c for n, _, c in gallery}
    return [n for n in PRELOAD_CANDIDATES if n in by and by[n].get('static_table')][:PRELOADS]


def pages_of(gallery):
    return [gallery[i:i + PAGE] for i in range(0, len(gallery), PAGE)]


def slot_offset(i):
    """Position of slot i on a page, relative to the start marker: one row, 3 apart, 5 ahead."""
    return (i - (PAGE - 1) / 2) * 3.0, 5.0


def build_script(gallery, clips):
    """Bytes of l_test.ds: the test mission's functions and the gallery."""
    from make_debug_mod import Asm
    from coraline.dscript import MAGIC, Script
    H = {n: crc(n) for n in ('AI', 'removefrommission', 'destroy', 'beam', 'sethomeposition', 'person', 'playanim', 'objpos', 'world',
                             'aicreatetable', 'name', 'marker', 'aiclass', 'character', 'animtable', 'priority',
                             'physical', 'never', 'createcb', 'mod', 'missionmgr', 'getcurrentmission',
                             'playermgr', 'player', 'enableability', 'run', 'pullup', 'pushboxstep',
                             'x', 'y', 'z', 'angle', 'createtimer')}
    G_PAGE, G_ANIM, G_POS = crc('gal_page'), crc('gal_anim'), crc('gal_pos')
    funcs = {}
    pages = pages_of(gallery)

    def fn(name, a, nparams=0):
        funcs[crc(name) if isinstance(name, str) else name] = (nparams, a.w)

    class A(Asm):
        def newtable(self, r): self.w.append(22 | r << 8)
        def setindex(self, tbl, key, val): self.w.append(26 | tbl << 8 | key << 16 | val << 24)
        def binop(self, op, dst, a, b): self.w.append(op | a << 8 | b << 16 | dst << 24)
        def mission(self, r):                                  # r = missionmgr:getcurrentmission()
            self.gget(20, H['missionmgr']); self.callm(20, H['getcurrentmission'], ret=r)
        def ai_of(self, r, name):                              # r = mission.AI[name] (may be nil)
            self.mission(21); self.fget(22, 21, H['AI']); self.fget(r, 22, crc(name))

    # mission functions
    for f in ('test_preload', 'test_unload', 'test_update', 'test_cleanup'):
        a = A(); a.ret(); fn(f, a, 1 if f in ('test_update', 'test_cleanup') else 0)
    a = A()                                                    # startup: the HUD setup every retail level
    a.callg(0xecfa4922, [('r', 0)])                            # runs (creates ui_health, which the pause
    a.callg(0x2cdb7b98)                                        # menu hides), then the gallery after 1 s
    a.gget(20, H['world']); a.callm(20, H['objpos'], [('h', START_MARKER)], ret=11)
    a.gget(21, crc('componentmgr'))                            # the floor (see flat_assets)
    a.callm(21, crc('createfromrominstance'), [('h', K['floor_obj']), ('r', 11), False])
    a.callg(H['createtimer'], [('g', crc('gal_start')), 1.0, 1]); a.ret()
    fn(MISSION_FUNCS['startup'], a, 1)
    a = A(); a.callg(F_CAMUPDATE_D1NW, [('r', 0)]); a.ret(); fn(MISSION_FUNCS['camupdate'], a, 1)
    a = A()                                                    # player 1: same abilities as the retail levels
    a.num(10, 1); a.eq(11, 0, 10); j = a.jmpifnot(11)
    a.gget(20, H['playermgr']); a.callm(20, H['player'], [0], ret=12)
    a.gset(12, H['player'])                                    # player = playermgr:player(0)
    a.callm(12, H['enableability'], [('h', H['run'])])
    a.callm(12, H['enableability'], [('h', H['pullup']), True])
    a.callm(12, H['enableability'], [('h', H['pushboxstep']), True])
    a.label(j); a.ret(); fn(MISSION_FUNCS['player1create'], a, 1)
    a = A(); a.ret(); fn(MISSION_FUNCS['player2create'], a, 1)

    # gallery state and clip tables
    a = A()
    a.num(10, 0); a.gset(10, G_PAGE); a.gset(10, G_ANIM)
    a.gget(20, H['world']); a.callm(20, H['objpos'], [('h', START_MARKER)], ret=11); a.gset(11, G_POS)
    a.gget(21, H['playermgr']); a.callm(21, crc('beam'), [('r', 11)])     # back onto the floor
    for name in preloads(gallery):                                        # see MEMORY
        a.gget(21, crc('personsimmgr')); a.callm(21, crc('preload'), [('h', crc(name))])
    for name, _, _ in gallery:
        keys = clips.get(name, [])
        a.newtable(12)
        for i, k in enumerate(keys):
            a.num(13, i); a.hash(14, k); a.setindex(12, 13, 14)
        a.gset(12, crc('gal_clips_' + name))
    a.callg(crc('gal_show'))
    a.ret(); fn('gal_start', a)

    # per character: place (create callback) and play the current clip
    for pi, page in enumerate(pages):
        for si, (name, _, c) in enumerate(page):
            dx, dz = slot_offset(si)
            a = A()
            a.gget(20, G_POS)
            a.newtable(10)
            for axis, off in (('x', dx), ('y', 0.0), ('z', dz)):
                a.fget(11, 20, H[axis]); a.num(12, off); a.binop(10, 13, 11, 12); a.fset(10, H[axis], 13)
            a.num(13, 180); a.fset(10, H['angle'], 13)
            a.callm(0, H['beam'], [('r', 10)])
            a.callm(0, H['sethomeposition'], [('r', 10)])
            a.callg(crc('gal_play_' + name), [('r', 0)])
            a.ret(); fn('gal_cb_' + name, a, 1)
            a = A()                                            # clip number gal_anim mod n (no clips: idle)
            n = len(clips.get(name, []))
            if n:
                a.callm(0, H['person'], ret=10)
                a.gget(20, G_ANIM); a.num(21, n); a.callg(H['mod'], [('r', 20), ('r', 21)], ret=11)
                a.gget(22, crc('gal_clips_' + name)); a.iget(12, 22, 11)
                a.callm(10, H['playanim'], [('r', 12), 0, True])
            a.ret(); fn('gal_play_' + name, a, 1)
        a = A()                                                # spawn page pi
        for name, _, c in page:
            a.newtable(10)
            for field, v in (('name', ('h', crc('gal_' + name))), ('marker', ('h', START_MARKER)),
                             ('aiclass', ('h', AI_CLASS)), ('person', ('h', PERSON_DESC)),
                             ('character', ('h', crc(name))), ('animtable', ('h', c['animtable'])),
                             ('priority', 2), ('physical', ('h', H['never'])),
                             ('createcb', ('g', crc('gal_cb_' + name)))):
                a.load(11, v); a.fset(10, H[field], 11)
            a.mission(12)
            a.callm(12, H['aicreatetable'], [('r', 10)])
        a.ret(); fn(f'gal_spawn_{pi}', a)
        a = A()                                                # remove page pi
        # ai:destroy() removes a character at once but leaves mission.AI[name] pointing at it, so the next
        # page change destroyed it again (crash); ai:remove() clears that entry but only queues the removal
        # (characters stayed on screen). So: take it off the mission's list, then destroy it.
        for name, _, _ in page:
            a.ai_of(10, 'gal_' + name); j = a.jmpifnot(10)
            a.callm(10, H['removefrommission']); a.callm(10, H['destroy']); a.label(j)
        a.ret(); fn(f'gal_clear_{pi}', a)
        a = A()                                                # replay page pi with the current clip number
        for name, _, _ in page:
            a.ai_of(10, 'gal_' + name); j = a.jmpifnot(10)
            a.callg(crc('gal_play_' + name), [('r', 10)]); a.label(j)
        a.ret(); fn(f'gal_replay_{pi}', a)

    def by_page(fname, prefix):
        a = A()
        a.gget(20, G_PAGE)
        for pi in range(len(pages)):
            a.num(21, pi); a.eq(22, 20, 21); j = a.jmpifnot(22)
            a.callg(crc(f'{prefix}{pi}')); a.ret(); a.label(j)
        a.ret(); fn(fname, a)
    a = A()                                                    # gal_show: clear every page, spawn the current
    for pi in range(len(pages)):
        a.callg(crc(f'gal_clear_{pi}'))
    a.callg(crc('gal_spawn_cur')); a.ret(); fn('gal_show', a)
    by_page('gal_spawn_cur', 'gal_spawn_')
    by_page('gal_replay_cur', 'gal_replay_')

    def step(fname, glob, delta, modulo, then):
        a = A()
        a.gget(20, glob); a.num(21, delta); a.binop(10, 22, 20, 21)          # v = glob + delta
        if modulo:
            a.num(23, modulo); a.callg(H['mod'], [('r', 22), ('r', 23)], ret=22)
        else:                                                               # clamp at 0
            a.num(23, 0); a.binop(18, 24, 22, 23); j = a.jmpifnot(24)        # if v < 0 then v = 0
            a.num(22, 0); a.label(j)
        a.gset(22, glob)
        if glob == G_PAGE:
            a.num(25, 0); a.gset(25, G_ANIM)
        a.callg(crc(then)); a.ret(); fn(fname, a)
    step('gal_next_anim', G_ANIM, 1, 0, 'gal_replay_cur')
    step('gal_prev_anim', G_ANIM, -1, 0, 'gal_replay_cur')
    step('gal_next_page', G_PAGE, 1, len(pages), 'gal_show')
    step('gal_prev_page', G_PAGE, len(pages) - 1, len(pages), 'gal_show')

    blob = bytearray(struct.pack('>II', MAGIC, len(funcs)))
    for h, (np_, code) in funcs.items():
        blob += struct.pack('>III', h, np_, len(code)) + struct.pack(f'>{len(code)}I', *code)
    Script(bytes(blob))
    return bytes(blob)
