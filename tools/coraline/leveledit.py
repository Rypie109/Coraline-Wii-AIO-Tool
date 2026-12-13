"""Level editing: move, rotate and hide the placed objects (RomInstances) of a level, and write the
changed game files.

Every edit keeps each object's size, so it is a byte-for-byte replacement of the object's record
wherever the level stores it:
  * l_xxxx_r.wii  the streamed object table (one record per object)
  * l_xxxx_s.wii  the map cells' copies: each cell that uses an object keeps its own copy, read in one
                  pass when the cell streams in, and the index points at only one of them, so every copy
                  is replaced
  * g_xxxx.wii    gameplay objects (pickups, doors, ...), placed by the mission
  * l_xxxx.wii    the main dataset (scanned too, in case a record is also kept there)

Position (+0x1C, 3 floats) and rotation (+0x28, quaternion x y z w) are in the parent's space for child
objects. Hiding points the object's mesh entries at an empty mesh and its collision entries at a tiny
box far below the map; those three small assets are added to the level's mesh (_m), mesh data (_d) and
collision (_i) streams. (Day 1 Normal World's flat gallery level hides its whole map this way.)

Edits are a dict {object key: {'pos': [x, y, z], 'rot': [x, y, z, w] (engine quaternion), 'hidden': bool}}
with any of the three fields.
"""
import os, struct, math
from .gamedata import GlobalData, LevelData, T_INST, T_ICS, T_MESH, T_MESHDATA
from .hashes import crc

EMPTY_MESH, EMPTY_MD, EMPTY_ICS = (crc('leveledit_empty_' + n) for n in ('mesh', 'meshdata', 'ics'))
STREAM_OF_TYPE = {T_MESH: '_m', T_MESHDATA: '_d', T_ICS: '_i'}


def entries(b):
    """[(kind, payload offset, payload length)] of a RomInstance's entry list."""
    n = struct.unpack_from('>I', b, 0x68)[0]
    o, out = 0x6C, []
    while o < 0x6C + 4 * n:
        kind, ln = struct.unpack_from('>II', b, o)
        if ln < 2:
            break
        out.append((kind, o + 8, 4 * ln - 8))
        o += 4 * ln
    return out


def has_rotation(b):
    """Lights store zeros and cameras keep camera values in the rotation slot (RomInstance.has_rotation)."""
    if struct.unpack_from('>I', b, 4)[0] == 7 or any(k == 5 for k, _, _ in entries(b)):
        return False
    q = struct.unpack_from('>4f', b, 0x28)
    return abs(math.sqrt(sum(x * x for x in q)) - 1.0) < 0.05


def is_animated(b):
    """Objects with position / rotation tracks: the track, not the placement, decides where they are."""
    return any(k in (21, 22, 24, 25) for k, _, _ in entries(b))


def apply_edit(blob, edit):
    b = bytearray(blob)
    if edit.get('pos') is not None:
        struct.pack_into('>3f', b, 0x1C, *map(float, edit['pos']))
    if edit.get('rot') is not None:
        if not has_rotation(blob):
            raise ValueError(f'object {struct.unpack_from(">I", blob, 0)[0]:08x} has no rotation to change')
        q = [float(x) for x in edit['rot']]
        n = math.sqrt(sum(x * x for x in q)) or 1.0
        struct.pack_into('>4f', b, 0x28, *(x / n for x in q))
    if edit.get('hidden'):
        for kind, o, ln in entries(b):
            if kind in (0, 1) and ln >= 4:
                for w in range(0, min(ln, 8), 4):
                    struct.pack_into('>I', b, o + w, EMPTY_MESH)
            elif kind == 2 and ln >= 4:
                for w in range(0, min(ln, 8), 4):
                    struct.pack_into('>I', b, o + w, EMPTY_ICS)
    return bytes(b)


