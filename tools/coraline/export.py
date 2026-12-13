"""Build glTF scenes from parsed Coraline assets: textured meshes, levels, skinned characters,
skeletal animation clips."""
import math, re
import numpy as np
from .gltf import GLTF, FLOAT, UBYTE, USHORT, UINT, ARRAY_BUFFER, ELEMENT_ARRAY_BUFFER
from .texture import TexRom, png_bytes
from .assets import (Mesh3d, Mesh3dData, MeshGroup, Skin4Rom, BoneArray, SkelAnim, gltf_quat,
                     TICKS_PER_SEC, STEP_TYPES)

ALPHA_CUTOFF = 0.5
FBEFFECT_ALPHA = 0.35


def srgb_to_linear(c):
    c = np.asarray(c, np.float64)
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def hexkey(k):
    return f'{k:08x}'


class Names:
    """Recovered names from hashdb.json (exact names first; guesses marked with '?')."""

    def __init__(self, db=None):
        self.db = db

    def __call__(self, key, fallback_prefix=''):
        if self.db is not None:
            n = self.db.get(key)
            if n is not None and self.db.kind.get(key) == 'exact':
                return n
        return f'{fallback_prefix}{key:08x}'

    def exact(self, key):
        if self.db is None: return None
        n = self.db.get(key)
        return n if n is not None and self.db.kind.get(key) == 'exact' else None


class PngCache:
    """TexRom -> PNG conversion shared by every file written in one run."""

    def __init__(self):
        self.cache = {}

    def get(self, blob, key):
        k = (key, len(blob), hash(blob[:256]), hash(blob[-256:]))
        hit = self.cache.get(k)
        if hit is None:
            t = TexRom(blob, key)
            if t.runtime or t.pixtype != 0x30818000:
                hit = (None, 'OPAQUE', t)
            else:
                hit = (png_bytes(t), t.alpha_mode(), t)
            self.cache[k] = hit
        return hit


