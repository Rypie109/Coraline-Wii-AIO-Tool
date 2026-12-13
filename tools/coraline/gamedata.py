"""Loads the game's containers straight from the disc files and looks assets up by key.

Level folder l_xxxx (FORMATS.md 2.4):
    l_xxxx.wii   dataset: grid, animation tracks, skeletons, skins
    a_xxxx.wii   dataset: level animations (SkelAnim + AnimTrack)
    g_xxxx.wii   dataset: gameplay-object textures, meshes, tracks, instances
    l_xxxx_{r,m,d,t,i}.wii   streamed instances, meshes, mesh data, textures, collision
global/: global.wii and legal.wii datasets, gtex_s.wii streamed textures, a_plyr.wii player
animations, a_strm_s.wii streamed animations.
"""
import os, struct
from .vaps import Vaps

T_TEX, T_MESH, T_MESHDATA, T_GRID, T_ICS, T_TRACK, T_BONES, T_SKELANIM, T_INST, T_SKIN = 0, 3, 4, 5, 6, 9, 12, 13, 14, 22
STREAM_TYPE = {'_r': T_INST, '_m': T_MESH, '_d': T_MESHDATA, '_t': T_TEX, '_i': T_ICS}
LEVELS = ['l_titl', 'l_d1ow', 'l_d1nw', 'l_d2ow', 'l_d2nw', 'l_d2dw', 'l_d3ow', 'l_d3nw', 'l_d3dw',
          'l_d4ow', 'l_d4nw', 'l_d4dw', 'l_cred']


class Container:
    """One VarArray: entries in element-index order plus a first-match key lookup."""

    def __init__(self, v: Vaps, source=''):
        self.source = source
        self.entries = []
        self.by_key = {}
        for key, size, off in v.entries:
            blob = v.data[v.header_size + off: v.header_size + off + size]
            self.entries.append((key, blob))
            self.by_key.setdefault(key, blob)

    def __len__(self): return len(self.entries)

    def get(self, key): return self.by_key.get(key)


class Dataset:
    def __init__(self, path):
        self.path = path
        self.types = {}
        v = Vaps(path)
        for key, size, off in v.entries:
            blob = v.data[v.header_size + off: v.header_size + off + size]
            if blob[:4] != b'vaps':
                continue
            t = struct.unpack_from('>I', blob, 0x14)[0]
            self.types[t] = Container(Vaps(blob), f'{os.path.basename(path)}#{t}')

    def get(self, t):
        return self.types.get(t)


def _maybe(fn, path):
    return fn(path) if os.path.exists(path) else None


class Sources:
    """Ordered list of containers per asset type; lookups return the first hit."""

    def __init__(self):
        self.by_type = {}

    def add(self, t, c):
        if c is not None:
            self.by_type.setdefault(t, []).append(c)

    def get(self, t, key):
        for c in self.by_type.get(t, ()):
            b = c.get(key)
            if b is not None:
                return b
        return None

    def where(self, t, key):
        for c in self.by_type.get(t, ()):
            if c.get(key) is not None:
                return c.source
        return None


class GlobalData:
    def __init__(self, files_root):
        g = os.path.join(files_root, 'global')
        self.global_ds = Dataset(os.path.join(g, 'global.wii'))
        self.legal_ds = _maybe(Dataset, os.path.join(g, 'legal.wii'))
        self.gtex = Container(Vaps(os.path.join(g, 'gtex_s.wii')), 'gtex_s.wii')
        self.player_anims = Dataset(os.path.join(g, 'a_plyr.wii'))
        self.streamed_anims = Container(Vaps(os.path.join(g, 'a_strm_s.wii')), 'a_strm_s.wii')


class LevelData:
    def __init__(self, files_root, level, glob_data: GlobalData):
        self.name = level
        code = level[2:]
        base = os.path.join(files_root, level)
        self.main = Dataset(os.path.join(base, f'{level}.wii'))
        self.anims = _maybe(Dataset, os.path.join(base, f'a_{code}.wii'))
        self.gameplay = _maybe(Dataset, os.path.join(base, f'g_{code}.wii'))
        self.streams = {}
        for suf, t in STREAM_TYPE.items():
            p = os.path.join(base, f'{level}{suf}.wii')
            if os.path.exists(p):
                self.streams[t] = Container(Vaps(p), os.path.basename(p))
        self.glob = glob_data
        s = self.src = Sources()
        for t in (T_INST, T_MESH, T_MESHDATA, T_TEX, T_ICS):
            s.add(t, self.streams.get(t))
            if self.gameplay: s.add(t, self.gameplay.get(t))
        for t in (T_BONES, T_SKIN, T_TRACK, T_GRID):
            s.add(t, self.main.get(t))
        s.add(T_TEX, glob_data.gtex)
        s.add(T_TEX, glob_data.global_ds.get(T_TEX))
        s.add(T_MESH, glob_data.global_ds.get(T_MESH))
        s.add(T_MESHDATA, glob_data.global_ds.get(T_MESHDATA))

    def get(self, t, key):
        return self.src.get(t, key)

    def grid(self):
        c = self.main.get(T_GRID)
        return c.entries[0][1] if c and c.entries else None