class Level:
    """A level of an extracted game (files = the disc's files/ folder)."""

    def __init__(self, files, level):
        self.files, self.level, self.code = files, level, level[2:]
        self.dir = os.path.join(files, level)
        gd = GlobalData(files)
        self.data = LevelData(files, level, gd)
        self.objects = {}                       # key -> (record, 'stream' | 'gameplay')
        for k, b in self.data.streams[T_INST].entries:
            self.objects.setdefault(k, (b, 'stream'))
        if self.data.gameplay and self.data.gameplay.get(T_INST):
            for k, b in self.data.gameplay.get(T_INST).entries:
                self.objects.setdefault(k, (b, 'gameplay'))

    def path(self, suffix):
        name = f'g_{self.code}.wii' if suffix == 'g' else f'{self.level}{suffix}.wii'
        return os.path.join(self.dir, name)

    def info(self):
        """{hex key: {...}} what the editor needs to know about each object."""
        out = {}
        for k, (b, src) in self.objects.items():
            out[f'{k:08x}'] = {'source': src, 'type': struct.unpack_from('>I', b, 4)[0],
                               'rotatable': has_rotation(b), 'animated': is_animated(b)}
        return out

    # ------------------------------------------------------------------ empty assets for hidden objects
    def empty_assets(self):
        from make_test_level import mesh3d_blob, meshdata_blob, box_ics
        template = None
        for k, b in self.data.streams[T_ICS].entries:
            # one convex hull (kind 0) with 2 vertex groups, 8 vertices and 6 planes: a box
            if len(b) > 0x50 and struct.unpack_from('>I', b, 0x34)[0] == 1 and \
                    struct.unpack_from('>4I', b, 0x40) == (0, 2, 8, 6):
                template = b
                break
        if template is None:
            raise RuntimeError(f'{self.level} has no box collision shape to copy for hidden objects')
        return {T_MESH: [(EMPTY_MESH, mesh3d_blob(EMPTY_MD))],
                T_MESHDATA: [(EMPTY_MD, meshdata_blob([(0, 0, 0)] * 3, [(0, 0)] * 3, [], [0, 0, 0]))],
                T_ICS: [(EMPTY_ICS, box_ics((-0.1, -1000.2, -0.1), (0.1, -1000.0, 0.1), template))]}

    # ------------------------------------------------------------------ writing
    def build(self, edits):
        """{file name: new bytes} for every level file the edits change, and a report."""
        changes, report = [], []
        for hk, e in edits.items():
            k = int(hk, 16) if isinstance(hk, str) else hk
            if k not in self.objects:
                raise KeyError(f'{self.level} has no object {k:08x}')
            old = self.objects[k][0]
            new = apply_edit(old, e)
            if new != old:
                changes.append((k, old, new))
        out = {}
        found = {k: 0 for k, _, _ in changes}
        for suffix in ('_r', '_s', 'g', ''):
            p = self.path(suffix)
            if not os.path.exists(p) or not changes:
                continue
            data = open(p, 'rb').read()
            orig = data
            for k, old, new in changes:
                n = data.count(old)
                if n:
                    data = data.replace(old, new)
                    found[k] += n
            if data != orig:
                out[os.path.basename(p)] = data
        missing = [f'{k:08x}' for k, n in found.items() if not n]
        if missing:
            raise RuntimeError('could not find the stored record of ' + ', '.join(missing))
        if any(e.get('hidden') for e in edits.values()):
            from make_test_level import extend_vaps
            for t, extra in self.empty_assets().items():
                p = self.path(STREAM_OF_TYPE[t])
                blob, n = extend_vaps(open(p, 'rb').read(), extra, pad_to=2048)
                if n:
                    out[os.path.basename(p)] = blob
        report.append(f'{len(changes)} objects changed ({sum(found.values())} stored copies), '
                      f'{sum(1 for e in edits.values() if e.get("hidden"))} hidden')
        return out, report


def write_new(path, data):
    """A fresh file: removes the old one first (it may be a hard link to other game data)."""
    if os.path.exists(path):
        os.remove(path)
    with open(path, 'wb') as fh:
        fh.write(data)


def export_to_folder(level, changed, files_root):
    """Writes the changed files into an extracted disc's files/ folder (over the level's own files)."""
    d = os.path.join(files_root, level.level)
    if not os.path.isdir(d):
        raise FileNotFoundError(f'{d} does not exist: pick the files folder of an extracted Coraline disc')
    for name, data in changed.items():
        write_new(os.path.join(d, name), data)
    return [os.path.join(d, n) for n in changed]


RIIVO_ID = 'coraline_leveledit'


def export_riivolution(level, changed, dest):
    """Riivolution patch: dest/riivolution/<id>.xml + dest/<id>/<level>/<files>. Merges with an earlier
    export to the same place (other levels' files are kept)."""
    folder = os.path.join(dest, RIIVO_ID)
    os.makedirs(os.path.join(folder, level.level), exist_ok=True)
    for name, data in changed.items():
        write_new(os.path.join(folder, level.level, name), data)
    levels = sorted(d for d in os.listdir(folder) if os.path.isdir(os.path.join(folder, d)))
    folders = '\n'.join(f'\t\t<folder disc="/{lv}" external="{lv}" />' for lv in levels)
    xml = f'''<wiidisc version="1">
\t<id game="RKLE" />
\t<options>
\t\t<section name="Coraline">
\t\t\t<option name="Level edits">
\t\t\t\t<choice name="Enabled"><patch id="{RIIVO_ID}" /></choice>
\t\t\t</option>
\t\t</section>
\t</options>
\t<patch id="{RIIVO_ID}" root="/{RIIVO_ID}">
{folders}
\t</patch>
</wiidisc>
'''
    os.makedirs(os.path.join(dest, 'riivolution'), exist_ok=True)
    with open(os.path.join(dest, 'riivolution', RIIVO_ID + '.xml'), 'w', encoding='utf-8') as fh:
        fh.write(xml)
    return [os.path.join(folder, level.level, n) for n in changed]