class SceneBuilder:
    """Adds meshes / materials / textures to one GLTF, de-duplicated by key."""

    def __init__(self, gltf: GLTF, lookup, pngs: PngCache, names: Names, embed_textures=True,
                 texture_uri=None):
        self.g = gltf
        self.lookup = lookup            # lookup(type, key) -> blob or None
        self.pngs = pngs
        self.names = names
        self.embed = embed_textures
        self.texture_uri = texture_uri  # key -> relative uri when not embedding
        self.tex = {}
        self.mat = {}
        self.min_alpha = None           # characters: groups stored fully transparent (faded in by script) get this
        self.meshes = {}
        self.missing = {'texture': set(), 'mesh': set(), 'meshdata': set()}
        self.stats = {'triangles': 0, 'vertices': 0}

    # ------------------------------------------------------------------ textures / materials
    def texture(self, key):
        if key in self.tex:
            return self.tex[key]
        from .gamedata import T_TEX
        blob = self.lookup(T_TEX, key)
        res = (None, 'OPAQUE')
        if blob is None:
            self.missing['texture'].add(key)
        else:
            png, amode, t = self.pngs.get(blob, key)
            if png is not None:
                name = self.names(key, 'tex_')
                if self.embed or self.texture_uri is None:
                    img = self.g.image_png(png, name)
                else:
                    img = self.g.image_uri(self.texture_uri(key), name)
                res = (self.g.texture(img, self.g.sampler(t.wrap_s, t.wrap_t), name), amode)
        self.tex[key] = res
        return res

    def material(self, grp: MeshGroup, lighting, layers=()):
        tex, amode = self.texture(grp.tex) if grp.tex else (None, 'OPAQUE')
        unlit = lighting in (Mesh3dData.LIGHT_NONE, Mesh3dData.LIGHT_VERTEX_COLOUR)
        fb = grp.kind == MeshGroup.KIND_FBEFFECT
        alpha = 1.0 if not (0.0 <= grp.alpha <= 1.0) else grp.alpha
        data_alpha = alpha
        if self.min_alpha is not None and alpha < 0.05:
            alpha = self.min_alpha
        blend = grp.blend
        if fb:
            mode, alpha = 'BLEND', FBEFFECT_ALPHA
        elif alpha < 0.999 or blend != 'alpha':
            mode = 'BLEND'
        elif amode != 'OPAQUE':
            mode = 'MASK'           # opaque groups are alpha-tested
        else:
            mode = 'OPAQUE'
        k = (grp.tex, mode, round(alpha, 3), blend, grp.double_sided, unlit, fb, grp.no_depth_write)
        if k in self.mat:
            return self.mat[k]
        extras = {}
        if blend != 'alpha': extras['blend'] = blend
        if fb: extras['framebufferEffect'] = True
        if grp.no_depth_write: extras['depthWrite'] = False
        if layers: extras['layerTextures'] = [hexkey(t) for t in layers]
        if grp.tex: extras['texture'] = hexkey(grp.tex)
        if data_alpha != alpha: extras['dataAlpha'] = data_alpha
        name = (self.names(grp.tex, 'tex_') if grp.tex else 'untextured') + ('' if mode == 'OPAQUE' else f'_{mode.lower()}')
        m = self.g.material(name, texture=tex, base=(1, 1, 1, alpha), alpha_mode=mode, cutoff=ALPHA_CUTOFF,
                            double_sided=grp.double_sided or mode != 'OPAQUE', unlit=unlit,
                            extras=extras or None)
        self.mat[k] = m
        return m

    # ------------------------------------------------------------------ meshes
    def load_mesh(self, key):
        from .gamedata import T_MESH, T_MESHDATA
        mb = self.lookup(T_MESH, key)
        if mb is None:
            self.missing['mesh'].add(key)
            return None, None
        m = Mesh3d(mb, key)
        db = self.lookup(T_MESHDATA, m.meshdata)
        if db is None:
            self.missing['meshdata'].add(m.meshdata)
            return m, None
        return m, Mesh3dData(db, m.meshdata)

    def mesh(self, key, name=None, skin: Skin4Rom = None):
        """glTF mesh index for a Mesh3d key (None when it is missing or empty)."""
        ck = (key, skin is not None)
        if ck in self.meshes:
            return self.meshes[ck]
        m, d = self.load_mesh(key)
        idx = None
        if d is not None:
            idx = self._build_mesh(m, d, name or self.names(key, 'mesh_'), skin)
        self.meshes[ck] = idx
        return idx

    def _build_mesh(self, m: Mesh3d, d: Mesh3dData, name, skin):
        g = self.g
        V = d.nverts
        if V == 0:
            return None
        attrs = {}
        pos = d.positions
        nrm = d.normals
        if skin is not None:
            n = min(V, skin.nverts)
            pos = pos.copy(); pos[:n] = skin.positions[:n]
            if skin.normals is not None:
                nrm = (nrm.copy() if nrm is not None else np.zeros((V, 3), np.float32))
                nrm[:n] = skin.normals[:n]
        attrs['POSITION'] = g.accessor(pos, FLOAT, ARRAY_BUFFER, minmax=True)
        lit = d.lighting in (Mesh3dData.LIGHT_NORMALS, Mesh3dData.LIGHT_NORMALS_COLOUR)
        if nrm is not None and (lit or skin is not None):
            ln = np.linalg.norm(nrm, axis=1, keepdims=True)
            nn = np.where(ln > 1e-8, nrm / np.maximum(ln, 1e-8), np.array([0, 1, 0], np.float32))
            attrs['NORMAL'] = g.accessor(nn.astype(np.float32), FLOAT, ARRAY_BUFFER)
        if d.uvs is not None:
            uv = d.uvs
            if d.uv_scroll != (0.0, 0.0):
                uv = uv + np.array(d.uv_scroll, np.float32)
            attrs['TEXCOORD_0'] = g.accessor(uv, FLOAT, ARRAY_BUFFER)
        # Only mode 1 draws with the colour array (Mesh3d_Render sets glColorPointer for 0x10000 alone).
        # Mode 3 turns on colour material but never binds the array, so the stored colours (dark, with
        # stray painted patches on some characters, e.g. Other Wybie's forearm) are not used in game.
        if d.lighting == Mesh3dData.LIGHT_VERTEX_COLOUR:
            c = m.colours(V)
            if c is not None:
                cf = c.astype(np.float64) / 255.0
                cf[:, :3] = srgb_to_linear(cf[:, :3])
                attrs['COLOR_0'] = g.accessor(np.round(cf * 65535).astype(np.uint16), USHORT, ARRAY_BUFFER,
                                              normalized=True)
        if skin is not None:
            j = np.zeros((V, 4), np.uint16)
            w = np.zeros((V, 4), np.float32)
            n = min(V, skin.nverts)
            j[:n, :2] = skin.joints[:n]
            w[:n, :2] = skin.weights[:n]
            same = j[:, 0] == j[:, 1]
            w[same, 0] += w[same, 1]; w[same, 1] = 0; j[same, 1] = 0
            w[n:, 0] = 1.0
            s = w.sum(1, keepdims=True); s[s == 0] = 1
            attrs['JOINTS_0'] = g.accessor(j, USHORT, ARRAY_BUFFER)
            attrs['WEIGHTS_0'] = g.accessor((w / s).astype(np.float32), FLOAT, ARRAY_BUFFER)
        prims = []
        for grp, layers in d.draw_groups():
            tri = d.triangles(grp)
            if len(tri) == 0:
                continue
            tri = tri[(tri < V).all(1)]
            if len(tri) == 0:
                continue
            it = USHORT if V <= 65535 else UINT
            ia = g.accessor(tri.reshape(-1), it, ELEMENT_ARRAY_BUFFER)
            prims.append({'attributes': attrs, 'indices': ia, 'material': self.material(grp, d.lighting, layers),
                          'mode': 4})
            self.stats['triangles'] += len(tri)
        if not prims:
            return None
        self.stats['vertices'] += V
        return g.mesh(name, prims, extras={'key': hexkey(m.key), 'meshdata': hexkey(d.key) if d.key else None,
                                           'lighting': ['none', 'vertex colour', 'normals', 'normals+colour'][d.lighting]})


