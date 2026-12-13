"""Unpack every Coraline (Wii) data container into its raw entries, with manifests.

usage: python -I extract.py <game files dir> <out dir> [hashdb.json]

Entries are written byte-for-byte in the game's own formats (see FORMATS.md); nothing is
converted. Each container gets a folder with one file per entry plus manifest.csv:
    index (VarArray element index, the number other data uses to refer to it),
    key (Crc32 of the name, or a type/element id), name (exact match only), guessed name,
    size, offset.
Layout of the disc this handles:
    l_xxxx/l_xxxx.wii, a_xxxx.wii, g_xxxx.wii, global/*.wii   Dataset: VarArray of typed VarArrays
    l_xxxx/l_xxxx_{r,m,d,t,c,a,i}.wii                          streamed VarArrays, typed by suffix
    l_xxxx/l_xxxx_s.wii                                       CDuplDataFile: per-cell copies of the
                                                              above; only the cell table (0) is unique
    global/a_strm_s.wii, global/gtex_s.wii                    streamed animations / textures
    */bgm/*.wii, */vo/*.wii                                   FMOD FSB4 banks (listed, not unpacked)
"""
import sys, os, glob, csv, struct, hashlib
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from coraline.vaps import Vaps, HashCompact
from coraline import hashes

DATASET_TYPES = {0: 'texrom', 3: 'mesh3d', 4: 'mesh3ddata', 5: 'grid', 6: 'ics', 9: 'animtrack',
                 12: 'bones', 13: 'skelanim', 14: 'rominstance', 22: 'skin4rom'}
STREAM_SUFFIX = {'_r': 'rominstance', '_m': 'mesh3d', '_d': 'mesh3ddata', '_t': 'texrom',
                 '_c': 'cell', '_a': 'area', '_i': 'ics'}
DUPL_TABLES = ['cell', 'rominstance', 'ics', 'texrom', 'mesh3ddata', 'mesh3d']   # _s table order
DUPL_SOURCE = {'rominstance': '_r', 'ics': '_i', 'texrom': '_t', 'mesh3ddata': '_d', 'mesh3d': '_m', 'cell': '_c'}

def safe(s):
    return ''.join(c if c.isalnum() or c in '_-.' else '_' for c in s)[:80]

