"""Parsers for Coraline (Wii) asset entries: geometry, skins, skeletons, animations, placed objects.

Layouts are the ones in FORMATS.md section 3; engine routine names are given where a rule comes from.
Conventions used by every class here:

* All data is big-endian; arrays come back as native numpy arrays.
* The engine multiplies row vectors (translation in row 3). A float[16] engine matrix read
  row-major is therefore already the column-major array glTF expects for the same transform.
* Mtx_Q builds the textbook matrix of quaternion (x, y, z, w) row-major, so in column-vector maths
  the rotation applied is the conjugate. `gltf_quat()` returns (-x, -y, -z, w).
"""
import struct, math
import numpy as np

TICKS_PER_SEC = 4800.0          # 3ds Max ticks
FRAME_TICKS = 160.0             # LinQ14 keys store a frame number (30 fps)


def u8(b, o): return b[o]
def u16(b, o): return struct.unpack_from('>H', b, o)[0]
def s16(b, o): return struct.unpack_from('>h', b, o)[0]
def u32(b, o): return struct.unpack_from('>I', b, o)[0]
def s32(b, o): return struct.unpack_from('>i', b, o)[0]
def f32(b, o): return struct.unpack_from('>f', b, o)[0]
def f32s(b, o, n): return struct.unpack_from(f'>{n}f', b, o)


def gltf_quat(q):
    """Engine quaternion (x, y, z, w) -> the rotation it applies, as a glTF (x, y, z, w)."""
    x, y, z, w = q
    return (-x, -y, -z, w)


def mtx_q(q):
    """Mtx_Q: 4x4 row-vector matrix of quaternion q (x, y, z, w)."""
    x, y, z, w = q
    if abs(x) < 1e-6 and abs(y) < 1e-6 and abs(z) < 1e-6 and abs(w) > 0.999999:
        return np.eye(4)
    m = np.eye(4)
    m[0, 0] = 1 - 2 * (y * y + z * z); m[0, 1] = 2 * (x * y - w * z); m[0, 2] = 2 * (x * z + w * y)
    m[1, 0] = 2 * (x * y + w * z); m[1, 1] = 1 - 2 * (x * x + z * z); m[1, 2] = 2 * (y * z - w * x)
    m[2, 0] = 2 * (x * z - w * y); m[2, 1] = 2 * (y * z + w * x); m[2, 2] = 1 - 2 * (x * x + y * y)
    return m


def mtx_qv(q, t):
    m = mtx_q(q)
    m[3, :3] = t
    return m


# ============================================================================ geometry

class MeshGroup:
    """32-byte Mesh3dGrp [Mesh3dGrp_Render, Mesh3d_RenderElements]."""
    KIND_DRAW, KIND_LAYER, KIND_FBEFFECT = 1, 3, 5

    def __init__(self, b, o):
        self.tex = u32(b, o)
        self.alpha = f32(b, o + 4)            # 1.0 = opaque (alpha test); else blended with this alpha
        self.poly_offset = f32(b, o + 8)
        self.flags = u32(b, o + 12)           # 2 no culling, 4 ignore colour, 0x10 no depth write,
                                              # 0x1C0: 0x80 additive, 0xC0 multiply
        self.first = u16(b, o + 16)
        self.count = u16(b, o + 18)
        self.kind = u16(b, o + 20)

    @property
    def double_sided(self): return bool(self.flags & 2)

    @property
    def blend(self):
        m = self.flags & 0x1C0
        return 'add' if m == 0x80 else 'multiply' if m == 0xC0 else 'alpha'

    @property
    def no_depth_write(self): return bool(self.flags & 0x10) or self.kind == self.KIND_FBEFFECT


def _pad(n, mask=31):
    return 32 - (n & mask)