# ============================================================================ skeletons

def unique_bone_names(skel: BoneArray, bone_names):
    """Node names: the bone-type name (what animations bind to), unique within the skeleton."""
    out, seen = [], {}
    for i, b in enumerate(skel.bones):
        n = bone_names[b.type] if b.type < len(bone_names) else f'type{b.type}'
        n = re.sub(r'[^A-Za-z0-9_\-]+', '_', n).strip('_') or f'type{b.type}'
        if n in seen:
            seen[n] += 1
            n = f'{n}__{seen[n]}'          # no '.', which three.js strips from node names
        else:
            seen[n] = 0
        out.append(n)
    return out


def add_skeleton(g: GLTF, skel: BoneArray, bone_names, root_name='skeleton'):
    """Joint nodes in bind pose. Returns (root node, [joint node per bone])."""
    names = unique_bone_names(skel, bone_names)
    nodes = []
    for i, b in enumerate(skel.bones):
        nodes.append(g.node(name=names[i], translation=b.t, rotation=gltf_quat(_qnorm(b.q)), scale=b.s,
                            extras={'boneType': b.type, 'index': i}))
    root = g.node(name=root_name, root=True)
    for i, b in enumerate(skel.bones):
        if b.parent is None:
            g.add_child(root, nodes[i])
        else:
            g.add_child(nodes[b.parent], nodes[i])
    # markers (attachment points) as empty child nodes
    for mi, (q, p, parent) in enumerate(skel.markers):
        if parent < len(nodes):
            mt = skel.marker_types[mi] if mi < len(getattr(skel, 'marker_types', [])) else None
            mn = g.node(name=f'marker{mi}', translation=p, rotation=gltf_quat(_qnorm(q)),
                        extras={'marker': mi, 'markerType': mt})
            g.add_child(nodes[parent], mn)
    return root, nodes