class Extractor:
    def __init__(self, root, out, db):
        self.root, self.out, self.db = root, out, db
        self.summary = []
        self.bytes = 0

    def label(self, key):
        n = self.db.get(key) if self.db else None
        exact = n if n is not None and self.db.kind.get(key) == 'exact' else ''
        guess = n if n is not None and self.db.kind.get(key) == 'guess' else ''
        return exact, guess

    def write_varray(self, v, folder, typename, ext=None):
        os.makedirs(folder, exist_ok=True)
        ext = ext or typename
        rows = []
        for idx, (key, size, off) in enumerate(v.entries):            # table order = element index
            blob = v.data[v.header_size + off: v.header_size + off + size]
            exact, guess = self.label(key)
            fname = f'{idx:05d}_{safe(exact) if exact else f"{key:08x}"}.{ext}'
            with open(os.path.join(folder, fname), 'wb') as f: f.write(blob)
            self.bytes += len(blob)
            rows.append([idx, f'{key:08x}', exact, guess, size, off, fname])
        with open(os.path.join(folder, 'manifest.csv'), 'w', newline='', encoding='utf-8') as f:
            w = csv.writer(f); w.writerow(['index', 'key', 'name', 'guessed_name', 'size', 'offset', 'file']); w.writerows(rows)
        return len(rows)

    def dataset(self, path, rel):
        v = Vaps(path)
        base = os.path.join(self.out, rel[:-4])
        parts = []
        for idx, (key, size, off) in enumerate(v.entries):
            blob = v.data[v.header_size + off: v.header_size + off + size]
            if blob[:4] != b'vaps':
                os.makedirs(base, exist_ok=True)
                with open(os.path.join(base, f'{idx:05d}_{key:08x}.bin'), 'wb') as f: f.write(blob)
                parts.append(f'raw {key:08x}'); continue
            t = struct.unpack_from('>I', blob, 0x14)[0]
            tn = DATASET_TYPES.get(t, f'type{t}')
            n = self.write_varray(Vaps(blob), os.path.join(base, f'{t:02d}_{tn}'), tn)
            parts.append(f'{tn}:{n}')
        self.summary.append(f'{rel}: dataset [{", ".join(parts)}]')

    def stream(self, path, rel, typename, ext=None):
        n = self.write_varray(Vaps(path), os.path.join(self.out, rel[:-4]), typename, ext)
        self.summary.append(f'{rel}: streamed {typename} x{n}')

    def dupl(self, path, rel):
        s = open(path, 'rb').read()
        o, tables = 0, []
        while o + 24 <= len(s) and len(tables) < 6:
            nb, ne, ob, oe, es, fl = struct.unpack_from('>6I', s, o)
            if not (0 < nb < 1 << 20 and ob == 0x20 and es == 12): break
            t = HashCompact(s, o); tables.append(t); o += t.size
        stem = path[:-6]                                              # strip '_s.wii'
        folder = os.path.join(self.out, rel[:-4])
        unique = 0; dup = 0; rows = []
        for ti, t in enumerate(tables):
            tn = DUPL_TABLES[ti]
            src = stem + DUPL_SOURCE[tn] + '.wii'
            sv = Vaps(src) if os.path.exists(src) else None
            for key, off, size in t.elems:
                blob = s[off: off + size]
                if sv is not None:
                    e = sv.table.find(key)
                    if e is not None and sv.data[sv.header_size + e[2]: sv.header_size + e[2] + e[1]] == blob:
                        dup += 1; continue
                os.makedirs(os.path.join(folder, tn), exist_ok=True)
                exact, guess = self.label(key)
                # key first: unique per table, and never a Windows-reserved name such as "con"
                fname = f'{key:08x}' + (f'_{safe(exact)}' if exact else '') + f'.{tn}'
                with open(os.path.join(folder, tn, fname), 'wb') as f: f.write(blob)
                self.bytes += len(blob); unique += 1
                rows.append([tn, f'{key:08x}', exact, guess, size, off, f'{tn}/{fname}'])
        if rows:
            with open(os.path.join(folder, 'manifest.csv'), 'w', newline='', encoding='utf-8') as f:
                w = csv.writer(f); w.writerow(['table', 'key', 'name', 'guessed_name', 'size', 'offset', 'file']); w.writerows(rows)
        self.summary.append(f'{rel}: duplicated-data file, {len(tables)} tables, {dup} entries identical to the '
                            f'source files (skipped), {unique} unique entries extracted')

    def run(self):
        for path in sorted(glob.glob(os.path.join(self.root, '**', '*.wii'), recursive=True)):
            rel = os.path.relpath(path, self.root).replace(os.sep, '/')
            name = os.path.basename(path)[:-4]
            parent = os.path.basename(os.path.dirname(path))
            head = open(path, 'rb').read(4)
            if parent in ('bgm', 'vo') or head == b'FSB4':
                self.summary.append(f'{rel}: FMOD FSB4 sound bank (standard format, left as is)'); continue
            if name == 'a_strm_s':
                self.stream(path, rel, 'skelanimstr'); continue
            if name == 'gtex_s':
                self.stream(path, rel, 'texrom'); continue
            if name.endswith('_s') and head != b'vaps':
                self.dupl(path, rel); continue
            suf = name[-2:]
            if name.startswith('l_') and suf in STREAM_SUFFIX and head == b'vaps':
                self.stream(path, rel, STREAM_SUFFIX[suf]); continue
            if head == b'vaps':
                self.dataset(path, rel); continue
            self.summary.append(f'{rel}: unrecognised ({head.hex()}), skipped')
        with open(os.path.join(self.out, 'INDEX.txt'), 'w', encoding='utf-8') as f:
            f.write(f'{self.bytes} bytes extracted\n' + '\n'.join(self.summary) + '\n')

if __name__ == '__main__':
    here = os.path.dirname(os.path.abspath(__file__))
    dbp = sys.argv[3] if len(sys.argv) > 3 else os.path.join(here, 'hashdb.json')
    db = hashes.HashDB.load(dbp) if os.path.exists(dbp) else None
    ex = Extractor(sys.argv[1], sys.argv[2], db)
    ex.run()
    print(f'{ex.bytes / 1e6:.1f} MB extracted, {len(ex.summary)} containers; see INDEX.txt')