class Mesh3dData:
    """Type 4 / stream _d [Mesh3dData_Resolve, Mesh3d_Render]."""
    LIGHT_NONE, LIGHT_VERTEX_COLOUR, LIGHT_NORMALS, LIGHT_NORMALS_COLOUR = 0, 1, 2, 3

    def __init__(self, blob, key=None):
        b = blob
        self.key = key
        self.flags = u32(b, 0)
        V = self.nverts = u32(b, 4)
        I = u32(b, 0x14)
        G = u16(b, 0x1C)
        self.uv_scroll = (f32(b, 0x24), f32(b, 0x28))
        fmt = self.flags & 0xF
        self.lighting = (self.flags >> 16) & 3
        self.strip = bool(self.flags & 0x800)
        o = 0x7C
        self.positions = np.frombuffer(b, '>f4', 3 * V, o).reshape(V, 3).astype(np.float32)
        o += 12 * V + _pad(12 * V)
        self.normals = None
        if fmt in (3, 0xB):
            self.normals = np.frombuffer(b, '>f4', 3 * V, o).reshape(V, 3).astype(np.float32)
            o += 12 * V + _pad(12 * V)
        self.uvs = None
        if fmt in (9, 0xB):
            self.uvs = np.frombuffer(b, '>f4', 2 * V, o).reshape(V, 2).astype(np.float32)
            o += 8 * V + _pad(8 * V, 0x18)
        self.groups = [MeshGroup(b, o + 32 * g) for g in range(G)]
        o += 32 * G
        self.indices = np.frombuffer(b, '>u2', I, o).astype(np.uint32)

    def triangles(self, g):
        """(n, 3) triangle list for a group, strips unrolled, degenerate triangles dropped."""
        idx = self.indices[g.first: g.first + g.count]
        if not self.strip:
            n = len(idx) // 3 * 3
            tri = idx[:n].reshape(-1, 3)
        else:
            if len(idx) < 3:
                return np.zeros((0, 3), np.uint32)
            a, b_, c = idx[:-2], idx[1:-1], idx[2:]
            odd = (np.arange(len(a)) & 1).astype(bool)
            tri = np.stack([a, np.where(odd, c, b_), np.where(odd, b_, c)], 1)
        ok = (tri[:, 0] != tri[:, 1]) & (tri[:, 1] != tri[:, 2]) & (tri[:, 0] != tri[:, 2])
        return tri[ok]

    def draw_groups(self):
        """Groups that draw geometry (kind 1 and frame-buffer passes) with any extra layer textures."""
        out = []
        for g in self.groups:
            if g.kind == MeshGroup.KIND_LAYER:
                if out: out[-1][1].append(g.tex)
                continue
            out.append((g, []))
        return out


class Mesh3d:
    """Type 3 / stream _m [Mesh3d_SetPtrs, Mesh3d_SetExtLightState]."""

    def __init__(self, blob, key=None):
        b = blob
        self.key = key
        self.flags = u16(b, 0)
        self.nlights = u8(b, 2)
        self.light_state = u8(b, 3)           # default on/off mask of the switchable lights
        self.meshdata = u32(b, 8)
        self.light_ids = [u32(b, 16 + 4 * i) for i in range(self.nlights)]
        self._colour_at = 16 + 4 * self.nlights
        self.blob = b

    def colours(self, nverts, state=None):
        """(V, 4) uint8 precomputed vertex colours for a light state (default: the stored one)."""
        if not (self.flags & 1):
            return None
        s = self.light_state if state is None else state
        o = self._colour_at + 4 * nverts * s
        if o + 4 * nverts > len(self.blob):
            return None
        return np.frombuffer(self.blob, np.uint8, 4 * nverts, o).reshape(nverts, 4)


# ============================================================================ skeletons and skins

class Bone:
    __slots__ = ('q', 't', 's', 'parent', 'type')

    def __init__(self, q, t, s, parent, btype):
        self.q, self.t, self.s, self.parent, self.type = q, t, s, parent, btype