def _qnorm(q):
    n = math.sqrt(sum(x * x for x in q))
    return tuple(x / n for x in q) if n > 1e-12 else (0.0, 0.0, 0.0, 1.0)


def inverse_bind_matrices(skel: BoneArray, skin: Skin4Rom = None):
    """Per bone: (Skin4Rom.matrix x inverse(bind world)) in the engine's row-vector convention,
    which written row-major is the column-major glTF inverse bind matrix."""
    pre = skin.matrix if skin is not None else np.eye(4)
    out = []
    for w in skel.world_matrices():
        out.append((pre @ np.linalg.inv(w)).astype(np.float32))
    return np.stack(out)


# ============================================================================ animation

def _track_samples(track, start, end, quat):
    times = track.sample_times(start, end)
    vals = []
    for t in times:
        v = track.eval(t)
        if quat:
            v = gltf_quat(_qnorm(v))
        vals.append(v)
    vals = np.array(vals, np.float64)
    if quat:                         # keep consecutive samples on the same hemisphere
        for i in range(1, len(vals)):
            if np.dot(vals[i], vals[i - 1]) < 0:
                vals[i] = -vals[i]
    return np.array(times), vals


def _reduce(times, vals, eps=1e-6):
    """Drop samples that linear interpolation reproduces; constant tracks keep one key."""
    if len(times) <= 2:
        if len(times) == 2 and np.abs(vals[1] - vals[0]).max() < eps:
            return times[:1], vals[:1]
        return times, vals
    if np.abs(vals - vals[0]).max() < eps:
        return times[:1], vals[:1]
    keep = [0]
    for i in range(1, len(times) - 1):
        a, b = keep[-1], i + 1
        f = (times[i] - times[a]) / (times[b] - times[a]) if times[b] != times[a] else 0
        pred = vals[a] + f * (vals[b] - vals[a])
        if np.abs(pred - vals[i]).max() > eps:
            keep.append(i)
    keep.append(len(times) - 1)
    return times[keep], vals[keep]


def animation_channels(anim: SkelAnim, skel: BoneArray, joint_nodes):
    """glTF channels that play a SkelAnim on a skeleton (bones matched by bone type)."""
    start, end = anim.interval()
    if not (end > start):
        end = start + 1.0
    by_type = {}
    for bt, p, r, s in anim.channels:
        by_type.setdefault(bt, (p, r, s))
    chans = []
    cache = {}
    for bi, bone in enumerate(skel.bones):
        ch = by_type.get(bone.type)
        if ch is None:
            continue
        p, r, s = ch
        node = joint_nodes[bi]
        for track, path, quat in ((r, 'rotation', True), (p, 'translation', False), (s, 'scale', False)):
            if track is None or track.count == 0 or track.values is None:
                if path == 'scale' and any(abs(x - 1) > 1e-6 for x in bone.s):
                    chans.append((node, 'scale', np.array([0.0]), np.array([[1.0, 1.0, 1.0]]), 'LINEAR'))
                continue
            if track.is_quat != quat or (not quat and track.values.shape[1] != 3):
                continue
            ck = (id(track), quat)
            if ck not in cache:
                ts, vs = _track_samples(track, start, end, quat)
                if not quat:
                    ts, vs = _reduce(ts, vs)
                elif np.abs(vs - vs[0]).max() < 1e-6:
                    ts, vs = ts[:1], vs[:1]
                cache[ck] = ((ts - start) / TICKS_PER_SEC, vs, 'STEP' if track.type in STEP_TYPES else 'LINEAR')
            t, v, interp = cache[ck]
            chans.append((node, path, t, v, interp))
    return chans, (end - start) / TICKS_PER_SEC


def safe_name(s):
    return re.sub(r'[^A-Za-z0-9_.\-]+', '_', s).strip('_')[:80] or 'unnamed'
