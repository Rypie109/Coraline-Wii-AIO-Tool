"""Minimal glTF 2.0 binary (.glb) writer with numpy inputs."""
import json, struct
import numpy as np

FLOAT, UBYTE, USHORT, UINT = 5126, 5121, 5123, 5125
ARRAY_BUFFER, ELEMENT_ARRAY_BUFFER = 34962, 34963
TYPES = {1: 'SCALAR', 2: 'VEC2', 3: 'VEC3', 4: 'VEC4', 16: 'MAT4'}
NP = {FLOAT: np.float32, UBYTE: np.uint8, USHORT: np.uint16, UINT: np.uint32}
REPEAT, CLAMP, MIRROR = 10497, 33071, 33648
LINEAR, NEAREST, LINEAR_MIPMAP_LINEAR = 9729, 9728, 9987


class GLTF:
    def __init__(self, generator='Coraline (Wii) asset converter'):
        self.j = {'asset': {'version': '2.0', 'generator': generator},
                  'scene': 0, 'scenes': [{'nodes': []}], 'nodes': [], 'meshes': [], 'materials': [],
                  'textures': [], 'images': [], 'samplers': [], 'accessors': [], 'bufferViews': [],
                  'buffers': [], 'skins': [], 'animations': []}
        self.bin = bytearray()
        self.ext_used = set()
        self._samplers = {}

    # ---------------------------------------------------------------- raw data
    def view(self, data, target=None, stride=None):
        while len(self.bin) % 4:
            self.bin.append(0)
        bv = {'buffer': 0, 'byteOffset': len(self.bin), 'byteLength': len(data)}
        if target: bv['target'] = target
        if stride: bv['byteStride'] = stride
        self.bin += data
        self.j['bufferViews'].append(bv)
        return len(self.j['bufferViews']) - 1

    def accessor(self, arr, ctype=FLOAT, target=None, normalized=False, minmax=False, ncomp=None):
        arr = np.ascontiguousarray(arr, dtype=NP[ctype])
        n = arr.shape[0]
        nc = ncomp or (1 if arr.ndim == 1 else int(np.prod(arr.shape[1:])))
        data = arr.reshape(n, nc) if nc > 1 else arr.reshape(n)
        # vertex attributes must have each element 4-byte aligned
        if target == ARRAY_BUFFER and (nc * arr.itemsize) % 4:
            padded = np.zeros((n, -(-nc * arr.itemsize // 4) * 4 // arr.itemsize), NP[ctype])
            padded[:, :nc] = data.reshape(n, nc)
            bv = self.view(padded.tobytes(), target, stride=padded.shape[1] * arr.itemsize)
        else:
            bv = self.view(data.tobytes(), target)
        acc = {'bufferView': bv, 'componentType': ctype, 'count': n, 'type': TYPES[nc]}
        if normalized: acc['normalized'] = True
        if minmax and n:
            d = data.reshape(n, nc)
            acc['min'] = [float(x) if ctype == FLOAT else int(x) for x in d.min(0)]
            acc['max'] = [float(x) if ctype == FLOAT else int(x) for x in d.max(0)]
        self.j['accessors'].append(acc)
        return len(self.j['accessors']) - 1

    # ---------------------------------------------------------------- textures / materials
    def sampler(self, wrap_s=True, wrap_t=True):
        k = (wrap_s, wrap_t)
        if k not in self._samplers:
            self.j['samplers'].append({'magFilter': LINEAR, 'minFilter': LINEAR_MIPMAP_LINEAR,
                                       'wrapS': REPEAT if wrap_s else CLAMP, 'wrapT': REPEAT if wrap_t else CLAMP})
            self._samplers[k] = len(self.j['samplers']) - 1
        return self._samplers[k]

    def image_png(self, png, name=None):
        bv = self.view(png)
        im = {'bufferView': bv, 'mimeType': 'image/png'}
        if name: im['name'] = name
        self.j['images'].append(im)
        return len(self.j['images']) - 1

    def image_uri(self, uri, name=None):
        im = {'uri': uri}
        if name: im['name'] = name
        self.j['images'].append(im)
        return len(self.j['images']) - 1

    def texture(self, image, sampler, name=None):
        t = {'source': image, 'sampler': sampler}
        if name: t['name'] = name
        self.j['textures'].append(t)
        return len(self.j['textures']) - 1

    def material(self, name, texture=None, base=(1, 1, 1, 1), alpha_mode='OPAQUE', cutoff=0.5,
                 double_sided=False, unlit=False, extras=None):
        m = {'name': name, 'pbrMetallicRoughness': {'baseColorFactor': [float(x) for x in base],
                                                    'metallicFactor': 0.0, 'roughnessFactor': 1.0}}
        if texture is not None:
            m['pbrMetallicRoughness']['baseColorTexture'] = {'index': texture}
        if alpha_mode != 'OPAQUE':
            m['alphaMode'] = alpha_mode
            if alpha_mode == 'MASK': m['alphaCutoff'] = cutoff
        if double_sided: m['doubleSided'] = True
        if unlit:
            m['extensions'] = {'KHR_materials_unlit': {}}
            self.ext_used.add('KHR_materials_unlit')
        if extras: m['extras'] = extras
        self.j['materials'].append(m)
        return len(self.j['materials']) - 1

    # ---------------------------------------------------------------- scene graph
    def mesh(self, name, primitives, extras=None):
        m = {'name': name, 'primitives': primitives}
        if extras: m['extras'] = extras
        self.j['meshes'].append(m)
        return len(self.j['meshes']) - 1

    def node(self, name=None, mesh=None, children=None, translation=None, rotation=None, scale=None,
             matrix=None, skin=None, extras=None, root=False):
        n = {}
        if name: n['name'] = name
        if mesh is not None: n['mesh'] = mesh
        if skin is not None: n['skin'] = skin
        if children: n['children'] = list(children)
        if matrix is not None:
            n['matrix'] = [float(x) for x in np.asarray(matrix, np.float64).reshape(16)]
        else:
            if translation is not None and any(abs(x) > 0 for x in translation):
                n['translation'] = [float(x) for x in translation]
            if rotation is not None and not (abs(rotation[3]) >= 1.0 and not any(rotation[:3])):
                n['rotation'] = [float(x) for x in rotation]
            if scale is not None and any(abs(x - 1) > 0 for x in scale):
                n['scale'] = [float(x) for x in scale]
        if extras: n['extras'] = extras
        self.j['nodes'].append(n)
        i = len(self.j['nodes']) - 1
        if root: self.j['scenes'][0]['nodes'].append(i)
        return i

    def add_child(self, parent, child):
        self.j['nodes'][parent].setdefault('children', []).append(child)

    def skin(self, joints, ibm, skeleton=None, name=None):
        s = {'joints': list(joints), 'inverseBindMatrices': self.accessor(np.asarray(ibm, np.float32).reshape(-1, 16))}
        if skeleton is not None: s['skeleton'] = skeleton
        if name: s['name'] = name
        self.j['skins'].append(s)
        return len(self.j['skins']) - 1

    def animation(self, name, channels, extras=None):
        """channels: list of (node, path, times[s], values ndarray, interpolation)."""
        samplers, chans = [], []
        cache = {}
        for node, path, times, values, interp in channels:
            tkey = (len(times), float(times[0]), float(times[-1]), hash(np.asarray(times, np.float32).tobytes()))
            if tkey not in cache:
                cache[tkey] = self.accessor(np.asarray(times, np.float32), FLOAT, minmax=True)
            out = self.accessor(np.asarray(values, np.float32), FLOAT)
            samplers.append({'input': cache[tkey], 'output': out, 'interpolation': interp})
            chans.append({'sampler': len(samplers) - 1, 'target': {'node': node, 'path': path}})
        a = {'name': name, 'samplers': samplers, 'channels': chans}
        if extras: a['extras'] = extras
        self.j['animations'].append(a)
        return len(self.j['animations']) - 1

    # ---------------------------------------------------------------- output
    def finish(self):
        j = {k: v for k, v in self.j.items() if v != [] or k in ('scenes',)}
        if self.ext_used:
            j['extensionsUsed'] = sorted(self.ext_used)
        j['buffers'] = [{'byteLength': len(self.bin)}]
        return j

    def write_glb(self, path):
        j = self.finish()
        js = json.dumps(j, separators=(',', ':')).encode('utf-8')
        js += b' ' * (-len(js) % 4)
        while len(self.bin) % 4:
            self.bin.append(0)
        total = 12 + 8 + len(js) + 8 + len(self.bin)
        with open(path, 'wb') as f:
            f.write(struct.pack('<III', 0x46546C67, 2, total))
            f.write(struct.pack('<II', len(js), 0x4E4F534A)); f.write(js)
            f.write(struct.pack('<II', len(self.bin), 0x004E4942)); f.write(self.bin)
        return total