class BoneArray:
    """Type 12 [BoneArray_MakeMtx]."""

    def __init__(self, blob, key=None):
        b = blob
        self.key = key
        n0, n = u16(b, 0), u16(b, 2)
        nm = u8(b, 5)
        self.types_hash = u32(b, 8)
        self.bones = []
        for i in range(n):
            o = 12 + 44 * i
            p = u8(b, o + 40)
            self.bones.append(Bone(f32s(b, o, 4), f32s(b, o + 16, 3), f32s(b, o + 28, 3),
                                   None if p == 255 else p, u16(b, o + 42)))
        self.markers = []                   # (local rotation, local position, bone index)
        self.marker_types = []              # SkelMarker type (SkelMarker_GetSkelMarker: 39/40 hand props, ...)
        for m in range(nm):
            o = 12 + 44 * n0 + 32 * m
            self.markers.append((f32s(b, o, 4), f32s(b, o + 16, 3), u8(b, o + 28)))
            self.marker_types.append(u8(b, o + 29))

    def world_matrices(self):
        """Row-vector world matrices of the stored pose: local = S x Mtx_QV(q, t), world = local x parent."""
        out = []
        for bn in self.bones:
            loc = np.diag([bn.s[0], bn.s[1], bn.s[2], 1.0]) @ mtx_qv(bn.q, bn.t)
            out.append(loc if bn.parent is None else loc @ out[bn.parent])
        return out


