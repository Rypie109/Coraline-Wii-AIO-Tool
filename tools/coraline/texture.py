"""TexRom (dataset type 0 / stream _t) decoding to RGBA.

Every pixel texture on the disc is kind 0x30818000: 8-bit colour-indexed, GX CI8 tiled layout
(8x4 texel blocks of 32 bytes), followed by two 256-entry tables of u16.

The two tables are two GX TLUTs in IA8 format. The renderer binds both to the same index image
and recombines them in TEV [_glTexturing_FlushTevSwapTable_Palette: stage 0 swaps the first lookup
to (I, A, A, A), stage 1 the second to (I, I, I, A); the colour mask keeps R, G from the first and B
from the second]. IA8 entries are big-endian {u8 alpha slot, u8 intensity}, so:

    table 0 entry = {G, R}        table 1 entry = {A, B}

which is the original 32-bit RGBA palette split in half. Alpha uses the full 0..255 range.
"""
import struct
import numpy as np

KIND_CI8 = 0x30818000
FLAG_WRAP_S, FLAG_WRAP_T, FLAG_RUNTIME = 0x08, 0x10, 0x400


class TexRom:
    def __init__(self, blob, key=None):
        self.blob = blob
        self.pixtype, self.flags, self.width, self.height = struct.unpack_from('>IHHH', blob, 0)
        self.extra = struct.unpack_from('>I', blob, 12)[0]
        self.key = key if key is not None else struct.unpack_from('>I', blob, 0x2C)[0]
        self.animated = struct.unpack_from('>I', blob, 0x38)[0] != 0

    @property
    def runtime(self):
        """Placeholder filled at run time (render targets); stored pixels are not meaningful."""
        return bool(self.flags & FLAG_RUNTIME)

    @property
    def wrap_s(self): return bool(self.flags & FLAG_WRAP_S)

    @property
    def wrap_t(self): return bool(self.flags & FLAG_WRAP_T)

    def palette(self):
        """(256, 4) uint8 RGBA."""
        o = 128 + self.width * self.height + self.extra
        t = np.frombuffer(self.blob, np.uint8, 1024, o).reshape(2, 256, 2)
        pal = np.empty((256, 4), np.uint8)
        pal[:, 0] = t[0, :, 1]      # R  (intensity of table 0)
        pal[:, 1] = t[0, :, 0]      # G  (alpha slot of table 0)
        pal[:, 2] = t[1, :, 1]      # B  (intensity of table 1)
        pal[:, 3] = t[1, :, 0]      # A  (alpha slot of table 1)
        return pal

    def indices(self):
        """(h, w) uint8 index image, de-tiled from GX CI8 8x4 blocks."""
        w, h = self.width, self.height
        raw = np.frombuffer(self.blob, np.uint8, w * h, 128)
        bw, bh = 8, 4
        # blocks are row-major over the image, texels row-major inside a block
        a = raw.reshape(h // bh, w // bw, bh, bw)
        return a.transpose(0, 2, 1, 3).reshape(h, w)

    def rgba(self):
        """(h, w, 4) uint8 image, row 0 = top (GX texture coordinate t = 0)."""
        if self.pixtype == KIND_CI8:
            return self.palette()[self.indices()]
        if self.pixtype == 0x41838880:          # RGB888 run-time placeholder: no real pixels
            return np.zeros((self.height, self.width, 4), np.uint8)
        raise ValueError(f'unsupported pixel type 0x{self.pixtype:08x}')

    def has_alpha(self):
        if self.pixtype != KIND_CI8:
            return False
        used = np.unique(self.indices())
        return bool((self.palette()[used, 3] < 255).any())

    def alpha_mode(self):
        """'OPAQUE', 'MASK' (alpha only 0/255 in use) or 'BLEND'."""
        if self.pixtype != KIND_CI8:
            return 'OPAQUE'
        used = np.unique(self.indices())
        a = self.palette()[used, 3]
        if (a == 255).all():
            return 'OPAQUE'
        mid = ((a > 8) & (a < 247)).sum()
        return 'MASK' if mid <= max(2, len(a) // 50) else 'BLEND'


def save_png(tex, path):
    from PIL import Image
    Image.fromarray(tex.rgba(), 'RGBA').save(path, optimize=False, compress_level=6)


def png_bytes(tex):
    import io
    from PIL import Image
    bio = io.BytesIO()
    Image.fromarray(tex.rgba(), 'RGBA').save(bio, 'PNG', compress_level=6)
    return bio.getvalue()