class Skin4Rom:
    """Type 22 [Skin4Rom_FixPtrs, Skin4_Xform].

    Per output vertex: up to two influences. joints are bone indices, positions/normals are in the
    model's bind space (the engine maps them with Skin4Rom.matrix x invBind[i] x boneWorld[i]).
    """

    def __init__(self, blob, key=None):
        b = blob
        self.key = key
        self.matrix = np.array(f32s(b, 0, 16), np.float64).reshape(4, 4)
        self.type = u8(b, 0x44)
        n = self.records = u32(b, 0x48)
        o = 0x60
        if self.type in (5, 6):
            rec = 16 if self.type == 5 else 32
            a = np.frombuffer(b, np.uint8, rec * n, o).reshape(n, rec)
            self.positions = a[:, 0:12].copy().view('>f4').reshape(n, 3).astype(np.float32)
            self.bone_bytes = a[:, 12].astype(np.int32)
            self.joints = np.stack([self.bone_bytes // 4, np.zeros(n, np.int32)], 1)
            self.weights = np.stack([np.ones(n, np.float32), np.zeros(n, np.float32)], 1)
            self.normals = (a[:, 16:28].copy().view('>f4').reshape(n, 3).astype(np.float32)
                            if self.type == 6 else None)
        elif self.type in (3, 4):
            rec = 48 if self.type == 3 else 80
            a = np.frombuffer(b, np.uint8, rec * n, o).reshape(n, rec)
            bA = a[:, 0:4].copy().view('>i2').reshape(n, 2).astype(np.int32)
            pA = a[:, 4:16].copy().view('>f4').reshape(n, 3)
            bB = a[:, 16:20].copy().view('>i2').reshape(n, 2).astype(np.int32)
            pB = a[:, 20:32].copy().view('>f4').reshape(n, 3)
            w = a[:, 32:48].copy().view('>f4').reshape(n, 4)
            V = 2 * n
            self.positions = np.empty((V, 3), np.float32)
            self.positions[0::2], self.positions[1::2] = pA, pB
            self.bone_offsets = np.empty((V, 2), np.int32)
            self.bone_offsets[0::2], self.bone_offsets[1::2] = bA, bB
            self.joints = self.bone_offsets // 64
            self.weights = np.empty((V, 2), np.float32)
            self.weights[0::2], self.weights[1::2] = w[:, 0:2], w[:, 2:4]
            self.normals = None
            if self.type == 4:
                nA = a[:, 48:60].copy().view('>f4').reshape(n, 3)
                nB = a[:, 64:76].copy().view('>f4').reshape(n, 3)
                self.normals = np.empty((V, 3), np.float32)
                self.normals[0::2], self.normals[1::2] = nA, nB
        else:
            raise ValueError(f'unknown skin type {self.type}')

    @property
    def nverts(self):
        return len(self.positions)


# ============================================================================ animation

KEY_NAMES = {0: 'LinF', 1: 'LinV', 2: 'LinQ', 3: 'LinQV', 4: 'BezF', 5: 'BezV', 8: 'TcbQ', 9: 'SplV',
             10: 'Note', 11: 'LinQ16', 12: 'LinV2', 13: 'BezV2', 14: 'LinQ8', 15: 'CatV', 16: 'LinQ14',
             17: 'StpV'}
QUAT_TYPES = {2, 8, 11, 14, 16}
VEC_TYPES = {1, 5, 9, 12, 13, 15, 17}
LINEAR_TYPES = {0, 1, 2, 3, 8, 11, 12, 14, 16}       # exactly reproduced by sampling at the keys
STEP_TYPES = {17}


def q_slerp(a, b, t):
    """Q_Slerp: Shoemake slerp WITHOUT the shortest-path flip (the engine follows the stored arc)."""
    cos = a[0] * b[0] + a[1] * b[1] + a[2] * b[2] + a[3] * b[3]
    eps = 1e-5
    if 1.0 + cos <= eps:            # opposite: rotate through a perpendicular quaternion
        s0 = math.sin(math.pi / 2 * (1.0 - t)); s1 = math.sin(math.pi / 2 * t)
        return (s0 * a[0] - s1 * a[1], s1 * a[0] + s0 * a[1], s0 * a[2] - s1 * a[3], a[2])
    if 1.0 - cos <= eps:
        k0, k1 = 1.0 - t, t
    else:
        c = max(-1.0, min(1.0, cos))
        om = math.acos(c)
        so = math.sin(om)
        k0, k1 = math.sin((1.0 - t) * om) / so, math.sin(t * om) / so
    return tuple(k0 * a[i] + k1 * b[i] for i in range(4))


class AnimTrack:
    """Type 9 [AnimTrack_Slice, AnimTrack_Interp, AnimKey_aInterpolators]."""

    def __init__(self, blob, offset=0):
        b = blob
        o = offset
        self.type = u8(b, o)
        self.stride = u8(b, o + 1)            # words per key
        self.flags = u8(b, o + 2)
        self.channel = u8(b, o + 3)           # 0 misc / float, 1 position, 2 rotation, 3 scale, 4 alt rotation
        self.count = u16(b, o + 4)
        self.raw = b[o + 8: o + 8 + 4 * self.stride * self.count]
        self.size = 8 + 4 * self.stride * self.count
        self._decode()

    def _decode(self):
        t, n, kw, r = self.type, self.count, self.stride, self.raw
        self.times = np.zeros(n)
        self.values = None
        if n == 0:
            return
        if t == 16:                                           # LinQ14
            a = np.frombuffer(r, np.uint8).reshape(n, 8)
            xyz = a[:, 0:6].copy().view('>i2').reshape(n, 3).astype(np.float64)
            w = ((a[:, 6].astype(np.int32) << 8) | ((a[:, 1].astype(np.int32) << 6) & 0xC0)
                 | ((a[:, 3].astype(np.int32) << 4) & 0x30) | ((a[:, 5].astype(np.int32) << 2) & 0x0C))
            w = ((w + 0x8000) & 0xFFFF) - 0x8000                # as s16
            self.values = np.concatenate([xyz, w[:, None].astype(np.float64)], 1) / 32767.0
            self.times = a[:, 7].astype(np.float64) * FRAME_TICKS
            return
        with np.errstate(invalid='ignore', over='ignore'):
            words = np.frombuffer(r, '>f4').reshape(n, kw).astype(np.float64)
        self.times = words[:, 0]
        if t == 11:                                           # LinQ16: s16 q[4] at +4
            q = np.frombuffer(r, np.uint8).reshape(n, 4 * kw)[:, 4:12].copy().view('>i2').reshape(n, 4)
            self.values = q.astype(np.float64) / 32767.0
        elif t == 14:                                         # LinQ8: s8 q[4] at +4
            q = np.frombuffer(r, np.uint8).reshape(n, 4 * kw)[:, 4:8].copy().view(np.int8).reshape(n, 4)
            self.values = q.astype(np.float64) / 127.0
        elif t == 2:
            self.values = words[:, 1:5]
        elif t == 8:
            self.values = words[:, 6:10]
        elif t in (1, 12, 17):
            self.values = words[:, 1:4]
        elif t in (5, 13):
            self.values = words[:, 7:10]
            self.tin, self.tout = words[:, 1:4], words[:, 4:7]
        elif t == 9:
            self.values = words[:, 1:4]
            self.cin, self.cout = words[:, 4:7], words[:, 7:10]
        elif t == 15:
            self.values = words[:, 1:4]
            self.prev, self.next = words[:, 4:7], words[:, 7:10]
        elif t == 0:
            self.values = words[:, 1:2]
        elif t == 4:
            self.values = words[:, 3:4]
            self.tin, self.tout = words[:, 1:2], words[:, 2:3]
        elif t == 3:
            self.values = words[:, 1:8]
        else:                                                 # Note track: events, no values
            self.values = None

    def notes(self):
        """Note-track keys [Notetrack_Interp]: (time in ticks, event flag bits, key words).
        Flag 0x2000 = play the actor's next voice-over, 0x8000 = toggle rendering,
        0x200 = call the script function whose hash is in word 7."""
        out = []
        if self.type != 10:
            return out
        for i in range(self.count):
            o = 4 * self.stride * i
            words = struct.unpack_from(f'>{self.stride}I', self.raw, o)
            out.append((struct.unpack_from('>f', self.raw, o)[0], words[4] if self.stride > 4 else 0, words))
        return out

    @property
    def is_quat(self): return self.type in QUAT_TYPES

    @property
    def name(self): return KEY_NAMES.get(self.type, str(self.type))

    def _slice(self, time):
        """AnimTrack_Slice: (i0, i1, fraction) of the bracketing keys, with the clamp / wrap rules."""
        n, T = self.count, self.times
        if n == 1:
            return 0, 0, 0.0
        first, last = T[0], T[-1]
        length = last - first
        pre, post = self.flags & 3, (self.flags >> 2) & 3
        if time < first:
            if pre == 0:
                return 0, 0, 0.0
            time = first + math.fmod(length + math.fmod(time - first, length), length) if length > 0 else first
        elif time >= last:
            if post == 0:
                return n - 1, n - 1, 1.0
            time = first + math.fmod(time - first, length) if length > 0 else first
        i = int(np.searchsorted(T, time, side='right')) - 1
        i = max(0, min(i, n - 2))
        t0, t1 = T[i], T[i + 1]
        f = 0.0 if t1 == t0 else (time - t0) / (t1 - t0)
        return i, i + 1, f

    def eval(self, time):
        if self.count == 0 or self.values is None:
            return None
        i, j, t = self._slice(time)
        ty = self.type
        if ty in QUAT_TYPES:
            return q_slerp(self.values[i], self.values[j], t)
        if ty in (0, 1, 12):
            return tuple(self.values[i] + t * (self.values[j] - self.values[i]))
        if ty == 17:
            return tuple(self.values[j] if t == 1.0 else self.values[i])
        if ty == 3:
            q = q_slerp(self.values[i][:4], self.values[j][:4], t)
            v = self.values[i][4:] + t * (self.values[j][4:] - self.values[i][4:])
            return tuple(q) + tuple(v)
        u = 1.0 - t
        if ty in (5, 13, 4):                # Bezier with tangents scaled by dt/3
            d = (self.times[j] - self.times[i]) / 3.0
            p0, p3 = self.values[i], self.values[j]
            p1 = p0 + d * self.tout[i]
            p2 = p3 + d * self.tin[j]
            return tuple(u * u * u * p0 + 3 * t * u * u * p1 + 3 * t * t * u * p2 + t * t * t * p3)
        if ty == 9:                         # Bezier with absolute control points
            p0, p1, p2, p3 = self.values[i], self.cout[i], self.cin[j], self.values[j]
            return tuple(u * u * u * p0 + 3 * t * u * u * p1 + 3 * t * t * u * p2 + t * t * t * p3)
        if ty == 15:                        # Catmull-Rom
            P0, P1, P2, P3 = self.prev[i], self.values[i], self.values[j], self.next[j]
            return tuple(0.5 * (2 * P1 + (-P0 + P2) * t + (2 * P0 - 5 * P1 + 4 * P2 - P3) * t * t
                                + (-P0 + 3 * P1 - 3 * P2 + P3) * t * t * t))
        return None

    def sample_times(self, start, end, fps=30.0):
        """Times that reproduce this track over [start, end] with glTF LINEAR / STEP sampling."""
        T = self.times
        ts = {start, end}
        if self.type in LINEAR_TYPES or self.type in STEP_TYPES:
            ts.update(float(x) for x in T if start <= x <= end)
            if self.is_quat and self.values is not None:      # long-arc intervals need dense samples
                for k in range(len(T) - 1):
                    if np.dot(self.values[k], self.values[k + 1]) < 0.2:
                        a, b = max(T[k], start), min(T[k + 1], end)
                        n = max(2, int(math.ceil((b - a) / (TICKS_PER_SEC / 120.0))))
                        ts.update(a + (b - a) * s / n for s in range(n + 1))
            if (self.flags & 0xF) and len(T) > 1:             # wrapping track: sample uniformly too
                step = TICKS_PER_SEC / fps
                ts.update(start + k * step for k in range(int((end - start) / step) + 1))
        else:
            step = TICKS_PER_SEC / fps
            ts.update(start + k * step for k in range(int((end - start) / step) + 1))
            ts.update(float(x) for x in T if start <= x <= end)
        return sorted(ts)


class SkelAnim:
    """Type 13; streamed in global/a_strm_s [SkelAnim_*, BoneArray_Animate].

    Channels drive bones by bone type. Each channel gives absolute local rotation / position /
    scale; a channel without a scale track forces scale 1.
    """

    def __init__(self, blob, tracks=None, streamed=False, key=None):
        b = blob
        self.key = key
        self.name = b[:64].split(b'\0', 1)[0].decode('latin1')
        self.start, self.end = f32(b, 0x40), f32(b, 0x44)
        n = self.nchannels = u32(b, 0x48)
        self.types_hash = u32(b, 0x54)
        self.bone_types = [u16(b, 0x58 + 2 * i) for i in range(n)]
        nref = s32(b, 0x50)
        self.channels = []                  # (bone type, pos track, rot track, scale track)

        def track(ref):
            if ref < 0:
                return None
            if streamed:
                return AnimTrack(b, ref)
            return tracks[ref] if tracks is not None and ref < len(tracks) else None

        for i in range(n):
            o = 0xD8 + 12 * i
            p, r, s = s32(b, o), s32(b, o + 4), s32(b, o + 8)
            self.channels.append((self.bone_types[i], track(p), track(r), track(s)))
        self.notetrack = track(nref)

    def interval(self):
        """SkelAnim_UpdateInterval: first / last key over all tracks (falls back to the header)."""
        lo, hi = [], []
        for _, *ts in self.channels:
            for t in ts:
                if t is not None and t.count:
                    lo.append(t.times[0]); hi.append(t.times[-1])
        if not lo:
            return self.start, self.end
        return min(lo), max(hi)

    @property
    def duration_s(self):
        a, b = self.interval()
        return (b - a) / TICKS_PER_SEC


# ============================================================================ placed objects

INSTANCE_ENTRY = {0: 'mesh', 1: 'mesh', 2: 'collision', 4: 'light', 5: 'camera', 8: 'ref', 12: 'tree',
                  14: 'components', 19: 'cell info', 20: 'children', 21: 'position track',
                  22: 'rotation track', 23: 'notetrack', 24: 'spline path', 25: 'vector track'}


class RomInstance:
    """Type 14 / stream _r [RomInstance_*, RomInstanceStr::Resolve, FactoryMgr::CreateObj]."""

    def __init__(self, blob):
        b = blob
        self.key = u32(b, 0)
        self.type = u32(b, 4)
        self.subtype = u32(b, 8)
        self.activation = u32(b, 0x0C)
        self.flags = u32(b, 0x10)
        self.hash14 = u32(b, 0x14)
        self.archetype = u32(b, 0x18)
        self.position = f32s(b, 0x1C, 3)
        self.rotation = f32s(b, 0x28, 4)
        self.radius = f32(b, 0x4C)
        self.aabb = (f32s(b, 0x50, 3), f32s(b, 0x5C, 3))
        self.entries = []
        o, end = 0x6C, 0x6C + 4 * u32(b, 0x68)
        while o < end:
            k, ln = u32(b, o), u32(b, o + 4)
            if ln < 2: break
            self.entries.append((k, o + 8, b[o + 8: o + 4 * ln]))
            o += 4 * ln
        self.blob = b

    def entry(self, kind):
        for k, _, p in self.entries:
            if k == kind:
                return p
        return None

    @property
    def meshes(self):
        return [u32(p, 0) for k, _, p in self.entries if k in (0, 1)]

    @property
    def children(self):
        p = self.entry(20)
        if p is None: return []
        return [u32(p, 4 + 4 * i) for i in range(u32(p, 0))]

    def track(self, kind):
        p = self.entry(kind)
        return AnimTrack(p) if p is not None and len(p) >= 8 else None

    @property
    def has_rotation(self):
        """Lights store zeros and camera instances store camera values in the rotation slot."""
        if self.type == 7 or self.entry(5) is not None:
            return False
        n = math.sqrt(sum(x * x for x in self.rotation))
        return abs(n - 1) < 1e-2


class Ics:
    """Type 6 / stream _i collision [IcsStr::Resolve, HavokPhysics::CreateShapeFromStream].

    shapes: list of (kind, vertices (n,3), triangles (m,3)); hulls are triangulated from their
    planes (each plane's on-plane vertices, ordered around their centre)."""

    def __init__(self, blob):
        b = blob
        assert u32(b, 0) == 0x1EE7BABE
        self.centre = f32s(b, 4, 3)
        self.matrix = np.array(f32s(b, 0x10, 9)).reshape(3, 3)
        n = u32(b, 0x34)
        o = 0x40
        self.shapes = []
        for _ in range(n):
            kind = u32(b, o); h = o + 4
            if kind == 1:
                V, T, M = u32(b, h), u32(b, h + 4), u32(b, h + 8)
                v = np.frombuffer(b, '>f4', 3 * V, h + 28).reshape(V, 3).astype(np.float32)
                t = np.frombuffer(b, '>u2', 3 * T, h + 28 + 12 * V).reshape(T, 3).astype(np.uint32)
                self.shapes.append(('mesh', v, t))
                o = h + 28 + 12 * V + 6 * T + (2 if T & 1 else 0) + ((M + 15) & ~15)
            else:
                N, nv, P = u32(b, h), u32(b, h + 4), u32(b, h + 8)
                g = np.frombuffer(b, '>f4', 12 * N, h + 44).reshape(N, 3, 4)       # x[4], y[4], z[4]
                v = g.transpose(0, 2, 1).reshape(-1, 3)[:nv].astype(np.float64)
                planes = np.frombuffer(b, '>f4', 4 * P, h + 44 + 48 * N).reshape(P, 4).astype(np.float64)
                self.shapes.append(('hull', v.astype(np.float32), _hull_faces(v, planes)))
                o = h + 44 + 48 * N + 16 * P


def _hull_faces(v, planes):
    tris = []
    if len(v) < 3:
        return np.zeros((0, 3), np.uint32)
    size = max(1e-3, float(np.ptp(v, 0).max()))
    for p in planes:
        nrm = p[:3]
        ln = np.linalg.norm(nrm)
        if ln < 1e-9: continue
        nrm = nrm / ln
        d = (v @ p[:3] + p[3]) / ln
        on = np.where(np.abs(d) < 1e-3 * size + 1e-4)[0]
        if len(on) < 3: continue
        c = v[on].mean(0)
        a = np.cross(nrm, [1, 0, 0] if abs(nrm[0]) < 0.9 else [0, 1, 0]); a /= np.linalg.norm(a)
        bb = np.cross(nrm, a)
        ang = np.arctan2((v[on] - c) @ bb, (v[on] - c) @ a)
        ring = on[np.argsort(ang)]
        for i in range(1, len(ring) - 1):
            tris.append((ring[0], ring[i], ring[i + 1]))
    return np.array(tris, np.uint32).reshape(-1, 3)


class Grid:
    """Type 5: the level's instance table [Dataset_FixGrid]."""

    def __init__(self, blob):
        n = u32(blob, 0)
        self.keys = [u32(blob, 16 + 12 * i) for i in range(n)]
        self.refcounts = [u16(blob, 16 + 12 * i + 4) for i in range(n)]
